from decimal import Decimal
from uuid import uuid4

from fastapi import APIRouter, Depends
from sqlalchemy import select, update
from assessment_contract.rubric import parse_rubric
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.errors import api_error
from app.middleware.session import UserContext, require_instructor
from app.models import Attempt, AttemptStatus, FilePurpose, ReviewHistory, StoredFile
from app.routers.common import get_attempt, get_lab, now
from app.schemas.responses import ReviewInput

router = APIRouter(prefix="/api", tags=["instructor-attempts"])

MANUAL_STATUSES = {AttemptStatus.PROCESSING, AttemptStatus.AI_FAILED}
REVIEWABLE = MANUAL_STATUSES | {AttemptStatus.AI_CHECKED, AttemptStatus.RETURNED_FOR_REVISION}


async def grading_limit(db: AsyncSession, attempt: Attempt) -> float | None:
    if attempt.ai_max_score is not None:
        return attempt.ai_max_score
    material = (attempt.ai_input_snapshot or {}).get("materials", {}).get("grading_criteria", {})
    text = material.get("text")
    if material.get("file_id"):
        data = await db.scalar(select(StoredFile.data).where(
            StoredFile.id == material["file_id"],
            StoredFile.lab_id == attempt.lab_id,
            StoredFile.purpose == FilePurpose.AI_SETTING,
            StoredFile.content_type == "text/plain",
        ))
        text = data.decode("utf-8-sig", errors="replace") if data else None
    try:
        rubric = parse_rubric(text)
    except ValueError:
        return None
    if rubric:
        return float(sum(Decimal(str(row.max_score)) for row in rubric))
    return None


@router.get("/instructor/attempts/{attempt_id}")
async def instructor_attempt(
    attempt_id: str,
    user: UserContext = Depends(require_instructor),
    db: AsyncSession = Depends(get_db),
):
    attempt = await get_attempt(db, attempt_id, user)
    if not attempt.teacher_submitted:
        raise api_error(404, "ATTEMPT_NOT_FOUND", "Attempt was not found")
    lab = await get_lab(db, attempt.lab_id, user)
    files = (
        await db.execute(select(StoredFile).where(StoredFile.attempt_id == attempt.id))
    ).scalars().all()
    return {
        "id": attempt.id,
        "lab": {
            "id": lab.id,
            "title": lab.title,
            "deadline": lab.deadline,
            "attempts_limit": lab.attempts_limit,
        },
        "student": {
            "id": attempt.student_id,
            "name": attempt.student_name,
            "Academic_group": attempt.academic_group,
        },
        "files": [
            {
                "id": file.id,
                "name": file.filename,
                "download_url": f"/api/files/{file.id}/download",
            }
            for file in files
        ],
        "submitted_at": attempt.submitted_at,
        "status": attempt.status,
        "ai_score": attempt.ai_score,
        "ai_max_score": attempt.ai_max_score,
        "final_score": attempt.final_score,
        "final_max_score": attempt.final_max_score,
        "grading_limit": await grading_limit(db, attempt),
        "ai_conclusion": attempt.ai_conclusion,
        "teacher_comment": attempt.teacher_comment,
        "actions": {
            "can_return_for_revision": attempt.status in REVIEWABLE,
            "can_accept": attempt.status in REVIEWABLE,
        },
    }


@router.post("/instructor/attempts/{attempt_id}/review")
async def review_attempt(
    attempt_id: str,
    payload: ReviewInput,
    user: UserContext = Depends(require_instructor),
    db: AsyncSession = Depends(get_db),
):
    attempt = await get_attempt(db, attempt_id, user)
    if not attempt.teacher_submitted:
        raise api_error(409, "ATTEMPT_NOT_SUBMITTED", "Attempt was not submitted to teacher")
    if attempt.status not in REVIEWABLE:
        raise api_error(409, "INVALID_ATTEMPT_STATUS", "Attempt cannot be reviewed")
    if payload.decision == "return_for_revision" and (
        payload.comment is None or not payload.comment.strip()
    ):
        raise api_error(400, "COMMENT_REQUIRED", "Comment is required for revision")
    final_score = final_max_score = None
    if payload.decision == "accept":
        final_score = payload.final_score if payload.final_score is not None else attempt.ai_score
        if final_score is None and attempt.status in MANUAL_STATUSES:
            raise api_error(400, "GRADE_REQUIRED", "Manual acceptance requires a grade")
        if final_score is not None:
            limit = await grading_limit(db, attempt)
            final_max_score = limit if limit is not None else payload.final_max_score
            if (limit is not None and payload.final_max_score not in (None, limit)) or (
                final_max_score is not None and final_score > final_max_score
            ):
                raise api_error(400, "INVALID_GRADE", "Grade outside the grading scale")
    elif payload.final_score is not None or payload.final_max_score is not None:
        raise api_error(400, "INVALID_GRADE", "Only acceptance can assign a grade")
    reviewed_at = now()
    status = (
        AttemptStatus.ACCEPTED
        if payload.decision == "accept"
        else AttemptStatus.RETURNED_FOR_REVISION
    )
    # A worker or another instructor may have changed the attempt since it was read.
    result = await db.execute(
        update(Attempt)
        .where(Attempt.id == attempt.id, Attempt.status == attempt.status)
        .values(
            status=status,
            teacher_comment=payload.comment,
            reviewed_by=user.sub,
            reviewed_at=reviewed_at,
            final_score=final_score,
            final_max_score=final_max_score,
            ai_next_retry_at=None,
        )
    )
    if result.rowcount != 1:
        raise api_error(409, "INVALID_ATTEMPT_STATUS", "Attempt changed during review")
    db.add(
        ReviewHistory(
            id=str(uuid4()),
            attempt_id=attempt.id,
            decision=payload.decision,
            comment=payload.comment,
            reviewed_by=user.sub,
            reviewed_at=reviewed_at,
            ai_score=attempt.ai_score,
            ai_max_score=attempt.ai_max_score,
            final_score=final_score,
            final_max_score=final_max_score,
        )
    )
    await db.commit()
    return {
        "attempt_id": attempt.id,
        "status": status,
        "teacher_review": {
            "final_score": final_score,
            "final_max_score": final_max_score,
            "decision": payload.decision,
            "comment": payload.comment,
            "reviewed_by": user.sub,
            "reviewed_at": reviewed_at,
        },
    }


@router.post("/instructor/attempts/{attempt_id}/publish-grade")
async def publish_grade(
    attempt_id: str,
    user: UserContext = Depends(require_instructor),
    db: AsyncSession = Depends(get_db),
):
    await get_attempt(db, attempt_id, user)
    raise api_error(
        501,
        "OUTCOMES_NOT_CONFIGURED",
        "Moodle Outcomes Service is not configured",
    )

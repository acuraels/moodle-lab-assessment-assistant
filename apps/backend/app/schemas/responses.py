from typing import Literal

from pydantic import BaseModel, Field
from assessment_contract.schemas import Score


class ReviewInput(BaseModel):
    decision: Literal["accept", "return_for_revision"]
    comment: str | None = Field(default=None, max_length=10000)
    final_score: Score | None = None
    final_max_score: Score | None = Field(default=None, gt=0)

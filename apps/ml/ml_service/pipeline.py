import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable

import httpx
from pydantic import ValidationError

from assessment_contract.schemas import EvaluationRequest, EvaluationResult
from assessment_contract.rubric import parse_rubric, validate_result_for_rubric
from ml_service.config import Settings
from ml_service.context import check_context, load_tokenizer
from ml_service.errors import EvaluationFailure
from ml_service.extraction import DocumentInput, extract_isolated
from ml_service.grounding import GroundedAssessment, GroundingError, validate_and_adapt, validate_criteria
from ml_service.long_reports import (
    NOTICE, check_excerpts, collect_excerpts, format_excerpts, plan_parts, selected_blocks, selection_schema,
)
from ml_service.prompts import PROMPT_VERSION, build_messages, correction_message, teacher_context

logger = logging.getLogger(__name__)

CHECK_FINDINGS = {
    "value_mismatch": "возвращаемое значение не совпало с ожидаемым",
    "exception_mismatch": "тип исключения не совпал с требованием",
    "unexpected_exception": "получено исключение вместо значения",
    "expected_exception": "ожидаемое исключение не возникло",
    "missing_function": "требуемая функция не найдена",
    "output_limit": "превышен лимит вывода программы",
    "invalid_return": "результат функции имеет неподдерживаемый тип или размер",
    "module_error": "ошибка при подготовке функций к проверке",
    "timeout": "истёк лимит времени проверки",
    "resource_limit": "превышен лимит ресурсов проверки",
}


def ollama_output_schema(*, numeric: bool = False, criterion_count: int | None = None) -> dict:
    # Ollama 0.19's grammar parser rejects bounded repetitions above 2000.
    # Large string maxLength values become such repetitions and can stop its
    # runner. Omit them only from generation grammar; the full Pydantic result
    # validation below still enforces every length limit.
    schema = (GroundedAssessment if numeric else EvaluationResult).model_json_schema()
    if numeric and criterion_count is not None:
        schema["properties"]["criteria"].update(minItems=criterion_count, maxItems=criterion_count)
        schema["$defs"]["GroundedCriterion"]["properties"]["criterion_index"]["enum"] = list(range(criterion_count))
    if not numeric:
        # With no teacher scale, numerical grades are not a permitted output.
        schema["properties"]["score"] = {"type": "null"}
        schema["properties"]["max_score"] = {"type": "null"}
        schema["properties"]["criteria"]["maxItems"] = 0

    def remove_max_length(node: object) -> None:
        if isinstance(node, dict):
            node.pop("maxLength", None)
            for child in node.values():
                remove_max_length(child)
        elif isinstance(node, list):
            for child in node:
                remove_max_length(child)

    remove_max_length(schema)
    return schema


class Evaluator:
    def __init__(self, settings: Settings, *, client: httpx.AsyncClient | None = None,
                 extractor: Callable[[DocumentInput, Settings], Awaitable[str]] = extract_isolated,
                 code_runner=None):
        self.settings = settings
        self.tokenizer = load_tokenizer(settings)
        self.client = client or httpx.AsyncClient(base_url=settings.ollama_url.rstrip("/"), trust_env=False)
        self._owns_client = client is None
        self.extractor = extractor
        self.code_runner = code_runner
        self._owns_runner = False
        if self.code_runner is None and settings.code_runner_url:
            from ml_service.code_checks import HttpCodeRunner
            self.code_runner = HttpCodeRunner(settings.code_runner_url, settings.code_runner_token)
            self._owns_runner = True
        self.gate = asyncio.Semaphore(1)

    async def close(self) -> None:
        if self._owns_runner:
            await self.code_runner.close()
        if self._owns_client:
            await self.client.aclose()

    async def ready(self) -> bool:
        try:
            response = await self.client.get("/api/tags", timeout=5)
            response.raise_for_status()
            return any(model.get("name") == self.settings.ollama_model or model.get("model") == self.settings.ollama_model
                       for model in response.json().get("models", []))
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return False

    async def evaluate(self, metadata: EvaluationRequest, submission: DocumentInput,
                       files: dict[str, DocumentInput]) -> EvaluationResult:
        started = time.monotonic()
        try:
            await asyncio.wait_for(self.gate.acquire(), self.settings.queue_timeout_seconds)
        except TimeoutError as exc:
            raise EvaluationFailure("ML_BUSY", "Модель занята другой проверкой. Повторите запрос позднее.", retryable=True, status=503) from exc
        try:
            text = await self.extractor(submission, self.settings)
            materials = {}
            for category, material in metadata.materials.items():
                if material.text is not None:
                    materials[category] = material.text
                else:
                    if material.file_key not in files:
                        raise EvaluationFailure("INVALID_REQUEST", "Не передан файл материала преподавателя.", status=400)
                    materials[category] = await self.extractor(files[material.file_key], self.settings)
            try:
                rubric_text = re.sub(r"(?m)^\[Страница \d+\]\n?", "", materials.get("grading_criteria", ""))
                rubric = parse_rubric(rubric_text)
            except ValueError as exc:
                raise EvaluationFailure("INVALID_RUBRIC", "Числовые критерии имеют некорректный формат. Исправьте названия и максимальные баллы.") from exc
            if rubric is None:
                result, _ = await self._evaluate_model(metadata, text, materials, None)
            else:
                result = await self._evaluate_numeric(metadata, text, materials, rubric)
            logger.info("evaluation_finished attempt_id=%r duration_seconds=%.3f prompt_version=%s",
                        metadata.attempt_id, time.monotonic() - started, PROMPT_VERSION)
            return result
        except EvaluationFailure as exc:
            logger.warning("evaluation_failed attempt_id=%r code=%s duration_seconds=%.3f", metadata.attempt_id, exc.code, time.monotonic() - started)
            raise
        finally:
            self.gate.release()

    async def _run_checks(self, text, rubric, verified):
        if self.code_runner is None:
            raise EvaluationFailure("CODE_RUNNER_NOT_CONFIGURED",
                                    "Для критериев с автотестами не настроен изолированный сервис проверки.", status=503)
        from ml_service.code_checks import extract_python_source
        source = extract_python_source(text)
        summaries = await self.code_runner.verify(source, [rubric[i].verification for i in verified])
        if len(summaries) != len(verified):
            raise EvaluationFailure("CODE_RUNNER_INVALID_RESPONSE", "Сервис автотестов вернул неполный результат.", status=502)
        rows = {}
        for index, summary in zip(verified, summaries, strict=True):
            official = rubric[index]
            total = len(official.verification.cases)
            if (isinstance(summary.passed, bool) or not isinstance(summary.passed, int)
                    or summary.total != total or not 0 <= summary.passed <= total):
                raise EvaluationFailure("CODE_RUNNER_INVALID_RESPONSE", "Некорректные счётчики результатов автотестов.", status=502)
            passed = summary.passed == total
            comment = (f"Изолированные автотесты функции {official.verification.function}: "
                       f"пройдено {summary.passed} из {total}. ")
            comment += "Все проверки этого критерия пройдены." if passed else "Не все проверки этого критерия пройдены."
            if summary.failures:
                reasons = list(dict.fromkeys(CHECK_FINDINGS.get(reason, "проверка не пройдена")
                                             for reason in summary.failures))
                comment += " Причины: " + "; ".join(reasons[:3]) + "."
            rows[index] = {"criterion_index": index, "evidence": [source[:1800]],
                           "comment": comment, "verdict": "met" if passed else "not_met",
                           "score": official.max_score if passed else 0}
        return rows

    async def _evaluate_numeric(self, metadata, text, materials, rubric) -> EvaluationResult:
        verified = [i for i, row in enumerate(rubric) if row.verification is not None]
        rows = await self._run_checks(text, rubric, verified) if verified else {}
        remaining = [i for i in range(len(rubric)) if i not in rows]
        segmented = False
        if remaining:
            # The LLM only sees the still-unassessed criteria. It cannot change
            # test verdicts, receive expected answers, or award their marks again.
            draft, segmented = await self._evaluate_model(metadata, text, materials, [rubric[i] for i in remaining])
            for index, row in zip(remaining, draft["criteria"], strict=True):
                rows[index] = {**row, "criterion_index": index}
        result = validate_and_adapt({"criteria": [rows[i] for i in range(len(rubric))]}, rubric, text,
                                    executed_criteria=frozenset(verified))
        if segmented:
            result.conclusion += NOTICE
        return validate_result_for_rubric(result, rubric)

    async def _evaluate_model(self, metadata, text, materials, rubric):
        base_messages = build_messages(metadata, text, materials, rubric)
        try:
            check_context(base_messages, self.settings, self.tokenizer)
        except EvaluationFailure as exc:
            if exc.code != "CONTEXT_TOO_LARGE" or self.tokenizer is None:
                raise
        else:
            return await self._assess(metadata, text, rubric, base_messages)

        # Keep all passes together within the previous two-call deadline.
        try:
            async with asyncio.timeout(2 * self.settings.ollama_timeout_seconds):
                return await self._evaluate_parts(metadata, text, materials, rubric)
        except TimeoutError as timeout:
            raise EvaluationFailure("MODEL_TIMEOUT", "Превышено время проверки по частям.", retryable=True, status=504) from timeout

    async def _evaluate_parts(self, metadata, text, materials, rubric):
        # Splitting the submission cannot make oversized teacher instructions fit.
        check_context(build_messages(metadata, "", materials, rubric, excerpts=True), self.settings, self.tokenizer)
        count = len(rubric) if rubric else 1
        parts = plan_parts(text, teacher_context(metadata, materials, rubric), self.settings, self.tokenizer)
        blocks = []
        for part in parts:
            raw = await self._generate(part.messages, selection_schema(count, len(part.blocks)))
            blocks.extend(selected_blocks(part, raw, count))
        selected = collect_excerpts(blocks, count)
        messages = build_messages(metadata, format_excerpts(selected), materials, rubric, excerpts=True)
        check_context(messages, self.settings, self.tokenizer)
        return await self._assess(metadata, text, rubric, messages, selected, len(parts))

    async def _assess(self, metadata, text, rubric, base_messages, selected=None, part_count=0):
        messages = base_messages
        numeric = rubric is not None
        schema = ollama_output_schema(numeric=numeric, criterion_count=len(rubric) if numeric else None)
        if selected and numeric:
            # An empty evidence list signals insufficient support for a grade.
            schema["$defs"]["GroundedCriterion"]["properties"]["evidence"]["minItems"] = 0
        for attempt in range(2):
            if attempt:
                check_context(messages, self.settings, self.tokenizer)
            try:
                raw = await self._generate(messages, schema)
                data = json.loads(raw)
                if numeric:
                    if selected and isinstance(data, dict) and isinstance(data.get("criteria"), list) and any(
                        isinstance(row, dict) and row.get("evidence") == [] for row in data["criteria"]
                    ):
                        # Do not prompt the model to invent an answer after it abstained.
                        break
                    draft, _ = validate_criteria(data, rubric, text)
                    if selected:
                        check_excerpts(draft, selected)
                else:
                    result = EvaluationResult.model_validate(data)
                    validate_result_for_rubric(result, None)
                    limitation = "Числовая оценка не выставлялась: явная структурированная шкала с максимумами не задана."
                    if limitation not in result.conclusion:
                        data["conclusion"] = result.conclusion.rstrip() + " " + limitation
                    if selected:
                        data["conclusion"] += NOTICE
                    result = EvaluationResult.model_validate(data)
                    validate_result_for_rubric(result, rubric)
                logger.info("model_assessment_finished attempt_id=%r model_calls=%d", metadata.attempt_id, part_count + attempt + 1)
                return (data if numeric else result), bool(selected)
            except (ValidationError, ValueError, TypeError, KeyError, EvaluationFailure) as exc:
                if isinstance(exc, EvaluationFailure) and exc.code != "MODEL_INVALID_RESPONSE":
                    raise
                hint = str(exc) if isinstance(exc, GroundingError) else "invalid_result"
                if isinstance(exc, json.JSONDecodeError):
                    hint = "invalid_json"
                logger.warning("assessment_validation_failed attempt_id=%r call=%d code=%s", metadata.attempt_id, attempt + 1, hint)
                if attempt == 0:
                    messages = base_messages + [correction_message(hint, numeric=numeric)]
                else:
                    raise EvaluationFailure("MODEL_INVALID_RESPONSE", "Модель не смогла вернуть корректный результат проверки.", status=502) from None
        raise EvaluationFailure("MODEL_INVALID_RESPONSE", "Выбранных фрагментов недостаточно для оценки. Нужна ручная проверка.", status=502)

    async def _generate(self, messages: list[dict[str, str]], schema: dict) -> str:
        payload = {
            "model": self.settings.ollama_model,
            "messages": messages,
            "format": schema,
            "stream": False,
            "keep_alive": "10m",
            "options": {"num_ctx": self.settings.context_tokens, "num_predict": self.settings.output_tokens, "temperature": 0, "seed": 42},
        }
        # Instruct-2507 is non-thinking. Other Qwen3 variants need this switch.
        if self.settings.ollama_model.startswith("qwen3:") and "instruct" not in self.settings.ollama_model:
            payload["think"] = False
        try:
            # An overall deadline also bounds servers that keep sending small chunks.
            async with asyncio.timeout(self.settings.ollama_timeout_seconds):
                async with self.client.stream("POST", "/api/chat", json=payload,
                                              timeout=httpx.Timeout(self.settings.ollama_timeout_seconds, connect=5)) as response:
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > self.settings.max_response_bytes:
                            raise EvaluationFailure("MODEL_INVALID_RESPONSE", "Ответ модели превышает допустимый размер.", status=502)
                    if response.is_error:
                        lower = bytes(body).lower()
                        if any(marker in lower for marker in (b"out of memory", b"cuda error", b"requires more system memory")):
                            raise EvaluationFailure("MODEL_OUT_OF_MEMORY", "Для запуска модели недостаточно памяти.", status=503)
                        raise EvaluationFailure("MODEL_UNAVAILABLE", "Модель недоступна или не загружена.", retryable=response.status_code >= 500 or response.status_code == 404, status=503)
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise EvaluationFailure("MODEL_TIMEOUT", "Превышено время ожидания ответа модели.", retryable=True, status=504) from exc
        except httpx.HTTPError as exc:
            raise EvaluationFailure("MODEL_UNAVAILABLE", "Нет соединения с локальной моделью.", retryable=True, status=503) from exc
        try:
            output = json.loads(body)
            content = output["message"]["content"]
            if output.get("done") is not True or output.get("done_reason") == "length" or not isinstance(content, str):
                raise ValueError("incomplete model output")
            return content
        except (ValueError, KeyError, TypeError) as exc:
            raise EvaluationFailure("MODEL_INVALID_RESPONSE", "Модель вернула неполный или некорректный ответ.", status=502) from exc

"""Pipeline boundary tests; runner and Ollama are mocked, no code is executed."""
import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

import httpx
from pydantic import ValidationError

from assessment_contract.schemas import EvaluationRequest
from ml_service.config import Settings
from ml_service.errors import EvaluationFailure
from ml_service.extraction import DOCX, DocumentInput
from ml_service.pipeline import Evaluator


SOURCE = "def mean(values):\n    return sum(values) / len(values)\n"
REPORT = "Отчёт\n```python\n" + SOURCE + "```\nСреднее — сумма, делённая на количество."


def criteria():
    return [
        {"name": "Пустой список", "max_score": 4, "scoring": "binary",
         "description": "Для пустого списка вызвать ValueError.",
         "verification": {"function": "mean", "cases": [{"args": [[]], "raises": "ValueError"}]}},
        {"name": "Среднее непустого списка", "max_score": 6, "scoring": "binary",
         "description": "Для непустого списка вернуть сумму / количество; пустой ввод здесь не оценивается.",
         "verification": {"function": "mean", "cases": [
             {"args": [[2, 4]], "expected": 3}, {"args": [[123456, 123456]], "expected": 123456},
         ]}},
    ]


def metadata(rows=None, *, rubric_text=None):
    return EvaluationRequest(
        attempt_id="verified-test", lab_id="lab-test", title="Среднее",
        settings_version=1,
        materials={"grading_criteria": {"text": rubric_text if rubric_text is not None else
                                       json.dumps({"criteria": rows if rows is not None else criteria()})}},
    )


def summary(passed, total, failures=()):
    return SimpleNamespace(passed=passed, total=total, failures=failures)


def draft(*, score=3, verdict="met"):
    return {"criteria": [{"criterion_index": 0, "evidence": ["return sum(values) / len(values)"],
                          "comment": "Описана формула среднего.", "verdict": verdict, "score": score}]}


async def extract_fixture(document, settings):
    return document.data.decode("utf-8")


class VerifiedPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clients = []
        self.calls = []
        self.document = DocumentInput("report.docx", DOCX, REPORT.encode("utf-8"))

    async def asyncTearDown(self):
        for client in self.clients:
            await client.aclose()

    def evaluator(self, runner=None, payload=None):
        def handler(request):
            self.calls.append(json.loads(request.content))
            if payload is None:
                raise AssertionError("This assessment must not call Ollama")
            value = payload(len(self.calls)) if callable(payload) else payload
            return httpx.Response(200, json={
                "message": {"content": json.dumps(value, ensure_ascii=False)},
                "done": True, "done_reason": "stop",
            })
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://ollama")
        self.clients.append(client)
        settings = Settings(_env_file=None, code_runner_url="", code_runner_token="")
        return Evaluator(settings, client=client, extractor=extract_fixture, code_runner=runner)

    async def test_all_verified_criteria_do_not_call_llm_and_keep_public_shape(self):
        runner = SimpleNamespace(verify=AsyncMock(return_value=[summary(1, 1), summary(2, 2)]))
        result = await self.evaluator(runner).evaluate(metadata(), self.document, {})
        self.assertEqual(self.calls, [])
        runner.verify.assert_awaited_once()
        source, checks = runner.verify.call_args.args
        self.assertEqual(source.strip(), SOURCE.strip())
        self.assertEqual([check.function for check in checks], ["mean", "mean"])
        self.assertEqual(result.score, 10)
        self.assertEqual(result.max_score, 10)
        self.assertEqual(set(result.model_dump()), {"score", "max_score", "conclusion", "criteria"})
        for row in result.model_dump()["criteria"]:
            self.assertEqual(set(row), {"name", "max_score", "score", "comment"})
            self.assertIn("Изолированные автотесты", row["comment"])
            self.assertIn("Источник (строки извлечённого текста", row["comment"])
        self.assertIn("2 из 2 критериев", result.conclusion)
        self.assertIn("не доказывает корректность на всех возможных входах", result.conclusion)
        self.assertNotIn("код не выполнялся", result.conclusion)

    async def test_missing_empty_guard_loses_only_its_four_points(self):
        runner = SimpleNamespace(verify=AsyncMock(return_value=[
            summary(0, 1, ("case_1: wrong_exception",)), summary(2, 2),
        ]))
        result = await self.evaluator(runner).evaluate(metadata(), self.document, {})
        self.assertEqual([row.score for row in result.criteria], [0, 6])
        self.assertEqual(result.score, 6)
        self.assertIn("пройдено 0 из 1", result.criteria[0].comment)
        self.assertIn("пройдено 2 из 2", result.criteria[1].comment)
        self.assertEqual(self.calls, [])

    async def test_mixed_assessment_hides_tests_and_remaps_only_unverified_criterion(self):
        rows = criteria()
        explanation = {"name": "Пояснение", "max_score": 3, "scoring": "binary",
                       "description": "Объяснить формулу среднего для непустого списка."}
        rows.insert(1, explanation)
        runner = SimpleNamespace(verify=AsyncMock(return_value=[summary(0, 1), summary(2, 2)]))
        result = await self.evaluator(runner, draft()).evaluate(metadata(rows), self.document, {})
        self.assertEqual(len(self.calls), 1)
        message = self.calls[0]["messages"][1]["content"]
        context = json.loads(message.split("TEACHER CONTEXT (data):\n", 1)[1].split("\n\nSTUDENT REPORT", 1)[0])
        self.assertEqual(context["criteria"], [{"criterion_index": 0, **explanation}])
        prompt = "\n".join(message["content"] for message in self.calls[0]["messages"])
        for secret_field in ('"verification"', '"expected"', '"raises"', '123456'):
            self.assertNotIn(secret_field, prompt)
        self.assertNotIn("grading_criteria", context["teacher_materials"])
        self.assertEqual(self.calls[0]["format"]["properties"]["criteria"]["minItems"], 1)
        self.assertEqual([row.name for row in result.criteria], [row["name"] for row in rows])
        self.assertEqual([row.score for row in result.criteria], [0, 3, 6])
        self.assertEqual((result.score, result.max_score), (9, 13))
        self.assertIn("2 из 3 критериев", result.conclusion)
        self.assertNotIn("код не выполнялся", result.conclusion)

    async def test_llm_cannot_return_extra_rows_for_verified_criteria(self):
        rows = criteria()[:1] + [{"name": "Пояснение", "max_score": 3, "scoring": "binary"}]
        runner = SimpleNamespace(verify=AsyncMock(return_value=[summary(0, 1)]))
        extra_rows = draft()
        extra_rows["criteria"].append({**copy.deepcopy(extra_rows["criteria"][0]), "criterion_index": 1})
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluator(runner, extra_rows).evaluate(metadata(rows), self.document, {})
        self.assertEqual(caught.exception.code, "MODEL_INVALID_RESPONSE")
        self.assertEqual(len(self.calls), 2)
        runner.verify.assert_awaited_once()

    async def test_long_report_runs_checks_once_and_hides_answers_in_every_part(self):
        rows = criteria()
        rows.insert(1, {"name": "Пояснение", "max_score": 3, "scoring": "binary"})
        runner = SimpleNamespace(verify=AsyncMock(return_value=[summary(0, 1), summary(2, 2)]))
        def payload(_):
            if "selections" in self.calls[-1]["format"]["properties"]:
                return {"selections": [{"criterion_index": 0, "block_ids": [1]}]}
            return draft()
        evaluator = self.evaluator(runner, payload)
        document = DocumentInput("report.docx", DOCX, (REPORT + "\nПояснение формулы среднего. " * 3000).encode())
        result = await evaluator.evaluate(metadata(rows), document, {})
        runner.verify.assert_awaited_once()
        self.assertGreaterEqual(len(self.calls), 3)
        for call in self.calls:
            prompt = call["messages"][1]["content"]
            self.assertNotIn('"verification"', prompt)
            self.assertNotIn("123456", prompt)
            self.assertNotIn("Пустой список", prompt)
        self.assertEqual([row.score for row in result.criteria], [0, 3, 6])
        self.assertIn("фрагмент", result.conclusion)

    async def test_mixed_assessment_allows_zero_maximum_model_subset(self):
        rows = criteria()
        rows.insert(1, {"name": "Пояснение без баллов", "max_score": 0,
                        "description": "Дать обратную связь по формуле среднего."})
        runner = SimpleNamespace(verify=AsyncMock(return_value=[summary(0, 1), summary(2, 2)]))
        result = await self.evaluator(runner, draft(score=0)).evaluate(metadata(rows), self.document, {})
        self.assertEqual(len(self.calls), 1)
        runner.verify.assert_awaited_once()
        self.assertEqual([row.name for row in result.criteria], [row["name"] for row in rows])
        self.assertEqual([row.score for row in result.criteria], [0, 0, 6])
        self.assertEqual((result.score, result.max_score), (6, 10))
        self.assertIn("Описана формула среднего.", result.criteria[1].comment)
        self.assertIn("Источник (строки извлечённого текста", result.criteria[1].comment)

    async def test_binary_partial_score_gets_one_correction_then_fails(self):
        rows = [{"name": "Пояснение", "max_score": 3, "scoring": "binary", "description": "Объяснить формулу."}]
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluator(payload=draft(score=1, verdict="partial")).evaluate(metadata(rows), self.document, {})
        self.assertEqual(caught.exception.code, "MODEL_INVALID_RESPONSE")
        self.assertEqual(len(self.calls), 2)
        self.assertIn("binary_score_required", self.calls[1]["messages"][-1]["content"])

    async def test_malformed_extended_rubric_is_an_error_not_qualitative_fallback(self):
        for text in ('{"criteria":[{"name":"X","max_score":2,"verification":',
                     '{"criteria":[{"name":"X","max_score":2,"scoring":"invalid"}]}'):
            with self.subTest(text=text), self.assertRaises(EvaluationFailure) as caught:
                await self.evaluator().evaluate(metadata(rubric_text=text), self.document, {})
            self.assertEqual(caught.exception.code, "INVALID_RUBRIC")
        self.assertEqual(self.calls, [])

    async def test_explicit_tests_without_runner_fail_closed(self):
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluator().evaluate(metadata(), self.document, {})
        self.assertEqual(caught.exception.code, "CODE_RUNNER_NOT_CONFIGURED")
        self.assertEqual(self.calls, [])

    async def test_runner_infrastructure_failure_never_becomes_a_zero_grade(self):
        failure = EvaluationFailure("CODE_RUNNER_UNAVAILABLE", "Runner unavailable", retryable=True, status=503)
        runner = SimpleNamespace(verify=AsyncMock(side_effect=failure))
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluator(runner).evaluate(metadata(), self.document, {})
        self.assertIs(caught.exception, failure)
        self.assertTrue(caught.exception.retryable)
        self.assertEqual(self.calls, [])

    async def test_missing_ambiguous_or_unsupported_source_never_reaches_runner(self):
        runner = SimpleNamespace(verify=AsyncMock())
        for text, code in ((SOURCE, "CODE_SOURCE_REQUIRED"),
                           (REPORT + "\n```python\ndef other():\n    return 1\n```", "CODE_SOURCE_REQUIRED"),
                           ("```python\nimport os\ndef mean(values):\n    return 0\n```", "CODE_SOURCE_UNSUPPORTED")):
            with self.subTest(code=code), self.assertRaises(EvaluationFailure) as caught:
                document = DocumentInput("report.docx", DOCX, text.encode("utf-8"))
                await self.evaluator(runner).evaluate(metadata(), document, {})
            self.assertEqual(caught.exception.code, code)
        runner.verify.assert_not_awaited()
        self.assertEqual(self.calls, [])

    async def test_incomplete_or_impossible_runner_counts_do_not_create_grades(self):
        for bad in ([], [summary(1, 1)], [summary(-1, 1), summary(2, 2)],
                    [summary(True, 1), summary(2, 2)], [summary(2, 1), summary(2, 2)],
                    [summary(1, 2), summary(2, 2)]):
            with self.subTest(summary=bad), self.assertRaises(EvaluationFailure) as caught:
                runner = SimpleNamespace(verify=AsyncMock(return_value=bad))
                await self.evaluator(runner).evaluate(metadata(), self.document, {})
            self.assertEqual(caught.exception.code, "CODE_RUNNER_INVALID_RESPONSE")
        self.assertEqual(self.calls, [])

    def test_runner_configuration_requires_url_and_strong_shared_token(self):
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, code_runner_url="http://runner:8010", code_runner_token="short")
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, code_runner_url="file:///runner", code_runner_token="x" * 32)
        settings = Settings(_env_file=None, code_runner_url="http://runner:8010", code_runner_token="x" * 32)
        self.assertEqual(settings.code_runner_url, "http://runner:8010")
        self.assertNotIn("x" * 32, repr(settings))


if __name__ == "__main__":
    unittest.main()

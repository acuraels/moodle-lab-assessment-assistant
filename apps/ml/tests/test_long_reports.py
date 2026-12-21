"""Exercise segmented grading with the bundled tokenizer and a mock Ollama."""
import json
import re
import unittest

import httpx

from assessment_contract.schemas import EvaluationRequest
from ml_service.config import Settings
from ml_service.context import input_size
from ml_service.errors import EvaluationFailure
from ml_service.extraction import DOCX, DocumentInput
from ml_service.pipeline import Evaluator


FIRST = "Номер опытной камеры ЛИСТ-248."
LAST = "Итоговый код серии ЯСЕНЬ-863."
OBSERVATIONS = [
    f"Опыт {n}. До полива влажность воздуха у входа составила {51 + n % 4} %, "
    f"а в центре грядки прибор показал {55 + n % 6} %. "
    "Через пятнадцать минут после полива повторили измерение в тех же точках. "
    "Показания перенесли в таблицу и сверили с записями в журнале. "
    "После проветривания датчики снова показали близкие значения."
    for n in range(1, 41)
]
REPORT = "\n".join([FIRST, *OBSERVATIONS, LAST])
RUBRIC = {"criteria": [{"name": "Номер камеры", "max_score": 3},
                       {"name": "Код серии", "max_score": 7}]}


def select_markers(blocks):
    return [[i for i, block in blocks.items() if marker in block] for marker in (FIRST, LAST)]


def select_interior(blocks):
    return [[i for i, block in blocks.items() if marker in block] for marker in ("Опыт 14.", "Опыт 33.")]


async def extractor(document, settings):
    return document.data.decode()


def response(payload):
    return httpx.Response(200, json={"message": {"content": json.dumps(payload, ensure_ascii=False)},
                                     "done": True, "done_reason": "stop"})


def draft():
    return {"criteria": [
        {"criterion_index": 0, "evidence": [FIRST], "comment": "Камера указана.", "verdict": "met", "score": 3},
        {"criterion_index": 1, "evidence": [LAST], "comment": "Код указан.", "verdict": "met", "score": 7},
    ]}


class LongReportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = Settings(_env_file=None, context_tokens=4096, output_tokens=1024, ML_TOKENIZER_PATH="")
        self.parts = []
        self.grading = []

    async def evaluate(self, *, select=select_markers, grade=None, numeric=True, guide=None):
        criteria = json.dumps(RUBRIC, ensure_ascii=False) if numeric else "Проверьте описание опыта."
        materials = {"grading_criteria": {"text": criteria}}
        if guide:
            materials["methodical_guide"] = {"text": guide}
        meta = EvaluationRequest(attempt_id="long", lab_id="humidity", title="Влажность воздуха",
                                 settings_version=1, materials=materials)
        document = DocumentInput("report.docx", DOCX, REPORT.encode())

        def handler(request):
            self.assertEqual((request.method, request.url.path), ("POST", "/api/chat"))
            payload = json.loads(request.content)
            self.assertEqual(payload["options"]["num_ctx"], 4096)
            self.assertEqual(payload["options"]["num_predict"], self.settings.output_tokens)
            self.assertLessEqual(input_size(payload["messages"], evaluator.tokenizer), self.settings.input_tokens)
            text = payload["messages"][1]["content"]
            if "selections" not in payload["format"]["properties"]:
                self.grading.append(text)
                self.assertIsNotNone(grade, "No grade is permitted when selection fails")
                return response(grade)

            self.assertFalse(self.grading, "All parts must be screened before grading")
            fields = re.split(r"\n\[BLOCK (\d+)\]\n", text)
            blocks = dict(zip(map(int, fields[1::2]), fields[2::2], strict=True))
            self.assertTrue(blocks)
            self.assertEqual(list(blocks), list(range(1, len(blocks) + 1)))
            self.parts.append("".join(blocks.values()))
            selections = [
                {"criterion_index": i, "block_ids": ids} for i, ids in enumerate(select(blocks))
            ]
            # Ollama may return the most relevant criterion first.
            return response({"selections": list(reversed(selections))})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://ollama") as client:
            evaluator = Evaluator(self.settings, client=client, extractor=extractor)
            return await evaluator.evaluate(meta, document, {})

    def assert_full_scan_and_single_grade(self):
        self.assertTrue(2 <= len(self.parts) <= 4)
        self.assertEqual("".join(self.parts), REPORT)
        self.assertEqual(len(self.grading), 1)
        self.assertIn(FIRST, self.grading[0])
        self.assertIn(LAST, self.grading[0])
        self.assertNotIn(OBSERVATIONS[20], self.grading[0])

    async def test_numeric_grade_uses_original_line_numbers_and_counts_each_criterion_once(self):
        result = await self.evaluate(grade=draft())
        self.assert_full_scan_and_single_grade()
        self.assertEqual((result.score, result.max_score), (10, 10))
        self.assertEqual([row.score for row in result.criteria], [3, 7])
        for row, quote, line in zip(result.criteria, (FIRST, LAST), (1, len(REPORT.splitlines())), strict=True):
            self.assertIn(quote, row.comment)
            self.assertIn(f"строки извлечённого текста {line})", row.comment)
        self.assertIn("фрагмент", result.conclusion.lower())

    async def test_introduction_and_conclusion_survive_when_only_interior_blocks_selected(self):
        result = await self.evaluate(select=select_interior, grade=draft())
        self.assert_full_scan_and_single_grade()
        self.assertIn("Опыт 14.", self.grading[0])
        self.assertIn("Опыт 33.", self.grading[0])
        self.assertEqual(result.score, 10)

    async def test_interior_evidence_keeps_original_position_and_criterion(self):
        grade = draft()
        grade["criteria"][0]["evidence"] = ["Опыт 14."]
        grade["criteria"][1]["evidence"] = ["Опыт 33."]
        result = await self.evaluate(select=select_interior, grade=grade)
        self.assertIn("строки извлечённого текста 15)", result.criteria[0].comment)
        self.assertIn("строки извлечённого текста 34)", result.criteria[1].comment)
        self.assertEqual(len(self.grading), 1)

    async def test_empty_evidence_abstains_without_forcing_a_second_opinion(self):
        grade = draft()
        grade["criteria"][0]["evidence"] = []
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluate(grade=grade)
        self.assertEqual(caught.exception.code, "MODEL_INVALID_RESPONSE")
        self.assertEqual(len(self.grading), 1)

    async def test_oversized_final_selection_does_not_send_partial_evidence(self):
        def all_blocks(blocks):
            return [list(blocks)[:3], list(blocks)[3:6]]

        self.settings = Settings(_env_file=None, context_tokens=4096, output_tokens=2048)
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluate(select=all_blocks)
        self.assertEqual(caught.exception.code, "CONTEXT_TOO_LARGE")
        self.assertTrue(self.parts)
        self.assertFalse(self.grading)

    async def test_qualitative_review_selects_one_group_without_inventing_scores(self):
        def select(blocks):
            first, last = select_markers(blocks)
            return [first + last]

        grade = {"score": None, "max_score": None, "criteria": [], "conclusion": f"Код подтверждён. {LAST}"}
        result = await self.evaluate(select=select, numeric=False, grade=grade)
        self.assert_full_scan_and_single_grade()
        self.assertEqual((result.score, result.max_score, result.criteria), (None, None, []))
        self.assertIn(LAST, result.conclusion)
        self.assertIn("фрагмент", result.conclusion.lower())

    async def test_out_of_range_block_id_or_uncovered_criterion_prevents_grading(self):
        for ids in ([], [0], [999]):
            with self.subTest(ids=ids):
                self.parts.clear()
                with self.assertRaises(EvaluationFailure) as caught:
                    await self.evaluate(select=lambda blocks: [select_markers(blocks)[0], ids])
                self.assertEqual(caught.exception.code, "MODEL_INVALID_RESPONSE")
                self.assertTrue(self.parts)
                self.assertFalse(self.grading)

    async def test_quote_from_another_criterion_is_rejected_even_when_in_original(self):
        grade = draft()
        grade["criteria"][1]["evidence"] = ["Опыт 14."]
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluate(select=select_interior, grade=grade)
        self.assertEqual(caught.exception.code, "MODEL_INVALID_RESPONSE")
        self.assertIn("Опыт 14.", self.grading[0])

    async def test_oversized_teacher_materials_are_never_shortened(self):
        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluate(guide="Условия эксперимента. " * 2000)
        self.assertEqual(caught.exception.code, "CONTEXT_TOO_LARGE")
        self.assertFalse(self.parts)
        self.assertFalse(self.grading)

    async def test_failed_second_part_cannot_produce_a_partial_grade(self):
        def select(blocks):
            if len(self.parts) == 2:
                raise httpx.ReadTimeout("interrupted")
            return select_markers(blocks)

        with self.assertRaises(EvaluationFailure) as caught:
            await self.evaluate(select=select)
        self.assertEqual(caught.exception.code, "MODEL_TIMEOUT")
        self.assertEqual(len(self.parts), 2)
        self.assertFalse(self.grading)

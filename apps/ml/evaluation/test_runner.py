"""Offline regression for reporting malformed future evaluation fixtures."""
import argparse
import copy
from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from ml_service.config import Settings
from ml_service.extraction import DOCX, extract_document


spec = importlib.util.spec_from_file_location("grading_evaluation_runner", Path(__file__).with_name("run.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class RunnerReportingTests(unittest.IsolatedAsyncioTestCase):
    def test_variant_changes_only_teacher_rubric_and_never_mutates_fixture(self):
        case = {
            "id": "variant-test", "submission_text": "student report",
            "metadata": {"title": "Task", "materials": {
                "methodical_guide": {"text": "Teacher guide"},
                "grading_criteria": {"text": '{"criteria":[{"name":"A","max_score":2}]}'},
            }},
            "rubric_variants": {"described": {"criteria": [
                {"name": "A", "max_score": 2, "description": "Exact requirement", "scoring": "binary"}]}},
            "expected": {"private_label": "Never put this in the request"},
        }
        previous = copy.deepcopy(case)
        actual = runner.selected_metadata(case, "described")
        self.assertEqual(case, previous)
        self.assertEqual(actual["title"], case["metadata"]["title"])
        self.assertEqual(actual["materials"]["methodical_guide"], case["metadata"]["materials"]["methodical_guide"])
        self.assertEqual(json.loads(actual["materials"]["grading_criteria"]["text"]), case["rubric_variants"]["described"])
        self.assertNotIn("Never put this", json.dumps(actual))
        self.assertEqual(runner.selected_metadata(case, "base"), case["metadata"])
        with self.assertRaises(ValueError):
            runner.selected_metadata(case, "verified")

    def test_generated_docx_preserves_source_indentation_and_blank_lines(self):
        text = "Синтетический отчёт\n```python\ndef value(x):\n    if x:\n        return 2\n    return 0\n```\n\nПояснение."
        case = {"id": "docx-roundtrip", "submission_text": text}
        document = runner.submission_document(case, "docx")
        self.assertEqual(document.content_type, DOCX)
        self.assertEqual(extract_document(document, Settings(_env_file=None)), text)
        self.assertEqual(runner.submission_document(case, "fixture").data.decode(), text)

    def test_summary_separates_numeric_grades_from_qualitative_format(self):
        rows = [
            {"expected_mode": "numeric", "duration_seconds": 1,
             "result": {}, "comparison": {"passed": False, "overall_absolute_error": 2,
                "criterion_absolute_errors": [2], "criteria_in_range": 0, "criteria_total": 1}},
            {"expected_mode": "numeric", "duration_seconds": 2, "error": {"code": "MODEL_TIMEOUT"}},
            {"expected_mode": "qualitative", "duration_seconds": 3,
             "result": {}, "comparison": {"passed": True, "overall_absolute_error": None,
                "criterion_absolute_errors": [], "criteria_in_range": 0, "criteria_total": 0}},
        ]
        summary = runner.summarize(rows, 3)
        self.assertEqual(summary["numeric_cases_completed"], 2)
        self.assertEqual(summary["numeric_agreement_passes"], 0)
        self.assertEqual(summary["qualitative_cases_completed"], 1)
        self.assertEqual(summary["qualitative_format_passes"], 1)
        self.assertEqual(summary["failed_requests"], 1)
        self.assertEqual(summary["overall_mae_to_expected_range"], 2)

    async def test_bad_expected_label_is_counted_without_losing_report(self):
        case = {
            "id": "bad-future-label", "split": "development", "family": "synthetic",
            "metadata": {
                "attempt_id": "test-attempt", "lab_id": "test-lab", "title": "Synthetic test",
                "settings_version": 1, "materials": {"methodical_guide": {"text": "Explain the algorithm."}},
            },
            "submission_text": "Synthetic explanation.",
            "expected": {},  # Missing mode must not leave a partial success row.
        }
        actual = {"score": None, "max_score": None, "criteria": [], "conclusion": "Synthetic feedback."}
        evaluator = SimpleNamespace(
            evaluate=AsyncMock(return_value=SimpleNamespace(model_dump=lambda: actual)),
            close=AsyncMock(),
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cases_file = root / "cases.json"
            cases_file.write_text(json.dumps({"cases": [case], "synthetic": True}))
            output = root / "result.json"
            args = argparse.Namespace(
                cases=cases_file, output=output, split="development", case=None, repeat=1,
                ollama_url="http://not-contacted.invalid", model="synthetic-model",
                context_tokens=8192, output_tokens=2048, prompt_version="offline-test",
            )
            with patch.object(runner, "Evaluator", return_value=evaluator), patch.object(
                runner, "runtime_metadata", new=AsyncMock(return_value={"offline_test": True})
            ), redirect_stdout(StringIO()):
                exit_code = await runner.run(args)
            report = json.loads(output.read_text())
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["summary"]["failed_requests"], 1)
        self.assertEqual(report["summary"]["valid_results"], 0)
        self.assertEqual(report["summary"]["result_coverage"], 0)
        self.assertFalse(report["summary"]["all_automated_checks_passed"])
        self.assertEqual(report["results"][0]["error"]["code"], "RUNNER_EXCEPTION")
        self.assertNotIn("result", report["results"][0])
        self.assertNotIn("comparison", report["results"][0])
        evaluator.evaluate.assert_awaited_once()
        evaluator.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

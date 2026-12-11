import json
import unittest

from pydantic import ValidationError

from assessment_contract.rubric import parse_rubric, validate_result_for_rubric
from assessment_contract.schemas import (
    Criterion, EvaluationRequest, EvaluationResult, PythonRaisesCase,
    PythonReturnCase,
)


class ContractTests(unittest.TestCase):
    def scored(self, **changes):
        value = {"score": 1.5, "max_score": 2, "conclusion": "Есть замечание.", "criteria": [
            {"name": "Алгоритм", "score": 1.5, "max_score": 2, "comment": "Не разобран пустой ввод."}
        ]}
        value.update(changes)
        return value

    def test_numeric_assessment_preserves_explicit_teacher_scale(self):
        rubric = parse_rubric('{"criteria":[{"name":"Алгоритм","max_score":2}]}')
        result = EvaluationResult.model_validate(self.scored())
        self.assertIs(validate_result_for_rubric(result, rubric), result)

    def test_prose_or_invalid_scale_never_authorizes_numbers(self):
        for value in [None, "Максимум 10 баллов", '{"criteria":[]}',
                      '{"criteria":[{"name":"X","max_score":true}]}',
                      '{"criteria":[{"name":"X","max_score":2},{"name":"X","max_score":3}]}']:
            with self.subTest(value=value):
                self.assertIsNone(parse_rubric(value))
        with self.assertRaises(ValueError):
            validate_result_for_rubric(EvaluationResult.model_validate(self.scored()), None)

    def test_empty_rubric_accepts_only_qualitative_result(self):
        result = EvaluationResult(score=None, max_score=None, conclusion="Шкала не задана.", criteria=[])
        self.assertIs(validate_result_for_rubric(result, None), result)
        with self.assertRaises(ValidationError):
            EvaluationResult.model_validate(self.scored(criteria=[]))

    def test_invalid_numeric_values_and_totals_are_rejected(self):
        for score in [-1, 3, float("nan"), float("inf"), True, "1.5", 0.5]:
            with self.subTest(score=score), self.assertRaises(ValidationError):
                EvaluationResult.model_validate(self.scored(score=score))

    def test_changed_teacher_scale_is_rejected(self):
        rubric = parse_rubric('{"criteria":[{"name":"Алгоритм","max_score":3}]}')
        with self.assertRaises(ValueError):
            validate_result_for_rubric(EvaluationResult.model_validate(self.scored()), rubric)

    def test_materials_cannot_cross_categories(self):
        with self.assertRaises(ValidationError):
            EvaluationRequest(attempt_id="a", lab_id="b", title="Лаба", settings_version=1,
                              materials={"grading_criteria": {"file_key": "reference_work"}})


class ExtendedRubricTests(unittest.TestCase):
    def criterion(self, **changes):
        value = {
            "name": "Среднее непустого списка", "max_score": 6,
            "description": "Для непустого списка чисел вернуть сумму / количество.",
            "scoring": "binary",
            "verification": {"function": "mean", "cases": [
                {"args": [[2, 4]], "expected": 3},
                {"args": [[]], "raises": "ValueError"},
            ]},
        }
        value.update(changes)
        return value

    def parse(self, *rows):
        return parse_rubric(json.dumps({"criteria": list(rows or [self.criterion()])}))

    def test_explicit_requirements_and_declarative_cases_survive_parsing(self):
        row = self.parse()[0]
        self.assertEqual(row.description, self.criterion()["description"])
        self.assertEqual(row.scoring, "binary")
        self.assertEqual(row.verification.function, "mean")
        self.assertIsInstance(row.verification.cases[0], PythonReturnCase)
        self.assertIsInstance(row.verification.cases[1], PythonRaisesCase)
        self.assertEqual(row.verification.cases[0].args, [[2, 4]])
        self.assertEqual(row.verification.cases[1].raises, "ValueError")

    def test_old_criterion_retains_partial_credit_default(self):
        row = self.parse({"name": "Код", "max_score": 2})[0]
        self.assertEqual(row.scoring, "partial")
        self.assertIsNone(row.description)
        self.assertIsNone(row.verification)

    def test_teacher_details_never_expand_public_result_schema(self):
        row = Criterion(name="Код", max_score=2, score=2, comment="Проверено.")
        public_keys = {"name", "max_score", "score", "comment"}
        self.assertEqual(set(row.model_dump()), public_keys)
        self.assertEqual(set(Criterion.model_json_schema()["properties"]), public_keys)
        for key, value in (("description", "Требование"), ("scoring", "binary"),
                           ("verification", self.criterion()["verification"])):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                Criterion.model_validate({**row.model_dump(), key: value})

    def test_binary_policy_is_enforced_by_public_result_validation(self):
        rubric = self.parse(self.criterion(verification=None))
        for score in (0, 6, 3):
            result = EvaluationResult(score=score, max_score=6, conclusion="Результат.", criteria=[
                Criterion(name=rubric[0].name, max_score=6, score=score, comment="Комментарий.")
            ])
            if score == 3:
                with self.assertRaises(ValueError):
                    validate_result_for_rubric(result, rubric)
            else:
                self.assertIs(validate_result_for_rubric(result, rubric), result)

    def test_case_requires_exactly_one_expected_or_allowed_exception(self):
        valid_null = self.criterion()
        valid_null["verification"]["cases"] = [{"args": [], "expected": None}]
        row = self.parse(valid_null)[0]
        self.assertIsInstance(row.verification.cases[0], PythonReturnCase)
        self.assertIsNone(row.verification.cases[0].expected)
        for case in ({"args": []}, {"args": [], "expected": 1, "raises": "ValueError"},
                     {"args": [], "raises": "BaseException"}, {"args": [], "raises": None},
                     {"args": [], "expected": 1, "expression": "exit()"}):
            with self.subTest(case=case), self.assertRaises(ValueError):
                value = self.criterion()
                value["verification"]["cases"] = [case]
                self.parse(value)

    def test_verification_needs_binary_policy_and_plain_function_name(self):
        for scoring in ("partial", None, "average"):
            with self.subTest(scoring=scoring), self.assertRaises(ValueError):
                self.parse(self.criterion(scoring=scoring))
        for function in ("module.mean", "mean(values)", "__import__", "for", "a__b", "среднее", "x" * 65):
            with self.subTest(function=function), self.assertRaises(ValueError):
                value = self.criterion()
                value["verification"]["function"] = function
                self.parse(value)

    def test_json_values_are_finite_native_and_bounded(self):
        deep = 1
        for _ in range(10):
            deep = [deep]
        for value in (float("nan"), float("inf"), 10**16, "x" * 4097, deep,
                      [1] * 513, (1, 2), {1: "value"}, b"bytes"):
            with self.subTest(value_type=type(value).__name__), self.assertRaises(ValidationError):
                PythonReturnCase(args=[], expected=value)
        with self.assertRaises(ValidationError):
            PythonReturnCase(args=[0] * 17, expected=0)
        with self.assertRaises(ValidationError):
            PythonReturnCase(args=["я" * 4000] * 3, expected=0)
        self.assertEqual(PythonReturnCase(args=[{"x": [None, True, 1, 1.5]}], expected=False).expected, False)

    def test_rubric_has_per_criterion_and_total_case_budgets(self):
        for count in (0, 31):
            with self.subTest(count=count), self.assertRaises(ValueError):
                value = self.criterion()
                value["verification"]["cases"] = [{"args": [1], "expected": 1}] * count
                self.parse(value)
        rows = [self.criterion(name=f"Критерий {index}") for index in range(3)]
        for row in rows:
            row["verification"]["cases"] = [{"args": [1], "expected": 1}] * 21
        with self.assertRaises(ValueError):
            self.parse(*rows)
        for row in rows:
            row["verification"]["cases"] = row["verification"]["cases"][:20]
        self.assertEqual(sum(len(row.verification.cases) for row in self.parse(*rows)), 60)
        rows[0]["verification"]["cases"] = [{"args": ["x" * 4000], "expected": 1}] * 20
        with self.assertRaises(ValueError):
            self.parse(*rows)

    def test_malformed_extended_rubric_does_not_fall_back_to_llm_only(self):
        invalid = [
            '{"criteria":[{"name":"X","max_score":2,"verification":',
            '```json\n{"criteria":[{"name":"X","max_score":2,"verification":',
            '{"criteria":[{"name":"X","max_score":2,"description":" "}]}',
            '{"criteria":[{"name":"X","max_score":2,"scoring":"invalid"}]}',
            '{"criteria":[{"name":"X","max_score":2,"verificaton":{}}]}',
            '{"criteria":[{"name":"X","max_score":2,"description":"x","description":"y"}]}',
        ]
        for text in invalid:
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "Invalid extended grading rubric"):
                parse_rubric(text)
        self.assertIsNone(parse_rubric('Объясните поле "verification": оно задаёт проверки.'))

    def test_description_is_bounded_and_fenced_json_is_supported(self):
        for description in ("", "  ", "x" * 4001):
            with self.subTest(length=len(description)), self.assertRaises(ValueError):
                self.parse(self.criterion(description=description))
        text = "```json\n" + json.dumps({"criteria": [self.criterion()]}) + "\n```"
        self.assertEqual(parse_rubric(text)[0].name, self.criterion()["name"])


if __name__ == "__main__":
    unittest.main()

import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from assessment_contract.schemas import PythonVerification
from ml_service.code_checks import (
    DockerCodeRunner, HttpCodeRunner, VerificationSummary,
    _compare, extract_python_source, json_equal,
)
from ml_service.code_runner_server import create_app
from ml_service.errors import EvaluationFailure


SOURCE = 'def mean(values):\n    return sum(values) / len(values)'
TOKEN = 'unit-test-only-runner-token-1234567890'


def verification():
    return PythonVerification.model_validate({'function': 'mean', 'cases': [
        {'args': [[2, 4]], 'expected': 3}, {'args': [[]], 'raises': 'ValueError'}]})


class PolicyTests(unittest.TestCase):
    def test_extract_exact_single_python_block_preserves_indentation(self):
        self.assertEqual(extract_python_source('Report\n```python\n' + SOURCE + '\n```\nEnd'), SOURCE)
        for report in (SOURCE, '```python\n' + SOURCE + '\n```\n```py\n' + SOURCE + '\n```'):
            with self.assertRaises(EvaluationFailure) as error:
                extract_python_source(report)
            self.assertEqual(error.exception.code, 'CODE_SOURCE_REQUIRED')

    def test_reject_import_introspection_dynamic_calls_and_protocol_access(self):
        for source in (
            'import os\ndef mean(x): return 1',
            'def mean(x): return sum.__globals__',
            'def mean(x): return globals()',
            'def mean(x): return getattr(x, "__class__")',
            'def mean(x): return __builtins__["open"]("/etc/passwd")',
            'def mean(x): return "{0.__class__}".format(x)',
            'class A: pass', 'def mean(x): return (lambda: 1)()',
            'def mean(x): return open("/tmp/file")',
            'def mean(x):\n    yield x',
            'def mean(x):\n    match ValueError():\n        case ValueError(__traceback__=t): return t',
        ):
            with self.subTest(source=source), self.assertRaises(EvaluationFailure) as error:
                extract_python_source('```python\n' + source + '\n```')
            self.assertEqual(error.exception.code, 'CODE_SOURCE_UNSUPPORTED')

    def test_normal_pure_python_helpers_and_recursion_are_accepted(self):
        source = 'def factorial(n):\n    if n < 0: raise ValueError("negative")\n    if n < 2: return 1\n    return n * factorial(n - 1)'
        self.assertEqual(extract_python_source('```python\n' + source + '\n```'), source)

    def test_json_comparison_does_not_confuse_boolean_and_number(self):
        self.assertFalse(json_equal(True, 1))
        self.assertFalse(json_equal([True], [1]))
        self.assertTrue(json_equal(3.0, 3))
        self.assertFalse(json_equal({'x': 1}, {'x': 1, 'y': 2}))
        self.assertFalse(json_equal(10 ** 400, 1))

    def test_only_host_compares_observation_to_teacher_expectation(self):
        cases = verification().cases
        self.assertIsNone(_compare({'kind': 'returned', 'value': 3.0}, cases[0]))
        self.assertEqual(_compare({'kind': 'raised', 'exception': 'ZeroDivisionError'}, cases[1]), 'exception_mismatch')
        with self.assertRaises(EvaluationFailure):
            _compare({'passed': True, 'score': 10}, cases[0])


class DockerBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_batch_never_checks_or_runs_docker(self):
        runner = DockerCodeRunner()
        runner.ready = AsyncMock(side_effect=AssertionError('unexpected daemon call'))
        self.assertEqual(await runner.verify('', []), [])

    async def test_command_has_os_boundaries_and_no_host_mounts_or_secrets(self):
        command = DockerCodeRunner()._command('test-only-name')
        for flag in ('--network=none', '--read-only', '--user=65534:65534', '--cap-drop=ALL',
                     '--security-opt=no-new-privileges', '--pids-limit=16', '--memory=128m',
                     '--memory-swap=128m', '--cpus=1', '--pull=never'):
            self.assertIn(flag, command)
        for flag in ('--privileged', '--volume', '--mount', '-v', '--env-file', '-e'):
            self.assertNotIn(flag, command)
        self.assertNotIn('seccomp=unconfined', ' '.join(command))

    async def test_expected_values_are_not_sent_to_observer(self):
        runner = DockerCodeRunner()
        runner.ready = AsyncMock()
        runner._observe = AsyncMock(side_effect=[{'kind': 'returned', 'value': 3}, {'kind': 'raised', 'exception': 'ZeroDivisionError'}])
        result = await runner.verify(SOURCE, [verification()])
        self.assertEqual(result, [VerificationSummary(1, 2, ('exception_mismatch',))])
        self.assertEqual(runner._observe.call_args_list[0].args, (SOURCE, 'mean', [[2, 4]]))
        self.assertEqual(runner._observe.call_args_list[1].args, (SOURCE, 'mean', [[]]))


class HttpBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_supervisor_and_client_round_trip(self):
        runner = AsyncMock()
        runner.verify.return_value = [VerificationSummary(1, 2, ('exception_mismatch',))]
        app = create_app(runner=runner, token=TOKEN)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://runner') as client:
            remote = HttpCodeRunner('http://runner', TOKEN, client=client)
            self.assertEqual(await remote.verify(SOURCE, [verification()]), runner.verify.return_value)
            response = await client.post('/verify', json={'source': SOURCE, 'verifications': []})
            self.assertEqual(response.status_code, 401)
        runner.verify.assert_awaited_once()

    async def test_malformed_summary_is_never_an_awarded_score(self):
        payloads = [
            {'results': [{'passed': 3, 'total': 2, 'failures': []}]},
            {'results': [{'passed': True, 'total': 2, 'failures': ['value_mismatch']}]},
            {'results': [{'passed': 1, 'total': 2, 'failures': []}]},
            {'results': [{'passed': 2, 'total': 3, 'failures': ['value_mismatch']}]},
            {'results': [{'passed': 2, 'total': 2, 'failures': [], 'score': 10}]},
        ]
        for payload in payloads:
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
                with self.assertRaises(EvaluationFailure) as error:
                    await HttpCodeRunner('http://runner', TOKEN, client=client).verify(SOURCE, [verification()])
                self.assertEqual(error.exception.code, 'CODE_RUNNER_INVALID_RESPONSE')

    async def test_unavailable_supervisor_fails_without_local_execution(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
            with self.assertRaises(EvaluationFailure) as error:
                await HttpCodeRunner('http://runner', TOKEN, client=client).verify(SOURCE, [verification()])
            self.assertEqual(error.exception.code, 'CODE_RUNNER_UNAVAILABLE')

    async def test_missing_token_is_configuration_error(self):
        with self.assertRaises(EvaluationFailure) as error:
            HttpCodeRunner('http://runner', '')
        self.assertEqual(error.exception.code, 'CODE_RUNNER_CONFIGURATION')


if __name__ == '__main__':
    unittest.main()

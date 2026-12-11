"""Opt-in function checks with a Docker OS boundary and host-side comparison.

No subprocess fallback executes submitted Python on the ML host. A Docker
supervisor can run separately from ML, which needs only its authenticated HTTP
endpoint and never receives the Docker socket.
"""
import asyncio
from dataclasses import dataclass
import json
import math
import re
import secrets
from typing import Any
from urllib.parse import urlsplit

import httpx

from assessment_contract.schemas import PythonReturnCase, PythonVerification
from ml_service.code_policy import MAX_SOURCE_BYTES, validate_python_source
from ml_service.errors import EvaluationFailure

MAX_CASES = 60
MAX_RESPONSE_BYTES = 64 * 1024
FAILURE_REASONS = frozenset({
    'value_mismatch', 'exception_mismatch', 'unexpected_exception',
    'expected_exception', 'missing_function', 'output_limit', 'invalid_return',
    'module_error', 'timeout', 'resource_limit',
})


@dataclass(frozen=True)
class VerificationSummary:
    passed: int
    total: int
    failures: tuple[str, ...]


def _failure(code='CODE_RUNNER_UNAVAILABLE') -> EvaluationFailure:
    messages = {
        'CODE_RUNNER_UNAVAILABLE': 'Изолированный сервис автотестов недоступен. Оценка по тестам не выставлялась.',
        'CODE_RUNNER_CONFIGURATION': 'Изолированные автотесты не настроены. Проверьте адрес и серверный токен runner.',
        'CODE_RUNNER_INVALID_RESPONSE': 'Сервис автотестов вернул некорректный результат. Оценка не выставлялась.',
        'CODE_SOURCE_REQUIRED': 'Для автотестов нужен ровно один блок кода, ограниченный строками ```python и ```.',
        'CODE_SOURCE_UNSUPPORTED': 'Код не соответствует поддерживаемому профилю Python для изолированных автотестов. Он не запускался.',
        'CODE_CHECK_LIMIT': 'Число автотестов превышает поддерживаемый предел.',
    }
    return EvaluationFailure(code, messages[code], status=503 if code.startswith('CODE_RUNNER') else 422)


def validate_source(source: str) -> None:
    try:
        validate_python_source(source)
    except (ValueError, RecursionError, MemoryError):
        raise _failure('CODE_SOURCE_UNSUPPORTED') from None


def extract_python_source(submission: str) -> str:
    blocks = re.findall(r'^[ \t]*```(?:python|py)[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*$', submission, re.MULTILINE | re.DOTALL)
    if len(blocks) != 1:
        raise _failure('CODE_SOURCE_REQUIRED')
    source = blocks[0].strip('\r\n')
    validate_source(source)
    return source


def _validate_batch(source: str, verifications: list[PythonVerification]) -> None:
    validate_source(source)
    if not verifications or len(verifications) > 50 or sum(len(v.cases) for v in verifications) > MAX_CASES:
        raise _failure('CODE_CHECK_LIMIT')


def json_equal(actual: Any, expected: Any) -> bool:
    """JSON number equality, with bool distinct from number and no tolerance."""
    if type(actual) in (int, float) and type(expected) in (int, float):
        return (not isinstance(actual, float) or math.isfinite(actual)) and (not isinstance(expected, float) or math.isfinite(expected)) and actual == expected
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(json_equal(a, b) for a, b in zip(actual, expected))
    if isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(json_equal(actual[k], expected[k]) for k in actual)
    return actual == expected


def _compare(observation: dict, case) -> str | None:
    kind = observation.get('kind')
    if kind == 'failure':
        reason = observation.get('reason')
        if reason not in FAILURE_REASONS:
            raise _failure('CODE_RUNNER_INVALID_RESPONSE')
        return reason
    if isinstance(case, PythonReturnCase):
        if kind == 'raised':
            return 'unexpected_exception'
        if kind == 'returned' and 'value' in observation:
            return None if json_equal(observation['value'], case.expected) else 'value_mismatch'
    else:
        if kind == 'returned':
            return 'expected_exception'
        if kind == 'raised' and isinstance(observation.get('exception'), str):
            return None if observation['exception'] == case.raises else 'exception_mismatch'
    raise _failure('CODE_RUNNER_INVALID_RESPONSE')


async def _limited_read(stream, limit: int) -> bytes:
    data = bytearray()
    while chunk := await stream.read(4096):
        data.extend(chunk)
        if len(data) > limit:
            raise _failure('CODE_RUNNER_INVALID_RESPONSE')
    return bytes(data)


class DockerCodeRunner:
    """Host-side supervisor. Every input gets a fresh restricted container."""

    def __init__(self, *, image='moodle-lab-code-runner:latest', docker='docker', case_timeout=8.0):
        self.image = image
        self.docker = docker
        self.case_timeout = case_timeout
        self._gate = asyncio.Lock()

    async def close(self):
        pass

    async def ready(self):
        try:
            proc = await asyncio.create_subprocess_exec(
                self.docker, 'info', '--format', '{{json .SecurityOptions}}',
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            raw, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            if proc.returncode != 0 or not any('seccomp' in item and 'unconfined' not in item for item in json.loads(raw)):
                raise _failure()
            proc = await asyncio.create_subprocess_exec(
                self.docker, 'image', 'inspect', '--format', '{{.Id}}', self.image,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            raw, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            if proc.returncode != 0 or not raw.strip().startswith(b'sha256:'):
                raise _failure()
        except (OSError, ValueError, TypeError, TimeoutError):
            if 'proc' in locals() and proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise _failure() from None

    def _command(self, name):
        return [self.docker, 'run', '--rm', '--pull=never', '--name', name,
                '--network=none', '--read-only', '--user=65534:65534',
                '--cap-drop=ALL', '--security-opt=no-new-privileges',
                '--pids-limit=16', '--memory=128m', '--memory-swap=128m', '--cpus=1',
                '--ulimit', 'cpu=2:2', '--ulimit', 'nofile=64:64', '--ulimit', 'fsize=1048576:1048576',
                '--ipc=none', '--log-driver=none',
                '--tmpfs', '/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777',
                '--workdir=/tmp', '--entrypoint=/usr/local/bin/python', '-i', self.image,
                '-I', '-B', '-S', '/sandbox/code_harness.py']

    async def _cleanup(self, name):
        try:
            proc = await asyncio.create_subprocess_exec(self.docker, 'rm', '-f', name,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(proc.wait(), timeout=5)
        except (OSError, TimeoutError):
            if 'proc' in locals() and proc.returncode is None:
                proc.kill()
                await proc.wait()

    async def _observe(self, source, function, args):
        name, nonce = 'lab-code-check-' + secrets.token_hex(12), secrets.token_hex(16)
        # Never pass expected values, teacher prose, service secrets, or mounts.
        request = json.dumps({'source': source, 'function': function, 'args': args, 'nonce': nonce},
                             ensure_ascii=False, allow_nan=False).encode()
        proc, readers = None, []
        stdout = bytearray()
        ready = False

        async def read_stdout():
            nonlocal ready
            while chunk := await proc.stdout.read(4096):
                stdout.extend(chunk)
                if len(stdout) > MAX_RESPONSE_BYTES:
                    raise _failure('CODE_RUNNER_INVALID_RESPONSE')
                if not ready and b'\n' in stdout:
                    try:
                        ready = json.loads(stdout.split(b'\n', 1)[0]) == {'ready': nonce}
                    except ValueError:
                        pass

        try:
            proc = await asyncio.create_subprocess_exec(*self._command(name), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            readers = [asyncio.create_task(read_stdout()), asyncio.create_task(_limited_read(proc.stderr, MAX_RESPONSE_BYTES))]
            proc.stdin.write(request)
            await proc.stdin.drain()
            proc.stdin.close()
            try:
                await asyncio.wait_for(asyncio.gather(proc.wait(), *readers), timeout=self.case_timeout)
            except TimeoutError:
                if ready:
                    return {'kind': 'failure', 'reason': 'timeout'}
                raise _failure() from None
            if proc.returncode in (137, 152) and ready:
                return {'kind': 'failure', 'reason': 'resource_limit'}
            if proc.returncode != 0:
                raise _failure() from None
            try:
                lines = bytes(stdout).decode('utf-8').splitlines()
                if len(lines) != 2 or not ready:
                    raise ValueError()
                result = json.loads(lines[1], parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                if result.pop('nonce', None) != nonce or result.get('kind') not in ('returned', 'raised', 'failure'):
                    raise ValueError()
                allowed = {'kind', 'value'} if result['kind'] == 'returned' else {'kind', 'exception'} if result['kind'] == 'raised' else {'kind', 'reason'}
                if set(result) != allowed:
                    raise ValueError()
                return result
            except (ValueError, TypeError, AttributeError, UnicodeError):
                raise _failure('CODE_RUNNER_INVALID_RESPONSE') from None
        except (OSError, BrokenPipeError, ConnectionResetError):
            raise _failure() from None
        finally:
            for reader in readers:
                if not reader.done():
                    reader.cancel()
            if proc is not None and proc.returncode is None:
                proc.kill()
                await proc.wait()
            if readers:
                await asyncio.gather(*readers, return_exceptions=True)
            await asyncio.shield(self._cleanup(name))

    async def verify(self, source: str, verifications: list[PythonVerification]) -> list[VerificationSummary]:
        if not verifications:
            return []
        _validate_batch(source, verifications)
        async with self._gate:
            await self.ready()
            summaries = []
            for verification in verifications:
                failures = []
                for case in verification.cases:
                    reason = _compare(await self._observe(source, verification.function, case.args), case)
                    if reason is not None:
                        failures.append(reason)
                summaries.append(VerificationSummary(len(verification.cases) - len(failures), len(verification.cases), tuple(failures)))
            return summaries


class HttpCodeRunner:
    def __init__(self, url: str, token: str, *, client: httpx.AsyncClient | None = None):
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or len(token) < 32:
            raise _failure('CODE_RUNNER_CONFIGURATION')
        self.url = url.rstrip('/')
        self.token = token
        self.client = client or httpx.AsyncClient(trust_env=False)
        self._owns_client = client is None

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    async def verify(self, source: str, verifications: list[PythonVerification]) -> list[VerificationSummary]:
        if not verifications:
            return []
        _validate_batch(source, verifications)
        try:
            async with asyncio.timeout(300):
                async with self.client.stream('POST', self.url + '/verify',
                        headers={'X-Code-Runner-Token': self.token},
                        json={'source': source, 'verifications': [v.model_dump() for v in verifications]},
                        timeout=httpx.Timeout(300, connect=5)) as response:
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE_BYTES:
                            raise _failure('CODE_RUNNER_INVALID_RESPONSE')
                    if response.is_error:
                        raise _failure()
            payload = json.loads(data)
            if not isinstance(payload, dict) or set(payload) != {'results'} or len(payload['results']) != len(verifications):
                raise ValueError()
            result = []
            for row, verification in zip(payload['results'], verifications, strict=True):
                if (not isinstance(row, dict) or set(row) != {'passed', 'total', 'failures'}
                        or type(row['passed']) is not int or type(row['total']) is not int
                        or row['total'] != len(verification.cases) or not 0 <= row['passed'] <= row['total']
                        or not isinstance(row['failures'], list)
                        or len(row['failures']) != row['total'] - row['passed']
                        or any(reason not in FAILURE_REASONS for reason in row['failures'])):
                    raise ValueError()
                result.append(VerificationSummary(row['passed'], row['total'], tuple(row['failures'])))
            return result
        except (TimeoutError, httpx.HTTPError):
            raise _failure() from None
        except (ValueError, KeyError, TypeError):
            raise _failure('CODE_RUNNER_INVALID_RESPONSE') from None

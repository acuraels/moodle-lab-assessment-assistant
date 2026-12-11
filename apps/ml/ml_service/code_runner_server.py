"""Authenticated host-side Docker supervisor, separate from the ML container."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import secrets

from dotenv import dotenv_values
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError, model_validator
import uvicorn

from assessment_contract.schemas import PythonVerification, StrictModel
from ml_service.code_checks import DockerCodeRunner, MAX_CASES, MAX_SOURCE_BYTES
from ml_service.errors import EvaluationFailure


class CheckRequest(StrictModel):
    source: str = Field(min_length=1, max_length=MAX_SOURCE_BYTES)
    verifications: list[PythonVerification] = Field(min_length=1, max_length=50)

    @model_validator(mode='after')
    def bounded(self):
        if len(self.source.encode('utf-8')) > MAX_SOURCE_BYTES or sum(len(v.cases) for v in self.verifications) > MAX_CASES:
            raise ValueError('Request limit')
        return self


def create_app(*, runner=None, token=None):
    configured_token = os.environ.get('CODE_RUNNER_TOKEN', '') if token is None else token
    runner = runner or DockerCodeRunner(image=os.environ.get('CODE_RUNNER_IMAGE', 'moodle-lab-code-runner:latest'))
    gate = asyncio.Semaphore(1)

    @asynccontextmanager
    async def lifespan(app):
        if len(configured_token) < 32:
            raise RuntimeError('Set CODE_RUNNER_TOKEN to a secret of at least 32 characters')
        await runner.ready()
        yield
        await runner.close()

    app = FastAPI(title='Isolated code checks', lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    def authorized(request):
        return len(configured_token) >= 32 and secrets.compare_digest(
            request.headers.get('X-Code-Runner-Token', ''), configured_token)

    @app.get('/health')
    async def health():
        return {'status': 'ok'}

    @app.get('/ready')
    async def ready(request: Request):
        if not authorized(request):
            return JSONResponse({'error': 'unauthorized'}, status_code=401)
        try:
            await runner.ready()
        except EvaluationFailure:
            return JSONResponse({'error': 'CODE_RUNNER_UNAVAILABLE'}, status_code=503)
        return {'status': 'ok'}

    @app.post('/verify')
    async def verify(request: Request):
        if not authorized(request):
            return JSONResponse({'error': 'unauthorized'}, status_code=401)
        acquired = False
        try:
            body = bytearray()
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > 1024 * 1024:
                        return JSONResponse({'error': 'request_too_large'}, status_code=413)
            payload = CheckRequest.model_validate(json.loads(body))
            await asyncio.wait_for(gate.acquire(), timeout=5)
            acquired = True
            async with asyncio.timeout(240):
                results = await runner.verify(payload.source, payload.verifications)
            return {'results': [asdict(result) for result in results]}
        except (ValueError, ValidationError, TypeError, RecursionError):
            # Never include Pydantic messages: they may embed submitted source.
            return JSONResponse({'error': 'invalid_request'}, status_code=422)
        except (TimeoutError, EvaluationFailure):
            return JSONResponse({'error': 'CODE_RUNNER_UNAVAILABLE'}, status_code=503)
        finally:
            if acquired:
                gate.release()

    return app


app = create_app()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8002)
    parser.add_argument('--env-file', type=Path, help='Read only runner token/image from a private dotenv file')
    args = parser.parse_args()
    if args.env_file is not None:
        if not args.env_file.is_file():
            parser.error('Runner env file does not exist')
        values = dotenv_values(args.env_file, interpolate=False)
        for key in ('CODE_RUNNER_TOKEN', 'CODE_RUNNER_IMAGE'):
            if values.get(key) is not None:
                os.environ[key] = values[key]
    uvicorn.run(create_app(), host=args.host, port=args.port, workers=1, access_log=False)


if __name__ == '__main__':
    main()

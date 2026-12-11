"""Container-only harness. Never execute this module on the host with student code.

Expected answers and scores never enter this process. The host compares the
observed JSON return/exception. The restricted profile prevents introspection of
the harness; Docker is the OS isolation boundary.
"""
import builtins
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import math
import sys

# This directory is a trusted, read-only part of the dedicated image, not a
# submission directory or host mount. -I -S otherwise excludes the script path.
sys.path.insert(0, '/sandbox')
from code_policy import SAFE_BUILTIN_NAMES, validate_python_source


class OutputLimit(BaseException):
    pass


class BoundedDiscard(io.TextIOBase):
    def __init__(self):
        self.size = 0

    def write(self, text):
        self.size += len(text.encode('utf-8', errors='replace'))
        if self.size > 16384:
            raise OutputLimit()
        return len(text)

    def flush(self):
        pass


def validate_result(value, depth=0, budget=None):
    if budget is None:
        budget = [0]
    budget[0] += 1
    if depth > 8 or budget[0] > 1024:
        raise ValueError()
    if type(value) in (str, int, float, bool, type(None)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError()
        if isinstance(value, str) and len(value) > 16384:
            raise ValueError()
        return
    if type(value) is list:
        for item in value:
            validate_result(item, depth + 1, budget)
    elif type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError()
            validate_result(key, depth + 1, budget)
            validate_result(item, depth + 1, budget)
    else:
        raise ValueError()


def main():
    request = json.loads(sys.stdin.buffer.read(65537))
    nonce, source = request['nonce'], request['source']
    validate_python_source(source)
    output = sys.stdout
    output.write(json.dumps({'ready': nonce}) + '\n')
    output.flush()
    namespace = {'__builtins__': {name: getattr(builtins, name) for name in SAFE_BUILTIN_NAMES}}
    result = {'nonce': nonce}
    try:
        with redirect_stdout(BoundedDiscard()), redirect_stderr(BoundedDiscard()):
            exec(compile(source, '<student>', 'exec'), namespace, namespace)
            function = namespace.get(request['function'])
            if not callable(function):
                result.update(kind='failure', reason='missing_function')
            else:
                try:
                    value = function(*request['args'])
                except BaseException as exc:
                    if isinstance(exc, OutputLimit):
                        result.update(kind='failure', reason='output_limit')
                    else:
                        result.update(kind='raised', exception=type(exc).__name__)
                else:
                    try:
                        validate_result(value)
                        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
                        if len(encoded.encode('utf-8')) > 16384:
                            raise ValueError()
                    except (ValueError, TypeError, RecursionError, OverflowError):
                        result.update(kind='failure', reason='invalid_return')
                    else:
                        result.update(kind='returned', value=value)
    except OutputLimit:
        result.update(kind='failure', reason='output_limit')
    except BaseException:
        # Errors during module initialization aren't an expected function raise.
        result.update(kind='failure', reason='module_error')
    output.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + '\n')
    output.flush()


if __name__ == '__main__':
    main()

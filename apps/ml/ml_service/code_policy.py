"""A deliberately narrow Python profile, in addition to OS container isolation.

This policy is not a Python security sandbox. Student code still runs only in a
separate restricted container. Unsupported syntax fails closed before execution.
"""
import ast

MAX_SOURCE_BYTES = 32 * 1024
SAFE_BUILTIN_NAMES = (
    'abs', 'all', 'any', 'bool', 'chr', 'dict', 'divmod', 'enumerate', 'filter',
    'float', 'int', 'isinstance', 'iter', 'len', 'list', 'map', 'max', 'min',
    'next', 'ord', 'pow', 'print', 'range', 'reversed', 'round', 'set', 'sorted',
    'str', 'sum', 'tuple', 'zip',
    'Exception', 'ArithmeticError', 'LookupError', 'ValueError', 'TypeError',
    'IndexError', 'KeyError', 'ZeroDivisionError', 'OverflowError', 'AssertionError',
    'RuntimeError', 'NotImplementedError', 'RecursionError',
)
SAFE_METHODS = frozenset({
    'append', 'extend', 'insert', 'pop', 'remove', 'clear', 'copy', 'count',
    'index', 'sort', 'reverse', 'get', 'items', 'keys', 'values', 'update',
    'setdefault', 'add', 'discard', 'union', 'intersection', 'difference',
    'lower', 'upper', 'strip', 'lstrip', 'rstrip', 'split', 'rsplit', 'join',
    'replace', 'startswith', 'endswith', 'isdigit', 'isalpha', 'isalnum',
})
FORBIDDEN_NAMES = frozenset({
    'globals', 'locals', 'vars', 'dir', 'getattr', 'setattr', 'delattr', 'hasattr',
    'type', 'object', 'super', 'open', 'input', 'eval', 'exec', 'compile',
    'breakpoint', 'help', 'exit', 'quit', 'classmethod', 'staticmethod', 'property',
})
FORBIDDEN_NODES = (
    ast.Import, ast.ImportFrom, ast.ClassDef, ast.AsyncFunctionDef, ast.Await,
    ast.AsyncFor, ast.AsyncWith, ast.With, ast.Global, ast.Nonlocal, ast.Lambda,
    ast.Yield, ast.YieldFrom, ast.Match,
)


def validate_python_source(source: str) -> None:
    if not isinstance(source, str) or not source.strip() or len(source.encode('utf-8')) > MAX_SOURCE_BYTES:
        raise ValueError('source_size')
    try:
        tree = ast.parse(source, filename='<student>', mode='exec')
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ValueError('source_syntax') from None
    nodes = list(ast.walk(tree))
    if len(nodes) > 4000:
        raise ValueError('source_complexity')
    functions = {node.name for node in nodes if isinstance(node, ast.FunctionDef)}
    allowed_calls = functions | set(SAFE_BUILTIN_NAMES)
    for node in nodes:
        if isinstance(node, FORBIDDEN_NODES):
            raise ValueError('unsupported_syntax')
        if isinstance(node, ast.Name) and (node.id.startswith('__') or node.id in FORBIDDEN_NAMES):
            raise ValueError('unsupported_name')
        if isinstance(node, ast.FunctionDef):
            if node.name.startswith('__') or node.name in FORBIDDEN_NAMES or node.decorator_list:
                raise ValueError('unsupported_function')
        if isinstance(node, ast.Attribute):
            if node.attr not in SAFE_METHODS or not isinstance(node.ctx, ast.Load):
                raise ValueError('unsupported_attribute')
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id not in allowed_calls:
                    raise ValueError('unsupported_call')
            elif not isinstance(node.func, ast.Attribute):
                raise ValueError('unsupported_call')

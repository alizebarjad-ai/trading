"""AST scan and restricted execution sandbox for generated strategies (docs/07 §2-3)."""

from __future__ import annotations

import ast
import math
import multiprocessing
from typing import Any

ALLOWED_IMPORTS = frozenset({"math"})
FORBIDDEN_NAMES = frozenset(
    {
        "open",
        "eval",
        "exec",
        "compile",
        "__import__",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "type",
        "object",
        "os",
        "sys",
        "subprocess",
        "socket",
        "pathlib",
        "requests",
        "httpx",
        "urllib",
        "shutil",
        "importlib",
        "pickle",
    }
)
FORBIDDEN_ATTRS = frozenset(
    {"__class__", "__bases__", "__subclasses__", "__globals__", "__builtins__", "__code__", "__loader__"}
)


class SandboxError(ValueError):
    """Raised when strategy code fails the AST scan or sandbox checks."""


def _safe_import(name: str, *args: Any, **kwargs: Any) -> Any:
    if name in ALLOWED_IMPORTS:
        return math
    raise SandboxError(f"import not allowed: {name}")


SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "divmod": divmod,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "pow": pow,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "True": True,
    "False": False,
    "None": None,
    "ValueError": ValueError,
    "Exception": Exception,
    "__import__": _safe_import,
    "__build_class__": __build_class__,
}


def scan_source(source: str) -> list[str]:
    """Return a list of violations. Empty means the source passes the AST scan."""
    violations: list[str] = []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"syntax error: {exc}"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_IMPORTS:
                    violations.append(f"import not allowed: {alias.name} (line {node.lineno})")
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".")[0]
            if module not in ALLOWED_IMPORTS:
                violations.append(f"import not allowed: {node.module} (line {node.lineno})")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            violations.append(f"forbidden name: {node.id} (line {node.lineno})")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            violations.append(f"forbidden attribute: {node.attr} (line {node.lineno})")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__") and node.attr.endswith("__"):
            violations.append(f"dunder attribute not allowed: {node.attr} (line {node.lineno})")
    return violations


def compile_strategy(source: str) -> type[Any]:
    """AST-scan and compile generated strategy code; return its TradingStrategy class."""
    violations = scan_source(source)
    if violations:
        raise SandboxError("; ".join(violations))
    namespace: dict[str, Any] = {
        "__builtins__": SAFE_BUILTINS,
        "__name__": "generated_strategy",
        "math": math,
    }
    try:
        exec(compile(source, "<generated_strategy>", "exec"), namespace, namespace)
    except Exception as exc:  # pragma: no cover - defensive
        raise SandboxError(f"strategy compile failed: {type(exc).__name__}: {exc}") from exc
    cls = namespace.get("TradingStrategy")
    if not isinstance(cls, type):
        raise SandboxError("TradingStrategy class not found")
    return cls


def instantiate_strategy(source: str, params: dict[str, Any]) -> Any:
    cls = compile_strategy(source)
    try:
        return cls(params)
    except Exception as exc:
        raise SandboxError(f"strategy init failed: {type(exc).__name__}: {exc}") from exc


def _worker(
    source: str, params: dict[str, Any], ctx: dict[str, Any], queue: multiprocessing.Queue[Any]
) -> None:
    try:
        cls = compile_strategy(source)
        strategy = cls(params)
        result = strategy.on_bar(ctx)
        queue.put(("ok", result))
    except Exception as exc:  # pragma: no cover - child process
        queue.put(("error", f"{type(exc).__name__}: {exc}"))


def run_strategy_bar(
    source: str, params: dict[str, Any], ctx: dict[str, Any], *, timeout_s: float = 5.0
) -> Any:
    """Execute one strategy bar in a separate process with a hard timeout."""
    queue: multiprocessing.Queue[Any] = multiprocessing.Queue()
    proc = multiprocessing.Process(target=_worker, args=(source, params, ctx, queue), daemon=True)
    proc.start()
    proc.join(timeout_s)
    if proc.is_alive():
        proc.terminate()
        proc.join()
        raise SandboxError("strategy execution timed out")
    if queue.empty():
        raise SandboxError("strategy process produced no result")
    status, payload = queue.get()
    if status != "ok":
        raise SandboxError(str(payload))
    return payload

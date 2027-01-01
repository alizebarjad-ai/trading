"""AST-scanned, process-isolated execution for deterministic strategy templates."""

from __future__ import annotations

import ast
import contextlib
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
    """Return AST violations; an empty list means the source is allowlisted."""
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
    """AST-scan and compile approved generated strategy code."""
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
    except Exception as exc:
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


def _single_bar_worker(
    source: str,
    params: dict[str, Any],
    context: dict[str, Any],
    connection: Any,
) -> None:
    try:
        strategy = instantiate_strategy(source, params)
        connection.send(("ok", strategy.on_bar(context)))
    except Exception as exc:
        with contextlib.suppress(BrokenPipeError, EOFError, OSError):
            connection.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        connection.close()


def run_strategy_bar(
    source: str,
    params: dict[str, Any],
    context: dict[str, Any],
    *,
    timeout_s: float = 5.0,
) -> Any:
    """Execute one strategy bar in a separate process with a hard timeout."""
    violations = scan_source(source)
    if violations:
        raise SandboxError("; ".join(violations))
    process_context = multiprocessing.get_context("spawn")
    parent, child = process_context.Pipe(duplex=False)
    process = process_context.Process(
        target=_single_bar_worker,
        args=(source, params, context, child),
        daemon=True,
    )
    process.start()
    child.close()
    try:
        if not parent.poll(timeout_s):
            process.terminate()
            process.join()
            raise SandboxError("strategy execution timed out")
        status, payload = parent.recv()
    except EOFError as exc:
        raise SandboxError("strategy process exited without a result") from exc
    finally:
        parent.close()
    process.join(timeout=1.0)
    if process.is_alive():
        process.terminate()
        process.join()
        raise SandboxError("strategy process did not exit cleanly")
    if status != "ok":
        raise SandboxError(str(payload))
    return payload


def _sequence_worker(
    source: str,
    params: dict[str, Any],
    bars: list[dict[str, Any]],
    session_context: dict[str, Any] | None,
    connection: Any,
) -> None:
    try:
        strategy = instantiate_strategy(source, params)
        closes: list[float] = []
        highs: list[float] = []
        lows: list[float] = []
        opens: list[float] = []
        volumes: list[float | None] = []
        timestamps: list[float] = []
        state: dict[str, Any] = {}
        result: Any = None
        for index, bar in enumerate(bars):
            closes.append(bar["close"])
            highs.append(bar["high"])
            lows.append(bar["low"])
            opens.append(bar["open"])
            volumes.append(bar["volume"])
            timestamps.append(bar["timestamp"])
            context: dict[str, Any] = {
                "symbol": "",
                "index": index,
                "closes": closes,
                "highs": highs,
                "lows": lows,
                "opens": opens,
                "volumes": volumes,
                "timestamps": timestamps,
                "state": state,
                "in_position": False,
                "side": None,
                "bars_held": 0,
            }
            if index == len(bars) - 1 and session_context is not None:
                context["session_context"] = session_context
                context["adr"] = session_context.get("adr")
            current = strategy.on_bar(context)
            if index == len(bars) - 1:
                result = current
        if result is not None and not isinstance(result, dict):
            raise SandboxError("strategy on_bar must return a mapping or None")
        connection.send(("ok", result))
    except Exception as exc:
        with contextlib.suppress(BrokenPipeError, EOFError, OSError):
            connection.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        connection.close()


def run_strategy_sequence(
    source: str,
    params: dict[str, Any],
    bars: list[dict[str, Any]],
    *,
    session_context: dict[str, Any] | None = None,
    timeout_s: float = 3.0,
) -> Any:
    """Warm a strategy on visible bars and return only the latest closed-bar output.

    No positions, fills, PnL, risk sizing, or orders are simulated. Historical bars
    are supplied only to initialize causal indicator state for one current analysis.
    """
    if not bars:
        raise SandboxError("strategy runtime requires at least one visible bar")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be positive and finite")
    violations = scan_source(source)
    if violations:
        raise SandboxError("; ".join(violations))
    process_context = multiprocessing.get_context("spawn")
    parent, child = process_context.Pipe(duplex=False)
    process = process_context.Process(
        target=_sequence_worker,
        args=(source, params, bars, session_context, child),
        daemon=True,
    )
    process.start()
    child.close()
    try:
        if not parent.poll(timeout_s):
            process.terminate()
            process.join()
            raise SandboxError("strategy sequence timed out")
        status, payload = parent.recv()
    except EOFError as exc:
        raise SandboxError("strategy process exited without a result") from exc
    finally:
        parent.close()
    process.join(timeout=1.0)
    if process.is_alive():
        process.terminate()
        process.join()
        raise SandboxError("strategy process did not exit cleanly")
    if status != "ok":
        raise SandboxError(str(payload))
    return payload

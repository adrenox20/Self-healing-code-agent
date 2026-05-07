"""AST fault localization for narrow LLM-ready context windows."""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from pathlib import Path
import py_compile
import time
from typing import Any

from self_healing_agent.error_interception import ErrorEvent


@dataclass(slots=True)
class FaultContext:
    """Surgical context around a failing stack frame."""

    file_path: str
    line_no: int
    error_type: str
    message: str
    function_name: str | None
    function_signature: str | None
    ast_snippet: str
    line_window: str
    assignments_in_scope: dict[str, str] = field(default_factory=dict)
    local_variable_types: dict[str, str] = field(default_factory=dict)
    static_warnings: list[str] = field(default_factory=list)
    callers: list[str] = field(default_factory=list)
    similar_past_fixes: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0

    def to_jsonable(self) -> dict[str, Any]:
        """Return JSON-compatible fault context."""

        return asdict(self)


class FaultLocalizer:
    """Finds the precise AST node/function for a file and line number."""

    def __init__(self, context_radius: int = 15, max_snippet_chars: int = 5000) -> None:
        self.context_radius = context_radius
        self.max_snippet_chars = max_snippet_chars

    def localize(self, file_path: str | Path, line_no: int, event: ErrorEvent | None = None) -> FaultContext:
        """Parse a Python source file and return a narrow ``FaultContext``."""

        start = time.perf_counter()
        path = Path(file_path)
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        tree = ast.parse(source, filename=str(path))
        enclosing = _smallest_enclosing_function(tree, line_no)
        target = _smallest_enclosing_node(tree, line_no)
        node = enclosing or target
        snippet = ast.get_source_segment(source, node) if node is not None else None
        if snippet is None:
            snippet = _line_window(lines, line_no, self.context_radius)
        snippet = snippet[: self.max_snippet_chars]
        signature = _signature(source, enclosing)
        warnings = _static_warnings(path)
        assignments = _assignments_in_scope(source, enclosing, line_no)
        callers = _callers(tree, enclosing.name if enclosing else None)
        context = FaultContext(
            file_path=str(path),
            line_no=line_no,
            error_type=event.error_type if event else "UnknownError",
            message=event.message if event else "",
            function_name=enclosing.name if enclosing else None,
            function_signature=signature,
            ast_snippet=snippet,
            line_window=_line_window(lines, line_no, self.context_radius),
            assignments_in_scope=assignments,
            local_variable_types=_local_types(event),
            static_warnings=warnings,
            callers=callers,
            elapsed_ms=(time.perf_counter() - start) * 1000,
        )
        return context


def _smallest_enclosing_function(tree: ast.AST, line_no: int) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    matches: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _contains(node, line_no):
            matches.append(node)
    return min(matches, key=lambda node: (node.end_lineno or node.lineno) - node.lineno, default=None)


def _smallest_enclosing_node(tree: ast.AST, line_no: int) -> ast.AST | None:
    matches = [node for node in ast.walk(tree) if _contains(node, line_no)]
    return min(
        matches,
        key=lambda node: (getattr(node, "end_lineno", getattr(node, "lineno", 0)) or 0) - getattr(node, "lineno", 0),
        default=None,
    )


def _contains(node: ast.AST, line_no: int) -> bool:
    start = getattr(node, "lineno", None)
    end = getattr(node, "end_lineno", start)
    return start is not None and end is not None and start <= line_no <= end


def _signature(source: str, node: ast.FunctionDef | ast.AsyncFunctionDef | None) -> str | None:
    if node is None:
        return None
    segment = ast.get_source_segment(source, node)
    if not segment:
        return None
    return segment.split(":", 1)[0] + ":"


def _line_window(lines: list[str], line_no: int, radius: int) -> str:
    start = max(1, line_no - radius)
    end = min(len(lines), line_no + radius)
    return "\n".join(f"{idx}: {lines[idx - 1]}" for idx in range(start, end + 1))


def _assignments_in_scope(source: str, function: ast.AST | None, line_no: int) -> dict[str, str]:
    if function is None:
        return {}
    assignments: dict[str, str] = {}
    for node in ast.walk(function):
        if getattr(node, "lineno", line_no + 1) > line_no:
            continue
        targets: list[ast.AST] = []
        value: ast.AST | None = None
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        elif isinstance(node, ast.AugAssign):
            targets = [node.target]
            value = node.value
        for target in targets:
            for name in _target_names(target):
                assignments[name] = ast.get_source_segment(source, value) if value is not None else "None"
    return assignments


def _target_names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        names: list[str] = []
        for elt in node.elts:
            names.extend(_target_names(elt))
        return names
    return []


def _static_warnings(path: Path) -> list[str]:
    warnings: list[str] = []
    try:
        py_compile.compile(str(path), doraise=True)
    except py_compile.PyCompileError as exc:
        warnings.append(str(exc))
    return warnings


def _local_types(event: ErrorEvent | None) -> dict[str, str]:
    if event is None:
        return {}
    return {name: _guess_repr_type(value) for name, value in event.locals_snapshot.items()}


def _guess_repr_type(rendered: str) -> str:
    if rendered.startswith("'") or rendered.startswith('"'):
        return "str"
    if rendered in {"True", "False"}:
        return "bool"
    if rendered == "None":
        return "NoneType"
    if rendered.startswith("["):
        return "list"
    if rendered.startswith("{"):
        return "dict"
    if rendered.startswith("("):
        return "tuple"
    try:
        int(rendered)
        return "int"
    except ValueError:
        return "unknown"


def _callers(tree: ast.AST, function_name: str | None) -> list[str]:
    if not function_name:
        return []
    callers: set[str] = set()
    for function in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        if function.name == function_name:
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == function_name:
                callers.add(function.name)
    return sorted(callers)

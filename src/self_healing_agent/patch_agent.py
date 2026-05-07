"""Patch proposal, validation, and reflexion helpers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import difflib
from pathlib import Path
import re
from typing import Any

from self_healing_agent.fault_localizer import FaultContext


@dataclass(slots=True)
class Patch:
    """Structured patch object returned by the repair agent."""

    file_path: str
    original_code: str
    fixed_code: str
    explanation: str
    confidence_score: float
    affected_tests: list[str] = field(default_factory=list)

    def unified_diff(self) -> str:
        """Generate a proper unified diff."""

        return "".join(
            difflib.unified_diff(
                self.original_code.splitlines(keepends=True),
                self.fixed_code.splitlines(keepends=True),
                fromfile=f"a/{self.file_path}",
                tofile=f"b/{self.file_path}",
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PatchApplyError(RuntimeError):
    """Raised when a patch is unsafe or does not match the target file."""


@dataclass(slots=True)
class ReflexionMemory:
    """Stores repair attempts and outcomes for same-session learning."""

    attempts: list[dict[str, Any]] = field(default_factory=list)

    def record(self, error: FaultContext, patch: Patch, test_result: Any) -> None:
        self.attempts.append(
            {"error": error.to_jsonable(), "patch": patch.to_dict(), "test_result": str(test_result)}
        )

    def recent_failures(self, limit: int = 3) -> list[dict[str, Any]]:
        return self.attempts[-limit:]


class PatchAgent:
    """Deterministic local patch agent with LLM-ready prompt construction.

    The class exposes the same structured contract an LLM tool-calling agent would use,
    but includes conservative heuristics so the project works without API keys.
    """

    def __init__(self) -> None:
        self.memory = ReflexionMemory()

    def build_prompt(self, fault: FaultContext) -> str:
        """Build the structured debugger prompt for an LLM backend."""

        return (
            "You are an expert Python debugger. Return only a Patch object with fields "
            "original_code, fixed_code, explanation, confidence_score, affected_tests.\n\n"
            f"Error: {fault.error_type}: {fault.message}\n"
            f"File: {fault.file_path}:{fault.line_no}\n"
            f"Function: {fault.function_signature}\n"
            f"AST snippet:\n{fault.ast_snippet}\n"
            f"Static warnings: {fault.static_warnings}\n"
            f"Recent failed attempts: {self.memory.recent_failures()}\n"
        )

    def propose_patch(self, fault: FaultContext) -> Patch:
        """Create a conservative patch for common beginner bug classes."""

        original = fault.ast_snippet
        fixed = original
        explanation = "No safe automatic edit was identified; emitted a low-confidence no-op patch."
        confidence = 0.1

        if fault.error_type == "KeyError":
            key = _quoted_message(fault.message)
            fixed_candidate = _replace_index_with_get(original, key)
            if fixed_candidate != original:
                fixed = fixed_candidate
                explanation = "Replaced direct dictionary indexing with .get(...) for the missing key."
                confidence = 0.72
        elif fault.error_type == "AttributeError" and "NoneType" in fault.message:
            fixed_candidate = _guard_none_attribute(original)
            if fixed_candidate != original:
                fixed = fixed_candidate
                explanation = "Added a None guard before attribute access."
                confidence = 0.65
        elif fault.error_type == "IndexError":
            fixed_candidate = _guard_simple_index(original)
            if fixed_candidate != original:
                fixed = fixed_candidate
                explanation = "Guarded a simple list index against out-of-range access."
                confidence = 0.62
        elif fault.error_type == "NameError" and "not defined" in fault.message:
            fixed = _add_missing_import(original, fault.message)
            if fixed != original:
                explanation = "Added a missing import inferred from the NameError."
                confidence = 0.58

        return Patch(
            file_path=fault.file_path,
            original_code=original,
            fixed_code=fixed,
            explanation=explanation,
            confidence_score=confidence,
            affected_tests=[],
        )

    def apply_patch(self, patch: Patch) -> None:
        """Apply a patch only if ``original_code`` exactly matches the file."""

        path = Path(patch.file_path)
        source = path.read_text(encoding="utf-8")
        if patch.original_code not in source:
            raise PatchApplyError("Patch original_code does not match target file; rejecting unsafe patch")
        path.write_text(source.replace(patch.original_code, patch.fixed_code, 1), encoding="utf-8")


def _quoted_message(message: str) -> str | None:
    match = re.search(r"['\"]([^'\"]+)['\"]", message)
    return match.group(1) if match else None


def _replace_index_with_get(source: str, key: str | None) -> str:
    if not key:
        return source
    return re.sub(rf"(\b\w+\b)\[['\"]{re.escape(key)}['\"]\]", rf"\1.get('{key}')", source, count=1)


def _guard_none_attribute(source: str) -> str:
    match = re.search(r"return\s+(\w+)\.(\w+)", source)
    if not match:
        return source
    name, attr = match.groups()
    return source.replace(f"return {name}.{attr}", f"return None if {name} is None else {name}.{attr}", 1)


def _guard_simple_index(source: str) -> str:
    match = re.search(r"return\s+(\w+)\[(\d+)\]", source)
    if not match:
        return source
    name, index = match.groups()
    return source.replace(f"return {name}[{index}]", f"return {name}[{index}] if len({name}) > {index} else None", 1)


def _add_missing_import(source: str, message: str) -> str:
    match = re.search(r"name ['\"](\w+)['\"] is not defined", message)
    if not match:
        return source
    name = match.group(1)
    common_imports = {"json": "import json", "Path": "from pathlib import Path", "datetime": "from datetime import datetime"}
    import_line = common_imports.get(name)
    if import_line is None or import_line in source:
        return source
    return import_line + "\n" + source

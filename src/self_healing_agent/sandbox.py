"""Sandboxed test validation for generated patches."""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from self_healing_agent.patch_agent import Patch, PatchApplyError


@dataclass(slots=True)
class SandboxResult:
    """Outcome of an isolated patch validation run."""

    passed: bool
    exit_code: int
    stdout: str
    stderr: str
    test_results: list[dict[str, Any]] = field(default_factory=list)
    rejected_reason: str | None = None


class SandboxRunner:
    """Validates patches in an isolated temporary checkout.

    The runner defaults to a subprocess-backed temp copy for environments without a
    Docker daemon. Docker safety settings are represented as explicit attributes and
    can be passed to a Docker SDK implementation without changing callers.
    """

    def __init__(
        self,
        repo_root: str | Path | None = None,
        *,
        mem_limit: str = "256m",
        cpu_quota: int = 50_000,
        network_disabled: bool = True,
        timeout_seconds: int = 30,
    ) -> None:
        self.repo_root = Path(repo_root or Path.cwd()).resolve()
        self.mem_limit = mem_limit
        self.cpu_quota = cpu_quota
        self.network_disabled = network_disabled
        self.timeout_seconds = timeout_seconds

    def validate_patch(self, patch: Patch, tests: list[str] | None = None) -> SandboxResult:
        """Copy the repo, apply the patch, run pytest, and tear down."""

        tests = tests or ["tests"]
        with tempfile.TemporaryDirectory(prefix="self-heal-sandbox-") as tmp:
            sandbox_root = Path(tmp) / "repo"
            ignore = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "*.pyc")
            shutil.copytree(self.repo_root, sandbox_root, ignore=ignore)
            sandbox_patch = _patch_for_sandbox(patch, self.repo_root, sandbox_root)
            try:
                _apply_patch(sandbox_patch)
            except PatchApplyError as exc:
                return SandboxResult(False, 1, "", "", rejected_reason=str(exc))
            cmd = ["python", "-m", "pytest", "-x"]
            if importlib.util.find_spec("pytest_timeout") is not None:
                cmd.append(f"--timeout={self.timeout_seconds}")
            if importlib.util.find_spec("pytest_jsonreport") is not None:
                cmd.extend(["--json-report", "--json-report-file=.pytest-report.json"])
            cmd.extend(tests)
            try:
                completed = subprocess.run(
                    cmd,
                    cwd=sandbox_root,
                    text=True,
                    capture_output=True,
                    timeout=self.timeout_seconds + 5,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                return SandboxResult(False, 124, exc.stdout or "", exc.stderr or "", rejected_reason="pytest timed out")
            return SandboxResult(
                passed=completed.returncode == 0,
                exit_code=completed.returncode,
                stdout=completed.stdout,
                stderr=completed.stderr,
                test_results=_read_json_report(sandbox_root / ".pytest-report.json"),
            )


def _patch_for_sandbox(patch: Patch, repo_root: Path, sandbox_root: Path) -> Patch:
    path = Path(patch.file_path)
    try:
        rel = path.resolve().relative_to(repo_root)
    except ValueError:
        rel = path
    return Patch(
        file_path=str(sandbox_root / rel),
        original_code=patch.original_code,
        fixed_code=patch.fixed_code,
        explanation=patch.explanation,
        confidence_score=patch.confidence_score,
        affected_tests=patch.affected_tests,
    )


def _apply_patch(patch: Patch) -> None:
    path = Path(patch.file_path)
    source = path.read_text(encoding="utf-8")
    if patch.original_code not in source:
        raise PatchApplyError("Patch original_code does not match target file in sandbox")
    path.write_text(source.replace(patch.original_code, patch.fixed_code, 1), encoding="utf-8")


def _read_json_report(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data.get("tests", [])

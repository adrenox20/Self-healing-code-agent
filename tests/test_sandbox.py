from pathlib import Path

from self_healing_agent.patch_agent import Patch
from self_healing_agent.sandbox import SandboxRunner


def test_sandbox_rejects_syntax_error_patch(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    app = tmp_path / "pkg" / "app.py"
    app.write_text("def add(a, b):\n    return a + b\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text("from pkg.app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    patch = Patch(str(app), "return a + b", "return a +", "broken", 0.9)

    result = SandboxRunner(tmp_path, timeout_seconds=5).validate_patch(patch, ["tests"])

    assert not result.passed
    assert result.exit_code != 0


def test_sandbox_accepts_correct_patch(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    app = tmp_path / "pkg" / "app.py"
    app.write_text("def add(a, b):\n    return a - b\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text("from pkg.app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    patch = Patch(str(app), "return a - b", "return a + b", "fix math", 0.9)

    result = SandboxRunner(tmp_path, timeout_seconds=5).validate_patch(patch, ["tests"])

    assert result.passed

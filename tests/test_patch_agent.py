from pathlib import Path

import pytest

from self_healing_agent.fault_localizer import FaultContext
from self_healing_agent.patch_agent import Patch, PatchAgent, PatchApplyError


def test_patch_agent_builds_structured_patch_for_key_error():
    fault = FaultContext(
        file_path="app.py",
        line_no=2,
        error_type="KeyError",
        message="'name'",
        function_name="read",
        function_signature="def read(data):",
        ast_snippet="def read(data):\n    return data['name']\n",
        line_window="",
    )

    patch = PatchAgent().propose_patch(fault)

    assert "data.get('name')" in patch.fixed_code
    assert patch.confidence_score >= 0.7
    assert patch.unified_diff().startswith("--- a/app.py")


def test_apply_patch_rejects_mismatched_original_code(tmp_path: Path):
    target = tmp_path / "app.py"
    target.write_text("def f():\n    return 1\n")
    patch = Patch(str(target), "missing", "fixed", "unsafe", 0.9)

    with pytest.raises(PatchApplyError):
        PatchAgent().apply_patch(patch)

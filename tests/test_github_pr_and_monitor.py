from pathlib import Path

from self_healing_agent.error_interception import ErrorEvent
from self_healing_agent.github_pr import PullRequestPlanner
from self_healing_agent.monitor import PatchOutcome, ProductionMonitor, MonitorDashboard
from self_healing_agent.patch_agent import Patch
from self_healing_agent.sandbox import SandboxResult


def test_pull_request_plan_contains_safety_metadata(tmp_path: Path):
    error = ErrorEvent("app.py", 10, "broken", "TypeError", "bad type", full_trace="trace")
    patch = Patch("app.py", "old", "new", "fixed type mismatch", 0.9)
    result = SandboxResult(True, 0, "ok", "")

    plan = PullRequestPlanner(tmp_path).build_plan(error, patch, result, ci_passed=True)

    assert plan.branch_name.startswith("autofix/")
    assert "TypeError" in plan.title
    assert "pytest output" in plan.body
    assert plan.labels == ["autofix"]
    assert plan.auto_merge_to_staging is True


def test_monitor_detects_regression_and_renders_dashboard():
    monitor = ProductionMonitor(regression_threshold=2)
    event = ErrorEvent("app.py", 1, "f", "KeyError", "'x'")
    monitor.record_outcome(PatchOutcome("p1", "KeyError", "app.py", True, True, True))
    monitor.observe_error(event, patch_id="p1")
    monitor.observe_error(event, patch_id="p1")

    assert monitor.detect_regression("p1", "KeyError", "app.py") is True
    signal = monitor.build_revert_pr_signal("p1", reviewer="alice")
    assert signal["label"] == "autofix-regression"
    dashboard = MonitorDashboard(monitor).render_text()
    assert "Patches merged: 1" in dashboard
    assert "Regression rate: 100.00%" in dashboard

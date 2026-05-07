"""Production monitor and post-merge regression feedback loop."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
import time
from typing import Any

from self_healing_agent.error_interception import ErrorEvent


@dataclass(slots=True)
class PatchOutcome:
    """Stored training record for future repair quality improvements."""

    patch_id: str
    error_type: str
    file_path: str
    attempted: bool
    tests_passed: bool
    merged: bool
    regressed: bool = False
    timestamp: float = field(default_factory=time.time)


class ProductionMonitor:
    """Tracks error-rate metrics and opens regression signals after merge."""

    def __init__(self, regression_threshold: int = 3) -> None:
        self.regression_threshold = regression_threshold
        self.error_rate_by_type: Counter[tuple[str, str]] = Counter()
        self.events_by_patch: dict[str, list[ErrorEvent]] = defaultdict(list)
        self.outcomes: list[PatchOutcome] = []
        self.recent_events: deque[ErrorEvent] = deque(maxlen=1000)

    def observe_error(self, event: ErrorEvent, patch_id: str | None = None) -> None:
        key = (event.error_type, event.file_path)
        self.error_rate_by_type[key] += 1
        self.recent_events.append(event)
        if patch_id:
            self.events_by_patch[patch_id].append(event)

    def record_outcome(self, outcome: PatchOutcome) -> None:
        self.outcomes.append(outcome)

    def detect_regression(self, patch_id: str, error_type: str, file_path: str) -> bool:
        matching = [
            event
            for event in self.events_by_patch.get(patch_id, [])
            if event.error_type == error_type and event.file_path == file_path
        ]
        regressed = len(matching) >= self.regression_threshold
        if regressed:
            for outcome in self.outcomes:
                if outcome.patch_id == patch_id:
                    outcome.regressed = True
        return regressed

    def build_revert_pr_signal(self, patch_id: str, reviewer: str | None = None) -> dict[str, Any]:
        """Return metadata a GitHub integration can use to open a revert PR."""

        return {
            "patch_id": patch_id,
            "label": "autofix-regression",
            "reviewer": reviewer,
            "title": f"Revert autofix regression {patch_id}",
        }

    def dashboard_snapshot(self) -> dict[str, Any]:
        total_attempted = sum(1 for outcome in self.outcomes if outcome.attempted)
        merged = sum(1 for outcome in self.outcomes if outcome.merged)
        regressed = sum(1 for outcome in self.outcomes if outcome.regressed)
        top_files = Counter(outcome.file_path for outcome in self.outcomes).most_common(10)
        return {
            "errors_detected": len(self.recent_events),
            "patches_attempted": total_attempted,
            "patches_merged": merged,
            "regression_rate": regressed / merged if merged else 0.0,
            "top_10_most_patched_files": top_files,
            "success_rate": merged / total_attempted if total_attempted else 0.0,
        }


class MonitorDashboard:
    """Tiny renderable dashboard adapter for FastAPI/Jinja2 or CLI demos."""

    def __init__(self, monitor: ProductionMonitor) -> None:
        self.monitor = monitor

    def render_text(self) -> str:
        snapshot = self.monitor.dashboard_snapshot()
        return (
            "Self-healing Agent Dashboard\n"
            f"Errors detected: {snapshot['errors_detected']}\n"
            f"Patches attempted: {snapshot['patches_attempted']}\n"
            f"Patches merged: {snapshot['patches_merged']}\n"
            f"Regression rate: {snapshot['regression_rate']:.2%}\n"
            f"Success rate: {snapshot['success_rate']:.2%}\n"
        )

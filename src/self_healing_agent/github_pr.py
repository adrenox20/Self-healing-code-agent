"""GitHub pull-request automation planning with least-privilege defaults."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import subprocess

from self_healing_agent.error_interception import ErrorEvent
from self_healing_agent.patch_agent import Patch
from self_healing_agent.sandbox import SandboxResult


@dataclass(slots=True)
class PullRequestPlan:
    """Reviewable PR metadata produced after a validated patch."""

    branch_name: str
    commit_message: str
    title: str
    body: str
    labels: list[str] = field(default_factory=lambda: ["autofix"])
    reviewers: list[str] = field(default_factory=list)
    auto_merge_to_staging: bool = False


class PullRequestPlanner:
    """Creates branch, commit, and PR body metadata without requiring admin scopes."""

    def __init__(self, repo_root: str | Path | None = None) -> None:
        self.repo_root = Path(repo_root or Path.cwd())

    def build_plan(
        self,
        error: ErrorEvent,
        patch: Patch,
        result: SandboxResult,
        *,
        ci_passed: bool = False,
    ) -> PullRequestPlan:
        error_hash = hashlib.sha1(f"{error.error_type}:{error.file_path}:{error.line_no}".encode()).hexdigest()[:10]
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        branch = f"autofix/{error_hash}/{timestamp}"
        commit = f"autofix: repair {error.error_type} in {Path(error.file_path).name}\n\n{patch.explanation}"
        reviewer = self.last_human_committer(error.file_path)
        title = f"Autofix {error.error_type} in {Path(error.file_path).name}"
        body = render_pr_body(error, patch, result)
        return PullRequestPlan(
            branch_name=branch,
            commit_message=commit,
            title=title,
            body=body,
            reviewers=[reviewer] if reviewer else [],
            auto_merge_to_staging=ci_passed and patch.confidence_score > 0.85 and result.passed,
        )

    def last_human_committer(self, file_path: str | Path) -> str | None:
        """Return the most recent non-bot author for reviewer assignment."""

        try:
            completed = subprocess.run(
                ["git", "log", "--follow", "--format=%an", "--", str(file_path)],
                cwd=self.repo_root,
                text=True,
                capture_output=True,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        for line in completed.stdout.splitlines():
            author = line.strip()
            if author and "bot" not in author.lower():
                return author
        return None


def render_pr_body(error: ErrorEvent, patch: Patch, result: SandboxResult) -> str:
    """Render structured Markdown for the GitHub REST API."""

    stdout = result.stdout[-8000:]
    stderr = result.stderr[-4000:]
    return f"""## Autofix summary

- **Error:** `{error.error_type}` in `{error.file_path}:{error.line_no}`
- **Message:** {error.message}
- **Confidence:** {patch.confidence_score:.2f}
- **Tests passed:** {result.passed}

## Patch explanation

{patch.explanation}

## Unified diff

```diff
{patch.unified_diff()}
```

## Traceback

```text
{error.full_trace[-6000:]}
```

<details>
<summary>pytest output</summary>

```text
STDOUT:
{stdout}

STDERR:
{stderr}
```
</details>
"""

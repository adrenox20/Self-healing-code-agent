# Self-healing Code Agent

A runtime-introspective Python agent prototype that closes the loop from production/test failure to localized fault context, patch proposal, isolated validation, and pull-request metadata.

## What is included

- **Error interception layer**: `sys.excepthook` integration and pytest failure capture into typed `ErrorEvent` payloads.
- **AST fault localizer**: narrow `FaultContext` JSON from a file + line number, including enclosing function, scoped assignments, callers, and static warnings.
- **Patch generation agent**: structured `Patch` objects with guarded application that validates `original_code` before touching a file.
- **Sandbox runner**: isolated temp-worktree pytest validation with subprocess fallback and Docker configuration metadata.
- **GitHub PR automation**: deterministic branch names, commit messages, PR body rendering, labels, reviewer hints, and safety gates.
- **Production monitor loop**: in-memory metrics/events for post-merge regression detection and dashboard snapshots.

## Quick start

```bash
python -m pip install -e '.[dev]'
pytest
```

## Minimal flow

```python
from self_healing_agent import ErrorEvent, FaultLocalizer, PatchAgent, SandboxRunner

error = ErrorEvent.from_exception(exc_type, exc, traceback)
fault = FaultLocalizer().localize(error.file_path, error.line_no, error)
patch = PatchAgent().propose_patch(fault)
result = SandboxRunner().validate_patch(patch, tests=["tests"])
```

This repository intentionally defaults to safe local execution. Networked GitHub and Docker integrations are represented behind narrow interfaces so they can be enabled with least-privilege credentials in a real deployment.

"""Runtime and pytest error interception primitives.

The module avoids normal logging for the critical path because logging handlers can be
suppressed by application configuration. Events are emitted directly to an in-memory
stream object or any object exposing ``xadd``/``append``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import sys
import time
import traceback as traceback_module
from types import TracebackType
from typing import Any, Callable


@dataclass(slots=True)
class ErrorEvent:
    """Typed crash payload consumed by the repair loop."""

    file_path: str
    line_no: int
    function_name: str
    error_type: str
    message: str
    locals_snapshot: dict[str, str] = field(default_factory=dict)
    full_trace: str = ""
    timestamp: float = field(default_factory=time.time)
    test_nodeid: str | None = None

    @classmethod
    def from_exception(
        cls,
        exc_type: type[BaseException],
        exc_value: BaseException,
        tb: TracebackType | None,
        *,
        test_nodeid: str | None = None,
    ) -> "ErrorEvent":
        """Build an event from a live exception and traceback."""

        frames = traceback_module.extract_tb(tb) if tb else []
        frame_summary = frames[-1] if frames else None
        live_frame = _last_traceback_frame(tb)
        locals_snapshot = _safe_locals(live_frame.f_locals if live_frame else {})
        return cls(
            file_path=os.path.abspath(frame_summary.filename) if frame_summary else "<unknown>",
            line_no=frame_summary.lineno if frame_summary else 0,
            function_name=frame_summary.name if frame_summary else "<module>",
            error_type=exc_type.__name__,
            message=str(exc_value),
            locals_snapshot=locals_snapshot,
            full_trace="".join(traceback_module.format_exception(exc_type, exc_value, tb)),
            test_nodeid=test_nodeid,
        )

    def to_json(self) -> str:
        """Serialize the event as stable JSON for streams and queues."""

        return json.dumps(asdict(self), sort_keys=True)

    def to_dict(self) -> dict[str, Any]:
        """Return a plain dictionary representation."""

        return asdict(self)


class ExceptionInterceptor:
    """Installs ``sys.excepthook`` and emits structured crash events."""

    def __init__(self, sink: Any | None = None, stream_name: str = "self_healing_errors") -> None:
        self.sink = sink if sink is not None else []
        self.stream_name = stream_name
        self.previous_hook: Callable[..., Any] | None = None
        self._inside_hook = False

    def install(self) -> "ExceptionInterceptor":
        """Register the global exception hook."""

        if self.previous_hook is None:
            self.previous_hook = sys.excepthook
            sys.excepthook = self.handle_exception
        return self

    def uninstall(self) -> None:
        """Restore the hook that was active before installation."""

        if self.previous_hook is not None:
            sys.excepthook = self.previous_hook
            self.previous_hook = None

    def handle_exception(
        self, exc_type: type[BaseException], exc_value: BaseException, tb: TracebackType | None
    ) -> None:
        """Capture an exception without re-raising from inside the hook."""

        if self._inside_hook:
            return
        self._inside_hook = True
        try:
            event = ErrorEvent.from_exception(exc_type, exc_value, tb)
            emit_event(self.sink, self.stream_name, event)
        finally:
            self._inside_hook = False


class PytestFailurePlugin:
    """Small pytest plugin that captures failing test tracebacks."""

    def __init__(self, sink: Any | None = None, stream_name: str = "self_healing_errors") -> None:
        self.sink = sink if sink is not None else []
        self.stream_name = stream_name

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Pytest hook: emit an event for each test-call failure."""

        if getattr(report, "when", None) != "call" or not getattr(report, "failed", False):
            return
        longrepr = getattr(report, "longrepr", None)
        reprcrash = getattr(longrepr, "reprcrash", None)
        file_path = os.path.abspath(getattr(reprcrash, "path", "<unknown>"))
        line_no = int(getattr(reprcrash, "lineno", 0) or 0)
        message = str(getattr(reprcrash, "message", "test failed"))
        event = ErrorEvent(
            file_path=file_path,
            line_no=line_no,
            function_name=getattr(report, "location", [None, None, "<test>"])[2],
            error_type=message.split(":", 1)[0] if ":" in message else "AssertionError",
            message=message,
            full_trace=str(longrepr),
            test_nodeid=getattr(report, "nodeid", None),
        )
        emit_event(self.sink, self.stream_name, event)


def emit_event(sink: Any, stream_name: str, event: ErrorEvent) -> None:
    """Emit to Redis-like streams, list-like sinks, callables, or filesystem paths."""

    payload = event.to_dict()
    if hasattr(sink, "xadd"):
        sink.xadd(stream_name, {"payload": event.to_json()})
    elif hasattr(sink, "append"):
        sink.append(payload)
    elif callable(sink):
        sink(payload)
    elif isinstance(sink, (str, Path)):
        with Path(sink).open("a", encoding="utf-8") as handle:
            handle.write(event.to_json() + "\n")
    else:
        raise TypeError(f"Unsupported sink: {type(sink)!r}")


def _last_traceback_frame(tb: TracebackType | None):
    current = tb
    last = None
    while current is not None:
        last = current.tb_frame
        current = current.tb_next
    return last


def _safe_locals(locals_map: dict[str, Any]) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for key, value in locals_map.items():
        if key.startswith("__"):
            continue
        try:
            rendered = repr(value)
        except Exception:  # noqa: BLE001 - repr hooks can be user code; keep interception safe.
            rendered = f"<{type(value).__name__} repr failed>"
        snapshot[key] = rendered[:200]
    return snapshot


def capture_current_exception(sink: Any | None = None) -> ErrorEvent:
    """Utility for tests and integrations that call from inside an ``except`` block."""

    exc_type, exc_value, tb = sys.exc_info()
    if exc_type is None or exc_value is None:
        raise RuntimeError("capture_current_exception must be called from an except block")
    event = ErrorEvent.from_exception(exc_type, exc_value, tb)
    if sink is not None:
        emit_event(sink, "self_healing_errors", event)
    return event

from pathlib import Path

from self_healing_agent.error_interception import ErrorEvent
from self_healing_agent.fault_localizer import FaultLocalizer


def test_fault_localizer_returns_surgical_context_under_200ms(tmp_path: Path):
    source = """def helper(value):
    return value + 1


def broken(items):
    index = 5
    return items[index]


def caller():
    return broken([])
"""
    target = tmp_path / "sample.py"
    target.write_text(source)
    event = ErrorEvent(str(target), 7, "broken", "IndexError", "list index out of range", {"items": "[]"})

    context = FaultLocalizer().localize(target, 7, event)

    assert context.function_name == "broken"
    assert context.function_signature == "def broken(items):"
    assert "return items[index]" in context.ast_snippet
    assert context.assignments_in_scope["index"] == "5"
    assert context.local_variable_types["items"] == "list"
    assert context.callers == ["caller"]
    assert context.elapsed_ms < 200

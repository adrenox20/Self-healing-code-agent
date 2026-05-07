from self_healing_agent.error_interception import ExceptionInterceptor, capture_current_exception


def test_capture_exception_payload_has_frame_and_locals():
    sink = []
    try:
        value = 1
        _ = value / 0
    except ZeroDivisionError:
        event = capture_current_exception(sink)

    assert event.error_type == "ZeroDivisionError"
    assert event.line_no > 0
    assert "value" in event.locals_snapshot
    assert sink[0]["error_type"] == "ZeroDivisionError"


def test_exception_interceptor_emits_without_reraising():
    sink = []
    interceptor = ExceptionInterceptor(sink=sink)
    try:
        try:
            raise RuntimeError("boom")
        except RuntimeError as exc:
            interceptor.handle_exception(type(exc), exc, exc.__traceback__)
    finally:
        interceptor.uninstall()

    assert sink[0]["message"] == "boom"

import pytest
from app.services import remote_guard


@pytest.mark.parametrize("tool", ["pen", "eraser", "laser"])
def test_hover_is_valid_for_both_device_roles(tool):
    message = dict(type="tool-cursor", visible=True, tool=tool, x=0.3, y=0.8, color="#00c853")
    assert remote_guard.validate_control_message(message)
    assert remote_guard.validate_display_message(message)
    assert remote_guard.validate_control_message(dict(type="tool-cursor", visible=False))


@pytest.mark.parametrize("field,value", [("x", float("nan")), ("x", float("inf")), ("x", True), ("y", 1.1), ("x", -0.1), ("tool", "navigate"), ("color", "url(javascript:alert(1))"), ("visible", 1)])
def test_hover_rejects_invalid_payloads(field, value):
    message = dict(type="tool-cursor", visible=True, tool="laser", x=0.3, y=0.8, color="#00c853")
    message[field] = value
    assert not remote_guard.validate_control_message(message)
    assert not remote_guard.validate_display_message(message)

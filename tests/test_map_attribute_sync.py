"""The low-latency channel accepts presentation attributes, never HTML/code."""
import pytest
from app.services.remote_guard import validate_control_message, validate_display_message


def message(attrs, **extra):
    return dict(type="map-attrs", revision="17", updates=[dict(node=25, attrs=attrs)], **extra)


@pytest.mark.parametrize("attrs", [
    {"transform": "translate(12.2,0) scale(1.03)", "opacity": "0.5"},
    {"fill": "rgb(10, 20, 30)", "stroke": "#ffffff", "stroke-width": "0.4"},
    {"fill": None},
])
def test_only_controller_can_send_valid_presentation_updates(attrs):
    assert validate_control_message(message(attrs))
    assert not validate_display_message(message(attrs))


@pytest.mark.parametrize("attrs", [
    {"onclick": "alert(1)"}, {"href": "javascript:alert(1)"},
    {"style": "background:url(https://untrusted.test)"},
    {"fill": "url(https://untrusted.test)"}, {"transform": "translate(1);alert(1)"},
    {"d": "M0 0"}, {}, {"opacity": 1}, {"opacity": "0"*401},
])
def test_unsafe_attribute_update_is_rejected(attrs):
    assert not validate_control_message(message(attrs))


def test_bounds_and_snapshot_revision_are_validated():
    for bad in ["", "x"*61, "../x"]:
        m=message({"fill":"#fff"});m["revision"]=bad
        assert not validate_control_message(m)
    for bad in [True, -1, 50001, "25"]:
        m=message({"fill":"#fff"});m["updates"][0]["node"]=bad
        assert not validate_control_message(m)
    assert not validate_control_message(message({"fill":"#fff"}, html="<script>"))
    assert not validate_control_message(dict(type="dom-sync",regions={},mapRevision="bad revision"))

"""Tests never inherit the live machine's generated source-choice bindings."""
import os

import pytest

# Tests exercise the desktop (owner's own computer) launch unless a test turns public mode on itself (tests/test_security.py).
os.environ.pop('ELECTION_TERMINAL_PUBLIC', None)
os.environ.pop('FLY_APP_NAME', None)

from app.services import security as _security  # noqa: E402

_parse_ip = _security._parse_ip


def _parse_ip_in_tests(value):
    # Starlette's TestClient reports its peer as the host name "testclient", which is not an address. In-process test requests stand for the owner's own
    # computer; a test that needs a stranger sets an explicit client address or a forwarding header.
    return _parse_ip('127.0.0.1' if value == 'testclient' else value)


_security._parse_ip = _parse_ip_in_tests


@pytest.fixture(autouse=True)
def isolated_general_registry(monkeypatch,tmp_path):
    # Unit/read-only tests must not create the production network sidecar.
    monkeypatch.setenv('REMOTE_RELAY_ENABLED', '0')
    from app.services import us_general_results
    monkeypatch.setattr(us_general_results,'CONFIG',tmp_path/'no-production-bindings.json')
    from app.services import statewide_secondary
    monkeypatch.setattr(statewide_secondary,'CONFIG',tmp_path/'no-secondary-bindings.json')
    from app.services import official_legislative
    monkeypatch.setattr(official_legislative,'CONFIG',tmp_path/'no-official-legislative-bindings.json')
    from app.services import georgia_results
    monkeypatch.setattr(georgia_results,'CONFIG',tmp_path/'no-georgia-bindings.json')

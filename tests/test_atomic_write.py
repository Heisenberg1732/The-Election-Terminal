import json

import pytest

from ingestion.atomic_write import atomic_write_json


def test_atomic_write_json_writes_readable_file(tmp_path):
    path = tmp_path / "out.json"
    atomic_write_json(path, {"a": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}


def test_atomic_write_json_leaves_no_temp_file_behind(tmp_path):
    path = tmp_path / "out.json"
    atomic_write_json(path, {"a": 1})
    assert list(tmp_path.iterdir()) == [path]


def test_atomic_write_json_overwrites_existing_file(tmp_path):
    path = tmp_path / "out.json"
    atomic_write_json(path, {"a": 1})
    atomic_write_json(path, {"a": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 2}


def test_atomic_write_json_creates_parent_directories(tmp_path):
    path = tmp_path / "nested" / "out.json"
    atomic_write_json(path, {"a": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}


def test_atomic_write_json_preserves_prior_file_on_serialization_failure(tmp_path):
    # B06: a failed write (here, data that json can't serialize) must
    # never leave a truncated/partial file at the real destination path
    # -- the prior real file stays exactly as it was.
    path = tmp_path / "out.json"
    atomic_write_json(path, {"a": 1})

    class Unserializable:
        pass

    with pytest.raises(TypeError):
        atomic_write_json(path, {"a": Unserializable()})

    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert list(tmp_path.iterdir()) == [path]

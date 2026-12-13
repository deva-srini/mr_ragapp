from pathlib import Path

import pytest

from core.storage.object_store import LocalObjectStore, ObjectNotFoundError
from core.storage.sqlite import connect


@pytest.fixture
def store(tmp_path: Path) -> LocalObjectStore:
    return LocalObjectStore(tmp_path / "bucket")


def test_put_and_get_bytes_round_trip(store: LocalObjectStore) -> None:
    store.put_bytes("parsed/doc/v1/pages/001.json", b'{"page": 1}')

    assert store.get_bytes("parsed/doc/v1/pages/001.json") == b'{"page": 1}'
    assert store.exists("parsed/doc/v1/pages/001.json")


def test_missing_key_raises(store: LocalObjectStore) -> None:
    with pytest.raises(ObjectNotFoundError):
        store.get_bytes("nope.json")
    assert not store.exists("nope.json")


def test_list_returns_keys_under_prefix_sorted(store: LocalObjectStore) -> None:
    for key in ("parsed/a/2.json", "parsed/a/1.json", "parsed/b/1.json", "raw/x.pdf"):
        store.put_bytes(key, b"x")

    assert store.list("parsed/a/") == ["parsed/a/1.json", "parsed/a/2.json"]
    assert store.list("parsed/") == ["parsed/a/1.json", "parsed/a/2.json", "parsed/b/1.json"]


def test_files_round_trip(store: LocalObjectStore, tmp_path: Path) -> None:
    source = tmp_path / "snapshot.tar.zst"
    source.write_bytes(b"\x00\x01snapshot")

    store.put_file("indexes/v1.tar.zst", source)
    target = tmp_path / "out" / "v1.tar.zst"
    store.get_file("indexes/v1.tar.zst", target)

    assert target.read_bytes() == b"\x00\x01snapshot"


def test_delete_removes_object(store: LocalObjectStore) -> None:
    store.put_bytes("state/locks/ingestion.lock", b"run-1")

    store.delete("state/locks/ingestion.lock")

    assert not store.exists("state/locks/ingestion.lock")


@pytest.mark.parametrize("key", ["../escape.txt", "/abs/path", "a/../../b"])
def test_keys_cannot_escape_the_root(store: LocalObjectStore, key: str) -> None:
    with pytest.raises(ValueError):
        store.put_bytes(key, b"x")


def test_sqlite_connect_applies_ddl_and_returns_rows(tmp_path: Path) -> None:
    ddl = "CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, status TEXT);"

    with connect(tmp_path / "db" / "ingestion.db", ddl) as conn:
        conn.execute("INSERT INTO runs VALUES ('r1', 'running')")
    with connect(tmp_path / "db" / "ingestion.db", ddl) as conn:  # DDL is idempotent
        row = conn.execute("SELECT * FROM runs").fetchone()

    assert row["run_id"] == "r1"
    assert row["status"] == "running"


def test_factory_picks_backend_from_settings(tmp_path: Path) -> None:
    from core.config import Settings
    from core.storage.object_store import make_object_store

    local = make_object_store(Settings(data_dir=tmp_path))
    assert isinstance(local, LocalObjectStore)
    assert local.root == tmp_path / "bucket"
    with pytest.raises(ValueError):
        make_object_store(Settings(storage_backend="tigris", bucket_name=None))

"""Round trip against the real Tigris bucket. Opt-in: uv run pytest -m live"""

import uuid

import pytest

from core.config import load_settings
from core.storage.object_store import TigrisObjectStore

pytestmark = pytest.mark.live


def test_tigris_round_trip() -> None:
    settings = load_settings()
    if not settings.bucket_name:
        pytest.skip("BUCKET_NAME not set")
    store = TigrisObjectStore(settings.bucket_name)
    key = f"tests/{uuid.uuid4().hex}.txt"

    store.put_bytes(key, b"hello")
    try:
        assert store.exists(key)
        assert store.get_bytes(key) == b"hello"
        assert key in store.list("tests/")
    finally:
        store.delete(key)
    assert not store.exists(key)

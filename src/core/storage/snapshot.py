"""Index snapshots: a packed Chroma folder plus a manifest, shipped through the object store.
Each document has its own live index: `state/active/<doc_id>.json` holds its manifest
(spec §5.7, D-21)."""

import hashlib
import shutil
import tarfile
from pathlib import Path

from pydantic import BaseModel

ACTIVE_PREFIX = "state/active/"


class Manifest(BaseModel):
    index_version: str
    doc_id: str
    doc_version: str
    strategy: str
    embed_model: str
    chunk_count: int  # searched chunks
    parent_count: int = 0  # `hierarchical` parents (fetched by id, not searched)
    chromadb_version: str
    sha256: str
    run_id: str
    created_at: str


def active_pointer(doc_id: str) -> str:
    return f"{ACTIVE_PREFIX}{doc_id}.json"


def index_version_for(doc_id: str, strategy: str, run_id: str) -> str:
    return f"{doc_id}--{strategy}-{run_id}"


def snapshot_key(index_version: str) -> str:
    return f"indexes/{index_version}.tar.gz"


def manifest_key(index_version: str) -> str:
    return f"indexes/{index_version}.json"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def pack(index_dir: Path, archive: Path) -> str:
    """Pack `index_dir` as a .tar.gz with the folder's contents at the archive root."""
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(index_dir, arcname=".")
    return sha256_of(archive)


def unpack(archive: Path, target: Path, expected_sha256: str) -> Path:
    """Verify and unpack into a fresh `target` folder (replaced if it exists)."""
    actual = sha256_of(archive)
    if actual != expected_sha256:
        raise ValueError(f"snapshot checksum mismatch: {actual} != {expected_sha256}")
    staging = target.with_name(target.name + ".unpacking")
    shutil.rmtree(staging, ignore_errors=True)
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(staging, filter="data")
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    return target

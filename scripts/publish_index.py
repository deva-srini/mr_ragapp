"""Copy an index snapshot built locally to the production bucket (Tigris), so the deployed API
can load it once the document's pointer names it (spec §5.7).

Local ingestion writes `indexes/<index_version>.tar.gz` and `indexes/<index_version>.json` (the
manifest) to the local object store under `data/bucket/`. This script verifies the archive
against the manifest's sha256 and uploads both to the bucket named by `BUCKET_NAME`, using the
standard `AWS_*` variables. It never touches `state/active/`: the pointer only moves through
review (`ragapp ingest approve` / `activate` run with `STORAGE_BACKEND=tigris`).

    uv run python scripts/publish_index.py <index_version>
"""

import sys

from core.config import load_settings
from core.storage.object_store import LocalObjectStore, TigrisObjectStore
from core.storage.snapshot import Manifest, manifest_key, sha256_of, snapshot_key


def main(index_version: str) -> None:
    settings = load_settings()
    if not settings.bucket_name:
        sys.exit("BUCKET_NAME is not set; export the Tigris credentials first.")
    local = LocalObjectStore(settings.data_dir / "bucket")
    remote = TigrisObjectStore(settings.bucket_name)

    manifest = Manifest.model_validate_json(local.get_bytes(manifest_key(index_version)))
    archive = local.root / snapshot_key(index_version)
    actual = sha256_of(archive)
    if actual != manifest.sha256:
        sys.exit(f"checksum mismatch for {archive}: {actual} != {manifest.sha256}")

    remote.put_file(snapshot_key(index_version), archive)  # archive first, manifest last
    remote.put_bytes(manifest_key(index_version), manifest.model_dump_json().encode())
    if not remote.exists(snapshot_key(index_version)):
        sys.exit("upload finished but the snapshot is not visible in the bucket")
    print(f"published {index_version} ({manifest.chunk_count} chunks) to {settings.bucket_name}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])

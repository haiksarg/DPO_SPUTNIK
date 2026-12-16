import hashlib
import json
import os
import platform
import re
import subprocess
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile


def file_record(path: Path) -> dict:
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        size = os.fstat(source.fileno()).st_size
    return {"sha256": digest, "size_bytes": size}


def write_json(path: Path, payload: dict) -> None:
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def environment() -> dict:
    root = Path(__file__).resolve().parents[2]
    source = {"git_commit": None, "git_dirty": None}
    try:
        repo = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if Path(repo).resolve() == root:
            commit = subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
            ).strip()
            changes = subprocess.check_output(
                ["git", "-C", str(root), "status", "--porcelain"], text=True
            )
            source = {"git_commit": commit, "git_dirty": bool(changes)}
    except (OSError, subprocess.CalledProcessError):
        pass
    revision = os.environ.get("DPO_SPUTNIK_SOURCE_COMMIT", "")
    if source["git_commit"] is None and re.fullmatch(r"[a-f0-9]{40}", revision):
        source["git_commit"] = revision
    return {
        **source,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "versions": {
            name: version(name)
            for name in ("dpo-sputnik", "numpy", "rasterio", "psutil")
        },
    }

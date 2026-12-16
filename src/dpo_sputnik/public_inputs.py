import json
import re
import shutil
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from dpo_sputnik.provenance import file_record


def _check_files(directory: Path, files: dict[str, str]) -> None:
    for name, expected in files.items():
        path = directory / name
        if not path.is_file() or file_record(path)["sha256"] != expected:
            raise ValueError(f"{path}: missing file or SHA-256 mismatch")


def fetch_inputs(manifest: Path, destination: Path) -> Path:
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    url, archive_digest, files = spec["url"], spec["sha256"], spec["files"]
    if not url.startswith("https://") or not files:
        raise ValueError("Expected an HTTPS URL and file checksums")
    for name in files:
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.as_posix() != name
            or re.search(r"[\\:]", name)
        ):
            raise ValueError(f"Invalid archive path: {name}")

    required_inputs = {
        name: digest for name, digest in files.items() if name != "SOURCES.md"
    }
    if destination.exists():
        _check_files(destination, required_inputs)
        return destination

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        archive = Path(temp) / "inputs.zip"
        with urlopen(url, timeout=60) as response, archive.open("wb") as target:
            shutil.copyfileobj(response, target)
        if file_record(archive)["sha256"] != archive_digest:
            raise ValueError("Downloaded archive SHA-256 does not match the manifest")
        staging = Path(temp) / "inputs"
        with ZipFile(archive) as source:
            names = source.namelist()
            if len(names) != len(files) or set(names) != set(files):
                raise ValueError("Archive members do not match the manifest")
            source.extractall(staging, members=files)
        _check_files(staging, files)
        try:
            staging.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
            _check_files(destination, required_inputs)
    return destination

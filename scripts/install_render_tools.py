"""Install checksum-pinned renderer binaries inside this checkout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

MANIFEST = Path(__file__).with_name("render-tools.json")
INSTALL_ROOT = MANIFEST.parent.parent / "data" / "render-tools"


def _extract(archive: Path, destination: Path) -> Path:
    if archive.suffix == ".zip":
        with ZipFile(archive) as package:
            package.extractall(destination)
    else:
        with tarfile.open(archive) as package:
            package.extractall(destination, filter="data")

    children = list(destination.iterdir())
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return destination


def _asset(tool: str) -> tuple[str, str]:
    release = json.loads(MANIFEST.read_text(encoding="utf-8"))[tool]
    machine = {"amd64": "x86_64", "aarch64": "arm64"}.get(
        platform.machine().lower(), platform.machine().lower()
    )
    target = f"{platform.system()}-{machine}"
    asset = release["assets"].get(target)
    if asset is None:
        raise ValueError(f"No pinned {tool} build for {target}. Use a system installation.")
    filename, digest = asset
    return f"{release['release']}/{filename}", digest


def install(tool: str, archive_dir: Path | None = None) -> Path:
    url, digest = _asset(tool)
    suffix = ".exe" if os.name == "nt" else ""
    binaries = ("ffmpeg", "ffprobe") if tool == "ffmpeg" else ("raea",)
    executables = [Path("bin") / f"{name}{suffix}" for name in binaries]
    target = INSTALL_ROOT / tool
    receipt = target / ".release-sha256"
    if (
        receipt.is_file()
        and receipt.read_text(encoding="ascii").strip() == digest
        and all((target / entry).is_file() for entry in executables)
    ):
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{tool}-", dir=target.parent) as temporary:
        staging = Path(temporary)
        filename = url.rsplit("/", 1)[-1]
        if archive_dir is None:
            archive = staging / filename
            with urlopen(url, timeout=90) as response, archive.open("wb") as stream:
                shutil.copyfileobj(response, stream)
        else:
            archive = archive_dir / filename
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"SHA-256 mismatch for {filename}.")

        extracted = _extract(archive, staging / "release")
        for entry in executables:
            binary = extracted / entry
            if not binary.is_file():
                raise ValueError(f"The release archive is missing {entry}.")
            if os.name != "nt":
                binary.chmod(binary.stat().st_mode | 0o111)
        (extracted / receipt.name).write_text(digest + "\n", encoding="ascii")

        # Keep the working release available if publishing the replacement fails.
        backup = staging / "previous"
        if target.exists():
            target.rename(backup)
        try:
            extracted.rename(target)
        except BaseException:
            if backup.exists():
                backup.rename(target)
            raise

    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tools", nargs="+", choices=("raea", "ffmpeg"))
    parser.add_argument(
        "--archive-dir", type=Path, help="Use release archives from this directory."
    )
    args = parser.parse_args()
    for tool in dict.fromkeys(args.tools):
        try:
            target = install(tool, args.archive_dir)
        except (OSError, ValueError, tarfile.TarError, BadZipFile) as exc:
            parser.exit(1, f"{tool}: {exc}\n")
        print(f"{tool} installed in {target}")


if __name__ == "__main__":
    main()

"""Install the Kinetic engine and offline voice assets in this checkout."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
KINETIC_REV = "092f05a4da8336ca93eabeaa904fb0b646050514"
KINETIC_SHA = "7a08b7f199276258f976473add35cdf9f69f8be20d7bf2d12bb8101c531aa7c1"
KINETIC = ROOT / "data" / "render-tools" / "kinetic"
MODEL_DIR = ROOT / "data" / "models" / "kokoro" / "english-v1.1"
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
VOICE_ASSETS = {
    "kokoro-v1.0.int8.onnx": "ae315a79b623f244700e4afb9246c46a26066782e049ba174bf3ba433970ee9c",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def fetch(url: str, target: Path, sha: str, archives: Path | None = None) -> None:
    source = archives / target.name if archives else None
    with target.open("wb") as output:
        if source is not None:
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, output)
        else:
            with urlopen(url, timeout=90) as stream:
                shutil.copyfileobj(stream, output)
    with target.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
            raise ValueError(f"SHA-256 mismatch for {target.name}")


def install_voice(archives: Path | None) -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".voice-", dir=MODEL_DIR) as directory:
        for filename, sha in VOICE_ASSETS.items():
            target = MODEL_DIR / filename
            if not target.is_file():
                download = Path(directory) / filename
                fetch(f"{MODEL_URL}/{filename}", download, sha, archives)
                download.replace(target)
    print("Kokoro offline voice assets are ready.")


def install_kinetic(archives: Path | None) -> None:
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    node = shutil.which("node")
    if not npm or not node:
        raise RuntimeError("Install Node.js 22 or newer to use Kinetic.")
    if subprocess.run(
        [node, "-e", "process.exit(+process.versions.node.split('.')[0] < 22 ? 1 : 0)"]
    ).returncode:
        raise RuntimeError("Install Node.js 22 or newer to use Kinetic.")
    KINETIC.parent.mkdir(parents=True, exist_ok=True)
    receipt = KINETIC / ".revision"
    if not (
        receipt.is_file()
        and receipt.read_text().strip() == KINETIC_REV
        and (KINETIC / "node_modules/tsx/dist/cli.mjs").is_file()
        and (KINETIC / "engine/src/video/render.ts").is_file()
    ):
        with TemporaryDirectory(prefix=".kinetic-", dir=KINETIC.parent) as directory:
            stage = Path(directory)
            archive = stage / "kinetic.tar.gz"
            fetch(
                f"https://codeload.github.com/kineticvideo/kinetic-skill/tar.gz/{KINETIC_REV}",
                archive,
                KINETIC_SHA,
                archives,
            )
            with tarfile.open(archive) as release:
                release.extractall(stage, filter="data")
            checkout = stage / f"kinetic-skill-{KINETIC_REV}"
            npm_env = {**os.environ}
            npm_env.setdefault("npm_config_cache", str(KINETIC.parent / "npm-cache"))
            subprocess.run(
                [npm, "ci", "--omit=dev", "--no-audit", "--no-fund"],
                cwd=checkout,
                env=npm_env,
                check=True,
            )
            (checkout / receipt.name).write_text(KINETIC_REV, encoding="ascii")
            previous = stage / "previous"
            if KINETIC.exists():
                KINETIC.rename(previous)
            try:
                checkout.rename(KINETIC)
            except BaseException:
                if previous.exists():
                    previous.rename(KINETIC)
                raise

    browsers = (
        os.environ.get("AUTOSHORTS_KINETIC_BROWSER"),
        os.environ.get("AUTOSHORTS_REMOTION_BROWSER"),
        "chromium",
        "chromium-browser",
        "google-chrome",
        "msedge",
    )
    if not any(name and shutil.which(name) for name in browsers):
        env = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(KINETIC / "browser")}
        subprocess.run(
            [
                node,
                str(KINETIC / "node_modules/playwright-core/cli.js"),
                "install",
                "chromium",
                "--only-shell",
            ],
            env=env,
            check=True,
        )
    print("Kinetic motion graphics are ready.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("kinetic", "voice"))
    parser.add_argument("--archive-dir", type=Path, help="Use previously downloaded release files.")
    args = parser.parse_args()
    failed = False
    for name, setup in (("Kinetic", install_kinetic), ("Voice", install_voice)):
        if args.only and args.only != name.lower():
            continue
        try:
            setup(args.archive_dir)
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
            tarfile.TarError,
        ) as exc:
            print(f"{name} setup failed: {exc}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

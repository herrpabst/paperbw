"""Build the local application when its sources change, then start it."""

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile


ROOT = Path(__file__).resolve().parent
EXCLUDED_DIRECTORIES = {".git", ".venv", "__pycache__", "build", "dist", "tests"}


def source_fingerprint(root: Path) -> str:
    files = [root / "paperbw.spec", root / "requirements.txt", root / "scanner.ico"]
    for directory, subdirectories, names in os.walk(root):
        subdirectories[:] = [
            name for name in subdirectories if name not in EXCLUDED_DIRECTORIES
        ]
        files.extend(Path(directory) / name for name in names if name.endswith(".py"))
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda item: str(item.relative_to(root)).casefold()):
        digest.update(str(path.relative_to(root)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def ensure_built(root: Path) -> Path:
    build_dir = root / "build"
    dist = root / "dist"
    executable = dist / "PaperB&W.exe"
    fingerprint_file = dist / "paperbw-build.txt"
    build_dir.mkdir(exist_ok=True)
    dist.mkdir(exist_ok=True)
    lock = QLockFile(str(build_dir / "launcher.lock"))
    if not lock.tryLock(600000):
        raise RuntimeError("Der Build ist gesperrt. Bitte erneut versuchen.")
    try:
        fingerprint = source_fingerprint(root)
        if (
            executable.is_file()
            and fingerprint_file.is_file()
            and fingerprint_file.read_text(encoding="utf-8").strip() == fingerprint
        ):
            return executable

        print("Änderungen erkannt. PaperB&W wird neu gebaut; bitte warten...", flush=True)
        with tempfile.TemporaryDirectory(prefix="launcher-", dir=build_dir) as temporary:
            staging = Path(temporary)
            subprocess.run(
                [
                    sys.executable, "-m", "PyInstaller", "--noconfirm",
                    "--distpath", str(staging / "dist"),
                    "--workpath", str(staging / "work"),
                    str(root / "paperbw.spec"),
                ],
                cwd=root,
                check=True,
            )
            if source_fingerprint(root) != fingerprint:
                raise RuntimeError(
                    "Die Quelldateien wurden während des Builds geändert. "
                    "Bitte PaperB&W erneut starten."
                )
            built = staging / "dist" / executable.name
            os.replace(built, executable)
            temporary_fingerprint = staging / "paperbw-build.txt"
            temporary_fingerprint.write_text(fingerprint + "\n", encoding="utf-8")
            os.replace(temporary_fingerprint, fingerprint_file)
        return executable
    finally:
        lock.unlock()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-only", action="store_true")
    args = parser.parse_args()
    try:
        executable = ensure_built(ROOT)
        if not args.build_only:
            subprocess.Popen([str(executable)], cwd=executable.parent)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"PaperB&W konnte nicht aktuell gebaut oder gestartet werden: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Build the local application when its sources change, then start it."""

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QLockFile, QThread, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QLabel, QMessageBox, QProgressBar, QStyleFactory, QVBoxLayout, QWidget,
)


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


def ensure_built(
    root: Path, status: Callable[[str], None] | None = None, *, stream_output: bool = False,
) -> Path:
    build_dir = root / "build"
    dist = root / "dist"
    executable = dist / "PaperB&W.exe"
    fingerprint_file = dist / "paperbw-build.txt"
    build_dir.mkdir(exist_ok=True)
    dist.mkdir(exist_ok=True)
    lock = QLockFile(str(build_dir / "launcher.lock"))
    if not lock.tryLock(0):
        if status:
            status("Ein anderer Build wird abgewartet ...")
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

        if status:
            status("Änderungen erkannt. PaperB&W wird neu gebaut ...")
        with tempfile.TemporaryDirectory(prefix="launcher-", dir=build_dir) as temporary:
            staging = Path(temporary)
            python = Path(sys.executable)
            if python.name.lower() == "pythonw.exe":
                python = python.with_name("python.exe")
            environment = os.environ.copy()
            environment["PYTHONIOENCODING"] = "utf-8"
            subprocess.run(
                [
                    str(python), "-m", "PyInstaller", "--noconfirm",
                    "--distpath", str(staging / "dist"),
                    "--workpath", str(staging / "work"),
                    str(root / "paperbw.spec"),
                ],
                cwd=root,
                check=True,
                stdout=None if stream_output else subprocess.PIPE,
                stderr=None if stream_output else subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                creationflags=0 if stream_output else getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=environment,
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


class BuildWorker(QThread):
    status_changed = Signal(str)
    completed = Signal(object, str, str)

    def __init__(self, root: Path):
        super().__init__()
        self.root = root

    def run(self) -> None:
        try:
            executable = ensure_built(self.root, self.status_changed.emit)
        except Exception as error:
            details = traceback.format_exc()
            if isinstance(error, subprocess.CalledProcessError) and error.output:
                details += "\n\nBuild-Ausgabe:\n" + str(error.output)[-30000:]
            self.completed.emit(None, str(error), details)
            return
        self.completed.emit(executable, "", "")


class BuildWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.allow_close = False
        self.setWindowTitle("PaperB&W wird aktualisiert")
        self.setWindowIcon(QIcon(str(ROOT / "scanner.ico")))
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowCloseButtonHint)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        self.status = QLabel("PaperB&W wird vorbereitet ...")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        layout.addWidget(self.progress)
        layout.addWidget(QLabel("Bitte warten. Die Dauer hängt vom System ab."))

    def show_status(self, text: str) -> None:
        self.status.setText(text)
        if not self.isVisible():
            self.show()

    def closeEvent(self, event) -> None:
        if self.allow_close:
            event.accept()
        else:
            event.ignore()


def gui_main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("PaperB&W")
    app.setQuitOnLastWindowClosed(False)
    if "windows" in [name.lower() for name in QStyleFactory.keys()]:
        app.setStyle(QStyleFactory.create("windows"))
    window = BuildWindow()
    worker = BuildWorker(ROOT)
    exit_code = 0

    def finished(executable: Path | None, error: str, details: str) -> None:
        nonlocal exit_code
        worker.wait()
        if not error:
            try:
                subprocess.Popen([str(executable)], cwd=executable.parent)
            except OSError as launch_error:
                error = str(launch_error)
                details = traceback.format_exc()
        window.allow_close = True
        window.close()
        if error:
            exit_code = 1
            message = QMessageBox()
            message.setIcon(QMessageBox.Icon.Critical)
            message.setWindowTitle("PaperB&W konnte nicht gestartet werden")
            message.setText(
                "PaperB&W konnte nicht aktuell gebaut oder gestartet werden. "
                "Die alte EXE wurde nicht gestartet."
            )
            message.setInformativeText(error)
            if details:
                message.setDetailedText(details)
            message.exec()
        app.quit()

    worker.status_changed.connect(window.show_status)
    worker.completed.connect(finished)
    worker.start()
    app.exec()
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-only", action="store_true")
    args = parser.parse_args()
    if not args.build_only:
        return gui_main()
    try:
        ensure_built(ROOT, lambda text: print(text, flush=True), stream_output=True)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"PaperB&W konnte nicht aktuell gebaut oder gestartet werden: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.output:
            print(error.output, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

import launcher
import launcher_ui
from launcher import BuildWindow, ensure_built, source_fingerprint


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("paperbw.spec", "requirements.txt", "scanner.ico", "main.py"):
            (self.root / name).write_bytes(name.encode())

    @staticmethod
    def fake_build(command, **kwargs):
        destination = Path(command[command.index("--distpath") + 1])
        destination.mkdir(parents=True)
        (destination / "PaperB&W.exe").write_bytes(b"new executable")
        return subprocess.CompletedProcess(command, 0, stdout="")

    def test_builds_only_when_sources_change(self):
        messages = []
        with patch("launcher.subprocess.run", side_effect=self.fake_build) as build:
            executable = ensure_built(self.root, messages.append)
            self.assertEqual(executable.read_bytes(), b"new executable")
            self.assertEqual(len(messages), 1)
            ensure_built(self.root, messages.append)
            self.assertEqual(build.call_count, 1)
            self.assertEqual(len(messages), 1)
            (self.root / "main.py").write_text("changed", encoding="utf-8")
            ensure_built(self.root)
            self.assertEqual(build.call_count, 2)

    def test_build_failure_preserves_existing_executable(self):
        with patch("launcher.subprocess.run", side_effect=self.fake_build):
            executable = ensure_built(self.root)
        (self.root / "main.py").write_text("changed", encoding="utf-8")
        with patch(
            "launcher.subprocess.run",
            side_effect=subprocess.CalledProcessError(1, "PyInstaller"),
        ), self.assertRaises(subprocess.CalledProcessError):
            ensure_built(self.root)
        self.assertEqual(executable.read_bytes(), b"new executable")
        self.assertNotEqual(
            (self.root / "dist" / "paperbw-build.txt").read_text().strip(),
            source_fingerprint(self.root),
        )

    def test_source_change_during_build_does_not_replace_executable(self):
        with patch("launcher.subprocess.run", side_effect=self.fake_build):
            executable = ensure_built(self.root)
        (self.root / "main.py").write_text("changed", encoding="utf-8")

        def change_during_build(command, **kwargs):
            self.fake_build(command, **kwargs)
            (self.root / "main.py").write_text("changed again", encoding="utf-8")

        with patch("launcher.subprocess.run", side_effect=change_during_build):
            with self.assertRaisesRegex(RuntimeError, "während des Builds"):
                ensure_built(self.root)
        self.assertEqual(executable.read_bytes(), b"new executable")

    def test_fingerprint_ignores_build_outputs_and_tests(self):
        before = source_fingerprint(self.root)
        for name in ("build", "dist", "tests", ".venv"):
            folder = self.root / name
            folder.mkdir()
            (folder / "ignored.py").write_text("ignored", encoding="utf-8")
        self.assertEqual(source_fingerprint(self.root), before)
        (self.root / "new_module.py").write_text("new", encoding="utf-8")
        self.assertNotEqual(source_fingerprint(self.root), before)

    @unittest.skipUnless(os.name == "nt", "Der Desktop-Starter ist nur unter Windows verfügbar.")
    def test_vbs_starts_the_windowless_python_launcher(self):
        scripts = self.root / ".venv" / "Scripts"
        scripts.mkdir(parents=True)
        shutil.copy2(Path(sys.executable).with_name("pythonw.exe"), scripts / "pythonw.exe")
        shutil.copy2(Path(sys.prefix) / "pyvenv.cfg", self.root / ".venv" / "pyvenv.cfg")
        shutil.copy2(Path(launcher.__file__).with_name("launch.vbs"), self.root / "launch.vbs")
        marker = self.root / "started.txt"
        (self.root / "launcher_ui.py").write_text(
            "import os\nfrom pathlib import Path\n"
            "marker = Path(__file__).with_name('started.txt')\n"
            "temporary = marker.with_suffix('.tmp')\n"
            "temporary.write_text(str(os.getpid()))\n"
            "temporary.replace(marker)\n",
            encoding="utf-8",
        )
        cscript = Path(os.environ["SystemRoot"]) / "System32" / "cscript.exe"
        subprocess.run(
            [str(cscript), "//B", "//NoLogo", str(self.root / "launch.vbs")],
            check=True, timeout=15, capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        deadline = time.monotonic() + 10
        while not marker.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(marker.is_file(), "Der fensterlose Python-Starter wurde nicht ausgeführt.")
        pid = int(marker.read_text())
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if handle:
            try:
                self.assertEqual(kernel.WaitForSingleObject(handle, 10000), 0)
            finally:
                kernel.CloseHandle(handle)

    def test_missing_gui_dependency_is_reported_by_the_bootstrap(self):
        with (
            patch("launcher.gui_main", side_effect=ImportError("Qt missing")),
            patch("launcher_ui.ctypes.windll") as windows,
        ):
            self.assertEqual(launcher_ui.main(), 1)
        self.assertIn("Qt missing", windows.user32.MessageBoxW.call_args.args[1])


class LauncherGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def run_launcher(self, build, launch_error=None):
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(self.app.quit)
        timer.start(10000)
        try:
            with (
                patch("launcher.QApplication", return_value=self.app),
                patch("launcher.ensure_built", side_effect=build),
                patch("launcher.subprocess.Popen", side_effect=launch_error) as launch,
                patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok) as dialog,
                patch.object(QMessageBox, "setDetailedText", autospec=True) as details,
            ):
                code = launcher.gui_main()
            self.assertTrue(timer.isActive(), "Der Starter hat nicht rechtzeitig abgeschlossen.")
            return code, launch, dialog, details
        finally:
            timer.stop()
            self.app.setQuitOnLastWindowClosed(True)

    def test_progress_window_is_indeterminate_and_cannot_close_mid_build(self):
        window = BuildWindow()
        window.show_status("Build läuft")
        self.assertTrue(window.isVisible())
        self.assertEqual((window.progress.minimum(), window.progress.maximum()), (0, 0))
        window.close()
        self.assertTrue(window.isVisible())
        window.allow_close = True
        window.close()
        self.assertFalse(window.isVisible())

    def test_gui_starts_executable_after_successful_build(self):
        executable = Path(tempfile.gettempdir()) / "PaperB&W.exe"

        def build(root, status):
            status("Build läuft")
            return executable

        code, launch, dialog, _ = self.run_launcher(build)
        self.assertEqual(code, 0)
        launch.assert_called_once_with([str(executable)], cwd=executable.parent)
        dialog.assert_not_called()

    def test_gui_shows_build_error_and_does_not_start_old_executable(self):
        def build(root, status):
            status("Build läuft")
            raise subprocess.CalledProcessError(1, "PyInstaller", output="Build-Details")

        code, launch, dialog, details = self.run_launcher(build)
        self.assertEqual(code, 1)
        launch.assert_not_called()
        dialog.assert_called_once()
        self.assertIn("Build-Details", details.call_args.args[-1])

    def test_up_to_date_start_does_not_show_a_build_window(self):
        executable = Path(tempfile.gettempdir()) / "PaperB&W.exe"
        with patch.object(BuildWindow, "show_status") as show:
            code, launch, dialog, _ = self.run_launcher(lambda root, status: executable)
        self.assertEqual(code, 0)
        launch.assert_called_once()
        show.assert_not_called()
        dialog.assert_not_called()

    def test_launch_error_is_reported(self):
        executable = Path(tempfile.gettempdir()) / "PaperB&W.exe"
        code, launch, dialog, details = self.run_launcher(
            lambda root, status: executable, PermissionError("locked executable")
        )
        self.assertEqual(code, 1)
        launch.assert_called_once()
        dialog.assert_called_once()
        self.assertIn("locked executable", details.call_args.args[-1])


if __name__ == "__main__":
    unittest.main()

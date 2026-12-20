import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from launcher import ensure_built, source_fingerprint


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

    def test_builds_only_when_sources_change(self):
        with patch("launcher.subprocess.run", side_effect=self.fake_build) as build:
            executable = ensure_built(self.root)
            self.assertEqual(executable.read_bytes(), b"new executable")
            ensure_built(self.root)
            self.assertEqual(build.call_count, 1)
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


if __name__ == "__main__":
    unittest.main()

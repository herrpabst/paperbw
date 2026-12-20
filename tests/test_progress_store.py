import tempfile
import unittest
import sqlite3
from contextlib import closing
from pathlib import Path

from progress_store import ProgressStore


class ProgressStoreTests(unittest.TestCase):
    def test_legacy_folder_is_only_a_fallback_for_unset_purposes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "state.sqlite3"
            store = ProgressStore(database)
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute(
                    "INSERT INTO settings (key, value) VALUES ('last_folder', ?)",
                    ("old-location",),
                )
            store.set_last_folder("processing.source", "source-location")
            store.set_last_folder("processing.destination", "destination-location")
            restored = ProgressStore(database)
            self.assertEqual(restored.get_last_folder("processing.source"), "source-location")
            self.assertEqual(restored.get_last_folder("processing.destination"), "destination-location")
            self.assertEqual(restored.get_last_folder("rename.source"), "old-location")
            self.assertEqual(
                restored.get_last_folder("processing.preview", legacy_fallback=False), ""
            )

    def test_existing_undo_history_is_migrated_without_losing_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "old.sqlite3"
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute(
                    """CREATE TABLE undo_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, source_dir TEXT NOT NULL,
                        old_name TEXT NOT NULL, new_name TEXT NOT NULL,
                        file_size INTEGER NOT NULL, modified_ns INTEGER NOT NULL,
                        undone INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
                    )"""
                )
                connection.execute(
                    """INSERT INTO undo_history
                       (source_dir, old_name, new_name, file_size, modified_ns, created_at)
                       VALUES (?, 'old.pdf', 'new.pdf', 123, 456, 'earlier')""",
                    (ProgressStore._key(root),),
                )
            entry = ProgressStore(database).last_undo(root)
            self.assertEqual((entry["old_name"], entry["new_name"]), ("old.pdf", "new.pdf"))
            self.assertIsNone(entry["original_new_name"])

    def test_completing_legacy_group_rolls_back_if_an_item_changed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ProgressStore(root / "state.sqlite3")
            store.ensure_run("rename", root, root)
            members = []
            for name in ("a.png", "b.png"):
                member = {
                    "source_name": name, "current_name": name,
                    "file_size": 10, "modified_ns": 20,
                }
                members.append(member)
                store.put_item("rename", root, root, name, name, 10, 20, "group_pending")
            pending = {"name": "Alt", "members": members}
            store.save_state("rename", root, root, {"pending_group": pending})
            store.put_item("rename", root, root, "b.png", "b.png", 11, 20, "group_pending")
            output = root / "output.pdf"
            output.write_bytes(b"pdf")

            with self.assertRaises(ValueError):
                store.complete_legacy_group(root, pending, {"a.png", "b.png"}, output)

            run = store.get_run("rename", root, root)
            self.assertEqual(run["items"]["a.png"]["status"], "group_pending")
            self.assertEqual(run["state"]["pending_group"], pending)

    def test_run_items_and_state_survive_reopening_database(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "state.sqlite3"
            source = Path(directory) / "in"
            destination = Path(directory) / "out"
            source.mkdir()
            destination.mkdir()
            first = ProgressStore(database)
            first.ensure_run("processing", source, destination)
            first.put_item(
                "processing",
                source,
                destination,
                "scan.jpg",
                "scan.jpg",
                123,
                456,
                "succeeded",
                output_name="scan.pdf",
                output_size=789,
                output_modified_ns=987,
            )
            first.save_state("processing", source, destination, {"threshold": 160})

            restored = ProgressStore(database).get_run("processing", source, destination)

            self.assertEqual(restored["state"], {"threshold": 160})
            self.assertEqual(restored["items"]["scan.jpg"]["status"], "succeeded")
            self.assertEqual(restored["items"]["scan.jpg"]["output_size"], 789)

    def test_templates_order_and_metadata_are_persistent(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "state.sqlite3"
            store = ProgressStore(database)
            templates = store.get_templates()
            templates[0], templates[1] = templates[1], templates[0]
            templates[0]["document_type"] = "invoice"
            templates[0]["tags"] = ["utilities"]
            store.save_templates(templates)

            restored = ProgressStore(database).get_templates()

            self.assertEqual(restored[0]["name"], "Versicherung")
            self.assertEqual(restored[0]["document_type"], "invoice")
            self.assertEqual(restored[0]["tags"], ["utilities"])

    def test_latest_run_tracks_recent_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ProgressStore(root / "state.sqlite3")
            older_source = root / "older"
            newer_source = root / "newer"
            destination = root / "out"
            older_source.mkdir()
            newer_source.mkdir()
            destination.mkdir()
            store.ensure_run("processing", older_source, destination)
            store.ensure_run("processing", newer_source, destination)
            store.put_item(
                "processing",
                older_source,
                destination,
                "scan.jpg",
                "scan.jpg",
                10,
                20,
                "succeeded",
            )

            latest = store.latest_run()

            self.assertEqual(latest["source_dir"], store._key(older_source))

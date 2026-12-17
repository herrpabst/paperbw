import tempfile
import unittest
from pathlib import Path

from progress_store import ProgressStore


class ProgressStoreTests(unittest.TestCase):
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

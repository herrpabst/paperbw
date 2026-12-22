"""Local SQLite state for resumable image processing and file renaming."""

import json
import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QStandardPaths


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


DEFAULT_TEMPLATES = [
    "Rechnung",
    "Versicherung",
    "Bank",
    "Vertrag",
    "Behörde",
    "Privat",
    "Arbeit",
    "Sonstiges",
]


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_database_path() -> Path:
    app_data = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation
    )
    if not app_data:
        app_data = os.environ.get(
            "LOCALAPPDATA", str(Path.home() / ".local" / "share" / "PaperB&W")
        )
    return Path(app_data) / "progress.sqlite3"


class ProgressStore:
    def __init__(self, path: Path | None = None):
        self.path = path or default_database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 15000")
            yield connection
        except sqlite3.Error:
            logger.exception("SQLite operation failed for %s", self.path)
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    kind TEXT NOT NULL,
                    source_dir TEXT NOT NULL,
                    destination_dir TEXT NOT NULL,
                    state_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (kind, source_dir, destination_dir)
                );
                CREATE TABLE IF NOT EXISTS items (
                    kind TEXT NOT NULL,
                    source_dir TEXT NOT NULL,
                    destination_dir TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    current_name TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    modified_ns INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT NOT NULL DEFAULT '',
                    output_name TEXT NOT NULL DEFAULT '',
                    output_size INTEGER,
                    output_modified_ns INTEGER,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (kind, source_dir, destination_dir, source_name)
                );
                CREATE TABLE IF NOT EXISTS undo_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_dir TEXT NOT NULL,
                    old_name TEXT NOT NULL,
                    new_name TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    modified_ns INTEGER NOT NULL,
                    undone INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS templates (
                    position INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    prefix TEXT NOT NULL,
                    document_type TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            undo_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(undo_history)")
            }
            for name, column_type in (
                ("original_old_name", "TEXT"),
                ("original_new_name", "TEXT"),
                ("original_size", "INTEGER"),
                ("original_modified_ns", "INTEGER"),
            ):
                if name not in undo_columns:
                    connection.execute(f"ALTER TABLE undo_history ADD COLUMN {name} {column_type}")
            initialized = connection.execute(
                "SELECT value FROM settings WHERE key='templates_initialized'"
            ).fetchone()
            if initialized is None:
                connection.executemany(
                    """
                    INSERT INTO templates (position, name, prefix, document_type, tags_json)
                    VALUES (?, ?, ?, NULL, '[]')
                    """,
                    [
                        (index, name, f"{name}_")
                        for index, name in enumerate(DEFAULT_TEMPLATES)
                    ],
                )
                connection.execute(
                    "INSERT INTO settings (key, value) VALUES ('templates_initialized', '1')"
                )

    @staticmethod
    def _key(path: Path | str) -> str:
        return os.path.normcase(os.path.abspath(os.fspath(path)))

    def get_last_folder(self, purpose: str, *, legacy_fallback: bool = True) -> str:
        if not purpose:
            raise ValueError("Für den Ordnerverlauf ist ein Zweck erforderlich.")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key=?", (f"last_folder:{purpose}",)
            ).fetchone()
            if row is None and legacy_fallback:
                row = connection.execute(
                    "SELECT value FROM settings WHERE key='last_folder'"
                ).fetchone()
            return row["value"] if row is not None else ""

    def set_last_folder(self, purpose: str, folder: str) -> None:
        if not purpose:
            raise ValueError("Für den Ordnerverlauf ist ein Zweck erforderlich.")
        with self._connection() as connection, connection:
            connection.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (f"last_folder:{purpose}", folder),
            )

    def get_workspace_draft(self) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key='workspace_draft'"
            ).fetchone()
        if row is None:
            return None
        try:
            draft = json.loads(row["value"])
        except (TypeError, ValueError) as error:
            raise ValueError("Der gespeicherte Arbeitsstand ist ungültig.") from error
        if not isinstance(draft, dict) or draft.get("version") != 1:
            raise ValueError("Die Version des gespeicherten Arbeitsstands wird nicht unterstützt.")
        return draft

    def save_workspace_draft(self, draft: dict) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('workspace_draft', ?)",
                (json.dumps(draft, ensure_ascii=False),),
            )

    def get_run(self, kind: str, source: Path, destination: Path) -> dict | None:
        source_key = self._key(source)
        destination_key = self._key(destination)
        with self._connection() as connection:
            run = connection.execute(
                """
                SELECT state_json, updated_at FROM runs
                WHERE kind=? AND source_dir=? AND destination_dir=?
                """,
                (kind, source_key, destination_key),
            ).fetchone()
            if run is None:
                return None
            items = connection.execute(
                """
                SELECT source_name, current_name, file_size, modified_ns, status,
                       error, output_name, output_size, output_modified_ns, updated_at
                FROM items WHERE kind=? AND source_dir=? AND destination_dir=?
                """,
                (kind, source_key, destination_key),
            ).fetchall()
            return {
                "state": json.loads(run["state_json"]),
                "updated_at": run["updated_at"],
                "items": {item["source_name"]: dict(item) for item in items},
            }

    def latest_run(self) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT kind, source_dir, destination_dir
                FROM runs ORDER BY updated_at DESC LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        run = self.get_run(
            row["kind"], Path(row["source_dir"]), Path(row["destination_dir"])
        )
        if run is None:
            return None
        return {
            "kind": row["kind"],
            "source_dir": row["source_dir"],
            "destination_dir": row["destination_dir"],
            **run,
        }

    def ensure_run(
        self, kind: str, source: Path, destination: Path, state: dict | None = None
    ) -> None:
        now = timestamp()
        with self._connection() as connection, connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO runs
                    (kind, source_dir, destination_dir, state_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    kind,
                    self._key(source),
                    self._key(destination),
                    json.dumps(state or {}, ensure_ascii=False),
                    now,
                ),
            )

    def reset_run(self, kind: str, source: Path, destination: Path) -> None:
        source_key = self._key(source)
        destination_key = self._key(destination)
        with self._connection() as connection, connection:
            connection.execute(
                "DELETE FROM items WHERE kind=? AND source_dir=? AND destination_dir=?",
                (kind, source_key, destination_key),
            )
            connection.execute(
                "DELETE FROM runs WHERE kind=? AND source_dir=? AND destination_dir=?",
                (kind, source_key, destination_key),
            )
            if kind == "rename":
                connection.execute(
                    "DELETE FROM undo_history WHERE source_dir=?", (source_key,)
                )

    def save_state(
        self, kind: str, source: Path, destination: Path, state: dict
    ) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                """
                UPDATE runs SET state_json=?, updated_at=?
                WHERE kind=? AND source_dir=? AND destination_dir=?
                """,
                (
                    json.dumps(state, ensure_ascii=False),
                    timestamp(),
                    kind,
                    self._key(source),
                    self._key(destination),
                ),
            )

    def complete_legacy_group(
        self, folder: Path, pending_group: dict, selected_names: set[str], output: Path
    ) -> None:
        key = self._key(folder)
        output_stat = output.stat()
        with self._connection() as connection, connection:
            row = connection.execute(
                "SELECT state_json FROM runs WHERE kind='rename' AND source_dir=? AND destination_dir=?",
                (key, key),
            ).fetchone()
            if row is None:
                raise ValueError("Der gespeicherte Dokumentvorgang ist nicht mehr vorhanden.")
            state = json.loads(row["state_json"])
            if state.get("pending_group") != pending_group:
                raise ValueError("Die gespeicherte Dokumentengruppe wurde zwischenzeitlich geändert.")
            grouped = []
            for member in pending_group["members"]:
                selected = member["current_name"].casefold() in selected_names
                result = connection.execute(
                    """
                    UPDATE items SET status=?, output_name=?, output_size=?,
                        output_modified_ns=?, updated_at=?
                    WHERE kind='rename' AND source_dir=? AND destination_dir=? AND source_name=?
                        AND current_name=? AND file_size=? AND modified_ns=?
                        AND status IN ('group_pending', 'grouped')
                    """,
                    (
                        "grouped" if selected else "pending",
                        output.name if selected else "",
                        output_stat.st_size if selected else None,
                        output_stat.st_mtime_ns if selected else None,
                        timestamp(), key, key, member["source_name"], member["current_name"],
                        member["file_size"], member["modified_ns"],
                    ),
                )
                if result.rowcount != 1:
                    raise ValueError(
                        f"Der gespeicherte Eintrag für „{member['current_name']}“ wurde verändert."
                    )
                if selected:
                    grouped.append(member["source_name"])
            if grouped:
                state.setdefault("completed_groups", []).append({
                    "output_name": output.name,
                    "output_size": output_stat.st_size,
                    "output_modified_ns": output_stat.st_mtime_ns,
                    "members": grouped,
                })
            state.pop("pending_group", None)
            connection.execute(
                "UPDATE runs SET state_json=?, updated_at=? WHERE kind='rename' AND source_dir=? AND destination_dir=?",
                (json.dumps(state, ensure_ascii=False), timestamp(), key, key),
            )

    def put_item(
        self,
        kind: str,
        source: Path,
        destination: Path,
        source_name: str,
        current_name: str,
        file_size: int,
        modified_ns: int,
        status: str,
        error: str = "",
        output_name: str = "",
        output_size: int | None = None,
        output_modified_ns: int | None = None,
    ) -> None:
        now = timestamp()
        with self._connection() as connection, connection:
            connection.execute(
                """
                INSERT INTO items (
                    kind, source_dir, destination_dir, source_name, current_name,
                    file_size, modified_ns, status, error, output_name,
                    output_size, output_modified_ns, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind, source_dir, destination_dir, source_name)
                DO UPDATE SET
                    current_name=excluded.current_name,
                    file_size=excluded.file_size,
                    modified_ns=excluded.modified_ns,
                    status=excluded.status,
                    error=excluded.error,
                    output_name=excluded.output_name,
                    output_size=excluded.output_size,
                    output_modified_ns=excluded.output_modified_ns,
                    updated_at=excluded.updated_at
                """,
                (
                    kind,
                    self._key(source),
                    self._key(destination),
                    source_name,
                    current_name,
                    file_size,
                    modified_ns,
                    status,
                    error,
                    output_name,
                    output_size,
                    output_modified_ns,
                    now,
                ),
            )
            connection.execute(
                """
                UPDATE runs SET updated_at=?
                WHERE kind=? AND source_dir=? AND destination_dir=?
                """,
                (
                    now,
                    kind,
                    self._key(source),
                    self._key(destination),
                ),
            )

    def get_templates(self) -> list[dict]:
        with self._connection() as connection:
            templates = connection.execute(
                """
                SELECT name, prefix, document_type, tags_json
                FROM templates ORDER BY position
                """
            ).fetchall()
            return [
                {
                    "name": item["name"],
                    "prefix": item["prefix"],
                    "document_type": item["document_type"],
                    "tags": json.loads(item["tags_json"]),
                }
                for item in templates
            ]

    def save_templates(self, templates: list[dict]) -> None:
        with self._connection() as connection, connection:
            connection.execute("DELETE FROM templates")
            connection.executemany(
                """
                INSERT INTO templates (position, name, prefix, document_type, tags_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        index,
                        item["name"],
                        item["prefix"],
                        item.get("document_type"),
                        json.dumps(item.get("tags", []), ensure_ascii=False),
                    )
                    for index, item in enumerate(templates)
                ],
            )

    def add_undo(
        self, source: Path, old_name: str, new_name: str, file_size: int, modified_ns: int,
        original_old_name: str | None = None, original_new_name: str | None = None,
        original_size: int | None = None, original_modified_ns: int | None = None,
    ) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                """
                INSERT INTO undo_history
                    (source_dir, old_name, new_name, file_size, modified_ns, created_at,
                     original_old_name, original_new_name, original_size, original_modified_ns)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._key(source),
                    old_name,
                    new_name,
                    file_size,
                    modified_ns,
                    timestamp(),
                    original_old_name,
                    original_new_name,
                    original_size,
                    original_modified_ns,
                ),
            )

    def last_undo(self, source: Path) -> dict | None:
        with self._connection() as connection:
            item = connection.execute(
                """
                SELECT id, old_name, new_name, file_size, modified_ns,
                       original_old_name, original_new_name, original_size, original_modified_ns
                FROM undo_history WHERE source_dir=? AND undone=0
                ORDER BY id DESC LIMIT 1
                """,
                (self._key(source),),
            ).fetchone()
            return dict(item) if item else None

    def mark_undo_done(self, undo_id: int) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                "UPDATE undo_history SET undone=1 WHERE id=?", (undo_id,)
            )

"""SQLite provenance storage backend for WhyFile."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Self

from whyfile.models import (
    ArtifactRecord,
    FileFingerprint,
    GitMetadata,
    RunRecord,
    RunSummary,
)
from whyfile.scanner import DB_FILENAME, WHYFILE_DIR

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command TEXT NOT NULL,
    command_argv TEXT,
    shell INTEGER NOT NULL DEFAULT 0,
    cwd TEXT NOT NULL,
    started_at TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    exit_code INTEGER NOT NULL,
    git_commit TEXT,
    git_branch TEXT,
    git_dirty INTEGER,
    python_version TEXT NOT NULL,
    platform TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rel_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS edges (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    artifact_id INTEGER NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('input', 'output')),
    PRIMARY KEY (run_id, artifact_id, role)
);

CREATE INDEX IF NOT EXISTS idx_artifacts_rel_path ON artifacts(rel_path);
CREATE INDEX IF NOT EXISTS idx_edges_run_role ON edges(run_id, role);
CREATE INDEX IF NOT EXISTS idx_edges_artifact_role ON edges(artifact_id, role);
"""


def db_path_for_root(root: Path | str) -> Path:
    """Return the path to `.whyfile/provenance.db` for a project root."""
    return Path(root).resolve() / WHYFILE_DIR / DB_FILENAME


def init_workspace(root: Path | str) -> Path:
    """Initialize `<root>/.whyfile/provenance.db` and return the database path."""
    path = db_path_for_root(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with ProvenanceDB(path) as db:
        db.ensure_schema()
    return path


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with millisecond precision."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ProvenanceDB:
    """Normalized SQLite store for tracked runs, artifacts, and causal edges."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA journal_mode = WAL;")
        self.ensure_schema()

    @classmethod
    def open(cls, root: Path | str) -> ProvenanceDB:
        """Open (and initialize if needed) the workspace provenance database."""
        return cls(db_path_for_root(root))

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]

    def ensure_schema(self) -> None:
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> RunRecord:
        argv_raw = row["command_argv"]
        argv = tuple(json.loads(argv_raw)) if argv_raw is not None else None
        dirty_raw = row["git_dirty"]
        git_dirty = None if dirty_raw is None else bool(dirty_raw)
        return RunRecord(
            id=int(row["id"]),
            command=str(row["command"]),
            command_argv=argv,
            shell=bool(row["shell"]),
            cwd=str(row["cwd"]),
            started_at=str(row["started_at"]),
            duration_ms=int(row["duration_ms"]),
            exit_code=int(row["exit_code"]),
            git_commit=row["git_commit"],
            git_branch=row["git_branch"],
            git_dirty=git_dirty,
            python_version=str(row["python_version"]),
            platform=str(row["platform"]),
        )

    @staticmethod
    def _row_to_artifact(row: sqlite3.Row) -> ArtifactRecord:
        return ArtifactRecord(
            id=int(row["id"]),
            rel_path=str(row["rel_path"]),
            sha256=str(row["sha256"]),
            size_bytes=int(row["size_bytes"]),
            recorded_at=str(row["recorded_at"]),
        )

    def record_run(
        self,
        *,
        command: str,
        command_argv: Iterable[str] | None,
        shell: bool,
        cwd: str,
        started_at: str,
        duration_ms: int,
        exit_code: int,
        git: GitMetadata,
        python_version: str,
        platform_str: str,
        inputs: Iterable[FileFingerprint],
        outputs: Iterable[FileFingerprint],
    ) -> tuple[RunRecord, tuple[ArtifactRecord, ...], tuple[ArtifactRecord, ...]]:
        """Atomically insert a run, its input/output artifacts, and causal edges."""
        recorded_at = utc_now_iso()
        argv_list = list(command_argv) if command_argv is not None else None
        argv_json = json.dumps(argv_list) if argv_list is not None else None
        git_dirty_int = None if git.dirty is None else (1 if git.dirty else 0)

        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO runs (
                    command, command_argv, shell, cwd, started_at, duration_ms,
                    exit_code, git_commit, git_branch, git_dirty, python_version, platform
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    command,
                    argv_json,
                    1 if shell else 0,
                    cwd,
                    started_at,
                    int(duration_ms),
                    int(exit_code),
                    git.commit,
                    git.branch,
                    git_dirty_int,
                    python_version,
                    platform_str,
                ),
            )
            run_id = int(cur.lastrowid)

            input_records: list[ArtifactRecord] = []
            seen_inputs: set[str] = set()
            for fp in sorted(inputs, key=lambda x: x.rel_path):
                if fp.rel_path in seen_inputs:
                    continue
                seen_inputs.add(fp.rel_path)
                a_cur = self._conn.execute(
                    """
                    INSERT INTO artifacts (rel_path, sha256, size_bytes, recorded_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (fp.rel_path, fp.sha256, fp.size_bytes, recorded_at),
                )
                art_id = int(a_cur.lastrowid)
                self._conn.execute(
                    "INSERT OR IGNORE INTO edges (run_id, artifact_id, role) VALUES (?, ?, 'input')",
                    (run_id, art_id),
                )
                input_records.append(
                    ArtifactRecord(
                        id=art_id,
                        rel_path=fp.rel_path,
                        sha256=fp.sha256,
                        size_bytes=fp.size_bytes,
                        recorded_at=recorded_at,
                    )
                )

            output_records: list[ArtifactRecord] = []
            seen_outputs: set[str] = set()
            for fp in sorted(outputs, key=lambda x: x.rel_path):
                if fp.rel_path in seen_outputs:
                    continue
                seen_outputs.add(fp.rel_path)
                a_cur = self._conn.execute(
                    """
                    INSERT INTO artifacts (rel_path, sha256, size_bytes, recorded_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (fp.rel_path, fp.sha256, fp.size_bytes, recorded_at),
                )
                art_id = int(a_cur.lastrowid)
                self._conn.execute(
                    "INSERT OR IGNORE INTO edges (run_id, artifact_id, role) VALUES (?, ?, 'output')",
                    (run_id, art_id),
                )
                output_records.append(
                    ArtifactRecord(
                        id=art_id,
                        rel_path=fp.rel_path,
                        sha256=fp.sha256,
                        size_bytes=fp.size_bytes,
                        recorded_at=recorded_at,
                    )
                )

        run_record = RunRecord(
            id=run_id,
            command=command,
            command_argv=tuple(argv_list) if argv_list is not None else None,
            shell=shell,
            cwd=cwd,
            started_at=started_at,
            duration_ms=int(duration_ms),
            exit_code=int(exit_code),
            git_commit=git.commit,
            git_branch=git.branch,
            git_dirty=git.dirty,
            python_version=python_version,
            platform=platform_str,
        )
        return run_record, tuple(input_records), tuple(output_records)

    def get_run(self, run_id: int) -> RunRecord | None:
        row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return self._row_to_run(row) if row is not None else None

    def get_run_inputs(self, run_id: int) -> list[ArtifactRecord]:
        rows = self._conn.execute(
            """
            SELECT a.*
            FROM artifacts a
            JOIN edges e ON e.artifact_id = a.id
            WHERE e.run_id = ? AND e.role = 'input'
            ORDER BY a.rel_path ASC
            """,
            (run_id,),
        ).fetchall()
        return [self._row_to_artifact(r) for r in rows]

    def get_run_outputs(self, run_id: int) -> list[ArtifactRecord]:
        rows = self._conn.execute(
            """
            SELECT a.*
            FROM artifacts a
            JOIN edges e ON e.artifact_id = a.id
            WHERE e.run_id = ? AND e.role = 'output'
            ORDER BY a.rel_path ASC
            """,
            (run_id,),
        ).fetchall()
        return [self._row_to_artifact(r) for r in rows]

    def get_latest_producing_run(
        self, rel_path: str
    ) -> tuple[RunRecord, ArtifactRecord] | None:
        """Return the latest run (and recorded output artifact) that produced `rel_path`."""
        row = self._conn.execute(
            """
            SELECT
                r.id AS r_id, r.command, r.command_argv, r.shell, r.cwd,
                r.started_at, r.duration_ms, r.exit_code, r.git_commit,
                r.git_branch, r.git_dirty, r.python_version, r.platform,
                a.id AS a_id, a.rel_path, a.sha256, a.size_bytes, a.recorded_at
            FROM edges e
            JOIN runs r ON r.id = e.run_id
            JOIN artifacts a ON a.id = e.artifact_id
            WHERE e.role = 'output' AND a.rel_path = ?
            ORDER BY r.id DESC
            LIMIT 1
            """,
            (rel_path,),
        ).fetchone()
        if row is None:
            return None
        return self._joined_row_to_run_artifact(row)

    def get_downstream_runs(self, rel_path: str) -> list[RunRecord]:
        """Return all runs that consumed `rel_path` as an input, ordered oldest-first."""
        rows = self._conn.execute(
            """
            SELECT DISTINCT r.*
            FROM runs r
            JOIN edges e ON e.run_id = r.id
            JOIN artifacts a ON a.id = e.artifact_id
            WHERE e.role = 'input' AND a.rel_path = ?
            ORDER BY r.id ASC
            """,
            (rel_path,),
        ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def get_all_known_outputs(self) -> list[tuple[str, RunRecord, ArtifactRecord]]:
        """Return each distinct output path paired with its latest producing run & artifact."""
        rows = self._conn.execute(
            """
            SELECT
                r.id AS r_id, r.command, r.command_argv, r.shell, r.cwd,
                r.started_at, r.duration_ms, r.exit_code, r.git_commit,
                r.git_branch, r.git_dirty, r.python_version, r.platform,
                a.id AS a_id, a.rel_path, a.sha256, a.size_bytes, a.recorded_at
            FROM edges e
            JOIN runs r ON r.id = e.run_id
            JOIN artifacts a ON a.id = e.artifact_id
            WHERE e.role = 'output'
              AND r.id = (
                  SELECT MAX(e2.run_id)
                  FROM edges e2
                  JOIN artifacts a2 ON a2.id = e2.artifact_id
                  WHERE e2.role = 'output' AND a2.rel_path = a.rel_path
              )
            ORDER BY a.rel_path ASC
            """
        ).fetchall()
        result: list[tuple[str, RunRecord, ArtifactRecord]] = []
        for row in rows:
            run, art = self._joined_row_to_run_artifact(row)
            result.append((art.rel_path, run, art))
        return result

    def get_run_history(self, limit: int = 50) -> list[RunSummary]:
        """Return recent runs (newest first) with their recorded inputs and outputs."""
        rows = self._conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        summaries: list[RunSummary] = []
        for row in rows:
            run = self._row_to_run(row)
            inputs = tuple(self.get_run_inputs(run.id))
            outputs = tuple(self.get_run_outputs(run.id))
            summaries.append(RunSummary(run=run, inputs=inputs, outputs=outputs))
        return summaries

    def count_runs(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS cnt FROM runs").fetchone()
        return int(row["cnt"]) if row is not None else 0

    @staticmethod
    def _joined_row_to_run_artifact(row: sqlite3.Row) -> tuple[RunRecord, ArtifactRecord]:
        argv_raw = row["command_argv"]
        argv = tuple(json.loads(argv_raw)) if argv_raw is not None else None
        dirty_raw = row["git_dirty"]
        git_dirty = None if dirty_raw is None else bool(dirty_raw)
        run = RunRecord(
            id=int(row["r_id"]),
            command=str(row["command"]),
            command_argv=argv,
            shell=bool(row["shell"]),
            cwd=str(row["cwd"]),
            started_at=str(row["started_at"]),
            duration_ms=int(row["duration_ms"]),
            exit_code=int(row["exit_code"]),
            git_commit=row["git_commit"],
            git_branch=row["git_branch"],
            git_dirty=git_dirty,
            python_version=str(row["python_version"]),
            platform=str(row["platform"]),
        )
        art = ArtifactRecord(
            id=int(row["a_id"]),
            rel_path=str(row["rel_path"]),
            sha256=str(row["sha256"]),
            size_bytes=int(row["size_bytes"]),
            recorded_at=str(row["recorded_at"]),
        )
        return run, art

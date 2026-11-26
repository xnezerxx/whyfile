"""Unit tests for SQLite ProvenanceDB schema and query helpers."""

from __future__ import annotations

from pathlib import Path

from whyfile.db import ProvenanceDB, db_path_for_root, init_workspace
from whyfile.models import FileFingerprint, GitMetadata


def _fp(path: str, sha: str, size: int = 10) -> FileFingerprint:
    return FileFingerprint(rel_path=path, sha256=sha, size_bytes=size, mtime_ns=1)


def test_init_workspace_creates_sqlite_db(tmp_path: Path) -> None:
    db_path = init_workspace(tmp_path)
    assert db_path == db_path_for_root(tmp_path)
    assert db_path.is_file()
    with ProvenanceDB.open(tmp_path) as db:
        assert db.count_runs() == 0
        assert db.get_all_known_outputs() == []


def test_record_run_and_query_inputs_outputs(workspace: Path) -> None:
    with ProvenanceDB.open(workspace) as db:
        run, ins, outs = db.record_run(
            command="python clean.py raw.csv clean.csv",
            command_argv=["python", "clean.py", "raw.csv", "clean.csv"],
            shell=False,
            cwd=".",
            started_at="2026-01-01T00:00:00.000Z",
            duration_ms=42,
            exit_code=0,
            git=GitMetadata(commit="abc1234", branch="main", dirty=True),
            python_version="3.11.9",
            platform_str="Linux-6.0",
            inputs=[_fp("raw.csv", "1" * 64, 120), _fp("clean.py", "2" * 64, 300)],
            outputs=[_fp("clean.csv", "3" * 64, 90)],
        )

        assert run.id == 1
        assert run.git_commit == "abc1234"
        assert run.git_branch == "main"
        assert run.git_dirty is True
        assert [a.rel_path for a in ins] == ["clean.py", "raw.csv"]
        assert [a.rel_path for a in outs] == ["clean.csv"]

        fetched = db.get_run(run.id)
        assert fetched == run
        assert len(db.get_run_inputs(run.id)) == 2
        assert len(db.get_run_outputs(run.id)) == 1


def test_latest_producing_run_returns_newest(workspace: Path) -> None:
    with ProvenanceDB.open(workspace) as db:
        r1, _, _ = db.record_run(
            command="cmd1",
            command_argv=["cmd1"],
            shell=False,
            cwd=".",
            started_at="2026-01-01T00:00:01.000Z",
            duration_ms=10,
            exit_code=0,
            git=GitMetadata(),
            python_version="3.11.9",
            platform_str="test",
            inputs=[_fp("in.txt", "a" * 64)],
            outputs=[_fp("out.txt", "b" * 64)],
        )
        r2, _, _ = db.record_run(
            command="cmd2",
            command_argv=["cmd2"],
            shell=False,
            cwd=".",
            started_at="2026-01-01T00:00:02.000Z",
            duration_ms=15,
            exit_code=0,
            git=GitMetadata(),
            python_version="3.11.9",
            platform_str="test",
            inputs=[_fp("in.txt", "c" * 64)],
            outputs=[_fp("out.txt", "d" * 64)],
        )

        latest = db.get_latest_producing_run("out.txt")
        assert latest is not None
        latest_run, latest_art = latest
        assert latest_run.id == r2.id
        assert latest_run.id != r1.id
        assert latest_art.sha256 == "d" * 64

        known = db.get_all_known_outputs()
        assert len(known) == 1
        assert known[0][0] == "out.txt"
        assert known[0][1].id == r2.id


def test_downstream_runs_and_history_ordering(workspace: Path) -> None:
    with ProvenanceDB.open(workspace) as db:
        for idx in range(1, 5):
            db.record_run(
                command=f"step {idx}",
                command_argv=["step", str(idx)],
                shell=False,
                cwd=".",
                started_at=f"2026-01-01T00:00:0{idx}.000Z",
                duration_ms=idx * 5,
                exit_code=0,
                git=GitMetadata(),
                python_version="3.11.9",
                platform_str="test",
                inputs=[_fp("shared.csv", "a" * 64)],
                outputs=[_fp(f"out_{idx}.txt", str(idx) * 64)],
            )

        downstream = db.get_downstream_runs("shared.csv")
        assert [r.id for r in downstream] == [1, 2, 3, 4]

        history = db.get_run_history(limit=2)
        assert [h.run.id for h in history] == [4, 3]
        assert db.count_runs() == 4

"""Tests for workspace scanning, ignore rules, and command tracking."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from whyfile.scanner import hash_file, scan_workspace
from whyfile.tracker import capture_git_metadata, run_tracked


def test_hash_file_matches_hashlib(tmp_path: Path) -> None:
    payload = b"hello whyfile provenance\x00\xff" * 2000
    f = tmp_path / "sample.bin"
    f.write_bytes(payload)
    assert hash_file(f) == hashlib.sha256(payload).hexdigest()


def test_scan_workspace_respects_defaults_and_whyfileignore(workspace: Path) -> None:
    (workspace / "keep.txt").write_text("ok", encoding="utf-8")
    (workspace / "nested").mkdir()
    (workspace / "nested" / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")

    # Default ignored locations
    (workspace / "__pycache__").mkdir()
    (workspace / "__pycache__" / "foo.pyc").write_bytes(b"123")
    (workspace / "node_modules" / "pkg").mkdir(parents=True)
    (workspace / "node_modules" / "pkg" / "index.js").write_text("export {}", encoding="utf-8")
    (workspace / ".git").mkdir()
    (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    # Custom .whyfileignore rules
    (workspace / ".whyfileignore").write_text(
        "# Ignore scratch files\n*.tmp\nscratch/\n", encoding="utf-8"
    )
    (workspace / "temp.tmp").write_text("ignore me", encoding="utf-8")
    (workspace / "scratch").mkdir()
    (workspace / "scratch" / "junk.txt").write_text("ignore me too", encoding="utf-8")

    snap = scan_workspace(workspace)
    assert "keep.txt" in snap
    assert "nested/data.csv" in snap
    assert "__pycache__/foo.pyc" not in snap
    assert "node_modules/pkg/index.js" not in snap
    assert ".git/HEAD" not in snap
    assert ".whyfile/provenance.db" not in snap
    assert "temp.tmp" not in snap
    assert "scratch/junk.txt" not in snap


def test_run_tracked_detects_script_and_positional_inputs(workspace: Path) -> None:
    (workspace / "raw.txt").write_text("hello world\n", encoding="utf-8")
    (workspace / "upper.py").write_text(
        "import sys; from pathlib import Path; "
        "Path(sys.argv[2]).write_text(Path(sys.argv[1]).read_text().upper())\n",
        encoding="utf-8",
    )

    res = run_tracked(
        [sys.executable, "upper.py", "raw.txt", "out.txt"],
        workspace,
        capture_output=True,
    )
    assert res.exit_code == 0
    assert {a.rel_path for a in res.inputs} == {"upper.py", "raw.txt"}
    assert {a.rel_path for a in res.outputs} == {"out.txt"}
    assert (workspace / "out.txt").read_text(encoding="utf-8") == "HELLO WORLD\n"


def test_run_tracked_detects_flag_equals_inputs_and_avoids_output_self_loop(
    workspace: Path,
) -> None:
    (workspace / "in.txt").write_text("first", encoding="utf-8")
    (workspace / "out.txt").write_text("old-content", encoding="utf-8")
    (workspace / "proc.py").write_text(
        "import argparse; from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--input'); p.add_argument('--output')\n"
        "a = p.parse_args()\n"
        "Path(a.output).write_text(Path(a.input).read_text() + '!')\n",
        encoding="utf-8",
    )

    res = run_tracked(
        [sys.executable, "proc.py", "--input=in.txt", "--output=out.txt"],
        workspace,
        capture_output=True,
    )
    assert res.exit_code == 0
    input_paths = {a.rel_path for a in res.inputs}
    output_paths = {a.rel_path for a in res.outputs}
    assert input_paths == {"proc.py", "in.txt"}
    assert output_paths == {"out.txt"}
    assert "out.txt" not in input_paths


def test_run_tracked_detects_shell_redirection_inputs_and_outputs(workspace: Path) -> None:
    (workspace / "raw.txt").write_text("redir line\n", encoding="utf-8")
    (workspace / "pipe.py").write_text(
        "import sys; sys.stdout.write(sys.stdin.read().upper())\n",
        encoding="utf-8",
    )
    cmd = f'"{sys.executable}" pipe.py < raw.txt > redirected.txt'
    res = run_tracked(cmd, workspace, capture_output=True)
    assert res.exit_code == 0
    assert {a.rel_path for a in res.inputs} == {"pipe.py", "raw.txt"}
    assert {a.rel_path for a in res.outputs} == {"redirected.txt"}
    assert (workspace / "redirected.txt").read_text(encoding="utf-8").strip() == "REDIR LINE"


def test_run_tracked_supports_explicit_inputs_and_outputs(workspace: Path) -> None:
    (workspace / "hidden_cfg.json").write_text('{"scale": 3}', encoding="utf-8")
    (workspace / "make.py").write_text(
        "import json; from pathlib import Path\n"
        "cfg = json.loads(Path('hidden_cfg.json').read_text())\n"
        "Path('result.txt').write_text(str(cfg['scale'] * 10))\n",
        encoding="utf-8",
    )

    res = run_tracked(
        [sys.executable, "make.py"],
        workspace,
        explicit_inputs=["hidden_cfg.json"],
        capture_output=True,
    )
    assert res.exit_code == 0
    assert {"make.py", "hidden_cfg.json"} == {a.rel_path for a in res.inputs}
    assert {"result.txt"} == {a.rel_path for a in res.outputs}


def test_run_tracked_preserves_nonzero_exit_code_and_missing_command(workspace: Path) -> None:
    fail = run_tracked(
        [sys.executable, "-c", "import sys; sys.exit(7)"],
        workspace,
        capture_output=True,
    )
    assert fail.exit_code == 7
    assert fail.run.exit_code == 7

    missing = run_tracked(
        ["definitely_not_a_real_command_whyfile_xyz_123"],
        workspace,
        capture_output=True,
    )
    assert missing.exit_code == 127


def test_capture_git_metadata_gracefully_null_outside_git_repo(tmp_path: Path) -> None:
    meta = capture_git_metadata(tmp_path)
    assert meta.commit is None
    assert meta.branch is None
    assert meta.dirty is None

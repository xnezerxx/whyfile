"""End-to-end CLI tests covering all subcommands, flags, JSON modes, and exit codes."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from whyfile.cli import main


def test_cli_init_and_version(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--root", str(tmp_path), "init"])
    assert code == 0
    assert (tmp_path / ".whyfile" / "provenance.db").is_file()
    out = capsys.readouterr().out
    assert "Initialized WhyFile provenance database" in out

    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    assert "whyfile 0.1.0" in capsys.readouterr().out


def test_cli_run_with_explicit_in_and_passthrough_flags(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (workspace / "cfg.txt").write_text("v1", encoding="utf-8")
    (workspace / "tool.py").write_text(
        "import sys; from pathlib import Path\n"
        "flag = sys.argv[1]\n"
        "Path('out.txt').write_text(Path('cfg.txt').read_text() + ':' + flag)\n",
        encoding="utf-8",
    )

    code = main(
        [
            "--root",
            str(workspace),
            "run",
            "--in",
            "cfg.txt",
            "--",
            sys.executable,
            "tool.py",
            "--custom-flag",
        ]
    )
    assert code == 0
    assert (workspace / "out.txt").read_text(encoding="utf-8") == "v1:--custom-flag"

    # Missing command returns exit code 2
    err_code = main(["--root", str(workspace), "run", "--"])
    assert err_code == 2
    assert "missing command" in capsys.readouterr().err


def test_cli_run_propagates_child_exit_code(workspace: Path) -> None:
    code = main(
        [
            "--root",
            str(workspace),
            "run",
            "--quiet",
            "--",
            sys.executable,
            "-c",
            "import sys; sys.exit(42)",
        ]
    )
    assert code == 42


def test_cli_explain_stale_impact_history_json_and_exit_codes(
    three_stage_pipeline: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root_args = ["--root", str(three_stage_pipeline)]

    # Fresh -> stale --exit-code returns 0
    assert main([*root_args, "stale", "--exit-code"]) == 0
    assert "All clear!" in capsys.readouterr().out

    # Mutate raw.csv -> stale --exit-code returns 1
    (three_stage_pipeline / "raw.csv").write_text("changed\n", encoding="utf-8")
    assert main([*root_args, "stale", "--exit-code", "--json"]) == 1
    stale_payload = json.loads(capsys.readouterr().out)
    assert stale_payload["has_stale"] is True
    assert stale_payload["stale_count"] == 3

    # Explain JSON
    assert main([*root_args, "explain", "report.md", "--json"]) == 0
    explain_payload = json.loads(capsys.readouterr().out)
    assert explain_payload["status"] == "STALE"
    assert explain_payload["root_causes"] == ["raw.csv"]

    # Impact JSON
    assert main([*root_args, "impact", "raw.csv", "--json"]) == 0
    impact_payload = json.loads(capsys.readouterr().out)
    assert impact_payload["total_affected"] == 3

    # History JSON
    assert main([*root_args, "history", "--limit", "2", "--json"]) == 0
    hist_payload = json.loads(capsys.readouterr().out)
    assert len(hist_payload) == 2
    assert hist_payload[0]["id"] > hist_payload[1]["id"]


def test_cli_replay_dry_run_and_execute(
    three_stage_pipeline: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root_args = ["--root", str(three_stage_pipeline)]
    (three_stage_pipeline / "raw.csv").write_text("one\ntwo\n", encoding="utf-8")

    assert main([*root_args, "replay", "report.md", "--dry-run", "--json"]) == 0
    dry_data = json.loads(capsys.readouterr().out)
    assert dry_data["dry_run"] is True
    assert dry_data["plan"]["step_count"] == 3

    assert main([*root_args, "replay", "report.md"]) == 0
    out = capsys.readouterr().out
    assert "REPLAY COMPLETE" in out
    assert main([*root_args, "stale", "--exit-code"]) == 0


def test_cli_graph_outputs_all_formats(
    three_stage_pipeline: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root_args = ["--root", str(three_stage_pipeline)]

    html_out = tmp_path / "dag.html"
    assert main([*root_args, "graph", "--format", "html", "-o", str(html_out)]) == 0
    assert html_out.is_file()
    assert "WhyFile DAG Explorer" in html_out.read_text(encoding="utf-8")
    capsys.readouterr()

    assert main([*root_args, "graph", "--format", "mermaid"]) == 0
    assert "flowchart LR" in capsys.readouterr().out

    assert main([*root_args, "graph", "--format", "dot"]) == 0
    assert "digraph whyfile" in capsys.readouterr().out

    assert main([*root_args, "graph", "--format", "json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["summary"]["runs"] == 3


def test_cli_hook_and_demo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for shell in ("powershell", "bash", "zsh"):
        assert main(["hook", shell]) == 0
        out = capsys.readouterr().out
        assert "whyfile run --" in out

    demo_dir = tmp_path / "cli_demo"
    assert main(["demo", "--dir", str(demo_dir)]) == 0
    out = capsys.readouterr().out
    assert "DETERMINISTIC MATCH" in out
    assert (demo_dir / "lineage.html").is_file()

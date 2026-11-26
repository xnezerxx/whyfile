"""Tests for causal lineage explain, stale detection, impact analysis, and replay."""

from __future__ import annotations

import sys
from pathlib import Path

from whyfile.analyzer import execute_replay, explain, find_stale, impact, plan_replay
from whyfile.models import ArtifactStatus
from whyfile.tracker import run_tracked


def test_multistage_pipeline_starts_fresh(three_stage_pipeline: Path) -> None:
    node = explain(three_stage_pipeline, "report.md")
    assert node.status == ArtifactStatus.FRESH
    assert node.producing_run is not None
    assert node.root_causes == []
    assert {c.rel_path for c in node.inputs} == {"scripts/render.py", "summary.json"}

    summary_node = next(c for c in node.inputs if c.rel_path == "summary.json")
    assert summary_node.status == ArtifactStatus.FRESH
    clean_node = next(c for c in summary_node.inputs if c.rel_path == "clean.csv")
    assert clean_node.status == ArtifactStatus.FRESH
    raw_node = next(c for c in clean_node.inputs if c.rel_path == "raw.csv")
    assert raw_node.status == ArtifactStatus.SOURCE

    report = find_stale(three_stage_pipeline)
    assert report.total_tracked_outputs == 3
    assert report.fresh_count == 3
    assert not report.has_stale


def test_source_data_change_propagates_stale_transitively(three_stage_pipeline: Path) -> None:
    (three_stage_pipeline / "raw.csv").write_text("alpha\nbeta\ngamma\ndelta\n", encoding="utf-8")

    node = explain(three_stage_pipeline, "report.md")
    assert node.status == ArtifactStatus.STALE
    assert node.root_causes == ["raw.csv"]

    stale_report = find_stale(three_stage_pipeline)
    assert stale_report.has_stale
    assert stale_report.fresh_count == 0
    assert {item.rel_path for item in stale_report.stale_items} == {
        "clean.csv",
        "summary.json",
        "report.md",
    }
    for item in stale_report.stale_items:
        assert item.status == ArtifactStatus.STALE
        assert item.root_causes == ("raw.csv",)


def test_script_change_marks_downstream_outputs_stale(three_stage_pipeline: Path) -> None:
    # Modify stage-1 script logic (add a comment/change formatting)
    clean_py = three_stage_pipeline / "scripts" / "clean.py"
    clean_py.write_text(
        clean_py.read_text(encoding="utf-8") + "\n# updated normalization rule\n",
        encoding="utf-8",
    )

    node = explain(three_stage_pipeline, "report.md")
    assert node.status == ArtifactStatus.STALE
    assert node.root_causes == ["scripts/clean.py"]

    stale = find_stale(three_stage_pipeline)
    assert len(stale.stale_items) == 3
    assert all("scripts/clean.py" in item.root_causes for item in stale.stale_items)


def test_partial_rerun_updates_stage1_but_keeps_downstream_stale(
    three_stage_pipeline: Path,
) -> None:
    (three_stage_pipeline / "raw.csv").write_text("alpha\nbeta\ngamma\ndelta\n", encoding="utf-8")
    # Re-run ONLY stage 1
    r = run_tracked(
        [sys.executable, "scripts/clean.py", "raw.csv", "clean.csv"],
        three_stage_pipeline,
        capture_output=True,
    )
    assert r.exit_code == 0

    assert explain(three_stage_pipeline, "clean.csv").status == ArtifactStatus.FRESH
    summary_explain = explain(three_stage_pipeline, "summary.json")
    assert summary_explain.status == ArtifactStatus.STALE
    assert summary_explain.root_causes == ["clean.csv"]

    report_explain = explain(three_stage_pipeline, "report.md")
    assert report_explain.status == ArtifactStatus.STALE
    assert report_explain.root_causes == ["clean.csv"]


def test_modified_outside_detection(three_stage_pipeline: Path) -> None:
    # Hand-edit derived file outside whyfile
    (three_stage_pipeline / "summary.json").write_text('{"tampered": true}\n', encoding="utf-8")

    summary_node = explain(three_stage_pipeline, "summary.json")
    assert summary_node.status == ArtifactStatus.MODIFIED_OUTSIDE
    assert "summary.json" in summary_node.root_causes

    report_node = explain(three_stage_pipeline, "report.md")
    assert report_node.status == ArtifactStatus.STALE
    assert "summary.json" in report_node.root_causes


def test_missing_output_and_missing_source_detection(three_stage_pipeline: Path) -> None:
    (three_stage_pipeline / "report.md").unlink()
    missing_node = explain(three_stage_pipeline, "report.md")
    assert missing_node.status == ArtifactStatus.MISSING

    # Now delete the raw source too
    (three_stage_pipeline / "raw.csv").unlink()
    clean_node = explain(three_stage_pipeline, "clean.csv")
    assert clean_node.status == ArtifactStatus.STALE
    assert clean_node.root_causes == ["raw.csv"]


def test_diamond_dag_explain_and_replay_order(workspace: Path) -> None:
    (workspace / "a.txt").write_text("seed", encoding="utf-8")
    (workspace / "make_b.py").write_text(
        "from pathlib import Path; Path('b.txt').write_text(Path('a.txt').read_text() + '-B')\n",
        encoding="utf-8",
    )
    (workspace / "make_c.py").write_text(
        "from pathlib import Path; Path('c.txt').write_text(Path('a.txt').read_text() + '-C')\n",
        encoding="utf-8",
    )
    (workspace / "merge.py").write_text(
        "from pathlib import Path; "
        "Path('d.txt').write_text(Path('b.txt').read_text() + '+' + Path('c.txt').read_text())\n",
        encoding="utf-8",
    )

    py = sys.executable
    run_tracked([py, "make_b.py"], workspace, explicit_inputs=["a.txt"], capture_output=True)
    run_tracked([py, "make_c.py"], workspace, explicit_inputs=["a.txt"], capture_output=True)
    run_tracked(
        [py, "merge.py"],
        workspace,
        explicit_inputs=["b.txt", "c.txt"],
        capture_output=True,
    )

    node = explain(workspace, "d.txt")
    assert node.status == ArtifactStatus.FRESH
    assert not node.cycle_detected

    plan = plan_replay(workspace, "d.txt")
    assert len(plan.steps) == 3
    # Merge step MUST be last
    assert plan.steps[-1].expected_outputs[0].rel_path == "d.txt"
    first_two = {s.expected_outputs[0].rel_path for s in plan.steps[:2]}
    assert first_two == {"b.txt", "c.txt"}


def test_forward_impact_direct_and_transitive(three_stage_pipeline: Path) -> None:
    imp = impact(three_stage_pipeline, "raw.csv")
    assert imp.source_path == "raw.csv"
    assert imp.source_status == ArtifactStatus.SOURCE
    assert [e.rel_path for e in imp.direct_dependents] == ["clean.csv"]
    assert [e.rel_path for e in imp.transitive_dependents] == ["summary.json", "report.md"]
    assert len(imp.affected_runs) == 3

    script_imp = impact(three_stage_pipeline, "scripts/summarize.py")
    assert [e.rel_path for e in script_imp.direct_dependents] == ["summary.json"]
    assert [e.rel_path for e in script_imp.transitive_dependents] == ["report.md"]


def test_replay_dry_run_and_real_execution_restores_freshness(
    three_stage_pipeline: Path,
) -> None:
    (three_stage_pipeline / "raw.csv").write_text("alpha\nbeta\ngamma\ndelta\n", encoding="utf-8")
    assert find_stale(three_stage_pipeline).has_stale

    dry = execute_replay(three_stage_pipeline, "report.md", dry_run=True)
    assert dry.dry_run is True
    assert dry.succeeded is True
    assert len(dry.plan.steps) == 3
    assert dry.step_results == ()
    # Still stale after dry-run
    assert find_stale(three_stage_pipeline).has_stale

    real = execute_replay(three_stage_pipeline, "report.md", dry_run=False, capture_output=True)
    assert real.succeeded is True
    assert len(real.step_results) == 3
    assert real.target_verification is not None
    # Digest changed because raw.csv changed!
    assert real.target_verification.deterministic is False
    assert "Total items: 4" in (three_stage_pipeline / "report.md").read_text(encoding="utf-8")

    # Workspace must now be 100% FRESH
    post_stale = find_stale(three_stage_pipeline)
    assert not post_stale.has_stale
    assert post_stale.fresh_count == 3


def test_replay_determinism_verification_detects_match_and_drift(
    three_stage_pipeline: Path,
) -> None:
    # Pure deterministic pipeline: replaying without upstream changes produces identical SHA-256
    det = execute_replay(three_stage_pipeline, "report.md", dry_run=False, capture_output=True)
    assert det.succeeded is True
    assert det.all_deterministic is True
    assert det.target_verification is not None
    assert det.target_verification.deterministic is True

    # Non-deterministic script (writes incremental counter on each run)
    (three_stage_pipeline / "counter.txt").write_text("0", encoding="utf-8")
    (three_stage_pipeline / "nondet.py").write_text(
        "from pathlib import Path\n"
        "n = int(Path('counter.txt').read_text()) + 1\n"
        "Path('counter.txt').write_text(str(n))\n"
        "Path('nondet_out.txt').write_text(f'run-{n}\\n')\n",
        encoding="utf-8",
    )
    run_tracked(
        [sys.executable, "nondet.py"],
        three_stage_pipeline,
        explicit_outputs=["nondet_out.txt"],
        capture_output=True,
    )
    nondet_replay = execute_replay(
        three_stage_pipeline, "nondet_out.txt", dry_run=False, capture_output=True
    )
    assert nondet_replay.succeeded is True
    assert nondet_replay.target_verification is not None
    assert nondet_replay.target_verification.deterministic is False


def test_replay_stops_on_failing_step(workspace: Path) -> None:
    (workspace / "step.py").write_text(
        "import sys; from pathlib import Path\n"
        "if Path('fail.flag').exists(): sys.exit(3)\n"
        "Path('artifact.txt').write_text('ok')\n",
        encoding="utf-8",
    )
    run_tracked([sys.executable, "step.py"], workspace, capture_output=True)
    (workspace / "fail.flag").write_text("boom", encoding="utf-8")

    res = execute_replay(workspace, "artifact.txt", dry_run=False, capture_output=True)
    assert res.succeeded is False
    assert len(res.step_results) == 1
    assert res.step_results[0].exit_code == 3

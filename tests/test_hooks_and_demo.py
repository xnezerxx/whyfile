"""Tests for shell integration hooks and the built-in 3-stage interactive demo."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from whyfile.demo import run_demo
from whyfile.hooks import generate_hook
from whyfile.models import ArtifactStatus


def test_generate_hook_powershell() -> None:
    script = generate_hook("powershell")
    assert "function wf" in script
    assert "whyfile run -- @args" in script
    assert "whyfile explain" in script


def test_generate_hook_bash() -> None:
    script = generate_hook("bash")
    assert "wf()" in script
    assert 'whyfile run -- "$@"' in script
    assert "wfs()" in script


def test_generate_hook_zsh() -> None:
    script = generate_hook("zsh")
    assert "wf()" in script
    assert 'whyfile run -- "$@"' in script
    assert "add-zsh-hook" in script


def test_generate_hook_unsupported_shell_raises() -> None:
    with pytest.raises(ValueError, match="Unsupported shell"):
        generate_hook("fish")


def test_run_demo_end_to_end(tmp_path: Path) -> None:
    demo_dir = tmp_path / "demo_run"
    buf = io.StringIO()
    result = run_demo(target_dir=demo_dir, stream=buf, color=False)

    assert result.workspace == demo_dir.resolve()
    assert result.initial_explain.status == ArtifactStatus.FRESH
    assert result.stale_report.has_stale is True
    assert len(result.stale_report.stale_items) == 3
    assert result.stale_explain.status == ArtifactStatus.STALE
    assert result.stale_explain.root_causes == ["raw.csv"]

    assert [e.rel_path for e in result.impact_report.direct_dependents] == ["clean.csv"]
    assert len(result.impact_report.transitive_dependents) == 2

    assert result.lineage_html_path.is_file()
    html_text = result.lineage_html_path.read_text(encoding="utf-8")
    assert "WhyFile DAG Explorer" in html_text
    assert "STALE" in html_text

    assert result.dry_run_replay.dry_run is True
    assert len(result.dry_run_replay.plan.steps) == 3

    assert result.executed_replay.succeeded is True
    assert result.post_replay_stale.has_stale is False
    assert result.post_replay_stale.fresh_count == 3

    assert result.determinism_replay.succeeded is True
    assert result.determinism_replay.all_deterministic is True
    assert "DETERMINISTIC MATCH" in buf.getvalue()

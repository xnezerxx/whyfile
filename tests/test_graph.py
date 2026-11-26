"""Tests for Mermaid, DOT, JSON, and interactive HTML DAG exporters."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from whyfile.graph import build_provenance_graph, export_graph
from whyfile.tracker import run_tracked


def test_export_mermaid_contains_nodes_edges_and_classes(three_stage_pipeline: Path) -> None:
    (three_stage_pipeline / "raw.csv").write_text("mutated\n", encoding="utf-8")
    mmd = export_graph(three_stage_pipeline, fmt="mermaid")

    assert mmd.startswith("flowchart LR")
    assert "raw.csv" in mmd
    assert "report.md" in mmd
    assert ":::stale" in mmd
    assert ":::command" in mmd
    assert "-->" in mmd
    assert "classDef fresh" in mmd


def test_export_dot_valid_digraph(three_stage_pipeline: Path) -> None:
    dot = export_graph(three_stage_pipeline, fmt="dot")
    assert dot.startswith("digraph whyfile {")
    assert dot.strip().endswith("}")
    assert "clean.csv" in dot
    assert "summary.json" in dot
    assert "shape=hexagon" in dot
    assert "->" in dot


def test_export_json_schema_and_counts(three_stage_pipeline: Path) -> None:
    raw = export_graph(three_stage_pipeline, fmt="json")
    data = json.loads(raw)

    assert data["schema_version"] == "1.0"
    assert data["summary"]["runs"] == 3
    assert data["summary"]["fresh"] == 3
    assert data["summary"]["stale"] == 0
    assert len(data["artifacts"]) == 7  # raw.csv + 3 scripts + 3 outputs
    assert len(data["edges"]) > 0


def test_export_html_self_contained_and_safe_escaping(workspace: Path) -> None:
    # Include tricky characters in command to confirm script-tag escaping
    (workspace / "gen.py").write_text(
        "import sys; from pathlib import Path; Path('out.txt').write_text(sys.argv[1])\n",
        encoding="utf-8",
    )
    run_tracked(
        [sys.executable, "gen.py", "</script><img src=x onerror=alert(1)>"],
        workspace,
        capture_output=True,
    )

    doc = export_graph(workspace, fmt="html")
    assert "<!DOCTYPE html>" in doc
    assert "WhyFile DAG Explorer" in doc
    assert "const GRAPH_DATA =" in doc
    # Zero external CDN script/style dependencies (SVG namespace URI is standard)
    assert "https://" not in doc
    assert "<script src=" not in doc
    assert '<link rel="stylesheet"' not in doc
    # Embedded JSON must escape `<` so `</script>` cannot break out
    assert "</script><img" not in doc
    assert "\\u003c/script\\u003e" in doc


def test_graph_scoped_to_single_target(three_stage_pipeline: Path) -> None:
    # Add an unrelated branch
    (three_stage_pipeline / "other.py").write_text(
        "from pathlib import Path; Path('unrelated.txt').write_text('hi')\n",
        encoding="utf-8",
    )
    run_tracked([sys.executable, "other.py"], three_stage_pipeline, capture_output=True)

    full = build_provenance_graph(three_stage_pipeline)
    scoped = build_provenance_graph(three_stage_pipeline, target_path="clean.csv")

    full_paths = {a.rel_path for a in full.artifacts}
    scoped_paths = {a.rel_path for a in scoped.artifacts}

    assert "unrelated.txt" in full_paths
    assert "report.md" in full_paths
    assert scoped_paths == {"clean.csv", "raw.csv", "scripts/clean.py"}


def test_graph_empty_workspace_and_invalid_format(workspace: Path) -> None:
    mmd = export_graph(workspace, fmt="mermaid")
    assert "No tracked provenance yet" in mmd
    html_doc = export_graph(workspace, fmt="html")
    assert "No Tracked Provenance Yet" in html_doc

    with pytest.raises(ValueError, match="Unsupported graph format"):
        export_graph(workspace, fmt="svg")

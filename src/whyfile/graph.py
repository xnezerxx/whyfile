"""Provenance graph builders and exporters (Mermaid, DOT, JSON, Interactive HTML)."""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from whyfile.analyzer import _LiveFileCache, _build_lineage
from whyfile.db import ProvenanceDB, utc_now_iso
from whyfile.models import ArtifactStatus, LineageNode, RunRecord
from whyfile.scanner import normalize_rel_path


@dataclass(frozen=True)
class GraphArtifactNode:
    """Artifact vertex in an exported provenance DAG."""

    node_id: str
    rel_path: str
    status: ArtifactStatus
    current_sha256: str | None
    recorded_sha256: str | None
    current_size_bytes: int | None
    recorded_size_bytes: int | None
    producing_run_id: int | None
    root_causes: tuple[str, ...]
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.node_id,
            "kind": "artifact",
            "rel_path": self.rel_path,
            "status": self.status.value,
            "current_sha256": self.current_sha256,
            "recorded_sha256": self.recorded_sha256,
            "current_size_bytes": self.current_size_bytes,
            "recorded_size_bytes": self.recorded_size_bytes,
            "producing_run_id": self.producing_run_id,
            "root_causes": list(self.root_causes),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class GraphRunNode:
    """Command-run vertex in an exported provenance DAG."""

    node_id: str
    run: RunRecord

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.node_id,
            "kind": "run",
            **self.run.to_dict(),
        }


@dataclass(frozen=True)
class GraphEdge:
    """Directed causal edge between an artifact and a run."""

    source: str
    target: str
    role: str  # 'input' (artifact -> run) | 'output' (run -> artifact)

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "target": self.target, "role": self.role}


@dataclass(frozen=True)
class ProvenanceGraph:
    """Complete serializable provenance DAG snapshot."""

    project_name: str
    generated_at: str
    artifacts: tuple[GraphArtifactNode, ...]
    runs: tuple[GraphRunNode, ...]
    edges: tuple[GraphEdge, ...]

    def summary_counts(self) -> dict[str, int]:
        counts = {
            "artifacts": len(self.artifacts),
            "runs": len(self.runs),
            "edges": len(self.edges),
            "fresh": 0,
            "stale": 0,
            "modified_outside": 0,
            "missing": 0,
            "source": 0,
        }
        for art in self.artifacts:
            key = art.status.value.lower()
            if key in counts:
                counts[key] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "project_name": self.project_name,
            "generated_at": self.generated_at,
            "summary": self.summary_counts(),
            "artifacts": [a.to_dict() for a in self.artifacts],
            "runs": [r.to_dict() for r in self.runs],
            "edges": [e.to_dict() for e in self.edges],
        }


def build_provenance_graph(
    root: Path | str,
    target_path: Path | str | None = None,
) -> ProvenanceGraph:
    """Build the active provenance graph for the workspace or a specific target file."""
    root_path = Path(root).resolve()
    cache = _LiveFileCache(root_path)

    artifacts_by_path: dict[str, GraphArtifactNode] = {}
    runs_by_id: dict[int, RunRecord] = {}
    edges_set: set[tuple[str, str, str]] = set()
    art_id_map: dict[str, str] = {}

    def _art_id(rel_path: str) -> str:
        if rel_path not in art_id_map:
            art_id_map[rel_path] = f"art_{len(art_id_map)}"
        return art_id_map[rel_path]

    def _run_id(rid: int) -> str:
        return f"run_{rid}"

    _STATUS_PRIORITY = {
        ArtifactStatus.MISSING: 5,
        ArtifactStatus.MODIFIED_OUTSIDE: 4,
        ArtifactStatus.STALE: 3,
        ArtifactStatus.FRESH: 2,
        ArtifactStatus.SOURCE: 1,
    }

    def _ingest_lineage(node: LineageNode) -> None:
        aid = _art_id(node.rel_path)
        existing = artifacts_by_path.get(node.rel_path)
        if existing is None or (
            _STATUS_PRIORITY[node.status] > _STATUS_PRIORITY[existing.status]
        ):
            artifacts_by_path[node.rel_path] = GraphArtifactNode(
                node_id=aid,
                rel_path=node.rel_path,
                status=node.status,
                current_sha256=node.current_sha256,
                recorded_sha256=node.recorded_sha256,
                current_size_bytes=node.current_size_bytes,
                recorded_size_bytes=node.recorded_size_bytes,
                producing_run_id=node.producing_run.id if node.producing_run else None,
                root_causes=tuple(node.root_causes),
                reasons=tuple(node.reasons),
            )

        if node.producing_run is not None:
            rid = node.producing_run.id
            runs_by_id[rid] = node.producing_run
            r_node_id = _run_id(rid)
            edges_set.add((r_node_id, aid, "output"))
            for child in node.inputs:
                child_aid = _art_id(child.rel_path)
                edges_set.add((child_aid, r_node_id, "input"))
                _ingest_lineage(child)

    with ProvenanceDB.open(root_path) as db:
        if target_path is not None:
            rel = normalize_rel_path(root_path, target_path)
            root_node = _build_lineage(db, cache, rel)
            _ingest_lineage(root_node)
        else:
            known_outputs = db.get_all_known_outputs()
            for rel_path, _run, _art in known_outputs:
                node = _build_lineage(db, cache, rel_path)
                _ingest_lineage(node)

    artifacts = tuple(sorted(artifacts_by_path.values(), key=lambda a: a.rel_path))
    runs = tuple(
        GraphRunNode(node_id=_run_id(r.id), run=r)
        for r in sorted(runs_by_id.values(), key=lambda r: r.id)
    )
    edges = tuple(
        GraphEdge(source=s, target=t, role=role)
        for s, t, role in sorted(edges_set)
    )

    return ProvenanceGraph(
        project_name=root_path.name or "workspace",
        generated_at=utc_now_iso(),
        artifacts=artifacts,
        runs=runs,
        edges=edges,
    )


def _truncate(text: str, limit: int = 44) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _escape_mermaid(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace('"', "'")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def export_mermaid(graph: ProvenanceGraph) -> str:
    """Render a provenance DAG as a Mermaid flowchart."""
    lines = ["flowchart LR"]
    if not graph.artifacts and not graph.runs:
        lines.append('    empty["No tracked provenance yet — run whyfile run -- <cmd>"]')
        return "\n".join(lines) + "\n"

    status_to_class = {
        ArtifactStatus.FRESH: "fresh",
        ArtifactStatus.STALE: "stale",
        ArtifactStatus.MODIFIED_OUTSIDE: "modified",
        ArtifactStatus.MISSING: "missing",
        ArtifactStatus.SOURCE: "source",
    }

    for art in graph.artifacts:
        label = _escape_mermaid(f"{art.rel_path} [{art.status.value}]")
        cls = status_to_class[art.status]
        lines.append(f'    {art.node_id}(["{label}"]):::{cls}')

    for run_node in graph.runs:
        r = run_node.run
        cmd_short = _escape_mermaid(_truncate(r.command, 42))
        lines.append(f'    {run_node.node_id}{{{{"#{r.id}: {cmd_short}"}}}}:::command')

    for edge in graph.edges:
        lines.append(f"    {edge.source} --> {edge.target}")

    lines.extend(
        [
            "",
            "    classDef fresh fill:#064e3b,stroke:#10b981,color:#ecfdf5,stroke-width:2px;",
            "    classDef stale fill:#78350f,stroke:#f59e0b,color:#fffbeb,stroke-width:2px;",
            "    classDef modified fill:#7c2d12,stroke:#f97316,color:#fff7ed,stroke-width:2px;",
            "    classDef missing fill:#7f1d1d,stroke:#ef4444,color:#fef2f2,stroke-width:2px;",
            "    classDef source fill:#1e1b4b,stroke:#6366f1,color:#eef2ff,stroke-width:2px;",
            "    classDef command fill:#083344,stroke:#06b6d4,color:#ecfeff,stroke-width:2px;",
        ]
    )
    return "\n".join(lines) + "\n"


def _escape_dot(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def export_dot(graph: ProvenanceGraph) -> str:
    """Render a provenance DAG in Graphviz DOT format."""
    status_colors = {
        ArtifactStatus.FRESH: ("#064e3b", "#10b981", "#ecfdf5"),
        ArtifactStatus.STALE: ("#78350f", "#f59e0b", "#fffbeb"),
        ArtifactStatus.MODIFIED_OUTSIDE: ("#7c2d12", "#f97316", "#fff7ed"),
        ArtifactStatus.MISSING: ("#7f1d1d", "#ef4444", "#fef2f2"),
        ArtifactStatus.SOURCE: ("#1e1b4b", "#6366f1", "#eef2ff"),
    }

    lines = [
        "digraph whyfile {",
        '    rankdir=LR;',
        '    bgcolor="#090d16";',
        '    node [fontname="monospace", fontsize=10, style="filled,rounded", penwidth=1.6];',
        '    edge [color="#475569", arrowsize=0.8];',
    ]

    for art in graph.artifacts:
        fill, border, font = status_colors[art.status]
        sha_short = (art.current_sha256 or art.recorded_sha256 or "")[:10]
        label = _escape_dot(f"{art.rel_path}\\n[{art.status.value}] {sha_short}")
        lines.append(
            f'    {art.node_id} [shape=box, label="{label}", '
            f'fillcolor="{fill}", color="{border}", fontcolor="{font}"];'
        )

    for run_node in graph.runs:
        r = run_node.run
        label = _escape_dot(f"Run #{r.id}\\n{_truncate(r.command, 40)}")
        lines.append(
            f'    {run_node.node_id} [shape=hexagon, style="filled", label="{label}", '
            f'fillcolor="#083344", color="#06b6d4", fontcolor="#ecfeff"];'
        )

    for edge in graph.edges:
        edge_color = "#38bdf8" if edge.role == "output" else "#64748b"
        lines.append(f'    {edge.source} -> {edge.target} [color="{edge_color}"];')

    lines.append("}")
    return "\n".join(lines) + "\n"


def export_json(graph: ProvenanceGraph) -> str:
    """Serialize a provenance DAG to formatted JSON."""
    return json.dumps(graph.to_dict(), indent=2) + "\n"


def _safe_json_for_script_tag(data: dict[str, Any]) -> str:
    """Embed JSON safely inside a <script> element without closing-tag injection."""
    raw = json.dumps(data, separators=(",", ":"))
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def export_html(graph: ProvenanceGraph) -> str:
    """Render a self-contained dark forensic interactive HTML DAG Explorer."""
    title = html.escape(f"WhyFile Lineage Explorer — {graph.project_name}")
    project_label = html.escape(graph.project_name)
    payload_json = _safe_json_for_script_tag(graph.to_dict())

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
  :root {{
    --bg: #070b14;
    --surface: #0e1422;
    --surface-2: #151e31;
    --border: #1e293b;
    --border-bright: #334155;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --dim: #64748b;
    --fresh: #10b981;
    --fresh-bg: rgba(16, 185, 129, 0.14);
    --stale: #f59e0b;
    --stale-bg: rgba(245, 158, 11, 0.15);
    --modified: #f97316;
    --modified-bg: rgba(249, 115, 22, 0.16);
    --missing: #ef4444;
    --missing-bg: rgba(239, 68, 68, 0.16);
    --source: #818cf8;
    --source-bg: rgba(129, 140, 248, 0.14);
    --command: #06b6d4;
    --command-bg: rgba(6, 182, 212, 0.14);
    --mono: ui-monospace, "Cascadia Code", "JetBrains Mono", "Fira Code", Menlo, Consolas, monospace;
    --sans: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }}

  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    height: 100%;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    overflow: hidden;
  }}

  .app {{
    display: grid;
    grid-template-rows: 58px 1fr;
    height: 100vh;
    width: 100vw;
  }}

  header {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 0 18px;
    background: rgba(14, 20, 34, 0.94);
    border-bottom: 1px solid var(--border);
    backdrop-filter: blur(10px);
    z-index: 20;
  }}

  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }}

  .brand-mark {{
    width: 30px;
    height: 30px;
    border-radius: 8px;
    background: linear-gradient(135deg, #06b6d4 0%, #6366f1 100%);
    display: grid;
    place-items: center;
    font-family: var(--mono);
    font-weight: 800;
    font-size: 13px;
    color: #030712;
    box-shadow: 0 0 20px rgba(6, 182, 212, 0.25);
    flex-shrink: 0;
  }}

  .brand-title {{
    font-weight: 700;
    font-size: 14px;
    letter-spacing: -0.01em;
    white-space: nowrap;
  }}

  .brand-sub {{
    font-family: var(--mono);
    font-size: 11px;
    color: var(--muted);
    background: var(--surface-2);
    border: 1px solid var(--border);
    padding: 2px 8px;
    border-radius: 999px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 200px;
  }}

  .kpis {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }}

  .pill {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    font-family: var(--mono);
    font-size: 11px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--muted);
    cursor: pointer;
    transition: all 0.15s ease;
    user-select: none;
  }}

  .pill:hover {{ border-color: var(--border-bright); color: var(--text); }}
  .pill.active {{ border-color: #38bdf8; color: #f8fafc; box-shadow: 0 0 0 1px rgba(56, 189, 248, 0.35); }}

  .dot {{
    width: 7px;
    height: 7px;
    border-radius: 50%;
    display: inline-block;
  }}

  .toolbar {{
    display: flex;
    align-items: center;
    gap: 8px;
  }}

  .search-input {{
    background: #090e1a;
    border: 1px solid var(--border);
    color: var(--text);
    padding: 6px 10px;
    border-radius: 8px;
    font-family: var(--mono);
    font-size: 12px;
    width: 190px;
    outline: none;
    transition: border-color 0.15s ease;
  }}

  .search-input:focus {{ border-color: var(--command); }}

  .btn {{
    background: var(--surface-2);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 6px 10px;
    border-radius: 8px;
    font-family: var(--mono);
    font-size: 12px;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease;
  }}

  .btn:hover {{ background: #1e293b; border-color: var(--border-bright); }}

  .workspace {{
    display: grid;
    grid-template-columns: 1fr 370px;
    min-height: 0;
    position: relative;
  }}

  .canvas-wrap {{
    position: relative;
    overflow: hidden;
    background-color: var(--bg);
    background-image: radial-gradient(rgba(148, 163, 184, 0.14) 1px, transparent 1px);
    background-size: 24px 24px;
    cursor: grab;
  }}

  .canvas-wrap.dragging {{ cursor: grabbing; }}

  svg#dag {{
    width: 100%;
    height: 100%;
    display: block;
    user-select: none;
  }}

  .edge-path {{
    fill: none;
    stroke: #334155;
    stroke-width: 1.8;
    transition: stroke 0.2s ease, opacity 0.2s ease, stroke-width 0.2s ease;
  }}

  .edge-path.highlighted {{
    stroke: #38bdf8;
    stroke-width: 2.6;
    opacity: 1;
  }}

  .edge-path.dimmed {{ opacity: 0.14; }}

  .node-group {{
    cursor: pointer;
    transition: opacity 0.2s ease;
  }}

  .node-group.dimmed {{ opacity: 0.2; }}

  .node-rect {{
    transition: filter 0.15s ease, stroke-width 0.15s ease;
  }}

  .node-group:hover .node-rect {{
    filter: brightness(1.18);
  }}

  .node-group.selected .node-rect {{
    stroke-width: 2.8;
    filter: drop-shadow(0 0 12px rgba(56, 189, 248, 0.45));
  }}

  .legend-bar {{
    position: absolute;
    left: 16px;
    bottom: 16px;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 8px 14px;
    border-radius: 10px;
    background: rgba(14, 20, 34, 0.88);
    border: 1px solid var(--border);
    backdrop-filter: blur(8px);
    font-family: var(--mono);
    font-size: 11px;
    color: var(--muted);
    pointer-events: none;
  }}

  .legend-item {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }}

  .inspector {{
    background: var(--surface);
    border-left: 1px solid var(--border);
    overflow-y: auto;
    padding: 18px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }}

  .inspector-header {{
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding-bottom: 14px;
    border-bottom: 1px solid var(--border);
  }}

  .status-badge {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    width: fit-content;
    padding: 3px 10px;
    border-radius: 999px;
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.04em;
  }}

  .node-title {{
    font-family: var(--mono);
    font-size: 14px;
    font-weight: 700;
    color: #f8fafc;
    word-break: break-all;
    line-height: 1.4;
  }}

  .card {{
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}

  .card-alert {{
    background: rgba(245, 158, 11, 0.1);
    border-color: rgba(245, 158, 11, 0.4);
  }}

  .card-danger {{
    background: rgba(239, 68, 68, 0.1);
    border-color: rgba(239, 68, 68, 0.4);
  }}

  .card-label {{
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--dim);
  }}

  .kv-row {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 10px;
    font-size: 12px;
  }}

  .kv-key {{ color: var(--muted); flex-shrink: 0; }}
  .kv-val {{
    font-family: var(--mono);
    color: var(--text);
    text-align: right;
    word-break: break-all;
  }}

  .hash-box {{
    font-family: var(--mono);
    font-size: 11px;
    background: #090d16;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px;
    word-break: break-all;
    color: #cbd5e1;
    line-height: 1.45;
  }}

  .cmd-box {{
    font-family: var(--mono);
    font-size: 11px;
    background: #090d16;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 10px;
    color: #38bdf8;
    word-break: break-all;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }}

  .copy-btn {{
    background: #1e293b;
    border: 1px solid var(--border-bright);
    color: #e2e8f0;
    padding: 4px 8px;
    border-radius: 6px;
    font-family: var(--mono);
    font-size: 10px;
    cursor: pointer;
    flex-shrink: 0;
  }}

  .copy-btn:hover {{ background: #334155; }}

  .chips {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }}

  .chip {{
    font-family: var(--mono);
    font-size: 11px;
    padding: 4px 8px;
    border-radius: 6px;
    background: #090d16;
    border: 1px solid var(--border-bright);
    color: #cbd5e1;
    cursor: pointer;
    transition: border-color 0.15s ease, color 0.15s ease;
  }}

  .chip:hover {{ border-color: var(--command); color: #ffffff; }}

  .empty-state {{
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    text-align: center;
    padding: 32px;
    color: var(--muted);
  }}

  .toast {{
    position: fixed;
    right: 20px;
    bottom: 20px;
    background: #0f172a;
    border: 1px solid var(--command);
    color: #ecfeff;
    padding: 8px 14px;
    border-radius: 8px;
    font-family: var(--mono);
    font-size: 12px;
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5);
    opacity: 0;
    transform: translateY(8px);
    transition: opacity 0.2s ease, transform 0.2s ease;
    pointer-events: none;
    z-index: 100;
  }}

  .toast.show {{ opacity: 1; transform: translateY(0); }}

  @media (max-width: 960px) {{
    .workspace {{ grid-template-columns: 1fr; grid-template-rows: 1fr 300px; }}
    .inspector {{ border-left: none; border-top: 1px solid var(--border); }}
    .kpis {{ display: none; }}
  }}
</style>
</head>
<body>
<div class="app">
  <header>
    <div class="brand">
      <div class="brand-mark">WF</div>
      <div>
        <div class="brand-title">WhyFile DAG Explorer</div>
      </div>
      <span class="brand-sub" title="{project_label}">{project_label}</span>
    </div>

    <div class="kpis" id="kpiBar"></div>

    <div class="toolbar">
      <input id="searchInput" class="search-input" type="search" placeholder="Filter path or cmd..." />
      <button class="btn" id="zoomOut" title="Zoom out">-</button>
      <button class="btn" id="zoomIn" title="Zoom in">+</button>
      <button class="btn" id="zoomFit" title="Fit graph to view">Fit</button>
    </div>
  </header>

  <main class="workspace">
    <section class="canvas-wrap" id="canvasWrap">
      <svg id="dag" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#475569" />
          </marker>
          <marker id="arrow-hi" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
            <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#38bdf8" />
          </marker>
        </defs>
        <g id="viewport">
          <g id="edgesLayer"></g>
          <g id="nodesLayer"></g>
        </g>
      </svg>
      <div id="emptyState" class="empty-state" style="display:none;">
        <div>
          <h3 style="margin:0 0 8px;color:#f8fafc;">No Tracked Provenance Yet</h3>
          <p style="margin:0;font-family:var(--mono);font-size:12px;">Run <code>whyfile run -- &lt;command&gt;</code> to capture causal file lineage.</p>
        </div>
      </div>
      <div class="legend-bar">
        <span class="legend-item"><span class="dot" style="background:var(--fresh)"></span>FRESH</span>
        <span class="legend-item"><span class="dot" style="background:var(--stale)"></span>STALE</span>
        <span class="legend-item"><span class="dot" style="background:var(--modified)"></span>MODIFIED</span>
        <span class="legend-item"><span class="dot" style="background:var(--missing)"></span>MISSING</span>
        <span class="legend-item"><span class="dot" style="background:var(--source)"></span>SOURCE</span>
        <span class="legend-item"><span class="dot" style="background:var(--command)"></span>COMMAND</span>
      </div>
    </section>

    <aside class="inspector" id="inspector"></aside>
  </main>
</div>

<div class="toast" id="toast">Copied to clipboard</div>

<script>
const GRAPH_DATA = {payload_json};

const STATUS_META = {{
  FRESH: {{ color: "#10b981", fill: "#07261f", text: "#a7f3d0", label: "FRESH" }},
  STALE: {{ color: "#f59e0b", fill: "#2a1d06", text: "#fde68a", label: "STALE" }},
  MODIFIED_OUTSIDE: {{ color: "#f97316", fill: "#2d1508", text: "#fed7aa", label: "MODIFIED OUTSIDE" }},
  MISSING: {{ color: "#ef4444", fill: "#2b0c10", text: "#fecaca", label: "MISSING" }},
  SOURCE: {{ color: "#818cf8", fill: "#161936", text: "#c7d2fe", label: "SOURCE" }},
  COMMAND: {{ color: "#06b6d4", fill: "#07222d", text: "#a5f3fc", label: "COMMAND" }},
}};

const NODE_W = 236;
const NODE_H = 66;
const COL_GAP = 104;
const ROW_GAP = 32;

const nodesById = new Map();
for (const a of GRAPH_DATA.artifacts) nodesById.set(a.id, a);
for (const r of GRAPH_DATA.runs) nodesById.set(r.id, r);

const outAdj = new Map();
const inAdj = new Map();
for (const id of nodesById.keys()) {{
  outAdj.set(id, []);
  inAdj.set(id, []);
}}
for (const e of GRAPH_DATA.edges) {{
  if (outAdj.has(e.source) && inAdj.has(e.target)) {{
    outAdj.get(e.source).push(e.target);
    inAdj.get(e.target).push(e.source);
  }}
}}

let selectedId = null;
let activeFilter = "ALL";
let searchQuery = "";
let transform = {{ x: 40, y: 40, k: 1 }};
const nodePositions = new Map();

function showToast(msg) {{
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.remove("show"), 1800);
}}

function copyText(text) {{
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(text).then(() => showToast("Copied: " + text.slice(0, 40)));
  }} else {{
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    showToast("Copied to clipboard");
  }}
}}

function escapeHtml(s) {{
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}}

function truncate(s, n) {{
  s = String(s ?? "");
  return s.length <= n ? s : s.slice(0, n - 1) + "…";
}}

function formatBytes(b) {{
  if (b === null || b === undefined) return "—";
  if (b < 1024) return b + " B";
  if (b < 1048576) return (b / 1024).toFixed(1) + " KiB";
  return (b / 1048576).toFixed(2) + " MiB";
}}

function computeLayout() {{
  const ids = Array.from(nodesById.keys());
  if (!ids.length) return {{ width: 0, height: 0 }};

  // Longest-path rank assignment (Kahn topological walk)
  const inDeg = new Map();
  const rank = new Map();
  for (const id of ids) {{
    inDeg.set(id, inAdj.get(id).length);
    rank.set(id, 0);
  }}
  const queue = ids.filter(id => inDeg.get(id) === 0);
  const order = [];
  while (queue.length) {{
    const u = queue.shift();
    order.push(u);
    for (const v of outAdj.get(u)) {{
      rank.set(v, Math.max(rank.get(v), rank.get(u) + 1));
      inDeg.set(v, inDeg.get(v) - 1);
      if (inDeg.get(v) === 0) queue.push(v);
    }}
  }}
  for (const id of ids) {{
    if (!order.includes(id)) order.push(id);
  }}

  const layers = new Map();
  for (const id of order) {{
    const r = rank.get(id) || 0;
    if (!layers.has(r)) layers.set(r, []);
    layers.get(r).push(id);
  }}

  const sortedRanks = Array.from(layers.keys()).sort((a, b) => a - b);

  // Simple barycenter sort within each rank to reduce crossings
  const yIndex = new Map();
  sortedRanks.forEach((r, idx) => {{
    const arr = layers.get(r);
    if (idx > 0) {{
      arr.sort((a, b) => {{
        const pa = inAdj.get(a);
        const pb = inAdj.get(b);
        const avgA = pa.length ? pa.reduce((s, p) => s + (yIndex.get(p) ?? 0), 0) / pa.length : 0;
        const avgB = pb.length ? pb.reduce((s, p) => s + (yIndex.get(p) ?? 0), 0) / pb.length : 0;
        return avgA - avgB;
      }});
    }}
    arr.forEach((id, i) => yIndex.set(id, i));
  }});

  let maxLayerHeight = 0;
  for (const r of sortedRanks) {{
    const h = layers.get(r).length * (NODE_H + ROW_GAP) - ROW_GAP;
    if (h > maxLayerHeight) maxLayerHeight = h;
  }}

  const pad = 60;
  let maxX = 0;
  let maxY = maxLayerHeight + pad * 2;
  for (const r of sortedRanks) {{
    const arr = layers.get(r);
    const layerH = arr.length * (NODE_H + ROW_GAP) - ROW_GAP;
    const startY = pad + (maxLayerHeight - layerH) / 2;
    const x = pad + r * (NODE_W + COL_GAP);
    arr.forEach((id, i) => {{
      const y = startY + i * (NODE_H + ROW_GAP);
      nodePositions.set(id, {{ x, y }});
      if (x + NODE_W + pad > maxX) maxX = x + NODE_W + pad;
    }});
  }}

  return {{ width: maxX, height: maxY }};
}}

function collectCausalFamily(rootId) {{
  const family = new Set([rootId]);
  const upQ = [rootId];
  while (upQ.length) {{
    const curr = upQ.shift();
    for (const prev of inAdj.get(curr) || []) {{
      if (!family.has(prev)) {{
        family.add(prev);
        upQ.push(prev);
      }}
    }}
  }}
  const downQ = [rootId];
  while (downQ.length) {{
    const curr = downQ.shift();
    for (const next of outAdj.get(curr) || []) {{
      if (!family.has(next)) {{
        family.add(next);
        downQ.push(next);
      }}
    }}
  }}
  return family;
}}

function matchesFilters(node) {{
  if (activeFilter !== "ALL") {{
    if (activeFilter === "COMMAND") {{
      if (node.kind !== "run") return false;
    }} else if (node.kind !== "artifact" || node.status !== activeFilter) {{
      return false;
    }}
  }}
  if (searchQuery) {{
    const q = searchQuery.toLowerCase();
    const hay = node.kind === "artifact"
      ? (node.rel_path + " " + (node.current_sha256 || "") + " " + (node.recorded_sha256 || ""))
      : ("run #" + node.id + " " + node.command + " " + (node.git_commit || ""));
    return hay.toLowerCase().includes(q);
  }}
  return true;
}}

function renderKpis() {{
  const s = GRAPH_DATA.summary;
  const bar = document.getElementById("kpiBar");
  const pills = [
    {{ key: "ALL", label: "All", count: s.artifacts + s.runs, color: "#94a3b8" }},
    {{ key: "FRESH", label: "Fresh", count: s.fresh, color: "#10b981" }},
    {{ key: "STALE", label: "Stale", count: s.stale, color: "#f59e0b" }},
    {{ key: "MODIFIED_OUTSIDE", label: "Modified", count: s.modified_outside, color: "#f97316" }},
    {{ key: "MISSING", label: "Missing", count: s.missing, color: "#ef4444" }},
    {{ key: "COMMAND", label: "Runs", count: s.runs, color: "#06b6d4" }},
  ];
  bar.innerHTML = pills
    .map(p => `<button class="pill ${{activeFilter === p.key ? "active" : ""}}" data-filter="${{p.key}}">
      <span class="dot" style="background:${{p.color}}"></span>${{p.label}} <strong>${{p.count}}</strong>
    </button>`)
    .join("");
  bar.querySelectorAll(".pill").forEach(btn => {{
    btn.addEventListener("click", () => {{
      activeFilter = btn.dataset.filter;
      renderKpis();
      applyHighlightAndFilter();
    }});
  }});
}}

function renderGraph() {{
  const edgesLayer = document.getElementById("edgesLayer");
  const nodesLayer = document.getElementById("nodesLayer");
  edgesLayer.innerHTML = "";
  nodesLayer.innerHTML = "";

  if (!nodesById.size) {{
    document.getElementById("emptyState").style.display = "grid";
    return;
  }}

  const NS = "http://www.w3.org/2000/svg";

  for (const e of GRAPH_DATA.edges) {{
    const p1 = nodePositions.get(e.source);
    const p2 = nodePositions.get(e.target);
    if (!p1 || !p2) continue;
    const x1 = p1.x + NODE_W;
    const y1 = p1.y + NODE_H / 2;
    const x2 = p2.x;
    const y2 = p2.y + NODE_H / 2;
    const dx = Math.max(40, (x2 - x1) * 0.5);
    const d = `M ${{x1}} ${{y1}} C ${{x1 + dx}} ${{y1}}, ${{x2 - dx}} ${{y2}}, ${{x2 - 2}} ${{y2}}`;

    const path = document.createElementNS(NS, "path");
    path.setAttribute("d", d);
    path.setAttribute("class", "edge-path");
    path.setAttribute("marker-end", "url(#arrow)");
    path.dataset.source = e.source;
    path.dataset.target = e.target;
    edgesLayer.appendChild(path);
  }}

  for (const [id, node] of nodesById.entries()) {{
    const pos = nodePositions.get(id);
    if (!pos) continue;
    const meta = node.kind === "run" ? STATUS_META.COMMAND : (STATUS_META[node.status] || STATUS_META.SOURCE);

    const g = document.createElementNS(NS, "g");
    g.setAttribute("class", "node-group");
    g.setAttribute("transform", `translate(${{pos.x}}, ${{pos.y}})`);
    g.dataset.id = id;

    const rect = document.createElementNS(NS, "rect");
    rect.setAttribute("class", "node-rect");
    rect.setAttribute("width", String(NODE_W));
    rect.setAttribute("height", String(NODE_H));
    rect.setAttribute("rx", node.kind === "run" ? "18" : "10");
    rect.setAttribute("fill", meta.fill);
    rect.setAttribute("stroke", meta.color);
    rect.setAttribute("stroke-width", "1.6");
    g.appendChild(rect);

    const bar = document.createElementNS(NS, "rect");
    bar.setAttribute("x", "0");
    bar.setAttribute("y", "12");
    bar.setAttribute("width", "4");
    bar.setAttribute("height", String(NODE_H - 24));
    bar.setAttribute("rx", "2");
    bar.setAttribute("fill", meta.color);
    g.appendChild(bar);

    const badge = document.createElementNS(NS, "text");
    badge.setAttribute("x", "14");
    badge.setAttribute("y", "20");
    badge.setAttribute("fill", meta.color);
    badge.setAttribute("font-family", "var(--mono)");
    badge.setAttribute("font-size", "9.5");
    badge.setAttribute("font-weight", "700");
    badge.textContent = node.kind === "run" ? `RUN #${{node.id}} · ${{node.duration_ms}}ms` : meta.label;
    g.appendChild(badge);

    const titleEl = document.createElementNS(NS, "text");
    titleEl.setAttribute("x", "14");
    titleEl.setAttribute("y", "40");
    titleEl.setAttribute("fill", "#f8fafc");
    titleEl.setAttribute("font-family", "var(--mono)");
    titleEl.setAttribute("font-size", "12");
    titleEl.setAttribute("font-weight", "600");
    titleEl.textContent = node.kind === "run" ? truncate(node.command, 27) : truncate(node.rel_path, 27);
    g.appendChild(titleEl);

    const sub = document.createElementNS(NS, "text");
    sub.setAttribute("x", "14");
    sub.setAttribute("y", "56");
    sub.setAttribute("fill", "#94a3b8");
    sub.setAttribute("font-family", "var(--mono)");
    sub.setAttribute("font-size", "10");
    if (node.kind === "run") {{
      const gitLabel = node.git_commit ? `git:${{node.git_commit}}${{node.git_dirty ? "*" : ""}}` : `exit:${{node.exit_code}}`;
      sub.textContent = gitLabel;
    }} else {{
      const sha = node.current_sha256 || node.recorded_sha256 || "missing";
      sub.textContent = sha === "missing" ? "missing on disk" : `sha256:${{sha.slice(0, 12)}}`;
    }}
    g.appendChild(sub);

    g.addEventListener("click", (ev) => {{
      ev.stopPropagation();
      selectNode(id);
    }});

    nodesLayer.appendChild(g);
  }}
}}

function applyHighlightAndFilter() {{
  const family = selectedId ? collectCausalFamily(selectedId) : null;
  const hasQueryOrFilter = activeFilter !== "ALL" || Boolean(searchQuery);

  document.querySelectorAll(".node-group").forEach(g => {{
    const id = g.dataset.id;
    const node = nodesById.get(id);
    g.classList.toggle("selected", id === selectedId);
    const matchFilter = matchesFilters(node);
    const matchFamily = family ? family.has(id) : true;
    const dim = (hasQueryOrFilter && !matchFilter) || (family && !matchFamily);
    g.classList.toggle("dimmed", Boolean(dim));
  }});

  document.querySelectorAll(".edge-path").forEach(p => {{
    const s = p.dataset.source;
    const t = p.dataset.target;
    const inFam = family ? (family.has(s) && family.has(t)) : false;
    p.classList.toggle("highlighted", inFam);
    p.classList.toggle("dimmed", Boolean(family && !inFam));
    p.setAttribute("marker-end", inFam ? "url(#arrow-hi)" : "url(#arrow)");
  }});
}}

function renderInspector() {{
  const panel = document.getElementById("inspector");
  if (!selectedId || !nodesById.has(selectedId)) {{
    const s = GRAPH_DATA.summary;
    panel.innerHTML = `
      <div class="inspector-header">
        <span class="status-badge" style="background:var(--command-bg);color:var(--command);">FORENSIC OVERVIEW</span>
        <div class="node-title">${{escapeHtml(GRAPH_DATA.project_name)}}</div>
      </div>
      <div class="card">
        <div class="card-label">Workspace Provenance Summary</div>
        <div class="kv-row"><span class="kv-key">Tracked Artifacts</span><span class="kv-val">${{s.artifacts}}</span></div>
        <div class="kv-row"><span class="kv-key">Tracked Runs</span><span class="kv-val">${{s.runs}}</span></div>
        <div class="kv-row"><span class="kv-key">Fresh</span><span class="kv-val" style="color:var(--fresh)">${{s.fresh}}</span></div>
        <div class="kv-row"><span class="kv-key">Stale</span><span class="kv-val" style="color:var(--stale)">${{s.stale}}</span></div>
        <div class="kv-row"><span class="kv-key">Modified Outside</span><span class="kv-val" style="color:var(--modified)">${{s.modified_outside}}</span></div>
        <div class="kv-row"><span class="kv-key">Missing</span><span class="kv-val" style="color:var(--missing)">${{s.missing}}</span></div>
        <div class="kv-row"><span class="kv-key">Generated At</span><span class="kv-val">${{escapeHtml(GRAPH_DATA.generated_at)}}</span></div>
      </div>
      <div class="card">
        <div class="card-label">Quick Interaction</div>
        <div style="font-size:12px;color:var(--muted);line-height:1.55;">
          Click any file or command node in the DAG to inspect full SHA-256 digests, upstream root causes, Git provenance, and copyable replay commands. Scroll to zoom, drag to pan.
        </div>
      </div>
    `;
    return;
  }}

  const node = nodesById.get(selectedId);
  const upIds = inAdj.get(selectedId) || [];
  const downIds = outAdj.get(selectedId) || [];

  const chipHtml = (ids) => ids.length
    ? ids.map(cid => {{
        const c = nodesById.get(cid);
        const lbl = c.kind === "run" ? `Run #${{c.id}}` : c.rel_path;
        return `<button class="chip" data-jump="${{cid}}">${{escapeHtml(lbl)}}</button>`;
      }}).join("")
    : `<span style="font-size:12px;color:var(--dim);">None</span>`;

  if (node.kind === "artifact") {{
    const meta = STATUS_META[node.status] || STATUS_META.SOURCE;
    const alertHtml = (node.reasons && node.reasons.length) ? `
      <div class="card ${{node.status === "MISSING" ? "card-danger" : "card-alert"}}">
        <div class="card-label">Diagnostic Findings</div>
        ${{node.root_causes && node.root_causes.length
          ? `<div style="font-size:12px;"><strong>Root cause:</strong> <code style="font-family:var(--mono);color:#fde68a;">${{escapeHtml(node.root_causes.join(", "))}}</code></div>`
          : ""}}
        <ul style="margin:4px 0 0 16px;padding:0;font-size:12px;color:#e2e8f0;line-height:1.5;">
          ${{node.reasons.map(r => `<li>${{escapeHtml(r)}}</li>`).join("")}}
        </ul>
      </div>
    ` : "";

    const replayCmd = `whyfile replay "${{node.rel_path}}"`;
    const explainCmd = `whyfile explain "${{node.rel_path}}"`;
    const hashChanged = node.recorded_sha256 && node.current_sha256 && node.recorded_sha256 !== node.current_sha256;

    panel.innerHTML = `
      <div class="inspector-header">
        <span class="status-badge" style="background:${{meta.fill}};border:1px solid ${{meta.color}};color:${{meta.text}};">${{meta.label}}</span>
        <div class="node-title">${{escapeHtml(node.rel_path)}}</div>
      </div>
      ${{alertHtml}}
      <div class="card">
        <div class="card-label">Cryptographic Identity (SHA-256)</div>
        <div style="font-size:11px;color:var(--muted);">Current on disk (${{formatBytes(node.current_size_bytes)}})</div>
        <div class="hash-box">${{escapeHtml(node.current_sha256 || "MISSING ON DISK")}}</div>
        ${{node.recorded_sha256 ? `
          <div style="font-size:11px;color:var(--muted);margin-top:4px;">Recorded in provenance DB (${{formatBytes(node.recorded_size_bytes)}})${{hashChanged ? " · <strong style='color:var(--modified)'>DRIFTED</strong>" : " · <strong style='color:var(--fresh)'>MATCH</strong>"}}</div>
          <div class="hash-box">${{escapeHtml(node.recorded_sha256)}}</div>
        ` : ""}}
      </div>
      <div class="card">
        <div class="card-label">CLI Actions</div>
        <div class="cmd-box"><span>${{escapeHtml(explainCmd)}}</span><button class="copy-btn" data-copy="${{escapeHtml(explainCmd)}}">Copy</button></div>
        ${{node.producing_run_id !== null ? `
          <div class="cmd-box"><span>${{escapeHtml(replayCmd)}}</span><button class="copy-btn" data-copy="${{escapeHtml(replayCmd)}}">Copy</button></div>
        ` : ""}}
      </div>
      <div class="card">
        <div class="card-label">Produced By</div>
        <div class="chips">${{chipHtml(upIds)}}</div>
      </div>
      <div class="card">
        <div class="card-label">Consumed By</div>
        <div class="chips">${{chipHtml(downIds)}}</div>
      </div>
    `;
  }} else {{
    const gitText = node.git_commit
      ? `${{node.git_branch || "HEAD"}} @ ${{node.git_commit}}${{node.git_dirty ? " (dirty)" : " (clean)"}}`
      : "Not a Git repo";
    panel.innerHTML = `
      <div class="inspector-header">
        <span class="status-badge" style="background:var(--command-bg);border:1px solid var(--command);color:#a5f3fc;">COMMAND RUN #${{node.id}}</span>
        <div class="node-title">${{escapeHtml(node.command)}}</div>
      </div>
      <div class="card">
        <div class="card-label">Execution Context</div>
        <div class="kv-row"><span class="kv-key">Exit Code</span><span class="kv-val" style="color:${{node.exit_code === 0 ? "var(--fresh)" : "var(--missing)"}}">${{node.exit_code}}</span></div>
        <div class="kv-row"><span class="kv-key">Duration</span><span class="kv-val">${{node.duration_ms}} ms</span></div>
        <div class="kv-row"><span class="kv-key">Started (UTC)</span><span class="kv-val">${{escapeHtml(node.started_at)}}</span></div>
        <div class="kv-row"><span class="kv-key">Working Dir</span><span class="kv-val">${{escapeHtml(node.cwd)}}</span></div>
        <div class="kv-row"><span class="kv-key">Git</span><span class="kv-val">${{escapeHtml(gitText)}}</span></div>
        <div class="kv-row"><span class="kv-key">Runtime</span><span class="kv-val">Python ${{escapeHtml(node.python_version)}}</span></div>
        <div class="kv-row"><span class="kv-key">Platform</span><span class="kv-val">${{escapeHtml(node.platform)}}</span></div>
      </div>
      <div class="card">
        <div class="card-label">Re-run Command</div>
        <div class="cmd-box"><span>whyfile run -- ${{escapeHtml(node.command)}}</span><button class="copy-btn" data-copy="whyfile run -- ${{escapeHtml(node.command)}}">Copy</button></div>
      </div>
      <div class="card">
        <div class="card-label">Inputs (${{upIds.length}})</div>
        <div class="chips">${{chipHtml(upIds)}}</div>
      </div>
      <div class="card">
        <div class="card-label">Outputs (${{downIds.length}})</div>
        <div class="chips">${{chipHtml(downIds)}}</div>
      </div>
    `;
  }}

  panel.querySelectorAll("[data-copy]").forEach(btn => {{
    btn.addEventListener("click", () => copyText(btn.dataset.copy));
  }});
  panel.querySelectorAll("[data-jump]").forEach(btn => {{
    btn.addEventListener("click", () => selectNode(btn.dataset.jump, true));
  }});
}}

function applyTransform() {{
  document.getElementById("viewport").setAttribute(
    "transform",
    `translate(${{transform.x}}, ${{transform.y}}) scale(${{transform.k}})`
  );
}}

function fitToView(bounds) {{
  const wrap = document.getElementById("canvasWrap");
  const w = wrap.clientWidth || 800;
  const h = wrap.clientHeight || 600;
  if (!bounds.width || !bounds.height) return;
  const scale = Math.min(1.15, Math.min(w / bounds.width, h / bounds.height) * 0.92);
  transform.k = Math.max(0.25, scale);
  transform.x = (w - bounds.width * transform.k) / 2;
  transform.y = (h - bounds.height * transform.k) / 2;
  applyTransform();
}}

function selectNode(id, center = false) {{
  selectedId = id;
  applyHighlightAndFilter();
  renderInspector();
  if (center && nodePositions.has(id)) {{
    const wrap = document.getElementById("canvasWrap");
    const pos = nodePositions.get(id);
    transform.x = wrap.clientWidth / 2 - (pos.x + NODE_W / 2) * transform.k;
    transform.y = wrap.clientHeight / 2 - (pos.y + NODE_H / 2) * transform.k;
    applyTransform();
  }}
}}

// Initialize pan/zoom & UI bindings
const layoutBounds = computeLayout();
renderKpis();
renderGraph();
renderInspector();
fitToView(layoutBounds);

const wrap = document.getElementById("canvasWrap");
let dragging = false;
let dragStart = {{ x: 0, y: 0 }};

wrap.addEventListener("mousedown", (e) => {{
  if (e.button !== 0) return;
  dragging = true;
  wrap.classList.add("dragging");
  dragStart = {{ x: e.clientX - transform.x, y: e.clientY - transform.y }};
}});

window.addEventListener("mousemove", (e) => {{
  if (!dragging) return;
  transform.x = e.clientX - dragStart.x;
  transform.y = e.clientY - dragStart.y;
  applyTransform();
}});

window.addEventListener("mouseup", () => {{
  dragging = false;
  wrap.classList.remove("dragging");
}});

wrap.addEventListener("click", () => {{
  if (selectedId !== null) {{
    selectedId = null;
    applyHighlightAndFilter();
    renderInspector();
  }}
}});

wrap.addEventListener("wheel", (e) => {{
  e.preventDefault();
  const rect = wrap.getBoundingClientRect();
  const mx = e.clientX - rect.left;
  const my = e.clientY - rect.top;
  const factor = e.deltaY < 0 ? 1.12 : 0.89;
  const nextK = Math.min(2.6, Math.max(0.2, transform.k * factor));
  const ratio = nextK / transform.k;
  transform.x = mx - (mx - transform.x) * ratio;
  transform.y = my - (my - transform.y) * ratio;
  transform.k = nextK;
  applyTransform();
}}, {{ passive: false }});

document.getElementById("zoomIn").addEventListener("click", () => {{
  transform.k = Math.min(2.6, transform.k * 1.2);
  applyTransform();
}});
document.getElementById("zoomOut").addEventListener("click", () => {{
  transform.k = Math.max(0.2, transform.k / 1.2);
  applyTransform();
}});
document.getElementById("zoomFit").addEventListener("click", () => fitToView(layoutBounds));
document.getElementById("searchInput").addEventListener("input", (e) => {{
  searchQuery = e.target.value.trim();
  applyHighlightAndFilter();
}});
</script>
</body>
</html>
"""


def export_graph(
    root: Path | str,
    *,
    fmt: str = "html",
    target_path: Path | str | None = None,
) -> str:
    """Build and export the workspace provenance DAG in the requested format."""
    graph = build_provenance_graph(root, target_path=target_path)
    normalized = fmt.lower().strip()
    if normalized == "html":
        return export_html(graph)
    if normalized == "mermaid":
        return export_mermaid(graph)
    if normalized == "dot":
        return export_dot(graph)
    if normalized == "json":
        return export_json(graph)
    raise ValueError(f"Unsupported graph format: {fmt!r}. Choose html, mermaid, dot, or json.")

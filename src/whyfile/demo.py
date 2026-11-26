"""Built-in interactive 3-stage data pipeline demonstration for WhyFile."""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from whyfile.analyzer import execute_replay, explain, find_stale, impact
from whyfile.db import init_workspace
from whyfile.formatters import (
    format_impact_report,
    format_lineage_tree,
    format_replay_result,
    format_stale_report,
    format_tracked_run,
)
from whyfile.graph import export_graph
from whyfile.models import ImpactReport, LineageNode, ReplayResult, StaleReport

_INITIAL_RAW_CSV = """\
quarter,region,revenue,status
Q1,north,125000,ok
Q1,south,98000,ok
Q2,north,-999,corrupt
Q2,south,112500,ok
Q3,north,141000,ok
Q3,south,129500,ok
"""

_APPENDED_RAW_ROW = "Q4,north,164000,ok\nQ4,south,152000,ok\n"

_CLEAN_PY = """\
import csv
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
rows = []
with src.open("r", encoding="utf-8", newline="") as fh:
    for row in csv.DictReader(fh):
        if row["status"] == "ok" and float(row["revenue"]) > 0:
            rows.append(row)

dst.parent.mkdir(parents=True, exist_ok=True)
with dst.open("w", encoding="utf-8", newline="") as fh:
    writer = csv.DictWriter(fh, fieldnames=["quarter", "region", "revenue"])
    writer.writeheader()
    for r in rows:
        writer.writerow(
            {"quarter": r["quarter"], "region": r["region"], "revenue": int(float(r["revenue"]))}
        )
"""

_SUMMARIZE_PY = """\
import csv
import json
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
by_region = {}
total = 0
count = 0
with src.open("r", encoding="utf-8", newline="") as fh:
    for row in csv.DictReader(fh):
        rev = int(row["revenue"])
        total += rev
        count += 1
        reg = row["region"]
        by_region[reg] = by_region.get(reg, 0) + rev

summary = {
    "record_count": count,
    "total_revenue": total,
    "average_revenue": round(total / count, 2) if count else 0.0,
    "by_region": dict(sorted(by_region.items())),
}
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
"""

_RENDER_REPORT_PY = """\
import json
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
data = json.loads(src.read_text(encoding="utf-8"))
lines = [
    "# Revenue Telemetry Report",
    "",
    f"- Valid Records: **{data['record_count']}**",
    f"- Total Revenue: **${data['total_revenue']:,}**",
    f"- Mean per Record: **${data['average_revenue']:,.2f}**",
    "",
    "## Regional Breakdown",
    "",
]
for region, amount in data["by_region"].items():
    lines.append(f"- `{region}`: ${amount:,}")

dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text("\\n".join(lines) + "\\n", encoding="utf-8")
"""


@dataclass(frozen=True)
class DemoResult:
    """Artifacts and analysis snapshots produced by `run_demo()`."""

    workspace: Path
    lineage_html_path: Path
    initial_explain: LineageNode
    stale_report: StaleReport
    stale_explain: LineageNode
    impact_report: ImpactReport
    dry_run_replay: ReplayResult
    executed_replay: ReplayResult
    determinism_replay: ReplayResult
    post_replay_stale: StaleReport


def run_demo(
    target_dir: Path | str | None = None,
    *,
    stream: TextIO | None = None,
    color: bool | None = None,
) -> DemoResult:
    """Create and run an end-to-end 3-stage pipeline demo showcasing WhyFile."""
    out = stream if stream is not None else sys.stdout

    if target_dir is not None:
        workspace = Path(target_dir).resolve()
        workspace.mkdir(parents=True, exist_ok=True)
    else:
        workspace = Path(tempfile.mkdtemp(prefix="whyfile-demo-")).resolve()

    def _banner(step: int, title: str) -> None:
        print(f"\n=== [{step}/8] {title} ===", file=out)

    # Write pipeline files
    (workspace / "scripts").mkdir(parents=True, exist_ok=True)
    (workspace / "raw.csv").write_text(_INITIAL_RAW_CSV, encoding="utf-8")
    (workspace / "scripts" / "clean.py").write_text(_CLEAN_PY, encoding="utf-8")
    (workspace / "scripts" / "summarize.py").write_text(_SUMMARIZE_PY, encoding="utf-8")
    (workspace / "scripts" / "render_report.py").write_text(_RENDER_REPORT_PY, encoding="utf-8")

    _banner(1, f"Initialize WhyFile workspace at {workspace}")
    db_path = init_workspace(workspace)
    print(f"Initialized provenance DB: {db_path}", file=out)

    from whyfile.tracker import run_tracked

    py = sys.executable

    _banner(2, "Execute 3-stage pipeline: raw.csv -> clean.csv -> summary.json -> report.md")
    r1 = run_tracked(
        [py, "scripts/clean.py", "raw.csv", "clean.csv"],
        workspace,
        capture_output=True,
    )
    print(format_tracked_run(r1, color=color), file=out)

    r2 = run_tracked(
        [py, "scripts/summarize.py", "clean.csv", "summary.json"],
        workspace,
        capture_output=True,
    )
    print(format_tracked_run(r2, color=color), file=out)

    r3 = run_tracked(
        [py, "scripts/render_report.py", "summary.json", "report.md"],
        workspace,
        capture_output=True,
    )
    print(format_tracked_run(r3, color=color), file=out)

    _banner(3, "Inspect fresh lineage: whyfile explain report.md")
    initial_explain = explain(workspace, "report.md")
    print(format_lineage_tree(initial_explain, color=color), file=out)

    _banner(4, "Mutate upstream source raw.csv (+2 Q4 rows) & detect stale artifacts")
    with (workspace / "raw.csv").open("a", encoding="utf-8") as fh:
        fh.write(_APPENDED_RAW_ROW)
    stale_report = find_stale(workspace)
    print(format_stale_report(stale_report, color=color), file=out)

    _banner(5, "Explain why report.md is stale & inspect forward impact of raw.csv")
    stale_explain = explain(workspace, "report.md")
    print(format_lineage_tree(stale_explain, color=color), file=out)
    print("", file=out)
    impact_report = impact(workspace, "raw.csv")
    print(format_impact_report(impact_report, color=color), file=out)

    _banner(6, "Generate interactive HTML DAG Explorer -> lineage.html")
    lineage_html_path = workspace / "lineage.html"
    lineage_html_path.write_text(export_graph(workspace, fmt="html"), encoding="utf-8")
    print(f"Interactive DAG written to: {lineage_html_path}", file=out)

    _banner(7, "Replay pipeline automatically (dry-run preview + live execution)")
    dry_run_replay = execute_replay(workspace, "report.md", dry_run=True, capture_output=True)
    print(format_replay_result(dry_run_replay, color=color), file=out)
    print("", file=out)
    executed_replay = execute_replay(workspace, "report.md", dry_run=False, capture_output=True)
    print(format_replay_result(executed_replay, color=color), file=out)

    _banner(8, "Verify workspace freshness & bit-for-bit replay determinism")
    post_replay_stale = find_stale(workspace)
    print(format_stale_report(post_replay_stale, color=color), file=out)
    print("", file=out)
    determinism_replay = execute_replay(workspace, "report.md", dry_run=False, capture_output=True)
    print(format_replay_result(determinism_replay, color=color), file=out)

    return DemoResult(
        workspace=workspace,
        lineage_html_path=lineage_html_path,
        initial_explain=initial_explain,
        stale_report=stale_report,
        stale_explain=stale_explain,
        impact_report=impact_report,
        dry_run_replay=dry_run_replay,
        executed_replay=executed_replay,
        determinism_replay=determinism_replay,
        post_replay_stale=post_replay_stale,
    )

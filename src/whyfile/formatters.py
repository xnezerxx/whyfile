"""ANSI-aware, cross-platform terminal formatters for WhyFile outputs."""

from __future__ import annotations

import os
import sys
from typing import Sequence

from whyfile.models import (
    ArtifactStatus,
    ImpactReport,
    LineageNode,
    ReplayResult,
    RunSummary,
    StaleReport,
    TrackedRunResult,
)


def _supports_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    stream = sys.stdout
    return hasattr(stream, "isatty") and stream.isatty()


def _supports_utf8() -> bool:
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower()
    return "utf" in encoding


class _Palette:
    def __init__(self, color: bool | None = None) -> None:
        self.enabled = _supports_color() if color is None else color

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def magenta(self, text: str) -> str:
        return self._wrap("35", text)

    def status_badge(self, status: ArtifactStatus) -> str:
        tag = f"[{status.value}]"
        if status == ArtifactStatus.FRESH:
            return self.green(tag)
        if status == ArtifactStatus.STALE:
            return self.yellow(tag)
        if status == ArtifactStatus.MODIFIED_OUTSIDE:
            return self.magenta(tag)
        if status == ArtifactStatus.MISSING:
            return self.red(tag)
        return self.cyan(tag)


def _glyphs() -> tuple[str, str, str, str, str]:
    if _supports_utf8():
        return ("├── ", "└── ", "│   ", "    ", "→")
    return ("|-- ", "\\-- ", "|   ", "    ", "->")


def format_bytes(size: int | None) -> str:
    if size is None:
        return "?"
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.2f} MiB"


def format_tracked_run(result: TrackedRunResult, *, color: bool | None = None) -> str:
    pal = _Palette(color)
    run = result.run
    arrow = _glyphs()[4]
    in_names = ", ".join(a.rel_path for a in result.inputs) or "(none)"
    out_names = ", ".join(a.rel_path for a in result.outputs) or "(none)"
    git_tag = ""
    if run.git_commit:
        dirty_mark = "*" if run.git_dirty else ""
        git_tag = f" | git:{run.git_branch or 'HEAD'}@{run.git_commit}{dirty_mark}"

    exit_badge = (
        pal.green(f"exit={run.exit_code}")
        if run.exit_code == 0
        else pal.red(f"exit={run.exit_code}")
    )
    lines = [
        f"{pal.cyan('[whyfile]')} Recorded run #{run.id} ({exit_badge}, {run.duration_ms}ms{git_tag})",
        f"  {pal.dim('inputs :')} {in_names}",
        f"  {pal.dim('outputs:')} {out_names} {arrow} {len(result.outputs)} tracked",
    ]
    return "\n".join(lines)


def format_lineage_tree(root_node: LineageNode, *, color: bool | None = None) -> str:
    pal = _Palette(color)
    tee, elbow, pipe, blank, arrow = _glyphs()
    lines: list[str] = []

    def _node_headline(node: LineageNode) -> str:
        badge = pal.status_badge(node.status)
        sha = node.current_sha256 or node.recorded_sha256
        sha_txt = pal.dim(f"sha256:{sha[:12]}") if sha else pal.red("missing")
        size_txt = pal.dim(f"({format_bytes(node.current_size_bytes)})")
        extra = ""
        if node.drifted_from_consumer and node.status == ArtifactStatus.FRESH:
            extra = " " + pal.yellow("(newer than consumer)")
        elif node.cycle_detected:
            extra = " " + pal.red("(cycle)")
        return f"{pal.bold(node.rel_path)} {badge} {sha_txt} {size_txt}{extra}"

    def _walk(node: LineageNode, prefix: str, is_last: bool, is_root: bool) -> None:
        if is_root:
            lines.append(_node_headline(node))
            child_prefix = ""
        else:
            branch = elbow if is_last else tee
            lines.append(f"{prefix}{branch}{_node_headline(node)}")
            child_prefix = prefix + (blank if is_last else pipe)

        if node.reasons:
            for reason in node.reasons:
                lines.append(f"{child_prefix}{pal.yellow('! ' + reason)}")

        if node.producing_run is not None:
            r = node.producing_run
            git_part = ""
            if r.git_commit:
                dirty_s = "*" if r.git_dirty else ""
                git_part = f" | git:{r.git_branch or 'HEAD'}@{r.git_commit}{dirty_s}"
            cmd_line = (
                f"{pal.cyan(f'run #{r.id}')} {arrow} {r.command} "
                f"{pal.dim(f'({r.duration_ms}ms, {r.started_at}{git_part})')}"
            )
            lines.append(f"{child_prefix}{cmd_line}")

        for idx, child in enumerate(node.inputs):
            _walk(child, child_prefix, idx == len(node.inputs) - 1, is_root=False)

    _walk(root_node, "", True, is_root=True)

    if root_node.root_causes:
        causes = ", ".join(root_node.root_causes)
        lines.append("")
        lines.append(f"{pal.yellow('Root cause(s):')} {pal.bold(causes)}")
        if root_node.producing_run is not None:
            lines.append(
                f"{pal.dim('Suggested fix:')} whyfile replay {root_node.rel_path}"
            )

    return "\n".join(lines)


def format_stale_report(report: StaleReport, *, color: bool | None = None) -> str:
    pal = _Palette(color)
    arrow = _glyphs()[4]

    if report.total_tracked_outputs == 0:
        return pal.dim("No tracked output artifacts yet. Run: whyfile run -- <command>")

    if not report.has_stale:
        return (
            f"{pal.green('All clear!')} "
            f"{report.fresh_count}/{report.total_tracked_outputs} tracked artifacts are FRESH."
        )

    lines = [
        f"{pal.yellow('Stale Artifact Report')}: "
        f"{len(report.stale_items)} attention needed, "
        f"{report.fresh_count}/{report.total_tracked_outputs} fresh.",
        "",
    ]
    for item in report.stale_items:
        badge = pal.status_badge(item.status)
        causes = ", ".join(item.root_causes) if item.root_causes else "unknown"
        lines.append(f"  {badge} {pal.bold(item.rel_path)}")
        lines.append(f"      {pal.dim('root cause :')} {pal.yellow(causes)}")
        for reason in item.reasons:
            lines.append(f"      {pal.dim('detail     :')} {reason}")
        lines.append(
            f"      {pal.dim('last build :')} run #{item.producing_run.id} {arrow} "
            f"{item.producing_run.command}"
        )
        lines.append(f"      {pal.dim('replay     :')} whyfile replay {item.rel_path}")
    return "\n".join(lines)


def format_impact_report(report: ImpactReport, *, color: bool | None = None) -> str:
    pal = _Palette(color)
    arrow = _glyphs()[4]
    lines = [
        f"{pal.bold('Impact Analysis:')} {report.source_path} "
        f"{pal.status_badge(report.source_status)}",
        f"  Direct dependents    : {len(report.direct_dependents)}",
        f"  Transitive dependents: {len(report.transitive_dependents)}",
    ]
    if not report.all_dependents:
        lines.append("")
        lines.append(pal.dim("  No downstream artifacts depend on this file."))
        return "\n".join(lines)

    lines.append("")
    for entry in report.all_dependents:
        indent = "  " * entry.depth
        badge = pal.status_badge(entry.status)
        lines.append(
            f"{indent}{arrow} {pal.bold(entry.rel_path)} {badge} "
            f"{pal.dim(f'(depth={entry.depth}, via {entry.via_path}, run #{entry.producing_run.id})')}"
        )
    return "\n".join(lines)


def format_replay_result(result: ReplayResult, *, color: bool | None = None) -> str:
    pal = _Palette(color)
    arrow = _glyphs()[4]
    plan = result.plan

    if not plan.steps:
        return (
            f"{pal.yellow('Nothing to replay:')} '{plan.target_path}' has no tracked producing runs."
        )

    mode = "DRY RUN" if result.dry_run else ("REPLAY COMPLETE" if result.succeeded else "REPLAY FAILED")
    header_color = pal.cyan if result.dry_run else (pal.green if result.succeeded else pal.red)
    lines = [
        f"{header_color(f'[{mode}]')} Target: {pal.bold(plan.target_path)} "
        f"({len(plan.steps)} step(s))",
        "",
    ]

    if result.dry_run:
        for step in plan.steps:
            outs = ", ".join(o.rel_path for o in step.expected_outputs)
            lines.append(f"  {step.order}. {pal.cyan(f'run #{step.run.id}')}: {step.run.command}")
            lines.append(f"       {pal.dim('outputs:')} {outs}")
        return "\n".join(lines)

    for sr in result.step_results:
        exit_txt = pal.green("OK") if sr.exit_code == 0 else pal.red(f"FAIL(exit={sr.exit_code})")
        lines.append(
            f"  {sr.step.order}. {exit_txt} {pal.cyan(f'new run #{sr.new_run_id}')}: "
            f"{sr.step.run.command}"
        )
        for v in sr.verifications:
            if v.deterministic:
                det_tag = pal.green("DETERMINISTIC MATCH")
                sha_note = (v.replayed_sha256 or "")[:12]
            else:
                det_tag = pal.yellow("NEW DIGEST")
                old_s = v.historical_sha256[:12]
                new_s = (v.replayed_sha256 or "MISSING")[:12]
                sha_note = f"{old_s} {arrow} {new_s}"
            lines.append(f"       {v.rel_path}: {det_tag} ({sha_note})")

    if result.target_verification is not None:
        tv = result.target_verification
        lines.append("")
        if tv.deterministic:
            lines.append(
                f"{pal.green('Determinism check:')} '{tv.rel_path}' matched historical SHA-256 "
                f"({tv.historical_sha256[:16]}...)"
            )
        else:
            lines.append(
                f"{pal.yellow('Digest updated:')} '{tv.rel_path}' regenerated with new SHA-256 "
                f"({tv.historical_sha256[:12]} {arrow} {(tv.replayed_sha256 or 'MISSING')[:12]})"
            )
    return "\n".join(lines)


def format_history(summaries: Sequence[RunSummary], *, color: bool | None = None) -> str:
    pal = _Palette(color)
    arrow = _glyphs()[4]
    if not summaries:
        return pal.dim("No tracked runs recorded yet. Run: whyfile run -- <command>")

    lines = [pal.bold(f"Tracked Run History ({len(summaries)} run(s), newest first):"), ""]
    for item in summaries:
        r = item.run
        exit_str = pal.green(f"exit={r.exit_code}") if r.exit_code == 0 else pal.red(f"exit={r.exit_code}")
        git_s = f" git:{r.git_commit}{'*' if r.git_dirty else ''}" if r.git_commit else ""
        lines.append(
            f"  {pal.cyan(f'#{r.id:<3}')} {r.started_at}  {exit_str}  "
            f"{pal.dim(f'{r.duration_ms}ms{git_s}')}"
        )
        lines.append(f"        cmd : {r.command}")
        in_str = ", ".join(a.rel_path for a in item.inputs) or "(none)"
        out_str = ", ".join(a.rel_path for a in item.outputs) or "(none)"
        lines.append(f"        flow: {in_str} {arrow} {out_str}")
    return "\n".join(lines)

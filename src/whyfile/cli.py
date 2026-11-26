"""Command-line interface for WhyFile."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from whyfile import __version__
from whyfile.analyzer import execute_replay, explain, find_stale, impact
from whyfile.db import ProvenanceDB, init_workspace
from whyfile.demo import run_demo
from whyfile.formatters import (
    format_history,
    format_impact_report,
    format_lineage_tree,
    format_replay_result,
    format_stale_report,
    format_tracked_run,
)
from whyfile.graph import export_graph
from whyfile.hooks import SUPPORTED_SHELLS, generate_hook
from whyfile.scanner import find_project_root, try_normalize_rel_path
from whyfile.tracker import run_tracked


def _resolve_root(explicit_root: str | None) -> Path:
    if explicit_root is not None:
        return Path(explicit_root).resolve()
    return find_project_root()


def _resolve_exec_cwd(root: Path, explicit_root: str | None) -> Path:
    """Use current directory if it resides inside `root`, otherwise use `root`."""
    cwd = Path.cwd().resolve()
    if explicit_root is not None and try_normalize_rel_path(root, cwd) is None:
        return root
    if try_normalize_rel_path(root, cwd) is not None:
        return cwd
    return root


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whyfile",
        description="Zero-Config Causal File Provenance ('DNA') Tracker & Stale Artifact Detector.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"whyfile {__version__}",
    )
    parser.add_argument(
        "--root",
        metavar="DIR",
        default=None,
        help="Override workspace root directory (auto-discovered via .whyfile or .git).",
    )

    sub = parser.add_subparsers(dest="subcommand", metavar="<command>")

    # whyfile init
    sub.add_parser(
        "init",
        help="Initialize a .whyfile/provenance.db database in the workspace.",
    )

    # whyfile run
    p_run = sub.add_parser(
        "run",
        help="Execute a command and automatically record its causal file provenance.",
    )
    p_run.add_argument(
        "--in",
        dest="explicit_inputs",
        action="append",
        default=[],
        metavar="FILE",
        help="Explicitly declare an input file (repeatable).",
    )
    p_run.add_argument(
        "--out",
        dest="explicit_outputs",
        action="append",
        default=[],
        metavar="FILE",
        help="Explicitly declare an output file (repeatable).",
    )
    p_run.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress the post-run WhyFile summary line.",
    )
    p_run.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="Command to execute (optionally separated by '--').",
    )

    # whyfile explain
    p_explain = sub.add_parser(
        "explain",
        help="Display recursive causal lineage and live freshness status for a file.",
    )
    p_explain.add_argument("file", help="Path to the artifact to explain.")
    p_explain.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    # whyfile stale
    p_stale = sub.add_parser(
        "stale",
        help="Scan all tracked outputs and flag stale, modified, or missing artifacts.",
    )
    p_stale.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")
    p_stale.add_argument(
        "--exit-code",
        action="store_true",
        help="Exit with code 1 if any tracked output is stale, modified, or missing.",
    )

    # whyfile impact
    p_impact = sub.add_parser(
        "impact",
        help="Show all downstream artifacts that transitively depend on a file.",
    )
    p_impact.add_argument("file", help="Path to the upstream source or intermediate file.")
    p_impact.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    # whyfile replay
    p_replay = sub.add_parser(
        "replay",
        help="Topologically replay upstream commands to reproduce a target artifact.",
    )
    p_replay.add_argument("file", help="Path to the target artifact to reproduce.")
    p_replay.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the ordered replay plan without executing commands.",
    )
    p_replay.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    # whyfile history
    p_hist = sub.add_parser(
        "history",
        help="List recorded tracked runs in reverse chronological order.",
    )
    p_hist.add_argument(
        "-n",
        "--limit",
        type=int,
        default=25,
        help="Maximum number of runs to display (default: 25).",
    )
    p_hist.add_argument("--json", action="store_true", dest="as_json", help="Output JSON.")

    # whyfile graph
    p_graph = sub.add_parser(
        "graph",
        help="Export the causal provenance DAG (interactive HTML, Mermaid, DOT, or JSON).",
    )
    p_graph.add_argument(
        "-f",
        "--format",
        dest="fmt",
        choices=("html", "mermaid", "dot", "json"),
        default="html",
        help="Export format (default: html).",
    )
    p_graph.add_argument(
        "-o",
        "--output",
        metavar="FILE",
        default=None,
        help="Write exported graph to FILE instead of stdout.",
    )
    p_graph.add_argument(
        "--target",
        metavar="FILE",
        default=None,
        help="Scope the graph to the causal lineage of a single target artifact.",
    )

    # whyfile hook
    p_hook = sub.add_parser(
        "hook",
        help="Print shell integration wrapper functions for PowerShell, Bash, or Zsh.",
    )
    p_hook.add_argument(
        "shell",
        choices=SUPPORTED_SHELLS,
        help="Target shell.",
    )

    # whyfile demo
    p_demo = sub.add_parser(
        "demo",
        help="Run a built-in 3-stage pipeline demo (track, mutate, stale, explain, HTML, replay).",
    )
    p_demo.add_argument(
        "--dir",
        dest="demo_dir",
        default=None,
        metavar="PATH",
        help="Directory to place demo files in (defaults to a fresh temp directory).",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning a POSIX-style integer exit status."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.subcommand:
        parser.print_help()
        return 0

    try:
        if args.subcommand == "init":
            root = Path(args.root).resolve() if args.root else Path.cwd().resolve()
            db_path = init_workspace(root)
            print(f"Initialized WhyFile provenance database at {db_path}")
            return 0

        if args.subcommand == "run":
            cmd_tokens = list(args.command)
            if cmd_tokens and cmd_tokens[0] == "--":
                cmd_tokens = cmd_tokens[1:]
            if not cmd_tokens:
                print("whyfile run: missing command. Usage: whyfile run -- <command>", file=sys.stderr)
                return 2
            root = _resolve_root(args.root)
            exec_cwd = _resolve_exec_cwd(root, args.root)
            result = run_tracked(
                cmd_tokens,
                root,
                cwd=exec_cwd,
                explicit_inputs=args.explicit_inputs,
                explicit_outputs=args.explicit_outputs,
            )
            if not args.quiet:
                print(format_tracked_run(result), file=sys.stderr)
            return result.exit_code

        if args.subcommand == "explain":
            root = _resolve_root(args.root)
            exec_cwd = _resolve_exec_cwd(root, args.root)
            target = Path(args.file) if Path(args.file).is_absolute() else exec_cwd / args.file
            node = explain(root, target)
            if args.as_json:
                print(json.dumps(node.to_dict(), indent=2))
            else:
                print(format_lineage_tree(node))
            return 0

        if args.subcommand == "stale":
            root = _resolve_root(args.root)
            report = find_stale(root)
            if args.as_json:
                print(json.dumps(report.to_dict(), indent=2))
            else:
                print(format_stale_report(report))
            if args.exit_code and report.has_stale:
                return 1
            return 0

        if args.subcommand == "impact":
            root = _resolve_root(args.root)
            exec_cwd = _resolve_exec_cwd(root, args.root)
            target = Path(args.file) if Path(args.file).is_absolute() else exec_cwd / args.file
            report = impact(root, target)
            if args.as_json:
                print(json.dumps(report.to_dict(), indent=2))
            else:
                print(format_impact_report(report))
            return 0

        if args.subcommand == "replay":
            root = _resolve_root(args.root)
            exec_cwd = _resolve_exec_cwd(root, args.root)
            target = Path(args.file) if Path(args.file).is_absolute() else exec_cwd / args.file
            result = execute_replay(root, target, dry_run=args.dry_run)
            if args.as_json:
                print(json.dumps(result.to_dict(), indent=2))
            else:
                print(format_replay_result(result))
            return 0 if result.succeeded else 1

        if args.subcommand == "history":
            root = _resolve_root(args.root)
            with ProvenanceDB.open(root) as db:
                summaries = db.get_run_history(limit=args.limit)
            if args.as_json:
                print(json.dumps([s.to_dict() for s in summaries], indent=2))
            else:
                print(format_history(summaries))
            return 0

        if args.subcommand == "graph":
            root = _resolve_root(args.root)
            exec_cwd = _resolve_exec_cwd(root, args.root)
            target_arg = None
            if args.target:
                target_arg = (
                    Path(args.target)
                    if Path(args.target).is_absolute()
                    else exec_cwd / args.target
                )
            rendered = export_graph(root, fmt=args.fmt, target_path=target_arg)
            if args.output:
                out_path = Path(args.output)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(rendered, encoding="utf-8")
                print(f"Wrote {args.fmt.upper()} provenance graph to {out_path.resolve()}")
            else:
                sys.stdout.write(rendered)
            return 0

        if args.subcommand == "hook":
            sys.stdout.write(generate_hook(args.shell))
            return 0

        if args.subcommand == "demo":
            run_demo(target_dir=args.demo_dir)
            return 0

    except ValueError as exc:
        print(f"whyfile error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

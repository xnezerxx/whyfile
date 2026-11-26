"""Automatic command execution, workspace diffing, and input/output inference."""

from __future__ import annotations

import os
import platform
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

from whyfile.db import ProvenanceDB, utc_now_iso
from whyfile.models import FileFingerprint, GitMetadata, TrackedRunResult
from whyfile.scanner import (
    IgnoreMatcher,
    fingerprint_file,
    scan_workspace,
    try_normalize_rel_path,
)

_SHELL_METACHARS = ("|", "<", ">", "&&", "||", ";", "$(", "`")
_OUTPUT_FLAGS = {"-o", "--out", "--output", "--output-file", "--out-file"}
_OUTPUT_FLAG_PREFIXES = ("-o=", "--out=", "--output=", "--output-file=", "--out-file=")

_REDIR_SPLIT_RE = re.compile(
    r"^(?P<fd>[012&]?)(?P<op>>>|[<>])(?P<target>.+)$"
)


def capture_git_metadata(root: Path | str) -> GitMetadata:
    """Capture short commit SHA, branch name, and dirty status if inside a Git repo."""
    root_path = Path(root).resolve()

    def _git(*args: str) -> str | None:
        try:
            proc = subprocess.run(
                ["git", *args],
                cwd=str(root_path),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode != 0:
                return None
            return proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None

    in_repo = _git("rev-parse", "--is-inside-work-tree")
    if in_repo != "true":
        return GitMetadata(commit=None, branch=None, dirty=None)

    commit = _git("rev-parse", "--short", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    status_out = _git("status", "--porcelain")
    dirty = bool(status_out) if status_out is not None else None
    return GitMetadata(commit=commit or None, branch=branch or None, dirty=dirty)


def _strip_quotes(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        return token[1:-1]
    return token


def _tokenize_command_string(cmd_str: str) -> list[str]:
    """Tokenize a shell command string safely across Windows and POSIX platforms."""
    try:
        raw_tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    except ValueError:
        raw_tokens = cmd_str.split()

    expanded: list[str] = []
    for raw in raw_tokens:
        tok = _strip_quotes(raw)
        if not tok:
            continue
        # Split glued redirections such as `<raw.csv` or `>out.csv` or `2>err.log`
        match = _REDIR_SPLIT_RE.match(tok)
        if match and not tok.startswith(("--", "-")):
            fd = match.group("fd")
            op = match.group("op")
            target = _strip_quotes(match.group("target"))
            expanded.append(f"{fd}{op}")
            if target:
                expanded.append(target)
        else:
            expanded.append(tok)
    return expanded


def _expand_tokens(tokens: Sequence[str]) -> list[str]:
    """Expand glued redirections across a sequence of command tokens."""
    expanded: list[str] = []
    for raw in tokens:
        tok = _strip_quotes(raw)
        if not tok:
            continue
        match = _REDIR_SPLIT_RE.match(tok)
        if match and not tok.startswith(("--", "-")):
            fd = match.group("fd")
            op = match.group("op")
            target = _strip_quotes(match.group("target"))
            expanded.append(f"{fd}{op}")
            if target:
                expanded.append(target)
        else:
            expanded.append(tok)
    return expanded


def _analyze_tokens(
    tokens: Sequence[str],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Extract (general_candidates, input_redirects, output_redirects, output_flags)."""
    general: list[str] = []
    in_redirects: list[str] = []
    out_redirects: list[str] = []
    out_flags: list[str] = []

    idx = 0
    total = len(tokens)
    while idx < total:
        tok = tokens[idx]
        # Input redirection operators
        if tok in ("<", "0<"):
            if idx + 1 < total:
                in_redirects.append(tokens[idx + 1])
                idx += 2
                continue
        # Output redirection operators
        if tok in (">", ">>", "1>", "1>>", "2>", "2>>", "&>", "&>>"):
            if idx + 1 < total:
                out_redirects.append(tokens[idx + 1])
                idx += 2
                continue
        # Explicit output flags (-o file, --out file, --output file)
        if tok in _OUTPUT_FLAGS:
            if idx + 1 < total:
                out_flags.append(tokens[idx + 1])
                idx += 2
                continue
        if tok.startswith(_OUTPUT_FLAG_PREFIXES):
            _, val = tok.split("=", 1)
            if val:
                out_flags.append(_strip_quotes(val))
            idx += 1
            continue

        # Python `-m pkg.module` -> candidate `pkg/module.py` or `src/pkg/module.py`
        if tok == "-m" and idx + 1 < total:
            mod_name = tokens[idx + 1]
            mod_rel = mod_name.replace(".", "/") + ".py"
            general.append(mod_rel)
            general.append(f"src/{mod_rel}")
            idx += 2
            continue

        # `--flag=value` -> extract value as candidate
        if tok.startswith("-") and "=" in tok:
            _, val = tok.split("=", 1)
            if val:
                general.append(_strip_quotes(val))
            idx += 1
            continue

        # Handle embedded redirections inside an unsplit token (e.g. `foo.py<in.txt`)
        if "<" in tok and not tok.startswith("-"):
            left, right = tok.split("<", 1)
            if left:
                general.append(left)
            if right:
                in_redirects.append(right)
            idx += 1
            continue

        general.append(tok)
        idx += 1

    return general, in_redirects, out_redirects, out_flags


def _format_display_command(argv: Sequence[str]) -> str:
    """Format an argv list into a readable shell command string."""
    parts: list[str] = []
    for arg in argv:
        if not arg or any(ch.isspace() for ch in arg) or any(ch in arg for ch in ('"', "'", ";", "|", "&")):
            escaped = arg.replace('"', '\\"')
            parts.append(f'"{escaped}"')
        else:
            parts.append(arg)
    return " ".join(parts)


def _needs_shell(cmd: str | Sequence[str]) -> tuple[bool, str, list[str] | None, list[str]]:
    """Determine execution mode -> (use_shell, display_cmd, argv_or_none, analysis_tokens)."""
    if isinstance(cmd, str):
        tokens = _tokenize_command_string(cmd)
        return True, cmd.strip(), None, tokens

    argv = [str(part) for part in cmd]
    if not argv:
        raise ValueError("Command cannot be empty.")

    if len(argv) == 1:
        single = argv[0].strip()
        if any(ch.isspace() for ch in single) or any(m in single for m in _SHELL_METACHARS):
            return True, single, None, _tokenize_command_string(single)
        return False, single, [single], [single]

    # If caller passed shell operators as separate tokens (e.g. ['python', 'a.py', '<', 'in.txt'])
    shell_ops = {"<", ">", ">>", "1>", "2>", "|", "&&", "||", ";"}
    if any(tok in shell_ops for tok in argv) or any(
        tok.startswith(("<", ">")) and len(tok) > 1 for tok in argv
    ):
        display = _format_display_command(argv)
        return True, display, None, _expand_tokens(argv)

    return False, _format_display_command(argv), argv, _expand_tokens(argv)


def _resolve_candidate_in_snapshot(
    root: Path,
    exec_cwd: Path,
    candidate: str,
    snapshot: dict[str, FileFingerprint],
) -> str | None:
    """Resolve a command token to a workspace rel_path present in `snapshot`."""
    cleaned = _strip_quotes(candidate).strip()
    if not cleaned:
        return None

    # Direct match on normalized path from exec_cwd or root
    rel = try_normalize_rel_path(root, cleaned, base_cwd=exec_cwd)
    if rel is not None and rel in snapshot:
        return rel

    # Try stripping trailing punctuation (commas, colons) sometimes attached in args
    trimmed = cleaned.rstrip(",;:")
    if trimmed and trimmed != cleaned:
        rel = try_normalize_rel_path(root, trimmed, base_cwd=exec_cwd)
        if rel is not None and rel in snapshot:
            return rel

    return None


def run_tracked(
    cmd: str | Sequence[str],
    root: Path | str,
    *,
    cwd: Path | str | None = None,
    explicit_inputs: Sequence[str | Path] | None = None,
    explicit_outputs: Sequence[str | Path] | None = None,
    capture_output: bool = False,
) -> TrackedRunResult:
    """Execute a command while automatically tracking all file inputs, outputs, and context.

    Parameters
    ----------
    cmd:
        Shell command string or argv token sequence.
    root:
        Project root containing `.whyfile/provenance.db`.
    cwd:
        Working directory for executing `cmd` (defaults to `root`).
    explicit_inputs:
        Optional paths explicitly declared as inputs (`--in`).
    explicit_outputs:
        Optional paths explicitly declared as outputs (`--out` or expected replay targets).
    capture_output:
        When True, captures stdout/stderr instead of streaming to the parent console.
    """
    root_path = Path(root).resolve()
    exec_cwd = Path(cwd).resolve() if cwd is not None else root_path
    rel_cwd = try_normalize_rel_path(root_path, exec_cwd) or "."

    use_shell, display_cmd, argv_for_exec, analysis_tokens = _needs_shell(cmd)
    general_cands, in_redir_cands, out_redir_cands, out_flag_cands = _analyze_tokens(
        analysis_tokens
    )

    matcher = IgnoreMatcher.for_workspace(root_path)
    pre_snapshot = scan_workspace(root_path, matcher)

    # Pre-resolve explicit input fingerprints before execution (even if ignored by rules)
    explicit_in_fps: dict[str, FileFingerprint] = {}
    for item in explicit_inputs or ():
        rel = try_normalize_rel_path(root_path, item, base_cwd=exec_cwd)
        if rel is None:
            continue
        if rel in pre_snapshot:
            explicit_in_fps[rel] = pre_snapshot[rel]
        else:
            fp = fingerprint_file(root_path, root_path / rel)
            if fp is not None:
                explicit_in_fps[rel] = fp

    explicit_out_rels: set[str] = set()
    for item in explicit_outputs or ():
        rel = try_normalize_rel_path(root_path, item, base_cwd=exec_cwd)
        if rel is not None:
            explicit_out_rels.add(rel)

    declared_out_targets: set[str] = set(explicit_out_rels)
    for cand in (*out_redir_cands, *out_flag_cands):
        rel = try_normalize_rel_path(root_path, cand, base_cwd=exec_cwd)
        if rel is not None:
            declared_out_targets.add(rel)

    git_meta = capture_git_metadata(root_path)
    started_at = utc_now_iso()
    t0 = time.perf_counter()

    try:
        proc = subprocess.run(
            display_cmd if use_shell else argv_for_exec,  # type: ignore[arg-type]
            cwd=str(exec_cwd),
            shell=use_shell,
            stdout=subprocess.PIPE if capture_output else None,
            stderr=subprocess.PIPE if capture_output else None,
            check=False,
        )
        exit_code = int(proc.returncode)
    except FileNotFoundError as exc:
        exit_code = 127
        if not capture_output:
            print(f"whyfile: command not found: {exc.filename or display_cmd}", file=sys.stderr)

    duration_ms = int(round((time.perf_counter() - t0) * 1000))
    post_snapshot = scan_workspace(root_path, matcher)

    # Detect output files:
    # 1. Newly created files in workspace
    # 2. Modified files (SHA-256 changed OR mtime_ns changed due to rewrite)
    # 3. Explicitly declared outputs or output-redirect/flag targets that exist post-run
    outputs_map: dict[str, FileFingerprint] = {}
    for rel, post_fp in post_snapshot.items():
        pre_fp = pre_snapshot.get(rel)
        if pre_fp is None:
            outputs_map[rel] = post_fp
        elif post_fp.sha256 != pre_fp.sha256 or post_fp.mtime_ns != pre_fp.mtime_ns:
            outputs_map[rel] = post_fp

    for rel in declared_out_targets:
        if rel in outputs_map:
            continue
        if rel in post_snapshot:
            outputs_map[rel] = post_snapshot[rel]
        else:
            fp = fingerprint_file(root_path, root_path / rel)
            if fp is not None:
                outputs_map[rel] = fp

    # Detect input files:
    # 1. Explicit `--in` inputs
    # 2. Input redirection targets (`< file`)
    # 3. Command-line tokens matching existing workspace files (scripts, data files, flag values)
    # Exclude outputs/output-targets from auto-inferred inputs to prevent self-loops!
    inputs_map: dict[str, FileFingerprint] = dict(explicit_in_fps)
    excluded_auto_inputs = set(outputs_map.keys()) | declared_out_targets

    for cand in in_redir_cands:
        rel = _resolve_candidate_in_snapshot(root_path, exec_cwd, cand, pre_snapshot)
        if rel is not None and rel not in excluded_auto_inputs:
            inputs_map[rel] = pre_snapshot[rel]

    for cand in general_cands:
        rel = _resolve_candidate_in_snapshot(root_path, exec_cwd, cand, pre_snapshot)
        if rel is not None and rel not in excluded_auto_inputs:
            inputs_map[rel] = pre_snapshot[rel]

    python_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    platform_str = f"{platform.system()}-{platform.release()}"

    with ProvenanceDB.open(root_path) as db:
        run_rec, in_recs, out_recs = db.record_run(
            command=display_cmd,
            command_argv=argv_for_exec,
            shell=use_shell,
            cwd=rel_cwd,
            started_at=started_at,
            duration_ms=duration_ms,
            exit_code=exit_code,
            git=git_meta,
            python_version=python_ver,
            platform_str=platform_str,
            inputs=inputs_map.values(),
            outputs=outputs_map.values(),
        )

    return TrackedRunResult(
        run=run_rec,
        inputs=in_recs,
        outputs=out_recs,
        exit_code=exit_code,
    )

"""Workspace discovery, ignore-rule matching, and SHA-256 snapshotting."""

from __future__ import annotations

import fnmatch
import hashlib
import os
from pathlib import Path
from typing import Iterable

from whyfile.models import FileFingerprint

WHYFILE_DIR = ".whyfile"
DB_FILENAME = "provenance.db"
IGNORE_FILENAME = ".whyfileignore"

DEFAULT_IGNORE_PATTERNS: tuple[str, ...] = (
    ".git/",
    ".whyfile/",
    "__pycache__/",
    ".venv/",
    "venv/",
    "node_modules/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".tox/",
    ".eggs/",
    "*.egg-info/",
    "*.pyc",
    "*.pyo",
    ".DS_Store",
    "Thumbs.db",
)

HASH_CHUNK_SIZE = 65536


def hash_file(path: Path | str) -> str:
    """Compute hex SHA-256 digest of a file using streaming 64 KiB chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint_file(root: Path, path: Path) -> FileFingerprint | None:
    """Return a FileFingerprint for an existing regular file inside root, else None."""
    try:
        st = path.stat()
        if not path.is_file():
            return None
        sha = hash_file(path)
    except OSError:
        return None
    rel = normalize_rel_path(root, path)
    return FileFingerprint(
        rel_path=rel,
        sha256=sha,
        size_bytes=st.st_size,
        mtime_ns=st.st_mtime_ns,
    )


def normalize_rel_path(
    root: Path | str,
    target: Path | str,
    *,
    base_cwd: Path | str | None = None,
) -> str:
    """Normalize a workspace path into a clean POSIX relative path (e.g. 'data/raw.csv').

    Raises ValueError if the resolved path escapes outside `root`.
    """
    root_resolved = Path(root).resolve()
    raw_str = str(target).strip()

    # Handle POSIX-style paths passed on Windows or vice versa
    candidate = Path(raw_str)
    if not candidate.is_absolute():
        anchor = Path(base_cwd).resolve() if base_cwd is not None else root_resolved
        candidate = (anchor / candidate).resolve()
        # Fallback to project root if anchored relative lookup wasn't inside root or doesn't exist
        try:
            candidate.relative_to(root_resolved)
        except ValueError:
            alt = (root_resolved / raw_str).resolve()
            alt.relative_to(root_resolved)
            candidate = alt
    else:
        candidate = candidate.resolve()

    rel = candidate.relative_to(root_resolved)
    posix = rel.as_posix()
    return "." if posix == "" else posix


def try_normalize_rel_path(
    root: Path | str,
    target: Path | str,
    *,
    base_cwd: Path | str | None = None,
) -> str | None:
    """Like normalize_rel_path(), but returns None instead of raising if outside root."""
    try:
        return normalize_rel_path(root, target, base_cwd=base_cwd)
    except (ValueError, OSError):
        return None


def find_project_root(start: Path | str | None = None) -> Path:
    """Walk upward from `start` (default cwd) to locate an initialized `.whyfile/` root.

    Falls back to the nearest `.git/` directory, and finally to `start` itself.
    """
    current = Path(start).resolve() if start is not None else Path.cwd().resolve()
    if current.is_file():
        current = current.parent

    git_fallback: Path | None = None
    for candidate in (current, *current.parents):
        if (candidate / WHYFILE_DIR).is_dir():
            return candidate
        if git_fallback is None and (candidate / ".git").exists():
            git_fallback = candidate

    return git_fallback if git_fallback is not None else current


class IgnoreMatcher:
    """Evaluates default and `.whyfileignore` patterns against POSIX relative paths."""

    def __init__(self, patterns: Iterable[str]) -> None:
        self._rules: list[tuple[str, bool, bool]] = []
        for raw in patterns:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            dir_only = line.endswith("/")
            cleaned = line.rstrip("/")
            anchored = cleaned.startswith("/") or "/" in cleaned
            cleaned = cleaned.lstrip("/")
            if cleaned:
                self._rules.append((cleaned, dir_only, anchored))

    @classmethod
    def for_workspace(cls, root: Path | str) -> IgnoreMatcher:
        root_path = Path(root).resolve()
        patterns: list[str] = list(DEFAULT_IGNORE_PATTERNS)
        ignore_file = root_path / IGNORE_FILENAME
        if ignore_file.is_file():
            try:
                patterns.extend(ignore_file.read_text(encoding="utf-8").splitlines())
            except OSError:
                pass
        return cls(patterns)

    def is_ignored(self, rel_posix: str, *, is_dir: bool = False) -> bool:
        """Return True if `rel_posix` matches any ignore rule."""
        cleaned = rel_posix.strip("/")
        if not cleaned or cleaned == ".":
            return False

        parts = cleaned.split("/")
        basename = parts[-1]

        for pattern, dir_only, anchored in self._rules:
            if dir_only:
                if anchored:
                    if is_dir and fnmatch.fnmatch(cleaned, pattern):
                        return True
                    if cleaned.startswith(pattern + "/"):
                        return True
                    # Check prefix segments for wildcard anchored dirs
                    for idx in range(1, len(parts) + (1 if is_dir else 0)):
                        prefix = "/".join(parts[:idx])
                        if fnmatch.fnmatch(prefix, pattern):
                            return True
                else:
                    # Any directory component matches
                    check_parts = parts if is_dir else parts[:-1]
                    if any(fnmatch.fnmatch(seg, pattern) for seg in check_parts):
                        return True
            else:
                if anchored:
                    if fnmatch.fnmatch(cleaned, pattern):
                        return True
                else:
                    if fnmatch.fnmatch(basename, pattern) or fnmatch.fnmatch(cleaned, pattern):
                        return True
                    # Also ignore anything inside an ignored directory name
                    if any(fnmatch.fnmatch(seg, pattern) for seg in parts[:-1]):
                        return True
        return False


def scan_workspace(
    root: Path | str,
    ignore_matcher: IgnoreMatcher | None = None,
) -> dict[str, FileFingerprint]:
    """Scan all non-ignored regular files in `root` and return `{rel_path: FileFingerprint}`."""
    root_path = Path(root).resolve()
    matcher = ignore_matcher or IgnoreMatcher.for_workspace(root_path)
    snapshot: dict[str, FileFingerprint] = {}

    for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        rel_dir = current_dir.relative_to(root_path).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir

        # Prune ignored directories in-place so os.walk never enters them
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            d_rel = f"{rel_dir}/{dname}" if rel_dir else dname
            if not matcher.is_ignored(d_rel, is_dir=True):
                kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            f_rel = f"{rel_dir}/{fname}" if rel_dir else fname
            if matcher.is_ignored(f_rel, is_dir=False):
                continue
            fpath = current_dir / fname
            try:
                if fpath.is_symlink() or not fpath.is_file():
                    continue
                st = fpath.stat()
                sha = hash_file(fpath)
            except OSError:
                continue
            snapshot[f_rel] = FileFingerprint(
                rel_path=f_rel,
                sha256=sha,
                size_bytes=st.st_size,
                mtime_ns=st.st_mtime_ns,
            )

    return snapshot

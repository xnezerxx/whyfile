"""Shared pytest fixtures and multi-stage pipeline builders for WhyFile tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from whyfile.db import init_workspace
from whyfile.tracker import run_tracked

CLEAN_SCRIPT = """\
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
lines = [ln.strip().upper() for ln in src.read_text(encoding="utf-8").splitlines() if ln.strip()]
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text("\\n".join(lines) + "\\n", encoding="utf-8")
"""

SUMMARIZE_SCRIPT = """\
import json
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
lines = src.read_text(encoding="utf-8").splitlines()
payload = {"line_count": len(lines), "items": lines}
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
"""

RENDER_SCRIPT = """\
import json
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
data = json.loads(src.read_text(encoding="utf-8"))
md = f"# Report\\n\\nTotal items: {data['line_count']}\\n"
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(md, encoding="utf-8")
"""


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """Provide an initialized temporary WhyFile workspace."""
    init_workspace(tmp_path)
    return tmp_path


@pytest.fixture
def three_stage_pipeline(workspace: Path) -> Path:
    """Create and execute a 3-stage pipeline: raw.csv -> clean.csv -> summary.json -> report.md."""
    scripts = workspace / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (workspace / "raw.csv").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    (scripts / "clean.py").write_text(CLEAN_SCRIPT, encoding="utf-8")
    (scripts / "summarize.py").write_text(SUMMARIZE_SCRIPT, encoding="utf-8")
    (scripts / "render.py").write_text(RENDER_SCRIPT, encoding="utf-8")

    py = sys.executable
    r1 = run_tracked([py, "scripts/clean.py", "raw.csv", "clean.csv"], workspace, capture_output=True)
    assert r1.exit_code == 0
    r2 = run_tracked(
        [py, "scripts/summarize.py", "clean.csv", "summary.json"], workspace, capture_output=True
    )
    assert r2.exit_code == 0
    r3 = run_tracked(
        [py, "scripts/render.py", "summary.json", "report.md"], workspace, capture_output=True
    )
    assert r3.exit_code == 0
    return workspace

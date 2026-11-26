<div align="center">

# WhyFile

**Zero-Config Causal File Provenance ("DNA") Tracker & Stale Artifact Detector**

[![CI](https://github.com/xnezerxx/whyfile/actions/workflows/ci.yml/badge.svg)](https://github.com/xnezerxx/whyfile/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-10b981.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3b82f6.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/Runtime%20Dependencies-0-06b6d4.svg)](pyproject.toml)

*Know **where** every generated file came from, **whether** it is stale, **which** edited data file or script broke it, and **replay** the exact minimal chain to reproduce it.*

</div>

---

## Why WhyFile?

In data science, ML experiments, build pipelines, and local research repos, files multiply fast: `clean.csv`, `features_v2.parquet`, `summary.json`, `report.md`. Two days later:

- *"Which exact command and Git commit produced `report.md`?"*
- *"I tweaked `scripts/clean.py` — which downstream files are now silently out of date?"*
- *"Did someone hand-edit `summary.json` outside the pipeline?"*
- *"If I rerun from scratch, do I get bit-for-bit identical SHA-256 outputs?"*

**WhyFile** answers all four questions in milliseconds — **without rewriting your code into a DAG framework, without YAML manifests, and with ZERO external runtime dependencies** (100% Python 3.11+ standard library + local SQLite).

```mermaid
flowchart LR
    raw(["raw.csv [MODIFIED_OUTSIDE]"]):::modified
    s1(["scripts/clean.py [SOURCE]"]):::source
    s2(["scripts/summarize.py [SOURCE]"]):::source
    s3(["scripts/render_report.py [SOURCE]"]):::source
    r1{{"#1: python scripts/clean.py raw.csv clean.csv"}}:::command
    clean(["clean.csv [STALE]"]):::stale
    r2{{"#2: python scripts/summarize.py clean.csv summary.json"}}:::command
    summ(["summary.json [STALE]"]):::stale
    r3{{"#3: python scripts/render_report.py summary.json report.md"}}:::command
    rep(["report.md [STALE]"]):::stale

    raw --> r1
    s1 --> r1
    r1 --> clean
    clean --> r2
    s2 --> r2
    r2 --> summ
    summ --> r3
    s3 --> r3
    r3 --> rep

    classDef stale fill:#78350f,stroke:#f59e0b,color:#fffbeb,stroke-width:2px;
    classDef modified fill:#7c2d12,stroke:#f97316,color:#fff7ed,stroke-width:2px;
    classDef source fill:#1e1b4b,stroke:#6366f1,color:#eef2ff,stroke-width:2px;
    classDef command fill:#083344,stroke:#06b6d4,color:#ecfeff,stroke-width:2px;
```

---

## Key Features

| Capability | Description |
| :--- | :--- |
| **Zero-Config Automatic Tracking** | Prefix any shell command with `whyfile run --` (or `wf`). Pre/post SHA-256 workspace snapshots automatically capture every created or modified output file and infer inputs from CLI tokens, `--flag=value` args, executed scripts, `-m` modules, and `<` / `>` redirections. |
| **Script & Source Staleness Propagation** | Editing *either* an upstream data file (`raw.csv`) *or* a transformation script (`scripts/clean.py`) immediately flags every transitive downstream artifact as `STALE` with exact root causes. |
| **Live Integrity Classification** | Every artifact is evaluated against live disk SHA-256 digests: `FRESH`, `STALE`, `MODIFIED_OUTSIDE`, `MISSING`, or `SOURCE`. |
| **Forward Impact Analysis** | Run `whyfile impact <file>` before editing a dataset or helper script to inspect the full direct + transitive blast radius. |
| **Topological Replay & Determinism Check** | `whyfile replay <file>` computes the minimal topologically ordered upstream run chain, previews it with `--dry-run`, or re-executes it and verifies whether regenerated SHA-256 hashes match history bit-for-bit. |
| **Interactive HTML DAG Explorer** | Export a single self-contained dark forensic studio HTML app (`whyfile graph --format html -o lineage.html`) with pan/zoom SVG, search, status filters, causal-chain highlighting, SHA-256 inspector, and copyable replay commands. |
| **Mermaid, Graphviz DOT & JSON** | First-class export to `mermaid`, `dot`, `json`, and `html`, plus `--json` machine-readable output on CLI commands and CI-ready `whyfile stale --exit-code`. |
| **Zero External Dependencies** | Pure Python 3.11+ stdlib (`sqlite3`, `hashlib`, `subprocess`, `pathlib`, `argparse`, `shlex`, `html`). Runs identically on Windows, Linux, and macOS. |

---

## Quick Start

### Install

```bash
pip install git+https://github.com/xnezerxx/whyfile.git
```

Or install locally in editable mode for development:

```bash
git clone https://github.com/xnezerxx/whyfile.git
cd whyfile
pip install -e ".[dev]"
```

### Try the Built-in 3-Stage Demo (30 Seconds)

```bash
whyfile demo
```

This creates a realistic 3-stage pipeline (`raw.csv -> clean.csv -> summary.json -> report.md`), executes it tracked, mutates `raw.csv`, detects every stale artifact, explains the lineage, exports an interactive `lineage.html` DAG Explorer, replays the pipeline automatically, and verifies bit-for-bit SHA-256 determinism.

### Everyday Workflow

```bash
# 1. Initialize provenance database (.whyfile/provenance.db)
whyfile init

# 2. Run commands normally, prefixed with `whyfile run --`
whyfile run -- python scripts/clean.py raw.csv clean.csv
whyfile run -- python scripts/summarize.py clean.csv summary.json
whyfile run -- python scripts/render_report.py summary.json report.md

# 3. Inspect any file's complete causal DNA
whyfile explain report.md

# 4. Detect stale, hand-modified, or missing artifacts across the repo
whyfile stale

# 5. Check blast radius before editing a file
whyfile impact raw.csv

# 6. Reproduce any target artifact automatically
whyfile replay report.md --dry-run
whyfile replay report.md

# 7. Open an interactive dark-mode DAG Explorer
whyfile graph --format html -o lineage.html
```

---

## Example Terminal Output

### `whyfile explain report.md` (after editing `raw.csv`)

```text
report.md [STALE] sha256:9f24c8b1d2a0 (238 B)
! upstream input 'summary.json' is stale
run #3 -> python scripts/render_report.py summary.json report.md (38ms, 2026-11-26T12:15:02.114Z | git:main@a4e91c2*)
├── scripts/render_report.py [SOURCE] sha256:5c1a8e94f01b (512 B)
└── summary.json [STALE] sha256:814d33a0b7f9 (184 B)
    ! upstream input 'clean.csv' is stale
    run #2 -> python scripts/summarize.py clean.csv summary.json (34ms, 2026-11-26T12:15:02.061Z | git:main@a4e91c2*)
    ├── clean.csv [STALE] sha256:73a9e05f12c4 (116 B)
    │   ! input 'raw.csv' was modified
    │   run #1 -> python scripts/clean.py raw.csv clean.csv (31ms, 2026-11-26T12:15:02.015Z | git:main@a4e91c2*)
    │   ├── raw.csv [MODIFIED_OUTSIDE] sha256:e4b019c7a8d3 (168 B)
    │   │   ! source file modified since consumed (3d91a04f11 -> e4b019c7a8)
    │   └── scripts/clean.py [SOURCE] sha256:2f71c409b5e1 (482 B)
    └── scripts/summarize.py [SOURCE] sha256:a9103f72d4c8 (540 B)

Root cause(s): raw.csv
Suggested fix: whyfile replay report.md
```

### `whyfile replay report.md`

```text
[REPLAY COMPLETE] Target: report.md (3 step(s))

  1. OK new run #4: python scripts/clean.py raw.csv clean.csv
       clean.csv: NEW DIGEST (73a9e05f12c4 -> 4c189d2a7e03)
  2. OK new run #5: python scripts/summarize.py clean.csv summary.json
       summary.json: NEW DIGEST (814d33a0b7f9 -> c09e7b1134a5)
  3. OK new run #6: python scripts/render_report.py summary.json report.md
       report.md: NEW DIGEST (9f24c8b1d2a0 -> 1f83a6d09c41)

Digest updated: 'report.md' regenerated with new SHA-256 (9f24c8b1d2a0 -> 1f83a6d09c41)
```

Re-running `whyfile replay report.md` again without upstream edits confirms bit-for-bit reproducibility:

```text
Determinism check: 'report.md' matched historical SHA-256 (1f83a6d09c41e27b...)
```

---

## Shell Integration (`wf` Shortcut)

Generate shell helpers so tracking any command is just `wf <command>`:

```bash
# Bash (~/.bashrc)
eval "$(whyfile hook bash)"

# Zsh (~/.zshrc)
eval "$(whyfile hook zsh)"
```

```powershell
# PowerShell ($PROFILE)
Invoke-Expression (whyfile hook powershell | Out-String)
```

This adds:
- `wf <cmd...>` -> `whyfile run -- <cmd...>`
- `wfe <file>` -> `whyfile explain <file>`
- `wfs` -> `whyfile stale`
- `wfi <file>` -> `whyfile impact <file>`
- `wfr <file>` -> `whyfile replay <file>`
- `wfg` -> `whyfile graph --format html -o lineage.html`

---

## CLI Reference

| Command | Flags | Purpose |
| :--- | :--- | :--- |
| `whyfile init` | `--root DIR` | Create `.whyfile/provenance.db` in the workspace |
| `whyfile run` | `--in FILE`, `--out FILE`, `-q/--quiet`, `-- <cmd...>` | Execute a command and record inputs, outputs, SHA-256 digests, timing, exit code, and Git metadata |
| `whyfile explain <file>` | `--json` | Show recursive backward lineage tree and live status |
| `whyfile stale` | `--json`, `--exit-code` | Flag all stale, modified-outside, or missing tracked outputs (`--exit-code` returns `1` for CI gates) |
| `whyfile impact <file>` | `--json` | List direct and transitive downstream artifacts depending on `<file>` |
| `whyfile replay <file>` | `--dry-run`, `--json` | Topologically replay minimal upstream chain & verify SHA-256 determinism |
| `whyfile history` | `-n/--limit N`, `--json` | Show reverse-chronological tracked runs |
| `whyfile graph` | `-f/--format html\|mermaid\|dot\|json`, `-o FILE`, `--target FILE` | Export full or target-scoped provenance DAG |
| `whyfile hook <shell>` | `powershell`, `bash`, `zsh` | Output shell wrapper helpers |
| `whyfile demo` | `--dir PATH` | Run built-in 3-stage interactive pipeline demo |

### Custom Ignore Rules (`.whyfileignore`)

WhyFile automatically skips `.git/`, `.whyfile/`, `__pycache__/`, `.venv/`, `venv/`, `node_modules/`, `.pytest_cache/`, `*.pyc`, and OS metadata files. Add a `.whyfileignore` file in your project root for custom patterns:

```gitignore
# Ignore scratch outputs and large temporary caches
*.tmp
logs/
cache/*.bin
```

---

## Architecture

```mermaid
flowchart TD
    CLI["cli.py · Argparse CLI & JSON/ANSI Formatters"] --> Tracker["tracker.py · Subprocess Runner & Token/Redirect Inference"]
    CLI --> Analyzer["analyzer.py · Recursive Lineage, Stale, Impact & Topological Replay"]
    CLI --> Graph["graph.py · Interactive HTML Studio, Mermaid, DOT, JSON"]
    CLI --> Hooks["hooks.py · PowerShell / Bash / Zsh Helpers"]
    CLI --> Demo["demo.py · Built-in 3-Stage Pipeline Showcase"]

    Tracker --> Scanner["scanner.py · Streaming SHA-256 & .whyfileignore Walker"]
    Tracker --> DB["db.py · SQLite Provenance Store (.whyfile/provenance.db)"]
    Analyzer --> Scanner
    Analyzer --> DB
    Analyzer --> Tracker
    Graph --> Analyzer
    Graph --> DB
```

### SQLite Schema (`.whyfile/provenance.db`)

- **`runs`**: `id`, `command`, `command_argv`, `shell`, `cwd`, `started_at`, `duration_ms`, `exit_code`, `git_commit`, `git_branch`, `git_dirty`, `python_version`, `platform`
- **`artifacts`**: `id`, `rel_path` (normalized POSIX path), `sha256`, `size_bytes`, `recorded_at`
- **`edges`**: `run_id`, `artifact_id`, `role` (`'input' | 'output'`)

---

## Roadmap

- [x] Zero-dependency SQLite provenance engine & automatic SHA-256 workspace diffing
- [x] Script-edit and source-edit transitive staleness propagation & root-cause reporting
- [x] Forward `impact` queries and topological `replay` with SHA-256 determinism verification
- [x] Self-contained interactive HTML DAG Explorer, Mermaid, Graphviz DOT, and JSON exports
- [ ] Optional `strace` / `dtrace` / `fs_usage` syscall tracer plugin for implicitly read files not passed on CLI
- [ ] Environment variable allowlist snapshotting (`--track-env`)
- [ ] `whyfile diff <run_a> <run_b>` side-by-side run comparison
- [ ] Pre-commit hook integration to block committing stale generated artifacts

---

## Contributing & License

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines and [SECURITY.md](SECURITY.md) for security notes.

Licensed under the [MIT License](LICENSE) — Copyright (c) 2026 [xnezerxx](https://github.com/xnezerxx).

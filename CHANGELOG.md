# Changelog

All notable changes to **WhyFile** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-11-26

### Added

- **Zero-dependency Python 3.11+ package** (`whyfile`) with SQLite provenance storage at `.whyfile/provenance.db`.
- **Automatic workspace & command tracker (`whyfile run`)**:
  - Pre/post SHA-256 snapshotting with `.whyfileignore` support and sane defaults.
  - Automatic input inference from positional args, `--flag=value` tokens, executed scripts, `-m` modules, shell redirections (`<`, `>`), and explicit `--in` / `--out` flags.
  - Automatic Git metadata capture (`commit`, `branch`, `dirty`), execution duration, exit code, Python version, and platform.
- **Causal DAG analyzer**:
  - `whyfile explain <file>`: recursive backward lineage tree with live `FRESH`, `STALE`, `MODIFIED_OUTSIDE`, `MISSING`, and `SOURCE` classification.
  - `whyfile stale`: workspace-wide transitive staleness scanner with exact root-cause identification and CI-friendly `--exit-code`.
  - `whyfile impact <file>`: forward blast-radius analysis across direct and transitive downstream artifacts.
  - `whyfile replay <file> [--dry-run]`: topological minimal replay planner and executor with SHA-256 determinism verification.
  - `whyfile history`: reverse-chronological tracked run log.
- **Graph exporters (`whyfile graph`)**:
  - Self-contained dark forensic studio **Interactive HTML DAG Explorer** with pan/zoom SVG, status filters, search, causal-path highlighting, forensic inspector, and copyable replay commands.
  - Mermaid flowchart (`mermaid`), Graphviz (`dot`), and structured `json` exporters.
- **Shell integration (`whyfile hook powershell|bash|zsh`)**: ready-to-eval `wf`, `wfe`, `wfs`, `wfi`, `wfr`, and `wfg` shell helpers.
- **Built-in interactive demo (`whyfile demo`)**: 3-stage data pipeline (`raw.csv -> clean.csv -> summary.json -> report.md`) demonstrating tracking, mutation, stale detection, lineage explanation, HTML DAG export, and deterministic replay.

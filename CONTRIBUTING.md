# Contributing to WhyFile

Thank you for your interest in contributing to **WhyFile**! We welcome bug reports, documentation improvements, and pull requests of all sizes.

## Guiding Principles

1. **Zero runtime dependencies**: WhyFile's runtime (`src/whyfile/`) must use **Python 3.11+ standard library only**. Keep installation instantaneous and cross-platform.
2. **Cross-platform parity**: Every feature must work identically on Windows, Linux, and macOS (normalize stored paths to POSIX relative paths, handle non-UTF-8 terminals gracefully, close SQLite handles cleanly).
3. **Strict typing & clean modularity**: Use `from __future__ import annotations` and full type annotations across all modules.
4. **Tests for every behavior**: Add or update `pytest` tests for every bug fix or new capability.

## Local Development Setup

```bash
git clone https://github.com/xnezerxx/whyfile.git
cd whyfile
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install -e ".[dev]"
```

## Running Tests & Verification

```bash
# Run the full test suite
pytest -v

# Run the built-in end-to-end demo
python -m whyfile demo
```

## Pull Request Process

1. Fork the repository and create a feature branch (`git checkout -b feat/my-improvement`).
2. Write clean, well-typed code and accompanying unit/integration tests.
3. Ensure `pytest` passes with zero errors or warnings on your machine.
4. Update `README.md` or `CHANGELOG.md` if your change affects user-facing CLI flags or public APIs.
5. Open a Pull Request describing the motivation, design choices, and test coverage.

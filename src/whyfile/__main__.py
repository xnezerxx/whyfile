"""Module execution entrypoint for `python -m whyfile`."""

from __future__ import annotations

from whyfile.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

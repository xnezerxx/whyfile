# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| 0.1.x   | Yes       |

## Security Design Notes

- **Local-only provenance**: WhyFile stores provenance metadata exclusively in `<project_root>/.whyfile/provenance.db` and makes zero outbound network calls.
- **No external runtime dependencies**: Built 100% on the Python 3.11+ standard library to minimize supply-chain exposure.
- **Safe HTML export**: Interactive DAG HTML exports escape all user-supplied filenames, commands, and embedded JSON payloads (`<`, `>`, `&`) to prevent script-tag breakout or XSS when inspecting graphs generated from untrusted workspaces.
- **Replay execution**: `whyfile replay` re-executes commands recorded in `.whyfile/provenance.db`. Always inspect a replay plan with `whyfile replay <file> --dry-run` before executing provenance databases obtained from untrusted sources.

## Reporting a Vulnerability

If you discover a security vulnerability, please **do not** open a public issue. Instead, report it privately via GitHub Security Advisories at:

`https://github.com/xnezerxx/whyfile/security/advisories/new`

Please include reproduction steps, affected versions, and any suggested mitigations. You can expect an acknowledgment within 72 hours.

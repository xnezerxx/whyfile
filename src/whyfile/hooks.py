"""Shell integration hook generators for PowerShell, Bash, and Zsh."""

from __future__ import annotations

SUPPORTED_SHELLS: tuple[str, ...] = ("powershell", "bash", "zsh")

_POWERSHELL_HOOK = r"""# WhyFile shell integration for PowerShell
# Add to your PowerShell $PROFILE:
#   Invoke-Expression (whyfile hook powershell | Out-String)

function wf {
    <#
    .SYNOPSIS
    Run any command under WhyFile causal provenance tracking.
    .EXAMPLE
    wf python scripts/clean.py data/raw.csv build/clean.csv
    #>
    if ($args.Count -eq 0) {
        Write-Host "Usage: wf <command> [args...]" -ForegroundColor Yellow
        return
    }
    & whyfile run -- @args
}

function wfe { param([Parameter(Mandatory)][string]$Path) & whyfile explain $Path }
function wfs { & whyfile stale @args }
function wfi { param([Parameter(Mandatory)][string]$Path) & whyfile impact $Path }
function wfr { param([Parameter(Mandatory)][string]$Path) & whyfile replay $Path @args }
function wfg { & whyfile graph --format html -o lineage.html @args }

# Tip: Auto-check for stale artifacts whenever you enter a tracked project:
#   if (Test-Path ".whyfile/provenance.db") { whyfile stale }
"""

_BASH_HOOK = r"""# WhyFile shell integration for Bash
# Add to your ~/.bashrc:
#   eval "$(whyfile hook bash)"

wf() {
  if [ "$#" -eq 0 ]; then
    echo "Usage: wf <command> [args...]" >&2
    return 1
  fi
  whyfile run -- "$@"
}

wfe() { whyfile explain "$@"; }
wfs() { whyfile stale "$@"; }
wfi() { whyfile impact "$@"; }
wfr() { whyfile replay "$@"; }
wfg() { whyfile graph --format html -o lineage.html "$@"; }

# Tip: Show stale artifact count in your prompt or run in CI:
#   whyfile stale --exit-code
"""

_ZSH_HOOK = r"""# WhyFile shell integration for Zsh
# Add to your ~/.zshrc:
#   eval "$(whyfile hook zsh)"

wf() {
  if (( $# == 0 )); then
    print -u2 "Usage: wf <command> [args...]"
    return 1
  fi
  whyfile run -- "$@"
}

wfe() { whyfile explain "$@"; }
wfs() { whyfile stale "$@"; }
wfi() { whyfile impact "$@"; }
wfr() { whyfile replay "$@"; }
wfg() { whyfile graph --format html -o lineage.html "$@"; }

# Tip: Automatically warn about stale outputs when changing into a tracked repo:
#   _whyfile_chpwd() { [[ -f .whyfile/provenance.db ]] && whyfile stale; }
#   autoload -Uz add-zsh-hook && add-zsh-hook chpwd _whyfile_chpwd
"""


def generate_hook(shell: str) -> str:
    """Return ready-to-eval shell integration helper script for `shell`."""
    key = shell.lower().strip()
    if key in ("powershell", "pwsh", "ps1"):
        return _POWERSHELL_HOOK
    if key == "bash":
        return _BASH_HOOK
    if key == "zsh":
        return _ZSH_HOOK
    raise ValueError(
        f"Unsupported shell: {shell!r}. Expected one of: {', '.join(SUPPORTED_SHELLS)}."
    )

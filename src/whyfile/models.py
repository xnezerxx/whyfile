"""Core domain models for WhyFile provenance tracking and causal analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ArtifactStatus(str, Enum):
    """Live integrity and causal freshness status of a workspace file."""

    FRESH = "FRESH"
    STALE = "STALE"
    MODIFIED_OUTSIDE = "MODIFIED_OUTSIDE"
    MISSING = "MISSING"
    SOURCE = "SOURCE"


@dataclass(frozen=True)
class FileFingerprint:
    """Content-addressed fingerprint of a workspace file at a point in time."""

    rel_path: str
    sha256: str
    size_bytes: int
    mtime_ns: int = 0


@dataclass(frozen=True)
class GitMetadata:
    """Captured Git repository context at execution time."""

    commit: str | None = None
    branch: str | None = None
    dirty: bool | None = None


@dataclass(frozen=True)
class RunRecord:
    """Recorded execution of a tracked command."""

    id: int
    command: str
    cwd: str
    started_at: str
    duration_ms: int
    exit_code: int
    git_commit: str | None
    git_branch: str | None
    git_dirty: bool | None
    python_version: str
    platform: str
    command_argv: tuple[str, ...] | None = None
    shell: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "command": self.command,
            "command_argv": list(self.command_argv) if self.command_argv is not None else None,
            "shell": self.shell,
            "cwd": self.cwd,
            "started_at": self.started_at,
            "duration_ms": self.duration_ms,
            "exit_code": self.exit_code,
            "git_commit": self.git_commit,
            "git_branch": self.git_branch,
            "git_dirty": self.git_dirty,
            "python_version": self.python_version,
            "platform": self.platform,
        }


@dataclass(frozen=True)
class ArtifactRecord:
    """Recorded artifact snapshot linked to a run via an input or output edge."""

    id: int
    rel_path: str
    sha256: str
    size_bytes: int
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "rel_path": self.rel_path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "recorded_at": self.recorded_at,
        }


@dataclass(frozen=True)
class RunSummary:
    """Run record enriched with its input and output artifact counts and paths."""

    run: RunRecord
    inputs: tuple[ArtifactRecord, ...]
    outputs: tuple[ArtifactRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.run.to_dict(),
            "inputs": [a.to_dict() for a in self.inputs],
            "outputs": [a.to_dict() for a in self.outputs],
        }


@dataclass(frozen=True)
class TrackedRunResult:
    """Result returned by run_tracked() after executing and recording a command."""

    run: RunRecord
    inputs: tuple[ArtifactRecord, ...]
    outputs: tuple[ArtifactRecord, ...]
    exit_code: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "run": self.run.to_dict(),
            "inputs": [a.to_dict() for a in self.inputs],
            "outputs": [a.to_dict() for a in self.outputs],
            "exit_code": self.exit_code,
        }


@dataclass
class LineageNode:
    """Recursive causal lineage node returned by explain()."""

    rel_path: str
    status: ArtifactStatus
    current_sha256: str | None
    current_size_bytes: int | None
    recorded_sha256: str | None
    recorded_size_bytes: int | None
    expected_by_consumer_sha256: str | None = None
    drifted_from_consumer: bool = False
    producing_run: RunRecord | None = None
    inputs: list[LineageNode] = field(default_factory=list)
    root_causes: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    cycle_detected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "status": self.status.value,
            "current_sha256": self.current_sha256,
            "current_size_bytes": self.current_size_bytes,
            "recorded_sha256": self.recorded_sha256,
            "recorded_size_bytes": self.recorded_size_bytes,
            "expected_by_consumer_sha256": self.expected_by_consumer_sha256,
            "drifted_from_consumer": self.drifted_from_consumer,
            "producing_run": self.producing_run.to_dict() if self.producing_run else None,
            "root_causes": list(self.root_causes),
            "reasons": list(self.reasons),
            "cycle_detected": self.cycle_detected,
            "inputs": [child.to_dict() for child in self.inputs],
        }


@dataclass(frozen=True)
class StaleArtifact:
    """A single tracked output that is stale, modified outside tracking, or missing."""

    rel_path: str
    status: ArtifactStatus
    producing_run: RunRecord
    recorded_sha256: str
    current_sha256: str | None
    root_causes: tuple[str, ...]
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "status": self.status.value,
            "producing_run": self.producing_run.to_dict(),
            "recorded_sha256": self.recorded_sha256,
            "current_sha256": self.current_sha256,
            "root_causes": list(self.root_causes),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class StaleReport:
    """Workspace-wide stale artifact detection report."""

    total_tracked_outputs: int
    fresh_count: int
    stale_items: tuple[StaleArtifact, ...]

    @property
    def has_stale(self) -> bool:
        return len(self.stale_items) > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_tracked_outputs": self.total_tracked_outputs,
            "fresh_count": self.fresh_count,
            "stale_count": len(self.stale_items),
            "has_stale": self.has_stale,
            "items": [item.to_dict() for item in self.stale_items],
        }


@dataclass(frozen=True)
class ImpactEntry:
    """Downstream artifact affected by changes to a source file."""

    rel_path: str
    depth: int
    status: ArtifactStatus
    producing_run: RunRecord
    via_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "depth": self.depth,
            "status": self.status.value,
            "producing_run_id": self.producing_run.id,
            "command": self.producing_run.command,
            "via_path": self.via_path,
        }


@dataclass(frozen=True)
class ImpactReport:
    """Forward provenance impact report for a workspace path."""

    source_path: str
    source_status: ArtifactStatus
    direct_dependents: tuple[ImpactEntry, ...]
    transitive_dependents: tuple[ImpactEntry, ...]
    affected_runs: tuple[RunRecord, ...]

    @property
    def all_dependents(self) -> tuple[ImpactEntry, ...]:
        return self.direct_dependents + self.transitive_dependents

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_status": self.source_status.value,
            "direct_count": len(self.direct_dependents),
            "transitive_count": len(self.transitive_dependents),
            "total_affected": len(self.all_dependents),
            "direct_dependents": [e.to_dict() for e in self.direct_dependents],
            "transitive_dependents": [e.to_dict() for e in self.transitive_dependents],
            "affected_runs": [r.to_dict() for r in self.affected_runs],
        }


@dataclass(frozen=True)
class ReplayStep:
    """Single command step in a topologically ordered replay plan."""

    order: int
    run: RunRecord
    input_paths: tuple[str, ...]
    expected_outputs: tuple[ArtifactRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "run": self.run.to_dict(),
            "input_paths": list(self.input_paths),
            "expected_outputs": [o.to_dict() for o in self.expected_outputs],
        }


@dataclass(frozen=True)
class ReplayPlan:
    """Ordered plan of upstream runs required to reproduce a target artifact."""

    target_path: str
    steps: tuple[ReplayStep, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_path": self.target_path,
            "step_count": len(self.steps),
            "steps": [s.to_dict() for s in self.steps],
        }


@dataclass(frozen=True)
class OutputVerification:
    """Determinism verification for a single artifact produced during replay."""

    rel_path: str
    historical_sha256: str
    replayed_sha256: str | None
    deterministic: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "historical_sha256": self.historical_sha256,
            "replayed_sha256": self.replayed_sha256,
            "deterministic": self.deterministic,
        }


@dataclass(frozen=True)
class ReplayStepResult:
    """Execution outcome of a single replayed step."""

    step: ReplayStep
    new_run_id: int | None
    exit_code: int
    verifications: tuple[OutputVerification, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step.to_dict(),
            "new_run_id": self.new_run_id,
            "exit_code": self.exit_code,
            "verifications": [v.to_dict() for v in self.verifications],
        }


@dataclass(frozen=True)
class ReplayResult:
    """Full outcome of a replay plan execution or dry-run."""

    plan: ReplayPlan
    dry_run: bool
    succeeded: bool
    step_results: tuple[ReplayStepResult, ...]
    target_verification: OutputVerification | None

    @property
    def all_deterministic(self) -> bool:
        all_verifs = [v for sr in self.step_results for v in sr.verifications]
        return bool(all_verifs) and all(v.deterministic for v in all_verifs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan.to_dict(),
            "dry_run": self.dry_run,
            "succeeded": self.succeeded,
            "all_deterministic": self.all_deterministic,
            "target_verification": (
                self.target_verification.to_dict() if self.target_verification else None
            ),
            "step_results": [sr.to_dict() for sr in self.step_results],
        }

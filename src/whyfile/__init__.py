"""WhyFile — Zero-Config Causal File Provenance ('DNA') Tracker & Stale Artifact Detector."""

from __future__ import annotations

__version__ = "0.1.0"

from whyfile.analyzer import execute_replay, explain, find_stale, impact, plan_replay
from whyfile.db import ProvenanceDB, init_workspace
from whyfile.demo import DemoResult, run_demo
from whyfile.graph import ProvenanceGraph, build_provenance_graph, export_graph
from whyfile.hooks import SUPPORTED_SHELLS, generate_hook
from whyfile.models import (
    ArtifactRecord,
    ArtifactStatus,
    FileFingerprint,
    GitMetadata,
    ImpactEntry,
    ImpactReport,
    LineageNode,
    OutputVerification,
    ReplayPlan,
    ReplayResult,
    ReplayStep,
    ReplayStepResult,
    RunRecord,
    RunSummary,
    StaleArtifact,
    StaleReport,
    TrackedRunResult,
)
from whyfile.scanner import IgnoreMatcher, find_project_root, hash_file, scan_workspace
from whyfile.tracker import capture_git_metadata, run_tracked

__all__ = [
    "__version__",
    "ArtifactRecord",
    "ArtifactStatus",
    "DemoResult",
    "FileFingerprint",
    "GitMetadata",
    "IgnoreMatcher",
    "ImpactEntry",
    "ImpactReport",
    "LineageNode",
    "OutputVerification",
    "ProvenanceDB",
    "ProvenanceGraph",
    "ReplayPlan",
    "ReplayResult",
    "ReplayStep",
    "ReplayStepResult",
    "RunRecord",
    "RunSummary",
    "SUPPORTED_SHELLS",
    "StaleArtifact",
    "StaleReport",
    "TrackedRunResult",
    "build_provenance_graph",
    "capture_git_metadata",
    "execute_replay",
    "explain",
    "export_graph",
    "find_project_root",
    "find_stale",
    "generate_hook",
    "hash_file",
    "impact",
    "init_workspace",
    "plan_replay",
    "run_demo",
    "run_tracked",
    "scan_workspace",
]

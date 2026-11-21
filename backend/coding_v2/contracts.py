"""Versioned coding contracts. schema_version 1.

Storage, patch bytes, and commit ids are omitted until those pipelines exist.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SchemaVersion = Literal[1]
RunModeName = Literal["ask", "plan", "architect", "draft", "agent"]


class PermissionPolicy(BaseModel):
    """What this run mode may do. Derived from the mode, not from the user text."""

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    mode: RunModeName
    read_repo: bool
    execute_commands: bool
    stage_edits: bool
    modify_live_repo: bool
    # False denies network and any path outside the linked workspace.
    network_external: bool


class TaskSpec(BaseModel):
    """A versioned description of the job. Not a task-store row.

    requested_mode and live_write copy the run mode and its permission policy.
    They do not authorize a write.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    goal: str
    constraints: list[str] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)
    requested_mode: str = ""
    live_write: bool = False


class Candidate(BaseModel):
    """One proposed file. The body of the change is not stored here yet.

    digest is the proposal write hash. It does not authorize a write.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    path: str
    summary: str = ""
    id: str = ""
    snapshot_id: str = ""
    digest: str = ""


class ProposalEdit(BaseModel):
    """One file in a proposal. The bytes themselves are not stored here."""

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    path: str
    op: Literal["update", "add"]
    read_hash: str = ""
    write_hash: str = ""


class ChangeProposal(BaseModel):
    """A staged proposal. It does not authorize a live write by itself."""

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    goal: str
    candidates: list[Candidate] = Field(default_factory=list)
    staged: bool = True
    id: str = ""
    snapshot_id: str = ""
    edits: list[ProposalEdit] = Field(default_factory=list)


class WorkspaceSnapshot(BaseModel):
    """In-memory picture of the files one commit will touch. Not a database row."""

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    id: str
    root: str
    files: dict[str, str] = Field(default_factory=dict)
    buffers: dict[str, str] = Field(default_factory=dict)


class VerificationReport(BaseModel):
    """A check of one staged candidate. Valid for one snapshot id and candidate_digest."""

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    passed: bool
    status: str = ""
    candidate_digest: str = ""
    snapshot_id: str = ""
    checks: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class CommitResult(BaseModel):
    """Whether a live apply happened. A proposal alone does not set this."""

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
    applied: bool
    summary: str = ""
    status: str = ""
    changed_files: list[str] = Field(default_factory=list)
    rollback_id: str = ""

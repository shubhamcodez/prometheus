"""Formal schema types for the Prometheus Unified Ontology Layer (ADR-0001).

Pure Python stdlib (``StrEnum``, frozen ``dataclass``) — zero external graph or
RDF dependencies. Shared across Action/Surface authorization, Bi-Temporal
Memory Claims, W3C PROV-O Lineage, Workspace Impact Subgraphs, and Typed
Skill/Competency DAGs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Optional

from runtime.effects import EffectClass


class EntityKind(StrEnum):
    OWNER = "owner"
    PERSON = "person"
    PROJECT = "project"
    REPOSITORY = "repository"
    SERVICE = "service"
    FILE = "file"
    SYMBOL = "symbol"
    PREFERENCE = "preference"
    CONSTRAINT = "constraint"
    DECISION = "decision"
    GOAL = "goal"
    CUSTOM_AGENT = "custom_agent"
    EXTERNAL_ACCOUNT = "external_account"
    SKILL_CONCEPT = "skill_concept"
    ARTIFACT = "artifact"


class TrustTier(StrEnum):
    SYSTEM_VERIFIED = "system_verified"
    USER_EXPLICIT = "user_explicit"
    TOOL_VERIFIED = "tool_verified"
    DREAM_CONSOLIDATED = "dream_consolidated"
    UNTRUSTED_RETRIEVED = "untrusted_retrieved"


class Reversibility(StrEnum):
    NONE_READ = "none_read"
    CHECKPOINT_REVERSIBLE = "checkpoint_reversible"
    API_COMPENSATABLE = "api_compensatable"
    IRREVERSIBLE = "irreversible"


class ProvRelation(StrEnum):
    WAS_GENERATED_BY = "was_generated_by"
    WAS_DERIVED_FROM = "was_derived_from"
    WAS_ATTRIBUTED_TO = "was_attributed_to"
    GOVERNED_BY_CONSENT = "governed_by_consent"


class WorkspaceRelation(StrEnum):
    IMPORTS = "imports"
    INHERITS = "inherits"
    DEFINES = "defines"
    COVERS = "covers"
    GOVERNS = "governs"


@dataclass(frozen=True)
class EntityNode:
    entity_id: str
    kind: EntityKind
    canonical_name: str
    aliases: tuple[str, ...] = ()
    attributes: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "kind": self.kind.value if isinstance(self.kind, EntityKind) else str(self.kind),
            "canonical_name": self.canonical_name,
            "aliases": list(self.aliases),
            "attributes": dict(self.attributes),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class PredicateSpec:
    name: str
    functional: bool
    domain_kinds: tuple[EntityKind, ...] = ()
    range_kind: Optional[EntityKind] = None
    conflict_group: str = ""
    description: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "functional": self.functional,
            "domain_kinds": [k.value for k in self.domain_kinds],
            "range_kind": self.range_kind.value if self.range_kind else None,
            "conflict_group": self.conflict_group,
            "description": self.description,
        }


@dataclass(frozen=True)
class FactClaim:
    claim_id: str
    subject_id: str
    predicate: str
    object_value: str
    object_entity_id: str = ""
    scope: str = "global"
    is_functional: bool = False
    polarity: int = 1
    conflict_group: str = ""
    valid_from: float = 0.0
    valid_until: Optional[float] = None
    asserted_at: float = 0.0
    retracted_at: Optional[float] = None
    superseded_by: Optional[str] = None
    trust_tier: TrustTier = TrustTier.USER_EXPLICIT
    confidence: float = 0.8
    source_uri: str = ""
    source_chunk_id: str = ""

    @property
    def is_active(self) -> bool:
        return self.valid_until is None and self.retracted_at is None

    def as_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "subject_id": self.subject_id,
            "predicate": self.predicate,
            "object_value": self.object_value,
            "object_entity_id": self.object_entity_id,
            "scope": self.scope,
            "is_functional": self.is_functional,
            "polarity": self.polarity,
            "conflict_group": self.conflict_group,
            "valid_from": self.valid_from,
            "valid_until": self.valid_until,
            "asserted_at": self.asserted_at,
            "retracted_at": self.retracted_at,
            "superseded_by": self.superseded_by,
            "trust_tier": (
                self.trust_tier.value
                if isinstance(self.trust_tier, TrustTier)
                else str(self.trust_tier)
            ),
            "confidence": self.confidence,
            "source_uri": self.source_uri,
            "source_chunk_id": self.source_chunk_id,
            "active": self.is_active,
        }


@dataclass(frozen=True)
class ActionSpec:
    action_id: str
    kind: str
    effect_class: EffectClass
    reversibility: Reversibility
    requires_ledger: bool
    surface_id: str = ""
    preconditions: tuple[str, ...] = ()
    consumes: tuple[str, ...] = ()
    mutates: tuple[str, ...] = ()
    unattended_allowed: bool = False
    ask_plan_admissible: bool = False
    description: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "kind": self.kind,
            "effect_class": (
                self.effect_class.value
                if isinstance(self.effect_class, EffectClass)
                else str(self.effect_class)
            ),
            "reversibility": (
                self.reversibility.value
                if isinstance(self.reversibility, Reversibility)
                else str(self.reversibility)
            ),
            "requires_ledger": self.requires_ledger,
            "surface_id": self.surface_id,
            "preconditions": list(self.preconditions),
            "consumes": list(self.consumes),
            "mutates": list(self.mutates),
            "unattended_allowed": self.unattended_allowed,
            "ask_plan_admissible": self.ask_plan_admissible,
            "description": self.description,
        }


@dataclass(frozen=True)
class ProvenanceEdge:
    edge_id: str
    child_uri: str
    relation: ProvRelation
    parent_uri: str
    run_id: str = ""
    owner_id: str = ""
    consent_scope_id: str = ""
    recorded_at: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "child_uri": self.child_uri,
            "relation": (
                self.relation.value
                if isinstance(self.relation, ProvRelation)
                else str(self.relation)
            ),
            "parent_uri": self.parent_uri,
            "run_id": self.run_id,
            "owner_id": self.owner_id,
            "consent_scope_id": self.consent_scope_id,
            "recorded_at": self.recorded_at,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class WorkspaceEdge:
    edge_id: str
    workspace_root: str
    src_id: str
    relation: str
    dst_id: str
    line: int = 0
    updated_at: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "workspace_root": self.workspace_root,
            "src_id": self.src_id,
            "relation": self.relation,
            "dst_id": self.dst_id,
            "line": self.line,
            "updated_at": self.updated_at,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class SkillContract:
    skill_name: str
    tool: str = ""
    domain_concepts: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()
    produces: tuple[str, ...] = ()
    actions_used: tuple[str, ...] = ()
    requires_state: tuple[str, ...] = ()
    verifiers: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "skill_name": self.skill_name,
            "tool": self.tool,
            "domain_concepts": list(self.domain_concepts),
            "inputs": list(self.inputs),
            "produces": list(self.produces),
            "actions_used": list(self.actions_used),
            "requires_state": list(self.requires_state),
            "verifiers": list(self.verifiers),
        }


@dataclass(frozen=True)
class CompetencyEdge:
    prerequisite_skill_id: str
    relation: str
    dependent_skill_id: str
    weight: float = 1.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "prerequisite_skill_id": self.prerequisite_skill_id,
            "relation": self.relation,
            "dependent_skill_id": self.dependent_skill_id,
            "weight": self.weight,
        }

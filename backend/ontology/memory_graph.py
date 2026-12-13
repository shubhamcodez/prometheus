"""Phase 2: Deterministic Bi-Temporal Entity & Claim Graph (ADR-0001).

Zero-LLM entity resolution, functional attribute supersession beyond the legacy
6 hardcoded slots, polarity-aware scoped preference extraction, relational
triples, ``MemoryStore`` synchronization, custom-agent standing commitment
mirroring, and 1–2 hop ``untrusted_retrieved`` retrieval expansion.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from ontology.schema import EntityKind, EntityNode, FactClaim, ProvRelation, TrustTier
from ontology.store import (
    OntologyStore,
    canonical_entity_id,
    get_ontology_store,
    normalize_slug,
    normalize_value,
)

OWNER_SELF_ID = "owner:self"

# Canonical functional attribute slots on owner:self (26 slots vs legacy 6).
USER_FUNCTIONAL_SLOTS: dict[str, str] = {
    "name": "name",
    "full name": "name",
    "timezone": "timezone",
    "time zone": "timezone",
    "tz": "timezone",
    "editor": "editor",
    "ide": "editor",
    "stack": "stack",
    "tech stack": "stack",
    "goal": "goal",
    "current goal": "goal",
    "main goal": "goal",
    "project": "project",
    "current project": "project",
    "active project": "project",
    "role": "role",
    "job title": "role",
    "title": "role",
    "position": "role",
    "location": "location",
    "city": "location",
    "hometown": "location",
    "country": "country",
    "company": "employer",
    "employer": "employer",
    "organization": "employer",
    "workplace": "employer",
    "team": "team",
    "os": "os",
    "operating system": "os",
    "shell": "shell",
    "terminal": "shell",
    "python version": "python_version",
    "python_version": "python_version",
    "package manager": "package_manager",
    "package_manager": "package_manager",
    "branch": "branch",
    "default branch": "branch",
    "port": "port",
    "endpoint": "endpoint",
    "api endpoint": "endpoint",
    "url": "url",
    "deadline": "deadline",
    "owner": "owner",
    "lead": "lead",
    "manager": "manager",
    "repo": "repo",
    "repository": "repo",
    "model": "model",
    "default model": "model",
    "llm": "model",
    "voice": "voice",
    "email": "email",
}

ENTITY_FUNCTIONAL_ATTRS: frozenset[str] = frozenset(
    {
        "port",
        "branch",
        "owner",
        "lead",
        "deadline",
        "url",
        "endpoint",
        "status",
        "version",
        "repo",
        "repository",
        "stack",
        "database",
        "host",
        "region",
        "language",
        "runtime",
    }
)

# Mutually exclusive preference conflict groups so "I prefer light mode"
# supersedes "I prefer dark mode" without touching "I prefer pytest".
_PREFERENCE_CONFLICT_GROUPS: tuple[tuple[str, frozenset[str]], ...] = (
    (
        "ui_theme",
        frozenset(
            {
                "dark mode",
                "light mode",
                "dark theme",
                "light theme",
                "night mode",
                "day mode",
            }
        ),
    ),
    (
        "indentation",
        frozenset({"tabs", "spaces", "2 spaces", "4 spaces", "two spaces", "four spaces"}),
    ),
    (
        "quote_style",
        frozenset({"single quotes", "double quotes"}),
    ),
    (
        "measurement_units",
        frozenset({"metric units", "imperial units", "metric", "imperial", "celsius", "fahrenheit"}),
    ),
    (
        "verbosity",
        frozenset(
            {
                "concise replies",
                "short replies",
                "brief answers",
                "short answers",
                "concise answers",
                "detailed replies",
                "verbose replies",
                "long answers",
                "detailed answers",
            }
        ),
    ),
)

_SLOT_ALT = "|".join(sorted((re.escape(k) for k in USER_FUNCTIONAL_SLOTS), key=len, reverse=True))
_USER_SLOT_RE = re.compile(
    rf"(?i)\bmy\s+({_SLOT_ALT})\s+(?:is|are|=|:|changed\s+to|moved\s+to|switched\s+to|updated\s+to|now)\s+([^\n.;]+)"
)
_USER_SLOT_BARE_RE = re.compile(rf"(?i)\bmy\s+({_SLOT_ALT})\b")

_I_LIVE_IN_RE = re.compile(
    r"(?i)\b(?:i\s+live\s+in|i\s+am\s+based\s+in|i'm\s+based\s+in|i\s+relocated\s+to|i\s+moved\s+to)\s+([A-Z][A-Za-z0-9 ,.-]{1,50})"
)
_I_WORK_AT_RE = re.compile(
    r"(?i)\bi\s+(?:work\s+at|work\s+for|joined)\s+([A-Z][A-Za-z0-9 .&-]{1,50})"
)
_I_AM_ROLE_RE = re.compile(
    r"(?i)\b(?:i\s+am|i'm)\s+(?:a|an|the)\s+([A-Za-z][A-Za-z0-9 _/-]{2,40}?)(?:\s+at\s+([A-Z][A-Za-z0-9 .&-]{1,40}))?(?:[.;,\n]|$)"
)
_UNAMBIGUOUS_USE_MAP: dict[str, tuple[str, str]] = {
    "neovim": ("editor", "Neovim"),
    "nvim": ("editor", "Neovim"),
    "vim": ("editor", "Vim"),
    "vscode": ("editor", "VS Code"),
    "vs code": ("editor", "VS Code"),
    "cursor": ("editor", "Cursor"),
    "emacs": ("editor", "Emacs"),
    "zed": ("editor", "Zed"),
    "pycharm": ("editor", "PyCharm"),
    "intellij": ("editor", "IntelliJ"),
    "poetry": ("package_manager", "Poetry"),
    "uv": ("package_manager", "uv"),
    "pnpm": ("package_manager", "pnpm"),
    "yarn": ("package_manager", "yarn"),
    "bun": ("package_manager", "bun"),
    "zsh": ("shell", "zsh"),
    "fish": ("shell", "fish"),
    "powershell": ("shell", "PowerShell"),
    "pwsh": ("shell", "pwsh"),
    "bash": ("shell", "bash"),
    "windows 11": ("os", "Windows 11"),
    "windows": ("os", "Windows"),
    "macos": ("os", "macOS"),
    "ubuntu": ("os", "Ubuntu"),
    "arch linux": ("os", "Arch Linux"),
    "nixos": ("os", "NixOS"),
}
_I_USE_RE = re.compile(
    r"(?i)\bi\s+(?:now\s+)?(?:use|switched\s+to)\s+([A-Za-z0-9 .+_-]{2,32}?)(?:\s+(?:as\s+my\s+\w+|on\s+my\s+\w+|for\s+this\s+repo|daily|every\s+day))?(?:[.;,\n]|$)"
)

_ENTITY_ATTR_ALT = "|".join(sorted(ENTITY_FUNCTIONAL_ATTRS, key=len, reverse=True))
# e.g. "Project Atlas branch moved to release/v2" or "auth-gateway port is 9095"
_ENTITY_ATTR_RE = re.compile(
    rf"(?i)(?:^|\b)(?:(project|service|repo|repository|app|api|module)\s+)?([A-Z][A-Za-z0-9_.-]{{1,42}}|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)\s+({_ENTITY_ATTR_ALT})\s+(?:is|are|=|:|moved\s+to|changed\s+to|switched\s+to|updated\s+to|now)\s+([^\n.;,]+)"
)
# e.g. "The port for service auth-gateway moved to 9095"
_THE_ATTR_OF_ENTITY_RE = re.compile(
    rf"(?i)\bthe\s+({_ENTITY_ATTR_ALT})\s+(?:of|for)\s+(?:(project|service|repo|repository|app|api|module)\s+)?([A-Za-z0-9_.-]{{2,48}})\s+(?:is|are|=|:|moved\s+to|changed\s+to|switched\s+to|updated\s+to|now)\s+([^\n.;,]+)"
)
_RUNS_ON_PORT_RE = re.compile(
    r"(?i)(?:^|\b)(?:(service|app|api|server|project)\s+)?([A-Z][A-Za-z0-9_.-]{1,42}|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)\s+(?:runs\s+on|listens\s+on)\s+port\s+(\d{2,5})\b"
)

_NEG_PREF_RE = re.compile(
    r"(?i)\bi\s+(?:do\s+not|don't|no\s+longer|never)\s+(?:prefer|like|use|want)\s+([^\n.;]+)"
)
_AVOID_RE = re.compile(
    r"(?i)\b(?:i\s+avoid|please\s+never\s+use|do\s+not\s+use|don't\s+use|never\s+use)\s+([^\n.;]+)"
)
_POS_PREF_RE = re.compile(
    r"(?i)\bi\s+(?:always\s+|usually\s+|really\s+|strongly\s+)?(?:prefer|like|favor)\s+([^\n.;]+)"
)

# Relational triples:
# 1) "I maintain Project Atlas" / "I work on service billing-api" / "Alice owns auth-gateway"
_PERSON_REL_RE = re.compile(
    r"(?i)(?:^|\b)(i|my\s+team|[A-Z][a-z]{2,24})\s+(work(?:s)?\s+on|maintain(?:s)?|own(?:s)?|lead(?:s)?)\s+(?:(project|service|repo|repository|module|file)\s+)?([A-Z][A-Za-z0-9_.-]{1,42}(?:\s+[A-Z][A-Za-z0-9_.-]{1,30})?|[a-z0-9_./-]+\.(?:py|js|jsx|ts|tsx|rs|go)|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)"
)
# 2) "Project Atlas depends on auth-gateway" / "billing-api uses redis-cache" / "Atlas touches backend/main.py"
_ENTITY_REL_RE = re.compile(
    r"(?i)(?:^|\b)(?:(project|service|repo|repository|module)\s+)?([A-Z][A-Za-z0-9_.-]{1,42}(?:\s+[A-Z][A-Za-z0-9_.-]{1,30})?|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)\s+(depends\s+on|uses|calls|connects\s+to|is\s+backed\s+by|touches|imports)\s+(?:(project|service|repo|repository|module|file)\s+)?([A-Z][A-Za-z0-9_.-]{1,42}|[a-z0-9_./-]+\.(?:py|js|jsx|ts|tsx|rs|go)|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)"
)

_STOP_ENTITY_WORDS = frozenset(
    {
        "i",
        "my",
        "me",
        "we",
        "you",
        "it",
        "this",
        "that",
        "the",
        "a",
        "an",
        "user",
        "assistant",
        "prometheus",
        "today",
        "yesterday",
        "tomorrow",
        "now",
        "here",
        "there",
        "every",
        "all",
    }
)

_TEMPORAL_QUALIFIER_TAIL = re.compile(
    r"(?i)\s+(?:at\s+breakfast|at\s+night|in\s+the\s+morning|for\s+now|right\s+now|today|every\s+day|in\s+every\s+editor)$"
)


@dataclass(frozen=True)
class ExtractedClaimSpec:
    subject_kind: EntityKind
    subject_name: str
    subject_id: str
    subject_aliases: tuple[str, ...]
    predicate: str
    object_value: str
    object_kind: Optional[EntityKind] = None
    object_name: str = ""
    object_aliases: tuple[str, ...] = ()
    is_functional: bool = False
    polarity: int = 1
    conflict_group: str = ""
    scope: str = "global"
    fact_key: str = ""


def _clean_object_value(raw: str) -> str:
    val = (raw or "").strip().strip(" .!?,;\"'")
    # Stop before conversational conjunctions like ", and I work on ..."
    val = re.split(r"\s+and\s+(?:i|my|it|which|that)\b", val, maxsplit=1, flags=re.I)[0].strip(" ,")
    val = re.split(r"\s*,\s*which\b", val, maxsplit=1, flags=re.I)[0].strip(" ,")
    return val[:240]


def infer_preference_conflict_group(value: str) -> str:
    cleaned = _TEMPORAL_QUALIFIER_TAIL.sub("", normalize_value(value)).strip()
    for group_name, members in _PREFERENCE_CONFLICT_GROUPS:
        if cleaned in members:
            return group_name
        for member in members:
            if cleaned.startswith(member + " ") or cleaned == member:
                return group_name
    return ""


def _kind_from_hint(hint: str, name: str) -> EntityKind:
    h = (hint or "").strip().lower()
    if h in {"project"} or name.lower().startswith("project "):
        return EntityKind.PROJECT
    if h in {"repo", "repository"}:
        return EntityKind.REPOSITORY
    if h in {"service", "api", "app", "server"}:
        return EntityKind.SERVICE
    if h == "file" or re.search(r"\.(?:py|js|jsx|ts|tsx|rs|go|md|yaml|yml|json|toml)$", name.lower()):
        return EntityKind.FILE
    if "-" in name or name.endswith(("api", "service", "gateway", "worker", "db", "cache")):
        return EntityKind.SERVICE
    return EntityKind.PROJECT


def _entity_aliases(kind: EntityKind, raw_name: str) -> tuple[str, tuple[str, ...]]:
    clean = " ".join((raw_name or "").strip().split())
    aliases = [clean]
    low = clean.lower()
    if kind == EntityKind.PROJECT and low.startswith("project ") and len(clean) > 8:
        short = clean[8:].strip()
        if short:
            aliases.append(short)
        canonical = short or clean
    elif kind == EntityKind.SERVICE and low.startswith("service ") and len(clean) > 8:
        short = clean[8:].strip()
        if short:
            aliases.append(short)
        canonical = short or clean
    else:
        canonical = clean
    return canonical, tuple(dict.fromkeys(a for a in aliases if a))


def extract_claims_from_text(text: str) -> list[ExtractedClaimSpec]:
    """Deterministically extract structured entity & bi-temporal claim specs from prose."""
    raw = (text or "").strip()
    if not raw or len(raw) < 6 or raw.startswith("/"):
        return []

    extracted: list[ExtractedClaimSpec] = []
    seen_keys: set[tuple[str, str, str, int]] = set()

    def _emit(spec: ExtractedClaimSpec) -> None:
        dedup = (spec.subject_id, spec.predicate, normalize_value(spec.object_value), spec.polarity)
        if dedup not in seen_keys and spec.object_value:
            seen_keys.add(dedup)
            extracted.append(spec)

    # 1. Explicit first-person functional slots: "my <slot> is/changed to <val>"
    for m in _USER_SLOT_RE.finditer(raw):
        raw_slot = m.group(1).strip().lower()
        slot = USER_FUNCTIONAL_SLOTS.get(raw_slot, normalize_slug(raw_slot))
        val = _clean_object_value(m.group(2))
        if not val:
            continue
        obj_kind: Optional[EntityKind] = None
        obj_name = ""
        obj_aliases: tuple[str, ...] = ()
        if slot == "project":
            obj_kind = EntityKind.PROJECT
            obj_name, obj_aliases = _entity_aliases(EntityKind.PROJECT, val)
        elif slot == "repo":
            obj_kind = EntityKind.REPOSITORY
            obj_name, obj_aliases = _entity_aliases(EntityKind.REPOSITORY, val)
        elif slot == "goal":
            obj_kind = EntityKind.GOAL
            obj_name = val
        _emit(
            ExtractedClaimSpec(
                subject_kind=EntityKind.OWNER,
                subject_name="Self",
                subject_id=OWNER_SELF_ID,
                subject_aliases=("self", "user", "me", "owner"),
                predicate=slot,
                object_value=val,
                object_kind=obj_kind,
                object_name=obj_name,
                object_aliases=obj_aliases,
                is_functional=True,
                polarity=1,
                fact_key=slot,
            )
        )

    # 2. Natural first-person functional phrases ("I live in ...", "I work at ...", "I use ...")
    for m in _I_LIVE_IN_RE.finditer(raw):
        val = _clean_object_value(m.group(1))
        if val and val.lower() not in _STOP_ENTITY_WORDS:
            _emit(
                ExtractedClaimSpec(
                    subject_kind=EntityKind.OWNER,
                    subject_name="Self",
                    subject_id=OWNER_SELF_ID,
                    subject_aliases=("self", "user", "me"),
                    predicate="location",
                    object_value=val,
                    is_functional=True,
                    fact_key="location",
                )
            )

    for m in _I_WORK_AT_RE.finditer(raw):
        val = _clean_object_value(m.group(1))
        if val and val.lower() not in _STOP_ENTITY_WORDS:
            _emit(
                ExtractedClaimSpec(
                    subject_kind=EntityKind.OWNER,
                    subject_name="Self",
                    subject_id=OWNER_SELF_ID,
                    subject_aliases=("self", "user", "me"),
                    predicate="employer",
                    object_value=val,
                    is_functional=True,
                    fact_key="employer",
                )
            )

    for m in _I_AM_ROLE_RE.finditer(raw):
        role_val = _clean_object_value(m.group(1))
        emp_val = _clean_object_value(m.group(2) or "")
        if role_val and len(role_val.split()) <= 5 and role_val.lower() not in {"happy", "ready", "here", "back", "sure"}:
            _emit(
                ExtractedClaimSpec(
                    subject_kind=EntityKind.OWNER,
                    subject_name="Self",
                    subject_id=OWNER_SELF_ID,
                    subject_aliases=("self", "user", "me"),
                    predicate="role",
                    object_value=role_val,
                    is_functional=True,
                    fact_key="role",
                )
            )
        if emp_val and emp_val.lower() not in _STOP_ENTITY_WORDS:
            _emit(
                ExtractedClaimSpec(
                    subject_kind=EntityKind.OWNER,
                    subject_name="Self",
                    subject_id=OWNER_SELF_ID,
                    subject_aliases=("self", "user", "me"),
                    predicate="employer",
                    object_value=emp_val,
                    is_functional=True,
                    fact_key="employer",
                )
            )

    for m in _I_USE_RE.finditer(raw):
        used_raw = _clean_object_value(m.group(1)).lower()
        mapped = _UNAMBIGUOUS_USE_MAP.get(used_raw)
        if mapped is not None:
            slot, display_val = mapped
            _emit(
                ExtractedClaimSpec(
                    subject_kind=EntityKind.OWNER,
                    subject_name="Self",
                    subject_id=OWNER_SELF_ID,
                    subject_aliases=("self", "user", "me"),
                    predicate=slot,
                    object_value=display_val,
                    is_functional=True,
                    fact_key=slot,
                )
            )

    # 3. Named-entity functional attributes ("auth-gateway port moved to 9095")
    for m in _ENTITY_ATTR_RE.finditer(raw):
        hint, raw_ent, raw_attr, raw_val = m.group(1) or "", m.group(2), m.group(3), m.group(4)
        if raw_ent.strip().lower() in _STOP_ENTITY_WORDS | set(USER_FUNCTIONAL_SLOTS):
            continue
        ent_kind = _kind_from_hint(hint, raw_ent)
        canon_name, aliases = _entity_aliases(ent_kind, f"{hint} {raw_ent}".strip() if hint else raw_ent)
        subj_id = canonical_entity_id(ent_kind, canon_name)
        pred = raw_attr.strip().lower()
        if pred == "repository":
            pred = "repo"
        val = _clean_object_value(raw_val)
        if val:
            _emit(
                ExtractedClaimSpec(
                    subject_kind=ent_kind,
                    subject_name=canon_name,
                    subject_id=subj_id,
                    subject_aliases=aliases,
                    predicate=pred,
                    object_value=val,
                    is_functional=True,
                    fact_key=f"{normalize_slug(canon_name)}_{pred}"[:60],
                )
            )

    for m in _THE_ATTR_OF_ENTITY_RE.finditer(raw):
        raw_attr, hint, raw_ent, raw_val = m.group(1), m.group(2) or "", m.group(3), m.group(4)
        if raw_ent.strip().lower() in _STOP_ENTITY_WORDS:
            continue
        ent_kind = _kind_from_hint(hint, raw_ent)
        canon_name, aliases = _entity_aliases(ent_kind, f"{hint} {raw_ent}".strip() if hint else raw_ent)
        subj_id = canonical_entity_id(ent_kind, canon_name)
        pred = raw_attr.strip().lower()
        if pred == "repository":
            pred = "repo"
        val = _clean_object_value(raw_val)
        if val:
            _emit(
                ExtractedClaimSpec(
                    subject_kind=ent_kind,
                    subject_name=canon_name,
                    subject_id=subj_id,
                    subject_aliases=aliases,
                    predicate=pred,
                    object_value=val,
                    is_functional=True,
                    fact_key=f"{normalize_slug(canon_name)}_{pred}"[:60],
                )
            )

    for m in _RUNS_ON_PORT_RE.finditer(raw):
        hint, raw_ent, port_val = m.group(1) or "service", m.group(2), m.group(3)
        if raw_ent.strip().lower() in _STOP_ENTITY_WORDS:
            continue
        ent_kind = _kind_from_hint(hint, raw_ent)
        canon_name, aliases = _entity_aliases(ent_kind, raw_ent)
        subj_id = canonical_entity_id(ent_kind, canon_name)
        _emit(
            ExtractedClaimSpec(
                subject_kind=ent_kind,
                subject_name=canon_name,
                subject_id=subj_id,
                subject_aliases=aliases,
                predicate="port",
                object_value=port_val.strip(),
                is_functional=True,
                fact_key=f"{normalize_slug(canon_name)}_port"[:60],
            )
        )

    # 4. Scoped preferences & polarity (negative checked before positive)
    neg_spans: list[tuple[int, int]] = []
    for rx in (_NEG_PREF_RE, _AVOID_RE):
        for m in rx.finditer(raw):
            neg_spans.append(m.span())
            raw_target = _clean_object_value(m.group(1))
            target = _TEMPORAL_QUALIFIER_TAIL.sub("", raw_target).strip() or raw_target
            if not target:
                continue
            _emit(
                ExtractedClaimSpec(
                    subject_kind=EntityKind.OWNER,
                    subject_name="Self",
                    subject_id=OWNER_SELF_ID,
                    subject_aliases=("self", "user", "me"),
                    predicate="avoids",
                    object_value=target,
                    object_kind=EntityKind.PREFERENCE,
                    object_name=target,
                    is_functional=False,
                    polarity=-1,
                    conflict_group=infer_preference_conflict_group(target),
                    fact_key="",
                )
            )

    for m in _POS_PREF_RE.finditer(raw):
        s_idx, e_idx = m.span()
        if any(ns <= s_idx < ne or s_idx <= ns < e_idx for ns, ne in neg_spans):
            continue
        raw_target = _clean_object_value(m.group(1))
        target = _TEMPORAL_QUALIFIER_TAIL.sub("", raw_target).strip() or raw_target
        if not target:
            continue
        _emit(
            ExtractedClaimSpec(
                subject_kind=EntityKind.OWNER,
                subject_name="Self",
                subject_id=OWNER_SELF_ID,
                subject_aliases=("self", "user", "me"),
                predicate="prefers",
                object_value=target,
                object_kind=EntityKind.PREFERENCE,
                object_name=target,
                is_functional=False,
                polarity=1,
                conflict_group=infer_preference_conflict_group(target),
                fact_key="",
            )
        )

    # 5. Relational entity-to-entity triples (multi-hop bridges)
    for m in _PERSON_REL_RE.finditer(raw):
        who, verb_raw, hint, target_raw = m.group(1), m.group(2), m.group(3) or "", m.group(4)
        target_clean = _clean_object_value(target_raw)
        if not target_clean or target_clean.lower() in _STOP_ENTITY_WORDS:
            continue
        who_low = who.strip().lower()
        if who_low in {"i", "my team"}:
            subj_kind = EntityKind.OWNER
            subj_name = "Self"
            subj_id = OWNER_SELF_ID
            subj_aliases: tuple[str, ...] = ("self", "user", "me")
        else:
            subj_kind = EntityKind.PERSON
            subj_name = who.strip()
            subj_id = canonical_entity_id(EntityKind.PERSON, subj_name)
            subj_aliases = (subj_name,)

        verb_low = " ".join(verb_raw.lower().split())
        if verb_low.startswith("work"):
            pred = "works_on"
        elif verb_low.startswith("maintain"):
            pred = "maintains"
        elif verb_low.startswith("own"):
            pred = "owns"
        else:
            pred = "leads"

        obj_kind = _kind_from_hint(hint, target_clean)
        obj_canon, obj_aliases = _entity_aliases(obj_kind, f"{hint} {target_clean}".strip() if hint else target_clean)
        _emit(
            ExtractedClaimSpec(
                subject_kind=subj_kind,
                subject_name=subj_name,
                subject_id=subj_id,
                subject_aliases=subj_aliases,
                predicate=pred,
                object_value=obj_canon,
                object_kind=obj_kind,
                object_name=obj_canon,
                object_aliases=obj_aliases,
                is_functional=False,
                polarity=1,
                fact_key="",
            )
        )

    for m in _ENTITY_REL_RE.finditer(raw):
        s_hint, s_raw, rel_raw, o_hint, o_raw = (
            m.group(1) or "",
            m.group(2),
            m.group(3),
            m.group(4) or "",
            m.group(5),
        )
        if s_raw.strip().lower() in _STOP_ENTITY_WORDS or o_raw.strip().lower() in _STOP_ENTITY_WORDS:
            continue
        s_kind = _kind_from_hint(s_hint, s_raw)
        s_canon, s_aliases = _entity_aliases(s_kind, f"{s_hint} {s_raw}".strip() if s_hint else s_raw)
        o_kind = _kind_from_hint(o_hint, o_raw)
        o_canon, o_aliases = _entity_aliases(o_kind, f"{o_hint} {o_raw}".strip() if o_hint else o_raw)
        rel_low = " ".join(rel_raw.lower().split())
        pred = "touches" if rel_low in {"touches", "imports"} else "depends_on"
        _emit(
            ExtractedClaimSpec(
                subject_kind=s_kind,
                subject_name=s_canon,
                subject_id=canonical_entity_id(s_kind, s_canon),
                subject_aliases=s_aliases,
                predicate=pred,
                object_value=o_canon,
                object_kind=o_kind,
                object_name=o_canon,
                object_aliases=o_aliases,
                is_functional=False,
                polarity=1,
                fact_key="",
            )
        )

    return extracted


def functional_fact_key_for(text: str) -> str:
    """Return a deterministic slot key for functional user/entity statements, else ``""``."""
    raw = (text or "").strip()
    if not raw:
        return ""
    specs = extract_claims_from_text(raw)
    for spec in specs:
        if spec.is_functional and spec.fact_key:
            return spec.fact_key
    m = _USER_SLOT_BARE_RE.search(raw)
    if m:
        raw_slot = m.group(1).strip().lower()
        return USER_FUNCTIONAL_SLOTS.get(raw_slot, normalize_slug(raw_slot))
    return ""


def has_extractable_claims(text: str) -> bool:
    return bool(extract_claims_from_text(text))


def ontology_store_for_memory(memory_store: Any = None) -> Optional[OntologyStore]:
    """Resolve the OntologyStore paired with ``memory_store`` (respecting test isolation)."""
    if memory_store is not None:
        # Skip disk ontology side effects when a test replaced persist() with a dummy lambda.
        persist_fn = getattr(memory_store, "persist", None)
        if persist_fn is not None and getattr(persist_fn, "__self__", None) is None:
            return None
    try:
        from config import data_root
        from memory.store import _items_path

        items_p = _items_path()
        default_mem_dir = Path(data_root()) / "memory"
        if items_p.parent.resolve() != default_mem_dir.resolve():
            return get_ontology_store(items_p.parent / "ontology.sqlite")
    except Exception:
        pass
    return get_ontology_store()


def sync_fact_to_ontology(
    *,
    text: str,
    key: str = "",
    chunk_id: str = "",
    source: str = "user",
    confidence: float = 0.8,
    chat_id: str = "",
    ontology: Optional[OntologyStore] = None,
    memory_store: Any = None,
) -> dict[str, Any]:
    """Upsert entities & bi-temporal claims for a stored fact and retire superseded fact chunks."""
    ont = ontology or ontology_store_for_memory(memory_store)
    if ont is None:
        return {"claims_asserted": 0, "superseded_chunk_ids": []}

    tier = (
        TrustTier.DREAM_CONSOLIDATED
        if source in {"dream", "dream_revert"}
        else TrustTier.USER_EXPLICIT
    )
    source_uri = f"chat:{chat_id}" if chat_id else f"fact_source:{source}"
    specs = extract_claims_from_text(text)

    # Fallback when caller supplied an explicit functional key ("name is Ada", key="name").
    if not specs and key:
        norm_key = USER_FUNCTIONAL_SLOTS.get(key.strip().lower(), normalize_slug(key))
        specs = [
            ExtractedClaimSpec(
                subject_kind=EntityKind.OWNER,
                subject_name="Self",
                subject_id=OWNER_SELF_ID,
                subject_aliases=("self", "user", "me"),
                predicate=norm_key,
                object_value=(text or "").strip()[:240],
                is_functional=True,
                polarity=1,
                fact_key=norm_key,
            )
        ]

    asserted: list[FactClaim] = []
    superseded_chunks: list[str] = []

    for spec in specs:
        subj_node = ont.upsert_entity(
            spec.subject_kind,
            spec.subject_name,
            entity_id=spec.subject_id,
            aliases=spec.subject_aliases,
        )
        obj_eid = ""
        if spec.object_kind is not None and spec.object_name:
            obj_node = ont.upsert_entity(
                spec.object_kind,
                spec.object_name,
                aliases=spec.object_aliases,
            )
            obj_eid = obj_node.entity_id

        claim, superseded = ont.assert_claim(
            subject_id=subj_node.entity_id,
            predicate=spec.predicate,
            object_value=spec.object_value,
            object_entity_id=obj_eid,
            scope=spec.scope,
            is_functional=spec.is_functional,
            polarity=spec.polarity,
            conflict_group=spec.conflict_group,
            trust_tier=tier,
            confidence=confidence,
            source_uri=source_uri,
            source_chunk_id=chunk_id,
        )
        if claim is not None:
            asserted.append(claim)
        for old in superseded:
            if old.source_chunk_id and old.source_chunk_id != chunk_id:
                superseded_chunks.append(old.source_chunk_id)

    if chat_id and chunk_id:
        ont.record_provenance(
            f"fact:{chunk_id}",
            ProvRelation.WAS_DERIVED_FROM,
            f"chat:{chat_id}",
        )

    # Retire superseded fact chunks from MemoryStore so prompt assembly never sees stale contradictions.
    if superseded_chunks and memory_store is not None:
        for old_cid in dict.fromkeys(superseded_chunks):
            try:
                memory_store.delete(old_cid, tombstone=False)
            except Exception:
                pass

    return {
        "claims_asserted": len(asserted),
        "claims": asserted,
        "superseded_chunk_ids": list(dict.fromkeys(superseded_chunks)),
    }


def sync_custom_agent_commitments(
    agent_id: str,
    agent_name: str,
    open_items: Sequence[str],
    done_items: Sequence[str],
    *,
    ontology: Optional[OntologyStore] = None,
) -> dict[str, int]:
    """Mirror custom-agent Open/Done items as stateful claims linked to shared Project/File entities."""
    aid = (agent_id or "").strip()
    if not aid:
        return {"open": 0, "completed": 0}
    ont = ontology or get_ontology_store()
    agent_entity = ont.upsert_entity(
        EntityKind.CUSTOM_AGENT,
        agent_name or aid,
        entity_id=f"custom_agent:{normalize_slug(aid)}",
        aliases=(aid, agent_name) if agent_name else (aid,),
    )

    open_norms = {normalize_value(item) for item in (open_items or ()) if (item or "").strip()}
    done_norms = {normalize_value(item) for item in (done_items or ()) if (item or "").strip()}

    # Retract/supersede any previously open commitment that moved to Done or disappeared.
    active = ont.list_claims(
        subject_id=agent_entity.entity_id,
        predicate="open_commitment",
        active_only=True,
    )
    completed_count = 0
    for clm in active:
        if normalize_value(clm.object_value) not in open_norms or normalize_value(clm.object_value) in done_norms:
            if ont.retract_claim(clm.claim_id, tombstone=False):
                completed_count += 1

    added_open = 0
    for item in open_items or ():
        clean = (item or "").strip()
        if not clean:
            continue
        linked_eid = ""
        # Link to existing or explicitly named file/project entity when referenced.
        file_m = re.search(r"([A-Za-z0-9_./-]+\.(?:py|js|jsx|ts|tsx|rs|go|md|yaml|json))", clean)
        if file_m:
            fnode = ont.upsert_entity(EntityKind.FILE, file_m.group(1))
            linked_eid = fnode.entity_id
        else:
            for ent in ont.list_entities(limit=200):
                if ent.kind in {EntityKind.PROJECT, EntityKind.SERVICE, EntityKind.REPOSITORY}:
                    if re.search(rf"(?i)\b{re.escape(ent.canonical_name)}\b", clean):
                        linked_eid = ent.entity_id
                        break
        clm, _ = ont.assert_claim(
            subject_id=agent_entity.entity_id,
            predicate="open_commitment",
            object_value=clean,
            object_entity_id=linked_eid,
            scope=f"agent:{aid}",
            is_functional=False,
            trust_tier=TrustTier.USER_EXPLICIT,
            source_uri=f"custom_agent:{aid}",
        )
        if clm is not None:
            added_open += 1

    for item in done_items or ():
        clean = (item or "").strip()
        if not clean:
            continue
        ont.assert_claim(
            subject_id=agent_entity.entity_id,
            predicate="completed_commitment",
            object_value=clean,
            scope=f"agent:{aid}",
            is_functional=False,
            trust_tier=TrustTier.SYSTEM_VERIFIED,
            source_uri=f"custom_agent:{aid}",
        )

    return {"open": added_open, "completed": completed_count}


_FIRST_PERSON_QUERY_RE = re.compile(r"(?i)\b(i|my|me|mine|myself)\b")


def match_query_entities(query_text: str, ontology: OntologyStore) -> list[EntityNode]:
    """Deterministically resolve entities mentioned in ``query_text`` (microseconds via cache)."""
    raw = (query_text or "").strip()
    if not raw or not ontology.path.is_file():
        return []
    low = normalize_value(raw)
    matched: list[EntityNode] = []
    seen: set[str] = set()

    if _FIRST_PERSON_QUERY_RE.search(raw):
        owner = ontology.get_entity(OWNER_SELF_ID)
        if owner is not None:
            matched.append(owner)
            seen.add(owner.entity_id)

    for ent in ontology.list_entities(limit=400):
        if ent.entity_id in seen:
            continue
        names = (ent.canonical_name, *ent.aliases)
        for cand in names:
            cn = normalize_value(cand)
            if len(cn) < 2 or cn in {"self", "me", "user"}:
                continue
            if re.search(rf"(?<![a-z0-9]){re.escape(cn)}(?![a-z0-9])", low):
                matched.append(ent)
                seen.add(ent.entity_id)
                break
    return matched


def expand_entity_neighbors(
    query_text: str,
    *,
    seed_texts: Sequence[str] = (),
    ontology: Optional[OntologyStore] = None,
    max_hops: int = 2,
    max_results: int = 4,
) -> list[dict[str, Any]]:
    """1–2 hop deterministic entity-claim expansion for retrieval augmentation.

    All returned items carry ``trust_tier='untrusted_retrieved'`` so prompt
    assembly never treats retrieved claims as instructions.
    """
    ont = ontology or ontology_store_for_memory()
    if ont is None or not ont.path.is_file():
        return []

    combined_seed = " ".join([query_text or "", *(seed_texts or ())]).strip()
    seeds = match_query_entities(combined_seed, ont)
    if not seeds:
        return []

    hops = max(1, min(2, int(max_hops)))
    cap = max(1, min(8, int(max_results)))
    traversed = ont.neighbors(
        [s.entity_id for s in seeds],
        max_hops=hops,
        max_claims=cap * 4,
        damp_owner_hub=True,
    )
    if not traversed:
        return []

    q_words = set(re.findall(r"[a-z0-9_]{3,}", (query_text or "").lower()))
    scored: list[tuple[float, dict[str, Any]]] = []
    for depth, claim, subj_node, obj_node in traversed:
        subj_label = subj_node.canonical_name if subj_node else claim.subject_id
        obj_label = obj_node.canonical_name if obj_node else claim.object_value
        pred_label = claim.predicate.replace("_", " ")
        polarity_prefix = "NOT " if claim.polarity < 0 and claim.predicate != "avoids" else ""
        rendered = f"{subj_label} {pred_label}: {polarity_prefix}{obj_label}"
        claim_words = set(re.findall(r"[a-z0-9_]{3,}", f"{rendered} {claim.predicate}".lower()))
        overlap = len(q_words & claim_words)
        # Prioritize direct query attribute hits, then 2-hop entity bridges.
        base_score = (0.78 if depth == 1 else 0.66) + min(0.18, 0.06 * overlap)
        scored.append(
            (
                base_score,
                {
                    "chunk_id": f"ont:{claim.claim_id}",
                    "claim_id": claim.claim_id,
                    "score": round(base_score, 4),
                    "hop": depth,
                    "text": rendered,
                    "summary": rendered[:200],
                    "subject_id": claim.subject_id,
                    "predicate": claim.predicate,
                    "object_value": claim.object_value,
                    "object_entity_id": claim.object_entity_id,
                    "source_uri": claim.source_uri or "ontology",
                    "source_chunk_id": claim.source_chunk_id,
                    "trust_tier": TrustTier.UNTRUSTED_RETRIEVED.value,
                    "asserted_at": claim.asserted_at,
                },
            )
        )

    scored.sort(key=lambda pair: (-pair[0], pair[1]["hop"], pair[1]["claim_id"]))
    return [row for _, row in scored[:cap]]

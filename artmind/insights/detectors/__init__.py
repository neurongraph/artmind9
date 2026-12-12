"""Detector framework (spec 2026-10-17 §5 steps 2-4).

A detector is a name, a kind (corpus | health), a `plan(ctx)` that returns
targets or a Skip with the reason, and a `run(ctx, target)` that returns
findings. Detectors read the RunContext only and never touch the driver.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from artmind.insights.config import InsightsConfig
from artmind.insights.model import Finding
from artmind.insights.profile import EntityRow, Profile


@dataclass(frozen=True)
class Skip:
    """carry=True: could not run now, keep the last findings. carry=False: nothing there now, drop them."""

    reason: str
    carry: bool = True


@dataclass
class RunContext:
    domain: str
    schema: dict
    config: InsightsConfig
    profile: Profile
    entities: list[EntityRow]
    anchors: set[str]
    as_of: str | None
    memo: dict = field(default_factory=dict)
    entity_props: dict = field(default_factory=dict)       # (cls, prop) -> {_id: value}
    anchor_relations: list = field(default_factory=list)   # {"rel","_id","name","cls","type","days"}
    anchor_occasions: list = field(default_factory=list)   # {"_id","name","cls","type","date"}: transition-family occasions

    def scored_periods(self) -> list[str]:
        return [p for p, n in sorted(self.profile.docs_per_period.items()) if n >= self.config.min_period_docs]

    def temporal(self) -> bool:
        return self.profile.latest_doc is not None and self.profile.default_time_share < 0.5

    def classes_of_kind(self, kind: str) -> list[str]:
        return [name for name, cp in sorted(self.profile.classes.items()) if cp.effective_kind == kind]

    def identity(self, cls: str) -> str:
        """The class's declared identity (`schema_validate.class_identity`, spec 2026-11-15 §5.3)."""
        from artmind.schema_validate import class_identity

        return class_identity(self.schema or {}, cls)

    def members(self, cls: str, floor: int | None = None) -> list[EntityRow]:
        floor = self.config.min_evidence_days if floor is None else floor
        return [e for e in self.entities if e.cls == cls and e._id not in self.anchors and len(e.days) >= floor]


@dataclass(frozen=True)
class Detector:
    name: str
    kind: str
    plan: Callable[[RunContext], "list[str] | Skip"]
    run: Callable[[RunContext, str], list[Finding]]


def subject(e: EntityRow) -> dict:
    return {"_id": e._id, "name": e.name, "class": e.cls}


def registry() -> list[Detector]:
    """Every detector in run order. Readers follow what they read: brokers after communities;
    transitions after communities (circle shifts); split_signal after salience, lift and same-as."""
    from artmind.insights.detectors import (
        brokers, communities, dormancy, health, lift, open_loops, salience, same_as, split, transitions,
    )

    return [
        salience.SALIENCE_TREND, salience.TYPE_TREND, dormancy.DORMANCY,
        communities.COMMUNITIES, brokers.BROKERS,
        lift.OUTCOME_LIFT, transitions.TRANSITIONS, open_loops.OPEN_LOOPS,
        same_as.SAME_AS_CANDIDATES, split.SPLIT_SIGNAL,
        health.KIND_MISMATCH, health.VOCABULARY_SPRAWL, health.RELATIONSHIP_USAGE, health.OPEN_CONFLICTS,
        health.ATTRIBUTION_SUSPECTS, health.FRAGMENTS,
    ]

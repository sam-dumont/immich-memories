"""Who may see a picture: the audience verdict per candidate, banked by its evidence key.

The evidence is what ingest banked about each picture (its caption, its heads and its flags);
no model looks at a picture here. The carrier rules run again on the candidate's line, so a
refused picture's moment offers its other pictures through the same replacement path as any
refusal.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from immich_memories.analysis.audience import shareability as _share
from immich_memories.analysis.audience.exposure_chains import ChainHold
from immich_memories.analysis.facts.carrier_eligibility import excluded_carrier_sources
from immich_memories.analysis.facts.clip_frames import unusable_video
from immich_memories.db import Store
from immich_memories.security import write_secret_file
from immich_memories.store import audience_bank

CARRIER_RULE_SOURCE = "carrier-rule-on-observations"

# Holds that say nothing was looked at, not that something was seen. Kept, they would hold a
# picture forever for want of a reader the install may add later.
_NOTHING_SEEN = frozenset(
    {"unavailable_evidence", "unread_private_activity", "no_content_evidence"}
)


class AudienceBank:
    """The library's audience answers and holds, kept across cuts, scopes and audiences.

    An answer is named by who gave it (the check and the replying model) and by its evidence
    key, which already carries the prompt version, so an answer from another reader or an
    older prompt is never served as this one's. Only answers a model was asked for are kept:
    the rule checks cost nothing to run again.

    A hold is kept per picture and split by what cast it. One cast by a detector head or a rule
    is permanent: nothing later lifts it, including a body-observation hold an older bank
    carries from before pictures stopped being read at film time. One cast by a model reading
    text (a private activity) is stamped with the audience prompt and check policy it was
    given under. Under that same prompt a later read never lifts it either; once the prompt
    changes it is not applied, the picture is asked again, and the new answer replaces it.

    The bank lives in `store`; without one it lasts as long as this object.
    """

    def __init__(self, store: Store | None, *, answerer: str) -> None:
        self._store = store
        self._answerer = answerer
        self._answers = {} if store is None else audience_bank.load_answers(store, answerer)
        self._holds = {} if store is None else audience_bank.load_holds(store)
        # Refusals cast since the last flush, per picture, in the order they were cast.
        self._pending: dict[str, list[dict[str, Any]]] = {}
        self._at_flush: list[Callable[[], None]] = []

    def at_flush(self, write: Callable[[], None]) -> None:
        """Run ``write`` whenever this bank is flushed, even with no refusal waiting."""
        self._at_flush.append(write)

    def answer(self, key: str) -> dict[str, Any] | None:
        banked = self._answers.get(key)
        return banked if isinstance(banked, dict) and "verdict" in banked else None

    def keep(self, key: str, record: dict[str, Any]) -> None:
        if record.get("parsed") is not True:
            return
        self._answers[key] = record
        if self._store is not None:
            audience_bank.keep_answer(self._store, self._answerer, key, record)

    def refusals(self, audience: str) -> frozenset[str]:
        """`library_refusals` over the holds this bank already read, not a second read of them."""
        return _refusals_among(self._holds, audience)

    def held(self, asset_id: str) -> dict[str, Any] | None:
        return standing_hold(self._holds.get(asset_id))

    def hold(self, asset_id: str, record: dict[str, Any]) -> None:
        """Keep a refusal that something seen caused, in its source's slot; stricter wins.

        It stands in this bank at once. It reaches the store with the batch it is part of: at
        `flush`, or when `HOLD_BATCH` pictures wait. A refusal that changes nothing this bank
        can see is not written at all.
        """
        merged = _merged_hold(dict(self._holds.get(asset_id) or {}), record)
        if merged is None:
            return
        self._holds[asset_id] = merged
        if self._store is not None:
            self._pending.setdefault(asset_id, []).append(record)
            if len(self._pending) >= HOLD_BATCH:
                self.flush()

    def flush(self) -> None:
        """Merge every waiting refusal with the store's holds, in one transaction.

        Another cut may have tightened a picture since this bank read it, so each is merged
        again with the store's copy, and what stands after is what this bank keeps.
        """
        for write in self._at_flush:
            write()
        if self._store is None or not self._pending:
            return
        pending, self._pending = self._pending, {}
        self._holds |= audience_bank.change_holds(
            self._store,
            {
                asset_id: partial(_merged_all, records=records)
                for asset_id, records in pending.items()
            },
        )


class BankWithoutHolds(AudienceBank):
    """A bank to ask about pictures the film doesn't need: it reads every answer and hold, and
    keeps the answers a model gave, but no refusal, so asking changes no later film."""

    def __init__(self, bank: AudienceBank) -> None:
        super().__init__(None, answerer="")
        self._bank = bank

    def answer(self, key: str) -> dict[str, Any] | None:
        return self._bank.answer(key)

    def keep(self, key: str, record: dict[str, Any]) -> None:
        self._bank.keep(key, record)

    def refusals(self, audience: str) -> frozenset[str]:
        return self._bank.refusals(audience)

    def held(self, asset_id: str) -> dict[str, Any] | None:
        return self._bank.held(asset_id)

    def hold(self, asset_id: str, record: dict[str, Any]) -> None:
        """Nothing is held: the refusal counts for this one question."""


# Pictures whose refusals wait for one write; a crash costs at most this many.
HOLD_BATCH = 500


def _merged_all(slots: dict[str, Any], *, records: list[dict[str, Any]]) -> dict[str, Any] | None:
    changed = False
    for record in records:
        merged = _merged_hold(slots, record)
        if merged is not None:
            slots, changed = merged, True
    return slots if changed else None


def _merged_hold(slots: dict[str, Any], record: dict[str, Any]) -> dict[str, Any] | None:
    """The picture's slots with this refusal kept, or None when they stay as they are."""
    changed = _stale(slots.get("text")) and _answers_current_prompt(record)
    if changed:
        del slots["text"]
    if _keepable(record):
        kind = "text" if record.get("finding") == _TEXT_FINDING else "permanent"
        existing = (
            _current_text(slots)
            if kind == "text"
            else standing_hold({"permanent": slots.get("permanent")})
        )
        if existing is None or (
            _share.tighten(existing["verdict"], record["verdict"]) != existing["verdict"]
        ):
            slots[kind] = {
                "verdict": record["verdict"],
                "finding": record.get("finding"),
                "policy": record.get("policy") or record.get("source"),
            } | ({"text_version": _text_version()} if kind == "text" else {})
            changed = True
    return slots if changed else None


_TEXT_FINDING = "private_activity"


def _text_version() -> str:
    return f"{_share.AUDIENCE_PROMPT_VERSION}|{_share.AUDIENCE_CHECK_POLICY_VERSION}"


def _stale(hold: Any) -> bool:
    return isinstance(hold, dict) and hold.get("text_version", _text_version()) != _text_version()


def _current_text(slots: dict[str, Any]) -> dict[str, Any] | None:
    text = slots.get("text")
    return text if isinstance(text, dict) and "verdict" in text and not _stale(text) else None


def _answers_current_prompt(record: dict[str, Any]) -> bool:
    return (
        record.get("parsed") is True
        and record.get("activity") is not None
        and record.get("policy") == _share.AUDIENCE_PROMPT_VERSION
    )


def _keepable(record: dict[str, Any]) -> bool:
    return (
        record.get("verdict") != "share"
        and record.get("parsed", True) is True
        and record.get("finding") not in _NOTHING_SEEN
    )


def standing_hold(slots: Any) -> dict[str, Any] | None:
    """The hold a picture's banked slots still impose: every permanent one, and a text one
    only while the audience prompt and check policy it was cast under are the current ones."""
    if not isinstance(slots, dict):
        return None
    permanent = slots.get("permanent")
    holds = [
        hold
        for hold in (permanent if isinstance(permanent, dict) else None, _current_text(slots))
        if hold is not None and "verdict" in hold
    ]
    return max(holds, key=lambda hold: _share.VERDICTS.index(hold["verdict"]), default=None)


def library_refusals(store: Store, audience: str) -> frozenset[str]:
    """Every picture the library's audience bank still holds back from this audience."""
    return _refusals_among(audience_bank.load_holds(store), audience)


def _refusals_among(holds: Mapping[str, Any], audience: str) -> frozenset[str]:
    return frozenset(
        asset_id
        for asset_id, slots in holds.items()
        if (hold := standing_hold(slots)) is not None
        and not _share.allowed(str(hold["verdict"]), audience)
    )


class AudienceGate:
    """One audience decision per distinct evidence key, kept for the run and written for audit."""

    def __init__(
        self,
        judge,
        *,
        audience: str,
        annotations,
        flag_rows,
        lines,
        bank_path: Path,
        library: AudienceBank,
        check_audience=_share.check_audience,
        chains: Mapping[str, ChainHold] | None = None,
        companion_heads: Mapping[str, Mapping[str, str]] | None = None,
        activity_reader: Callable[[Mapping[str, tuple[Sequence[str], bool]]], dict[str, str]]
        | None = None,
        prepare_candidates: Callable[[Sequence[Mapping[str, Any]]], None] | None = None,
        ocr_text_of: Callable[[str, bool], str | None] | None = None,
        protected: Collection[str] = (),
        starred: Collection[str] = (),
    ) -> None:
        self._prepare_candidates = prepare_candidates
        self._judge = judge
        self._activity_reader = activity_reader
        self.audience = audience
        self._check_audience = check_audience
        self._annotations = annotations
        self._flag_rows = flag_rows
        self._lines = lines
        self._ocr_text_of = ocr_text_of
        self._protected = protected
        self._starred = starred
        self._chains = chains if chains is not None else {}
        self._companion_heads = companion_heads if companion_heads is not None else {}
        self._bank_path = bank_path
        self._library = library
        self.bank: dict[str, dict[str, Any]] = {}
        self.verdicts: dict[str, dict[str, Any]] = {}
        self.rejected_members: set[str] = set()
        self.requests = 0
        # Activity answers a batch already paid for, by evidence key, until `check` reads them.
        self._answered: dict[str, str] = {}
        self._unwritten = False
        library.at_flush(self.write_bank)

    def check(self, evidence) -> tuple[str, dict[str, Any]]:
        """The banked decision for this evidence, asking the judge only for a new key."""
        key = _share.audience_check_key(evidence)
        if key not in self.bank:
            banked = self._library.answer(key)
            if banked is not None:
                # An answer banked before a floor existed must not reach past it.
                banked = _share.floors_under(evidence, banked)
            answered = self._answered.pop(key, None)
            if banked is not None:
                answered = None
            first_call = len(self._judge.calls)
            self.bank[key] = (
                banked
                if banked is not None
                else self._check_audience(
                    self._judge,
                    evidence,
                    f"shareability-{len(self.bank) + 1:02d}",
                    **({} if answered is None else {"activity_answer": answered}),
                )
            )
            asked = len(self._judge.calls) - first_call
            self.requests += asked
            if asked or answered is not None:
                self._library.keep(key, self.bank[key])
            self._unwritten = True
        return key, self.bank[key]

    def write_bank(self) -> None:
        """Write the audit copy of the answers once, rather than again for every new key."""
        if self._unwritten:
            write_secret_file(self._bank_path, json.dumps(self.bank, indent=1))
            self._unwritten = False

    def keep_hold(self, asset_id: str, record: dict[str, Any]) -> None:
        """Bank a refusal of this picture so no later cut, scope or prompt version lifts it."""
        self._library.hold(asset_id, record)

    def verdict_of(self, u) -> str:
        observed_reason, evidence = self._evidence(u)
        if observed_reason:
            member, reason = observed_reason
            self._refuse(member, reason, persist=True)
            return self._refuse(u["asset_id"], reason, persist=False)
        if unusable_video(u, self._lines.get(u["asset_id"], "")):
            # A fresh quality check is eligibility for this cut, never a permanent privacy hold.
            return self._refuse(u["asset_id"], "clip subject often missing", persist=False)
        owned = _share.owner_verdict(u, self._flag_rows)
        if owned is not None:
            # The owner looked at this picture and cleared it for a level. Nothing is asked and
            # nothing is banked: forgetting the clearance brings every banked hold straight back.
            self.verdicts[u["asset_id"]] = {
                "verdict": owned,
                "finding": "owner_cleared",
                "source": _share.OWNER_SOURCE,
                "why": "you cleared this picture's hold",
                "evidence_key": "",
            }
            return owned
        standing = self._held_already(evidence)
        if standing is not None:
            record = {
                "verdict": standing["verdict"],
                "finding": standing.get("finding"),
                "source": "held-before-asking",
                "evidence_key": "",
            }
            self.keep_hold(u["asset_id"], record)
            self.verdicts[u["asset_id"]] = record
            return record["verdict"]
        self._read_locally([u])
        key, record = self.check(evidence)
        record = _share.at_household_level(record)
        held = self._household_hold(self._library.held(u["asset_id"]), record)
        if (
            held is not None
            and _share.tighten(record["verdict"], held["verdict"]) != record["verdict"]
        ):
            record = record | {"verdict": held["verdict"], "banked_hold": held}
        self.keep_hold(u["asset_id"], record)
        # Keep the detector floor outside the answer bank: only an explicit owner clearance
        # may lift it, never a caption or a relaxed clean-evidence policy.
        if self.audience == _share.SHAREABLE:
            record = _share.strict_sharing_hold(evidence, record)
        self.verdicts[u["asset_id"]] = record | {"evidence_key": key}
        return record["verdict"]

    @staticmethod
    def _household_hold(
        held: dict[str, Any] | None, record: dict[str, Any]
    ) -> dict[str, Any] | None:
        """A private-activity hold banked before sharing levels named no category; the current
        reading of the same picture, under the same prompt, says which one it was."""
        if held is None or held.get("finding") != _share.PRIVATE_ACTIVITY:
            return held
        if record.get("finding") != _share.PRIVATE_ACTIVITY:
            return held
        return _share.at_household_level(held | {"activity": record.get("activity")})

    def prefetch(self, units, *, batch: int) -> None:
        """Let the local reader answer every carrier here that still needs an answer, together.

        A carrier a rule, a detector's floor or a banked answer already decides is not read. The
        answers wait in the gate, and `verdict_of` reads each carrier exactly as before; what the
        local reader leaves unanswered gets the heads and rules. Nothing is ever sent to an LLM.
        """
        if batch >= 2:
            self._read_locally(units)

    def read_ahead(self, units: Sequence[Mapping[str, Any]]) -> None:
        """Prepare these carriers in one round, then let the local reader answer them together.

        The audience pass reads its carriers, and each window of replacements, one at a time;
        reading them here first spares a batch of one per carrier.
        """
        self.prepare(units)
        if len(units) >= 2:
            self._read_locally(units)

    def _read_locally(self, units) -> None:
        if self._activity_reader is None:
            return
        pending: dict[str, tuple[list[str], bool]] = {}
        for u in units:
            observed_reason, evidence = self._evidence(u)
            if (
                observed_reason
                or _share.owner_verdict(u, self._flag_rows) is not None
                or self._held_already(evidence)
            ):
                continue
            key = _share.audience_check_key(evidence)
            if key in self.bank or key in self._answered or self._library.answer(key):
                continue
            allow_nudity = _share.activity_question(evidence)
            if allow_nudity is not None:
                pending[key] = (self._compact_captions(u), allow_nudity)
        if pending:
            self._answered.update(self._activity_reader(pending))

    def _compact_captions(self, u) -> list[str]:
        """The preparation seat's caption of each member of this carrier."""
        members = dict.fromkeys(str(i) for i in (u.get("asset_id"), *u.get("members", ())) if i)
        return [
            str(getattr(self._annotations.get(asset_id), "description", "") or "")
            for asset_id in members
        ]

    def _refuse(self, asset_id, reason, *, persist):
        self.verdicts[asset_id] = {
            "verdict": "do_not_show",
            "finding": reason,
            "source": CARRIER_RULE_SOURCE,
            "evidence_key": "",
        }
        if persist:
            self.keep_hold(asset_id, self.verdicts[asset_id])
        return "do_not_show"

    def prepare(self, units: Sequence[Mapping[str, Any]]) -> None:
        """Acquire a bounded candidate page before any reader judges its fresh facts."""
        if self._prepare_candidates is not None:
            self._prepare_candidates(units)

    def _evidence(self, u) -> tuple[tuple[str, str] | None, dict[str, Any]]:
        """The carrier rule's refusal if one applies, and the evidence the audience question is
        asked on."""
        self.prepare([u])
        members = _share.unit_members(u)
        excluded = excluded_carrier_sources(
            {member: self._lines.get(member, "") for member in members},
            heads_of={
                member: dict(self._annotations[member].heads)
                for member in members
                if member in self._annotations
            },
            ocr_text_of=self._ocr_text_of,
            protected=self._protected,
            starred=self._starred,
        )
        observed_reason = next(iter(excluded.items()), None)
        evidence = _share.evidence_for_unit(
            u,
            self._annotations,
            self._flag_rows,
            self._lines,
            chains=self._chains,
            companion_heads=self._companion_heads,
        )
        return observed_reason, evidence

    def _held_already(self, evidence) -> dict[str, Any] | None:
        """A detector's floor that already refuses this carrier for this audience.

        The floor is read off the evidence itself, and an answer could only ever tighten it, so
        asking changes nothing about this cut. A family film, which a detector floor does not
        refuse, still asks: a private activity is refused there too.
        """
        floor = _share.floors_under(evidence, {"verdict": "share"})
        return None if _share.allowed(str(floor["verdict"]), self.audience) else floor

    def exclude_refused_members(self, candidates) -> None:
        """Exclude the whole refused carrier, including alternate members, from later offers."""
        self.rejected_members.update(
            member
            for candidate in candidates
            if not _share.allowed(self.verdicts[candidate["asset_id"]]["verdict"], self.audience)
            for member in _share.unit_members(candidate)
        )


def open_share_log(share_log: dict, *, funded_acquisition: dict) -> None:
    share_log["replacement_policy"] = "bounded editorial contribution review"
    share_log["funded_acquisition"] = funded_acquisition


def close_share_log(
    share_log: dict,
    gate: AudienceGate,
    *,
    never_auto_excluded: dict[str, list],
    anchor_label,
    ineligible: dict[str, str],
) -> None:
    share_log["prompt_version"] = _share.AUDIENCE_PROMPT_VERSION
    share_log["check_policy"] = _share.AUDIENCE_CHECK_POLICY_VERSION
    share_log["verdicts"] = gate.verdicts
    share_log["never_auto_excluded_units"] = sum(len(v) for v in never_auto_excluded.values())
    share_log["never_auto_excluded_anchors"] = sorted(anchor_label[f] for f in never_auto_excluded)
    share_log["anchors_without_shareable_picture"] = sorted(
        anchor_label[f] for f, r in ineligible.items() if r.startswith("no shareable")
    )
    share_log["judgment_requests"] = gate.requests

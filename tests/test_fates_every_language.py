"""A picture's fate and its hold are worded by the interface catalogue, in every language.

The English stays the sentence the terminal prints; the pool and the cut page send the template
and values beside it so the client words them like automation's reasons (`test_automation_reasons`).
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from immich_memories.analysis.runtime.left_out import NOT_IN_PLAN
from immich_memories.operations import candidate_fates, picture_holds
from immich_memories.operations.candidate_fates import CandidateFates
from immich_memories.operations.reader_words import _STAGE_WORDS
from immich_memories.web.suggestions import reason_text

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "web/src/lib/reasons.ts"


def _registered() -> set[str]:
    return {text for _, text in re.findall(r"N_\((['\"])(.*?)\1\)", CLIENT.read_text())}


def _literals(module, names: set[str]) -> set[str]:
    """Every string literal a module passes to `because()` or `named()` as its first argument."""
    found = set()
    for node in ast.walk(ast.parse(Path(module.__file__).read_text())):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in names:
            first = node.args[0]
            if isinstance(first, ast.Constant):
                found.add(first.value)
            elif isinstance(first, ast.JoinedStr):
                raise AssertionError(f"{module.__name__}:{node.lineno} builds its template")
    return found


def test_a_left_out_picture_keeps_its_template_and_the_stage_to_word(tmp_path):
    (tmp_path / "selection-trace.private.json").write_text(
        json.dumps(
            {
                "clips": {"photo": "still"},
                "editorial_passes": [
                    {
                        "name": "picture_review",
                        "input_ids": ["photo"],
                        "rejected": [{"asset_id": "photo", "reason": "Another frame"}],
                    }
                ],
            }
        )
    )

    fate = CandidateFates.read(tmp_path).describe("photo")
    sent = reason_text(fate).model_dump(mode="json")

    assert fate == "Left out at the picture review: Another frame"
    assert sent["template"] == "Left out at {stage}: {reason}"
    assert [part["template"] for part in sent["params"]["stage"]] == ["the picture review"]
    assert [part["template"] for part in sent["params"]["reason"]] == ["Another frame"]


def test_a_picture_in_the_cut_keeps_its_time_and_reason(tmp_path):
    (tmp_path / "plan.private.json").write_text(
        json.dumps({"carriers": [{"asset_id": "photo", "seconds": 4, "why": "The reunion"}]})
    )

    sent = reason_text(CandidateFates.read(tmp_path).describe("photo")).model_dump(mode="json")

    assert sent["template"] == "In the cut at {time}: {reason}"
    assert sent["params"]["time"] == "0:00"


def test_a_hold_keeps_its_template_and_value():
    hold = picture_holds.PictureHold(
        "a", None, (picture_holds.never_used_by("a nightly job"),), False
    )

    sent = [reason_text(reason).model_dump(mode="json") for reason in hold.reasons]

    assert hold.describe() == "Held: marked never to be used by a nightly job."
    assert sent[0]["template"] == "marked never to be used by {source}"


def test_the_client_registers_every_fate_and_hold_wording():
    words = {
        *_STAGE_WORDS.values(),
        *_literals(candidate_fates, {"because", "named"}),
        *_literals(picture_holds, {"because", "named"}),
        *picture_holds._FINDING_WORDS.values(),
        NOT_IN_PLAN,
    }

    assert words <= _registered(), sorted(words - _registered())

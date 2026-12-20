"""The user survey invitation: when to offer it, and what this install remembers about it.

Nothing here touches the network. The survey id and address are constants shipped in the
code, so "is a survey running" is answered by this release, never by asking a server. The
link carries the running version and which surface showed it (`gui` or `cli`) and nothing
else: no install id, no setting, no library fact.

What the install remembers lives in one `store_meta` row: whether the owner said never,
and for each survey whether it was taken or postponed. "Later" lasts until the version
changes, so a survey is offered again at most once per release.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlencode

import sqlalchemy as sa
from pydantic import BaseModel, Field

from immich_memories import __version__
from immich_memories.db import now_db, open_store, upsert
from immich_memories.db.tables.store_meta import store_meta
from immich_memories.survey_setup import setup_params

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

SURVEY_ID = "2027-01"
# The only place the survey's address appears. The app never calls it: the link is shown or opened.
SURVEY_BASE_URL = "https://survey.dropbars.be"

STATE_KEY = "survey"
OPT_OUT_ENV = ("DO_NOT_TRACK", "IMMICH_MEMORIES_NO_SURVEY")

Surface = Literal["gui", "cli"]
Choice = Literal["taken", "later", "never"]


class SurveyState(BaseModel):
    """What this install did with the invitations so far."""

    dismissed_forever: bool = False
    seen: dict[str, Literal["taken", "later"]] = Field(default_factory=dict)
    later_version: str | None = None


def survey_link(ui: Surface, config: Config | None = None) -> str:
    """The survey address for this version, surface and rough setup; nothing else goes in it.

    The setup is measured here, on this machine, when the link is built. Without a config the
    tier and the music answer are `unknown`.
    """
    query = {"v": __version__, "ui": ui, "src": "app"} | setup_params(config)
    return f"{SURVEY_BASE_URL}/?{urlencode(query)}"


def opted_out_by(env: Mapping[str, str] | None = None) -> str | None:
    """The environment variable that switches the survey off here, or None."""
    env = os.environ if env is None else env
    for name in OPT_OUT_ENV:
        if env.get(name, "").strip().lower() in {"1", "true", "yes", "on"}:
            return name
    return None


def should_show(state: SurveyState, env: Mapping[str, str] | None = None) -> bool:
    """Whether this install is invited now: not opted out, not dismissed, not answered."""
    if opted_out_by(env) or state.dismissed_forever:
        return False
    answer = state.seen.get(SURVEY_ID)
    if answer == "taken":
        return False
    return not (answer == "later" and state.later_version == __version__)


def load_state(config: Config) -> SurveyState:
    """What the store holds; a fresh install has nothing. Store errors propagate."""
    with open_store(config).connect() as connection:
        value = connection.execute(
            sa.select(store_meta.c.value).where(store_meta.c.key == STATE_KEY)
        ).scalar()
    try:
        return SurveyState.model_validate(value) if isinstance(value, dict) else SurveyState()
    except ValueError:
        return SurveyState()


def record_choice(config: Config, choice: Choice) -> SurveyState:
    """Remember what the owner chose and return the new state."""
    state = load_state(config)
    if choice == "never":
        state.dismissed_forever = True
    else:
        state.seen[SURVEY_ID] = choice
        state.later_version = __version__ if choice == "later" else state.later_version
    with open_store(config).begin() as connection:
        upsert(
            connection,
            store_meta,
            [{"key": STATE_KEY, "value": state.model_dump(), "updated_at": now_db()}],
            ["key"],
        )
    return state

"""The survey banner: whether to show it, and what the person chose. Local state only."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from immich_memories import survey
from immich_memories.config.loader import Config
from immich_memories.web.dependencies import current_config

router = APIRouter(prefix="/api/v1/survey", tags=["survey"])


class SurveyBanner(BaseModel):
    """Whether the banner shows, and the link its button opens."""

    show: bool
    url: str


class SurveyChoice(BaseModel):
    """What the person chose: opened it, not now, or never."""

    choice: survey.Choice


def _banner(config: Config) -> SurveyBanner:
    try:
        show = survey.should_show(survey.load_state(config))
    except SQLAlchemyError:
        # A banner is never worth an error: an unreadable store means no banner.
        show = False
    return SurveyBanner(show=show, url=survey.survey_link("gui", config))


@router.get("")
def banner(config: Annotated[Config, Depends(current_config)]) -> SurveyBanner:
    """The banner's state, computed here from the environment and what this install chose."""
    return _banner(config)


@router.post("/choice")
def choose(body: SurveyChoice, config: Annotated[Config, Depends(current_config)]) -> SurveyBanner:
    """Record the choice in the local store. Nothing goes out."""
    survey.record_choice(config, body.choice)
    return _banner(config)

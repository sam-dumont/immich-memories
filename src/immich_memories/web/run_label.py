"""Write a delivered film's label to Immich again from the run page, without rendering."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from immich_memories.api.film_relabel import RelabelStatus
from immich_memories.config.loader import Config
from immich_memories.operational_warnings import worded_for
from immich_memories.operations.film_relabel import RelabelRefused, relabel_run
from immich_memories.web.dependencies import UiLocale, current_config
from immich_memories.web.run_upload import ClientOpener, immich_opener, immich_step
from immich_memories.web.schemas import RelabelAnswer

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


@router.post("/{run_id}/label", response_model=RelabelAnswer)
def relabel_run_film(
    run_id: str,
    config: Annotated[Config, Depends(current_config)],
    open_client: Annotated[ClientOpener, Depends(immich_opener)],
    locale: UiLocale,
) -> RelabelAnswer:
    """Write this run's current description and tags to the film Immich holds, and take off
    the app's own tags the label no longer has."""
    with immich_step("label", RelabelRefused), open_client() as client:
        result = relabel_run(config, run_id, client=client)
    outcome = result.outcome
    if outcome.status is RelabelStatus.ASSET_GONE:
        raise HTTPException(
            409, "The film is no longer in Immich, so there is nothing to re-label."
        )
    if outcome.status is RelabelStatus.RIGHTS_MISSING:
        raise HTTPException(409, f"Immich refused: {outcome.detail}")
    return RelabelAnswer(
        status=outcome.status,
        detail=outcome.detail,
        removed_tags=list(outcome.removed),
        warnings=[worded_for(config, warning, locale) for warning in outcome.warnings],
    )

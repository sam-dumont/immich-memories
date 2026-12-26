"""Which effects a film may use: all of them, the special combinations, the heavy ones."""

from __future__ import annotations

from pydantic import BaseModel, Field


class EffectsConfig(BaseModel):
    """The switches of the step that runs after a film's shots are chosen.

    Not offered yet (`config.unsupported.UPCOMING`): the step draws nothing so far.
    """

    enabled: bool = Field(
        default=True,
        description="Let the app add effects to a film. Off renders every shot plainly",
    )
    combinations: bool = Field(
        default=True,
        description="Effects that need a particular combination of pictures",
    )
    heavy: bool = Field(
        default=True,
        description="Effects that take much longer to draw",
    )

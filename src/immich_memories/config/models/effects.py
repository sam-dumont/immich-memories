"""Which effects a film may use: all of them, the special combinations, the heavy ones."""

from __future__ import annotations

from pydantic import BaseModel, Field


class EffectsConfig(BaseModel):
    """The switches of the step that runs after a film's shots are chosen.

    `combinations` and `heavy` aren't offered yet (`config.unsupported.UPCOMING`): nothing the
    step draws so far needs them.
    """

    # Off while the looks are being judged: a film is then the one it was without this step
    # (`tests/integration/features/test_film_without_effects.py`). On before 1.3.0, by this line.
    enabled: bool = Field(
        default=False,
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

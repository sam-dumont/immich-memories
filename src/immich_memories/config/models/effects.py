"""How much a film may ask of the machine for its effects: nothing, or up to a level."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class EffectsConfig(BaseModel):
    """The one setting of the step that runs after a film's shots are chosen.

    What each effect asks for is said in `analysis.dynamic.cost.LEVELS`.
    """

    # Off unless somebody turns it on: a film is then the one it was without this step
    # (`tests/integration/features/test_film_without_effects.py`).
    level: Literal["off", "auto", "light", "medium", "heavy"] = Field(
        default="off",
        description="Which effects a film may have. Off renders every shot plainly; auto goes by "
        "this machine; light, medium and heavy are for you to say how long drawing may take. "
        "None of them needs a language model",
    )

    @field_validator("level", mode="before")
    @classmethod
    def _off_without_quotes(cls, value: Any) -> Any:
        """YAML reads a bare `off` as false."""
        return "off" if value is False else value

    @property
    def enabled(self) -> bool:
        """Whether a film may have any effect."""
        return self.level != "off"

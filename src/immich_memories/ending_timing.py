"""The timing of a film's ending, all of it: how long it is, and what happens when.

The last picture plays on, softens and goes to the fade colour in one move. The planner,
the previews, the beat, both title renderers and the music mix read this module, so an
ending has the same timing wherever it is counted or drawn.

- `ending_borrow`: how much of the last clip the ending plays on from. The clip cuts to it
  that much earlier, and that cut lands on the beat like any other (`beat_layout`).
- `source_seconds`: which moment of that footage is on screen. It plays at its own speed at
  first, so nothing jumps at the cut, and comes to rest as the blur completes.
- `softening`: how much of the blurred picture shows.
- `out_of_focus`: the same for an ending that goes to no colour, sharp for its first third.
- `fading`: how much of the fade colour shows. It starts while the picture is still
  softening, so no part of the ending is only a still blur.
"""

from __future__ import annotations

# The last shots have these seconds to themselves, free of groups of pictures.
CLOSING_SECONDS = 6.0
# How long an ending lasts (`title_screens.ending_duration`), and the music's closing fade.
ENDING_SECONDS = 2.5
# A short film squeezes its ending to this rather than dropping it.
SHORTEST_ENDING_SECONDS = 2.0
# What the ending plays on from the last clip, whose sound runs on under it.
BORROWED_SECONDS = 1.0
# What the last clip keeps of its own before the ending starts.
_CLIP_KEEPS_SECONDS = 1.0
# The clips' sound stops ducking the music over this, from the start of the ending.
DUCKING_LEAVES_SECONDS = 0.5

# Shares of the ending: the blur is complete at one, and the colour starts at the other.
SOFT_BY = 0.6
FADE_FROM = 0.2
# Over the film's own pictures there is no colour: the picture stays sharp up to here, then goes
# out of focus until the last frame.
SHARP_UNTIL = 0.35


def ending_borrow(clip_duration: float) -> float:
    """Seconds of the last clip the ending plays on from, while it softens and fades.

    All of it, half of it from a clip too short for that, or none from a shorter one: the
    ending then holds the last picture. WHY steps: the beat moves the ending's start by
    changing the clip's length, which a borrow growing with that length would cancel.
    """
    for borrowed in (BORROWED_SECONDS, BORROWED_SECONDS / 2):
        if clip_duration >= borrowed + _CLIP_KEEPS_SECONDS:
            return borrowed
    return 0.0


def smooth(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def softening(progress: float) -> float:
    """The share of the blurred picture on screen, 0 to 1."""
    return smooth(progress / SOFT_BY)


def out_of_focus(progress: float) -> float:
    """How far an ending without a colour has gone out of focus, 0 to 1."""
    return smooth((progress - SHARP_UNTIL) / (1 - SHARP_UNTIL))


def fading(progress: float) -> float:
    """The share of the fade colour on screen, 0 to 1."""
    return smooth((progress - FADE_FROM) / (1 - FADE_FROM))


def motion_shape(
    borrowed: float, duration: float, soft_by: float = SOFT_BY
) -> tuple[float, float, float, float]:
    """(seconds at full speed, seconds slowing down, footage left for that, exponent).

    The footage left is `1 - (1 - t)^exponent` of the slowing part, whose slope at its
    start is the clip's own speed, so the picture never changes speed abruptly.
    """
    soft = soft_by * duration
    full_speed = min(max(0.0, 2 * borrowed - soft), borrowed)
    slowing, left = soft - full_speed, borrowed - full_speed
    if left <= 0 or slowing <= left:
        return borrowed, 0.0, 0.0, 1.0
    return full_speed, slowing, left, slowing / left


def source_seconds(elapsed: float, borrowed: float, duration: float) -> float:
    """The moment of the borrowed footage on screen `elapsed` seconds into the ending."""
    full_speed, slowing, left, exponent = motion_shape(borrowed, duration)
    if elapsed <= full_speed:
        return elapsed
    if not slowing:
        return borrowed
    remaining = max(0.0, 1 - (elapsed - full_speed) / slowing)
    return full_speed + left * (1 - remaining**exponent)

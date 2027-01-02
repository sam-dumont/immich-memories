"""The beat of a song that holds its tempo, read from its drums.

Following the beat onset by onset loses it in busy music: where every sixteenth note is as
loud, the follower steps from one to the next. A generated song holds its tempo to a fraction
of a percent, so its beat is one grid over the whole song that bends a little with it, and
two things are left to settle:

* the tempo: the one whose beats, eighths and sixteenths carry the most attack, so a song read
  at two thirds of its tempo (three to a beat, and nothing on its eighths) is not one;
* which of its sixteenths is the beat: the kick opens the bar and the snare answers on two and
  four. The whole song is folded into two bars, and the sixteenth where that pattern stands out
  is the beat. Hats, guitars and pianos, which play between the beats as loudly, have no say.
  Folded, a long song's many fills and changes blur into one another, so where the fold is close
  its stretches are asked one by one, and most of them must point to that same sixteenth.
  Where claps sound on both eighths the snare band can't tell them apart, and a stomp that
  lands behind its clap is read further after it (`_ask_a_late_kick`).

The drums place the beats. Where the beat is clear, the chords and bass can move the start of
the bar by half a bar (`bar_start`). If the snare doesn't mark two and four, they can move it by
a single beat too.

A song without a steady beat, or whose drums fit two places as well, is told apart, and the
film's cuts leave it alone (`beat_grid.beats_in`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from immich_memories.audio.audio_hops import HOPS_PER_SECOND, RATE, hop_spectra
from immich_memories.audio.bar_start import bar_by_harmony

# Where a cut feels the beat: one octave, so a song has one answer.
_SLOWEST, _FASTEST = 80.0, 160.0
_KICK_HZ = (30.0, 120.0)
# The snare's rattle, above most melodies and below the hats.
_SNARE_HZ = (2500.0, 5500.0)
_WINDOW = 2048
# A drum is read this many hops around its sixteenth.
_REACH = 2
_CENTRE_HOPS = 3
# Two bars of sixteenths.
_STEPS = 32
# How much of the song is weighed at once for its tempo, and for how far it leads or lags it.
_TEMPO_SECONDS = 12.0
_LEAD_SECONDS = 6.0
# A passage this long is judged clear or not on its own: the film's cuts under a breakdown
# without drums are left alone.
_PASSAGE_SECONDS = 20.0
_PLACES = 32
# How clear a song's usual passage must be. Songs with drums measured 12 and up; solo pianos up
# to 10, most under 5; a piano whose tempo wanders up to 7.4; noise 1.5.
_CLEAR_SONG = 11.0
_CLEAR_PASSAGE = 5.0
# How much better the beat's place must fit than the off-beat. Fast rock and drum and bass, with
# drums as loud on both, measured 1.0 to 1.25: a cut there is as likely off the beat as on it.
_STANDS_OUT = 1.25
# A long song's stretches, of this many times two bars, each place the beat on their own. This many
# must stand out by themselves, and this share of those agree. A ten-minute pop song measured 15 of
# 18; rock whose drums fit two places at most 7 of 12, drum and bass 4 of 5.
_STRETCH = 4
_LEAST_STRETCHES = 12
_AGREE = 0.75


@dataclass(frozen=True)
class BeatGrid:
    """The beats of a whole song, in hops: one after another, even where none is heard."""

    beats: np.ndarray
    period: float
    # The first beat that opens a bar.
    downbeat: int
    # For each beat, whether the song plays it clearly enough to cut on.
    clear: np.ndarray
    reason: str = ""


def beat_grid_of(mono: np.ndarray, attacks: np.ndarray) -> BeatGrid:
    """The grid that fits a song best, and which of its beats are heard."""
    period = _period(attacks)
    turns = _turns(attacks, period)
    sixteenths = _sixteenths(attacks, turns)
    kick, snare = _drums(mono)
    kicks, snares = (_heard(band, sixteenths, _REACH) for band in (kick, snare))
    opening, stands_out, elsewhere = _reading(kicks, snares)
    if stands_out:
        # Half a sixteenth, in hops: any later and a hit is nearer the next one.
        late = _heard(kick, sixteenths, _REACH, round(period / 8))
        opening, stands_out, elsewhere = _ask_a_late_kick(
            late, snares, (opening, stands_out, elsewhere)
        )
    beats = sixteenths[opening % 4 :: 4]
    clarity = _clarity(attacks, turns)
    clear = np.zeros(beats.size, dtype=bool)
    if stands_out and np.median(clarity) >= _CLEAR_SONG:
        stretch = np.minimum((beats * clarity.size / attacks.size).astype(int), clarity.size - 1)
        clear = (clarity[stretch] >= _CLEAR_PASSAGE) & ~elsewhere[opening % 4 :: 4]
        reason = "" if clear.any() else "no passage is clear enough"
    elif stands_out:
        reason = "the drums do not stand out from the rest of the music"
    else:
        reason = "the drums fit two places in the beat as well"
    beat = float(np.median(np.diff(beats)))
    downbeat = opening // 4 % 4
    if clear.any():
        # Chords are weighed beat by beat, so only where the beat is heard.
        on = snares[opening % 4 :: 4]
        backbeat = on[(downbeat + 1) % 2 :: 2].mean() > _STANDS_OUT * on[downbeat % 2 :: 2].mean()
        downbeat = bar_by_harmony(mono, beats, beat, backbeat, downbeat)
    return BeatGrid(beats, beat, downbeat, clear, reason)


def _clarity(attacks: np.ndarray, turns: np.ndarray) -> np.ndarray:
    """For each stretch, how far the most attacked place in its beat stands above a usual one."""
    stretches = max(1, round(attacks.size / (_PASSAGE_SECONDS * HOPS_PER_SECOND)))
    clarity = []
    for heard, count in zip(
        np.array_split(attacks, stretches), np.array_split(turns, stretches), strict=True
    ):
        place = (count % 1 * _PLACES).astype(int)
        often = np.maximum(np.bincount(place, minlength=_PLACES), 1)
        folded = np.bincount(place, heard, _PLACES) / often
        usual = float(np.median(folded))
        # Hits over silence: nothing at all between the beats.
        clarity.append(float(folded.max()) / usual if usual > 0 else np.inf)
    return np.array(clarity)


def _period(attacks: np.ndarray) -> float:
    """The beat's length in hops, for the tempo whose beats, eighths and sixteenths attack most.

    Weighed over short stretches, so a tempo that moves through the song still counts as one.
    """
    window = min(int(_TEMPO_SECONDS * HOPS_PER_SECOND), attacks.size)
    size = 16 * window
    stretches = np.lib.stride_tricks.sliding_window_view(attacks, window)[:: window // 2]
    level = (stretches - stretches.mean(axis=1, keepdims=True)) * np.hanning(window)
    strength = np.abs(np.fft.rfft(level, size, axis=1)).sum(axis=0)
    per_bin = 60 * HOPS_PER_SECOND / size
    bins = np.arange(int(_SLOWEST / per_bin), int(_FASTEST / per_bin))
    best = bins[int(np.argmax(strength[bins] + strength[2 * bins] + strength[4 * bins]))]
    return float(size / best)


def _turns(attacks: np.ndarray, period: float) -> np.ndarray:
    """How many beats have gone by at each hop.

    An even count, corrected by how far the attacks lead or lag it as the song goes: a take
    may speed up by a percent or two over four minutes.
    """
    even = np.arange(attacks.size) / period
    level = attacks - attacks.mean()
    window = min(int(_LEAD_SECONDS * HOPS_PER_SECOND), attacks.size)
    starts = np.arange(0, attacks.size - window + 1, round(HOPS_PER_SECOND))
    # The beat, its eighths or its sixteenths, whichever the song marks most.
    marks = []
    for part in (1, 2, 4):
        total = np.concatenate([[0], np.cumsum(level * np.exp(-2j * np.pi * part * even))])
        marks.append((part, total[starts + window] - total[starts]))
    part, mark = max(marks, key=lambda each: float(np.abs(each[1]).sum()))
    # A breakdown marks little: the count runs on through it.
    marked = np.abs(mark) > 0.3 * np.median(np.abs(mark))
    lead = np.unwrap(np.angle(mark[marked]))
    drift = np.interp(np.arange(attacks.size), starts[marked] + window / 2, lead)
    return np.maximum.accumulate(even + drift / (2 * np.pi * part))


def _sixteenths(attacks: np.ndarray, turns: np.ndarray) -> np.ndarray:
    """The hop of each sixteenth, on the side of the count the attacks fall."""
    hops = np.arange(attacks.size)

    def grid(shift: float) -> np.ndarray:
        count = np.arange(np.ceil(4 * turns[0] - shift), 4 * turns[-1] - shift) + shift
        return np.interp(count / 4, turns, hops)

    shifts = np.arange(0, 1, 0.02)
    return grid(float(max(shifts, key=lambda shift: _heard(attacks, grid(shift)).mean())))


def _heard(
    envelope: np.ndarray, hops: np.ndarray, reach: int = 0, after: int | None = None
) -> np.ndarray:
    """The envelope at each of ``hops``: its highest from ``reach`` before to ``after`` it."""
    last = reach if after is None else after
    around = np.round(hops).astype(int)[:, None] + np.arange(-reach, last + 1)
    return envelope[np.clip(around, 0, envelope.size - 1)].max(axis=1)


def _bar_opening(kicks: np.ndarray, snares: np.ndarray) -> tuple[int, bool]:
    """The sixteenth a bar opens on, and whether it stands out from the three beside it.

    A kick opens the bar, and the snare plays its second and fourth beat.

    A slow song may be read at twice its beat, so its bar is the two folded here: both lengths
    are tried. Both snares count, since at half a bar's length one alone would pass for the pair.
    """
    best = [(0.0, place) for place in range(4)]
    for beat in (4, 8):
        length = 4 * beat
        snare = snares.reshape(-1, length).sum(axis=0)
        kick = kicks.reshape(-1, length).sum(axis=0)
        pair = 2 * np.minimum(np.roll(snare, -beat), np.roll(snare, -3 * beat))
        # A hat on every off-beat is heard here too, but it plays one and three as loudly.
        even = snare + np.roll(snare, -2 * beat)
        # The kick opens the bar, and often plays its third beat too.
        pattern = np.maximum(pair - even, 0) + kick + np.roll(kick, -2 * beat) / 2
        for place in range(4):
            opening = place + 4 * int(np.argmax(pattern[place::4]))
            best[place] = max(best[place], (float(pattern[opening]), opening))
    # The beat is on an eighth, whatever the swing: drums that play late between them are not it.
    both = snares + kicks
    eighths = 0 if both[::2].sum() >= both[1::2].sum() else 1
    (second, _), (first, opening) = sorted((best[eighths], best[eighths + 2]))
    return opening, first >= _STANDS_OUT * second


def _reading(kicks: np.ndarray, snares: np.ndarray) -> tuple[int, bool, np.ndarray]:
    """What the drums, heard at each sixteenth, say of the beat.

    The sixteenth a bar opens on, whether it stands out, and the sixteenths of the stretches
    that clearly point elsewhere. The whole song is asked first, its stretches when that is close.
    """
    opening, stands_out = _bar_opening(_two_bars(kicks), _two_bars(snares))
    elsewhere = np.zeros(kicks.size, dtype=bool)
    if not stands_out:
        stands_out, elsewhere = _stretches_agree(kicks, snares, opening % 4)
    return opening, stands_out, elsewhere


def _ask_a_late_kick(
    late_kicks: np.ndarray, snares: np.ndarray, reading: tuple[int, bool, np.ndarray]
) -> tuple[int, bool, np.ndarray]:
    """``reading`` again with the kick heard late, when the claps can't say.

    The grid follows sharp attacks, so it sits on a clap. A kick or stomp that lands behind
    the clap, or builds slowly, peaks after the reach a drum is read with and counts for
    neither eighth: claps alone then pick one, as likely the wrong one. ``late_kicks`` reads
    each kick further after its sixteenth. Only where the snare band does not favour the
    chosen eighth and that kick clearly favours the other does it answer instead, asked of
    the whole song and of its stretches as before.
    """
    chosen, other = reading[0] % 4, (reading[0] + 2) % 4
    claps, kicks = _two_bars(snares), _two_bars(late_kicks)
    if claps[chosen::4].sum() > _STANDS_OUT * claps[other::4].sum():
        return reading
    if kicks[other::4].sum() < _STANDS_OUT * kicks[chosen::4].sum():
        return reading
    moved = _reading(late_kicks, snares)
    # Two readings that still disagree leave the song without a clear beat.
    return moved if moved[0] % 4 == other else (reading[0], False, reading[2])


def _stretches_agree(kicks: np.ndarray, snares: np.ndarray, place: int) -> tuple[bool, np.ndarray]:
    """Whether a long song's stretches put the beat on ``place`` one by one, and where not.

    The kick and the snare must each lean to that eighth too: where one contradicts the other,
    stretches can agree on the wrong one all song long. The second answer marks the sixteenths
    of each stretch that clearly points elsewhere.
    """
    size = _STRETCH * _STEPS
    elsewhere = np.zeros(kicks.size, dtype=bool)
    agree = differ = 0
    for start in range(0, kicks.size - size + 1, size):
        kick, snare = (band[start : start + size] for band in (kicks, snares))
        opening, stands_out = _bar_opening(_two_bars(kick), _two_bars(snare))
        if not stands_out or not (kick.any() or snare.any()):
            continue
        if opening % 4 == place:
            agree += 1
        else:
            differ += 1
            elsewhere[start : start + size] = True
    told = agree + differ
    lean = all(band[place::4].sum() > band[(place + 2) % 4 :: 4].sum() for band in (kicks, snares))
    return lean and told >= _LEAST_STRETCHES and agree >= _AGREE * told, elsewhere


def _two_bars(heard: np.ndarray) -> np.ndarray:
    """The whole song folded into two bars of sixteenths: how much of a band falls on each."""
    whole = heard[: heard.size // _STEPS * _STEPS].reshape(-1, _STEPS).sum(axis=0)
    return whole / (whole.sum() or 1.0)


def _drums(mono: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Rises in the kick's and the snare's bands per hop, each where its attack is."""
    freqs = np.fft.rfftfreq(_WINDOW, 1 / RATE)
    bands = np.array([(freqs > low) & (freqs < high) for low, high in (_KICK_HZ, _SNARE_HZ)])
    level = np.concatenate([power @ bands.T for power in hop_spectra(mono, _WINDOW)])
    rise = np.maximum(np.diff(level, axis=0, prepend=level[:1]), 0)
    # A few cymbal crashes must not outweigh every snare.
    rise = np.minimum(rise, np.percentile(rise, 99.5, axis=0))
    return tuple(np.concatenate([np.zeros(_CENTRE_HOPS), band]) for band in rise.T)  # type: ignore[return-value]

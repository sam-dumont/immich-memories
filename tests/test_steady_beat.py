"""The beat is where the kick opens the bar and the snare answers, not what plays most or loudest."""

from __future__ import annotations

import logging

import numpy as np
import pytest

from immich_memories.audio.beat_grid import beats_in, beats_on
from tests.test_bar_start import ROUND, _grid, _song

RATE = 48_000
FIRST = 0.2


def test_faint_drums_explain_why_the_cuts_stay_put(caplog: pytest.LogCaptureFixture) -> None:
    song = _song(kicks=(0.1, 0.2), snare=0.0, chords=ROUND)
    grid = _grid(song)

    assert not grid.clear.any()
    assert grid.reason in {
        "the drums fit two places in the beat as well",
        "the drums do not stand out from the rest of the music",
        "no passage is clear enough",
    }
    with caplog.at_level(logging.INFO):
        assert beats_on(grid, song) == ((), 0.0)
    message = f"No clear beat in the music ({grid.reason}): its cuts stay where they are"
    assert message in caplog.messages


def test_a_clear_beat_needs_no_explanation() -> None:
    grid = _grid(_song(kicks=(0.7, 0.4), chords=ROUND))

    assert grid.clear.any()
    assert grid.reason == ""


class Band:
    """Synthetic drums, hats and guitar placed on the sixteenths of a steady bar."""

    def __init__(self, bpm: float, seconds: float = 60.0, seed: int = 0):
        rng = np.random.default_rng(seed)
        self.sixteenth = 15 / bpm
        self.song = 0.002 * rng.standard_normal(int(seconds * RATE))
        drum = np.arange(int(0.12 * RATE)) / RATE
        short = np.arange(int(0.03 * RATE)) / RATE
        strum = np.arange(int(0.12 * RATE)) / RATE
        noise = rng.standard_normal(drum.size)
        self.sounds = {
            "kick": np.sin(2 * np.pi * 55 * drum) * np.exp(-drum * 25),
            "snare": np.convolve(noise * np.exp(-drum * 40), np.ones(8) / 8, "same"),
            "hat": np.diff(rng.standard_normal(short.size + 1)) * np.exp(-short * 150),
            "guitar": sum(np.sign(np.sin(2 * np.pi * hz * strum)) for hz in (330, 415, 494))
            * np.exp(-strum * 20)
            / 3,
        }

    def play(self, sound: str, loud: float, *sixteenths: int, late: float = 0.0) -> Band:
        """``sound`` on those sixteenths of every bar, ``late`` seconds behind each."""
        at = FIRST + late
        step = 0
        while (start := int((at + step * self.sixteenth) * RATE)) < self.song.size:
            if step % 16 in sixteenths:
                part = self.song[start : start + self.sounds[sound].size]
                part += loud * self.sounds[sound][: part.size]
            step += 1
        return self

    def off_the_beat(self) -> tuple[float, float]:
        """The tempo read, and how far the found beats are from the real ones, in beats."""
        beats, period = beats_in(self.song.astype(np.float32))
        assert beats
        turns = (np.array(beats) - FIRST) / (4 * self.sixteenth)
        return 60 / period, float(np.abs(turns - np.round(turns)).max())


# Not 150: its beat is a whole number of half hops, and every other hat would read quieter.
@pytest.mark.parametrize("bpm", [92, 116, 148.7])
@pytest.mark.parametrize("snare", [0.0, 0.3])
def test_loud_hats_and_guitar_between_the_beats_do_not_move_it(bpm: float, snare: float) -> None:
    band = Band(bpm).play("kick", 0.15, 0, 4, 8, 12).play("snare", snare, 4, 12)
    band.play("hat", 0.5, 2, 6, 10, 14).play("guitar", 0.5, 2, 6, 10, 14)

    tempo, off = band.off_the_beat()

    assert tempo == pytest.approx(bpm, rel=0.001)
    assert off < 0.05


# Claps on every eighth, a little louder on two of the off-beats, and a stomp on each beat that
# lands behind its clap: the claps set the grid, and alone they pick the off-beat.
def _stomp_and_clap(bpm: float, stomp_late: float) -> Band:
    band = Band(bpm).play("snare", 0.3, *range(0, 16, 2)).play("snare", 0.05, 6, 14)
    return band.play("kick", 0.6, 0, 4, 8, 12, late=stomp_late)


@pytest.mark.parametrize("bpm", [100, 106, 107.4])
@pytest.mark.parametrize("stomp_late", [0.04, 0.055, 0.065])
def test_a_stomp_behind_its_clap_still_says_which_clap_is_the_beat(
    bpm: float, stomp_late: float
) -> None:
    tempo, off = _stomp_and_clap(bpm, stomp_late).off_the_beat()

    assert tempo == pytest.approx(bpm, rel=0.001)
    assert off < 0.1


def test_a_late_kick_between_the_beats_does_not_outvote_a_backbeat() -> None:
    """Claps on two and four alone say where the beat is, whatever a late kick does."""
    band = Band(104.0).play("snare", 0.4, 4, 12).play("hat", 0.3, *range(0, 16, 2))
    band.play("kick", 0.6, 2, 6, 10, 14, late=0.055).play("kick", 0.1, 0, 8)

    _, off = band.off_the_beat()

    assert off < 0.1


def test_a_song_as_busy_on_every_sixteenth_keeps_its_beat() -> None:
    """The follower this replaced stepped from one sixteenth to the next, 200 ms off."""
    every = range(16)
    band = Band(93.0, 120).play("kick", 0.6, 0, 10).play("snare", 0.3, 4, 12)
    band.play("hat", 0.2, *every).play("guitar", 0.3, *range(1, 16, 2))

    tempo, off = band.off_the_beat()

    assert tempo == pytest.approx(93.0, rel=0.001)
    assert off < 0.05


def test_a_fast_song_is_not_read_at_two_thirds_of_its_tempo() -> None:
    """Drum and bass at 175: 117 lands on its eighths too, three to a beat."""
    band = Band(175.0).play("kick", 0.6, 0, 8).play("kick", 0.3, 10).play("snare", 0.4, 4, 12)
    band.play("hat", 0.3, *range(0, 16, 2))

    tempo, off = band.off_the_beat()

    assert tempo == pytest.approx(87.5, rel=0.001)
    assert off < 0.05


@pytest.mark.parametrize("faster", [0.02, -0.02])
def test_a_song_that_speeds_up_or_slows_down_is_followed_to_its_end(faster: float) -> None:
    """Real four-minute takes moved by up to 1.5% from their start to their end."""
    band = Band(92.0, 250).play("kick", 0.6, 0, 10).play("snare", 0.4, 4, 12)
    band.play("hat", 0.3, *range(0, 16, 2))
    clock = np.arange(240 * RATE) / RATE
    played = clock * (1 - faster / 2) + faster * clock**2 / 480
    song = np.interp(played, np.arange(band.song.size) / RATE, band.song).astype(np.float32)

    beats, _period = beats_in(song)

    off = (np.interp(beats, clock, played) - FIRST) / (4 * band.sixteenth)
    assert len(beats) > 350
    # Within 40 ms, first beat to last.
    assert np.abs(off - np.round(off)).max() * 4 * band.sixteenth < 0.04


def test_a_passage_without_drums_leaves_only_its_own_beats_out() -> None:
    band = Band(100.0, 120).play("kick", 0.6, 0, 8).play("snare", 0.4, 4, 12)
    band.play("hat", 0.3, *range(0, 16, 2))
    rng = np.random.default_rng(2)
    band.song[40 * RATE : 80 * RATE] = 0.05 * rng.standard_normal(40 * RATE)

    tempo, off = band.off_the_beat()
    beats = np.array(beats_in(band.song.astype(np.float32))[0])

    assert tempo == pytest.approx(100, rel=0.005)
    assert off < 0.05
    assert not ((beats > 45) & (beats < 75)).any()
    assert (beats < 38).sum() > 55 and (beats > 82).sum() > 55


BEATS, OFF_BEATS = (0, 4, 8, 12), (2, 6, 10, 14)


def _long_song(off_beat_minutes: tuple[int, ...], claps: tuple[int, ...] = BEATS) -> Band:
    """Ten minutes with the kick on one, the "and" of two, and three.

    In ``off_beat_minutes`` it plays between the beats instead.
    """
    band = Band(105.0, 600).play("hat", 0.2, *range(0, 16, 2)).play("snare", 0.12, *claps)
    usual, odd = Band(105.0, 600), Band(105.0, 600)
    usual.play("kick", 0.6, 0, 6, 8)
    odd.play("kick", 0.6, *OFF_BEATS)
    for minute in range(10):
        span = slice(minute * 60 * RATE, (minute + 1) * 60 * RATE)
        band.song[span] += (odd if minute in off_beat_minutes else usual).song[span]
    return band


def test_a_long_song_keeps_its_beat_through_minutes_that_disagree() -> None:
    """Folded whole, two odd minutes in ten put the beat just under clear: every cut was lost."""
    band = _long_song(off_beat_minutes=(4, 7))

    tempo, off = band.off_the_beat()
    beats = np.array(beats_in(band.song.astype(np.float32))[0])

    assert tempo == pytest.approx(105, rel=0.001)
    assert off < 0.05
    # The odd minutes cost their own cuts, and only those.
    assert not ((beats > 260) & (beats < 280)).any()
    assert not ((beats > 440) & (beats < 460)).any()
    assert (beats < 220).sum() > 370 and (beats > 500).sum() > 170


def test_a_long_song_whose_minutes_split_on_the_beat_gives_none() -> None:
    song = _long_song(off_beat_minutes=(4, 7, 8)).song.astype(np.float32)

    assert beats_in(song) == ((), 0.0)


def test_a_long_song_whose_claps_contradict_its_kick_gives_no_beat() -> None:
    """Most of its minutes agree, but only because the kick is louder than the claps."""
    song = _long_song(off_beat_minutes=(4, 7), claps=OFF_BEATS).song.astype(np.float32)

    assert beats_in(song) == ((), 0.0)


def _long_stomp_and_clap(off_beat_minutes: tuple[int, ...]) -> Band:
    """Ten minutes of claps on every eighth over a stomp that lands behind them.

    In ``off_beat_minutes`` the stomp takes the other eighth.
    """

    def ten_minutes(loud: float, stomps: tuple[int, ...]) -> Band:
        band = Band(105.0, 600).play("snare", 0.3, *range(0, 16, 2))
        band.play("snare", 0.08, 6, 14).play("snare", 0.045, *BEATS)
        return band.play("kick", loud, *stomps, late=0.055)

    band, odd = ten_minutes(0.6, BEATS), ten_minutes(1.05, OFF_BEATS)
    for minute in off_beat_minutes:
        span = slice(minute * 60 * RATE, (minute + 1) * 60 * RATE)
        band.song[span] = odd.song[span]
    return band


def test_a_long_song_asks_its_minutes_about_a_late_stomp_too() -> None:
    """Folded whole, the late stomp is a close call here: its stretches settle it."""
    song = _long_stomp_and_clap(off_beat_minutes=(4, 7)).song.astype(np.float32)

    beats = np.array(beats_in(song)[0])
    turns = (beats - FIRST) / (60 / 105)  # on the clap of the eighth the stomp takes

    assert beats.size > 700
    assert np.abs(turns - np.round(turns)).max() < 0.1
    assert not ((beats > 260) & (beats < 280)).any()
    assert not ((beats > 440) & (beats < 460)).any()


def test_a_piano_that_wanders_gives_no_beat() -> None:
    rng = np.random.default_rng(4)
    song = np.zeros(120 * RATE)
    at = 0.3
    while at < 117:
        ring = np.arange(int(2 * RATE)) / RATE
        note = np.sin(2 * np.pi * 220 * 2 ** (rng.integers(0, 24) / 12) * ring)
        start = int(at * RATE)
        song[start : start + ring.size] += (
            0.2 * note * np.exp(-2 * ring) * np.minimum(ring / 0.008, 1)
        )
        at += 0.86 * np.exp(0.12 * np.sin(at / 7) + rng.normal(0, 0.05)) * rng.choice([0.5, 1, 2])

    assert beats_in(song.astype(np.float32)) == ((), 0.0)

"""A song's bar and section map: its beats from the audio, its bars from the score's notes."""

from __future__ import annotations

import json
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio import song_map
from immich_memories.audio.song_map import build_song_map, confirmed_bar_lines, record_song_map
from tests.test_abc_score import block, score
from tests.test_bar_start import ROUND, _song

RATE = 48000
FRAME = 1 / 30
# Letters of the test key (D minor) that it neither raises nor lowers.
_PITCHES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9}
_TRIADS = {"C": "CEG", "F": "FAC", "G": "GDD", "Am": "ACE", "Dm": "DFA"}


def melody(bars: int, *, seed: int = 1) -> list[str]:
    """Four notes a bar, no two bars alike for long."""
    letters = np.random.default_rng(seed).choice(list(_PITCHES), size=(bars, 4))
    return ["".join(row) for row in letters]


def riff(bars: int) -> list[str]:
    """A figure that comes round twice a bar and changes its last note every fourth bar."""
    return ["CEAD" if bar % 4 == 3 else "CECE" for bar in range(bars)]


def write_score(
    path: Path,
    tune: list[str],
    *,
    bpm: int = 120,
    metre: str = "4/4",
    sections=(("intro", 4), ("verse", 8)),
    chords: list[str] | None = None,
) -> Path:
    body, at = "", 0
    for name, bars in sections:
        written = "".join(f"{''.join(n + '8' for n in bar)}|" for bar in tune[at : at + bars])
        sung = f"Z{bars}|"
        if chords:
            sung = "".join(f'"{chord}"z32|' for chord in chords[at : at + bars])
        body += block(name, sung, written)
        at += bars
    path.write_text(score(body, metre=metre, tempo=f"1/4={bpm}"))
    return path


def play(
    path: Path,
    tune: list[str],
    bpm: float = 120,
    *,
    opens_on: float = 0.0,
    seconds: float = 0.0,
    drums: float = 1.0,
    heavy: int = 0,
    off_beats: float = 0.0,
    kick_on: tuple[int, int] = (0, 2),
    chords: list[str] | None = None,
) -> None:
    """Drums and the tune, the file starting on the tune's quarter ``opens_on``.

    ``tune`` is what is played, one string of notes a bar, so a skipped bar is one left out.
    ``heavy`` is the beat of the bar, 0 or 2, whose kick is the loud one. ``chords`` are held
    one a bar, an octave under the tune. ``off_beats`` strikes the drum again between the
    beats, this loud. ``kick_on`` are the beats of the bar, from 0, that the kick takes.
    """
    quarter = 60 / bpm
    seconds = seconds or (len(tune) * 4 - opens_on) * quarter
    audio = 0.002 * np.random.default_rng(0).standard_normal(int(seconds * RATE))
    time = np.arange(int(0.12 * RATE)) / RATE
    kick = 0.6 * np.sin(2 * np.pi * 55 * time) * np.exp(-time * 25)
    noise = np.random.default_rng(1).standard_normal(time.size) * np.exp(-time * 40)
    snare = 0.3 * np.convolve(noise, np.ones(8) / 8, "same")
    attack = np.minimum(time / 0.005, 1) * np.exp(-time * 20)
    for index in range(len(tune) * 4):
        sample = int(round((index - opens_on) * quarter * RATE))
        if sample < 0 or sample + time.size > audio.size:
            continue
        bar, place = divmod(index, 4)
        drum = kick if place in kick_on else snare
        weight = 0.6 if place in kick_on and place != heavy else 1.0
        audio[sample : sample + time.size] += drums * weight * drum
        between = sample + int(round(quarter * RATE / 2))
        if off_beats and between + time.size <= audio.size:
            audio[between : between + time.size] += off_beats * weight * drum
        pitch = 261.626 * 2 ** (_PITCHES[tune[bar][place]] / 12)
        audio[sample : sample + time.size] += 0.2 * np.sin(2 * np.pi * pitch * time) * attack
    _hold(audio, chords or [], opens_on, quarter)
    _write_wav(path, audio)


def _hold(audio: np.ndarray, chords: list[str], opens_on: float, quarter: float) -> None:
    for bar, chord in enumerate(chords):
        start, end = (int(round((bar * 4 + edge - opens_on) * quarter * RATE)) for edge in (0, 4))
        start, end = max(start, 0), min(end, audio.size)
        time = np.arange(max(end - start, 0)) / RATE
        for letter in _TRIADS[chord]:
            pitch = 130.813 * 2 ** (_PITCHES[letter] / 12)
            audio[start : start + time.size] += 0.03 * np.sin(2 * np.pi * pitch * time)


def _write_wav(path: Path, audio: np.ndarray) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


def bar_line(bar: int, bpm: float = 120, opens_on: float = 0.0) -> float:
    return (bar * 4 - opens_on) * 60 / bpm


@pytest.mark.parametrize("opens_on", [0.0, 1.0, 2.0, 3.0])
def test_the_bars_are_the_scores_wherever_in_the_first_bar_the_audio_opens(
    tmp_path: Path, opens_on: float
) -> None:
    tune = melody(16)
    play(tmp_path / "song.wav", tune, opens_on=opens_on)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 4), ("verse", 12)))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert evidence["opens_on_quarter"] == pytest.approx(opens_on, abs=0.15)
    assert [bar.number for bar in found.bars] == list(range(1, 17))
    assert [bar.downbeat for bar in found.bars[1:]] == pytest.approx(
        [bar_line(n, opens_on=opens_on) for n in range(1, 16)], abs=FRAME
    )
    assert found.bars[0].downbeat == 0
    verse = found.sections[1]
    assert verse.name == "verse" and verse.confirmed
    assert verse.start == pytest.approx(bar_line(4, opens_on=opens_on), abs=FRAME)


def test_the_bars_fall_on_the_beats_the_song_plays_not_on_the_scores_clock(
    tmp_path: Path,
) -> None:
    tune = melody(32)
    # Over a minute the written 120 would end a third of a second early.
    play(tmp_path / "song.wav", tune, 119.4)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 32),))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert found.bars[-1].downbeat == pytest.approx(bar_line(31, 119.4), abs=FRAME)


def test_a_section_after_bars_the_song_skipped_moves_with_them(tmp_path: Path) -> None:
    tune = melody(36)
    # The song plays the middle section two bars short.
    play(tmp_path / "song.wav", tune[:18] + tune[20:])
    abc = write_score(
        tmp_path / "song.abc", tune, sections=(("intro", 12), ("verse", 8), ("chorus", 16))
    )

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert [(s.name, s.confirmed) for s in found.sections] == [
        ("intro", True),
        ("verse", True),
        ("chorus", True),
    ]
    assert found.sections[2].start == pytest.approx(bar_line(18), abs=FRAME)
    assert found.sections[2].end == pytest.approx(bar_line(34), abs=0.05)


def test_a_section_whose_notes_are_not_heard_is_not_confirmed(tmp_path: Path) -> None:
    tune = melody(32)
    play(tmp_path / "song.wav", tune[:24] + melody(8, seed=7))
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 24), ("outro", 8)))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert [s.confirmed for s in found.sections] == [True, False]


def test_a_section_without_a_tune_starts_where_the_one_before_it_ends(tmp_path: Path) -> None:
    tune = melody(24)
    play(tmp_path / "song.wav", tune)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))
    abc.write_text(abc.read_text() + block("breakdown", "Z8|", "Z8|"))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert found.sections[1].confirmed
    assert found.sections[1].start == pytest.approx(bar_line(16), abs=FRAME)


def test_a_song_read_at_twice_the_scores_tempo_holds_twice_the_beats_in_a_bar(
    tmp_path: Path,
) -> None:
    tune = melody(16)
    # The score writes at 60 what the drums play at 120: its notes are half as long.
    play(tmp_path / "song.wav", tune)
    halves = [
        "".join(f"{note}4" for note in first + second)
        for first, second in zip(tune[::2], tune[1::2], strict=True)
    ]
    path = tmp_path / "song.abc"
    path.write_text(score(block("intro", "Z8|", "|".join(halves) + "|"), tempo="1/4=60"))

    found, evidence = build_song_map(tmp_path / "song.wav", path)

    assert found is not None and found.source == "score", evidence
    assert evidence["beats_per_written_beat"] == 2
    assert found.bars[1].downbeat == pytest.approx(4, abs=FRAME)


def test_the_bars_of_a_cut_song_stop_where_the_audio_does(tmp_path: Path) -> None:
    tune = melody(16)
    play(tmp_path / "song.wav", tune, seconds=23)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 8), ("verse", 8)))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert len(found.bars) == 12
    assert found.sections[-1].end == pytest.approx(23, abs=0.01)


def _measured_only(tmp_path: Path, abc: Path, *, looped: bool = False) -> str:
    found, evidence = build_song_map(tmp_path / "song.wav", abc, looped=looped)

    assert found is not None and found.source == "measured"
    assert found.sections == () and found.bars == () and found.metre is None
    assert found.beats
    return evidence["reason"]


def test_another_songs_score_at_the_same_tempo_and_length_is_refused(tmp_path: Path) -> None:
    play(tmp_path / "song.wav", melody(32))
    abc = write_score(tmp_path / "song.abc", melody(32, seed=2), sections=(("intro", 32),))

    assert _measured_only(tmp_path, abc) == "the song does not play the score's notes"


_CHORDS = ["C", "F", "G", "Am"] * 8


def test_chords_settle_a_tune_that_comes_round_twice_a_bar(tmp_path: Path) -> None:
    tune = riff(32)
    play(tmp_path / "song.wav", tune, opens_on=1.0, chords=_CHORDS)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 32),), chords=_CHORDS)

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert evidence["stands_out"] < 1.2
    assert found is not None and found.source == "score", evidence
    assert found.bars[1].downbeat == pytest.approx(bar_line(1, opens_on=1.0), abs=FRAME)


def test_a_tune_that_comes_round_twice_a_bar_is_not_placed_without_its_chords(
    tmp_path: Path,
) -> None:
    tune = riff(32)
    play(tmp_path / "song.wav", tune, opens_on=1.0, chords=_CHORDS)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 32),))

    assert _measured_only(tmp_path, abc) == "the score's notes do not settle where its bars fall"


def test_beats_too_faint_to_read_come_from_a_score_the_notes_bear_out(tmp_path: Path) -> None:
    tune = melody(16)
    # Drums as loud between the beats as on them say nothing of where the beat is.
    play(tmp_path / "song.wav", tune, off_beats=1.0)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert build_song_map(tmp_path / "song.wav", None)[0] is None
    assert found is not None and found.beats_from == "score", evidence
    assert found.beats[:4] == pytest.approx((0.5, 1, 1.5, 2), abs=FRAME)
    assert found.bars[1].downbeat == pytest.approx(2, abs=FRAME)


def test_the_notes_give_the_cut_bar_lines_without_drums(tmp_path: Path) -> None:
    tune = melody(16)
    audio = tmp_path / "song.wav"
    play(audio, tune, drums=0.0)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))
    record = tmp_path / "song_map_v0.json"

    record_song_map(audio, abc, record)

    lines = confirmed_bar_lines(audio)
    assert lines
    assert lines[0] == pytest.approx(2, abs=FRAME)
    assert "downbeats_heard_share" in json.loads(record.read_text())["evidence"]


def test_the_map_records_how_often_the_reader_heard_the_same_downbeat(tmp_path: Path) -> None:
    tune = melody(16)
    audio = tmp_path / "song.wav"
    play(audio, tune)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))
    record = tmp_path / "song_map_v0.json"

    record_song_map(audio, abc, record)

    assert json.loads(record.read_text())["evidence"]["downbeats_heard_share"] >= 0.9


@pytest.mark.parametrize(("heavy", "confirmed"), [(0, True), (2, False)])
def test_the_bar_line_is_confirmed_only_where_the_kick_agrees(
    tmp_path: Path, heavy: int, confirmed: bool
) -> None:
    tune = melody(16)
    play(tmp_path / "song.wav", tune, heavy=heavy)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert found.beats_from == "audio"
    assert found.downbeat_confirmed is confirmed


def test_a_bar_line_between_the_beats_of_a_half_tempo_reader_is_a_written_beat(
    tmp_path: Path,
) -> None:
    tune = melody(32)
    # 178 a minute is read at 89, and a kick on two and four puts those beats there.
    play(tmp_path / "song.wav", tune, 178, kick_on=(1, 3), heavy=1)
    abc = write_score(tmp_path / "song.abc", tune, bpm=178, sections=(("intro", 32),))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert evidence["beats_per_written_beat"] == 0.5
    assert found.bars[1].downbeat == pytest.approx(bar_line(1, 178), abs=FRAME)
    # The reader's beat falls a written beat after the bar line.
    assert min(abs(beat - bar_line(1, 178) - 60 / 178) for beat in found.beats) < FRAME


def _read_half_a_beat_late(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the beat reader answer as one that took the off-beats for the beat."""
    grid_of, beats_in = song_map.beat_grid_of, song_map.beats_in

    def late_grid(mono: np.ndarray, attacks: np.ndarray):
        grid = grid_of(mono, attacks)
        return replace(grid, beats=grid.beats + grid.period / 2)

    def late_beats(mono: np.ndarray):
        beats, period = beats_in(mono)
        return tuple(beat + period / 2 for beat in beats), period

    monkeypatch.setattr(song_map, "beat_grid_of", late_grid)
    monkeypatch.setattr(song_map, "beats_in", late_beats)


def test_the_kick_and_the_notes_move_a_beat_read_half_a_beat_late(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tune = melody(16)
    play(tmp_path / "song.wav", tune)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))
    _read_half_a_beat_late(monkeypatch)

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.beats_from == "score", evidence
    assert found.bars[1].downbeat == pytest.approx(2, abs=FRAME)
    assert min(abs(beat - 2) for beat in found.beats) < FRAME
    assert evidence["downbeats_heard_share"] == 0


def test_a_beat_half_a_beat_off_stays_the_readers_when_the_kick_cannot_tell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tune = melody(16)
    # Loud enough between the beats that the kick favours neither, quiet enough to read a beat.
    play(tmp_path / "song.wav", tune, off_beats=0.6)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))
    _read_half_a_beat_late(monkeypatch)

    reason = _measured_only(tmp_path, abc)

    assert reason == "the score's bar line falls between the song's beats"


def test_a_tune_the_same_every_bar_keeps_its_bar_lines_without_numbers_or_sections(
    tmp_path: Path,
) -> None:
    tune = ["CEAD"] * 32
    play(tmp_path / "song.wav", tune, opens_on=1.0)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 8), ("verse", 24)))

    found, evidence = build_song_map(tmp_path / "song.wav", abc)

    assert found is not None and found.source == "score", evidence
    assert not found.bars_numbered
    assert found.sections == ()
    assert [bar.downbeat for bar in found.bars[1:4]] == pytest.approx(
        [bar_line(n, opens_on=1.0) for n in range(1, 4)], abs=FRAME
    )
    assert found.bars[-1].downbeat == pytest.approx(bar_line(31, opens_on=1.0), abs=FRAME)


def test_a_score_at_another_tempo_is_refused(tmp_path: Path) -> None:
    tune = melody(16)
    play(tmp_path / "song.wav", tune)
    abc = write_score(tmp_path / "song.abc", tune, bpm=97, sections=(("intro", 16),))

    assert _measured_only(tmp_path, abc) == "the score's tempo is not the song's"


def test_a_score_without_notes_cannot_be_placed(tmp_path: Path) -> None:
    play(tmp_path / "song.wav", melody(16))
    abc = tmp_path / "song.abc"
    abc.write_text(score(block("intro", "Z16|", "Z16|")))

    assert _measured_only(tmp_path, abc) == "the score has too few notes to place it by"


def test_a_score_that_changes_metre_is_not_laid(tmp_path: Path) -> None:
    play(tmp_path / "song.wav", melody(16))
    abc = tmp_path / "song.abc"
    abc.write_text(score("V: Vocal\nz32|\nM:3/4\nz24|z24|\n"))

    assert _measured_only(tmp_path, abc) == "the score changes metre"


def test_a_looped_song_keeps_no_bars_or_sections(tmp_path: Path) -> None:
    tune = melody(16)
    play(tmp_path / "song.wav", tune)
    abc = write_score(tmp_path / "song.abc", tune, sections=(("intro", 16),))

    reason = _measured_only(tmp_path, abc, looped=True)

    assert reason == "the song loops: its score covers only the first pass"


@pytest.mark.parametrize(
    ("content", "reason"),
    [(None, "no score"), (b"\xff\xfe garbage", "unreadable score"), (b"K:C\n", "unreadable score")],
    ids=["missing", "binary", "broken"],
)
def test_without_a_readable_score_the_map_is_the_measured_beats(
    tmp_path: Path, content: bytes | None, reason: str
) -> None:
    play(tmp_path / "song.wav", melody(10))
    abc = tmp_path / "song.abc"
    if content is not None:
        abc.write_bytes(content)

    assert _measured_only(tmp_path, abc) == reason


def test_a_song_with_no_beat_has_no_map(tmp_path: Path) -> None:
    _write_wav(tmp_path / "song.wav", np.sin(2 * np.pi * 220 * np.arange(20 * RATE) / RATE) / 4)

    found, evidence = build_song_map(tmp_path / "song.wav", None)

    assert found is None
    assert evidence["reason"].startswith("no clear beat in the audio: ")


def test_the_map_says_why_faint_drums_gave_no_beat(tmp_path: Path) -> None:
    _write_wav(tmp_path / "song.wav", _song(kicks=(0.1, 0.2), snare=0.0, chords=ROUND))

    found, evidence = build_song_map(tmp_path / "song.wav", None)

    assert found is None
    assert evidence["reason"].startswith("no clear beat in the audio: ")


@pytest.mark.parametrize("silent", [True, False], ids=["silent", "short"])
def test_silence_and_short_tracks_say_nothing_about_the_drums(tmp_path: Path, silent: bool) -> None:
    audio = np.zeros(10 * RATE) if silent else _song((0.7, 0.4), seconds=7)
    _write_wav(tmp_path / "song.wav", audio)

    found, evidence = build_song_map(tmp_path / "song.wav", None)

    assert found is None
    assert evidence["reason"] == "no clear beat in the audio"


def test_the_record_holds_the_map_as_plain_data_and_how_it_was_checked(tmp_path: Path) -> None:
    tune = melody(12)
    play(tmp_path / "song.wav", tune)
    abc = write_score(tmp_path / "song.abc", tune)

    record_song_map(tmp_path / "song.wav", abc, tmp_path / "map.json")

    saved = json.loads((tmp_path / "map.json").read_text())
    assert saved["audio"] == "song.wav" and saved["score"] == "song.abc"
    assert saved["map"]["bars"][4] == {
        "number": 5,
        "downbeat": pytest.approx(8, abs=FRAME),
        "metre": "4/4",
    }
    assert saved["map"]["sections"][1]["name"] == "verse"
    assert saved["map"]["sections"][1]["confirmed"] is True
    assert saved["evidence"]["source"] == "score"


def test_a_map_that_cannot_be_made_never_raises(tmp_path: Path) -> None:
    record_song_map(tmp_path / "gone.wav", None, tmp_path / "no" / "such" / "map.json")

    assert not (tmp_path / "no").exists()

"""The bench that says what an effect costs, and the one place an effect declares it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from scripts import effects_bench
from scripts.effects_bench import Bench, measured, table, too_much

from immich_memories import generate_dynamic
from immich_memories.analysis.dynamic import cost
from immich_memories.analysis.dynamic.cost import (
    EXTRA_SECONDS,
    LEVELS,
    LIGHT_MEMORY_MB,
    Level,
    level_of,
)
from immich_memories.processing.group_grids import KINDS
from immich_memories.route_map.pace import MAP_SECONDS

REPOSITORY = Path(effects_bench.__file__).resolve().parents[1]


def test_every_effect_says_what_it_costs_and_can_be_measured():
    effects = set(generate_dynamic._DRAWERS) | generate_dynamic._JOINS

    assert set(LEVELS) == effects
    assert set(EXTRA_SECONDS) == effects
    assert set(effects_bench.SAMPLES) == effects


def test_the_bench_plays_five_frames_and_holds_the_photo(tmp_path):
    files = sorted(effects_bench.PICTURES.glob("*.jpg"))[:6]
    bench = Bench({path.stem: path for path in files}, (320, 180), False, False, tmp_path)
    assert measured("burst", bench)["film_seconds"] == pytest.approx(1.7, abs=0.05)


@pytest.mark.parametrize("canvas", [(320, 180), (180, 320)])
def test_the_bench_draws_both_photos_of_a_pair(tmp_path, canvas, monkeypatch):
    # WHY: use small fixtures for the real sample.
    monkeypatch.setattr(effects_bench, "_PHOTO_SIDE", 640)
    monkeypatch.setitem(effects_bench.SIZES, "small", canvas)
    effects_bench.phone_pictures(4, tmp_path)
    _, (effect, count) = effects_bench.what_to_measure(["split"], [9, 12])
    task = {
        "effect": effect,
        "count": count,
        "size": "small",
        "hdr": False,
        "cpu": True,
        "between": (),
    }
    row = effects_bench._run_task(task, tmp_path)
    assert row["film_seconds"] == pytest.approx(6, abs=0.05)


def test_the_bench_draws_six_insets_in_one_window(tmp_path):
    files = sorted(effects_bench.PICTURES.glob("*.jpg"))[:7]
    bench = Bench({path.stem: path for path in files}, (320, 180), True, False, tmp_path)
    assert measured("inset_burst", bench)["film_seconds"] == pytest.approx(6, abs=0.05)


def test_the_bench_moves_one_photo_in_depth(tmp_path):
    picture = next(effects_bench.PICTURES.glob("*.jpg"))
    bench = Bench({"still": picture}, (320, 180), True, False, tmp_path)
    assert effects_bench.what_to_measure(["parallax"], [2, 6])[1:] == [("parallax", ("photo",))]
    assert measured("parallax", bench)["film_seconds"] == pytest.approx(3.0, abs=0.05)
    assert level_of("parallax") is Level.LIGHT


def test_the_bench_holds_a_silent_live_photo_then_plays_its_three_seconds(tmp_path):
    picture = next(effects_bench.PICTURES.glob("*.jpg"))
    bench = Bench({"live": picture}, (320, 180), False, False, tmp_path, (effects_bench.VIDEO,))
    effects_bench._two_shots(bench)
    assert measured("live_hold", bench)["film_seconds"] == pytest.approx(4.2, abs=0.05)


def test_the_bench_draws_a_stack_of_seven_prints_in_hdr(tmp_path):
    files = sorted(effects_bench.PICTURES.glob("*.jpg"))[:7]
    bench = Bench({path.stem: path for path in files}, (320, 180), True, False, tmp_path)
    assert measured("stack", bench)["film_seconds"] == pytest.approx(6.0, abs=0.05)


@pytest.mark.parametrize("kind", [kind for kind in KINDS if EXTRA_SECONDS[kind][0] > 15])
def test_groups_above_fifteen_seconds_are_heavy_only_in_4k(kind):
    assert level_of(kind) < Level.HEAVY
    assert level_of(kind, in_4k=True) is Level.HEAVY


def test_the_bench_measures_films_of_every_shape(tmp_path):
    assert {effects_bench._shape(size) for size in effects_bench.SIZES.values()} == {
        "landscape",
        "portrait",
        "square",
    }
    pictures = {path.stem: path for path in sorted(effects_bench.PICTURES.glob("*.jpg"))[:1]}
    square = effects_bench.SIZES["1080p-square"]

    film = effects_bench._photo(Bench(pictures, square, False, False, tmp_path))

    asked = [
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "json",
    ]
    probed = subprocess.run(["ffprobe", *asked, film], check=True, capture_output=True, text=True)
    [stream] = json.loads(probed.stdout)["streams"]
    assert (stream["width"], stream["height"]) == square


def test_every_join_is_measured_between_its_shots_and_beside_a_plain_cut_of_them():
    joins = generate_dynamic._JOINS

    asked = effects_bench.what_to_measure(sorted(joins), [6])

    assert set(effects_bench.BETWEEN) == joins
    for join in joins:
        pairs = [of for effect, of in asked if effect == join]
        assert pairs
        control = "plain cut (long)" if join in {"opening", "carry_on"} else effects_bench.CUT
        assert all((control, pair) in asked for pair in pairs)
    # What a row is compared with is measured before it.
    first = [effect for effect, _ in asked].index(sorted(joins)[0])
    assert {effect for effect, _ in asked[first:]} == joins


@pytest.mark.parametrize("effect", ["opening", "carry_on"])
def test_a_long_join_is_compared_to_a_cut_of_the_same_length(tmp_path, effect):
    photo, (control, shots), (join, pair) = effects_bench.what_to_measure([effect], [6])
    assert photo == (effects_bench.PLAIN, 1)
    assert shots == pair and join == effect
    pictures = {path.stem: path for path in sorted(effects_bench.PICTURES.glob("*.jpg"))[:2]}
    bench = Bench(pictures, (320, 180), False, False, tmp_path, pair)
    effects_bench._two_shots(bench)

    plain = measured(control, bench)

    assert plain["film_seconds"] == pytest.approx(32.0, abs=0.1)


@pytest.mark.parametrize("effect", [effects_bench.CUT, *effects_bench.BETWEEN])
def test_the_film_of_a_join_can_be_made(tmp_path, effect):
    pictures = {path.stem: path for path in sorted(effects_bench.PICTURES.glob("*.jpg"))[:2]}
    pair = effects_bench.BETWEEN.get(effect, ((effects_bench.PHOTO, effects_bench.VIDEO),))[-1]
    bench = Bench(pictures, (320, 180), False, False, tmp_path, pair)
    effects_bench._two_shots(bench)

    row = measured(effect, bench)

    # Eight shots one after the other: a join takes no time.
    shot = effects_bench.LONG_SHOTS.get(effect, effects_bench.SHOT_SECONDS)
    assert row["film_seconds"] == pytest.approx(8 * shot, abs=0.1)


def _row(**changes):
    row = {"effect": "wall", "pictures": 6, "size": "1080p", "hdr": False, "codec": "h264"}
    within = {"cpu_per_second": 2.0, "clock_per_second": 1.0}
    return row | within | {"memory_mb": LIGHT_MEMORY_MB} | changes


@pytest.mark.parametrize("opening_seconds", [32, 31])
def test_join_report_compares_only_films_of_the_same_length(
    tmp_path, monkeypatch, capsys, opening_seconds
):
    report = tmp_path / "bench.json"

    # WHY: use stable CPU times for the process that draws each sample.
    def sample(effect, *_args):
        cpu = {"plain cut": 1.0, "plain cut (long)": 1.5}.get(effect, 2.0)
        seconds = {"plain cut": 10.01, "plain cut (long)": 20.02}.get(effect, 25.09)
        return {
            "cpu_per_second": cpu,
            "clock_per_second": 1.0,
            "clock_seconds": seconds,
            "film_seconds": opening_seconds
            if effect == "opening"
            else (32 if effect in effects_bench.LONG_SHOTS else 16),
            "memory_mb": 100,
            "codec": "h264",
        }

    monkeypatch.setattr(effects_bench, "_in_a_process", sample)
    # WHY: supply the command line the Makefile would give the script.
    args = ["--cpu", "--sizes", "1080p", "--colours", "sdr", "--pictures", "2"]
    args += ["--effects", "whip", "opening", "carry_on", "--json", str(report)]
    monkeypatch.setattr(sys, "argv", ["effects_bench.py", *args])

    if opening_seconds != 32:
        with pytest.raises(RuntimeError, match="opening.*length"):
            effects_bench.main()
        assert not report.exists()
        return

    assert effects_bench.main() == 0

    rows = json.loads(report.read_text())["rows"]
    assert {row["effect"]: row["over_a_cut"] for row in rows if "over_a_cut" in row} == {
        "whip": 1.0,
        "opening": 0.5,
        "carry_on": 0.5,
    }
    assert {
        row["effect"]: row["clock_over_cut_seconds"] for row in rows if "over_a_cut" in row
    } == {
        "whip": 15.08,
        "opening": 5.07,
        "carry_on": 5.07,
    }
    printed = capsys.readouterr().out
    assert "+15.08" in printed and "+5.07" in printed


def test_a_plain_cut_costlier_than_a_photo_is_still_only_a_control():
    cut = _row(effect=effects_bench.CUT, pictures=("video", "video"), cpu_per_second=4.0)
    photo = _row(effect=effects_bench.PLAIN)

    assert not too_much(cut, photo)


_LIGHT, _MEDIUM = (Level.LIGHT, Level.LIGHT), (Level.MEDIUM, Level.HEAVY)
_HEAVY = (Level.HEAVY, Level.HEAVY)


@pytest.mark.parametrize(
    ("declared", "changes", "marked"),
    [
        (_LIGHT, {}, False),
        (_LIGHT, {"cpu_per_second": 2.1}, True),
        (_LIGHT, {"memory_mb": LIGHT_MEMORY_MB + 1, "hdr": True}, True),
        # The memory is for full HD, and a heavy effect promises nothing.
        (_LIGHT, {"memory_mb": 3000, "size": "4k"}, False),
        (_LIGHT, {"cpu_per_second": 2.1, "size": "4k-portrait"}, True),
        (_HEAVY, {"cpu_per_second": 99.0}, False),
        (_MEDIUM, {"cpu_per_second": 3.9}, False),
        (_MEDIUM, {"cpu_per_second": 4.1}, True),
        (_MEDIUM, {"cpu_per_second": 99.0, "size": "4k"}, False),
    ],
)
def test_an_effect_that_takes_more_than_its_level_says_is_marked(
    monkeypatch, declared, changes, marked
):
    monkeypatch.setattr(cost, "LEVELS", {"wall": declared})
    row, photo = _row(**changes), _row(effect=effects_bench.PLAIN)

    assert too_much(row, photo) is marked
    assert ("MORE THAN" in table([row | {"too_much": too_much(row, photo)}])) is marked


def test_a_drawing_is_measured_by_the_film_it_makes(tmp_path, monkeypatch):
    def grey(bench: Bench):
        film = bench.folder / "film.mp4"
        source = "color=gray:s={}x{}:r=25:d=2".format(*bench.canvas)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, film], check=True)
        return film

    monkeypatch.setitem(effects_bench.SAMPLES, "grey", grey)

    row = measured("grey", Bench({}, (320, 180), False, False, tmp_path))

    assert row["film_seconds"] == 2.0
    assert row["cpu_per_second"] > 0
    assert row["clock_seconds"] > 0
    assert str(row["codec"]).startswith("h264")


def test_memory_is_what_a_process_and_its_children_hold_now_not_what_their_parent_once_did():
    # On Linux a process starts with its parent's peak: counted that way, each drawing had the
    # bench's own test pictures on top.
    hold = (
        "import sys, time; kept = bytearray(b'x' * {} * 2**20); print(flush=True); time.sleep(60)"
    )
    parent = (
        "import subprocess, sys; "
        f"child = subprocess.Popen([sys.executable, '-c', {hold.format(60)!r}]); " + hold.format(40)
    )
    once = bytearray(b"x" * 300 * 2**20)
    del once
    with subprocess.Popen([sys.executable, "-c", parent], stdout=subprocess.PIPE) as process:
        process.stdout.readline()
        process.stdout.readline()
        held = effects_bench._memory(process.pid)
        subprocess.run(["pkill", "-P", str(process.pid)], check=True)
        process.kill()

    assert 100 < held < 250


def test_the_table_says_what_an_effect_costs_a_film_that_draws_it_twice():
    rows = [_row(effect=effects_bench.PLAIN), _row(cpu_per_second=1.3)]

    photo, wall = table([row | {"too_much": False} for row in rows]).splitlines()[1:]

    assert photo.split()[-5:-3] == ["2.00", "2.00"]
    assert wall.split()[-5:-3] == ["1.30", "2.60"]


def test_the_bench_never_touches_the_accounts_home(tmp_path):
    (account := tmp_path / "account").mkdir()
    inside = (
        "import json, os; from scripts.effects_bench import sealed, _machine\n"
        "with sealed():\n"
        "    _machine(True)\n"
        "    from pathlib import Path\n"
        "    from immich_memories.config.loader import Config\n"
        "    print(json.dumps([str(Path.home()), Config().chosen_tier]))\n"
        "print(json.dumps([os.environ['HOME'], os.environ['IMMICH_MEMORIES_TIER']]))"
    )
    env = os.environ | {"HOME": str(account), "IMMICH_MEMORIES_TIER": "basic"}

    done = subprocess.run(
        [sys.executable, "-c", inside], env=env, cwd=REPOSITORY, capture_output=True, text=True
    )

    assert done.returncode == 0, done.stderr
    (home, tier), after = map(json.loads, done.stdout.splitlines()[-2:])
    assert home != str(account) and not Path(home).exists()
    assert tier is None
    assert after == [str(account), "basic"]
    assert not list(account.iterdir())


def test_a_route_map_is_measured_once_and_can_be_drawn(tmp_path):
    asked = effects_bench.what_to_measure(["route-above", "route-tilted"], [6, 10])
    assert asked[1:] == [("route-above", 0), ("route-tilted", 0)]

    for effect in effects_bench.ROUTES:
        folder = tmp_path / effect
        folder.mkdir()
        row = measured(effect, Bench({}, (320, 180), False, False, folder))
        assert row["film_seconds"] == pytest.approx(MAP_SECONDS, abs=0.1)

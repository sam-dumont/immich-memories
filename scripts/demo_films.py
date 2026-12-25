"""The docs' view of the recorded films: one poster each and the numbers behind each cut.

Reads `tests/e2e/fixtures/recordings/<memory type>/` (the decisions of one real run, kept by
`scripts/record_demo_runs.py`) and `docs-site/static/demo/films/<memory type>.mp4` (the film
rendered from them), and writes:

- `docs-site/static/img/films/<memory type>.jpg`, a poster frame, which is also the page's
  social preview;
- `docs-site/src/data/recorded-films.json`, what the pool-to-film panel shows: how many
  pictures the run read, the moments and stories it saw, what it kept, and why it left the
  rest out.

Nothing here runs a model: rerun it after a new recording or a new render.
"""

from __future__ import annotations

import itertools
import json
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RECORDINGS = ROOT / "tests" / "e2e" / "fixtures" / "recordings"
FILMS = ROOT / "docs-site" / "static" / "demo" / "films"
POSTERS = ROOT / "docs-site" / "static" / "img" / "films"
DATA = ROOT / "docs-site" / "src" / "data" / "recorded-films.json"

# The order the memory types page lists them in.
ORDER = (
    "monthly_highlights",
    "year_in_review",
    "season",
    "person_spotlight",
    "multi_person",
    "on_this_day",
    "holiday",
    "trip",
    "album",
    "special_day",
)
# Frames looked at a second, the contrast under which one is a fade, and the difference under
# which two show the same picture (grey levels, 0-255).
SAMPLES = 4
FLAT = 25
SAME = 24
# A photo always moves a little; under this a frame is a town's name on its map, held or barely
# moving. The first tile may show one, the others go to pictures.
HELD = 1.5
# The opening title and the closing fade, which no poster shows.
TITLE_SECONDS = 3.0
ENDING_SECONDS = 3.0
# The reasons the panel names; the rest are summed as "other reasons".
TOP_REASONS = 3


def _seconds(film: Path) -> float:
    out = subprocess.run(  # noqa: S603, S607 - our own film, fixed argv
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(film)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return round(float(out), 1)


def _frame(film: Path, at: float, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(  # noqa: S603, S607 - our own film, fixed argv
        ["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(film),
         "-frames:v", "1", "-q:v", "4", str(target)],
        check=True,
    )  # fmt: skip


def _still_moments(film: Path, seconds: float, count: int) -> list[float]:
    """`count` seconds spread over the film, each on a picture that is standing still.

    Read from the film, not from `runs story`: its times leave out the maps between towns and
    what the beat moved, so on a trip they fall in a dissolve or on a map in flight.
    """
    import numpy as np

    width, height = 64, 36
    raw = subprocess.run(  # noqa: S603, S607 - our own film, fixed argv
        ["ffmpeg", "-v", "error", "-i", str(film), "-vf",
         f"fps={SAMPLES},scale={width}:{height},format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout  # fmt: skip
    frames = np.frombuffer(raw, np.uint8).reshape(-1, height, width).astype(np.float32)
    moved = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    # A frame moves as much as the livelier of its two neighbours says.
    motion = np.maximum(np.append(moved, moved[-1]), np.append(moved[0], moved))
    motion[frames.std(axis=(1, 2)) < FLAT] = np.inf
    edges = np.linspace(TITLE_SECONDS, seconds - ENDING_SECONDS, count + 1)
    picks: list[int] = []
    for start, end in itertools.pairwise(edges):
        window = np.arange(int(start * SAMPLES), min(int(end * SAMPLES), len(frames)))
        cost = motion[window].copy()
        if picks:
            cost[cost < HELD] = np.inf
        for pick in picks:
            cost[np.abs(frames[window] - frames[pick]).mean(axis=(1, 2)) < SAME] = np.inf
        picks.append(int(window[int(cost.argmin())]))
    return [pick / SAMPLES for pick in picks]


# The contact sheet's (columns, rows), by how many shots the film has at least.
_GRIDS = ((6, (3, 2)), (4, (2, 2)), (2, (2, 1)), (1, (1, 1)))
TILE = (426, 240)


def _grid(shots: int) -> tuple[int, int]:
    return next(grid for least, grid in _GRIDS if shots >= least)


def _poster(film: Path, shots: int, seconds: float, target: Path) -> None:
    """A contact sheet of the film: frames from different shots, spread across it.

    It shows what the run made of the period at a glance (many moments, one film) where a
    single frame would make one face stand for the whole film.
    """
    from PIL import Image, ImageOps

    columns, rows = _grid(shots)
    picks = _still_moments(film, seconds, columns * rows)
    sheet = Image.new("RGB", (columns * TILE[0], rows * TILE[1]), "black")
    with tempfile.TemporaryDirectory() as scratch:
        for n, at in enumerate(picks):
            frame = Path(scratch) / f"{n}.jpg"
            _frame(film, at, frame)
            tile = ImageOps.fit(Image.open(frame).convert("RGB"), TILE)
            sheet.paste(tile, ((n % columns) * TILE[0], (n // columns) * TILE[1]))
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, quality=85)


def _reasons(left_out: dict[str, Any]) -> list[dict[str, Any]]:
    """Left-out pictures by reason, the commonest first; the tail summed."""
    counts = Counter(str(reason).split(":")[0].strip() for reason in left_out.values())
    top = [{"reason": reason, "pictures": n} for reason, n in counts.most_common(TOP_REASONS)]
    rest = sum(counts.values()) - sum(row["pictures"] for row in top)
    return top + ([{"reason": "other reasons", "pictures": rest}] if rest else [])


def film_facts(name: str) -> dict[str, Any] | None:
    folder = RECORDINGS / name
    film = FILMS / f"{name}.mp4"
    if not (folder / "plan.json").is_file() or not film.is_file():
        return None
    plan = json.loads((folder / "plan.json").read_text())
    trace = json.loads((folder / "selection-trace.json").read_text())
    run = json.loads((folder / "run.json").read_text())
    projection = json.loads((folder / "render-projection.json").read_text())
    eligibility = next(p for p in trace["editorial_passes"] if p["name"] == "source-eligibility")
    seconds = _seconds(film)
    _poster(film, len(projection["selected_ids"]), seconds, POSTERS / f"{name}.jpg")
    return {
        "memory_type": name,
        "title": run.get("title"),
        "arguments": run["arguments"],
        "film": f"/demo/films/{name}.mp4",
        "poster": f"/img/films/{name}.jpg",
        "seconds": seconds,
        "read": len(eligibility["kept_ids"]),
        "moments": plan.get("families", {}).get("episodes_before"),
        "stories": len(plan.get("chapters", [])),
        "kept": len(projection["selected_ids"]),
        "left_out": _reasons(plan.get("left_out", {})),
    }


def main() -> None:
    rows = [facts for name in ORDER if (facts := film_facts(name)) is not None]
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(rows)} films: {DATA.relative_to(ROOT)} and {len(rows)} posters")


if __name__ == "__main__":
    main()

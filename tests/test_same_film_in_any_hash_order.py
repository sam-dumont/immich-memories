"""The same pictures give the same film, whatever order Python keeps a set in.

Python orders a set of names differently in every process. A plan that reads one without an order of
its own then changes from run to run, so this plans the same busy day in two processes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from tests.editorial_film_fixtures import Day, film_source
from tests.test_editorial_depth_fill import _run

DAY = date(2030, 5, 12)


def _planned(folder: Path) -> list[dict]:
    """Busy days with several pictures in the same second, as a burst or two cameras give."""
    plans = []
    for number, (pictures, at_once) in enumerate(((36, 3), (48, 4), (60, 5), (40, 2))):
        source = film_source(
            folder / str(number),
            [Day(DAY, "Show jumping", moments=2, starred_moments=frozenset({1}))],
            seconds=70,
            span=(DAY, DAY),
            product="special_day",
            pictures=pictures,
            at_once=at_once,
            picture_gap=timedelta(seconds=50),
        )
        plans.append(_run(source))
    return plans


def test_a_day_gives_the_same_plan_under_two_hash_seeds(tmp_path):
    code = (
        "import json, pathlib, sys; from tests.test_same_film_in_any_hash_order import _planned; "
        "print(json.dumps([[c['asset_id'] for c in plan['carriers']] "
        "for plan in _planned(pathlib.Path(sys.argv[1]))]))"
    )
    films = [
        json.loads(
            subprocess.run(
                [sys.executable, "-c", code, str(tmp_path / seed)],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
                cwd=Path(__file__).parents[1],
                env={**os.environ, "PYTHONHASHSEED": seed},
            ).stdout.splitlines()[-1]
        )
        for seed in ("0", "1")
    ]
    assert all(films[0])
    assert films[0] == films[1]

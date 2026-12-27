"""Make one track with ACE Music V1 Flash. Runs in the Flash environment, not the app's.

`python -I flash_worker.py RESULT.json` reads one JSON request on stdin and writes the result to
RESULT.json. It imports `acemusic` (installed by `make install-flash`) and nothing from the app,
so the app's Python and Flash's newer Transformers stack never share an interpreter.

Flash plans a song before it writes it: a plan pass (a few seconds with the models loaded) gives
its tempo, the worker moves that tempo into the mood's band, and the song is then generated with
the tempo pinned. A tempo already inside the band is pinned as Flash wrote it.

A film shaped to its song takes two runs (`flash_shape`): `score_only` returns Flash's score
without music, and `score` plays a given one.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path

# Flash's own option names, as `acemusic.options.validate_options` reads them. `abc` has Flash
# write a score before the music, which then follows it (`audio/song_map.py` reads it).
_SONG = {"abc": True, "cfg_scale": 1, "fixed_window": True, "streaming": True}


def clamp(planned: float, band: tuple[int, int]) -> int:
    low, high = band
    return int(round(min(max(planned, low), high)))


def _models_arguments(request: dict) -> argparse.Namespace:
    from acemusic.backend import add_model_arguments

    parser = argparse.ArgumentParser()
    add_model_arguments(parser)
    argv = ["--models", request["models"]]
    if request["staged"]:
        argv.append("--staged")
    # Flash's own plan for this host (`flash_plan`). On NVIDIA that is the captured-graph
    # runtime, which loads the folder it is given; MLX picks its folder from --bits.
    if request["runtime"] == "nanovllm":
        argv += ["--lm-backend", "nanovllm"]
        if request["language_model"] != "lm":
            argv += ["--target", str(Path(request["models"]) / request["language_model"])]
    elif request["bits"]:
        argv += ["--bits", str(request["bits"])]
    return parser.parse_args(argv)


def _use_a_c_compiler() -> None:
    """Point Triton at the `cc` wrapper `install_flash.sh` left beside this Python, if needed.

    Triton's build looks at `$CC`, then `gcc`, then `clang`, and never `cc`.
    """
    if os.environ.get("CC") or any(shutil.which(name) for name in ("gcc", "clang")):
        return
    wrapper = Path(sys.executable).parent / "cc"
    if wrapper.is_file():
        os.environ["CC"] = str(wrapper)


def _plan_bpm(pipeline, root: Path, options: dict) -> float:
    """Flash's own tempo for this caption, key and seed, without writing any music."""
    from acemusic.options import validate_options
    from acemusic.session import Session

    # No score here: this pass only reads the tempo.
    session = Session(root, validate_options(options | {"music": False, "abc": False}))
    pipeline.run(session)
    if session.status != "complete":
        raise RuntimeError(f"Flash planning {session.status}: {_last_error(session)}")
    planned = ((session.state or {}).get("metadata") or {}).get("bpm")
    if planned is None:
        raise RuntimeError("Flash did not plan a tempo")
    return float(planned)


def _last_error(session) -> str:
    return next(
        (e.get("message", "") for e in reversed(session.events) if e.get("event") == "error"), ""
    )


def _complete(pipeline, session):
    pipeline.run(session)
    if session.status != "complete":
        raise RuntimeError(f"Flash generation {session.status}: {_last_error(session)}")
    return session


def generate(request: dict) -> dict:
    from acemusic.audio_output import committed_pcm, write_wav
    from acemusic.backend import worker_commands
    from acemusic.options import validate_options
    from acemusic.pipeline import Pipeline
    from acemusic.session import Session

    band = (int(request["bpm_band"][0]), int(request["bpm_band"][1]))
    options = _SONG | {
        "caption": request["caption"],
        "lyrics": "",
        # One seed for the plan pass and the song, or the song would plan something else.
        "seed": request["seed"] if request["seed"] is not None else secrets.randbits(31),
        "duration": request["duration"],
        "keyscale": request["keyscale"],
        "timesignature": request["timesignature"],
    }
    started = time.monotonic()
    # The memory switches of a small card are environment variables the model workers read.
    os.environ.update(request["env"])
    _use_a_c_compiler()
    with tempfile.TemporaryDirectory(prefix="flash-session-") as scratch:
        root = Path(scratch)
        logs = root / "logs"
        logs.mkdir()
        pipeline = Pipeline(
            worker_commands(_models_arguments(request)), logs, staged=request["staged"], quiet=True
        )
        try:
            # A take from a given score already has its tempo.
            planned = request.get("bpm") or _plan_bpm(pipeline, root, options)
            bpm = clamp(planned, band)
            if request.get("score_only"):
                session = _complete(
                    pipeline,
                    Session(root, validate_options(options | {"music": False, "bpm": bpm})),
                )
                score = (session.state or {}).get("abc") or ""
                return {"abc": str(score), "planned_bpm": planned, "bpm": bpm}
            given = {"score": request["score"]} if request.get("score") else {}
            song = options | given | {"music": True, "bpm": bpm}
            session = _complete(pipeline, Session(root, validate_options(song)))
            audio = committed_pcm(session.pcm)
            if not len(audio):
                raise RuntimeError("Flash produced no audio")
            output = Path(request["output"])
            write_wav(audio, output)
            metadata = (session.state or {}).get("metadata") or {}
            score = (session.state or {}).get("abc") or ""
        finally:
            pipeline.close()
    return {
        "audio_path": str(output),
        "seconds": len(audio) / 48000,
        "planned_bpm": planned,
        "bpm": bpm,
        "planned_caption": str(metadata.get("caption") or ""),
        "abc": str(score),
        "wall_seconds": round(time.monotonic() - started, 1),
    }


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(generate(json.load(sys.stdin))))

"""Build maps.json from the tracks and matching .abc scores in each mood folder."""

from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from immich_memories.audio.song_map import SongMap, build_song_map

# The same audio formats as the bundled music reader.
_SUFFIXES = (".opus", ".mp3", ".m4a", ".flac", ".ogg", ".wav")


def _refusal(song: SongMap | None, evidence: dict[str, Any]) -> str:
    if not song or song.source != "score" or not song.bars or not song.sections:
        return evidence["reason"] or "missing bars or sections"
    if not (song.downbeat_confirmed or song.notes_settle_bar):
        return evidence["reason"] or "unconfirmed bar lines"
    share = evidence["downbeats_heard_share"]
    if share < 0.9:
        return f"downbeats_heard_share={share}"
    return ""


def _archive(root: Path, tracks: list[str], destination: Path) -> None:
    with tarfile.open(destination, "w") as archive:
        for name in sorted([*tracks, "styles.json", "LICENSE-MUSIC", "maps.json"]):
            path = root / name
            # Fresh headers keep the local owner, permissions and times out of the digest.
            info = tarfile.TarInfo(f"music-v6/{name}")
            info.size = path.stat().st_size
            with path.open("rb") as source:
                archive.addfile(info, source)
    with destination.open("rb") as bundle:
        print(hashlib.file_digest(bundle, "sha256").hexdigest())


def main() -> int:
    """Report each refused song and build the library when all required maps pass."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library_dir", metavar="LIBRARY_DIR", type=Path)
    parser.add_argument("--tar", metavar="OUT.tar", type=Path, help="pack the music-v6 archive")
    parser.add_argument("--partial", action="store_true", help="omit refused tracks and carry on")
    args = parser.parse_args()
    root: Path = args.library_dir
    tracks = {}
    refused = False
    for track in sorted(root.glob("*/*")):
        if track.suffix.lower() not in _SUFFIXES or not track.is_file():
            continue
        name = track.relative_to(root).as_posix()
        score = track.with_suffix(".abc")
        song, evidence = build_song_map(track, score)
        reason = _refusal(song, evidence) if score.is_file() else "no score"
        if reason:
            print(f"{name}: {reason}")
            refused = True
        elif song:
            tracks[name] = asdict(song)

    if refused and not args.partial:
        return 1
    (root / "maps.json").write_text(json.dumps({"tracks": tracks}) + "\n", encoding="utf-8")
    if args.tar:
        _archive(root, list(tracks), args.tar)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

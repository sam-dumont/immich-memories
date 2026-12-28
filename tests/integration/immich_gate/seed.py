"""Seed an empty Immich with the gate library, then write the config the gate runs with.

    uv run python -m tests.integration.immich_gate.seed --url http://127.0.0.1:2299 \
        --media .immich-gate/media --home .immich-gate/home

Talks to Immich over plain HTTP and never through the product's client: a
product bug must fail a gate test, not the seeding. Exits non-zero, with the
reason, when Immich does not answer within ``--timeout`` seconds -- the gate
fails, it never skips.

What it leaves behind, all of it public or synthetic:

* an admin, and an API key with every permission
* the July 2025 fixture month (over a thousand pictures and clips) with places, favourites
  and three people tagged by hand at the face boxes the fixture pins (no machine learning runs)
* the busiest July day again in 2024, and 25 December in 2024 and 2025, so on this day and a
  named holiday have a second year to look back on
* one album per shipped story, and ``BULK_ALBUM`` holding the paging set
* ``<home>/.immich-memories/config.yaml``: rules reader, metadata-only
  preparation, no hardware, no music, nothing outside this Immich
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

from tests.e2e.fake_library import CAST, STORIES, carriers_of
from tests.integration.immich_gate import media

ADMIN_EMAIL = "gate@example.invalid"
ADMIN_PASSWORD = "immich-gate-password"  # noqa: S105 -- throwaway CI stack
DEVICE_ID = "immich-gate-seed"
HOME_LATITUDE, HOME_LONGITUDE = 50.8417, 4.3624

_UPLOAD_WORKERS = 8
_QUEUE_TIMEOUT = 300.0


class SeedError(RuntimeError):
    """Seeding could not finish; the gate must fail."""


def wait_for_immich(url: str, timeout: float) -> None:
    """Return once ``/api/server/ping`` answers ``pong``, or raise after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    last = "no answer yet"
    while time.monotonic() < deadline:
        try:
            response = httpx.get(f"{url}/api/server/ping", timeout=5.0)
            if response.status_code == 200 and response.json().get("res") == "pong":
                return
            last = f"HTTP {response.status_code}"
        except (httpx.HTTPError, ValueError) as exc:
            last = type(exc).__name__
        time.sleep(2)
    raise SeedError(f"Immich at {url} did not answer within {timeout:.0f}s ({last})")


def _checked(response: httpx.Response) -> Any:
    if response.status_code >= 400:
        raise SeedError(
            f"{response.request.method} {response.request.url.path} -> "
            f"{response.status_code}: {response.text[:500]}"
        )
    return response.json() if response.content else None


def admin_session(http: httpx.Client, email: str, password: str, *, name: str) -> str:
    """A logged-in admin's access token, signing the admin up first on a server that has none.

    ``http`` points at the server's ``/api``.
    """
    if not _checked(http.get("/server/config")).get("isInitialized"):
        _checked(
            http.post(
                "/auth/admin-sign-up", json={"email": email, "password": password, "name": name}
            )
        )
    login = _checked(http.post("/auth/login", json={"email": email, "password": password}))
    return login["accessToken"]


def create_api_key(http: httpx.Client, token: str, *, key_name: str) -> str:
    """An API key with every permission, made by the admin session ``token``."""
    key = _checked(
        http.post(
            "/api-keys",
            json={"name": key_name, "permissions": ["all"]},
            headers={"Authorization": f"Bearer {token}"},
        )
    )
    return key["secret"]


def _api_key(url: str) -> str:
    with httpx.Client(base_url=f"{url}/api", timeout=30.0) as http:
        token = admin_session(http, ADMIN_EMAIL, ADMIN_PASSWORD, name="Gate")
        return create_api_key(http, token, key_name="immich-gate")


class Seeder:
    """Everything after the API key, over one keep-alive client."""

    def __init__(
        self, url: str, api_key: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.http = httpx.Client(
            base_url=f"{url}/api",
            headers={"x-api-key": api_key},
            timeout=120.0,
            transport=transport,
        )
        self.major = int(_checked(self.http.get("/server/version"))["major"])

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        return _checked(self.http.request(method, path, **kwargs))

    def upload(self, gate_file: media.GateFile) -> str:
        created = gate_file.taken_at.isoformat()
        fields = {"fileCreatedAt": created, "fileModifiedAt": created}
        picture = gate_file.picture
        if picture is not None and picture.is_favorite:
            fields["isFavorite"] = "true"
        if self.major < 3:
            fields |= {"deviceId": DEVICE_ID, "deviceAssetId": f"gate-{gate_file.path.name}"}
        content_type = "video/mp4" if gate_file.path.suffix == ".mp4" else "image/jpeg"
        with gate_file.path.open("rb") as handle:
            answer = self.call(
                "POST",
                "/assets",
                data=fields,
                files={"assetData": (gate_file.path.name, handle, content_type)},
            )
        return answer["id"]

    def upload_all(self, files: list[media.GateFile]) -> list[str]:
        with ThreadPoolExecutor(max_workers=_UPLOAD_WORKERS) as pool:
            return list(pool.map(self.upload, files))

    def wait_for_queues(self, timeout: float = _QUEUE_TIMEOUT) -> None:
        """Wait until no Immich job is active or waiting, so reads see finished assets."""
        deadline = time.monotonic() + timeout
        busy: list[str] = []
        while time.monotonic() < deadline:
            queues = self.call("GET", "/queues")
            busy = [
                f"{queue['name']}={queue['statistics']['active'] + queue['statistics']['waiting']}"
                for queue in queues
                if queue["statistics"]["active"] + queue["statistics"]["waiting"] > 0
            ]
            if not busy:
                return
            time.sleep(2)
        raise SeedError(f"Immich jobs still running after {timeout:.0f}s: {', '.join(busy)}")

    def place(self, asset_ids: Iterable[str], files: list[media.GateFile]) -> None:
        for asset_id, gate_file in zip(asset_ids, files, strict=True):
            assert gate_file.picture is not None
            where = gate_file.picture.place
            if where is None:
                # The file holds no GPS, so Immich holds no place: never made up.
                continue
            self.call(
                "PUT",
                f"/assets/{asset_id}",
                json={"latitude": where.latitude, "longitude": where.longitude},
            )

    def tag_people(
        self,
        asset_ids: list[str],
        files: list[media.GateFile],
        birth_dates: dict[str, str] | None = None,
    ) -> dict[str, str]:
        """Create the cast and draw each face box the fixture pins, by hand.

        Returns each cast member's person id. ``birth_dates`` go on the people as Immich
        keeps them.
        """
        born = birth_dates or {}
        people = {
            name: self.call(
                "POST",
                "/people",
                json={"name": name} | ({"birthDate": born[name]} if name in born else {}),
            )["id"]
            for name in CAST
        }
        featured: set[str] = set()
        for asset_id, gate_file in zip(asset_ids, files, strict=True):
            picture = gate_file.picture
            assert picture is not None
            for face in picture.faces:
                name = face.person
                self.call(
                    "POST",
                    "/faces",
                    json={
                        "assetId": asset_id,
                        "personId": people[name],
                        "imageWidth": picture.width,
                        "imageHeight": picture.height,
                        "x": round(face.x * picture.width),
                        "y": round(face.y * picture.height),
                        "width": round(face.w * picture.width),
                        "height": round(face.h * picture.height),
                    },
                )
                if name not in featured:
                    featured.add(name)
                    self.call(
                        "PUT", f"/people/{people[name]}", json={"featureFaceAssetId": asset_id}
                    )
        return people

    def album(self, name: str, asset_ids: list[str]) -> str:
        album_id = self.call("POST", "/albums", json={"albumName": name})["id"]
        for start in range(0, len(asset_ids), 500):
            self.call(
                "PUT", f"/albums/{album_id}/assets", json={"ids": asset_ids[start : start + 500]}
            )
        return album_id


def write_config(home: Path, url: str, api_key: str) -> Path:
    """The config the gate tests and `generate` read: rules tier, nothing but this Immich."""
    state = home / "state"
    models = home.parent / "models"
    config_path = home / ".immich-memories" / "config.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    (state / "cache").mkdir(parents=True, exist_ok=True)
    (state / "output").mkdir(parents=True, exist_ok=True)
    config = {
        "tier": "basic",
        "immich": {"url": url, "api_key": api_key, "api_version": "auto"},
        "output": {
            "directory": str(state / "output"),
            "format": "mp4",
            "resolution": "720p",
            "codec": "h264",
            "hdr_mode": "sdr",
            "quality": "low",
        },
        "cache": {"directory": str(state / "cache"), "database": str(state / "cache" / "gate.db")},
        "upload": {"enabled": False},
        "photos": {"enabled": True},
        "free_text": {"wordnet": str(models / "wordnet" / "wordnet.zip")},
        "trips": {"homebase_latitude": HOME_LATITUDE, "homebase_longitude": HOME_LONGITUDE},
        "advanced": {
            "hardware": {"enabled": False, "backend": "none", "gpu_decode": False},
            "musicgen": {"enabled": False},
            "ace_step": {"enabled": False},
            "triage": {"encoder": str(models / "dinov2-small.onnx")},
            "editorial": {
                "preparation": {
                    "marqo_onnx": str(models / "nsfw-marqo-384.onnx"),
                    "detector_cache_dir": str(models / "huggingface"),
                }
            },
        },
    }
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    config_path.chmod(0o600)
    return config_path


def seed(url: str, media_root: Path, home: Path, timeout: float) -> None:
    started = time.monotonic()
    wait_for_immich(url, timeout)
    media.build(media_root)
    api_key = _api_key(url)
    seeder = Seeder(url, api_key)
    library = media.library_files(media_root)
    bulk = media.bulk_files(media_root)
    dated = media.dated_files(media_root)
    library_ids = seeder.upload_all(library)
    bulk_ids = seeder.upload_all(bulk)
    dated_ids = seeder.upload_all(dated)
    seeder.wait_for_queues()
    seeder.place(library_ids, library)
    # The dated sets carry their source pictures' people: a family day has its family in both years.
    tagged = [(i, f) for i, f in zip(dated_ids, dated, strict=True) if f.picture]
    seeder.tag_people(library_ids + [i for i, _ in tagged], library + [f for _, f in tagged])
    id_of = {
        gate_file.picture.asset_id: asset_id
        for asset_id, gate_file in zip(library_ids, library, strict=True)
        if gate_file.picture
    }
    for story in STORIES:
        members = [id_of[picture.asset_id] for picture in carriers_of(story.key)]
        if members:
            seeder.album(story.title, members)
    seeder.album(media.BULK_ALBUM, bulk_ids)
    seeder.wait_for_queues()
    write_config(home, url, api_key)
    print(
        f"Seeded Immich v{seeder.major} at {url}: {len(library_ids)} fixture assets, "
        f"{len(bulk_ids)} paging and {len(dated_ids)} dated assets, {len(CAST)} people "
        f"in {time.monotonic() - started:.0f}s ({datetime.now(UTC):%H:%M:%S} UTC)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=300.0)
    args = parser.parse_args(argv)
    try:
        seed(args.url.rstrip("/"), args.media.resolve(), args.home.resolve(), args.timeout)
    except SeedError as exc:
        print(f"immich-gate seed FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

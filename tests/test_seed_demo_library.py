"""The demo library seeded into a real Immich reads the way `library.json` describes it.

`scripts/seed_demo_library.py` stamps each file with the camera, capture time and offset a phone
writes, then sets places, people and the trip album through Immich's API. These tests pin the
mapping from `library.json` to what lands in the files and what goes over the wire; the run
against a real Immich is the script's own job.
"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import httpx
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import seed_demo_library  # noqa: E402

from tests.e2e.fake_library import MANIFEST, TRIP_SET  # noqa: E402
from tests.immich_fakes import ImmichWire  # noqa: E402
from tests.integration.immich_gate import media  # noqa: E402
from tests.integration.immich_gate.seed import Seeder, SeedError  # noqa: E402

RECORDS = {record["stem"]: record for record in json.loads(MANIFEST.read_text())}
NORTH_PHOTO = "north-0712-0000"
NORTH_CLIP = "north-clip-0712-0"
FINLAND_PHOTO = next(stem for stem, r in RECORDS.items() if r["utc_offset"] == "+03:00")
CAST_PHOTO = next(stem for stem, r in RECORDS.items() if len(r["faces"]) >= 2)

_EXIF_IFD = 0x8769
_DATETIME_ORIGINAL = 0x9003
_OFFSET_TIME_ORIGINAL = 0x9011


def _files(tmp_path: Path, *stems: str) -> list[media.GateFile]:
    files = [f for f in seed_demo_library.demo_files(tmp_path, ()) if f.picture.asset_id in stems]
    media.write_files(files)
    return files


def test_every_picture_is_stamped_at_its_own_wall_clock_and_offset():
    for gate_file in seed_demo_library.demo_files(Path("/demo"), ()):
        record = RECORDS.get(gate_file.picture.asset_id)
        if record is None:
            continue  # a Live Photo or burst frame the fake derives from a library file
        stamped = gate_file.taken_at
        assert stamped.strftime("%Y-%m-%dT%H:%M:%S") == record["taken_local"], record["stem"]
        assert stamped.isoformat()[-6:] == record["utc_offset"], record["stem"]


def test_a_photo_carries_a_camera_and_its_capture_time_in_exif(tmp_path):
    for gate_file in _files(tmp_path, NORTH_PHOTO, FINLAND_PHOTO):
        record = RECORDS[gate_file.picture.asset_id]
        with Image.open(gate_file.path) as image:
            exif = image.getexif()
        details = exif.get_ifd(_EXIF_IFD)

        assert (exif[0x010F], exif[0x0110]) == media.CAMERA
        assert details[_DATETIME_ORIGINAL] == record["taken_local"].replace("-", ":", 2).replace(
            "T", " "
        )
        assert details[_OFFSET_TIME_ORIGINAL] == record["utc_offset"]


def test_a_clip_carries_a_camera_and_the_phone_clock_it_was_taken_on(tmp_path):
    (clip,) = _files(tmp_path, NORTH_CLIP)
    record = RECORDS[NORTH_CLIP]
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(clip.path)],
        capture_output=True,
        text=True,
        check=True,
    )
    tags = json.loads(probe.stdout)["format"]["tags"]

    assert tags["com.apple.quicktime.creationdate"] == record["taken_local"] + record[
        "utc_offset"
    ].replace(":", "")
    assert (tags["com.apple.quicktime.make"], tags["com.apple.quicktime.model"]) == media.CAMERA


def test_a_set_narrows_the_seed_to_its_pictures():
    files = seed_demo_library.demo_files(Path("/demo"), (TRIP_SET,))

    assert {f.picture.set_key for f in files} == {TRIP_SET}
    assert len(files) == sum(r["set"] == TRIP_SET for r in RECORDS.values())


def test_an_unknown_set_is_refused_naming_the_sets_there_are():
    with pytest.raises(SeedError, match=TRIP_SET):
        seed_demo_library.demo_files(Path("/demo"), ("nowhere",))


class _Immich:
    """What a fresh Immich answers, and every request the seed sent it."""

    def __init__(self, held: int = 0) -> None:
        self.held = held
        self.sent: list[tuple[str, str, object]] = []
        self.wire = ImmichWire(self.serve)

    def serve(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        body: object = None
        if "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        elif "multipart" in request.headers.get("content-type", ""):
            body = request.content
        self.sent.append((request.method, path, body))
        if path == "/server/version":
            return httpx.Response(200, json={"major": 2, "minor": 7, "patch": 5})
        if path == "/search/metadata":
            items = [{"id": str(uuid.uuid4())}] * self.held
            return httpx.Response(200, json={"assets": {"items": items, "total": self.held}})
        if path == "/queues":
            return httpx.Response(200, json=[])
        if request.method == "POST" and path in {"/assets", "/people", "/albums"}:
            return httpx.Response(201, json={"id": str(uuid.uuid4())})
        return httpx.Response(200, json={})

    def calls(self, method: str, prefix: str) -> list[tuple[str, object]]:
        return [(p, b) for m, p, b in self.sent if m == method and p.startswith(prefix)]


def test_the_seed_sends_places_faces_and_the_trip_album(tmp_path):
    immich = _Immich()
    seeder = Seeder("http://immich.invalid", "key", transport=immich.wire.transport)
    files = _files(tmp_path, NORTH_PHOTO, NORTH_CLIP, CAST_PHOTO)

    state = seed_demo_library.fill(seeder, files)

    ids = state["asset_ids"]
    assert set(ids) == {NORTH_PHOTO, NORTH_CLIP, CAST_PHOTO}
    place = RECORDS[NORTH_PHOTO]["place"]
    assert (f"/assets/{ids[NORTH_PHOTO]}", place["latitude"], place["longitude"]) in {
        (path, body.get("latitude"), body.get("longitude"))
        for path, body in immich.calls("PUT", "/assets/")
        if isinstance(body, dict)
    }
    faces = [body for _path, body in immich.calls("POST", "/faces")]
    assert {face["assetId"] for face in faces} == {ids[CAST_PHOTO]}
    assert len(faces) == len(RECORDS[CAST_PHOTO]["faces"])
    (album,) = [body for _path, body in immich.calls("POST", "/albums")]
    assert album == {"albumName": "The road north"}
    (members,) = [body for _path, body in immich.calls("PUT", "/albums/")]
    assert sorted(members["ids"]) == sorted([ids[NORTH_PHOTO], ids[NORTH_CLIP]])
    immich.wire.assert_clean()


def test_the_seed_names_each_person_with_their_birth_date(tmp_path):
    immich = _Immich()
    seeder = Seeder("http://immich.invalid", "key", transport=immich.wire.transport)

    seed_demo_library.fill(seeder, _files(tmp_path, CAST_PHOTO))

    people = {body["name"]: body for _path, body in immich.calls("POST", "/people")}
    for name in RECORDS[CAST_PHOTO]["people"]:
        assert people[name]["birthDate"]


class _Server(_Immich):
    """An Immich with its admin signed up, answering the login and the key it makes."""

    def serve(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        if path == "/server/config":
            self.sent.append((request.method, path, None))
            return httpx.Response(200, json={"isInitialized": True})
        if path == "/auth/login":
            self.sent.append((request.method, path, None))
            return httpx.Response(201, json={"accessToken": "session-token"})
        if path == "/api-keys":
            self.sent.append((request.method, path, None))
            return httpx.Response(201, json={"secret": "made-key"})
        return super().serve(request)


ADMIN = seed_demo_library.Credentials("admin@example.invalid", "pass")


def test_the_key_is_made_only_after_the_session_found_the_account_empty():
    immich = _Server()

    key = seed_demo_library.sign_in("http://immich.invalid", ADMIN, immich.wire.transport)

    order = [path for _method, path, _body in immich.sent]
    assert key == "made-key"
    assert order.index("/auth/login") < order.index("/search/metadata") < order.index("/api-keys")
    immich.wire.assert_clean()


def test_a_library_that_already_holds_pictures_is_left_without_a_new_key():
    immich = _Server(held=1)

    with pytest.raises(SeedError, match="empty"):
        seed_demo_library.sign_in("http://immich.invalid", ADMIN, immich.wire.transport)
    assert not immich.calls("POST", "/api-keys")
    assert not immich.calls("POST", "/assets")


def test_credentials_come_from_the_flags_or_the_environment():
    env = {"IMMICH_ADMIN_EMAIL": "env@example.invalid", "IMMICH_ADMIN_PASSWORD": "from-env"}

    flags = seed_demo_library.credentials("flag@example.invalid", "from-flag", env)
    fallback = seed_demo_library.credentials(None, None, env)

    assert (flags.email, flags.password) == ("flag@example.invalid", "from-flag")
    assert (fallback.email, fallback.password) == ("env@example.invalid", "from-env")


def test_a_missing_password_names_the_setting_and_never_the_values(capsys, monkeypatch):
    monkeypatch.delenv("IMMICH_ADMIN_PASSWORD", raising=False)
    code = seed_demo_library.main(
        ["--url", "http://immich.invalid", "--admin-email", "secret-mail@example.invalid"]
        + ["--out", "unused.json"]
    )

    err = capsys.readouterr().err
    assert code == 1
    assert "IMMICH_ADMIN_PASSWORD" in err
    assert "secret-mail" not in err


def test_the_credentials_never_show_in_their_repr():
    found = seed_demo_library.credentials("a@example.invalid", "hunter2", {})

    assert "hunter2" not in repr(found)

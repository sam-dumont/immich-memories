"""Seed an isolated native sharing gate (3.2 and later) with the fixture library's month."""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
from PIL import Image
from tests.e2e.fake_library import ALL_PICTURES, MONTH, YEAR
from tests.integration.immich_gate import media
from tests.integration.immich_gate.media import _exif
from tests.integration.immich_gate.seed import ADMIN_PASSWORD, Seeder, _api_key, _checked
from tests.integration.native_sharing.ocr_fixture import seed_ocr


def _user(admin: Seeder, url: str, name: str) -> tuple[Seeder, str]:
    email = f"{name}@example.invalid"
    admin.call(
        "POST",
        "/admin/users",
        json={
            "email": email,
            "password": ADMIN_PASSWORD,
            "name": name,
            "shouldChangePassword": False,
        },
    )
    login = _checked(
        httpx.post(f"{url}/api/auth/login", json={"email": email, "password": ADMIN_PASSWORD})
    )
    key = _checked(
        httpx.post(
            f"{url}/api/api-keys",
            json={"name": "sharing-gate", "permissions": ["all"]},
            headers={"Authorization": f"Bearer {login['accessToken']}"},
        )
    )["secret"]
    return Seeder(url, key), key


# Each owner's pictures Immich keeps off the timeline, and the near-duplicate pair, sit on one
# morning after the month's first pictures, so a test that reads "the first photos" of the
# month still reads the library's own.
_EXTRAS_DAY = datetime(YEAR, MONTH, 2, 10, 0, tzinfo=UTC)


def _extra_file(root: Path, name: str, moment: datetime, shift: int = 0) -> media.GateFile:
    """A camera still of the month's first picture, re-dated: its own bytes, the same scene.

    ``shift`` moves the frame a few pixels, as the next frame of a burst would.
    """
    picture = next(p for p in ALL_PICTURES if not p.is_video)
    target = root / "native-extras" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(picture.source) as source:
        image = source.convert("RGB")
    if shift:
        width, height = image.size
        image = image.crop((shift, shift, width, height)).resize((width, height))
    image.save(target, "JPEG", quality=85, exif=_exif(moment, camera=True))
    return media.GateFile(target, moment)


def _extra_clip(
    root: Path, name: str, moment: datetime, files: list[media.GateFile]
) -> media.GateFile:
    """A Live Photo's motion half: a library clip, stamped with the still's instant."""
    clip = next(f for f in files if f.path.suffix == ".mp4")
    target = root / "native-extras" / name
    media.stamp_video(clip.path, target, moment)
    return media.GateFile(target, moment)


def _off_timeline(
    owner: Seeder, label: str, root: Path, files: list[media.GateFile], offset: int
) -> dict[str, str]:
    """One archived still, one hidden still and one Live Photo whose motion half Immich hides."""
    moment = _EXTRAS_DAY + timedelta(minutes=offset)
    archived, hidden, still = (
        owner.upload(_extra_file(root, f"IMG_{label}_{kind}.jpg", moment + timedelta(seconds=i)))
        for i, kind in enumerate(("ARCHIVED", "HIDDEN", "LIVE"))
    )
    motion = owner.upload(_extra_clip(root, f"IMG_{label}_LIVE.mp4", moment, files))
    owner.call("PUT", f"/assets/{archived}", json={"visibility": "archive"})
    owner.call("PUT", f"/assets/{hidden}", json={"visibility": "hidden"})
    # Linking the motion half is what makes Immich hide it, as a phone upload would.
    owner.call("PUT", f"/assets/{still}", json={"livePhotoVideoId": motion})
    return {"archived": archived, "hidden": hidden, "live_still": still, "motion": motion}


def _near_pair(a: Seeder, b: Seeder, root: Path) -> list[str]:
    """Two frames of one scene a second apart, one per owner: different bytes, two pictures."""
    moment = _EXTRAS_DAY + timedelta(hours=1)
    first = a.upload(_extra_file(root, "IMG_NEAR_1.jpg", moment))
    second = b.upload(_extra_file(root, "IMG_NEAR_2.jpg", moment + timedelta(seconds=1), shift=8))
    return [first, second]


def seed(url: str, root: Path, media_root: Path, database_container: str | None = None) -> None:
    """Create disposable users, explicit grants and one partner-only face; save private state."""
    key = _api_key(url)
    a = Seeder(url, key)
    b, partner_key = _user(a, url, "Partner")
    c, outside_key = _user(a, url, "Outside")
    apis = {"primary": a, "partner": b, "outside": c}
    try:
        users = {name: api.call("GET", "/users/me") for name, api in apis.items()}
        version = a.call("GET", "/server/version")
        group = users["primary"]["clusterGroupId"]
        invitation = a.call(
            "PUT", f"/cluster-groups/{group}/requests", json={"userId": users["partner"]["id"]}
        )
        b.call("POST", f"/cluster-groups/requests/{invitation['id']}/accept")
        a.wait_for_queues()
        for sender, receiver in ((b, "primary"), (a, "partner"), (c, "primary")):
            sender.call("POST", "/partners", json={"sharedWithId": users[receiver]["id"]})
        for reader, owner in ((a, "partner"), (b, "primary"), (a, "outside")):
            reader.call("PUT", f"/partners/{users[owner]['id']}", json={"inTimeline": True})
        media.build(media_root)
        files = media.library_files(media_root)
        own_files, partner_files = files[::2], files[1::2]
        own = a.upload_all(own_files)
        partner = b.upload_all(partner_files)
        copied_file = next(f for f in own_files if f.path.suffix == ".jpg")
        duplicate = b.upload(copied_file)
        outside = c.upload(copied_file)
        off_timeline = {
            "primary": _off_timeline(a, "PRIMARY", media_root, files, 0),
            "partner": _off_timeline(b, "PARTNER", media_root, files, 10),
        }
        near_pair = _near_pair(a, b, media_root)
        a.wait_for_queues()
        b.call("PUT", f"/assets/{duplicate}", json={"isFavorite": True})
        person = a.call("POST", "/people", json={"name": "Shared Child"})["id"]
        tagger = b
        face_person = person
        if (version["major"], version["minor"]) >= (3, 3):
            a.call(
                "PUT",
                "/people/users",
                json={
                    "personIds": [person],
                    "sharedWithIds": [users["partner"]["id"]],
                    "role": "read",
                },
            )
        else:
            if not database_container or not database_container.startswith("immich-gate-"):
                raise ValueError("3.2 fixture needs its disposable immich-gate database container")
            face_person = b.call("POST", "/people", json={"name": "Shared Child"})["id"]
        target = next(
            i for i, f in zip(partner, partner_files, strict=True) if f.path.suffix == ".jpg"
        )
        tagger.call(
            "POST",
            "/faces",
            json={
                "assetId": target,
                "personId": face_person,
                "imageWidth": 1920,
                "imageHeight": 1280,
                "x": 100,
                "y": 100,
                "width": 300,
                "height": 300,
            },
        )
        a.wait_for_queues()
        if (version["major"], version["minor"]) == (3, 2):
            # Recognition normally supplies the shared group. Manual boxes test identity
            # semantics without an ML model; this mutation is confined to the gate DB.
            old, new = str(UUID(face_person)), str(UUID(person))
            sql = """BEGIN;
UPDATE person SET "personGroupId" = :'new' WHERE "personGroupId" = :'old';
UPDATE asset_face SET "personGroupId" = :'new' WHERE "personGroupId" = :'old';
COMMIT;"""
            subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    database_container,
                    "psql",
                    "-U",
                    "postgres",
                    "-d",
                    "immich",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-v",
                    f"old={old}",
                    "-v",
                    f"new={new}",
                ],
                input=sql,
                text=True,
                check=True,
                capture_output=True,
            )
        seed_ocr(database_container, target)
        root.mkdir(parents=True, exist_ok=True)
        state = root / "state.json"
        state.touch(mode=0o600)
        state.write_text(
            json.dumps(
                {
                    "url": url,
                    "version": version,
                    "keys": {"primary": key, "partner": partner_key, "outside": outside_key},
                    "users": users,
                    "person": person,
                    "primary_assets": own,
                    "partner_assets": [*partner, duplicate],
                    "duplicate": duplicate,
                    "target": target,
                    "outside_asset": outside,
                    "off_timeline": off_timeline,
                    "near_pair": near_pair,
                }
            )
        )
        print(
            f"Seeded Immich {version['major']}.{version['minor']}.{version['patch']}: "
            f"{len(files) + 11} selected records, {len(files) + 10} unique assets"
        )
    finally:
        for api in apis.values():
            api.http.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--database-container")
    args = parser.parse_args()
    seed(args.url, args.state_dir, args.media, args.database_container)

#!/usr/bin/env python3
"""Seed the demo library into a real, empty Immich, the way a phone and its owner filled it.

    IMMICH_ADMIN_PASSWORD=... uv run python scripts/seed_demo_library.py \\
        --url http://127.0.0.1:2283 --admin-email admin@example.com --out state.json

The demo library (`tests/e2e/fixtures/library/`) ships its pictures bare: the capture times,
offsets and places live in `library.json`, which the fake Immich serves. Uploaded as they are, a
real Immich sees undated, unplaced pictures from no camera, and a film drops them all. This
script writes each file the way a phone would have (a camera make and model, the capture time
and its offset), uploads it, then does through Immich's API what the owner did by hand: the
places, the household's faces with their birth dates, and the trip album.

The admin is signed up on a server that has none; on one that has, the script logs in. It
refuses an account that already holds pictures, so it never mixes the demo into a real library.
The credentials come from the flags or ``IMMICH_ADMIN_EMAIL`` / ``IMMICH_ADMIN_PASSWORD`` and
are never printed. ``--out`` gets the server, the API key it made (the file is 0600) and the id
Immich gave each demo picture.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.fake_immich import ALBUM_ASSETS, ALBUMS  # noqa: E402
from tests.e2e.fake_library import ALL_PICTURES, BIRTH_DATES  # noqa: E402
from tests.integration.immich_gate import media  # noqa: E402
from tests.integration.immich_gate.seed import (  # noqa: E402
    Seeder,
    SeedError,
    _checked,
    admin_session,
    create_api_key,
    wait_for_immich,
)

EMAIL_ENV = "IMMICH_ADMIN_EMAIL"
PASSWORD_ENV = "IMMICH_ADMIN_PASSWORD"  # noqa: S105 -- the variable's name, not a password
KEY_NAME = "immich-memories-demo"


@dataclass(frozen=True, slots=True)
class Credentials:
    """The admin the script signs in as; the password stays out of every repr."""

    email: str
    password: str = field(repr=False)


def credentials(email: str | None, password: str | None, env: Mapping[str, str]) -> Credentials:
    """The admin from the flags, else from the environment; refuses naming what is missing."""
    email = email or env.get(EMAIL_ENV)
    password = password or env.get(PASSWORD_ENV)
    missing = [
        f"{flag} or {variable}"
        for value, flag, variable in (
            (email, "--admin-email", EMAIL_ENV),
            (password, "--admin-password", PASSWORD_ENV),
        )
        if not value
    ]
    if missing or email is None or password is None:
        raise SeedError(f"no admin credentials: set {' and '.join(missing)}")
    return Credentials(email, password)


def demo_files(work: Path, sets: Sequence[str]) -> list[media.GateFile]:
    """The demo pictures to upload, all of them or only those of ``sets``, written under ``work``."""
    known = sorted({picture.set_key for picture in ALL_PICTURES})
    unknown = sorted(set(sets) - set(known))
    if unknown:
        raise SeedError(f"no set named {', '.join(unknown)}; the sets are {', '.join(known)}")
    return [
        gate_file
        for gate_file in media.library_files(work)
        if gate_file.picture is not None and (not sets or gate_file.picture.set_key in sets)
    ]


def sign_in(url: str, admin: Credentials, transport: httpx.BaseTransport | None = None) -> str:
    """The API key the seed runs with, made only once the account is known to be empty.

    The check runs on the admin's login session, so a refused run leaves no key behind.
    """
    with httpx.Client(base_url=f"{url}/api", timeout=30.0, transport=transport) as http:
        token = admin_session(http, admin.email, admin.password, name="Demo admin")
        found = _checked(
            http.post(
                "/search/metadata",
                json={"size": 1},
                headers={"Authorization": f"Bearer {token}"},
            )
        )
        if found["assets"]["items"]:
            raise SeedError(
                "this account already holds pictures; seed the demo into an empty Immich"
            )
        return create_api_key(http, token, key_name=KEY_NAME)


def fill(seeder: Seeder, files: list[media.GateFile]) -> dict[str, Any]:
    """Upload the written files, then set places, faces and the trip album through the API.

    Returns the id Immich gave each demo picture, person and album.
    """
    ids = seeder.upload_all(files)
    # Places after the metadata pass, which would otherwise write over them.
    seeder.wait_for_queues()
    seeder.place(ids, files)
    people = seeder.tag_people(ids, files, birth_dates=BIRTH_DATES)
    by_fixture = {
        gate_file.picture.asset_id: asset_id
        for asset_id, gate_file in zip(ids, files, strict=True)
        if gate_file.picture is not None
    }
    albums: dict[str, str] = {}
    trip = [asset_id for fixture, asset_id in by_fixture.items() if fixture in ALBUM_ASSETS]
    if trip:
        name = str(ALBUMS[0]["albumName"])
        albums[name] = seeder.album(name, trip)
    seeder.wait_for_queues()
    return {"asset_ids": by_fixture, "person_ids": people, "album_ids": albums}


def seed(url: str, admin: Credentials, sets: Sequence[str], out: Path, timeout: float) -> int:
    """Seed the server at ``url`` and write ``out``; returns how many pictures it uploaded."""
    wait_for_immich(url, timeout)
    with tempfile.TemporaryDirectory(prefix="immich-demo-") as work:
        files = demo_files(Path(work), sets)
        media.write_files(files)
        api_key = sign_in(url, admin)
        seeder = Seeder(url, api_key)
        state = fill(seeder, files)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"url": url, "major": seeder.major, "api_key": api_key} | state, indent=2)
    )
    out.chmod(0o600)
    return len(files)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--url", required=True, help="the Immich server, e.g. http://127.0.0.1:2283"
    )
    parser.add_argument("--admin-email", help=f"the admin's email (default: ${EMAIL_ENV})")
    parser.add_argument("--admin-password", help=f"the admin's password (default: ${PASSWORD_ENV})")
    parser.add_argument("--out", type=Path, required=True, help="where to write the state JSON")
    parser.add_argument(
        "--set",
        dest="sets",
        action="append",
        default=[],
        help="seed only this set of library.json (repeatable), e.g. north for the road trip",
    )
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds to wait for Immich")
    args = parser.parse_args(argv)
    started = time.monotonic()
    url = args.url.rstrip("/")
    try:
        admin = credentials(args.admin_email, args.admin_password, os.environ)
        count = seed(url, admin, tuple(args.sets), args.out.resolve(), args.timeout)
    except SeedError as exc:
        print(f"demo seed FAILED: {exc}", file=sys.stderr)
        return 1
    print(
        f"Seeded {count} demo pictures into Immich at {url} "
        f"in {time.monotonic() - started:.0f}s; state in {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

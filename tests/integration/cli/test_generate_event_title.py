"""The real CLI reads a busy race day again after an older reader found nothing."""

from __future__ import annotations

import base64
import json
import random
import threading
from contextlib import closing
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer

import pytest
from PIL import Image, ImageDraw

from immich_memories.analysis.events.records import Event, join, keep_event
from immich_memories.config.models.inference import SERVED_PRODUCERS
from immich_memories.db import StoreLocation, open_store
from tests.e2e.fake_immich import FakeImmichServer, _handler_type
from tests.e2e.fake_library import Picture, Place
from tests.features.cli_harness import OutboundTrap, UserHome, basic_config
from tests.test_remote_facts_preparation import answer
from tests.tracks.synthetic import gpx, ride

pytestmark = pytest.mark.integration
START = datetime(2023, 6, 8, 9, tzinfo=UTC)
BANNERS = {3, 5}


def _lettering(i):
    if i in BANNERS:
        return "OAKFORD"
    if i in {9, 11}:
        return "WESTMOON\nMARATHON 2023"
    if i in {13, 15}:
        return "TYVEN\nMARATHON 2023"
    return "START" if i < 37 else ""


def _library(folder, fixes):
    pictures, media, banners = [], {}, set()
    # One picture per minute along a four-hour recording sampled every 15 seconds.
    for i, point in enumerate(fixes[:-1:4]):
        key = f"outing-{i}"
        picture = Picture(
            asset_id=key,
            filename=f"{key}.jpg",
            kind="photo",
            taken_at=point.time.isoformat(),
            caption="",
            scene=key,
            place=Place(point.lat, point.lon, "Oakford", "Cloudland"),
            zone="UTC",
            is_favorite=i % 20 == 0,
            ocr=_lettering(i),
        )
        pictures.append(picture)
        path = folder / picture.filename
        media[key] = path
        # Different previews so the cut has more than one picture to choose from.
        image = Image.frombytes("RGB", (16, 10), random.Random(i).randbytes(480)).resize((320, 200))
        if i in BANNERS:
            ImageDraw.Draw(image).text((40, 50), "OAKFORD MARATHON", fill="white")
        image.save(path)
        if i in BANNERS:
            banners.add(base64.b64encode(path.read_bytes()).decode())
    return pictures, media, banners


def _services(pictures, media, banners, read, refused):
    # WHY: both Immich and the image models answer on loopback. Nothing in generate is patched.
    class Handler(_handler_type(media, media, [], 0.0, refused, held=tuple(pictures))):
        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                self._send_json(
                    200, {"status": "ok", "producers": dict.fromkeys(SERVED_PRODUCERS, {})}
                )
            elif self.path == "/v1/models":
                self._send_json(200, {"data": [{"id": "reader"}]})
            else:
                super().do_GET()

        def do_POST(self):  # noqa: N802
            if self.path == "/facts":
                self._send_json(200, answer(self._read_json()["producers"]))
            elif self.path == "/v1/chat/completions":
                content = self._read_json()["messages"][-1]["content"]
                lines = []
                if isinstance(content, list):
                    for part in content:
                        if part["type"] == "image_url":
                            data = part["image_url"]["url"].split(",")[-1]
                            if data in banners:
                                read.add(data)
                                lines = ["OAKFORD MARATHON"]
                message = {"role": "assistant", "content": json.dumps(lines)}
                self._send_json(200, {"choices": [{"message": message, "finish_reason": "stop"}]})
            else:
                super().do_POST()

    return Handler


def _prepare(home, base, pictures, fixes):
    cfg = basic_config(base, FakeImmichServer.api_key, home)
    url = f"sqlite:///{home.root / 'film.db'}"
    cfg["database"] = {"url": url}
    cfg["title_screens"] = {"llm_titles": True}
    cfg["advanced"]["inference"] = {"facts_base_url": base, "fallback_to_local": False}
    cfg["advanced"]["llm"] = {
        "enabled": True,
        "provider": "openai-compatible",
        "model": "reader",
        "base_url": f"{base}/v1",
    }
    home.write_config(cfg)
    tracks = home.config_path.parent / "tracks"
    tracks.mkdir()
    (tracks / "run.gpx").write_bytes(gpx(fixes, sport="running"))
    store = open_store(location=StoreLocation(url=url))
    span = START.replace(tzinfo=None), fixes[-1].time.replace(tzinfo=None)
    join(store, keep_event(store, Event(*span)), [p.asset_id for p in pictures], span)


def test_generate_recovers_the_race_name_from_a_day_of_240_pictures(tmp_path):
    fixes = ride(start=START, hours=4, kmh=10.55, every=15)
    pictures, media, banners = _library(tmp_path, fixes)
    read, refused = set(), []
    handler = _services(pictures, media, banners, read, refused)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, closing(OutboundTrap()) as trap:
        home = UserHome(tmp_path / "home", extra_env=tuple(trap.env().items()))
        _prepare(home, f"http://127.0.0.1:{server.server_port}", pictures, fixes)
        day = START.date().isoformat()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = home.run(
                "generate",
                "--start",
                day,
                "--end",
                day,
                "--include-photos",
                "--no-music",
                "--no-render",
            )
        finally:
            server.shutdown()
            thread.join()
    assert result.returncode == 0, result.explain()
    assert refused == trap.requests == []
    [tracks] = home.root.rglob("tracks.private.json")
    [recorded] = json.loads(tracks.read_text())["days"]
    assert recorded["length_by"] == "line"
    assert recorded["metres"] == pytest.approx(42200, abs=20)
    [titles] = home.root.rglob("cut-titles.private.json")
    assert json.loads(titles.read_text())["title"] == "Oakford Marathon · 2023"
    assert read == banners

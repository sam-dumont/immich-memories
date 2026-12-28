"""Maps in a trip's film without an outside server: the satellite tiles come from here."""

from __future__ import annotations

import io
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

# WHY: the satellite picture comes from an outside server. The one here answers in its place.
TILES_FROM_HERE = """
import os

from immich_memories.titles import map_animation, map_still, map_view, satellite_views

for module in (map_animation, map_still, map_view, satellite_views):
    module.SATELLITE_URL = os.environ["FEATURE_TILES"]
"""


@contextmanager
def tile_server(*colours: Sequence[int]) -> Iterator[dict[str, str]]:
    """A server of map tiles in these colours by turns, and the environment that names it."""

    def tile(colour: Sequence[int]) -> bytes:
        held = io.BytesIO()
        Image.new("RGB", (256, 256), tuple(colour)).save(held, "PNG")
        return held.getvalue()

    faces = [tile(colour) for colour in colours]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            _, down, across = (int(part) for part in self.path.strip("/").split("/"))
            body = faces[(down + across) % len(faces)]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield {"FEATURE_TILES": f"http://127.0.0.1:{server.server_port}/{{z}}/{{y}}/{{x}}"}
    finally:
        server.shutdown()
        server.server_close()

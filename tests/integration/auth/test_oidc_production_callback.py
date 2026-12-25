"""The shipped OIDC handlers against the mock provider: a bad ID token is a clean refusal.

The sibling suite runs a copy of the handlers; these run `web.server.oidc_authorize` and
`oidc_callback` themselves, so what the app does with a refused sign-in is what is tested.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from immich_memories.config.loader import Config
from immich_memories.config.models.auth import AuthConfig
from immich_memories.web import server as web_server
from tests.web_server_fixtures import SESSION_SECRET

pytestmark = pytest.mark.integration

APP = "http://testserver"


def _swap_payload(token: str) -> str:
    """Change a claim of the ID token and leave its signature as it was."""
    head, payload, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["sub"] = "someone-else"
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{head}.{forged}.{signature}"


@pytest.fixture()
def app_and_idp(oidc_server, auth_config: AuthConfig, tmp_path: Path, monkeypatch):
    """The production handlers, on a config pointing at the mock, and a registered user."""
    server_url = f"http://localhost:{oidc_server.server_port}"
    assert (
        httpx.put(
            f"{server_url}/users/testuser",
            json={"preferred_username": "testuser", "email": "test@example.com"},
        ).status_code
        == 204
    )
    config = Config(auth=auth_config)
    config.cache.directory = str(tmp_path / "cache")
    monkeypatch.setattr(web_server, "get_config", lambda: config)
    app = FastAPI()
    app.state.session_secret = SESSION_SECRET
    app.add_api_route("/auth/authorize", web_server.oidc_authorize, methods=["GET"])
    app.add_api_route(
        "/auth/callback", web_server.oidc_callback, methods=["GET"], name="oidc_callback"
    )

    async def whoami(request: Request) -> dict:
        return dict(request.session)

    async def wrong_nonce(request: Request) -> dict:
        """Test-only: the nonce this browser session holds becomes another one."""
        for key, value in list(request.session.items()):
            if key.startswith("_state_") and isinstance(value, dict):
                value["data"]["nonce"] = "not-the-nonce-we-sent"
                request.session[key] = value
        return {}

    app.add_api_route("/whoami", whoami, methods=["GET"])
    app.add_api_route("/wrong-nonce", wrong_nonce, methods=["GET"])
    app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET)
    return app


def _grant_at_the_idp(client: TestClient) -> str:
    """Start sign-in, approve it at the mock, and return the callback URL it sends back."""
    started = client.get("/auth/authorize", follow_redirects=False)
    assert started.status_code == 302
    idp = urlparse(started.headers["location"])
    consent = httpx.post(
        f"{idp.scheme}://{idp.netloc}{idp.path}?{idp.query}",
        data={"sub": "testuser"},
        follow_redirects=False,
    )
    assert consent.status_code in (302, 303)  # authlib 1.10 says 303
    return consent.headers["location"]


def _tamper_token_response(monkeypatch, mutate: Callable[[str], str]) -> None:
    # WHY httpx2: authlib's client talks through the HTTP library under that name, not `httpx`.
    import httpx2

    original = httpx2.AsyncClient.send

    async def send(self, request, **kwargs):
        response = await original(self, request, **kwargs)
        if urlparse(str(request.url)).path.endswith("/token"):
            body = response.json()
            body["id_token"] = mutate(body["id_token"])
            return httpx2.Response(200, json=body, request=request)
        return response

    monkeypatch.setattr(httpx2.AsyncClient, "send", send)


def _assert_refused_cleanly(client: TestClient, response: httpx.Response) -> None:
    assert response.status_code == 303
    assert response.headers["location"].endswith("error=signin_expired")
    assert not client.get("/whoami").json().get("authenticated")


def test_a_good_sign_in_starts_a_session(app_and_idp) -> None:
    with TestClient(app_and_idp, base_url=APP) as client:
        callback = _grant_at_the_idp(client)
        response = client.get(callback, follow_redirects=False)
        session = client.get("/whoami").json()

    assert response.status_code in (302, 303, 307)
    assert session["authenticated"] is True
    assert session["username"] == "testuser"


def test_an_id_token_with_a_broken_signature_is_refused(app_and_idp, monkeypatch) -> None:
    with TestClient(app_and_idp, base_url=APP) as client:
        callback = _grant_at_the_idp(client)
        _tamper_token_response(monkeypatch, _swap_payload)
        response = client.get(callback, follow_redirects=False)
        _assert_refused_cleanly(client, response)


def test_an_expired_id_token_is_refused(app_and_idp, monkeypatch) -> None:
    from authlib.oauth2.claims import JWTClaims

    validate = JWTClaims.validate
    day = 24 * 3600
    # WHY: the mock signs a fresh token; moving the clock the claims are checked against
    # is the only way to make real validation see it as expired.
    import time

    monkeypatch.setattr(
        JWTClaims,
        "validate",
        lambda self, _now=None, leeway=0: validate(self, int(time.time()) + day, leeway),
    )
    with TestClient(app_and_idp, base_url=APP) as client:
        callback = _grant_at_the_idp(client)
        response = client.get(callback, follow_redirects=False)
        _assert_refused_cleanly(client, response)


def test_a_nonce_that_is_not_ours_is_refused(app_and_idp) -> None:
    with TestClient(app_and_idp, base_url=APP) as client:
        callback = _grant_at_the_idp(client)
        client.get("/wrong-nonce")
        response = client.get(callback, follow_redirects=False)
        _assert_refused_cleanly(client, response)


def test_a_state_that_is_not_ours_is_refused(app_and_idp) -> None:
    with TestClient(app_and_idp, base_url=APP) as client:
        callback = _grant_at_the_idp(client)
        forged = re.sub(r"state=[^&]+", "state=forged", callback)
        response = client.get(forged, follow_redirects=False)
        _assert_refused_cleanly(client, response)


SRC = Path(__file__).resolve().parents[3] / "src"


def test_the_app_never_calls_the_userinfo_endpoint() -> None:
    """authlib 1.10 refuses a UserInfo `sub` that differs from the ID token's, but only in
    `userinfo()`. The app reads the ID token's claims alone; if that changes, it needs a
    mismatched-`sub` test next to this one."""
    offenders = [
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.py")
        if re.search(r"\.userinfo\(", path.read_text())
    ]
    assert offenders == []

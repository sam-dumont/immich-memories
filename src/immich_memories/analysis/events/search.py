"""The two web tools an event is looked up with: a search, and a public page as text.

The search is DuckDuckGo's page for browsers without scripts, asked under this app's own name.
When it refuses, that is an answer: nothing here pretends to be a browser or tries another way
in. Pages are only ever read from public hosts, redirects included, and their text is data.
"""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from immich_memories._version import __version__
from immich_memories.config.models.network import EVENT_SEARCH_HOST
from immich_memories.http_deadline import TooLate, answer_by

USER_AGENT = f"immich-memories/{__version__}"
_RESULTS = 10
_SECONDS_BETWEEN = 4.0
_REDIRECTS = 4
_AFTER_A_REFUSAL = timedelta(days=1)
_PAGE_BYTES = 1_500_000
_PAGE_CHARS = 60_000
_REFUSED = re.compile(
    r"anomaly-modal|bots use DuckDuckGo|complete the following challenge|challenge-form",
    re.IGNORECASE,
)


class SearchUnavailable(RuntimeError):
    """No answer, which is not "nothing found". `pause` is how long to ask nothing more."""

    def __init__(self, why: str, pause: timedelta = timedelta(hours=1)) -> None:
        super().__init__(why)
        self.pause = pause


@dataclass(frozen=True)
class Result:
    title: str
    url: str
    snippet: str


class SearchProvider(Protocol):
    """Asks one question. `region` is a country and a language, "be-fr"."""

    def search(self, query: str, region: str) -> list[Result]: ...


class DuckDuckGo:
    """The keyless search. One refusal stops it for as long as this object lives, and `until` (on
    the monotonic clock) ends every question and answer."""

    def __init__(
        self,
        client: httpx.Client,
        url: str = f"https://{EVENT_SEARCH_HOST}/html/",
        *,
        until: float = float("inf"),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._url = url
        self._until = until
        self._sleep = sleep
        self._last = float("-inf")
        self._refused = False

    def search(self, query: str, region: str) -> list[Result]:
        if self._refused:
            raise SearchUnavailable("the search refused an earlier question", _AFTER_A_REFUSAL)
        if (wait := self._last + _SECONDS_BETWEEN - time.monotonic()) > 0:
            self._sleep(wait)
        self._last = time.monotonic()
        try:
            with answer_by(
                self._until,
                self._client,
                "POST",
                self._url,
                data={"q": query, "kl": region},
                headers={"Accept-Language": region.partition("-")[2]},
            ) as answer:
                said = _received(answer, self._until)
        except TooLate as error:
            raise SearchUnavailable("it took too long") from error
        except httpx.HTTPError as error:
            raise SearchUnavailable(type(error).__name__) from error
        if answer.status_code != 200 or _REFUSED.search(said):
            self._refused = True
            raise SearchUnavailable(
                f"the search refused the question ({answer.status_code})", _AFTER_A_REFUSAL
            )
        return results_in(said)


def results_in(page: str) -> list[Result]:
    """The results on DuckDuckGo's page, its advertisements left out."""
    found: dict[str, Result] = {}
    # Split on each result's own class list: [before, classes, block, classes, block, ...].
    parts = re.split(r'<div[^>]+class="([^"]*\bresult\b[^"]*)"', page)
    for classes, block in zip(parts[1::2], parts[2::2], strict=True):
        if "result--ad" in classes or "/y.js?" in block:
            continue
        link = re.search(r"<a\b([^>]*\bresult__a\b[^>]*)>(.*?)</a>", block, re.DOTALL)
        href = link and re.search(r'href="([^"]+)"', link.group(1))
        if not link or not href:
            continue
        url = _target(html.unescape(href.group(1)))
        said = re.search(r"result__snippet[^>]*>(.*?)</(?:a|div|td)>", block, re.DOTALL)
        if url.startswith(("http://", "https://")) and url not in found:
            found[url] = Result(_line(link.group(2)), url, _line(said.group(1)) if said else "")
    return list(found.values())[:_RESULTS]


def _target(href: str) -> str:
    parts = urlsplit(urljoin("https://duckduckgo.com/", href))
    if parts.path == "/l/" and (wrapped := parse_qs(parts.query).get("uddg")):
        return wrapped[0]
    return parts.geturl()


def is_public(url: str) -> bool:
    """Whether this is a web page on the public internet, never something on this network."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
        return False
    if port not in {None, 80, 443}:
        return False
    try:
        found = socket.getaddrinfo(parts.hostname, None)
    except (OSError, UnicodeError):
        return False
    return bool(found) and all(ipaddress.ip_address(a[4][0]).is_global for a in found)


def read_page(
    client: httpx.Client,
    url: str,
    *,
    until: float = float("inf"),
    allowed: Callable[[str], bool] = is_public,
) -> str | None:
    """A page as text, its title first; None when it can't be read by `until`, on the monotonic
    clock. Each redirect is checked."""
    for _hop in range(_REDIRECTS + 1):
        if not allowed(url):
            return None
        try:
            with answer_by(until, client, "GET", url, follow_redirects=False) as answer:
                if not answer.is_redirect:
                    return _text_in(answer, until)
                url = urljoin(url, answer.headers.get("location", ""))
        except (httpx.HTTPError, httpx.InvalidURL, LookupError, ValueError):
            return None
    return None


def _text_in(answer: httpx.Response, until: float) -> str | None:
    if answer.status_code != 200 or "html" not in answer.headers.get("content-type", ""):
        return None
    return text_of(_received(answer, until))


def _received(answer: httpx.Response, until: float) -> str:
    """The answer, up to a page's size. Between two parts of it, stopping needs no cut connection."""
    raw = b""
    for chunk in answer.iter_bytes():
        raw += chunk
        if len(raw) > _PAGE_BYTES:
            break
        if time.monotonic() > until:
            raise TooLate("the answer took too long")
    return raw.decode(answer.encoding or "utf-8", "replace")


def text_of(page: str) -> str:
    """What a page says, one block a line: its title, then its body without menus or scripts."""
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.DOTALL | re.IGNORECASE)
    body = re.sub(r"<!--.*?-->", " ", page, flags=re.DOTALL)
    body = re.sub(
        r"<(head|script|style|noscript|svg|nav|iframe|template|button|select)\b.*?</\1>",
        " ",
        body,
        flags=re.DOTALL | re.IGNORECASE,
    )
    body = re.sub(
        r"<(?:br|/p|/div|/li|/tr|/h\d|/section|/article)\b[^>]*>", "\n", body, flags=re.IGNORECASE
    )
    lines = (_line(line) for line in re.sub(r"<[^>]+>", " ", body).split("\n"))
    text = "\n".join(line for line in lines if line)
    return f"{_line(title.group(1)) if title else ''}\n{text}"[:_PAGE_CHARS]


def _line(markup: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", markup)).split())

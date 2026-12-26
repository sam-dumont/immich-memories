"""Wait for an Immich that went away, once for the whole run (a restart, a node reboot).

A request that spent its own retries on a refused connection, a timeout or a 5xx does not
know whether it met one bad file or a server that is gone. It asks here. One short request to
Immich tells the two apart: Immich answers it, and the file is the problem; it does not, and
every thread of the run waits on the same check until Immich is back or the limit is reached.
A 404 or a damaged file never gets here: Immich answered about that file.

Clients carry a watch only while they serve a run (`SyncImmichClient.ride_out_outages`) or the
start of an automatic one (`automation/start_outage.py`), so a settings page or a preflight still
fails at once.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

# WHY 15 minutes: twice the 6 to 7 minutes a node restart was measured to take. It also stays
# under the 20 silent minutes after which the app gives a render worker up
# (`remote_render_budget.STALL_SECONDS`), a request's own retries included, and leaves most
# of the two hours a nightly film may take.
OUTAGE_LIMIT_SECONDS = 15 * 60.0
# How often the one shared check asks, and how often a waiting thread looks at its answer.
CHECK_EVERY_SECONDS = 10.0
_LOOK_EVERY_SECONDS = 1.0
# Files in a row that Immich answers with a 5xx before it is Immich, not the files.
SEVERAL_FILES = 3

run_clock = time.monotonic
Ask = Callable[[], Awaitable[bool]]
Announce = Callable[[int, int], None]


async def server_answers(client: httpx.AsyncClient, url: str) -> bool:
    """Whether Immich answers this URL at all; a refusal is an answer, a 5xx is not."""
    try:
        async with client.stream("GET", url, timeout=CHECK_EVERY_SECONDS) as response:
            return response.status_code < 500
    except httpx.RequestError:
        return False


def _says_nothing(_waited: int, _limit: int) -> None:
    return None


@dataclass
class _Server:
    """What the run knows about one Immich server."""

    away_since: float | None = None
    # Immich itself answers, and serves no file: the volume holding them is not back yet.
    only_files: bool = False
    gave_up: bool = False
    failing: set[str] = field(default_factory=set)
    checking: bool = False
    next_check: float = 0.0


class OutageWatch:
    """One run's view of whether its Immich servers answer, shared by all its threads."""

    def __init__(
        self,
        *,
        stops_the_run: bool = False,
        announce: Announce = _says_nothing,
        check_stopped: Callable[[], None] = lambda: None,
        limit_seconds: float = OUTAGE_LIMIT_SECONDS,
    ) -> None:
        """``stops_the_run`` ends the run when the limit passes; a render goes on without the
        shots it could not get. ``announce`` hears the minutes waited and the limit."""
        self.stops_the_run = stops_the_run
        self.announce = announce
        self._check_stopped = check_stopped
        self._limit = limit_seconds
        self._lock = threading.Lock()
        self._servers: dict[str, _Server] = {}
        self._abandoned = False
        self._unanswered: set[str] = set()
        self._heard: set[str] = set()

    def request(
        self, server: str, *, asks_server: Ask, asks_file: Ask | None = None, file: str = ""
    ) -> OutageRequest:
        """One request's way through an outage; ``file`` names the file it reads, if any."""
        return OutageRequest(self, server, asks_server, asks_file, file)

    @property
    def unanswered(self) -> frozenset[str]:
        """The files the run went on without because Immich did not come back in time."""
        with self._lock:
            return frozenset(self._unanswered)

    def heard_from(self, server: str) -> None:
        """This server has answered the run, so its silence from here on is an outage."""
        with self._lock:
            self._heard.add(server)

    def worth_waiting_for(self, server: str) -> bool:
        """A cut's Immich that never answered is a wrong address as likely as a restart, and
        nothing is lost by saying so at once. A render has a finished cut to lose."""
        with self._lock:
            return not self.stops_the_run or server in self._heard

    def abandon(self) -> None:
        """End every wait now: the run is stopping and nobody needs the answer."""
        self._abandoned = True

    def is_away(self, server: str) -> bool:
        with self._lock:
            state = self._servers.get(server)
            return state is not None and state.away_since is not None

    def given_up(self, server: str) -> bool:
        """Whether the limit passed and Immich has not answered since."""
        with self._lock:
            state = self._servers.get(server)
            return state is not None and state.gave_up

    def server_is_gone(self, server: str) -> bool:
        """Whether the limit passed on a server that answered nothing at all."""
        with self._lock:
            state = self._servers.get(server)
            return state is not None and state.gave_up and not state.only_files

    def _answered(self, server: str, file: str) -> None:
        with self._lock:
            self._heard.add(server)
            state = self._servers.get(server)
            if state is None:
                return
            if file:
                state.failing.clear()
                self._unanswered.discard(file)
            if file or not state.only_files:
                state.gave_up = False

    async def _comes_back(self, request: OutageRequest, *, refused: bool) -> bool | None:
        """True once Immich is back, None when it never left, False past the limit.

        ``refused`` says Immich answered the request, with a 5xx.
        """
        with self._lock:
            state = self._servers.setdefault(request.server, _Server())
            if state.gave_up:
                return False
            waiting = state.away_since is not None
        if not waiting:
            server_answers = await request.asks_server()
            if server_answers and not self._refuses_several(state, request, refused):
                return None
            self._start_waiting(state, only_files=server_answers)
        return await self._wait(state, request)

    def _refuses_several(self, state: _Server, request: OutageRequest, refused: bool) -> bool:
        if not refused or not request.file:
            return False
        with self._lock:
            state.failing.add(request.file)
            return len(state.failing) >= SEVERAL_FILES

    def _start_waiting(self, state: _Server, *, only_files: bool) -> None:
        with self._lock:
            if state.away_since is not None:
                return
            state.away_since = run_clock()
            state.next_check = state.away_since + CHECK_EVERY_SECONDS
            state.only_files = only_files
        logger.warning(
            "Immich stopped answering; waiting up to %d minutes for it to come back",
            round(self._limit / 60),
        )
        self.announce(0, round(self._limit / 60))

    async def _wait(self, state: _Server, request: OutageRequest) -> bool:
        while True:
            self._check_stopped()
            waited = self._waited(state)
            if waited is None:
                return not self.given_up(request.server)
            if self._takes_the_check(state) and await self._asks(state, request, waited):
                return True
            await asyncio.sleep(_LOOK_EVERY_SECONDS)

    def _waited(self, state: _Server) -> float | None:
        """Seconds waited so far; None when the wait is over, one way or the other."""
        with self._lock:
            if state.away_since is None:
                return None
            waited = run_clock() - state.away_since
            # A check under way may be the one Immich answers; it takes 10 seconds at most.
            if not self._abandoned and (waited < self._limit or state.checking):
                return waited
            state.away_since, state.gave_up = None, True
        if not self._abandoned:
            logger.warning(
                "Immich did not come back within %d minutes; going on without it",
                round(self._limit / 60),
            )
        return None

    def _takes_the_check(self, state: _Server) -> bool:
        with self._lock:
            mine = not state.checking and run_clock() >= state.next_check
            state.checking = state.checking or mine
            return mine

    async def _asks(self, state: _Server, request: OutageRequest, waited: float) -> bool:
        """The run's one check, made by whichever thread comes to it first."""
        back = False
        try:
            self.announce(int(waited // 60), round(self._limit / 60))
            back = await request.asks_server()
            if back and state.only_files and request.asks_file is not None:
                back = await request.asks_file()
        finally:
            with self._lock:
                state.checking = False
                state.next_check = run_clock() + CHECK_EVERY_SECONDS
                if back:
                    state.away_since = None
                    state.failing.clear()
        if back:
            logger.warning("Immich answers again after %d seconds; going on", round(waited))
        return back


class OutageRequest:
    """One request that may outlive an outage. The caller retries it while `again` says so."""

    def __init__(
        self, watch: OutageWatch, server: str, asks_server: Ask, asks_file: Ask | None, file: str
    ) -> None:
        self.watch, self.server, self.file = watch, server, file
        self.asks_server, self.asks_file = asks_server, asks_file
        self._own_fault = False

    def delays(self, usual: tuple[float, ...]) -> tuple[float, ...]:
        """The backoff to use: none for a file Immich already refused while answering others,
        and none once the run has stopped waiting."""
        return () if self._own_fault or self.watch.given_up(self.server) else usual

    def joins_the_wait(self) -> bool:
        """Whether the rest of this request's own backoff is pointless: the run is waiting."""
        return self.watch.is_away(self.server)

    async def again(self, *, refused: bool) -> bool:
        """Whether to send the request again, after waiting for Immich when it is away."""
        if not self.watch.worth_waiting_for(self.server):
            return False
        back = await self.watch._comes_back(self, refused=refused)  # noqa: SLF001
        if back is None:
            # Immich answers, so it is this file. One more try: it may only just be back.
            again, self._own_fault = not self._own_fault, True
            return again
        if not back and self.file:
            with self.watch._lock:  # noqa: SLF001
                self.watch._unanswered.add(self.file)  # noqa: SLF001
        self._own_fault = False
        return back

    def answered(self) -> None:
        self.watch._answered(self.server, self.file)  # noqa: SLF001

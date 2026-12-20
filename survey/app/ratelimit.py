"""In-memory token buckets keyed by a salted hash of the client network.

The address is read only here. Entries live in bounded tables, never reach disk or a log, and are
dropped after they sit idle. A client is an IPv4 address or an IPv6 /64 (one subscriber normally
holds a whole /64 and can rotate through it for free). Because a free tunnel gives one person
65,536 /64s, and a proxy pool gives many IPv4 addresses, every request is also counted against
wider blocks (IPv6 /56, /48 and /32, IPv4 /24), each with a larger bucket of its own.

A full table never refuses anyone: the least recently used entry is evicted to make room, so a
flood of rotating prefixes can only reset other buckets, never lock real visitors out.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import time
from collections import OrderedDict
from collections.abc import Callable

IDLE_DROP_S = 600.0
MAX_ENTRIES = 50_000  # ~200 bytes each: about 10 MB at the cap
MAX_BLOCK_ENTRIES = 10_000  # one table per block size, far fewer distinct blocks than clients
# How much bigger a block's bucket is than a single client's, widest block last.
BLOCK_SCALE = {"v6/56": 4.0, "v6/48": 8.0, "v6/32": 32.0, "v4/24": 8.0}
# The pre-body "attempt" buckets, charged for every post whatever it carries, are this many times
# bigger than the valid-challenge ones above: they only stop a junk flood from one block, and a
# few neighbours' junk must not shut the others out.
ATTEMPT_SCALE = 8.0
# Every address that does not parse (a proxy passing on junk) is this one client, in every table.
UNKNOWN = "unknown"
Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def _parse(client: str) -> Address | None:
    try:
        address = ipaddress.ip_address(client)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def network_of(client: str) -> str:
    """The unit a client is limited as: an IPv4 address, or an IPv6 /64 prefix."""
    address = _parse(client)
    if address is None:
        return UNKNOWN
    if isinstance(address, ipaddress.IPv6Address):
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def block_of(client: str) -> str:
    """The wider block quotas are counted in: an IPv6 /48 or an IPv4 /24."""
    address = _parse(client)
    if address is None:
        return UNKNOWN
    prefix = 48 if isinstance(address, ipaddress.IPv6Address) else 24
    return str(ipaddress.ip_network((address, prefix), strict=False))


def blocks_of(client: str) -> list[tuple[str, str]]:
    """(table name, prefix) pairs for the aggregate buckets, narrowest first."""
    address = _parse(client)
    if address is None:
        return []
    if isinstance(address, ipaddress.IPv4Address):
        return [("v4/24", str(ipaddress.ip_network((address, 24), strict=False)))]
    return [
        ("v6/56", str(ipaddress.ip_network((address, 56), strict=False))),
        ("v6/48", str(ipaddress.ip_network((address, 48), strict=False))),
        ("v6/32", str(ipaddress.ip_network((address, 32), strict=False))),
    ]


def v6_32_of(client: str) -> str | None:
    """The IPv6 /32 a client sits in, or None for IPv4 and for an address that does not parse."""
    address = _parse(client)
    if not isinstance(address, ipaddress.IPv6Address):
        return None
    return str(ipaddress.ip_network((address, 32), strict=False))


class BucketTable:
    """Token buckets by key, least recently used first, evicting rather than refusing."""

    def __init__(
        self,
        burst: float,
        per_minute: float,
        clock: Callable[[], float],
        max_entries: int,
        salt: bytes,
    ) -> None:
        self._burst = float(burst)
        self._rate = per_minute / 60.0
        self._clock = clock
        self._max = max_entries
        self._salt = salt
        # Ordered by last use (oldest first): idle entries and eviction victims are at the front.
        self.buckets: OrderedDict[bytes, tuple[float, float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self.buckets)

    def take(self, name: str) -> bool:
        now = self._clock()
        self._drop_idle(now)
        key = hashlib.blake2b(name.encode(), key=self._salt, digest_size=16).digest()
        known = self.buckets.get(key)
        if known is None and len(self.buckets) >= self._max:
            self.buckets.popitem(last=False)  # full of live entries: the stalest makes room
        tokens, last = known if known is not None else (self._burst, now)
        tokens = min(self._burst, tokens + (now - last) * self._rate)
        allowed = tokens >= 1.0
        self.buckets[key] = (tokens - 1.0 if allowed else tokens, now)
        self.buckets.move_to_end(key)
        return allowed

    def sweep(self) -> None:
        """Drop the idle entries now, without waiting for the next request."""
        self._drop_idle(self._clock())

    def _drop_idle(self, now: float) -> None:
        """Amortised O(1): only entries already past the idle limit are visited."""
        while self.buckets:
            oldest = next(iter(self.buckets))
            if now - self.buckets[oldest][1] <= IDLE_DROP_S:
                return
            del self.buckets[oldest]


class RateLimiter:
    def __init__(
        self,
        burst: int,
        per_minute: float,
        clock: Callable[[], float] = time.monotonic,
        max_entries: int = MAX_ENTRIES,
        max_block_entries: int = MAX_BLOCK_ENTRIES,
        v6_32_scale: float = BLOCK_SCALE["v6/32"],
    ) -> None:
        # Fresh per process: a memory dump cannot be matched to addresses later.
        salt = os.urandom(16)
        self._client = BucketTable(burst, per_minute, clock, max_entries, salt)
        scales = {**BLOCK_SCALE, "v6/32": v6_32_scale}
        self._blocks = {
            name: BucketTable(burst * scale, per_minute * scale, clock, max_block_entries, salt)
            for name, scale in scales.items()
        }
        self._attempts = {
            name: BucketTable(
                burst * scale * ATTEMPT_SCALE,
                per_minute * scale * ATTEMPT_SCALE,
                clock,
                max_block_entries,
                salt,
            )
            for name, scale in scales.items()
        }

    @property
    def _buckets(self) -> OrderedDict[bytes, tuple[float, float]]:
        return self._client.buckets

    def block_tables(self) -> list[BucketTable]:
        return list(self._blocks.values())

    def allow_client(self, client: str) -> bool:
        """Only the client's own bucket: cheap flood protection before anything else is known."""
        return self._client.take(network_of(client))

    def allow_blocks(self, client: str) -> bool:
        """Charge the wider blocks. Call it once a request is known to cost real work, so that
        junk from one neighbour cannot lock everyone in the block out."""
        return all(self._blocks[name].take(prefix) for name, prefix in blocks_of(client))

    def allow_attempt(self, client: str) -> bool:
        """Charge the generous attempt buckets of the client's blocks. Call it for every post
        before its body is read, so one block cannot make the server parse junk without limit."""
        return all(self._attempts[name].take(prefix) for name, prefix in blocks_of(client))

    def entries(self) -> int:
        """How many keys are held in memory, all tables together."""
        tables = [self._client, *self._blocks.values(), *self._attempts.values()]
        return sum(len(table) for table in tables)

    def sweep(self) -> None:
        """Forget every entry idle past the limit, with no request needed to trigger it."""
        for table in [self._client, *self._blocks.values(), *self._attempts.values()]:
            table.sweep()

    def allow(self, client: str) -> bool:
        """The client's own bucket first; only an allowed request is charged to its blocks."""
        return self.allow_client(client) and self.allow_blocks(client)

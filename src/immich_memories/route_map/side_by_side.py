"""Work on parts of a map's ground, a few of them at once."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

from immich_memories.processing.memory_budget import available_cpus, memory_budget

__all__ = ["at_once", "has_room", "side_by_side"]

_Part = TypeVar("_Part")

# All parts at work together get this share of the memory: the map itself and the rest of the
# film's making need the others. More of them than this wait for the memory, not the processor.
_SHARE_OF_MEMORY, _MOST = 16, 8
_SHARE_TO_BE_QUICKER = 8


def at_once(memory: int | None, cpus: int, each: int) -> int:
    """How many parts fit that take so many bytes each: one where nobody knows the memory."""
    if memory is None:
        return 1
    return max(1, min(_MOST, cpus, memory // _SHARE_OF_MEMORY // each))


def has_room(memory: int, size: int) -> bool:
    """Whether something that only makes the work quicker may take so many bytes, for as long as
    a map is drawn: by then the parts are done with theirs."""
    return size <= memory // _SHARE_TO_BE_QUICKER


def side_by_side(work: Callable[[_Part], object], parts: Iterable[_Part], each: int) -> None:
    """Do the work on every part, which takes `each` bytes for one. No part may need another's."""
    memory = memory_budget()
    count = at_once(memory.size if memory else None, available_cpus(), each)
    if count == 1:
        for part in parts:
            work(part)
        return
    with ThreadPoolExecutor(count, thread_name_prefix="ground") as pool:
        for _ in pool.map(work, parts):
            pass

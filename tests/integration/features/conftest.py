"""Feature tests on the CC0 fixture library, rendered with real FFmpeg (`make test-features`).

One Immich serves the fixture library over HTTP for the whole session, and one sealed home
holds a Basic install pointed at it. By default it is the fake Immich the launch check uses;
`make test-features-real-immich` runs the same tests against a real Immich seeded with the
same files (`immich_server.py`, `real_seed.py`). Tests take `immich` for either; a test that
needs the fake itself takes `fake_immich` and carries `fake_immich_only` with its reason.
Films are rendered once and shared: `departure_film` is the default render of one fixture
day, and every test that only reads a finished run reads that one.

Selection is the hermetic launch check's scripted editor (`tests/e2e/fake_editorial.py`):
it keeps the pictures the fixture library hangs on a story. Everything a flag changes
after selection (timing, canvas, scaling, naming, the run record, the report) is real.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator
from contextlib import ExitStack
from pathlib import Path

import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import household_people
from tests.features.cli_harness import OutboundTrap, UserHome, basic_config
from tests.integration.features.film_slice import FilmSlice, make_film, slice_library
from tests.integration.features.group_films import Film, _film_with, _group_level, _only
from tests.integration.features.hdr_effects import films_in_hdr
from tests.integration.features.immich_server import LibraryServer, real_immich_state
from tests.integration.features.library import (
    DEPARTURE_DAY,
    RenderedRun,
    day_args,
    own_immich,
    render,
)
from tests.integration.features.opening_films import month_with_an_arch
from tests.integration.features.pace_films import themed_films
from tests.integration.features.trip_maps_in_hdr import Film as MapFilm
from tests.integration.features.trip_maps_in_hdr import trip_films
from tests.integration.features.walk_films import month_of_walks

_HERE = Path(__file__).parent


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip, with its reason, what the Immich this run talks to cannot drive."""
    real = real_immich_state() is not None
    for item in items:
        if not item.path.is_relative_to(_HERE):
            continue
        fake_only = item.get_closest_marker("fake_immich_only")
        if real and fake_only is not None:
            reason = fake_only.args[0] if fake_only.args else "needs the fake Immich"
            item.add_marker(pytest.mark.skip(reason=f"fake Immich only: {reason}"))
        elif not real and item.get_closest_marker("real_immich_only") is not None:
            item.add_marker(
                pytest.mark.skip(reason="needs a real Immich: make test-features-real-immich")
            )


@pytest.fixture(scope="session")
def immich(request: pytest.FixtureRequest) -> LibraryServer:
    """The Immich serving the fixture library: the fake, or the seeded real one."""
    state = real_immich_state()
    if state is not None:
        return LibraryServer.of_state(state)
    return LibraryServer.of_fake(request.getfixturevalue("fake_immich"))


@pytest.fixture(scope="session")
def fake_immich(tmp_path_factory: pytest.TempPathFactory) -> Generator[FakeImmichServer]:
    if real_immich_state() is not None:
        pytest.fail(
            "this test drives the fake Immich on a real-Immich run: take `immich` instead, "
            "or mark it fake_immich_only with the reason"
        )
    server = FakeImmichServer.start(tmp_path_factory.mktemp("fake-immich"))
    yield server
    server.close()
    # A request the real Immich would refuse was answered 400 here; whatever the CLI did
    # with that answer, the session fails on it.
    assert server.refused == [], server.refused


@pytest.fixture
def delivery_immich(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Generator[FakeImmichServer]:
    """This test's own fake Immich: the same library, and only this test's uploads and tags."""
    with own_immich(tmp_path_factory.mktemp("delivery-immich"), fake_immich) as server:
        yield server


@pytest.fixture(scope="session")
def outbound_trap() -> Generator[OutboundTrap]:
    trap = OutboundTrap()
    yield trap
    trap.close()


@pytest.fixture(scope="session")
def library_trap() -> Generator[OutboundTrap]:
    """What `library_home` asked for alone: other films on this worker may ask for map tiles."""
    trap = OutboundTrap()
    yield trap
    trap.close()


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    """The library the films of joins are made from, each photo with a mark in its middle."""
    with slice_library(tmp_path_factory.mktemp("library"), fake_immich, marked=True) as server:
        yield server


@pytest.fixture(scope="module")
def hdr_film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Generator[Film]:
    """Makes the HDR film of an effect, once for all the tests of a file."""
    with films_in_hdr(tmp_path_factory, fake_immich, outbound_trap) as film:
        yield film


@pytest.fixture(scope="module")
def themed_film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Generator[Callable[..., FilmSlice]]:
    """Makes the month with its themed moments, calm or lively, once for the tests of a file."""
    with themed_films(tmp_path_factory, fake_immich, outbound_trap) as film:
        yield film


@pytest.fixture(scope="module")
def month_with_arch(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
) -> Iterator[FakeImmichServer]:
    """The month with the photo of an arch a film can go through, as the test asks for it."""
    with month_with_an_arch(request.param, tmp_path_factory, fake_immich) as server:
        yield server


@pytest.fixture(scope="module")
def walks(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
) -> Iterator[FakeImmichServer]:
    """The month with the two videos somebody walks through, as the test asks for it."""
    with month_of_walks(request.param, tmp_path_factory, fake_immich) as server:
        yield server


@pytest.fixture(scope="module")
def trip(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> MapFilm:
    """Makes the film of a trip with maps, each once for all the tests of a file."""
    return trip_films(tmp_path_factory, fake_immich, outbound_trap)


@pytest.fixture(scope="session")
def library_home(
    tmp_path_factory: pytest.TempPathFactory,
    immich: LibraryServer,
    library_trap: OutboundTrap,
) -> UserHome:
    """A Basic install whose config, store, logs and films all live in one throwaway home.

    Every command it runs goes through `library_trap`: anything that tries to leave the
    machine other than the configured Immich is recorded there.
    """
    home = UserHome(
        tmp_path_factory.mktemp("feature-home"), extra_env=tuple(library_trap.env().items())
    )
    home.write_config(basic_config(immich.base_url, immich.api_key, home))
    _knows_the_household(home, immich)
    return home


def _knows_the_household(home: UserHome, immich: LibraryServer) -> None:
    """The registry a household's owner keeps: who they are, birth dates, who is who (#2490)."""
    document = home.root / "household-people.yaml"
    document.write_text(
        yaml.safe_dump(household_people(lambda name: immich.person_of(f"person-{name.lower()}")))
    )
    imported = home.run("people", "import", "--from", str(document))
    assert imported.returncode == 0, imported.explain()


@pytest.fixture
def fresh_home(tmp_path: Path, immich: LibraryServer, outbound_trap: OutboundTrap) -> UserHome:
    """A Basic install of this test's own, on the session's library, with no run history.

    For a test whose answer depends on the history (what a prefix matches, what is left
    to propose): `library_home` holds whatever the tests before it on this worker made.
    """
    home = UserHome(tmp_path / "fresh-home", extra_env=tuple(outbound_trap.env().items()))
    home.write_config(basic_config(immich.base_url, immich.api_key, home))
    return home


@pytest.fixture(scope="session")
def departure_film(library_home: UserHome) -> RenderedRun:
    """One fixture day rendered with every default, named with --output."""
    return render(
        library_home,
        *day_args(DEPARTURE_DAY),
        "--output",
        str(library_home.videos / "departure.mp4"),
    )


@pytest.fixture(scope="module")
def film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Film]:
    made: dict[tuple[str, str], FilmSlice] = {}
    # The libraries stay up: a saved film asks for its pictures again.
    libraries = ExitStack()

    def of(kind: str, orientation: str) -> FilmSlice:
        if (kind, orientation) not in made:
            root = tmp_path_factory.mktemp(f"{kind}-{orientation}")
            server = libraries.enter_context(slice_library(root, fake_immich))
            made[kind, orientation] = make_film(
                root, server, *_film_with(kind), "--orientation", orientation,
                effects=_only(kind, orientation), env=outbound_trap.env() | _group_level(kind, orientation),
            )  # fmt: skip
        return made[kind, orientation]

    with libraries:
        yield of

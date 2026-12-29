"""`generate --ask "<sentence>"`: a film asked for in a sentence (#1436, highly experimental).

The sentence is translated against the library before anything runs: the configured reader
reads it, code links it, and the pool of pictures that mean it is built from the store. The
trace is printed first and saved with the run. The film is then an ordinary `generate` run:
the pool filmed like an album whose written subject is the sentence, or a special day.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

import click

from immich_memories.analysis.audience.shareability import level_of
from immich_memories.api.access_clients import AccessBoundClient
from immich_memories.cli._album_generation import CuratedPool
from immich_memories.cli._helpers import print_info, refuse_blocked_host
from immich_memories.cli.progress_file import worded, write_progress
from immich_memories.cli.run_people import serve_one_run
from immich_memories.config.models.resources import PRIMARY_ACCOUNT
from immich_memories.free_text.account_scope import (
    AccountScope,
    likely_household,
    resolve_account_scope,
    visible_pictures,
)
from immich_memories.free_text.face_reads import ImmichFaceReader
from immich_memories.free_text.handoff import CatalogueEvent, Film, film_for, refuse_unfinished
from immich_memories.free_text.lexicon import WordNetUnavailable, load_wordnet
from immich_memories.free_text.library import (
    LibraryPerson,
    LibraryUnavailable,
    LibraryView,
    read_library,
)
from immich_memories.free_text.linking import WhenLink
from immich_memories.free_text.pool import NEEDS_PREPARATION
from immich_memories.free_text.preparation import (
    NeedsPreparationPreview,
    Notice,
    PreparationFailed,
    prepare_for_request,
)
from immich_memories.free_text.preparation_scope import PlaceFilter
from immich_memories.free_text.printed import ImmichPrintedText
from immich_memories.free_text.reading import RequestUnreadable, WireAsker
from immich_memories.free_text.request_text import EmptyRequest, request_text
from immich_memories.free_text.trace import explain, pool_counts, save_with_run, trace_record
from immich_memories.free_text.translate import household_of, translate
from immich_memories.security import write_secret_file

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.config.loader import Config
    from immich_memories.db import Store
    from immich_memories.free_text.rule_preview import RulePreview


# `--ask` is the whole scope: the sentence says what, who, when and where.
_SCOPE_FLAGS = (
    "year",
    "start",
    "end",
    "period",
    "birthday",
    "from_album",
    "subject",
    "person",
    "person_expression",
    "memory_type",
    "holiday",
    "season",
    "month",
    "day",
    "event_id",
    "trip_index",
    "all_trips",
    "near_date",
    "years_back",
)


@dataclass(frozen=True)
class RunScope:
    """The scope `generate` resolves its run from; `--ask` puts its sentence's in its place."""

    memory_type: str | None = None
    day: date | None = None
    event_id: str | None = None
    # The pool route: filmed like an album of the pool, whose written subject is the sentence.
    from_album: str | None = None
    subject: str | None = None
    accept_any_provenance: bool = False
    curated: CuratedPool | None = None

    def fields(
        self,
    ) -> tuple[
        str | None, date | None, str | None, str | None, str | None, bool, CuratedPool | None
    ]:
        """The scope in `generate`'s order of assignment."""
        return (
            self.memory_type,
            self.day,
            self.event_id,
            self.from_album,
            self.subject,
            self.accept_any_provenance,
            self.curated,
        )


@dataclass(frozen=True)
class AskedFilm:
    """The film a sentence asks for, and its pool's pictures as Immich listed them."""

    film: Film
    pool_assets: tuple[Asset, ...] = ()


def scope_of_ask(
    ctx: click.Context,
    config: Config,
    request: str | None,
    *,
    dry_run: bool,
    typed: RunScope,
    trace_file: Path | None = None,
    progress_file: Path | None = None,
    accounts: Sequence[str] = (),
    allow_unfinished_period: bool = False,
) -> RunScope:
    """The run's scope: as typed without `--ask`, else the one its sentence asks for.

    A sentence with no words is refused: it would film the whole library. So are flags the
    sentence already says. A dry run, or a sentence the library
    cannot show, ends the command after the trace: there is nothing to film. `progress_file`
    carries an unprepared window's warning to a watcher such as the web client. `accounts`
    is the run's chosen household accounts (#2044): the pool only ever names a picture they
    can see; empty is the one-account run every `--ask` has been.
    """
    if request is None:
        return typed
    try:
        request = request_text(request)
    except EmptyRequest as error:
        raise click.UsageError(f"--ask has no words in it. {error}") from error
    given = [
        f"--{name.replace('_', '-')}"
        for name in _SCOPE_FLAGS
        if ctx.get_parameter_source(name) is click.core.ParameterSource.COMMANDLINE
    ]
    if given:
        raise click.UsageError(f"--ask is the whole scope; drop {', '.join(given)}")
    asked = translate_ask(
        config,
        request,
        dry_run=dry_run,
        trace_file=trace_file,
        progress_file=progress_file,
        accounts=accounts,
        allow_unfinished_period=allow_unfinished_period,
    )
    if asked is None:
        sys.exit(0)
    film = asked.film
    # A requested film keeps forwarded pictures: a club's photos arrive by group chat.
    if film.route == "special_day":
        return RunScope(
            memory_type="special_day",
            day=film.day,
            event_id=film.event_id,
            accept_any_provenance=True,
        )
    ref = "ask-" + hashlib.sha256(request.encode()).hexdigest()[:12]
    if film.window is None:
        raise click.ClickException("The pool holds no picture to film")
    pool = CuratedPool(
        name=request,
        ref=ref,
        asset_ids=film.asset_ids,
        assets=asked.pool_assets,
        excluded=film.excluded,
        excluded_person_ids=film.excluded_person_ids,
    )
    return RunScope(from_album=ref, subject=film.subject, accept_any_provenance=True, curated=pool)


def translate_ask(
    config: Config,
    request: str,
    *,
    dry_run: bool,
    trace_file: Path | None = None,
    progress_file: Path | None = None,
    accounts: Sequence[str] = (),
    allow_unfinished_period: bool = False,
) -> AskedFilm | None:
    """Translate the sentence and print its trace; the film to make, or None for no film.

    Immich's timeline is read once: the request's client remembers what it has read, so the
    check for unprepared pictures, the rule preview and the cut see the same pictures. The
    client, and what it remembers, ends with the request.

    A dry run stops after the trace and the pool's counts. A request the library cannot
    show is no film, and the trace says why. `trace_file` keeps the same as JSON. `accounts`
    is the run's chosen household accounts (#2044): the pool, verdict, trace and rule
    preview only ever name a picture they can see; empty is the one-account run every
    `--ask` has been. A caption-only subject has no shortlist to fill on demand, so the
    request's own window is prepared first when it needs it (#2045): a warning with the
    count and an estimate, the usual progress lines, then this answer -- never "not
    possible" on a window nobody has read yet. `progress_file` carries that warning to a
    watcher such as the web client.
    """
    from immich_memories.db import open_store

    if config.tier != "full":
        raise click.UsageError(
            "--ask needs the model tier: set advanced.llm.base_url and advanced.llm.model "
            "to the reader that answers it (tier: full)"
        )
    notice_of: dict[str, Notice | None] = {}
    try:
        lexicon = load_wordnet(config.free_text.wordnet_path)
        store = open_store(config)
        view = read_library(store, config.editorial)
        asker = WireAsker(config.llm, judgments=store)
        # A request naming no account still reads as the primary alone once a household run
        # (or native sharing) may have left another account's pictures in this store (#2044).
        scope_accounts = accounts or (
            (PRIMARY_ACCOUNT,)
            if likely_household(
                store,
                other_accounts=bool(config.immich.accounts),
                native_sharing=config.immich.native_sharing,
            )
            else ()
        )
        with _ask_client(config, scope_accounts) as client:
            serve_one_run(client, scope_accounts, store=store)
            scope = resolve_account_scope(client, scope_accounts, view.pictures, store)
            view = LibraryView(
                pictures=visible_pictures(view.pictures, scope),
                people=_scoped_people(view.people, scope),
                sharpness_line=view.sharpness_line,
                owner_id=view.owner_id,
            )

            def prepare_window(when: WhenLink, place: PlaceFilter | None):
                try:
                    refreshed, notice_of["notice"] = prepare_for_request(
                        client,
                        config,
                        store,
                        view,
                        when,
                        today=date.today(),
                        dry_run=dry_run,
                        print_line=print_info,
                        report=_progress_reporter(progress_file),
                        before_preparing=lambda: refuse_blocked_host(config, output_directory=None),
                        accounts=scope_accounts,
                        place=place,
                    )
                except NeedsPreparationPreview as preview:
                    notice_of["notice"] = preview.notice
                    raise
                return _rescoped(refreshed, scope_accounts, client, store)

            asked = translate(
                request,
                view,
                household_of(view, home_base=_home_base(config)),
                lexicon,
                asker,
                today=date.today(),
                trips=config.trips,
                printed=ImmichPrintedText(client),
                faces=ImmichFaceReader(client, store, workers=config.analysis.download_workers),
                face_accounts=scope.face_accounts,
                picture_accounts=scope.picture_accounts,
                prepare_window=prepare_window,
            )
            film = refuse_unfinished(
                film_for(asked, asker, events_on=catalogue_events),
                asked,
                today=date.today(),
                allowed=allow_unfinished_period,
            )
            # What the rules would drop from the pool: shown by a dry run, kept with a film
            # run so its report says which rules its pictures met.
            listed = _listed_pool(client, film)
            rules = _rule_preview(client, config, store, film, listed)
    except (WordNetUnavailable, LibraryUnavailable, PreparationFailed) as error:
        raise click.ClickException(str(error)) from error
    except RequestUnreadable as error:
        raise click.ClickException(
            f"The reader couldn't read this request consistently "
            f"({error.valid_count} of 3 answers usable). Try rephrasing it, or check the "
            "model at advanced.llm."
        ) from error
    trace = explain(asked, film=film, rules=rules)
    click.echo(trace)
    # One record for the watcher's file and the run's report, so both show the same translation.
    record = trace_record(asked, film, rules, preparation=notice_of.get("notice"))
    save_with_run(asked, film, trace, people=view.people, record=record)
    if trace_file is not None:
        write_secret_file(trace_file, json.dumps(record))
    if dry_run:
        if asked.pool.verdict != NEEDS_PREPARATION:
            counts = pool_counts(asked)
            print_info(
                f"Pool: {counts['pictures']} pictures ({counts['photos']} photos, "
                f"{counts['videos']} videos); dry run, nothing filmed"
            )
        return None
    if film.route == "none":
        print_info(f"Not possible, no film: {film.reason.outcome}")
        return None
    return AskedFilm(film, listed)


def _listed_pool(client: SyncImmichClient, film: Film) -> tuple[Asset, ...]:
    """The pool's pictures Immich lists; none for a film that has no pool."""
    from immich_memories.cli._album_generation import pool_assets

    if film.route != "pool" or film.window is None:
        return ()
    return pool_assets(client, film.asset_ids, film.window)


def _rule_preview(
    client: SyncImmichClient,
    config: Config,
    store: Store,
    film: Film,
    listed: tuple[Asset, ...],
) -> RulePreview | None:
    """The editor's rules asked about the pool before render, on the run's own source and lines.

    Only a pool is previewed: the special day reads its own day, and no film has no pool.
    """
    from immich_memories.analysis.runtime.evidence import AnnotationReadings
    from immich_memories.analysis.sources.album import split_album_assets
    from immich_memories.analysis.sources.window_context import library_source_scope
    from immich_memories.free_text.rule_preview import preview_rules
    from immich_memories.people.context import load_people_prompt_context

    media = split_album_assets(
        list(listed),
        config=config,
        use_live_photos=config.analysis.include_live_photos,
        use_photos=config.photos.enabled,
    )
    if media.date_range is None:
        return None
    sources = [*media.videos, *media.photos]
    return preview_rules(
        sources,
        # A pool picture Immich's timeline does not list never reaches the film.
        missing=sorted(set(film.asset_ids) - {source.id for source in sources}),
        # The film run's scope: `--ask` films keep forwarded pictures.
        scope=library_source_scope(client, config, (media.date_range,), accept_any_provenance=True),
        readings=AnnotationReadings(
            store=store, config=config, people=load_people_prompt_context(include_derived=True)
        ),
        audience=level_of(config.defaults.sharing),
        client=client,
    )


def catalogue_events(day: date) -> list[CatalogueEvent]:
    """The occasions the special-days catalogue holds on a day."""
    from immich_memories.automation.catalogue import entries_from, load_catalogue

    return [
        CatalogueEvent(entry.event_id, entry.what or entry.title)
        for entry in entries_from(load_catalogue())
        if entry.day == day
    ]


def _home_base(config: Config) -> tuple[float, float] | None:
    trips = config.trips
    if trips.homebase_latitude == trips.homebase_longitude == 0.0:
        return None
    return trips.homebase_latitude, trips.homebase_longitude


def _progress_reporter(
    progress_file: Path | None,
) -> Callable[[str, float | None, float | None], None] | None:
    """Keep the warning and the completion line beside `--output`, for a web job to poll."""
    if progress_file is None:
        return None

    def report(message: str, fraction: float | None, remaining_seconds: float | None) -> None:
        fields = worded(message)
        # Not "done": in a progress file that says the command has finished.
        counts = {
            f"items_{name}": int(fields["params"][name])
            for name in ("done", "total")
            if str(fields["params"].get(name, "")).isdigit()
        }
        write_progress(
            progress_file,
            {"phase": "preparing", **fields, **counts, "fraction": fraction}
            | ({"remaining_seconds": remaining_seconds} if remaining_seconds else {}),
        )

    return report


def _rescoped(
    view: LibraryView, accounts: Sequence[str], client: SyncImmichClient, store: Store
) -> tuple[LibraryView, Mapping[str, str], Mapping[str, str | frozenset[str]]]:
    """`view` and its account scope, narrowed again to what `accounts` can see, after
    preparation may have grown it.

    Preparation can discover pictures the first, pre-preparation scope never read (#2044):
    a window `resolve_account_scope` sized from the stale view would drop them as invisible,
    the opposite of what preparing them was for, and `picture_accounts`/`face_accounts` sized
    from it would leave them unowned, which the pool then reads as owned by nobody -- visible
    to every face check, undoing #2055. The scope is read fresh from `view`'s own (now
    current) pictures instead. A one-account run names no accounts and is unchanged.
    """
    if not accounts:
        return view, MappingProxyType({}), MappingProxyType({})
    scope = resolve_account_scope(client, accounts, view.pictures, store)
    rescoped_view = LibraryView(
        pictures=visible_pictures(view.pictures, scope),
        people=_scoped_people(view.people, scope),
        sharpness_line=view.sharpness_line,
        owner_id=view.owner_id,
    )
    return rescoped_view, scope.picture_accounts, scope.face_accounts


def _ask_client(config: Config, accounts: Sequence[str]) -> SyncImmichClient:
    """The one-account client every `--ask` has used, or one that can open every account.

    `accounts` named (explicitly, or because the store might hold more than the primary's
    own pictures, #2044) needs an `AccessBoundClient` to read each one's own library, so
    the pool can be scoped to what they can see. Naming none keeps the plain client,
    unchanged.
    """
    from immich_memories.api.immich import SyncImmichClient

    if not accounts:
        return SyncImmichClient(
            base_url=config.immich.url,
            api_key=config.immich.api_key,
            api_version=config.immich.api_version,
        )
    return AccessBoundClient(config.immich)


def _scoped_people(
    people: Mapping[str, LibraryPerson], scope: AccountScope
) -> Mapping[str, LibraryPerson]:
    """`people` the asking accounts can name; every known person when `scope` names none.

    Outside a household run `scope.face_accounts` is empty and everybody the people file
    knows is nameable, as it always has been. In one, a person with no alias any chosen
    account can read is not linked or named in the trace at all (#2044): their pictures are
    already out of the pool, so showing them in WHO would just be a different leak.
    """
    if not scope.face_accounts:
        return people
    return {
        person_id: person
        for person_id, person in people.items()
        if person_id in scope.face_accounts
    }

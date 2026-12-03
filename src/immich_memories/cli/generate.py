"""Generate command for Immich Memories CLI."""

from __future__ import annotations

import contextlib
import sys
from datetime import date
from pathlib import Path

import click

from immich_memories.analysis.audience.tiers import sharing_refusal
from immich_memories.analysis.sources.live_photos import drop_live_photo_components
from immich_memories.api.person_scope import window_condition
from immich_memories.cli._asset_fetch import fetch_media, holiday_pool
from immich_memories.cli._date_resolution import (
    BIRTHDAY_FLAG_FORMAT,
    infer_memory_type,
    resolve_date_range,
)
from immich_memories.cli._generate_display import (
    build_params_table,
    print_generation_result,
)
from immich_memories.cli._helpers import (
    console,
    described_error,
    print_error,
    print_info,
    print_success,
)
from immich_memories.cli._pipeline_runner import run_pipeline_and_generate
from immich_memories.cli._trip_generation import handle_trip_generation, resolve_music_arg
from immich_memories.cli.declined_period import stop_for_empty_period
from immich_memories.cli.generate_options import (
    automation_options,
    output_options,
    per_memory_type_options,
    run_options,
    scope_options,
    selection_options,
)
from immich_memories.cli.generate_resolution import (
    announce_people_window,
    apply_photo_duration_override,
    arm_selection_trace,
    name_from_catalogue,
    refuse_unfinishable_run,
    resolve_generation_scope,
    resolve_inclusion,
    resolve_people_condition,
    resolve_people_memory_window,
    resolve_short_form,
    resolve_special_day,
    validate_album_scope,
)
from immich_memories.cli.run_people import (
    accounts_record,
    refuse_household_scope,
    resolve_run_people,
    run_accounts,
    run_client,
    run_windows,
)
from immich_memories.filename_builder import build_memory_output_path, normalize_output_path
from immich_memories.memory_types.date_builders import (
    BIRTHDAY_HISTORY_FROM,
    birthday_anchor,
    birthdays_params,
)
from immich_memories.memory_types.holiday_params import holiday_params_for
from immich_memories.planning.auto_duration import (
    DURATION_FROM_DURATION_FLAG,
    DURATION_FROM_MATERIAL,
    DURATION_FROM_SHORT_FORM,
)
from immich_memories.planning.memory_length import (
    default_duration_for_type,
    duration_from_date_range,
)
from immich_memories.processing.encoding_plan import resolve_output_selection
from immich_memories.timeperiod import DateRange
from immich_memories.tracking.run_observations import observed_command, record_connected_system


def _ask_progress_file(output: str | None, *, dry_run: bool) -> Path | None:
    """`progress/` beside --output: the one path a web job already knows to poll for a warning.

    A subfolder, so a web job folder's records (`<id>.json`) never share a directory with it.

    A dry run films nothing, so there is no `--output` sibling worth writing beside: the
    preview's own warning reaches the page through its JSON response, not this file.
    """
    if not output or dry_run:
        return None
    target = Path(output)
    return target.parent / "progress" / target.with_suffix(".preparing.json").name


def _resolved_ask_scope(
    ctx: click.Context,
    config,
    ask: str | None,
    *,
    dry_run: bool,
    typed,
    trace_file: Path | None,
    output: str | None,
    household: tuple[str, ...],
):
    """`--ask`'s scope, with its progress file cleaned up once it is no longer needed.

    Preparation, if any, is already done once `scope_of_ask` returns: the file's only
    reader is a web job polling while the window is still being checked and prepared.
    """
    from immich_memories.cli._ask_generation import scope_of_ask

    progress_file = _ask_progress_file(output, dry_run=dry_run)
    try:
        return scope_of_ask(
            ctx,
            config,
            ask,
            dry_run=dry_run,
            typed=typed,
            trace_file=trace_file,
            progress_file=progress_file,
            accounts=household,
        ).fields()
    finally:
        if progress_file is not None:
            progress_file.unlink(missing_ok=True)
            with contextlib.suppress(OSError):  # still holds other jobs' files: leave it
                progress_file.parent.rmdir()


def _apply_run_overrides(
    config, sharing: str | None, fade_color: str | None, llm_title: bool | None = None
) -> None:
    """Apply film-specific choices and refuse unsupported sharing before fetching media.

    `--llm-title/--no-llm-title` decides the model's summary as well as its title.
    """
    if fade_color is not None:
        config.title_screens.fade_color = fade_color
    if llm_title is not None:
        config.title_screens.llm_titles = llm_title
    if sharing:
        config.defaults.sharing = sharing
    refusal = sharing_refusal(config)
    if refusal:
        print_error(refusal)
        raise SystemExit(1)


def register_generate_commands(main: click.Group) -> None:
    """Register the generate command on the main CLI group."""

    @main.command()
    @scope_options
    @output_options
    @run_options
    @selection_options
    @per_memory_type_options
    @automation_options
    @click.option(
        "--quiet",
        is_flag=True,
        help="Silence the live progress display and print log lines instead (cron, logs); -v sets the log level",
    )
    @click.pass_context
    @observed_command("manual", capture_system=False)
    def generate(
        ctx: click.Context,
        year: int | None,
        start: str | None,
        end: str | None,
        period: str | None,
        birthday: str | None,
        person: tuple[str, ...],
        person_match: str,
        person_expression: str | None,
        group_label: str | None,
        accounts: tuple[str, ...],
        memory_type: str | None,
        holiday: str | None,
        season: str | None,
        month: int | None,
        hemisphere: str,
        duration: float | None,
        short_form: str | None,
        orientation: str,
        scale_mode: str | None,
        transition: str,
        fade_color: str | None,
        resolution: str,
        music_volume: float,
        output_format: str | None,
        quality: str | None,
        output: str | None,
        music: str | None,
        no_music: bool,
        original_audio: bool,
        dry_run: bool,
        no_render: bool,
        create_album: bool,
        trace_selection: Path | None,
        include_asset: tuple[str, ...],
        exclude_asset: tuple[str, ...],
        sharing: str | None,
        upload_to_immich: bool | None,
        album: str | None,
        from_album: str | None,
        subject: str | None,
        ask: str | None,
        ask_trace: Path | None,
        add_date: bool | None,
        add_place: bool | None,
        keep_intermediates: bool,
        privacy_mode: bool,
        title_override: str | None,
        subtitle_override: str | None,
        llm_title: bool | None,
        include_live_photos: bool | None,
        include_photos: bool | None,
        accept_any_provenance: bool,
        photo_duration: float | None,
        trip_index: int | None,
        all_trips: bool,
        years_back: int | None,
        near_date: str | None,
        day: date | None,
        event_id: str | None,
        source: str,
        memory_key: str | None,
        memory_category: str | None,
        automation_attempt_id: str | None,
        quiet: bool,
    ) -> None:
        """Generate a video compilation.

        \b
        Memory type presets:
          --memory-type season --season summer --year 2024
          --memory-type person_spotlight --person "Riley" --year 2024
          --memory-type multi_person --person "Riley" --person "Bob" --year 2024
          --memory-type multi_person --person "Riley" --person "Bob"   (no dates: from
              the first day both could be in a picture, read off their birth dates)
          --memory-type monthly_highlights --month 7 --year 2024
          --memory-type on_this_day

        \b
        Manual time period options:
          --year 2024                    Calendar year
          --year 2024 --birthday 02-07   Birthday-based year
          --start 2024-01-01 --end 2024-06-30   Custom range
          --start 2024-01-01 --period 6m        Period from start
        """
        arm_selection_trace(trace_selection)

        from immich_memories.cli._live_display import LiveDisplay, ProgressDisplay, QuietDisplay

        # WHY: choices for one film must not change subsequent runs in this process.
        config = ctx.obj["config"].model_copy(deep=True)
        from immich_memories.generate_captions import resolve_caption_overlays

        # One rule for every surface: a flag decides for this film, else defaults.add_*.
        add_date, add_place = resolve_caption_overlays(
            config, add_date=add_date, add_place=add_place
        )
        from immich_memories.generate_music import music_turned_off

        # The same rule for music: a flag decides for this film, else audio.no_music.
        no_music = music_turned_off(config, music=music, no_music=no_music)
        output_selection = resolve_output_selection(
            config_codec=config.output.codec,
            config_container=config.output.format,
            format_override=output_format,
        )

        _apply_run_overrides(config, sharing, fade_color, llm_title)

        # CLI quality flag overrides config
        if quality:
            config.output = config.output.with_quality(quality)

        people_condition, person_names = resolve_people_condition(
            person_expression,
            group_label,
            person_names=list(person) if person else [],
            person_match_typed=ctx.get_parameter_source("person_match")
            == click.core.ParameterSource.COMMANDLINE,
            from_album=from_album,
            memory_type=memory_type,
            birthday=birthday,
        )

        if not config.immich.url or not config.immich.api_key:
            print_error("Immich not configured. Run 'immich-memories config' first.")
            sys.exit(1)

        household = run_accounts(config.immich, accounts)

        if automation_attempt_id is not None and source != "auto":
            raise click.UsageError("--automation-attempt-id requires --source=auto")

        validate_album_scope(
            from_album=from_album,
            subject=subject,
            year=year,
            start=start,
            end=end,
            period=period,
            birthday=birthday,
            season=season,
            month=month,
            memory_type=memory_type,
            person_names=person_names,
        )

        from immich_memories.cli._ask_generation import RunScope

        typed_scope = RunScope(
            memory_type, day, event_id, from_album, subject, accept_any_provenance
        )
        memory_type, day, event_id, from_album, subject, accept_any_provenance, curated = (
            _resolved_ask_scope(
                ctx,
                config,
                ask,
                dry_run=dry_run,
                typed=typed_scope,
                trace_file=ask_trace,
                output=output,
                household=household,
            )
        )

        # Read the memory from the date flags when it was not named. Without
        # this --month did nothing unless --memory-type was also given, so
        # `--year 2025 --month 7` rendered the whole year.
        memory_type = infer_memory_type(
            memory_type,
            year=year,
            month=month,
            has_person=bool(person_names),
            season=season,
            birthday=birthday,
            from_album=from_album,
        )

        refuse_household_scope(household, from_album=from_album, memory_type=memory_type)

        # Validate memory type constraints
        if memory_type in ("person_spotlight", "multi_person") and not person_names:
            print_error(f"--person is required with --memory-type {memory_type}")
            sys.exit(1)

        if memory_type == "trip" and not year:
            print_error("--year is required with --memory-type trip")
            sys.exit(1)

        if (trip_index is not None or all_trips) and memory_type != "trip":
            print_error("--trip-index and --all-trips require --memory-type trip")
            sys.exit(1)

        if near_date and memory_type != "trip":
            print_error("--near-date requires --memory-type trip")
            sys.exit(1)

        # With --birthday, --years-back makes the birthdays film: the party and
        # that many earlier birthdays, each ±1 day, instead of the year.
        if (
            years_back is not None
            and not birthday
            and memory_type
            not in (
                "on_this_day",
                "holiday",
            )
        ):
            print_error(
                "--years-back requires --birthday, or --memory-type on_this_day, or holiday"
            )
            sys.exit(1)

        # The catalogue, not the command line, knows what the day was called.
        special_day = resolve_special_day(day, memory_type, event_id)
        title_override, subtitle_override = name_from_catalogue(
            special_day, title_override, subtitle_override
        )
        # An on_this_day run is otherwise scoped to whatever today is, so it asks a
        # different question every day and can never be replayed or compared.
        exact_on_this_day = day if memory_type == "on_this_day" else None

        # A people memory asked for with no dates is not a usage error: the
        # people themselves say how far back a picture could have matched.
        derived_window = resolve_people_memory_window(
            config=config,
            memory_type=memory_type,
            people_condition=people_condition,
            person_names=person_names,
            person_match=person_match,
            from_album=from_album,
            year=year,
            start=start,
            end=end,
            period=period,
            birthday=birthday,
            season=season,
            month=month,
        )

        holiday_params = holiday_params_for(memory_type, holiday, config)
        date_range, date_ranges = resolve_generation_scope(
            from_album=from_album,
            year=year,
            start=start,
            end=end,
            period=period,
            birthday=birthday,
            memory_type=memory_type,
            season=season,
            month=month,
            hemisphere=hemisphere,
            years_back=years_back,
            on_this_day_target=exact_on_this_day,
            holiday=holiday,
            preset_params=special_day or holiday_params,
            people_window=derived_window,
        )
        window_record = announce_people_window(derived_window, date_range)

        # Determine output path
        if output:
            output_path = normalize_output_path(Path(output), output_selection.container)
        elif from_album:
            # A placeholder directory anchor; the album handler names the file.
            output_path = config.output.output_path / f"album.{output_selection.container}"
        else:
            output_path = build_memory_output_path(
                output_dir=config.output.output_path,
                person_names=person_names,
                memory_type=memory_type,
                date_range=date_range,
                container=output_selection.container,
                person_match=person_match,
                person_expression=people_condition,
                special_event_id=(special_day or {}).get("event_id"),
            )
        refuse_unfinishable_run(config, output_path, dry_run=dry_run, no_render=no_render)
        if create_album and not no_render:
            print_error(
                "--create-album only makes sense with --no-render: the album is the cut's output, not a video."
            )
            sys.exit(1)

        if not quiet:
            console.print()
            console.print("[bold]Immich Memories Generator[/bold]")
            console.print()

        use_live_photos = resolve_inclusion(
            include_live_photos, config_enabled=config.analysis.include_live_photos
        )
        use_photos = resolve_inclusion(include_photos, config_enabled=config.photos.enabled)
        apply_photo_duration_override(config, photo_duration=photo_duration)

        # Infer memory type from context when not explicitly set
        if memory_type is None and person_names:
            # An explicit grouped condition keeps its supported route even
            # when it contains just one distinct name.
            memory_type = (
                "multi_person"
                if people_condition is not None or len(person_names) > 1
                else "person_spotlight"
            )

        duration_was_given = duration is not None
        short = resolve_short_form(
            short_form,
            duration=duration,
            orientation=orientation,
            orientation_was_given=ctx.get_parameter_source("orientation")
            is not click.core.ParameterSource.DEFAULT,
        )
        duration, orientation = short.duration, short.orientation
        duration_source = (
            DURATION_FROM_DURATION_FLAG
            if duration_was_given
            else DURATION_FROM_SHORT_FORM
            if short_form is not None
            else DURATION_FROM_MATERIAL
        )

        # The preset is the length this type asks for at ordinary density, and
        # the floor a period with nothing in it keeps. Discovery fits the real
        # length to the material it finds (#1082).
        preset_duration = default_duration_for_type(
            memory_type,
            date_range,
            special_day or birthdays_params(birthday, years_back),
            primary_window=next(iter(date_ranges), None),
        ) or duration_from_date_range(date_range)

        table = build_params_table(
            config=config,
            memory_type="album" if from_album else memory_type,
            album_ref=from_album,
            date_range=date_range,
            person_names=person_names,
            person_match=person_match,
            person_expression=people_condition,
            duration=duration,
            orientation=orientation,
            scale_mode=scale_mode,
            transition=transition,
            resolution=resolution,
            output_format=output_format,
            output_path=output_path,
            add_date=add_date,
            add_place=add_place,
            keep_intermediates=keep_intermediates,
            privacy_mode=privacy_mode,
            title_override=title_override,
            subtitle_override=subtitle_override,
            use_live_photos=use_live_photos,
            music=music,
            music_volume=music_volume,
            no_music=no_music,
        )
        show_interactive = not quiet and sys.stdout.isatty()
        quiet_scope = contextlib.ExitStack()
        if not show_interactive:
            from immich_memories.cli._helpers import quiet_output

            # WHY no plain set: this run prints as log lines, the process after it does not.
            quiet_scope.enter_context(quiet_output(True))
        else:
            console.print(table)
            console.print()

        from immich_memories.api.immich import ImmichAPIError
        from immich_memories.generate import GenerationError

        try:
            # WHY: LiveDisplay coordinates Rich Live output with logging to
            # prevent raw log lines from breaking cursor-controlled rendering.
            def _make_progress(interactive: bool) -> ProgressDisplay:
                if interactive:
                    return LiveDisplay(console=console)
                return QuietDisplay()

            with _make_progress(show_interactive) as progress:
                # Connect to Immich
                task = progress.add_task("Connecting to Immich...", total=None)

                with run_client(config.immich, household) as client:
                    progress.update(task, completed=True)
                    record_connected_system()
                    # Discovery and the editor read the same windows; this client serves
                    # this one run, so each window is read from Immich once (#2711).
                    client.remember_windows()
                    # Album flow: the album is the pool, so branch before discovery
                    if from_album:
                        from immich_memories.cli._album_generation import (
                            handle_album_generation,
                        )

                        handle_album_generation(
                            explicit_output=output is not None,
                            client=client,
                            config=config,
                            progress=progress,
                            album_ref=from_album,
                            person_names=[],
                            output_path=output_path,
                            use_live_photos=use_live_photos,
                            use_photos=use_photos,
                            transition=transition,
                            music=music,
                            music_volume=music_volume,
                            no_music=no_music,
                            original_audio=original_audio,
                            resolution=resolution,
                            scale_mode=scale_mode,
                            output_format=output_format,
                            add_date=add_date,
                            add_place=add_place,
                            keep_intermediates=keep_intermediates,
                            privacy_mode=privacy_mode,
                            title_override=title_override,
                            subtitle_override=subtitle_override,
                            llm_title=llm_title,
                            upload_to_immich=upload_to_immich,
                            album=album,
                            duration=duration,
                            duration_source=duration_source,
                            orientation=orientation,
                            source=source,
                            memory_key=memory_key,
                            memory_category=memory_category,
                            automation_attempt_id=automation_attempt_id,
                            dry_run=dry_run,
                            accept_any_provenance=accept_any_provenance,
                            owner_required_asset_ids=include_asset,
                            owner_excluded_asset_ids=exclude_asset,
                            no_render=no_render,
                            create_album=create_album,
                            subject=subject,
                            curated=curated,
                        )
                        return

                    # Trip detection flow: branch early
                    if memory_type == "trip" and year:
                        handle_trip_generation(
                            explicit_output=output is not None,
                            client=client,
                            config=config,
                            progress=progress,
                            year=year,
                            month=month,
                            trip_index=trip_index,
                            all_trips=all_trips,
                            near_date=near_date,
                            person_names=person_names,
                            output_path=output_path,
                            use_live_photos=use_live_photos,
                            use_photos=use_photos,
                            transition=transition,
                            music=music,
                            music_volume=music_volume,
                            no_music=no_music,
                            original_audio=original_audio,
                            resolution=resolution,
                            orientation=orientation,
                            scale_mode=scale_mode,
                            output_format=output_format,
                            add_date=add_date,
                            add_place=add_place,
                            keep_intermediates=keep_intermediates,
                            privacy_mode=privacy_mode,
                            title_override=title_override,
                            subtitle_override=subtitle_override,
                            llm_title=llm_title,
                            upload_to_immich=upload_to_immich,
                            album=album,
                            duration=duration,
                            duration_source=duration_source,
                            requested_start=date_range.start.date() if start and end else None,
                            requested_end=date_range.end.date() if start and end else None,
                            source=source,
                            memory_key=memory_key,
                            memory_category=memory_category,
                            automation_attempt_id=automation_attempt_id,
                            dry_run=dry_run,
                            no_render=no_render,
                            create_album=create_album,
                            accept_any_provenance=accept_any_provenance,
                        )
                        return

                    run_people = resolve_run_people(
                        client,
                        expression=people_condition,
                        person_names=person_names,
                        person_match=person_match,
                        accounts=household,
                    )

                    # Immich holds the birth date; the bare --birthday flag is
                    # how a run says "use it". Curating one there is what makes
                    # every birthday memory land on the right week.
                    if birthday == "auto" and person_names:
                        found = client.get_person_by_name(person_names[0])
                        try:
                            anchor = birthday_anchor(
                                found.birth_date if found else None,
                                None,
                                person_name=person_names[0],
                            )
                        except ValueError as exc:
                            print_error(str(exc))
                            sys.exit(1)
                        birthday = anchor.strftime(BIRTHDAY_FLAG_FORMAT)
                        print_success("Using the birthday recorded in Immich")

                        # The first resolution ran before the birthday was known
                        # and yielded a stand-in calendar year, so both the
                        # window and the file named after it are redone here.
                        date_result = resolve_date_range(
                            year,
                            start,
                            end,
                            period,
                            birthday,
                            memory_type=memory_type,
                            season=season,
                            month=month,
                            hemisphere=hemisphere,
                            years_back=years_back,
                            on_this_day_target=exact_on_this_day,
                        )
                        if isinstance(date_result, list):
                            date_ranges = date_result
                            date_range = DateRange(
                                start=date_ranges[-1].start, end=date_ranges[0].end
                            )
                        else:
                            date_range = date_result
                            date_ranges = [date_result]
                        print_info(f"Memory window: {date_range.description}")
                        if not output:
                            output_path = build_memory_output_path(
                                output_dir=config.output.output_path,
                                person_names=person_names,
                                memory_type=memory_type,
                                date_range=date_range,
                                container=output_selection.container,
                                person_match=person_match,
                            )

                    # A birthdays film's earlier birthdays are single days years
                    # apart, so most of them are empty and #661's per-window
                    # warning would bury the one that matters — the party itself.
                    from immich_memories.analysis.corpus.validation import (
                        film_may_use,
                    )

                    assets, fetched_photos = fetch_media(
                        history_from=BIRTHDAY_HISTORY_FROM if birthday else None,
                        client=run_windows(client, household),
                        progress=progress,
                        date_ranges=date_ranges,
                        person_ids=run_people.person_ids,
                        person_match=person_match,
                        person_expression=run_people.condition,
                        include_photos=use_photos,
                        face_accounts=run_people.face_accounts,
                        usable=film_may_use(config, accept_any_provenance=accept_any_provenance),
                        stand_in=config.analysis.forwarded_copies_when_short,
                    )
                    if fetched_photos:
                        print_info(f"Found {len(fetched_photos)} photos")

                    # The exact condition the fetch above just read the window with: over
                    # face ids, after the people store and roster resolved every name,
                    # group and uuid. The editorial runtime checks a selected carrier
                    # against THIS, never the raw --person/--people-expression text (#1954).
                    resolved_people_condition = window_condition(
                        run_people.person_ids,
                        person_match=person_match,
                        person_expression=run_people.condition,
                    )

                    # A Live Photo's video half is part of a photograph, not
                    # footage: it must not compete as a video against its own still.
                    assets = drop_live_photo_components(assets, fetched_photos)
                    assets, fetched_photos = holiday_pool(
                        memory_type, assets, fetched_photos, date_ranges
                    )

                    if not assets and not fetched_photos:
                        stop_for_empty_period(date_range)

                    # Display video summary
                    total_dur = sum(a.duration_seconds or 0 for a in assets)
                    print_info(f"Total video duration: {total_dur / 60:.1f} minutes")
                    if fetched_photos:
                        print_info(f"Photo clips to render: {len(fetched_photos)}")

                    # Config fallbacks: CLI flag > config > hardcoded default
                    effective_transition = (
                        transition if transition != "smart" else config.defaults.transition
                    )
                    effective_scale_mode = scale_mode or config.defaults.scale_mode

                    resolved_music = resolve_music_arg(music)

                    result_path, should_upload, album_name = run_pipeline_and_generate(
                        assets=assets,
                        photo_assets=fetched_photos if use_photos else None,
                        include_photos=use_photos and bool(fetched_photos),
                        use_live_photos=use_live_photos,
                        client=client,
                        config=config,
                        progress=progress,
                        duration=duration,
                        duration_source=duration_source,
                        preset_duration=preset_duration,
                        transition=effective_transition,
                        music=resolved_music,
                        music_volume=music_volume,
                        no_music=no_music,
                        original_audio=original_audio,
                        output_path=output_path,
                        output_resolution=resolution,
                        output_orientation=orientation,
                        scale_mode=effective_scale_mode,
                        output_format=output_format,
                        add_date_overlay=add_date,
                        add_place_overlay=add_place,
                        debug_preserve_intermediates=keep_intermediates,
                        privacy_mode=privacy_mode,
                        title_override=title_override,
                        subtitle_override=subtitle_override,
                        llm_title=llm_title,
                        memory_type=memory_type,
                        person_names=person_names,
                        memory_preset_params={
                            **(special_day or {}),
                            **holiday_params,
                            "hemisphere": hemisphere,
                            "birthday": bool(birthday),
                            **birthdays_params(birthday, years_back),
                            "person_names": person_names,
                            "person_display_names": run_people.display_names,
                            "person_match": person_match,
                            **window_record,
                            **accounts_record(household),
                            **(
                                {"person_expression": people_condition.to_dict()}
                                if people_condition is not None
                                else {}
                            ),
                            **(
                                {"person_condition_resolved": (resolved_people_condition.to_dict())}
                                if resolved_people_condition is not None
                                else {}
                            ),
                            "face_accounts": dict(run_people.face_accounts),
                        },
                        date_range=date_range,
                        date_ranges=date_ranges,
                        upload_to_immich=upload_to_immich,
                        album=album,
                        source=source,
                        memory_key=memory_key,
                        memory_category=memory_category,
                        automation_attempt_id=automation_attempt_id,
                        dry_run=dry_run,
                        no_render=no_render,
                        create_album=create_album,
                        accept_any_provenance=accept_any_provenance,
                        owner_required_asset_ids=include_asset,
                        owner_excluded_asset_ids=exclude_asset,
                    )

                print_generation_result(
                    dry_run=dry_run,
                    no_render=no_render,
                    result_path=result_path,
                    should_upload=should_upload,
                    album_name=album_name,
                )

        except ImmichAPIError as e:
            print_error(f"Immich API error: {e}")
            sys.exit(1)
        except GenerationError as e:
            print_error(str(e))
            sys.exit(1)
        except click.ClickException:
            raise
        except Exception as e:  # WHY: CLI top-level error boundary — sanitizes and displays error
            from immich_memories.security import sanitize_error_message

            print_error(f"Error: {sanitize_error_message(described_error(e))}")
            sys.exit(1)
        finally:
            quiet_scope.close()

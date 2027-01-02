"""Film titles follow the owner's text, the app's facts and opt-in translations."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from immich_memories.api.album_refs import FilmScope
from immich_memories.api.album_service import AlbumService
from immich_memories.api.models import Asset, AssetType, ExifInfo, VideoClipInfo
from immich_memories.config.loader import Config
from immich_memories.i18n import SUPPORTED_LOCALES
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.titles.llm_titles import memory_title_facts
from tests.conftest import make_clip
from tests.test_catalogue_translation import Reader
from tests.test_film_subtitle import FakeJudge


def _clip_at(**exif: str) -> VideoClipInfo:
    """A clip whose only distinguishing EXIF is the place field(s) given."""
    now = datetime(2025, 7, 1)
    asset = Asset(
        id="clip-at-place",
        type=AssetType.VIDEO,
        fileCreatedAt=now,
        fileModifiedAt=now,
        updatedAt=now,
        originalFileName="VID_clip-at-place.MOV",
        exifInfo=ExifInfo(**exif),
        duration="0:00:05.000",
    )
    return VideoClipInfo(
        asset=asset, width=1920, height=1080, duration_seconds=5.0, bitrate=10_000_000, codec="hevc"
    )


def _clip_in(city: str) -> VideoClipInfo:
    """A clip whose only distinguishing EXIF is the city it was taken in."""
    return _clip_at(city=city)


_RANGE = DateRange(start=datetime(2025, 7, 1), end=datetime(2025, 7, 14))
# What a special day that began on `_RANGE`'s first day is called when nothing names it.
_ITS_DATE = "1 July 2025"
_ITS_DATE_IN_FRENCH = "1 juillet 2025"


def _config_with_llm(*, opted_in: bool = True) -> Config:
    """A reader configured, and model-written titles turned on (`title_screens.llm_titles`)."""
    return Config(
        tier="full",
        llm={"enabled": True, "base_url": "http://llm.test/v1", "model": "some-model"},
        title_screens={"llm_titles": opted_in},
    )


def _answers(title: str = "Ada and her grandparents", subtitle: str | None = None):
    """Stand in for the reader. WHY: the LLM call is the only boundary here."""
    seen: dict = {}

    def ask(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(title=title, subtitle=subtitle)

    return ask, seen


def test_model_titles_are_off_until_asked_for_even_with_a_reader() -> None:
    # WHY: model-written titles are experimental (#2594); a configured reader alone no longer
    # names a special day.
    ask, seen = _answers(title="Une journée au bowling")

    title, _subtitle, source = resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(opted_in=False),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        ask=ask,
    )

    assert seen == {}
    assert source is None or source.value != "model"
    assert title != "Une journée au bowling"


def test_llm_title_asks_the_model_for_one_run_with_the_setting_off() -> None:
    reader = Reader("Bowling night", "", back_title="Soirée au bowling", back_subtitle="")

    title, _subtitle, source = resolve_film_title(
        enabled=True,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(opted_in=False),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={"title": "Soirée au bowling", "title_locale": "fr"},
        subtitle_reader=lambda: reader,
    )

    assert title == "Bowling night"
    assert source is not None and source.value == "model"


def test_no_llm_title_pins_the_template() -> None:
    """The contact-sheet matrix needs runs before and after to stay comparable."""
    called = []

    title, subtitle, _source = resolve_film_title(
        enabled=False,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="multi_person",
        date_range=_RANGE,
        person_names=["Ada Example"],
        ask=lambda **kwargs: called.append(kwargs),
    )

    assert title is not None
    assert subtitle is None
    assert called == []


def test_requesting_a_title_without_a_model_explains_the_template_fallback(caplog) -> None:
    called = []
    title, subtitle, source = resolve_film_title(
        enabled=True,
        title_override=None,
        subtitle_override="Summer",
        clips=[make_clip("clip-1")],
        config=Config(tier="basic"),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        # WHY: fail visibly if a missing model still reaches the external LLM boundary.
        ask=lambda **kwargs: called.append(kwargs),
    )

    assert (title, subtitle, source) == (_ITS_DATE, "Summer", "fallback")
    assert called == []
    assert "--llm-title needs a configured LLM; using the template title" in caplog.text


def test_a_trip_needs_no_reader() -> None:
    called = []

    title, _subtitle, _source = resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="trip",
        date_range=_RANGE,
        person_names=[],
        ask=lambda **kwargs: called.append(kwargs),
    )

    assert title is None
    assert called == []


def test_the_flag_cannot_make_up_a_trip_name() -> None:
    ask, seen = _answers(title="Under the sandstone cliffs")

    title, _subtitle, _source = resolve_film_title(
        enabled=True,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="trip",
        date_range=_RANGE,
        person_names=[],
        ask=ask,
    )

    assert title is None
    assert seen == {}


def test_an_explicit_title_outranks_the_model() -> None:
    """--title is the user typing the answer; nothing should overrule it."""
    called = []

    title, subtitle, _source = resolve_film_title(
        enabled=True,
        title_override="Our Summer",
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="year_in_review",
        date_range=_RANGE,
        person_names=[],
        ask=lambda **kwargs: called.append(kwargs),
    )

    assert title == "Our Summer"
    assert called == []


def test_a_catalogue_description_is_a_fact_but_no_heading_to_translate() -> None:
    ask, seen = _answers(title="A day at the bowling alley")

    resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={"what": "an afternoon at a themed bowling alley"},
        ask=ask,
    )

    what = "an afternoon at a themed bowling alley"
    assert memory_title_facts({"what": what}).occasion_name == what
    assert seen == {}


def _config_with_llm_locale(locale: str) -> Config:
    return Config(
        tier="full",
        llm={"enabled": True, "base_url": "http://llm.test/v1", "model": "some-model"},
        title_screens={"locale": locale, "llm_titles": True},
    )


def test_a_special_day_can_translate_the_existing_card() -> None:
    reader = Reader(
        "Une journée au bowling", "", back_title="A day at the bowling alley", back_subtitle=""
    )

    title, subtitle, source = resolve_film_title(
        enabled=None,
        title_override="A day at the bowling alley",
        subtitle_override="Someone's first strike",
        clips=[make_clip("clip-1")],
        config=_config_with_llm_locale("fr"),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={
            "title": "A day at the bowling alley",
            "subtitle": "Someone's first strike",
        },
        subtitle_reader=lambda: reader,
    )

    assert (title, subtitle) == ("Une journée au bowling", None)
    assert source is not None and source.value == "model"
    prompt, check = reader.prompts
    assert "English" in check and "Someone's first strike" not in check
    assert "French" in prompt
    assert "A day at the bowling alley" in prompt
    assert "Someone's first strike" in prompt


def test_a_special_day_with_no_model_gets_its_town_and_date() -> None:
    """With no reader configured, an event's title in another language cannot be reworded, and
    no "a day in <town>" stands in for it: the film keeps its town and date."""
    called = []

    title, _subtitle, source = resolve_film_title(
        enabled=None,
        title_override="Bowling night",
        subtitle_override="",
        clips=[_clip_in("Paris")],
        config=Config(tier="basic", title_screens={"locale": "fr"}),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={"title": "Bowling night", "subtitle": ""},
        ask=lambda **kwargs: called.append(kwargs),
    )

    assert (title, source) == (f"Paris, {_ITS_DATE_IN_FRENCH}", "place")
    assert called == []


def test_an_english_film_keeps_the_catalogues_english_title_verbatim() -> None:
    """The catalogue is always English (#1959): for an English film there is
    nothing to reword and no reason to replace it with a place fallback."""
    called = []

    title, subtitle, source = resolve_film_title(
        enabled=None,
        title_override="A day in Lisbon",
        subtitle_override="",
        clips=[_clip_in("Lisbon")],
        config=Config(tier="basic", title_screens={"locale": "en"}),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={"title": "A day in Lisbon", "subtitle": ""},
        ask=lambda **kwargs: called.append(kwargs),
    )

    assert (title, subtitle) == ("A day in Lisbon", "")
    assert source is not None and source.value == "occasion"
    assert called == []


@pytest.mark.parametrize("locale", [loc for loc in SUPPORTED_LOCALES if loc != "en"])
def test_a_birthday_is_named_in_every_non_english_locale_with_no_model(locale: str) -> None:
    """A birth or a birthday is named by the app in the film's language, by first name: the
    catalogue's English title is never shown, and no model is needed."""
    title, _subtitle, source = resolve_film_title(
        enabled=None,
        title_override="Kit's birthday",
        subtitle_override="",
        clips=[_clip_in("Lisbon")],
        config=Config(tier="basic", title_screens={"locale": locale}),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={
            "title": "Kit's birthday",
            "subtitle": "",
            "day": _RANGE.start.date(),
            "occasion": {"kind": "birthday", "people": ["Kit Example"]},
        },
        ask=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("no model is asked")),
    )

    assert title and title != "Kit's birthday"
    assert "Kit" in title and "Example" not in title
    assert source is not None and source.value == "occasion"


def test_an_explicit_cli_title_still_wins_verbatim_on_a_special_day() -> None:
    """A typed --title is not the catalogue's, and must not be sent through
    the occasion prompt or replaced by a place fallback."""
    called = []

    title, subtitle, source = resolve_film_title(
        enabled=None,
        title_override="Grandma's 80th",
        subtitle_override=None,
        clips=[_clip_in("Paris")],
        config=_config_with_llm_locale("fr"),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={"title": "A day at the bowling alley"},
        ask=lambda **kwargs: called.append(kwargs),
    )

    assert (title, subtitle) == ("Grandma's 80th", None)
    assert source is not None and source.value == "override"
    assert called == []


def test_the_occasion_fact_keeps_both_the_catalogues_title_and_its_description() -> None:
    params = {
        "title": "A day at the bowling alley",
        "what": "an afternoon at a themed bowling alley",
    }
    fact = memory_title_facts(params).occasion_name
    assert params["title"] in fact and params["what"] in fact


@pytest.mark.parametrize("answer", [RuntimeError("boom"), None])
def test_a_model_that_fails_or_refuses_leaves_the_town_and_date(answer) -> None:
    reader = FakeJudge(answer or "{}")

    title, _subtitle, source = resolve_film_title(
        enabled=None,
        title_override="A day at the bowling alley",
        subtitle_override="",
        clips=[_clip_in("Paris")],
        config=_config_with_llm_locale("fr"),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={"title": "A day at the bowling alley", "subtitle": ""},
        subtitle_reader=lambda: reader,
    )

    assert reader.prompts
    assert (title, source) == (f"Paris, {_ITS_DATE_IN_FRENCH}", "place")


def test_the_special_day_never_asks_an_album_to_name_it() -> None:
    """WHY the lambda: it stands in for the Immich album read, the only boundary."""
    ask, seen = _answers()

    resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=["Ada Example"],
        album_lookup=lambda: pytest.fail("No album lookup"),
        ask=ask,
    )

    assert seen == {}


def test_a_year_film_in_the_phone_catch_all_gets_its_normal_title_facts() -> None:
    """121 of 127 pictures in a library-scale catch-all: the model hears no album name."""
    cut = [f"p{n:03d}" for n in range(127)]
    everything = {
        "id": "album-everything",
        "albumName": "Everything",
        "assetCount": 38_000,
        "startDate": "2014-02-01T09:00:00.000Z",
        "endDate": "2026-09-20T18:00:00.000Z",
    }

    async def request(method: str, endpoint: str, **kwargs):
        # WHY: stands in for Immich's `GET /albums?assetId=` read, the only boundary.
        return [everything] if kwargs["params"]["assetId"] in cut[:121] else []

    async def version():  # pragma: no cover - never reached
        raise AssertionError

    service = AlbumService(request, version)
    year = DateRange(start=datetime(2024, 1, 1), end=datetime(2024, 12, 31, 23, 59))
    scope = FilmScope(start=year.start, end=year.end, pool=3500)
    ask, seen = _answers(title="2024")

    title, _subtitle, _source = resolve_film_title(
        enabled=True,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="year_in_review",
        date_range=year,
        person_names=[],
        album_lookup=lambda: asyncio.run(service.album_holding_most(cut, scope=scope)),
        ask=ask,
    )

    assert asyncio.run(service.album_holding_most(cut, scope=scope)) is None
    assert seen == {}
    assert title == "2024"


def test_an_album_memory_never_pays_for_the_lookup() -> None:
    """Its own name is already known; one request per asset is not free."""
    asked = []

    resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="album",
        date_range=_RANGE,
        person_names=[],
        memory_preset_params={"album_name": "Old Negatives 75"},
        album_lookup=lambda: asked.append("asked") or "Something Else",
        ask=_answers()[0],
    )

    assert asked == []


def test_an_unanswerable_album_lookup_leaves_the_rest_of_the_facts_alone() -> None:
    ask, seen = _answers()

    def explode() -> str:
        raise RuntimeError("Immich is down")

    resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=["Ada Example"],
        album_lookup=explode,
        ask=ask,
    )

    assert seen == {}


def test_a_name_list_alone_cannot_give_a_day_a_subtitle() -> None:
    """Null beats a guess: the name list must not come back as a consolation."""
    ask, _seen = _answers(subtitle=None)

    title, subtitle, _source = resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=_config_with_llm(),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=["Ada Example", "Grace Example"],
        ask=ask,
    )

    assert (title, subtitle) == (_ITS_DATE, None)


def test_private_clip_descriptions_are_not_a_prompt_for_a_trip() -> None:
    ask, seen = _answers(title="A Fortnight in July", subtitle="2025")

    clip = make_clip("clip-1")
    clip.llm_description = "children running through a sprinkler"

    title, subtitle, _source = resolve_film_title(
        enabled=True,
        title_override=None,
        clips=[clip],
        config=_config_with_llm(),
        memory_type="trip",
        date_range=_RANGE,
        person_names=["Ada Example"],
        ask=ask,
    )

    assert (title, subtitle) == (None, None)
    assert seen == {}


def _translate(config: Config) -> str:
    reader = Reader(
        "Une journée au bowling", "", back_title="A day at the bowling alley", back_subtitle=""
    )
    title, _, source = resolve_film_title(
        enabled=True,
        title_override=None,
        clips=[],
        config=config,
        memory_type="special_day",
        date_range=_RANGE,
        person_names=["Ada Example"],
        memory_preset_params={"title": "A day at the bowling alley", "title_locale": "en"},
        subtitle_reader=lambda: reader,
    )
    assert (title, source) == ("Une journée au bowling", "model")
    prompt, check = reader.prompts
    assert "Ada" not in prompt and "Ada" not in check
    return prompt


def test_nas_selection_can_use_a_configured_llm_for_translation() -> None:
    config = Config(
        tier="basic",
        title_screens={"locale": "fr"},
        llm={"enabled": True, "base_url": "http://llm.test/v1", "model": "m"},
    )
    assert "French" in _translate(config)


def test_a_missing_reader_leaves_the_day_its_date() -> None:
    """A special day without a model configured must not fail the run."""
    title, subtitle, _source = resolve_film_title(
        enabled=None,
        title_override=None,
        clips=[make_clip("clip-1")],
        config=Config(),
        memory_type="special_day",
        date_range=_RANGE,
        person_names=["Ada Example"],
        ask=lambda **_kwargs: None,
    )

    assert (title, subtitle) == (_ITS_DATE, None)


def test_a_plan_that_stops_before_rendering_still_shows_the_title(capsys) -> None:
    """--no-render answers "what will this film be called" without rendering it."""
    from pathlib import Path

    from immich_memories.cli._generation_preview import GenerationPreview, print_generation_preview
    from immich_memories.processing.output_canvas import OutputCanvas
    from immich_memories.processing.timeline_budget import TimelinePlan

    print_generation_preview(
        GenerationPreview(
            memory_type="special_day",
            date_range="Mar 27",
            video_candidates=1,
            live_photo_candidates=0,
            photo_candidates=9,
            selected_videos=1,
            selected_photos=9,
            selected_duration=40.0,
            timeline=TimelinePlan(
                target_duration=60.0,
                content_budget=50.0,
                title_budget=9.5,
                title_duration=3.5,
                ending_duration=4.0,
                divider_duration=2.0,
                max_dividers=1,
                transition_budget=4.0,
            ),
            canvas=OutputCanvas(width=1280, height=720, orientation="landscape"),
            output_path=Path("/day.mp4"),
            upload_intent=False,
            music_policy="disabled",
            title="Lakeside Half 2022",
            subtitle="Ten kilometres of rain",
        )
    )

    printed = capsys.readouterr().out
    assert "Lakeside Half 2022" in printed
    assert "Ten kilometres of rain" in printed


def test_titles_use_the_shared_llm_configuration():
    config = _config_with_llm_locale("fr")
    assert config.llm.enabled
    assert "French" in _translate(config)
    assert "title_llm" not in Config.model_fields


def test_locale_auto_translates_in_the_hosts_language() -> None:
    config = _config_with_llm()
    assert config.title_screens.locale == "auto"
    # WHY: use a French host without changing the operating system.
    with patch("immich_memories.i18n.detect_system_locale", return_value="fr"):
        assert "French" in _translate(config)


def test_explicit_locale_translates_without_asking_the_host() -> None:
    # WHY: the host cannot override a chosen title language.
    with patch("immich_memories.i18n.detect_system_locale") as detect:
        assert "French" in _translate(_config_with_llm_locale("fr"))
        detect.assert_not_called()

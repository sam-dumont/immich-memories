"""Timeline-aware captions (#465): the place shows on change, the date wording
follows the memory's own span."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.config import Config
from immich_memories.config.models.automation import TripsConfig
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.clip_caption import captions_for_timeline


def _clip(date: str | None, place: str | None = None, duration: float = 4.0) -> AssemblyClip:
    return AssemblyClip(
        path=Path("/x.mp4"),
        duration=duration,
        date=date,
        asset_id=f"a-{date}-{place}",
        location_name=place,
    )


class TestPlaceShowsOnChange:
    def test_home_is_named_without_scanning_the_library(self, tmp_path, monkeypatch):
        from types import SimpleNamespace

        from immich_memories.generate_captions import prepare_location_captions

        class Library:
            base_url = "https://immich.example.test/api"
            api_key = "synthetic-test-key"

            def __init__(self):
                self.calls = 0

            def search_metadata(self, **_kwargs):
                self.calls += 1
                raise AssertionError("naming this film must not scan the library")

        # WHY: the library is an external service that captioning should never need.
        library = Library()
        # The home-country lookup is an Immich reverse-geocode request, not a history scan.
        monkeypatch.setattr("immich_memories.generate_captions.known_home_country", lambda _: "BE")
        config = Config()
        config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
        config.trips = TripsConfig(homebase_latitude=50.843, homebase_longitude=4.362)
        config.title_screens.locale = "en"
        params = SimpleNamespace(
            add_place_overlay=True,
            privacy_mode=False,
            film_places=None,
            client=library,
            config=config,
        )
        clips = [_clip("2025-08-01", "Brussels, Belgium")] * 2
        clips[0].latitude, clips[0].longitude = 50.843, 4.362

        prepared = prepare_location_captions(params, clips)

        assert [c.place for c in captions_for_timeline(prepared, place=True)] == [
            "Brussels",
            "",
        ]
        assert library.calls == 0

    def test_missing_gps_keeps_a_named_place_and_country(self):
        from immich_memories.generate_captions import apply_location_captions

        clips = [_clip("2025-08-01", "Brussels, Belgium")]
        prepared = apply_location_captions(clips)

        assert captions_for_timeline(prepared, place=True)[0].place == "Brussels, Belgium"

    @pytest.mark.parametrize(
        "enabled,title,expected",
        [(True, None, "Nice"), (True, "Vacances", "Nice, France"), (False, None, "Nice, France")],
    )
    def test_country_suppression_reads_the_final_opening_title(
        self, tmp_path, enabled, title, expected
    ):
        from datetime import date

        from immich_memories.config.loader import Config
        from immich_memories.generate import GenerationParams
        from immich_memories.generate_captions import prepare_location_captions
        from immich_memories.generate_settings import build_title_settings

        config = Config()
        config.title_screens.enabled = enabled
        config.title_screens.locale = "fr"
        params = GenerationParams(
            clips=[],
            output_path=tmp_path / "film.mp4",
            config=config,
            add_place_overlay=True,
            memory_type="trip",
            title=title,
            memory_preset_params={
                "location_name": "France",
                "trip_start": date(2025, 8, 1),
                "trip_end": date(2025, 8, 7),
            },
        )
        clips = [_clip("2025-08-01", "Nice, France")]
        clips[0].latitude, clips[0].longitude = 43.70, 7.27
        settings = build_title_settings(params, config, clips)
        prepared = prepare_location_captions(params, clips, title_settings=settings)

        assert captions_for_timeline(prepared, place=True)[0].place == expected

    def test_returning_to_a_city_shows_it_again_but_missing_metadata_does_not(self):
        from immich_memories.generate_captions import apply_location_captions

        # The test home is the Royal Palace in Brussels, a public landmark.
        home = (50.843, 4.362)
        clips = [
            _clip("2025-08-01", "De Haan, Belgium"),
            _clip("2025-08-02", "Brussels, Belgium"),
            _clip("2025-08-03", "De Haan, Belgium"),
            _clip("2025-08-03", None),
            _clip("2025-08-03", "De Haan, Belgium"),
            _clip("2025-08-04", "Nice, France"),
        ]
        clips[1].latitude, clips[1].longitude = home
        prepared = apply_location_captions(clips)

        assert clips[1].location_name == "Brussels, Belgium", "maps keep the original name"
        assert [c.place for c in captions_for_timeline(prepared, place=True)] == [
            "De Haan, Belgium",
            "Brussels",
            "De Haan",
            "",
            "",
            "Nice, France",
        ]

    @pytest.mark.parametrize(
        "home,title,places,expected",
        [
            ("BE", "", ["Laeken, Belgium", "Bruges, Belgium"], ["Laeken", "Bruges"]),
            ("BE", "UNE SEMAINE EN FRANCE", ["Nice, France", "Paris, France"], ["Nice", "Paris"]),
            (
                "BE",
                "Vacances",
                ["Nice, France", "Nice, France", None, "Paris, France"],
                ["Nice, France", "", "", "Paris"],
            ),
            (
                "BE",
                "EN FRANCE",
                ["Nice, France", "Rome, Italy", "Paris, France", "Laeken, Belgium"],
                ["Nice", "Rome, Italie", "Paris, France", "Laeken"],
            ),
            (
                None,
                "",
                ["Paris, France", "Paris, United States"],
                ["Paris, France", "Paris, États-Unis"],
            ),
            (None, "", ["France", "France", "Nice, France"], ["France", "", "Nice"]),
            (None, "FRANCELAND", ["Nice, France"], ["Nice, France"]),
            (None, "À CHYPRE", ["Nicosia, Cyprus"], ["Nicosia"]),
            ("US", "", ["Boston, United States of America"], ["Boston"]),
            (None, "AUX ÉTATS-UNIS", ["Boston, United States of America"], ["Boston"]),
        ],
    )
    def test_countries_follow_borders_and_cities_follow_place_changes(
        self, home, title, places, expected
    ):
        from immich_memories.generate_captions import apply_location_captions

        clips = [_clip("2025-08-01", name) for name in places]
        prepared = apply_location_captions(
            clips, locale="fr", home_country=home, opening_title=title
        )

        assert [c.place for c in captions_for_timeline(prepared, place=True)] == expected
        assert [c.location_name for c in prepared] == places

    def test_a_repeated_place_is_shown_once(self):
        clips = [
            _clip("2025-08-02", "Nice, France"),
            _clip("2025-08-03", "Nice, France"),
            _clip("2025-08-04", "Nice, France"),
        ]

        captions = captions_for_timeline(clips, place=True)

        assert captions[0].place == "Nice, France"
        assert captions[1].place == ""
        assert captions[2].place == ""

    def test_a_place_change_shows_again(self):
        clips = [
            _clip("2025-08-02", "Nice, France"),
            _clip("2025-08-10", "Jette, Belgium"),
            _clip("2025-08-11", "Jette, Belgium"),
        ]

        captions = captions_for_timeline(clips, place=True)

        assert [c.place for c in captions] == ["Nice, France", "Jette, Belgium", ""]

    def test_a_clip_without_a_place_does_not_reset_the_run(self):
        """EXIF gaps are common inside one event; an unknown place between two
        captions of the same place must not make the third repeat it."""
        clips = [
            _clip("2025-08-02", "Nice, France"),
            _clip("2025-08-03", None),
            _clip("2025-08-04", "Nice, France"),
        ]

        captions = captions_for_timeline(clips, place=True)

        assert [c.place for c in captions] == ["Nice, France", "", ""]

    def test_place_off_means_no_places(self):
        captions = captions_for_timeline([_clip("2025-08-02", "Nice, France")], place=False)

        assert captions[0].place == ""


class TestDateWordingFollowsTheSpan:
    """ "10 Aug 2025" inside an August-2025 memory restates the video's own
    premise; "Sunday 10" carries the actual information (#465)."""

    def test_repeated_dates_stay_silent_across_metadata_gaps(self):
        clips = [_clip("2025-08-10"), _clip(None), _clip("2025-08-10"), _clip("2025-08-11")]

        assert [c.date for c in captions_for_timeline(clips)] == ["Sunday 10", "", "", "Monday 11"]

    def test_a_single_month_span_uses_weekday_and_day(self):
        clips = [_clip("2025-08-02"), _clip("2025-08-10"), _clip("2025-08-29")]

        captions = captions_for_timeline(clips)

        assert captions[0].date == "Saturday 2"
        assert captions[1].date == "Sunday 10"
        assert captions[2].date == "Friday 29"

    def test_a_multi_month_span_within_a_year_adds_the_month(self):
        clips = [_clip("2025-06-21"), _clip("2025-08-10")]

        captions = captions_for_timeline(clips)

        assert captions[0].date == "21 June"
        assert captions[1].date == "10 August"

    def test_a_multi_year_span_keeps_the_full_date(self):
        clips = [_clip("2024-12-31"), _clip("2025-01-01")]

        captions = captions_for_timeline(clips)

        assert captions[0].date == "31 December 2024"
        assert captions[1].date == "1 January 2025"

    def test_a_clip_without_a_date_gets_no_date_caption(self):
        captions = captions_for_timeline([_clip(None), _clip("2025-08-10")])

        assert captions[0].date == ""
        assert captions[1].date == "Sunday 10"

    def test_the_wording_follows_the_locale(self):
        """The server's locale, not the developer's: a French library says
        Dimanche, and the multi-month form uses the French month name."""
        captions = captions_for_timeline([_clip("2025-08-10")], locale_code="fr")

        assert captions[0].date == "Dimanche 10"

        juin, aout = captions_for_timeline(
            [_clip("2025-06-21"), _clip("2025-08-10")], locale_code="fr"
        )
        assert juin.date == "21 juin"
        assert aout.date == "10 août"

    @pytest.mark.parametrize(
        ("locale", "day_month", "full"),
        [
            ("de", "10. August", "10. August 2025"),
            ("es", "10 de agosto", "10 de agosto de 2025"),
            ("pl", "10 sierpnia", "10 sierpnia 2025"),
            ("ru", "10 августа", "10 августа 2025 г."),
            ("ja", "8月10日", "2025年8月10日"),
            ("zh-Hans", "8月10日", "2025年8月10日"),
            ("ko", "8월 10일", "2025년 8월 10일"),
        ],
    )
    def test_a_date_is_written_the_way_its_language_writes_it(self, locale, day_month, full):
        # "14 8月" and "14 Sierpień" were the English word order with the local month.
        _, within_year = captions_for_timeline(
            [_clip("2025-06-21"), _clip("2025-08-10")], locale_code=locale
        )
        _, across_years = captions_for_timeline(
            [_clip("2024-06-21"), _clip("2025-08-10")], locale_code=locale
        )

        assert (within_year.date, across_years.date) == (day_month, full)


class TestCaptionFilters:
    """Readable translucent context, with consistent corners in both orientations."""

    def _filters(self, caption=None, w=1920, h=1080, **kw):
        from immich_memories.processing.clip_caption import ClipCaption, caption_filters

        if caption is None:
            caption = ClipCaption(place="Jette, Belgium", date="Thursday 14")
        return caption_filters(caption, w, h, **kw)

    def test_place_top_left_and_date_bottom_right(self):
        place_f, date_f = self._filters()

        # 1080 short side: inset = round(1080*0.055) = 59, line = round(48*1.05) = 50
        assert place_f.endswith(":x=59:y=59")
        assert date_f.endswith(":x=w-tw-59:y=h-59-50")

    def test_the_text_is_uppercase(self):
        place_f, date_f = self._filters()

        assert "JETTE, BELGIUM" in place_f
        assert "THURSDAY 14" in date_f

    def test_portrait_uses_the_same_corner_insets_as_landscape(self):
        """Review decision: portrait mirrors landscape — close to each corner."""
        land = self._filters(w=1920, h=1080)
        port = self._filters(w=1080, h=1920)

        assert land[0].endswith(":x=59:y=59") and port[0].endswith(":x=59:y=59")
        assert land[1].endswith(":x=w-tw-59:y=h-59-50")
        assert port[1].endswith(":x=w-tw-59:y=h-59-50")

    def test_an_empty_side_is_not_drawn(self):
        from immich_memories.processing.clip_caption import ClipCaption

        only_date = self._filters(ClipCaption(date="Sunday 10"))

        assert len(only_date) == 1
        assert "SUNDAY 10" in only_date[0]

    def test_nothing_to_say_draws_nothing(self):
        from immich_memories.processing.clip_caption import ClipCaption

        assert self._filters(ClipCaption()) == []

    def test_the_title_font_is_used_when_available(self):
        filters = self._filters(font_path="/fonts/outfit.ttf")

        assert all("fontfile=/fonts/outfit.ttf:" in f for f in filters)

    def test_a_dark_outline_keeps_text_legible_over_bright_content(self):
        """Measured on the proof sheet: a shadow alone vanishes on white."""
        for f in self._filters():
            assert "borderw=" in f and "bordercolor=black@" in f

    def test_the_caption_is_smaller_than_a_title(self):
        import re

        (date_f,) = self._filters(
            caption=__import__(
                "immich_memories.processing.clip_caption", fromlist=["ClipCaption"]
            ).ClipCaption(date="Sunday 10")
        )

        assert int(re.search(r"fontsize=(\d+)", date_f).group(1)) == 48


class TestDissolveWindows:
    @pytest.mark.parametrize(
        ("shows", "window"),
        [((0.0, 1.0), (15, 30)), ((2.0, math.inf), (60, 75)), ((0.0, 0.2), (15, 15))],
    )
    def test_a_group_of_pictures_shows_its_caption_only_over_the_picture_it_names(
        self, shows, window
    ):
        """Never over the others, not even when nothing is left of its time."""
        from immich_memories.processing.clip_caption import caption_frame_windows

        group = replace(_clip("2025-08-02", duration=3.0), caption_shows=shows)
        clips = [_clip("2025-08-01"), group, _clip("2025-08-03")]
        windows = caption_frame_windows(clips, ["fade", "fade"], fps=30, fade_frames=15)

        assert windows[1] == window

    def test_a_clip_shorter_than_its_two_fades_still_shows_its_caption(self):
        """Two 15-frame fades leave no body in a 0.8s clip.

        An impossible window (`gte(n,15)*lt(n,9)`) is never true, so the clip
        would lose its caption with nothing in the render to show for it.
        """
        from immich_memories.processing.clip_caption import (
            ClipCaption,
            caption_filters,
            caption_frame_windows,
        )

        clips = [_clip("2025-08-01"), _clip("2025-08-02", duration=0.8), _clip("2025-08-03")]
        windows = caption_frame_windows(clips, ["fade", "fade"], fps=30, fade_frames=15)

        (drawn,) = caption_filters(
            ClipCaption(date="Saturday 2"), 1920, 1080, frame_window=windows[1]
        )
        assert "enable=" not in drawn


class TestCaptionsOutsideTheCaptionFont:
    """A caption the caption font cannot draw is laid over as an image (#1101)."""

    def _filters(self, caption):
        from immich_memories.processing.clip_caption import caption_filters, caption_font_path

        return caption_filters(caption, 1920, 1080, font_path=caption_font_path())

    def test_a_greek_place_becomes_an_overlay(self):
        from immich_memories.processing.clip_caption import ClipCaption

        (place,) = self._filters(ClipCaption(place="Ηράκλειο, Ελλάδα"))

        assert place.startswith("null[place_frame];movie=/")
        assert "overlay=x=" in place

    def test_a_hebrew_date_becomes_an_overlay_but_a_latin_one_does_not(self):
        from immich_memories.processing.clip_caption import ClipCaption

        latin, hebrew = (
            self._filters(ClipCaption(date=date_text))[0] for date_text in ("5 JAN", "ה׳ 5")
        )

        assert latin.startswith("drawtext=")
        assert hebrew.startswith("null[date_frame]")


class TestAnFFmpegWithoutDrawtext:
    """Some static FFmpeg builds leave drawtext out; a caption is then an image, never a hole."""

    def test_every_caption_becomes_an_overlay(self):
        from immich_memories.processing.clip_caption import (
            ClipCaption,
            caption_filters,
            caption_font_path,
        )

        place, date = caption_filters(
            ClipCaption(place="Brussels", date="Saturday 5"),
            1920,
            1080,
            font_path=caption_font_path(),
            drawtext=False,
        )

        assert place.startswith("null[place_frame];movie=/")
        assert date.startswith("null[date_frame];movie=/")
        assert "drawtext" not in place + date

    def test_a_caption_with_no_font_to_draw_it_is_left_out(self, caplog):
        from immich_memories.processing.clip_caption import ClipCaption, caption_filters

        filters = caption_filters(
            ClipCaption(place="Brussels", date="Saturday 5"), 1920, 1080, drawtext=False
        )

        assert filters == []
        assert "drawtext" in caplog.text


class TestTheDrawtextProbe:
    def _probe(self, monkeypatch, listing: str) -> bool:
        from types import SimpleNamespace

        from immich_memories.processing import caption_image

        caption_image.drawtext_available.cache_clear()
        # WHY: this machine's FFmpeg has drawtext; the listing is what a build without it prints.
        monkeypatch.setattr(
            caption_image.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=listing)
        )
        try:
            return caption_image.drawtext_available()
        finally:
            caption_image.drawtext_available.cache_clear()

    def test_a_build_that_lists_drawtext_has_it(self, monkeypatch):
        listing = " T.C drawtext          V->V       Draw text on top of video frames.\n"

        assert self._probe(monkeypatch, listing) is True

    def test_a_build_that_lists_only_subtitles_does_not(self, monkeypatch):
        listing = (
            " ... subtitles         V->V       Render text subtitles onto input video.\n"
            " ..C movie             |->N       Read from a movie source.\n"
        )

        assert self._probe(monkeypatch, listing) is False


def test_the_decoder_draws_its_caption_as_an_image_when_ffmpeg_has_no_drawtext(monkeypatch):
    from immich_memories.processing import streaming_frame_decoder
    from immich_memories.processing.clip_caption import ClipCaption, caption_font_path
    from immich_memories.processing.streaming_frame_decoder import make_decoder

    # WHY: stand in for the FFmpeg build that broke captioned clips (no drawtext filter).
    monkeypatch.setattr(streaming_frame_decoder, "drawtext_available", lambda: False)
    decoder = make_decoder(
        _clip("2025-07-05"),
        0,
        1280,
        720,
        30,
        caption=ClipCaption(date="Saturday 5"),
        caption_font=caption_font_path(),
    )

    graph = decoder._build_vf()

    assert "drawtext" not in graph
    assert "movie=" in graph


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en", "Sunday 10"),
        ("fr", "Dimanche 10"),
        ("de", "Sonntag, 10."),
        ("pl", "Niedziela, 10"),
        ("pt-BR", "Domingo, 10"),
        ("ru", "Воскресенье, 10"),
    ],
)
def test_a_weekday_and_day_follow_the_languages_own_order(locale, expected):
    # "Sonntag 10" was the English shape with a German weekday; German writes "Sonntag, 10.".
    captions = captions_for_timeline([_clip("2025-08-10")], locale_code=locale)

    assert captions[0].date == expected


def test_a_japanese_weekday_follows_its_day():
    captions = captions_for_timeline([_clip("2025-08-10")], locale_code="ja")

    assert captions[0].date == "10日日曜日"


def _film(*rows):
    """Clips from (day, place, undated, unplaced)."""
    return [
        SimpleNamespace(date=day, location_name=place, undated=undated, unplaced=unplaced)
        for day, place, undated, unplaced in rows
    ]


def test_the_day_comes_back_with_the_first_shot_after_an_undated_one():
    """Even when it is the day that was written last."""
    said = captions_for_timeline(
        _film(
            ("2025-04-06", "Home", False, False),
            ("2025-04-06", "Shore", True, True),
            ("2025-04-06", "Town", True, True),
            ("2025-04-06", "Home", False, False),
            ("2025-05-01", "Home", False, False),
        ),
        place=True,
    )

    assert [bool(one.date) for one in said] == [True, False, False, True, True]
    # The film never said that it left.
    assert [one.place for one in said] == ["Home", "", "", "", ""]


def test_an_undated_shot_still_names_a_new_place():
    said = captions_for_timeline(
        _film(("2025-04-06", "Home", False, False), ("2025-04-09", "Shore", True, False)),
        place=True,
    )

    assert (said[1].date, said[1].place) == ("", "Shore")

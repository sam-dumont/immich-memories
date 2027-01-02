"""An outing can use both the lettering Immich saw and a strictly local second reading."""

import time
from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.events.picture_signs import local_reader, read_banners
from immich_memories.analysis.events.signs import SignPicture, words_by_picture
from immich_memories.config import Config
from immich_memories.tracks.events import EventShot


def photos(n):
    return tuple(
        SignPicture(
            str(i),
            datetime(2032, 4, 5) + timedelta(minutes=i),
            ("OAKFORD",),
            captioned=True,
            shows=EventShot.START if i == n - 1 else EventShot.COURSE,
        )
        for i in range(n)
    )


def test_one_banner_is_still_one_picture_when_both_readers_see_it():
    asked = []

    def read(key):
        asked.append(key)
        return ("OAKFORD", "RIDGE CLASSIC")

    from dataclasses import replace

    source = photos(60)
    signs = read_banners((replace(source[0], lines=("RIDGE", "CLASSIC")), *source[1:]), read)
    assert len(asked) == len(set(asked)) == 40
    assert "59" in asked
    assert len(signs) == 60
    assert signs[-1].lines == ("OAKFORD", "RIDGE CLASSIC")
    assert words_by_picture(signs)["59"] == {"oakford", "ridge", "classic"}


def test_both_banners_are_read_before_pictures_without_text():
    from dataclasses import replace

    source = photos(63)
    pictures = (*source[:37], *(replace(p, lines=(), shows=None) for p in source[37:]))
    asked = []

    def read(key):
        asked.append(key)
        return ("OAKFORD TRAIL",) if key in {"3", "5"} else ()

    read_banners(pictures, read)
    assert {"3", "5"} <= set(asked)
    assert set(asked[:37]) == {str(i) for i in range(37)}


def test_a_busy_outing_gets_at_most_forty_readings():
    asked = []
    read_banners(photos(300), lambda key: asked.append(key) or ())
    assert len(asked) <= 40
    assert asked[0] == "299"


def test_a_slow_reading_finishes_but_no_new_one_starts_after_two_minutes(monkeypatch):
    now = 15.0
    asked = []

    def read(key):
        nonlocal now
        asked.append(key)
        now += 61
        return ()

    # WHY: let the local model spend two minutes on two pictures without waiting.
    monkeypatch.setattr(time, "monotonic", lambda: now)
    read_banners(photos(6), read)
    assert len(asked) == 2


def test_only_read_detected_events_and_do_not_lose_immich_when_the_model_fails():
    plain = (SignPicture("x", datetime(2031, 3, 5), ("BANK",)),)
    assert read_banners(plain, lambda _: pytest.fail("ordinary day")) == plain

    def unavailable(key):
        raise TimeoutError

    assert read_banners(photos(3), unavailable) == photos(3)


@pytest.mark.parametrize(
    "base",
    [
        "https://model.example",
        "http://192.168.1.1",
        "http://localhost.example",
        "http://127.0.0.1@outside.example",
    ],
)
def test_a_nonlocal_model_is_never_given_a_sign(base):
    cfg = Config()
    cfg.title_screens.llm_titles = True
    cfg.llm = cfg.llm.model_copy(
        update={
            "enabled": True,
            "model": "reader",
            "provider": "openai-compatible",
            "base_url": base,
        }
    )
    assert local_reader(cfg) is None


def test_a_preview_never_needs_fetching_and_the_model_only_transcribes(tmp_path, monkeypatch):
    from immich_memories.cache.thumbnail_cache import ThumbnailCache

    cfg = Config()
    cfg.llm = cfg.llm.model_copy(
        update={
            "enabled": True,
            "model": "reader",
            "provider": "openai-compatible",
            "base_url": "http://127.0.0.1:8082/v1",
        }
    )
    assert local_reader(cfg) is None
    cfg.title_screens.llm_titles = True
    cache = ThumbnailCache(tmp_path)
    cache.put("held", "preview", b"picture")

    async def local(prompt, **kw):
        assert kw["images"] == (b"picture",)
        assert "held" not in prompt
        return '["NORTHBANK","CUP","2031"]'

    # WHY: no local model is required by the unit suite.
    monkeypatch.setattr("immich_memories.analysis.events.picture_signs.query_llm", local)
    read = local_reader(cfg, cache=cache)
    assert read and read("missing") == ()
    assert read("held") == ("NORTHBANK", "CUP", "2031")


def test_a_film_combines_two_readings_and_remembers_the_result(tmp_path, monkeypatch):
    from immich_memories.db import open_store
    from tests.store.test_event_names import banners, captioned, race, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.title_screens.llm_titles = True
    cfg.llm = cfg.llm.model_copy(
        update={
            "enabled": True,
            "model": "reader",
            "provider": "openai-compatible",
            "base_url": "http://127.0.0.1:8082/v1",
        }
    )
    store = open_store(cfg)
    captioned(store, "Runners at the finish line", "race-00", "race-04", "race-08")
    immich = banners("race-00", "race-04", said="OAKFORD TRAIL 2024")
    calls = []

    def read(key):
        calls.append(key)
        return ("OAKFORD TRAIL 2024",) if key == "race-08" else ()

    # WHY: test the combined decision without a vision server.
    monkeypatch.setattr(
        "immich_memories.analysis.events.picture_signs.local_reader", lambda _config: read
    )
    assert title(store, cfg, immich, race()) == "Oakford Trail · 2024"
    assert "race-08" in calls
    before = len(calls)
    assert title(store, cfg, immich, race()) == "Oakford Trail · 2024"
    assert len(calls) == before


def test_a_day_subtitle_made_of_filler_and_people_is_not_evidence():
    from immich_memories.titles.film_stories import FilmStories, FilmStory
    from immich_memories.titles.film_subtitle import checked_day_lines

    stories = FilmStories(stories=(FilmStory("The outing", "major", people=("Kit Example",)),))
    assert checked_day_lines(
        "Oakford", "A day at home with Kit", params={}, stories=stories, people=[], locale="en"
    ) == ("Oakford", None)


def test_disabling_model_titles_skips_the_picture_model_for_this_film(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from immich_memories.analysis.events.film import event_reader
    from immich_memories.db import open_store
    from tests.store.test_event_names import banners, captioned, race

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.title_screens.llm_titles = True
    store = open_store(cfg)
    captioned(store, "Runners at the finish line", "race-00", "race-04", "race-08")
    immich = banners("race-00", "race-04", said="OAKFORD TRAIL 2024")
    calls = []
    # WHY: no actual model is consulted.
    monkeypatch.setattr(
        "immich_memories.analysis.events.picture_signs.local_reader",
        lambda cfg: calls.append(cfg.title_screens.llm_titles),
    )
    reader = event_reader(
        [SimpleNamespace(asset=p) for p in race()], [], cfg, immich, False, model_titles=False
    )
    assert reader and reader() == "Oakford Trail · 2024"
    assert not any(calls)
    assert cfg.title_screens.llm_titles


def test_a_repeated_transcription_without_any_independent_words_is_not_proof():
    from dataclasses import replace

    from immich_memories.analysis.events.signs import name_on_signs

    pictures = tuple(
        replace(p, lines=(), proves=False, taken=p.taken + timedelta(minutes=10 * i))
        for i, p in enumerate(photos(5))
    )
    signs = read_banners(
        pictures, lambda key: ("OAKFORD STARLIGHT MARCH 2032",) if int(key) < 3 else ()
    )
    result = name_on_signs(signs, ("Oakford",))
    assert result is None or not result.sure


def test_two_split_readings_can_complete_a_course_printed_on_another_sign():
    from dataclasses import replace

    a, b, finish = photos(3)
    source = (
        replace(a, lines=("START",)),
        replace(b, lines=("START",)),
        replace(finish, lines=("OAKFORD", "BAYFIELD")),
    )
    signs = read_banners(
        source, lambda key: ("OAKFORD", "BAYFIELO", "CLASSIC") if key != finish.asset_id else ()
    )
    assert {"oakford", "bayfield", "classic"} <= words_by_picture(signs)[a.asset_id]


def test_generic_ocr_words_cannot_confirm_a_model_only_name():
    from dataclasses import replace

    pictures = tuple(replace(p, lines=("START", "CLASSIC")) for p in photos(4))
    assert read_banners(pictures, lambda _: ("OAKFORD CLASSIC 2032",)) == pictures


def test_a_repeated_word_on_one_banner_cannot_complete_a_split_heading():
    from dataclasses import replace

    a, b = photos(2)
    pictures = (a, replace(b, lines=("OAKFORD", "BAYFIELD")))
    signs = read_banners(
        pictures, lambda key: ("OAKFORD", "BAYFIELD", "CLASSIC") * 2 if key == a.asset_id else ()
    )
    assert "classic" not in words_by_picture(signs)[a.asset_id]


def test_a_town_on_a_sign_cannot_confirm_an_invented_event_name():
    pictures = photos(4)
    signs = read_banners(pictures, lambda _: ("OAKFORD STARLIGHT MARCH 2032",))
    assert signs == pictures


def test_a_town_does_not_confirm_a_model_only_event_kind_or_year():
    source = photos(4)
    assert read_banners(source, lambda _: ("OAKFORD CLASSIC 2032",)) == source

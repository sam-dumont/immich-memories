"""One bad result cannot prove an event or stop unrelated lookups."""

from datetime import date

from immich_memories.analysis.events.proof import proves


def test_a_footer_cannot_redate_an_earlier_edition():
    for footer in ("Copyright 2030", "© 2030", "Updated in 2030"):
        assert not proves(
            f"Oakford Gravel Classic cycling. 12 May, Oakford. Results of edition 2025. {footer}",
            name="Oakford Gravel Classic",
            day=date(2030, 5, 12),
            places=["Oakford"],
        )


def test_a_failed_model_does_not_suspend_the_search_provider(tmp_path, monkeypatch):
    from datetime import datetime

    import pytest

    from immich_memories.analysis.events import film
    from immich_memories.analysis.events.records import may_search
    from immich_memories.analysis.events.search import Result, SearchUnavailable
    from immich_memories.config import Config
    from immich_memories.db import now_db, open_store

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.network.event_search = "duckduckgo"
    cfg.title_screens.llm_titles = True
    cfg.llm.enabled = True
    cfg.llm.model = "reader"
    store = open_store(cfg)
    # WHY: exercise the real lookup on public results without sending a query.
    monkeypatch.setattr(
        film.DuckDuckGo,
        "search",
        lambda *_: [Result("Brookfield Parade", "https://sample.example/", "")],
    )

    async def broken(*args, **kwargs):
        raise ConnectionError

    # WHY: a failed text-model connection is independent of the web service.
    monkeypatch.setattr("immich_memories.analysis.llm.query.query_llm", broken)
    lookup = film._lookup_for(cfg, store, [])
    assert lookup
    with pytest.raises(SearchUnavailable):
        lookup.find(film.Outing(datetime(2031, 3, 7), ("Brookfield",), "gb", ("en",)))
    assert may_search(store, "duckduckgo", now_db())


def test_invalid_redirect_is_one_missing_page():
    import httpx

    from immich_memories.analysis.events.search import read_page

    def redirect(request):
        return httpx.Response(302, headers={"Location": "http://[bad/"})

    # WHY: a broken redirect is served from memory so no page leaves this test.
    with httpx.Client(transport=httpx.MockTransport(redirect)) as client:
        assert read_page(client, "https://a.example/", allowed=lambda _: True) is None

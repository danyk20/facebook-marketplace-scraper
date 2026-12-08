"""
The parallel detail phase: visit_all_listings(workers=N) and scrape(detail_workers=N).

The unit tests' fake site (conftest) is served to each worker's own headless
browser by mock_worker_context_factory, so the parallel path runs for real -
threads, a Playwright per thread, the storage state copied from the main
session - without touching facebook.com. The main session is a mock too.
"""

import inspect
import os
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import Error as PlaywrightError

from fb_scraper import browser, scraper
from fb_scraper.scraper import DEFAULT_DETAIL_WORKERS, LoginRequiredError, scrape, visit_all_listings
from tests.conftest import default_detail_html, rental_detail_html, structural_detail_html

SELLER_LISTINGS = ["111", "222", "333"]
ALL_IDS = ("111", "112", "113", "114", "115", "116", "117")


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    monkeypatch.setattr(browser, "GOTO_RETRY_DELAY_S", 0)


def seller_html(listing_id, seller_listing_ids=SELLER_LISTINGS, seller_name="Jane Seller"):
    return structural_detail_html(
        listing_id,
        title=f"Cool Item {listing_id}",
        price="CHF50",
        posted="5 weeks ago",
        description_header="Seller's description",
        description="A great item.",
        location="Bern, BE",
        approx_caption="Location is approximate",
        seller_header="Seller information",
        picks_header="Today's picks",
        condition_label="Condition",
        condition_value="New",
        seller_name=seller_name,
        seller_id="900000000000123",
        seller_photo_url="https://scontent.example.net/jane_avatar.jpg",
        seller_joined="Joined Facebook in 2019",
        seller_listing_ids=seller_listing_ids,
    )


def mixed_detail_map():
    """Listings of every shape the detail extraction handles: plain ones, a
    rental, structural pages with a seller dialog, and the legacy text layout."""
    return {
        "111": default_detail_html("111"),
        "112": rental_detail_html("112"),
        "113": seller_html("113"),
        "114": default_detail_html("114", condition="Gebraucht"),
        "115": seller_html("115", seller_name="Other Seller"),
        "116": rental_detail_html("116", price="700 CHF/month", location="Zürich, ZH"),
        "117": seller_html("117"),
    }


def listings(*ids):
    return [
        {
            "listing_id": i,
            "title": f"Tile {i}",
            "price": "1.000 CHF",
            "location": "Bern, BE",
            "url": "x",
            "image_url": None,
        }
        for i in ids
    ]


def aborting(make_worker, pattern, error="connectionreset"):
    """A worker_context like `make_worker`'s, with requests matching `pattern`
    aborted. Playwright tries the most recently registered route first, so
    this one wins over the fake site's handler."""

    @contextmanager
    def worker_context(storage_state):
        with make_worker(storage_state) as context:
            context.route(pattern, lambda route: route.abort(error))
            yield context

    return worker_context


@contextmanager
def worker_that_wont_start(storage_state):
    raise RuntimeError("no browser for you")
    yield  # pragma: no cover - never reached; makes this a generator context manager


def test_parallel_visit_matches_sequential_in_input_order(mock_context_factory, mock_worker_context_factory):
    detail_map = mixed_detail_map()
    items = listings(*ALL_IDS)

    page = mock_context_factory(detail_html_map=detail_map).new_page()
    sequential = visit_all_listings(page, items, delay=0, verbose=False, workers=1)
    page.close()

    page = mock_context_factory(detail_html_map=detail_map).new_page()
    parallel = visit_all_listings(
        page,
        items,
        delay=0,
        verbose=False,
        workers=3,
        worker_context=mock_worker_context_factory(detail_html_map=detail_map),
    )
    page.close()

    assert [v["listing_id"] for v in parallel] == list(ALL_IDS)
    assert parallel == sequential
    assert parallel[1]["is_rental"] is True
    assert parallel[2]["seller_listing_count"] == 3


def test_seller_dialog_is_opened_once_per_seller(mock_context_factory, monkeypatch):
    """Four listings by one seller: the "other listings" dialog is read once
    and its ids are reused, and every listing still gets the full list."""
    detail_map = {lid: seller_html(lid) for lid in ("111", "112", "113", "114")}
    calls = []
    real_fetch = scraper._fetch_seller_listing_ids

    def counting_fetch(page, seller_name, max_scrolls=6):
        calls.append(seller_name)
        return real_fetch(page, seller_name, max_scrolls)

    monkeypatch.setattr(scraper, "_fetch_seller_listing_ids", counting_fetch)
    page = mock_context_factory(detail_html_map=detail_map).new_page()
    visited = visit_all_listings(page, listings("111", "112", "113", "114"), delay=0, verbose=False, workers=1)
    page.close()

    assert calls == ["Jane Seller"]
    expected_urls = [f"https://www.facebook.com/marketplace/item/{i}/" for i in SELLER_LISTINGS]
    for v in visited:
        assert v["seller_listing_count"] == 3
        assert v["seller_listing_urls"] == expected_urls


def test_empty_seller_dialog_is_tried_again_for_the_next_listing(mock_context_factory, monkeypatch):
    """A dialog that came up empty isn't remembered, so the next listing by
    the same seller opens it again - as the code did before the cache."""
    detail_map = {lid: seller_html(lid, seller_listing_ids=[]) for lid in ("111", "112")}
    calls = []
    real_fetch = scraper._fetch_seller_listing_ids

    def counting_fetch(page, seller_name, max_scrolls=6):
        calls.append(seller_name)
        return real_fetch(page, seller_name, max_scrolls)

    monkeypatch.setattr(scraper, "_fetch_seller_listing_ids", counting_fetch)
    page = mock_context_factory(detail_html_map=detail_map).new_page()
    visit_all_listings(page, listings("111", "112"), delay=0, verbose=False, workers=1)
    page.close()

    assert calls == ["Jane Seller", "Jane Seller"]


def test_listing_that_wont_load_in_a_worker_keeps_the_rest(mock_context_factory, mock_worker_context_factory):
    detail_map = mixed_detail_map()
    worker_context = aborting(mock_worker_context_factory(detail_html_map=detail_map), "**/marketplace/item/222/**")
    page = mock_context_factory(detail_html_map=detail_map).new_page()
    visited = visit_all_listings(
        page, listings("111", "222", "113"), delay=0, verbose=False, workers=2, worker_context=worker_context
    )
    page.close()

    assert [v["listing_id"] for v in visited] == ["111", "222", "113"]
    assert "ERR_CONNECTION_RESET" in visited[1]["detail_error"]
    assert visited[1]["title"] == "Tile 222" and visited[1]["seller_listing_urls"] == []
    assert visited[0]["condition"] == "Neu" and "detail_error" not in visited[0]
    assert visited[2]["seller_listing_count"] == 3


def test_consecutive_failures_in_parallel_stop_the_run(mock_context_factory, mock_worker_context_factory, monkeypatch):
    monkeypatch.setattr(scraper, "MAX_CONSECUTIVE_DETAIL_FAILURES", 2)
    detail_map = mixed_detail_map()
    worker_context = aborting(mock_worker_context_factory(detail_html_map=detail_map), "**/marketplace/item/**")
    page = mock_context_factory(detail_html_map=detail_map).new_page()
    with pytest.raises(PlaywrightError, match="ERR_CONNECTION_RESET"):
        visit_all_listings(
            page, listings("111", "112", "113"), delay=0, verbose=False, workers=2, worker_context=worker_context
        )
    page.close()


def test_workers_without_login_fall_back_to_the_main_page(mock_context_factory, mock_worker_context_factory, caplog):
    detail_map = mixed_detail_map()
    items = listings(*ALL_IDS)
    page = mock_context_factory(detail_html_map=detail_map).new_page()
    sequential = visit_all_listings(page, items, delay=0, verbose=False, workers=1)
    page.close()

    page = mock_context_factory(detail_html_map=detail_map).new_page()
    worker_context = mock_worker_context_factory(login_wall=True, detail_html_map=detail_map)
    with caplog.at_level("WARNING", logger="fb_scraper.scraper"):
        parallel = visit_all_listings(page, items, delay=0, verbose=False, workers=3, worker_context=worker_context)
    page.close()

    assert parallel == sequential
    assert "parallel detail workers couldn't use the login session (LoginRequiredError" in caplog.text


def test_logged_out_account_still_raises_login_required(mock_context_factory, mock_worker_context_factory):
    """The fallback runs on the main page, so a logged-out account gets the
    same LoginRequiredError as the sequential path."""
    page = mock_context_factory(login_wall=True).new_page()
    with pytest.raises(LoginRequiredError):
        visit_all_listings(
            page,
            listings("111", "112"),
            delay=0,
            verbose=False,
            workers=2,
            worker_context=mock_worker_context_factory(login_wall=True),
        )
    page.close()


def test_workers_that_wont_start_fall_back_to_the_main_page(mock_context_factory, mock_worker_context_factory, caplog):
    detail_map = mixed_detail_map()
    items = listings(*ALL_IDS)
    page = mock_context_factory(detail_html_map=detail_map).new_page()
    sequential = visit_all_listings(page, items, delay=0, verbose=False, workers=1)
    page.close()

    page = mock_context_factory(detail_html_map=detail_map).new_page()
    with caplog.at_level("WARNING", logger="fb_scraper.scraper"):
        parallel = visit_all_listings(
            page, items, delay=0, verbose=False, workers=3, worker_context=worker_that_wont_start
        )
    page.close()

    assert parallel == sequential
    assert "RuntimeError: no browser for you" in caplog.text


@pytest.mark.parametrize("workers", [0, -2])
def test_scrape_rejects_fewer_than_one_detail_worker_before_touching_the_browser(monkeypatch, workers):
    def _boom(*a, **kw):
        raise AssertionError("scrape() must validate detail_workers before opening a browser")

    monkeypatch.setattr("fb_scraper.browser.FacebookSession.__enter__", _boom)
    with pytest.raises(ValueError, match="detail_workers"):
        scrape("Tesla", detail_workers=workers)


def test_scrape_defaults_to_one_detail_worker_per_cpu_thread():
    assert DEFAULT_DETAIL_WORKERS == max(1, os.process_cpu_count() or 1)
    assert inspect.signature(scrape).parameters["detail_workers"].default == DEFAULT_DETAIL_WORKERS


def test_visit_all_listings_defaults_to_one_worker_per_cpu_thread():
    assert inspect.signature(visit_all_listings).parameters["workers"].default == DEFAULT_DETAIL_WORKERS


@pytest.mark.parametrize("workers", [0, -2])
def test_visit_all_listings_rejects_fewer_than_one_worker(workers):
    page = MagicMock()
    with pytest.raises(ValueError, match="workers"):
        visit_all_listings(page, listings("111"), delay=0, verbose=False, workers=workers)
    page.new_page.assert_not_called()


def test_visit_all_listings_uses_workers_by_default(mock_context_factory, mock_worker_context_factory, monkeypatch):
    if DEFAULT_DETAIL_WORKERS < 2:
        pytest.skip("needs more than one CPU thread for the default to run in parallel")
    detail_map = mixed_detail_map()
    started = []
    make_worker = mock_worker_context_factory(detail_html_map=detail_map)

    def recording_worker_context(storage_state):
        started.append(storage_state)
        return make_worker(storage_state)

    monkeypatch.setattr(browser, "detail_worker_context", recording_worker_context)
    page = mock_context_factory(detail_html_map=detail_map).new_page()
    visited = visit_all_listings(page, listings(*ALL_IDS), delay=0, verbose=False)
    page.close()

    assert len(started) == min(DEFAULT_DETAIL_WORKERS, len(ALL_IDS))  # one browser per worker thread
    assert [v["listing_id"] for v in visited] == list(ALL_IDS)


@pytest.mark.parametrize(("cpus", "expected"), [(8, 8), (1, 1), (None, 1)])
def test_default_detail_workers_follows_the_machine(monkeypatch, cpus, expected):
    monkeypatch.setattr(scraper.os, "process_cpu_count", lambda: cpus)
    assert scraper.default_detail_workers() == expected


def test_scrape_with_detail_workers_returns_the_same_rows(
    mock_context_factory, mock_worker_context_factory, monkeypatch
):
    detail_map = {"111": seller_html("111"), "222": rental_detail_html("222")}
    sequential = scrape(
        "Tesla Model S",
        session=mock_context_factory(detail_html_map=detail_map),
        detail_workers=1,
        verbose=False,
    )

    started = []
    make_worker = mock_worker_context_factory(detail_html_map=detail_map)

    def recording_worker_context(storage_state):
        started.append(storage_state)
        return make_worker(storage_state)

    monkeypatch.setattr(browser, "detail_worker_context", recording_worker_context)
    parallel = scrape(
        "Tesla Model S",
        session=mock_context_factory(detail_html_map=detail_map),
        detail_workers=2,
        verbose=False,
    )

    assert len(started) == 2  # one browser per worker thread
    assert parallel.rows == sequential.rows
    assert parallel.listings == sequential.listings
    assert [r["listing_id"] for r in parallel.rows] == ["111", "222"]

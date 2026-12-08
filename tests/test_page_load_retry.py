"""
Page loads that fail on the way (a broken connection, a timeout) are tried
once more - browser.goto() - and one listing page that still won't load
doesn't end visit_all_listings(). The failures are made with page.route(),
which runs before the mock context's own handler: route.abort() gives the
same net::ERR_* errors Chromium raises for a real broken connection, and a
handler that never answers makes the load time out.
"""

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from fb_scraper import browser, diagnostics, scraper
from fb_scraper.browser import goto, is_transient_load_error
from fb_scraper.scraper import LoginRequiredError, fetch_detail, search_listings, visit_all_listings

ITEM_URL = "https://www.facebook.com/marketplace/item/111/"


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    monkeypatch.setattr(browser, "GOTO_RETRY_DELAY_S", 0)


def fail_first(page, pattern, times=1, error="connectionreset"):
    """Make the first `times` requests matching `pattern` fail with
    `error` (a route.abort() code), or hang until the load times out if
    `error` is None; later ones reach the mock site. Returns the list of
    requested URLs."""
    seen = []

    def handler(route):
        seen.append(route.request.url)
        if len(seen) > times:
            route.fallback()
        elif error is not None:
            route.abort(error)
        # else: never answer, so the page load times out

    page.route(pattern, handler)
    return seen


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


@pytest.mark.parametrize("error", ["connectionreset", "internetdisconnected", "namenotresolved", "timedout"])
def test_goto_retries_a_broken_connection_once(mock_page, error):
    seen = fail_first(mock_page, "**/marketplace/item/**", error=error)
    response = goto(mock_page, ITEM_URL)
    assert response is not None and response.ok
    assert len(seen) == 2


def test_goto_retries_a_timeout_and_saves_what_the_page_showed(mock_page, debug_dir, monkeypatch):
    """Also a regression test: reading a page whose load is stuck used to
    hang forever (page.content() waits for the navigation)."""
    monkeypatch.setattr(diagnostics, "_READ_TIMEOUT_MS", 500)
    mock_page.set_default_navigation_timeout(500)
    save_page_snapshot = diagnostics.save_page_snapshot

    def snapshot_then_allow_a_slow_retry(page, label):
        # Only the first load is meant to time out. With 500 ms for the
        # retry too, a busy machine (the full suite, parallel workers) made
        # the retry time out as well now and then.
        try:
            return save_page_snapshot(page, label)
        finally:
            page.set_default_navigation_timeout(30_000)

    monkeypatch.setattr(diagnostics, "save_page_snapshot", snapshot_then_allow_a_slow_retry)
    seen = fail_first(mock_page, "**/marketplace/item/**", error=None)
    response = goto(mock_page, ITEM_URL)
    assert response is not None and response.ok
    assert len(seen) == 2
    [snapshot] = debug_dir.iterdir()
    assert snapshot.name.endswith("page-load-timed-out")
    assert (snapshot / "page.txt").exists()


def test_goto_raises_with_a_snapshot_when_the_retry_fails_too(mock_page):
    seen = fail_first(mock_page, "**/marketplace/item/**", times=2)
    with pytest.raises(PlaywrightError, match="ERR_CONNECTION_RESET") as caught:
        goto(mock_page, ITEM_URL)
    assert len(seen) == 2
    snapshot = diagnostics.debug_dir_of(caught.value)
    assert snapshot is not None and (snapshot / "page.txt").exists()


def test_goto_does_not_retry_other_errors(mock_page):
    seen = fail_first(mock_page, "**/marketplace/item/**", error="accessdenied")
    with pytest.raises(PlaywrightError, match="ERR_ACCESS_DENIED"):
        goto(mock_page, ITEM_URL)
    assert len(seen) == 1


def test_is_transient_load_error():
    assert is_transient_load_error(PlaywrightError("Page.goto: net::ERR_NETWORK_CHANGED at https://x"))
    assert is_transient_load_error(PlaywrightTimeoutError("Page.goto: Timeout 30000ms exceeded."))
    assert not is_transient_load_error(PlaywrightError("Page.goto: net::ERR_ABORTED at https://x"))
    assert not is_transient_load_error(ValueError("net::ERR_NETWORK_CHANGED"))


def test_search_retries_a_failed_page_load(mock_page):
    seen = fail_first(mock_page, "**/marketplace/zurich/search**")
    found = search_listings(mock_page, "x", verbose=False)
    assert len(seen) == 2
    assert {item["listing_id"] for item in found} == {"111", "222", "333"}


def test_fetch_detail_retries_a_failed_page_load(mock_page):
    fail_first(mock_page, "**/marketplace/item/**")
    assert fetch_detail(mock_page, "111")["condition"] == "Neu"


def test_visit_all_listings_keeps_going_past_a_listing_that_wont_load(mock_page):
    mock_page.route("**/marketplace/item/222/**", lambda route: route.abort("connectionreset"))
    visited = visit_all_listings(mock_page, listings("111", "222", "333"), delay=0, verbose=False, workers=1)

    assert [v["listing_id"] for v in visited] == ["111", "222", "333"]
    assert visited[0]["condition"] == "Neu" and "detail_error" not in visited[0]
    assert visited[2]["condition"] == "Neu"
    broken = visited[1]
    assert "ERR_CONNECTION_RESET" in broken["detail_error"]
    assert broken["title"] == "Tile 222" and broken["price"] == "1.000 CHF"  # search-result fields kept
    assert broken["description"] is None and broken["images"] == [] and broken["seller_listing_urls"] == []
    assert set(scraper._EMPTY_DETAIL) <= set(broken)  # same fields as a visited listing


def test_visit_all_listings_stops_after_too_many_failures_in_a_row(mock_page, monkeypatch):
    monkeypatch.setattr(scraper, "MAX_CONSECUTIVE_DETAIL_FAILURES", 2)
    mock_page.route("**/marketplace/item/**", lambda route: route.abort("connectionreset"))
    with pytest.raises(PlaywrightError, match="ERR_CONNECTION_RESET"):
        visit_all_listings(mock_page, listings("111", "222", "333"), delay=0, verbose=False, workers=1)


def test_visit_all_listings_failures_count_only_in_a_row(mock_page, monkeypatch):
    monkeypatch.setattr(scraper, "MAX_CONSECUTIVE_DETAIL_FAILURES", 2)
    for broken in ("111", "333"):
        mock_page.route(f"**/marketplace/item/{broken}/**", lambda route: route.abort("connectionreset"))
    visited = visit_all_listings(mock_page, listings("111", "222", "333"), delay=0, verbose=False, workers=1)
    assert [("detail_error" in v) for v in visited] == [True, False, True]


def test_visit_all_listings_still_stops_on_a_login_wall(mock_context_factory):
    page = mock_context_factory(login_wall=True).new_page()
    with pytest.raises(LoginRequiredError):
        visit_all_listings(page, listings("111", "222"), delay=0, verbose=False, workers=1)
    page.close()

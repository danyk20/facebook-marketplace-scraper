# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.5.1] - 2026-12-08

### Changed

- `visit_all_listings()` now defaults `workers` to one per CPU thread (like
  `scrape()`), rejects `workers < 1`, and its parallel workers no longer wait
  `delay` after their last listing.

## [0.5.0] - 2026-12-07

### Changed

- The detail phase (visiting each listing's own page) runs in parallel:
  `scrape()` takes `detail_workers` (default: one per CPU thread of the
  machine) and the CLI a `--workers` flag, with `1` giving the previous one-by-one behaviour. Each worker is
  its own headless browser logged in with a copy of the session, and doesn't
  download images, video or fonts. Results keep the same order and fields.
- A seller's "other listings" dialog is read once per run and reused for
  that seller's other listings, instead of being opened for each listing.

## [0.4.6] - 2026-11-27

### Fixed

- A page load that failed on the way - `net::ERR_NETWORK_CHANGED` (raised
  for any change to the machine's network settings, e.g. a router
  re-announcing its IPv6 DNS server every minute or two), a reset or
  dropped connection, or `Timeout 30000ms exceeded` - failed the whole
  search. Every page load now tries once more after 5 seconds; a timeout
  also saves what the page showed to `~/.fb_scraper/debug/`.
- One listing page that still wouldn't load ended `visit_all_listings()`
  (and the whole run). That listing is now kept with its search-result
  fields only and a new `detail_error` field saying what went wrong, and
  the other listings are still visited. Three failures in a row still stop
  the run, as that means the connection is down or Facebook is refusing
  pages.
- Saving a failure snapshot (`~/.fb_scraper/debug/`) of a page whose load
  had timed out hung forever, because reading the page's HTML waited for
  the stuck load. Reading the page now gives up after 5 seconds.

## [0.4.5] - 2026-11-04

### Fixed

- `lookup_city()` (`--city`) and setting the search radius could fail
  intermittently with `Locator.click: Timeout 10000ms exceeded` when
  Facebook didn't open its "Change location" dialog. Opening it is now
  retried once after reloading the page.
- `lookup_city()` raised `CityNotFoundError` ("try another spelling") when
  Facebook sent no location suggestions at all, which says nothing about
  the name. It now raises `UIStepError` instead.

### Added

- When a step on Facebook's UI fails, a screenshot, the page's HTML and the
  open dialogs are saved to `~/.fb_scraper/debug/<time>_<step>/`
  (`FB_SCRAPER_DEBUG_DIR` to change; the newest 20 are kept), and the error
  (`UIStepError`) names the step, the page, the open dialogs and the folder.
- CLI: a failure the user can't fix by changing their input (a UI step,
  a browser/network error, or an unexpected error, which used to print a
  bare traceback) now saves the run's full debug log and traceback as
  `run.log` in that folder and prints what failed, where the files are,
  and that they may contain personal data. Errors the user can fix (login,
  consent, unknown city, bad arguments) still get a short message, now
  including `LocationNotRecognizedError`, which used to print a traceback.

## [0.4.4] - 2026-10-27

### Added

- Warnings when listing details look broken, so a change on Facebook's
  side shows up in the log on the first run instead of as wrong data:
  a listing page without Facebook's embedded data (read from the page
  layout only), embedded data missing a field every listing has, a
  location that is multi-line, too long or identical to the description,
  a `seller_joined` without a year, or no description, condition and
  location at all. `visit_all_listings()` ends with a summary ("38/40
  listings read from Facebook's page data") and a warning if any listing
  fell back or had warnings. `fetch_detail()` also returns `source`,
  `warnings` and `disagreements` per listing; these aren't added to the
  scraped results.

### Fixed

- Logged out, `seller_joined` held a "Related searches" entry: logged-out
  pages have no seller profile link, and seller info is now only read
  when that link is there.

## [0.4.3] - 2026-10-27

### Changed

- `fetch_detail()` now reads a listing's title, description, condition,
  location, images, category and seller (name, profile link, photo) from
  the data Facebook embeds in the page, the same way search results are
  already read, instead of from the page's layout. That data doesn't change
  when the layout does. The layout-based extraction is kept as the
  fallback for any field the data doesn't have, and still provides
  `posted_at`, `price_period` and `seller_joined`.

### Fixed

- Vehicle and rental listings: the description was empty and `location`
  held the description or an ad's text. 0.4.2 didn't cover these pages,
  where the "Ad" section comes before "Seller information".
- Rental listings got no `location` (they have no location line, only a
  city and region or postal code, e.g. "Lugano, TI").
- `category` and `is_rental` were always empty: the category link on the
  page now names the city by name instead of by id
  (`/marketplace/zurich/propertyrentals/`). Both link styles are accepted.

## [0.4.2] - 2026-10-27

### Fixed

- `fetch_detail()` returned no description, condition or seller on listing
  pages that have "Ad" and "Related searches" sections, and filled
  `location` and `seller_joined` with text from those sections instead
  (e.g. an advertiser's name as the location, a related search as the join
  date). The description and seller sections are now found from the
  seller's profile link instead of by counting headings from the end of the
  page. The same fix keeps the ad's image out of `images`.
- On pages without the "Location is approximate" caption, the location was
  appended to the description and `location` was empty. Extra label/value
  fields such as "Colour" no longer end up in the description either.
- A detail page where only a location could be read (no description or
  condition) is no longer taken at face value: `fetch_detail()` falls back
  to the text-based parser instead.

## [0.4.1] - 2026-10-05

### Fixed

- `--radius` / `radius_km=` rejected any value Facebook doesn't offer
  itself (e.g. `--radius 30`). It now accepts any positive number and
  rounds it up to the closest radius Facebook offers (1, 2, 5, 10, 20, 40,
  60, 80, 100, 250, 500 km: 30 -> 40, 101 -> 250), or to the maximum, 500,
  for anything bigger; the rounding is logged. Decimals work too. Zero or a
  negative radius is still an error. `supported_radius_km()` in the
  library.

## [0.4.0] - 2026-10-04

### Changed

- The scraper now **sets the search radius on your Facebook account**
  (default 500 km for Switzerland) before searching, and verifies it took
  effect. Facebook ignores the `radius` URL parameter for logged-in
  searches and uses the radius saved on the account (Marketplace →
  Location) instead - confirmed by testing: radius 65/150/500 in the URL
  returned the same listings, while the account's own setting decided
  whether a search covered only the Zurich area (64 "Tesla Model X"
  listings) or the whole country (357). The search URL no longer includes
  `radius`. This changes the setting you see in your own browser too.

### Added

- `--radius KM` / `radius_km=` to choose the radius (one of 1, 2, 5, 10,
  20, 40, 60, 80, 100, 250, 500 - the only ones Facebook offers), and
  `--keep-account-radius` / `keep_account_radius=True` to leave the
  account setting alone. If the radius can't be changed, a warning is
  logged and the search uses the account's current radius.
- `set_account_search_radius()` and `account_search_radius()` in the
  library.
- `--city NAME` / `city=` to search around another city. The name is looked
  up through Marketplace's own location search (the first suggested place
  inside the country, which may be a nearby town) and its Facebook location
  id used in the search URL; the account's own location isn't changed. A
  numeric location id is used as-is. `lookup_city()` in the library.
- A clear `LocationNotRecognizedError` when Facebook doesn't recognise the
  location in the search URL, instead of silently searching around the
  account's own location.

### Removed

- Year and mileage filters: `--year-from`/`--year-to`/`--mileage-from`/
  `--mileage-to` are gone, and `minYear`/`maxYear`/`minMileage`/
  `maxMileage` are no longer sent to Facebook. Facebook applies them only
  to listings posted with structured vehicle data and silently drops every
  other listing: a year filter kept 38 of 358 "Tesla Model X" listings,
  dropping e.g. a 2017 Model X whose year was only in its title. Listings
  of every year and mileage are now always returned. `scrape()` still
  accepts `min_year`/`max_year`/`min_mileage`/`max_mileage` so existing
  code keeps working, but ignores them with a warning. Price filtering is
  unchanged.

## [0.3.0] - 2026-10-04

### Fixed

- Listings whose price had been lowered were dropped as "not in this
  country": their search tile has an extra "reduced from CHF300" /
  "reduziert von ursprünglich 300 CHF" field after the price, which shifted
  the city/canton fields one place along (e.g. canton `Schlieren` instead
  of `ZH`). A "Tesla Model X" search kept 0 of 2 listings because of this.
- Most search results were missed on searches with more than one page:
  Marketplace removes tiles from the page once they're scrolled past, so
  reading the tiles after scrolling only saw the last few dozen (37 of 64 in
  a real search). Search results are now read from the JSON Facebook sends
  each batch in (embedded in the page, then `/api/graphql/` responses while
  scrolling), with the rendered tiles only as a fallback.
- Searches returned only a fraction of the matching listings because they
  were sorted by price: Facebook returns a much smaller set for a price sort
  (2 of 64 "Tesla Model X" listings). Searches are now sorted newest first,
  which returned every listing and the same set on repeated runs; results
  are still sorted by price afterwards. Facebook's default sort (no
  `sortBy`) isn't a substitute: it returned 39 of 64.
- Scrolling stopped too early on big searches - after 8 scrolls, or the
  first time the page didn't grow within 1.5 s - so the same "iPhone 15"
  search returned anywhere from 85 to 223 listings. Scrolling now continues
  until Facebook says there are no more results (`has_next_page: false`),
  allows several quiet scrolls before giving up, and randomizes each scroll
  distance and pause slightly.

### Added

- `original_price` field: the price before the seller lowered it, `null`
  if it was never lowered.
- Big searches (200+ listings) are searched again in smaller price ranges
  and the results merged, since Facebook ends them early: "iPhone 15" went
  from 326 to 400 listings. `search_all_listings()` in the library,
  `split_threshold=None` / `--no-price-split` to turn it off.

## [0.2.2] - 2026-07-07

### Fixed

- `PROFILE_DIR` (the persistent, logged-in browser profile) was computed
  from `__file__`, two parents up from `fb_scraper/browser.py`. For a local
  git checkout that happens to be the project root, but for anyone who
  `pip install`s/`poetry add`s this package it resolves to somewhere inside
  that virtualenv's `site-packages/` instead - wiped on every reinstall/
  upgrade, shared indiscriminately across every unrelated project using the
  same virtualenv, and forcing a *fresh* login on first use there even with
  fully correct `email`/`password` credentials, which gets Facebook's
  stricter, more checkpoint-prone treatment of a brand-new, unestablished
  browser session (`LoginFailedError`) instead of the smooth "already
  logged in" path a long-lived profile gets. Confirmed by testing: installing
  into a separate project's own Poetry-managed virtualenv reproduced this
  exactly. Now defaults to `~/.fb_scraper/browser_profile` - anchored on the
  importing user's home directory instead of the install location, so the
  same already-trusted login is found regardless of which project or
  virtualenv imports this package. Override with the new
  `FB_SCRAPER_PROFILE_DIR` environment variable if you want it somewhere
  else entirely (e.g. a shared volume in a container deployment).

## [0.2.1] - 2026-07-07

### Added

- Seller info on every detail-page visit: `seller_name`, `seller_profile_url`,
  `seller_photo_url`, and `seller_joined` (e.g. `"Joined Facebook in 2020"`),
  extracted structurally (DOM shape, not translated words) the same way as
  the existing `condition`/`description`/`posted_at` fields.
- `seller_listing_count` and `seller_listing_urls`: how many items the
  seller currently has for sale and a link to every one of them, read from
  Marketplace's own "&lt;name&gt;'s listings" popup - the only place this is
  exposed short of visiting the seller's profile by hand. Verified against
  real listings, including a dealer account with dozens of active listings
  (exercising the popup's scroll-to-load-more behavior). Opt out with
  `--no-seller-listings`/`fetch_seller_listings=False` to skip the extra
  click/navigation and speed up detail visits; `seller_name`/`seller_photo_url`/
  `seller_joined` are still collected either way since they're already on
  the listing's own page.

## [0.2.0] - 2026-07-07

### Added

- `category` field: the Marketplace category slug a listing's own page
  links back to (e.g. `"propertyrentals"`), read from a URL rather than any
  on-page text, so it doesn't depend on the account's UI language.
- `is_rental` field, derived from `category`.
- `price_period` field: the unit a rental price is per (e.g. `"month"`),
  kept exactly as Facebook shows it.

### Fixed

- Detail-page extraction (`condition`, `description`, `posted_at`,
  `location`, `title`) no longer depends on matching literal German/English
  words. A logged-in session renders Marketplace in the *account's own*
  saved UI language, not the browser's locale, which previously produced
  silent `null`s for accounts set to a language other than German. Fields
  are now read from the page's DOM shape instead (title is always an
  `<h1>`, the post date is always in an `<abbr>` tag, the description
  section is always bounded by two specific `<h2>` elements) - verified
  end-to-end against real listings with the same account switched between
  English, German, and French. A legacy word-matching parser is kept as a
  fallback for the one known layout this doesn't cover yet: rental
  listings, which insert an extra header and can have descriptions with
  auto-linked substrings splitting them across DOM nodes.
- `ARIA_RE`'s price parsing previously only matched German's digit-first,
  period-thousands price format (`"16.900 CHF"`); English's currency-first,
  comma-thousands format (`"CHF16,900"`) broke the comma-delimited
  `aria-label` parsing entirely, producing a garbled title and null
  price/location for every English-rendered search result.
- Description extraction previously required a condition field to be
  present in order to find the description at all; many listings,
  especially non-vehicles, don't set a condition, which produced a null
  description even though the page had one.

## [0.1.0] - 2026-07-03

Initial release.

### Added

- Scraper for Facebook Marketplace listings, usable both as a CLI
  (`facebook-marketplace-scraper` / `python main.py`) and as a library
  (`from fb_scraper.scraper import scrape`).
- Generic free-text search (`--query`) — not limited to vehicles, works for
  any item type Marketplace lists — with optional price/mileage/
  first-registration-year/condition filters, all mapped onto Facebook's
  own real search URL parameters (reverse-engineered by testing, not
  guessed).
- Drives a real Playwright/Chromium browser rather than an HTTP client:
  confirmed by testing that plain HTTP requests are blocked at what looks
  like a TLS/browser-fingerprint level, and that no separate public JSON
  API exists the way there is for the sibling AutoScout24Scraper project.
- Login support: credentials (`--email`/`--password`, `FB_EMAIL`/
  `FB_PASSWORD`, or a secure `-` prompt) fill and submit Facebook's own
  login form; `--headed` for manual login (handles 2FA); sessions persist
  across runs via a local browser profile. Distinguishes login failures,
  2FA/checkpoint challenges, and Facebook's separate EU/DMA Marketplace
  consent screen (deliberately not auto-accepted — a privacy choice left
  to a human) with dedicated, actionable exceptions.
- Full-detail mode (default): visits every matching listing individually
  to extract condition, full description, relative post date, and the
  full-size photo gallery; `--no-detail`/`detail=False` for a faster
  summary-only pass.
- `country` parameter (default `"ch"`, Switzerland) mapping to an anchor
  city + search radius rather than a hardcoded location, so another
  country can be added without scraper code changes; local-only filtering
  drops listings whose location doesn't look like it's actually inside
  the requested country.
- `ScrapeResult` dataclass return value (`.rows`, `.listings`, `.to_csv()`,
  `.to_json()`) for library use, matching AutoScout24Scraper's shape so
  the two scrapers can be used interchangeably; the CLI is a thin wrapper
  around the same `scrape()` function.
- Optional SQLite-backed helper (`fb_scraper/storage.py`) for tracking
  which listings are new since a previous run of the same search.
- Console script entry point (`facebook-marketplace-scraper`) and `pip
  install` support via `pyproject.toml` packaging metadata; `--version`
  flag.
- Logging-based output (`-v`/`--verbose`, `-q`/`--quiet`) instead of bare
  `print()`, so library consumers can configure/suppress it via the
  standard `logging` module.
- Full type hints throughout, checked with mypy; linted and formatted
  with Ruff.
- Unit test suite (96% coverage, all browser network traffic mocked via
  Playwright's `BrowserContext.route()`) plus a smaller end-to-end suite
  against the real live site.
- CI (GitHub Actions) running lint, type-check, and the unit suite
  (including a Chromium install step) on every push/PR.
- MIT license with an explicit statement welcoming AI agents/bots to use
  the project under the same terms as a human developer, and a
  non-affiliation disclaimer (this project has no relationship with Meta
  Platforms, Inc.).
- Project governance docs: `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`,
  `SECURITY.md`, issue/PR templates.

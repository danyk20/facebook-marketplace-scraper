#!/usr/bin/env python3
"""
Facebook Marketplace scraper CLI - no API key, no token, no paid scraping
service. See fb_scraper/scraper.py for how it works and why it drives a
real browser instead of calling an API (unlike its sibling project,
AutoScout24Scraper, which found a public JSON API to call directly).

    facebook-marketplace-scraper --query "Tesla Model S"
    facebook-marketplace-scraper --query "Tesla Model S" --out tesla
    facebook-marketplace-scraper --query "iPhone 15" --no-detail
    facebook-marketplace-scraper --query "Tesla Model S" --price-to 30000

Login is effectively required (see fb_scraper/browser.py). Either:
    facebook-marketplace-scraper --query "Tesla Model S" --headed          # log in by hand, once
    facebook-marketplace-scraper --query "Tesla Model S" --email you@example.com --password -   # prompts for it
    FB_EMAIL=you@example.com FB_PASSWORD=... facebook-marketplace-scraper --query "Tesla Model S"

As a library, from another project:

    from fb_scraper.scraper import scrape
    result = scrape("Tesla Model S", price_to=30000)
    for row in result.rows:
        print(row["price"], row["url"])
"""

from __future__ import annotations

import argparse
import collections
import getpass
import logging
import os
import sys
import traceback

from playwright.sync_api import Error as PlaywrightError

from fb_scraper import __version__, config, diagnostics
from fb_scraper.browser import LoginFailedError
from fb_scraper.scraper import (
    ALLOWED_RADII_KM,
    DEFAULT_DETAIL_WORKERS,
    SPLIT_THRESHOLD,
    LocationNotRecognizedError,
    LoginRequiredError,
    MarketplaceConsentRequiredError,
    UIStepError,
    scrape,
)

logger = logging.getLogger(__name__)


class _RunLog(logging.Handler):
    """Keeps this run's log - debug level, with timestamps, whatever -v/-q
    show on screen - in memory, so run_cli() can save it next to the page
    snapshot if the run fails. Capped, so a long run can't grow it
    without bound."""

    def __init__(self, max_lines: int = 50_000) -> None:
        super().__init__(logging.DEBUG)
        self.lines: collections.deque[str] = collections.deque(maxlen=max_lines)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(self.format(record))
        except Exception:
            self.handleError(record)


# Set by _configure_cli_logging(); read by run_cli() when a run fails.
_run_log: _RunLog | None = None

# What each file in a debug folder is - see fb_scraper.diagnostics.
_DEBUG_FILES = {
    "run.log": "this run's full log, with the error's traceback at the end",
    "page.png": "a screenshot of the browser page when it failed",
    "page.html": "that page's HTML",
    "page.txt": "its URL and the dialogs that were open",
}


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Scrape Facebook Marketplace for a given search query.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--query", required=True, help="Free text search, e.g. 'Tesla Model S' or 'iPhone 15'")
    parser.add_argument(
        "--country",
        default=config.DEFAULT_COUNTRY,
        help=f"Country to search (default: {config.DEFAULT_COUNTRY!r}). Only 'ch' is "
        f"implemented today - see fb_scraper/config.py.",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Output file base name (without extension). Defaults to a slug of --query in the current directory.",
    )
    parser.add_argument(
        "--no-detail",
        action="store_true",
        help="Skip visiting each listing's own page; keep only the summary fields "
        "from the search results (faster, fewer fields).",
    )
    parser.add_argument(
        "--all-countries",
        action="store_true",
        help="Don't filter out listings that don't look like they're in --country.",
    )
    parser.add_argument(
        "--no-seller-listings",
        action="store_true",
        help="Skip opening each seller's 'other listings' dialog (seller_listing_count/"
        "seller_listing_urls) - faster, but the seller's name/photo/join date are still "
        "collected either way. Has no effect with --no-detail.",
    )
    parser.add_argument(
        "--city",
        default=None,
        help="City to search around, e.g. 'Bern' or 'Genève' (default: the country's, Zürich for 'ch'). Uses the "
        "first place Facebook's location search suggests inside --country - possibly a nearby town. A numeric "
        "Facebook location id also works. Your account's own location isn't changed.",
    )
    parser.add_argument(
        "--radius",
        type=float,
        default=None,
        metavar="KM",
        help="Search radius in km (default: the country's, 500 for 'ch'). Rounded up to the closest radius "
        "Facebook offers ("
        + ", ".join(map(str, ALLOWED_RADII_KM))
        + "), or 500 if bigger. Facebook only uses the radius saved on your account, so this changes that "
        "setting (Marketplace -> Location) if it differs.",
    )
    parser.add_argument(
        "--keep-account-radius",
        action="store_true",
        help="Don't change your account's Marketplace search radius; search with whatever it's set to.",
    )
    parser.add_argument(
        "--no-price-split",
        action="store_true",
        help="Don't re-search big result sets (200+ listings) in smaller price ranges. Faster, but "
        "Facebook ends big searches early, so you'll get fewer listings.",
    )
    parser.add_argument(
        "--headed", action="store_true", help="Show the browser. Useful for the first run to log in - see README."
    )
    parser.add_argument("--delay", type=float, default=0.4, help="Delay in seconds between detail-page visits.")
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_DETAIL_WORKERS,
        help="Listing pages visited in parallel during the detail phase (default: one per CPU thread, "
        f"{DEFAULT_DETAIL_WORKERS} here); each one is its own browser, so more uses more memory. 1 = one by one.",
    )
    parser.add_argument("--price-from", type=int, default=None, help="Minimum price, inclusive.")
    parser.add_argument("--price-to", type=int, default=None, help="Maximum price, inclusive.")
    parser.add_argument(
        "--condition",
        default=None,
        help="Comma-separated item condition filter, e.g. 'new,used_like_new'. "
        "Valid values: new, used_like_new, used_good, used_fair.",
    )
    parser.add_argument(
        "--email",
        default=None,
        help="Facebook login email, used if not already logged in. Defaults to the "
        "FB_EMAIL environment variable if not given. The account must already have "
        "confirmed Marketplace's one-time consent dialog (personalised/personalized "
        "profile option) via a --headed run first - see README.",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Facebook login password, used if not already logged in. Pass '-' to be "
        "prompted for it instead of putting it in shell history/process list. "
        "Defaults to the FB_PASSWORD environment variable if not given.",
    )
    verbosity = parser.add_mutually_exclusive_group()
    verbosity.add_argument(
        "-v", "--verbose", action="store_true", help="Show debug-level detail, including every browser action taken."
    )
    verbosity.add_argument(
        "-q", "--quiet", action="store_true", help="Suppress progress output; only warnings/errors are shown."
    )
    return parser


def _configure_cli_logging(*, verbose: bool, quiet: bool) -> None:
    """Set up console logging for CLI use, matching this project's
    traditional print()-based output split: progress (INFO, or DEBUG with
    -v) goes to stdout, warnings/errors (-q still shows these) go to
    stderr. Everything, debug level included, is also kept in memory in
    case the run fails - see _RunLog. Only main() calls this - plain
    library use of scrape() never touches logging config, since that would
    be rude to whatever application imported it (see fb_scraper/__init__.py)."""
    global _run_log
    level = logging.DEBUG if verbose else logging.WARNING if quiet else logging.INFO
    plain = logging.Formatter("%(message)s")

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(level)
    stdout_handler.addFilter(lambda record: record.levelno < logging.WARNING)
    stdout_handler.setFormatter(plain)

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(plain)

    _run_log = _RunLog()

    package_logger = logging.getLogger("fb_scraper")
    package_logger.handlers.clear()
    package_logger.addHandler(stdout_handler)
    package_logger.addHandler(stderr_handler)
    package_logger.addHandler(_run_log)
    package_logger.setLevel(logging.DEBUG)  # each handler filters by its own level
    package_logger.propagate = False


def _slug(text: str) -> str:
    return "".join(c.lower() if c.isalnum() else "_" for c in text).strip("_") or "listings"


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Parses argv (defaults to sys.argv[1:]), scrapes, and
    writes CSV + JSON files. Returns 0 on success; lets exceptions propagate
    (see run_cli() for the error-handling / exit-code wrapper used by the
    console-script/__main__ entry points)."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    _configure_cli_logging(verbose=args.verbose, quiet=args.quiet)

    condition = args.condition.split(",") if args.condition else None

    email = args.email or os.environ.get("FB_EMAIL")
    password = args.password or os.environ.get("FB_PASSWORD")
    if password == "-":
        password = getpass.getpass("Facebook password: ")

    result = scrape(
        args.query,
        country=args.country,
        detail=not args.no_detail,
        min_price=args.price_from,
        max_price=args.price_to,
        condition=condition,
        city=args.city,
        radius_km=args.radius,
        keep_account_radius=args.keep_account_radius,
        local_only=not args.all_countries,
        delay=args.delay,
        split_threshold=None if args.no_price_split else SPLIT_THRESHOLD,
        fetch_seller_listings=not args.no_seller_listings,
        detail_workers=args.workers,
        verbose=True,
        headless=not args.headed,
        email=email,
        password=password,
    )

    out_base = args.out or _slug(args.query)
    csv_path = f"{out_base}.csv"
    json_path = f"{out_base}.json"
    result.to_csv(csv_path)
    result.to_json(json_path)

    logger.info("\nDone. %d unique listings found.", len(result.rows))
    logger.info("  CSV:  %s", csv_path)
    logger.info("  JSON: %s", json_path)
    return 0


def _report_failure(exc: Exception) -> int:
    """Tell the user what went wrong and save the run's log - next to the
    page snapshot if the scraper saved one (see fb_scraper.diagnostics) -
    for a failure they can't fix by changing their input."""
    if isinstance(exc, UIStepError):
        what = exc.problem
    elif isinstance(exc, PlaywrightError):
        what = f"Browser/network error talking to facebook.com: {str(exc).splitlines()[0]}"
    else:
        what = f"Unexpected error ({type(exc).__name__}): {exc}"

    directory = diagnostics.debug_dir_of(exc)
    try:
        if directory is None:
            directory = diagnostics.new_debug_dir(type(exc).__name__)
        lines = list(_run_log.lines) if _run_log else []
        trace = "".join(traceback.format_exception(exc))
        (directory / "run.log").write_text("\n".join(lines) + "\n\n" + trace, encoding="utf-8")
    except OSError as save_error:
        logger.error("Error: %s", what)
        logger.error("Couldn't save the details (%s). The traceback:\n%s", save_error, traceback.format_exc())
        return 1

    saved = [f"  {name:<10} {about}" for name, about in _DEBUG_FILES.items() if (directory / name).exists()]
    logger.error(
        "Error: %s\n\nDetails were saved to %s\n%s\n\nThese files can contain personal data from the page "
        "(your Facebook name, listings, messages) - check them before sharing.",
        what,
        directory,
        "\n".join(saved),
    )
    return 1


def run_cli(argv: list[str] | None = None) -> int:
    """Run main() and translate exceptions into (message, exit code) the way
    the command line expects. Factored out from the console-script/__main__
    entry points so it can be unit-tested directly without spawning a
    subprocess.

    Errors the user can fix (log in, accept the consent, another city or
    argument) get a short message. Anything else - a step on Facebook's UI
    that didn't work, a browser/network error, a bug - also gets the run's
    log and a snapshot of the page saved, and the message says where (see
    _report_failure())."""
    try:
        return main(argv) or 0
    except (LoginRequiredError, LoginFailedError, MarketplaceConsentRequiredError, LocationNotRecognizedError) as exc:
        logger.error("Error: %s", exc)
        return 1
    except ValueError as exc:
        logger.error("Error: %s", exc)
        return 1
    except KeyboardInterrupt:
        logger.error("\nInterrupted.")
        return 130
    except Exception as exc:
        return _report_failure(exc)


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess in tests/test_e2e.py
    sys.exit(run_cli())

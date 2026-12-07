import logging

import pytest
from playwright.sync_api import Error as PlaywrightError

from fb_scraper import __version__, cli, diagnostics
from fb_scraper.browser import LoginFailedError
from fb_scraper.scraper import (
    DEFAULT_DETAIL_WORKERS,
    SPLIT_THRESHOLD,
    LocationNotRecognizedError,
    LoginRequiredError,
    MarketplaceConsentRequiredError,
    ScrapeResult,
    UIStepError,
)


def _fake_result(**overrides):
    defaults = dict(
        query="Tesla Model S",
        country="ch",
        total_elements=1,
        listings=[{"listing_id": "1"}],
        rows=[{"listing_id": "1", "price": "1 CHF"}],
    )
    defaults.update(overrides)
    return ScrapeResult(**defaults)


def test_build_arg_parser_requires_query():
    parser = cli.build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])


def test_slug_helper():
    assert cli._slug("Tesla Model S") == "tesla_model_s"
    assert cli._slug("iPhone 15!!") == "iphone_15"
    assert cli._slug("   ") == "listings"


def test_version_flag_prints_version_and_exits_0(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.build_arg_parser().parse_args(["--version"])
    assert exc_info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_main_default_output_filename_is_query_slug(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "scrape", lambda *a, **kw: _fake_result())
    rc = cli.main(["--query", "Tesla Model S"])
    assert rc == 0
    assert (tmp_path / "tesla_model_s.csv").exists()
    assert (tmp_path / "tesla_model_s.json").exists()


def test_main_custom_output_filename(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "scrape", lambda *a, **kw: _fake_result())
    cli.main(["--query", "Tesla Model S", "--out", "custom"])
    assert (tmp_path / "custom.csv").exists()
    assert (tmp_path / "custom.json").exists()


def test_main_passes_all_flags_through_to_scrape(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured["query"] = query
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(
        [
            "--query",
            "Tesla Model S",
            "--country",
            "ch",
            "--no-detail",
            "--all-countries",
            "--headed",
            "--delay",
            "1.5",
            "--price-from",
            "1000",
            "--price-to",
            "2000",
            "--condition",
            "new,used_like_new",
            "--no-price-split",
            "--radius",
            "100",
            "--keep-account-radius",
            "--city",
            "Genève",
        ]
    )

    assert captured["query"] == "Tesla Model S"
    assert captured["country"] == "ch"
    assert captured["detail"] is False
    assert captured["local_only"] is False
    assert captured["headless"] is False
    assert captured["delay"] == 1.5
    assert captured["min_price"] == 1000 and captured["max_price"] == 2000
    for unsupported in ("min_mileage", "max_mileage", "min_year", "max_year"):
        assert unsupported not in captured
    assert captured["condition"] == ["new", "used_like_new"]
    assert captured["split_threshold"] is None
    assert captured["radius_km"] == 100
    assert captured["keep_account_radius"] is True
    assert captured["city"] == "Genève"


def test_main_splits_big_searches_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(["--query", "iPhone 15"])
    assert captured["split_threshold"] == SPLIT_THRESHOLD
    assert captured["radius_km"] is None  # scrape() then uses the country's default (500 for "ch")
    assert captured["keep_account_radius"] is False


def test_main_accepts_any_radius_number(tmp_path, monkeypatch):
    """--radius takes any number - scrape() rounds it to one Facebook offers."""
    monkeypatch.chdir(tmp_path)
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(["--query", "x", "--radius", "37.5"])
    assert captured["radius_km"] == 37.5


def test_main_passes_email_and_password_through_to_scrape(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FB_EMAIL", raising=False)
    monkeypatch.delenv("FB_PASSWORD", raising=False)
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(["--query", "Tesla", "--email", "test@example.com", "--password", "fake-password-123"])

    assert captured["email"] == "test@example.com"
    assert captured["password"] == "fake-password-123"


def test_main_falls_back_to_env_vars_for_credentials(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FB_EMAIL", "env@example.com")
    monkeypatch.setenv("FB_PASSWORD", "env-fake-password")
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(["--query", "Tesla"])

    assert captured["email"] == "env@example.com"
    assert captured["password"] == "env-fake-password"


def test_main_explicit_email_flag_overrides_env_var(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FB_EMAIL", "env@example.com")
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(["--query", "Tesla", "--email", "flag@example.com"])

    assert captured["email"] == "flag@example.com"


def test_main_password_dash_prompts_via_getpass(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FB_PASSWORD", raising=False)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "typed-fake-password")
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(["--query", "Tesla", "--password", "-"])

    assert captured["password"] == "typed-fake-password"


def test_run_cli_login_failed_exits_1(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "scrape",
        lambda *a, **kw: (_ for _ in ()).throw(LoginFailedError("checkpoint hit")),
    )
    rc = cli.run_cli(["--query", "Tesla"])
    assert rc == 1
    assert "checkpoint hit" in capsys.readouterr().err


def test_run_cli_value_error_exits_1(monkeypatch, capsys):
    monkeypatch.setattr(cli, "scrape", lambda *a, **kw: (_ for _ in ()).throw(ValueError("bad range")))
    rc = cli.run_cli(["--query", "Tesla"])
    assert rc == 1
    assert "bad range" in capsys.readouterr().err


def test_run_cli_login_required_exits_1(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "scrape",
        lambda *a, **kw: (_ for _ in ()).throw(LoginRequiredError("please log in")),
    )
    rc = cli.run_cli(["--query", "Tesla"])
    assert rc == 1
    assert "please log in" in capsys.readouterr().err


def test_run_cli_consent_required_exits_1(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "scrape",
        lambda *a, **kw: (_ for _ in ()).throw(MarketplaceConsentRequiredError("accept the consent screen")),
    )
    rc = cli.run_cli(["--query", "Tesla"])
    assert rc == 1
    assert "accept the consent screen" in capsys.readouterr().err


def test_run_cli_playwright_error_exits_1(monkeypatch, capsys, debug_dir):
    monkeypatch.setattr(cli, "scrape", lambda *a, **kw: (_ for _ in ()).throw(PlaywrightError("net down")))
    rc = cli.run_cli(["--query", "Tesla"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "Browser/network error talking to facebook.com: net down" in err
    (saved,) = debug_dir.iterdir()
    assert f"Details were saved to {saved}" in err
    assert "Error: PlaywrightError" not in err


def _failing_scrape(exc):
    def fake(*a, **kw):
        logging.getLogger("fb_scraper.scraper").debug("a debug line from before the failure")
        raise exc

    return fake


def test_run_cli_ui_step_error_saves_log_next_to_snapshot(monkeypatch, capsys, debug_dir):
    snapshot = diagnostics.new_debug_dir("open the location dialog (tried twice)")
    (snapshot / "page.png").write_bytes(b"png")
    (snapshot / "page.html").write_text("<html></html>")
    error = UIStepError(
        "open the location dialog (tried twice)",
        "Couldn't open the location dialog (tried twice) on https://www.facebook.com/x (Timeout).\nOpen dialogs: none.",
        snapshot,
    )
    monkeypatch.setattr(cli, "scrape", _failing_scrape(error))

    assert cli.run_cli(["--query", "Tesla"]) == 1

    err = capsys.readouterr().err
    assert "Error: Couldn't open the location dialog (tried twice) on https://www.facebook.com/x (Timeout)." in err
    assert "Open dialogs: none." in err
    assert f"Details were saved to {snapshot}" in err
    assert "run.log    this run's full log" in err
    assert "page.png   a screenshot" in err
    assert "page.html  that page's HTML" in err
    assert "page.txt" not in err, "only files that were actually saved are listed"
    assert "personal data" in err
    assert list(debug_dir.iterdir()) == [snapshot], "the log goes next to the snapshot, not into a new folder"
    log = (snapshot / "run.log").read_text()
    assert "DEBUG   fb_scraper.scraper: a debug line from before the failure" in log
    assert "Traceback (most recent call last)" in log and "UIStepError" in log


def test_run_cli_unexpected_error_saves_log_and_says_where(monkeypatch, capsys, debug_dir):
    monkeypatch.setattr(cli, "scrape", _failing_scrape(KeyError("price")))
    assert cli.run_cli(["--query", "Tesla"]) == 1

    err = capsys.readouterr().err
    (saved,) = debug_dir.iterdir()
    assert "Error: Unexpected error (KeyError): 'price'" in err
    assert f"Details were saved to {saved}" in err
    assert "KeyError: 'price'" in (saved / "run.log").read_text()


def test_run_cli_says_so_when_details_cant_be_saved(monkeypatch, capsys, tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    monkeypatch.setattr(diagnostics, "DEBUG_DIR", blocker / "debug")
    monkeypatch.setattr(cli, "scrape", _failing_scrape(RuntimeError("boom")))
    assert cli.run_cli(["--query", "Tesla"]) == 1

    err = capsys.readouterr().err
    assert "Error: Unexpected error (RuntimeError): boom" in err
    assert "Couldn't save the details" in err
    assert "Traceback (most recent call last)" in err


def test_run_cli_location_not_recognized_is_a_short_message(monkeypatch, capsys, debug_dir):
    monkeypatch.setattr(
        cli, "scrape", lambda *a, **kw: (_ for _ in ()).throw(LocationNotRecognizedError("unknown location 'x'"))
    )
    assert cli.run_cli(["--query", "Tesla"]) == 1
    assert "Error: unknown location 'x'" in capsys.readouterr().err
    assert not debug_dir.exists()


def test_run_cli_keyboard_interrupt_exits_130(monkeypatch):
    monkeypatch.setattr(cli, "scrape", lambda *a, **kw: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert cli.run_cli(["--query", "Tesla"]) == 130


def test_run_cli_success_returns_0(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "scrape", lambda *a, **kw: _fake_result())
    assert cli.run_cli(["--query", "Tesla"]) == 0


@pytest.mark.parametrize("flag", ["--year-from", "--year-to", "--mileage-from", "--mileage-to"])
def test_main_has_no_year_or_mileage_flags(flag, capsys):
    with pytest.raises(SystemExit):
        cli.main(["--query", "x", flag, "2018"])
    assert "unrecognized arguments" in capsys.readouterr().err


def test_main_passes_workers_through_to_scrape(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    captured = {}

    def _fake_scrape(query, **kwargs):
        captured.update(kwargs)
        return _fake_result()

    monkeypatch.setattr(cli, "scrape", _fake_scrape)
    cli.main(["--query", "Tesla Model S", "--workers", "2"])
    assert captured["detail_workers"] == 2

    cli.main(["--query", "Tesla Model S"])
    assert captured["detail_workers"] == DEFAULT_DETAIL_WORKERS

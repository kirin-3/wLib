# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line: `python -m catalog_server serve|run|status|accept-removals|check-f95-login|check-lc-login|check-steam-key`."""

import argparse
import json
import logging
import re
import signal
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict

from core.catalog_format import SOURCES

from .browser import BrowserTransport, f95_login_cookies, lc_login_cookies
from .config import (
    BROWSER_SITES_ENV,
    REMOVAL_HOLD_SOURCES,
    USER_AGENT,
    browser_sites_from_env,
    data_dir,
    discord_webhook_from_env,
    f95_cookie_from_env,
    lc_cookie_from_env,
    r2_config_from_env,
    site_proxies_from_env,
    steam_key_from_env,
)
from .daemon import DAEMON_KEY, RETRY_KEY, SLOT_KEY, Daemon, Watchdog, iso, slot_after
from .locks import (
    StepLock,
    busy_message,
    serve_lock,
    serve_lock_held,
    tool_lock,
)
from .net import Pacer, PauseEvent, Request, Transport, urllib_transport
from .notify import build_report, quick_check_alert, send_report
from .publish import R2Storage, Storage
from .runner import RunResult, accept_held_removals, run
from .sources import STEPS, get_sources
from .sources.steam import app_list_url, parse_app_list
from .store import LANE_BACKGROUND, SOURCE_TABLES, open_stores

log = logging.getLogger("catalog_server")


def _source_list(value: str) -> list[str]:
    if value == "all":
        return list(STEPS)
    if value == "none":
        return []
    names = [part.strip() for part in value.split(",") if part.strip()]
    unknown = [name for name in names if name not in STEPS]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown source(s): {', '.join(unknown)}; choose from {', '.join(STEPS)}"
        )
    return names


def _until_swept(value: str) -> list[str]:
    if value == "none":
        raise argparse.ArgumentTypeError("use a source name or 'all'")
    if value == "all":
        # Only the sources have a sweep; builder steps such as f95_threads do not.
        return list(SOURCES)
    names = _source_list(value)
    unswept = [name for name in names if name not in SOURCE_TABLES]
    if unswept:
        raise argparse.ArgumentTypeError(f"{', '.join(unswept)} has no sweep")
    return names


class Args(argparse.Namespace):
    data_dir: str | None = None
    command: str = ""
    sources: list[str] = []
    until_swept: list[str] = []
    no_publish: bool = False
    force_publish: bool = False
    step: str = ""
    source: str | None = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m catalog_server",
        description="Build and publish the wLib game catalog.",
    )
    _ = parser.add_argument(
        "--data-dir",
        default=None,
        help="builder data folder (default: $WLIB_CATALOG_DATA_DIR or /var/lib/wlib-catalog)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser(
        "run", help="collect from the sources, then build and publish a snapshot"
    )
    _ = run_parser.add_argument(
        "--sources",
        type=_source_list,
        default=list(STEPS),
        help="comma-separated sources to collect, 'all' (default) or 'none' to only publish",
    )
    _ = run_parser.add_argument(
        "--until-swept",
        type=_until_swept,
        default=[],
        metavar="SOURCE|all",
        help="wait out request budgets until these sources finish a full sweep",
    )
    _ = run_parser.add_argument(
        "--no-publish", action="store_true", help="skip the snapshot and upload"
    )
    _ = run_parser.add_argument(
        "--force-publish",
        action="store_true",
        help="publish even when the catalog is empty or a source lost over half its rows",
    )
    serve_parser = commands.add_parser(
        "serve",
        help="run the builder continuously: hourly checks, spread-out sweeps, "
        + "publishes at 00, 06, 12 and 18 UTC",
    )
    _ = serve_parser.add_argument(
        "--sources",
        type=_source_list,
        default=list(STEPS),
        help="comma-separated sources to collect, or 'all' (default)",
    )
    _ = serve_parser.add_argument(
        "--no-publish",
        action="store_true",
        help="rebuild links and the tag map at each publish time, but upload nothing",
    )
    _ = commands.add_parser(
        "status", help="show the builder, recent runs, budgets, pauses and cursors"
    )
    errors_parser = commands.add_parser(
        "errors", help="show what the sites answered when requests failed, newest first"
    )
    _ = errors_parser.add_argument(
        "source", nargs="?", choices=list(STEPS), help="only this source"
    )
    accept_parser = commands.add_parser(
        "accept-removals",
        help="let the next complete sweep of a LewdCorner step mark the entries "
        + "removed that it holds back (see the report's Problems)",
    )
    _ = accept_parser.add_argument(
        "step", choices=REMOVAL_HOLD_SOURCES, help="the step that holds a removal"
    )
    _ = commands.add_parser(
        "check-f95-login",
        help="open F95 in the browser with the login cookie and report the account",
    )
    _ = commands.add_parser(
        "check-lc-login",
        help="open LewdCorner in the browser with the login cookie and report the account",
    )
    _ = commands.add_parser(
        "check-steam-key",
        help="send one Steam app list request with the Steam Web API key",
    )
    return parser


ALREADY_RUNNING = (
    "the catalog builder already runs on this data folder (serve.lock); "
    + "stop it first, e.g. systemctl stop wlib-catalog.service"
)


def _status(folder: str) -> int:
    catalog, state = open_stores(folder)
    now = time.time()
    try:
        last = state.last_published_run()
        slot = state.get(DAEMON_KEY, SLOT_KEY)
        retry = state.get(DAEMON_KEY, RETRY_KEY)
        next_publish: str | None = None
        if isinstance(slot, (int, float)):
            upcoming = slot_after(float(slot))
            if isinstance(retry, (int, float)):
                upcoming = min(upcoming, float(retry))
            next_publish = iso(upcoming)
        report = {
            "daemon": {
                "running": serve_lock_held(folder),
                "last_publish": last["finished_at"] if last else None,
                "next_publish": next_publish,
            },
            "pauses": {
                site: {"until": iso(until), "reason": reason}
                for site, (until, reason) in state.pauses(now).items()
            },
            "runs": state.recent_runs(),
            "sources": {
                name: {
                    "rows": catalog.count(name),
                    **state.source_status(name),
                    "state": state.items(name),
                    "requests_last_hour": len(state.request_times(name, now - 3600)),
                    "background_requests_last_hour": len(
                        state.request_times(name, now - 3600, LANE_BACKGROUND)
                    ),
                }
                for name in STEPS
            },
        }
    finally:
        catalog.close()
        state.close()
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _errors(folder: str, source: str | None) -> int:
    catalog, state = open_stores(folder)
    try:
        found = state.errors(source)
    finally:
        catalog.close()
        state.close()
    report = [{**asdict(error), "at": iso(error.at)} for error in found]
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _accept_removals(folder: str, step: str) -> int:
    with tool_lock(folder) as acquired:
        if not acquired:
            log.error("%s; try again later", busy_message())
            return 1
        catalog, state = open_stores(folder)
        try:
            count = accept_held_removals(state, step)
        finally:
            catalog.close()
            state.close()
    if count is None:
        log.error("%s holds no removal; nothing changed", step)
        return 1
    print(
        f"Accepted: the next complete {step} sweep marks the {count:,} held entries "
        + "removed, unless many more are missing by then"
    )
    return 0


F95_HOME_URL = "https://f95zone.to/"
LC_HOME_URL = "https://lewdcorner.com/"
_LOGGED_IN_RE = re.compile(r'<html[^>]*\sdata-logged-in="true"')
_ACCOUNT_NAME_RE = re.compile(
    r'<a href="/account/"[^>]*>.*?<span class="p-navgroup-linkText">([^<]+)</span>',
    re.S,
)


# Pacer keys whose requests carry the site's login cookie. LC's thread pages
# and Plus listings are read as a guest.
LOGIN_SITES = frozenset({"f95", "f95_threads", "lc"})


class NetworkSettings:
    """Proxies, browser sites and the F95 and LC logins, read from the environment."""

    def __init__(self) -> None:
        self.proxies: dict[str, str] = site_proxies_from_env()
        sites = set(browser_sites_from_env())
        # Thread pages, the Plus listings and the DLsite descriptions go the
        # same way as their feed.
        for feed, steps in (
            ("f95", ("f95_threads",)),
            ("lc", ("lc_plus", "lc_threads")),
            ("dlsite", ("dlsite_details",)),
        ):
            if feed in sites:
                sites.update(steps)
        self.browser_sites: frozenset[str] = frozenset(sites)
        self.f95_cookie: str | None = f95_cookie_from_env()
        if self.f95_cookie is not None and "f95" not in self.browser_sites:
            # Only the browser keeps the cookie to f95zone.to.
            raise ValueError(f"the F95 login cookie needs f95 in {BROWSER_SITES_ENV}")
        self.lc_cookie: str | None = lc_cookie_from_env()
        if self.lc_cookie is not None and "lc" not in self.browser_sites:
            # Only the browser keeps the cookie to lewdcorner.com.
            raise ValueError(f"the LC login cookie needs lc in {BROWSER_SITES_ENV}")
        # Never logged or shown: only `GetAppList` requests carry it.
        self.steam_key: str | None = steam_key_from_env()

    def cookies(self) -> list[dict[str, object]]:
        """Each login cookie is scoped to its own site's domain."""
        cookies: list[dict[str, object]] = []
        if self.f95_cookie:
            cookies.extend(f95_login_cookies(self.f95_cookie))
        if self.lc_cookie:
            cookies.extend(lc_login_cookies(self.lc_cookie))
        return cookies

    def transports(
        self, browser: BrowserTransport | None
    ) -> dict[str, Transport] | None:
        """The browser view per browser site: the login view for the feeds
        that need it, the guest view (no cookies) for everything else."""
        if browser is None:
            return None
        guest = browser.guest()
        return {
            site: browser if site in LOGIN_SITES else guest
            for site in self.browser_sites
        }

    def browser(self, given: BrowserTransport | None) -> BrowserTransport | None:
        if not self.browser_sites:
            return None
        if given is not None:
            return given
        return BrowserTransport(cookies=self.cookies())


def _check_login(
    folder: str,
    browser: BrowserTransport | None,
    *,
    site: str,
    home_url: str,
    cookie_hint: str,
) -> int:
    if (
        browser is None
    ):  # NetworkSettings needs the site in the browser sites for a cookie.
        return 2
    with tool_lock(folder) as acquired:
        if not acquired:
            log.error("%s; try again later", busy_message())
            return 1
        # One request to the home page, outside the Pacer: its budget is for
        # the site's rate-limited feed, which this does not use.
        try:
            response = browser(Request("GET", home_url))
        except ConnectionError as exc:
            log.error("could not open %s: %s", site, exc)
            return 1
        finally:
            browser.close()
    if response.status != 200:
        log.error("%s answered HTTP %s", site, response.status)
        return 1
    html = response.text()
    if not _LOGGED_IN_RE.search(html):
        log.error("%s does not see a login; %s", site, cookie_hint)
        return 1
    name = _ACCOUNT_NAME_RE.search(html)
    print(
        f"Logged in to {site} as {name.group(1).strip() if name else '(unknown name)'}"
    )
    return 0


def _check_f95_login(
    folder: str, settings: NetworkSettings, given: BrowserTransport | None
) -> int:
    if settings.f95_cookie is None:
        log.error(
            "no F95 login: set WLIB_CATALOG_F95_COOKIE in /etc/wlib-catalog/f95.env"
        )
        return 2
    return _check_login(
        folder,
        settings.browser(given),
        site="F95",
        home_url=F95_HOME_URL,
        cookie_hint="the xf_user cookie is wrong or expired",
    )


def _check_lc_login(
    folder: str, settings: NetworkSettings, given: BrowserTransport | None
) -> int:
    if settings.lc_cookie is None:
        log.error("no LC login: set WLIB_CATALOG_LC_COOKIE in /etc/wlib-catalog/lc.env")
        return 2
    return _check_login(
        folder,
        settings.browser(given),
        site="LewdCorner",
        home_url=LC_HOME_URL,
        cookie_hint="the LC xf_user cookie is wrong or expired",
    )


def _check_steam_key(settings: NetworkSettings, transport: Transport) -> int:
    """One `GetAppList` request of one app, outside the Pacer. Prints only
    whether the key works or the HTTP status, never the key or the URL."""
    if settings.steam_key is None:
        log.error(
            "no Steam key: set WLIB_CATALOG_STEAM_KEY in /etc/wlib-catalog/steam.env"
        )
        return 2
    url = app_list_url(settings.steam_key, limit=1)
    try:
        response = transport(
            Request(
                "GET", url, {"User-Agent": USER_AGENT, "Accept": "application/json"}
            )
        )
    except ConnectionError as exc:
        log.error("could not reach Steam: %s", exc)
        return 1
    if response.status != 200:
        log.error("Steam answered HTTP %s", response.status)
        return 1
    try:
        _ = parse_app_list(response.json())
    except ValueError:
        log.error("Steam sent an answer that is not an app list")
        return 1
    print("Steam key works")
    return 0


def _discord_report(
    webhook: str, skipped: Mapping[str, str], transport: Transport
) -> Callable[[RunResult], None]:
    def report(result: RunResult) -> None:
        payload = build_report(
            result, sources=frozenset(SOURCE_TABLES), skipped=skipped
        )
        _ = send_report(webhook, payload, transport)

    return report


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: Transport = urllib_transport,
    browser: BrowserTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
    storage_factory: Callable[[], Storage | None] | None = None,
    webhook_transport: Transport = urllib_transport,
) -> int:
    args = build_parser().parse_args(argv, namespace=Args())
    folder = args.data_dir or data_dir()
    if args.command == "status":
        return _status(folder)
    if args.command == "errors":
        return _errors(folder, args.source)
    if args.command == "accept-removals":
        return _accept_removals(folder, args.step)

    collects = args.command in ("run", "serve")
    try:
        settings = NetworkSettings()
        webhook = discord_webhook_from_env() if collects else None
    except ValueError as exc:
        log.error("%s", exc)
        return 2
    if args.command == "check-f95-login":
        return _check_f95_login(folder, settings, browser)
    if args.command == "check-lc-login":
        return _check_lc_login(folder, settings, browser)
    if args.command == "check-steam-key":
        return _check_steam_key(settings, transport)

    storage: Storage | None = None
    if not args.no_publish:
        if storage_factory is not None:
            storage = storage_factory()
        else:
            config = r2_config_from_env()
            if config is None:
                log.error(
                    "publishing needs R2_ACCOUNT_ID, R2_ACCESS_KEY_ID and "
                    + "R2_SECRET_ACCESS_KEY; pass --no-publish to skip it"
                )
                return 2
            storage = R2Storage(config)

    for site, proxy in sorted(settings.proxies.items()):
        log.info("%s requests go through the proxy %s", site, proxy)
    if settings.browser_sites:
        log.info(
            "%s requests go through the browser",
            ", ".join(sorted(settings.browser_sites)),
        )
    if settings.f95_cookie is not None:
        log.info("f95 requests send the login cookie")
    if settings.lc_cookie is not None:
        log.info("lc feed requests send the login cookie")
    log.info("lc_plus and lc_threads requests are guest requests and send no cookie")

    selected = list(args.sources)
    until = list(args.until_swept) if args.command == "run" else []
    for name in until:
        if name not in selected:
            selected.append(name)
    skipped: dict[str, str] = {}
    if "f95_threads" in selected and settings.f95_cookie is None:
        # F95 hides links from guests, so thread pages are read only when logged in.
        skipped["f95_threads"] = "it needs the F95 login cookie"
    if settings.lc_cookie is None and "lc" in selected:
        # Without the login LC shows no feed. The Plus listings and the thread
        # pages are read as a guest, so they still run.
        skipped["lc"] = "it needs the LC login cookie"
    for name, reason in skipped.items():
        log.info("%s: skipped, %s", name, reason)
        selected.remove(name)
    steps = [name for name in STEPS if name in selected]

    # Only publishing runs (or tries) send a report.
    report = (
        _discord_report(webhook, skipped, webhook_transport)
        if webhook is not None and storage is not None
        else None
    )
    on_pause = (
        quick_check_alert(webhook, webhook_transport, sleep)
        if webhook is not None
        else None
    )
    with serve_lock(folder) as acquired:
        if not acquired:
            log.error("%s", ALREADY_RUNNING)
            return 1
        if args.command == "serve":
            return _serve(
                folder,
                settings,
                browser,
                transport,
                sleep,
                storage,
                report,
                on_pause,
                steps,
            )
        catalog, state = open_stores(folder)
        browser = settings.browser(browser)
        step_lock = StepLock(folder)
        try:
            pacer = Pacer(
                state,
                transport,
                sleep=sleep,
                wait_for_budget=until,
                proxies=settings.proxies,
                transports=settings.transports(browser),
                on_pause=on_pause,
            )
            result = run(
                catalog,
                state,
                pacer,
                get_sources(steam_key=settings.steam_key),
                steps,
                storage=storage,
                work_dir=folder,
                force_publish=args.force_publish,
                report=report,
                step_lock=step_lock,
            )
        finally:
            step_lock.close()
            if browser is not None:
                browser.close()
            catalog.close()
            state.close()
    failed = [
        name for name, outcome in result.sources.items() if outcome.status == "error"
    ]
    unswept = [
        name
        for name in until
        if name in result.sources
        and not result.sources[name].sweep_completed
        and result.sources[name].status != "ok"
    ]
    return 1 if failed or unswept or result.publish_refused else 0


def _serve(
    folder: str,
    settings: NetworkSettings,
    given_browser: BrowserTransport | None,
    transport: Transport,
    sleep: Callable[[float], None],
    storage: Storage | None,
    report: Callable[[RunResult], None] | None,
    on_pause: Callable[[PauseEvent], None] | None,
    steps: Sequence[str],
) -> int:
    catalog, state = open_stores(folder)
    browser = settings.browser(given_browser)
    watchdog = Watchdog()
    step_lock = StepLock(folder, while_waiting=watchdog.idle)
    try:
        pacer = Pacer(
            state,
            transport,
            sleep=sleep,
            proxies=settings.proxies,
            transports=settings.transports(browser),
            may_wait=False,
            on_pause=on_pause,
        )
        daemon = Daemon(
            catalog,
            state,
            pacer,
            get_sources(steam_key=settings.steam_key),
            steps,
            storage=storage,
            work_dir=folder,
            browser=browser,
            report=report,
            step_lock=step_lock,
            watchdog=watchdog,
        )

        def stop(signum: int, _frame: object) -> None:
            log.info(
                "got %s; stopping at the next page boundary",
                signal.Signals(signum).name,
            )
            daemon.request_stop()

        previous = {
            signum: signal.signal(signum, stop)
            for signum in (signal.SIGTERM, signal.SIGINT)
        }
        try:
            return daemon.run()
        finally:
            for signum, handler in previous.items():
                _ = signal.signal(signum, handler)
    finally:
        step_lock.close()
        if browser is not None:
            browser.close()
        catalog.close()
        state.close()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    sys.exit(main())

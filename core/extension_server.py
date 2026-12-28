# SPDX-License-Identifier: GPL-3.0-or-later
"""Local HTTP server for the wLib browser extension on 127.0.0.1:8183.

main() binds it, then sets api_ref and window_ref once the API and the window exist.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import threading
import time
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, cast, override
from urllib.parse import urlsplit

from core import lewdcorner, main_window, ui_events
from collections.abc import Callable, Mapping

from core.api import APP_VERSION
from core.app_log import RepeatLimiter
from core.f95zone import extract_thread_id, normalize_thread_url
from core.messages import error_fields, msg, read_error
from core.ownership import OWNERSHIP_WISHLIST, is_game_wishlisted

if TYPE_CHECKING:
    from webview import Window

    from core.api import Api


DEV_MODE = os.environ.get("DEV_MODE", "0") == "1"
_log = logging.getLogger("wlib.extension")
# An extension retries a refused request every few seconds; log each kind once
# per key every few minutes, with a count of the repeats.
_repeats = RepeatLimiter()
VITE_DEV_SERVER = "http://localhost:5173"
EXTENSION_REQUEST_HEADER = "X-wLib-Extension"
# Answers for an extension the user has not allowed (core/extension_pairing.py).
PAIRING_ERRORS: dict[str, dict[str, str]] = {
    "pending": {
        "error": "Allow this browser extension in the wLib app, then try again.",
        "error_code": "pairing_required",
    },
    "denied": {
        "error": "wLib refused this browser extension. Restart wLib to ask again.",
        "error_code": "pairing_denied",
    },
    "invalid": {
        "error": "Update the wLib browser extension to connect.",
        "error_code": "extension_outdated",
    },
}
# Sync sign-in redirects: path -> (Api method, provider name for the result page).
OAUTH_CALLBACKS = {
    "/dropbox/callback": ("complete_dropbox_callback", "Dropbox"),
    "/gdrive/callback": ("complete_gdrive_callback", "Google Drive"),
}
MAX_EXTENSION_BODY_BYTES = 1024 * 1024
# An oversized body is read and dropped up to this size so the client gets the
# 413 reply; anything larger is cut off with a connection reset.
MAX_DISCARDED_BODY_BYTES = 64 * 1024 * 1024
# Stays under the extension's 10 s request timeout.
DATABASE_READY_TIMEOUT = 8.0


window_ref: Window | None = None
api_ref: Api | None = None


# Extension error codes of an LC screenshot fetch that LC's own answer caused;
# the URL is not tried again for 24 hours. Timeouts and network errors are not.
LC_FAILURE_CODES = frozenset({"too_large", "offsite_redirect", "refused"})


def _touch_lc_copy(path: Path, older_than: float) -> None:
    """Give a served LC copy a new mtime when its own is older than `older_than`
    seconds, so it counts as used. A failure only lets it age out earlier."""
    try:
        if time.time() - path.stat().st_mtime > older_than:
            os.utime(path)
    except OSError:
        pass


_THREAD_STATE_KEYS = ("thread_onhold", "thread_abandoned", "thread_states_seen_at")


def _page_lc_prefixes(raw: list[object], raw_ids: object) -> list[lewdcorner.LcPrefix]:
    """LC page prefixes from the extension: name strings, with their prefix ids
    in a parallel `prefix_ids` list (extension 1.2.13 and later).

    The names stay plain strings so an older wLib still reads them; a missing
    or mismatched id list leaves every id unknown.
    """
    ids = cast(list[object], raw_ids) if isinstance(raw_ids, list) else []
    if len(ids) != len(raw):
        ids = []
    prefixes: list[lewdcorner.LcPrefix] = []
    for index, item in enumerate(raw):
        if prefix := lewdcorner.lc_prefix(item, ids[index] if ids else None):
            prefixes.append(prefix)
    return prefixes


class ExtensionRequestHandler(BaseHTTPRequestHandler):
    # Idle or stalled clients would otherwise hold a server thread forever.
    timeout = 10  # pyright: ignore[reportUnannotatedClassAttribute]
    close_connection: bool
    _body_discarded: bool = False

    @override
    def parse_request(self) -> bool:
        # One flag per request: a kept-alive connection reads a new body.
        self._body_discarded = False
        if not super().parse_request():
            return False

        hosts = self.headers.get_all("Host", [])
        if len(hosts) == 1 and hosts[0].lower() in {
            "localhost:8183",
            "127.0.0.1:8183",
        }:
            return True

        shown = ", ".join(str(host)[:100] for host in hosts) or "none"
        _repeats.log(
            _log,
            logging.WARNING,
            f"host:{shown}",
            "Refused extension server request %s %s: Host %s is not localhost:8183 or 127.0.0.1:8183 "
            + "(a proxy or another program sent it)",
            self._log_method(),
            self._log_path(),
            shown,
        )
        self._discard_request_body()
        self.send_response(403)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        _ = self.wfile.write(b'{"success": false, "error": "Host not allowed"}')
        return False

    def _discard_request_body(self) -> None:
        # Closing with unread request data makes the OS reset the connection
        # (always on Windows), so the client sees an abort instead of our reply.
        # Only once per request: a second read would wait for bytes that
        # never come (do_GET drains first, then a rejection helper drains).
        if self._body_discarded:
            return
        self._body_discarded = True
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return
        if not 0 < length <= MAX_DISCARDED_BODY_BYTES:
            return
        try:
            while length > 0:
                chunk = self.rfile.read(min(length, 64 * 1024))
                if not chunk:
                    break
                length -= len(chunk)
        except OSError:
            pass

    def _runner_request(self) -> bool:
        """True for a request from wLib's own Steam runner (see steam_runner.runner_token)."""
        import secrets

        from core.steam_runner import RUNNER_HEADER, runner_token

        sent = self.headers.get(RUNNER_HEADER) or ""
        try:
            expected = runner_token()
        except OSError:
            return False
        return bool(sent) and secrets.compare_digest(sent, expected)

    def _log_method(self) -> str:
        return str(getattr(self, "command", "") or "?")

    def _log_path(self) -> str:
        """The request path without its query, which can hold the pairing token."""
        return urlsplit(self.path).path[:200] or "/"

    def _pairing_state(self, token: object) -> str:
        """ "paired", or why this caller may not use the extension endpoints.

        An extension Origin alone proves nothing: every installed extension
        has one, and local programs send none. The caller must also hold a
        token the user allowed in the app (core/extension_pairing.py)."""
        origin = (self.headers.get("Origin") or "").strip()
        if DEV_MODE and origin == VITE_DEV_SERVER:
            return "paired"
        from core.extension_pairing import store

        state, new_request = store().check(token, origin)
        if state != "paired":
            self._log_pairing_refusal(token, origin, state, new_request)
        if new_request and window_ref:
            try:
                ui_events.post_event("wlib-extension-pairing")
            except Exception as exc:
                print(f"[wLib] Failed to announce extension pairing request: {exc}")
        elif new_request:
            _log.warning("No wLib window to show the pairing request in yet")
        return state

    def _log_pairing_refusal(
        self, token: object, origin: str, state: str, new_request: bool
    ) -> None:
        from core.extension_pairing import (
            browser_name,
            pairing_code,
            token_hash,
            valid_token,
        )

        browser = browser_name(origin)
        if not valid_token(token):
            _repeats.log(
                _log,
                logging.WARNING,
                f"pairing-invalid:{origin}",
                "Refused %s extension request %s %s: no valid pairing token "
                + "(extension older than pairing, or its storage was cleared)",
                browser,
                self._log_method(),
                self._log_path(),
            )
            return
        code = pairing_code(token_hash(cast(str, token)))
        if new_request:
            _log.info(
                "Pairing request from %s extension, code %s (origin %s); "
                + "waiting for the user to allow it in wLib",
                browser,
                code,
                origin[:100] or "none",
            )
            return
        reasons = {
            "pending": "waiting for the user to allow it in wLib",
            "denied": "refused in wLib, or too many unanswered requests; restart wLib to ask again",
        }
        _repeats.log(
            _log,
            logging.WARNING,
            f"pairing:{code}:{state}",
            "Refused %s extension code %s for %s %s: %s",
            browser,
            code,
            self._log_method(),
            self._log_path(),
            reasons.get(state, state),
        )

    def _require_pairing(self, allowed_origin: str, token: object = None) -> bool:
        """True for a paired caller; otherwise answers 403 and returns False."""
        state = self._pairing_state(
            self.headers.get(EXTENSION_REQUEST_HEADER) if token is None else token
        )
        if state == "paired":
            return True
        self._discard_request_body()
        self.send_response(403)
        self._send_cors_headers(allowed_origin)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        _ = self.wfile.write(
            json.dumps({"success": False, **PAIRING_ERRORS[state]}).encode()
        )
        return False

    def _wait_for_database(self) -> bool:
        # main() serves this port before Api() has run init_db(), so database
        # endpoints wait for the schema instead of reading it mid-migration.
        ready = getattr(getattr(self, "server", None), "database_ready", None)
        return not isinstance(ready, threading.Event) or ready.wait(
            DATABASE_READY_TIMEOUT
        )

    def _find_matching_game(
        self, url: object, ids: Sequence[str] = ()
    ) -> dict[str, object] | None:
        if not isinstance(url, str) or not url.strip():
            return None

        from core.database import (
            find_game_by_f95_url,
            find_game_by_lc_url,
            find_games_by_links,
            get_game,
        )
        from core.game_lookup import resolve_page
        from core.store_links import parse_store_link

        thread_game = (
            find_game_by_lc_url(url)
            if lewdcorner.extract_thread_id(url)
            else find_game_by_f95_url(url)
        )
        if thread_game:
            return thread_game
        resolved = resolve_page(url, ids)
        matches = resolved["matches"]
        if len(matches) > 1:
            page = parse_store_link(url)
            if page is None:
                try:
                    host = urlsplit(url).hostname
                except ValueError:
                    host = None
                if host in {"ryuugames.com", "www.ryuugames.com"}:
                    # A post permalink carries its own ID via the page or catalog.
                    page = next(
                        (
                            link
                            for link in resolved["ids"]
                            if link["source"] == "ryuugames"
                        ),
                        None,
                    )
            if page is not None:
                matches = find_games_by_links([page]) or matches
        return get_game(matches[0]) if matches else None

    def _build_check_payload(
        self, url: object, ids: Sequence[str] = ()
    ) -> dict[str, object]:
        matching_game = (
            self._find_matching_game(url, ids) if ids else self._find_matching_game(url)
        )
        payload: dict[str, object] = {"exists": matching_game is not None}

        if matching_game is not None:
            if isinstance(matching_game.get("id"), int):
                payload["gameId"] = matching_game["id"]
            if (
                extract_thread_id(url)
                and not matching_game.get("f95_url")
                and isinstance(matching_game.get("id"), int)
            ):
                from core.game_lookup import resolve_page

                if len(resolve_page(str(url), ids)["matches"]) == 1:
                    payload["canAttachThread"] = True
            if lewdcorner.extract_thread_id(url) and not matching_game.get("lc_url"):
                from core.game_lookup import resolve_page

                if resolve_page(str(url), ids)["attach_lc_available"]:
                    payload["attach_lc_available"] = True
            payload["wishlisted"] = is_game_wishlisted(matching_game)
            play_status = matching_game.get("play_status")
            if isinstance(play_status, str) and play_status.strip():
                from core.database import play_status_label

                payload["playStatus"] = play_status.strip()
                # The name this app shows, so the widget uses the same word.
                payload["playStatusLabel"] = play_status_label(play_status.strip())

        return payload

    def _versions(self) -> dict[str, object]:
        """The app version, and the extension version the app has installed."""
        versions: dict[str, object] = {"app_version": APP_VERSION}
        sync_api = getattr(getattr(self, "server", None), "sync_api", None)
        if sync_api is None:
            sync_api = api_ref
        if sync_api is not None:
            try:
                sync_status = sync_api.get_startup_extension_sync_status()
                installed_version = sync_status.get("installed_version")
                if sync_status.get("success") and installed_version:
                    versions["extension_version"] = installed_version
            except Exception:
                pass
        return versions

    def _page_marks(self) -> tuple[int, dict[str, object]]:
        """Status and answer of `POST /api/page-marks` for a paired caller."""
        from core.page_marks import parse_threads

        try:
            length = int(self.headers.get("Content-Length", "0"))
            threads = parse_threads(
                cast(object, json.loads(self.rfile.read(max(length, 0))))
            )
        except (ValueError, RecursionError) as exc:
            error = "Request body must be JSON"
            if type(exc) is ValueError:
                error = str(exc) or error
            return 400, {"success": False, "error": error}
        if not self._wait_for_database() or api_ref is None:
            return 503, {"success": False, "error": "Application is not ready"}
        try:
            marks = api_ref.get_page_marks(threads)
        except Exception:
            _log.exception("Could not look up the page marks")
            return 500, {
                "success": False,
                "error": "wLib could not check the library. Try again.",
                "error_code": "lookup_failed",
            }
        return 200, {"success": True, **marks, **self._versions()}

    def _prepare_game_payload(self, raw: object) -> dict[str, object]:
        from core.game_lookup import (
            combined_thread_entry,
            f95_thread_entries,
            lc_thread_entries,
            lookup_lc_partner,
            resolve_page,
        )
        from core.store_links import coerce_store_links

        if not isinstance(raw, dict):
            raise ValueError("Request body must be a JSON object")
        payload = dict(cast(dict[str, object], raw))
        source_url = payload.get("url")
        page_url = str(payload.get("pageUrl") or source_url or "")
        lc_url = lewdcorner.normalize_thread_url(source_url)
        f95_url = (
            normalize_thread_url(source_url) if extract_thread_id(source_url) else ""
        )
        links = coerce_store_links(payload.get("links"))
        if not (lc_url or f95_url or links):
            raise ValueError(
                "An F95 or LewdCorner thread URL or store link is required"
            )

        # The page's own identities are saved. Its catalog partner thread is a
        # suggestion (the Add dialog offers it) and duplicate evidence only.
        page_supplied = list(links)
        partner = lookup_lc_partner(lc_url or f95_url) if lc_url or f95_url else {}
        partner_f95 = "" if f95_url else partner.get("f95_url", "")
        partner_lc = "" if lc_url else partner.get("lc_url", "")
        payload["url"] = f95_url
        payload["lc_url"] = lc_url
        _ = payload.pop("lc_suggested", None)
        _ = payload.pop("f95_suggested", None)
        if partner_lc:
            payload["lc_suggested"] = partner_lc
        if partner_f95:
            payload["f95_suggested"] = partner_f95
        resolved = resolve_page(
            page_url, [f"{link['source']}:{link['id']}" for link in links]
        )
        expanded = resolved["ids"]
        if lc_url:
            # A catalog title and developer, when there are ones, replace these below.
            heading = str(payload.get("title") or "").strip()
            title, title_developer = lewdcorner.split_title(heading)
            payload["title"] = title or heading
            # The page's Developer field wins over the title's last bracket group.
            if title_developer and not str(payload.get("developer") or "").strip():
                payload["developer"] = title_developer
            payload["screenshots"] = lewdcorner.page_screenshots(
                payload.get("screenshots")
            )
            raw_prefixes = payload.get("prefixes")
            if isinstance(raw_prefixes, list):
                prefixes = _page_lc_prefixes(
                    cast(list[object], raw_prefixes), payload.get("prefix_ids")
                )
                engine, flags = lewdcorner.prefix_details(prefixes)
                payload["engine"] = engine
                payload["thread_completed"] = flags.completed
                # An empty list carries no page state to prefer over the catalog.
                if prefixes:
                    payload["thread_onhold"] = flags.onhold
                    payload["thread_abandoned"] = flags.abandoned
            f95_id = extract_thread_id(partner_f95)
            entry = combined_thread_entry(
                f95_thread_entries([f95_id]).get(f95_id, {}), resolved["catalog_entry"]
            )
            expanded = coerce_store_links(entry.get("links"))
        elif partner_lc:
            lc_id = lewdcorner.extract_thread_id(partner_lc)
            f95_id = extract_thread_id(f95_url)
            fallback = combined_thread_entry(
                f95_thread_entries([f95_id]).get(f95_id, {}),
                lc_thread_entries([lc_id]).get(lc_id, {}),
            )
            for key, value in fallback.items():
                if (
                    key != "links"
                    and payload.get(key) in (None, "", [])
                    and value is not None
                ):
                    payload[key] = value
            entry = resolved["catalog_entry"]
            expanded = coerce_store_links(
                [*expanded, *cast(list[object], fallback.get("links") or [])]
            )
            if not page_supplied:
                # The F95 post's own store links, as a thread add reads them.
                own = f95_thread_entries([f95_id]).get(f95_id, {})
                page_supplied = coerce_store_links(own.get("links"))
        else:
            entry = resolved["catalog_entry"]
        if not lc_url:
            # Only LC page adds send screenshots; F95 adds get them from the thread scrape.
            _ = payload.pop("screenshots", None)
        # The On Hold and Abandoned states come from one source: the page the
        # extension read, else the catalog entry, both values and their time together.
        has_states = (
            payload.get("thread_onhold") is not None
            and payload.get("thread_abandoned") is not None
        )
        for key, value in entry.items():
            if key == "links" or key in _THREAD_STATE_KEYS:
                continue
            if value or (key == "thread_completed" and value is False):
                payload[key] = value
        if (
            not has_states
            and entry.get("thread_onhold") is not None
            and entry.get("thread_abandoned") is not None
        ):
            for key in _THREAD_STATE_KEYS:
                payload[key] = entry.get(key)
        payload["pageUrl"] = page_url
        # Saved: what the page supplied or states itself. Catalog-only IDs
        # are suggestions for the Add dialog and duplicate evidence for
        # Wishlist, never saved without a choice.
        page_links = coerce_store_links([*page_supplied, *resolved["page_ids"]])
        page_keys = {(link["source"], link["id"]) for link in page_links}
        payload["links"] = page_links
        payload["suggested_links"] = [
            link
            for link in coerce_store_links([*links, *expanded])
            if (link["source"], link["id"]) not in page_keys
        ]
        if not str(payload.get("title") or "").strip():
            raise ValueError(
                "A title and an F95 or LewdCorner thread URL or store link are required"
            )
        return payload

    def _attach_lc(self, url: object) -> dict[str, object]:
        from core.database import (
            attach_lc_thread,
            find_game_by_f95_url,
            find_game_by_lc_url,
        )
        from core.game_lookup import f95_for_lc

        thread_id = lewdcorner.extract_thread_id(url)
        if not thread_id:
            raise ValueError("A LewdCorner thread URL is required")
        normalized = lewdcorner.normalize_thread_url(url)
        if find_game_by_lc_url(normalized):
            return {
                "success": False,
                "error": "LewdCorner thread is already in wLib",
                "error_code": "duplicate_url",
            }
        partner = f95_for_lc(thread_id)
        f95 = f"https://f95zone.to/threads/{partner}/" if partner else ""
        game = find_game_by_f95_url(f95) if f95 else None
        if game and attach_lc_thread(int(str(game["id"])), normalized, f95):
            return {"success": True, "attached": True, "id": game["id"]}
        return {"success": False, "error": "No matching game can accept this thread"}

    def _open_add_dialog(self, payload: dict[str, object]) -> None:
        # Only the Game Detail form sets launch commands; a page never does.
        payload = {
            key: value
            for key, value in payload.items()
            if key
            not in ("pre_launch_command", "post_exit_command", "launch_commands_review")
        }
        ui_events.post_event("wlib-extension-add", payload)

    def _get_allowed_origin(self) -> str | None:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return ""

        if origin.startswith(("chrome-extension://", "moz-extension://")):
            return origin

        if DEV_MODE and origin == VITE_DEV_SERVER:
            return origin

        return None

    def _send_cors_headers(self, allowed_origin: str) -> None:
        self.send_header("Vary", "Origin")
        if allowed_origin:
            self.send_header("Access-Control-Allow-Origin", allowed_origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers", f"Content-Type, {EXTENSION_REQUEST_HEADER}"
        )

    def _reject_origin(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()[:100] or "none"
        _repeats.log(
            _log,
            logging.WARNING,
            f"origin:{origin}",
            "Refused extension server request %s %s from Origin %s: not a browser extension",
            self._log_method(),
            self._log_path(),
            origin,
        )
        self._discard_request_body()
        self.send_response(403)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        _ = self.wfile.write(b'{"success": false, "error": "Origin not allowed"}')

    @override
    def log_message(self, format: str, *args: object) -> None:
        # Suppress default HTTP server logs to keep the console clean
        pass

    def do_OPTIONS(self) -> None:
        allowed_origin = self._get_allowed_origin()
        if allowed_origin is None:
            self._reject_origin()
            return

        self._discard_request_body()
        self.send_response(200, "ok")
        self._send_cors_headers(allowed_origin)
        self.end_headers()

    def _is_bridge_origin_allowed(self, origin: str) -> bool:
        return origin.startswith(("chrome-extension://", "moz-extension://"))

    def _header_tokens(self, name: str) -> set[str]:
        """Lowercase comma-separated tokens of every ``name`` header."""
        values = self.headers.get_all(name) or []
        return {
            token.strip().lower()
            for value in values
            for token in str(value).split(",")
            if token.strip()
        }

    def _send_bridge_error(self, status: int, error: bytes) -> None:
        text = error.decode("ascii", "replace")
        _repeats.log(
            _log,
            logging.WARNING,
            f"bridge:{status}:{text}",
            "Refused browser extension bridge connection: HTTP %s %s",
            status,
            text,
        )
        self._discard_request_body()
        self.send_response(status)
        if status == 426:
            self.send_header("Sec-WebSocket-Version", "13")
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        _ = self.wfile.write(b'{"success": false, "error": "' + error + b'"}')

    def _handle_bridge_upgrade(self) -> None:
        # RFC 6455 section 4.2.1: an HTTP/1.1 GET with "Upgrade: websocket"
        # and "Connection: Upgrade".
        if (
            self.request_version != "HTTP/1.1"
            or "websocket" not in self._header_tokens("Upgrade")
            or "upgrade" not in self._header_tokens("Connection")
        ):
            self._send_bridge_error(400, b"WebSocket upgrade required")
            return

        origin = (self.headers.get("Origin") or "").strip()
        if not self._is_bridge_origin_allowed(origin):
            self._reject_origin()
            return
        # Browsers cannot set headers on a WebSocket, so the token is a query value.
        from urllib.parse import parse_qs, urlparse

        token = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        if not self._require_pairing("", token):
            return

        if (self.headers.get("Sec-WebSocket-Version") or "").strip() != "13":
            self._send_bridge_error(426, b"Unsupported Sec-WebSocket-Version")
            return

        key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        if not key:
            self._send_bridge_error(400, b"Missing Sec-WebSocket-Key")
            return

        try:
            import base64

            from core.extension_ws import websocket_accept_key

            if len(base64.b64decode(key, validate=True)) != 16:
                raise ValueError("key is not 16 bytes")
            accept = websocket_accept_key(key)
        except ValueError:  # binascii.Error and UnicodeError are ValueErrors
            self._send_bridge_error(400, b"Invalid Sec-WebSocket-Key")
            return

        self._discard_request_body()
        # RFC 6455 requires an HTTP/1.1 status line; Firefox drops the socket
        # on BaseHTTPRequestHandler's default "HTTP/1.0 101" while Chromium
        # accepts it.
        self.protocol_version: str = "HTTP/1.1"
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        sock = cast(socket.socket, self.request)
        try:
            sock.settimeout(60)
        except OSError:
            pass
        try:
            from core import extension_bridge

            from core.extension_pairing import pairing_code, token_hash

            extension_bridge.serve_bridge_connection(
                sock, self.rfile, self.wfile, pairing_code(token_hash(token))
            )
        except Exception as exc:
            print(f"[wLib] Bridge connection failed: {exc}")
        finally:
            self.close_connection = True

    def _serve_lc_image(self, key: str) -> None:
        """An LC screenshot by the key ``get_game_screenshots`` handed out.

        The copy in the cover cache folder when there is one (its mtime is
        touched at most once a day, so it counts as used); otherwise one fetch
        through the browser extension, kept as a copy. An unknown key or a
        failed fetch is a 404. A URL that LC answered with no usable image is
        a 404 with no request for 24 hours."""
        from core.extension_bridge import BridgeFailed, BridgeUnavailable
        from core.network_policy import NetworkPolicyBlockedError, request_allowed
        from core.game_covers import (
            COVER_TYPES,
            LC_COPY_TOUCH_AFTER_SECONDS,
            LC_KEY_RE,
            fetch_lc_image,
            lc_copy_file,
            lc_image_key,
            validate_image_bytes,
        )

        api = api_ref
        url = (
            api.lc_image_keys.get(key)
            if api is not None and LC_KEY_RE.fullmatch(key)
            else None
        )
        if api is None or url is None:
            self.send_error(404)
            return
        # The address holds a random per-session token; the disk copy is
        # named by the URL's hash, which another local program can work out.
        key = lc_image_key(url)
        path = lc_copy_file(key)
        try:
            if path is not None:
                data = path.read_bytes()
                content_type = COVER_TYPES[path.suffix[1:]]
                _touch_lc_copy(path, LC_COPY_TOUCH_AFTER_SECONDS)
            elif api.lc_image_failures.active(url):
                self.send_error(404)
                return
            elif not request_allowed(site="lc", url=url)[0]:
                # Local only or LewdCorner turned off: only kept copies are served.
                self.send_error(404)
                return
            else:
                try:
                    data = fetch_lc_image(url, background=False)
                except ValueError:
                    api.lc_image_failures.add(url)
                    raise
                except BridgeFailed as exc:
                    if str(exc) in LC_FAILURE_CODES:
                        api.lc_image_failures.add(url)
                    raise
                if not request_allowed(site="lc", url=url)[0]:
                    self.send_error(404)
                    return
                stored = api.cover_cache.store_lc_screenshot(key, data)
                content_type = COVER_TYPES[
                    stored.suffix[1:]
                    if stored is not None
                    else validate_image_bytes(data)
                ]
        except (
            OSError,
            ValueError,
            BridgeFailed,
            BridgeUnavailable,
            NetworkPolicyBlockedError,
        ) as exc:
            logging.getLogger(__name__).info(
                "LewdCorner screenshot %s not served: %s", key, exc
            )
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")
        self.end_headers()
        _ = self.wfile.write(data)

    def _serve_user_screenshot(self, address: str) -> None:
        """A file the user added to a game, by its exact random name.

        A name never gets other content, so the page may keep it for long.
        There is no listing (core/user_screenshots.py checks both parts)."""
        from core.game_covers import COVER_TYPES
        from core.user_screenshots import served_file

        path = served_file(address)
        try:
            if path is None:
                raise FileNotFoundError
            data = path.read_bytes()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", COVER_TYPES[path.suffix[1:]])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")
        self.end_headers()
        _ = self.wfile.write(data)

    def _serve_artwork(self, key: str) -> None:
        """A store image by the key a bridge answer handed out.

        The site, Local only and this device's content switches are checked
        on every request, a cached copy included, so a change made after the
        address was handed out wins. A fetch follows redirects only to the
        provider's own image hosts (core/artwork.py). Copies stay in memory.
        """
        from http.client import HTTPException
        from core.artwork import ArtworkBlocked, check_artwork_allowed, fetch_artwork

        api = api_ref
        ref = api.artwork_keys.get(key) if api is not None else None
        if api is None or ref is None:
            self.send_error(404)
            return
        try:
            check_artwork_allowed(ref)
            cached = api.artwork_cache.get(ref.url)
            if cached is None:
                data, content_type = fetch_artwork(ref)
                api.artwork_cache.put(ref.url, data, content_type)
            else:
                data, content_type = cached
            check_artwork_allowed(ref)
        except (ArtworkBlocked, OSError, ValueError, HTTPException) as exc:
            logging.getLogger(__name__).info(
                "Store artwork %s not served: %s", key, exc
            )
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        # The rules are read again for each request: no browser cache.
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        _ = self.wfile.write(data)

    def do_GET(self) -> None:
        from urllib.parse import urlparse as _urlparse

        if _urlparse(self.path).path.startswith("/covers/"):
            from core.cover_cards import card_path
            from core.game_covers import COVER_TYPES, cover_path, cached_cover_path

            name = _urlparse(self.path).path.removeprefix("/covers/")
            if name.startswith("cards/"):
                path = card_path(name.removeprefix("cards/"))
            elif name.startswith("cache/"):
                path = cached_cover_path(name.removeprefix("cache/"))
            else:
                path = cover_path(name)
            try:
                if path is None:
                    raise FileNotFoundError
                data = path.read_bytes()
            except OSError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", COVER_TYPES[path.suffix[1:]])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "private, max-age=31536000, immutable")
            self.end_headers()
            _ = self.wfile.write(data)
            return

        if _urlparse(self.path).path.startswith("/user-screenshots/"):
            self._serve_user_screenshot(
                _urlparse(self.path).path.removeprefix("/user-screenshots/")
            )
            return

        if _urlparse(self.path).path.startswith("/artwork/"):
            self._serve_artwork(_urlparse(self.path).path.removeprefix("/artwork/"))
            return

        if _urlparse(self.path).path.startswith("/lc-images/"):
            self._serve_lc_image(_urlparse(self.path).path.removeprefix("/lc-images/"))
            return

        if _urlparse(self.path).path == "/api/bridge":
            self._handle_bridge_upgrade()
            return

        allowed_origin = self._get_allowed_origin()
        if allowed_origin is None:
            self._reject_origin()
            return

        self._discard_request_body()
        from urllib.parse import urlparse, parse_qs

        sign_in = OAUTH_CALLBACKS.get(urlparse(self.path).path)
        if sign_in is not None:
            method, label = sign_in
            query = parse_qs(urlparse(self.path).query)
            callback_api = cast(ExtensionServer, self.server).sync_api
            result = (
                cast(
                    Callable[[str, str], dict[str, object]],
                    getattr(callback_api, method),
                )(query.get("code", [""])[0], query.get("state", [""])[0])
                if callback_api is not None
                else {"success": False}
            )
            self.send_response(200 if result.get("success") else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'")
            self.end_headers()
            message = (
                f"{label} connected. You can close this tab."
                if result.get("success")
                else f"{label} sign-in failed or expired. Return to wLib and connect again."
            )
            _ = self.wfile.write(
                f"<!doctype html><html lang='en'><meta charset='utf-8'><title>wLib {label}</title><p>{message}</p></html>".encode()
            )
        elif urlparse(self.path).path == "/api/check":
            from urllib.parse import urlparse, parse_qs

            query = parse_qs(urlparse(self.path).query)
            check_url = query.get("url", [""])[0]
            batch = query.get("batch") == ["1"]

            check_payload: dict[str, object] = {"exists": False}
            # An unpaired caller still gets 200 with the versions, so an old
            # extension can see the new version and reload itself, but it
            # learns nothing about the library.
            pairing = self._pairing_state(self.headers.get(EXTENSION_REQUEST_HEADER))
            if pairing != "paired":
                check_payload.update(PAIRING_ERRORS[pairing])
                check_url = ""
            if check_url and not self._wait_for_database():
                self.send_response(503)
                self._send_cors_headers(allowed_origin)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                not_ready = {
                    "exists": False,
                    "error": "Application is not ready",
                    "app_version": APP_VERSION,
                }
                _ = self.wfile.write(json.dumps(not_ready).encode())
                return
            if check_url:
                try:
                    if batch:
                        from core.database import find_game_by_lc_url

                        check_payload["matches"] = {
                            url: game["id"]
                            for url in dict.fromkeys(query.get("url", [])[:250])
                            if (game := find_game_by_lc_url(url)) is not None
                        }
                    else:
                        check_payload = self._build_check_payload(
                            check_url, query.get("id", [])
                        )
                except Exception as e:
                    print(f"[wLib] Database error during extension check: {e}")
                    check_payload = {"exists": False}
                    if batch:
                        # Without `matches` the badges would read "not in the
                        # library"; an error makes the page keep them and retry.
                        check_payload.update(
                            error="wLib could not check the library. Try again.",
                            error_code="lookup_failed",
                        )

            check_payload.update(self._versions())

            self.send_response(200)
            self._send_cors_headers(allowed_origin)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            _ = self.wfile.write(json.dumps(check_payload).encode())
        elif urlparse(self.path).path == "/api/running":
            if not self._runner_request():
                self._reject_origin()
                return
            ready = (
                api_ref is not None
                and window_ref is not None
                and self._wait_for_database()
            )
            self.send_response(200 if ready else 503)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            games = api_ref.get_running_games() if ready and api_ref is not None else []
            _ = self.wfile.write(
                json.dumps({"success": ready, "games": games}).encode()
            )
        elif urlparse(self.path).path == "/api/open":
            from urllib.parse import urlparse, parse_qs

            # Any web page can fire this GET without an Origin (e.g. <img src>);
            # require an allowed Origin or the header only the extension sends.
            if not allowed_origin and not self.headers.get(EXTENSION_REQUEST_HEADER):
                self._reject_origin()
                return

            query = parse_qs(urlparse(self.path).query)
            game_url = query.get("url", [""])[0]
            # A bare call only shows the window (a second wLib instance does
            # this); opening a game needs a paired extension.
            if (game_url or query.get("id")) and not self._require_pairing(
                allowed_origin
            ):
                return
            resolved_url = (
                lewdcorner.normalize_thread_url(game_url)
                or normalize_thread_url(game_url)
                or game_url
            )
            resolved_game_id: int | None = None

            success = True
            error_message = ""
            if window_ref and query.get("hidden"):
                # A start at login while wLib runs: it leaves the window alone.
                pass
            elif window_ref:
                try:
                    if game_url:
                        matching_game = (
                            self._find_matching_game(game_url, query.get("id", []))
                            if query.get("id")
                            else self._find_matching_game(game_url)
                        )
                        if matching_game:
                            candidate_id = matching_game.get("id")
                            resolved_game_id = (
                                candidate_id if isinstance(candidate_id, int) else None
                            )
                            resolved_f95_url = matching_game.get("f95_url")
                            if isinstance(resolved_f95_url, str) and resolved_f95_url:
                                resolved_url = resolved_f95_url

                    main_window.show_main_window(window_ref)
                    # Tell the frontend to open the edit modal for this game
                    if resolved_url:
                        open_detail: dict[str, object] = {"url": str(resolved_url)}
                        if resolved_game_id is not None:
                            open_detail["gameId"] = resolved_game_id
                        ui_events.post_event("wlib-extension-open", open_detail)
                except Exception as e:
                    print(f"[wLib] Failed to process extension open event: {e}")
                    success = False
                    error_message = str(e)
            else:
                success = False
                error_message = "Application window is not ready"

            self.send_response(200)
            self._send_cors_headers(allowed_origin)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            payload: dict[str, object] = {"success": success}
            if resolved_game_id is not None:
                payload["gameId"] = resolved_game_id
            if error_message:
                payload["error"] = error_message
            _ = self.wfile.write(json.dumps(payload).encode())
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self) -> None:
        allowed_origin = self._get_allowed_origin()
        if allowed_origin is None:
            self._reject_origin()
            return

        try:
            body_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            body_length = 0
        if body_length > MAX_EXTENSION_BODY_BYTES:
            # Reply first, then drop the body: closing with it unread would
            # reset the connection before the client reads the 413.
            self.close_connection = True
            self.send_response(413)
            self._send_cors_headers(allowed_origin)
            self.send_header("Content-Type", "application/json")
            self.send_header("Connection", "close")
            self.end_headers()
            _ = self.wfile.write(
                b'{"success": false, "error": "Request body is too large"}'
            )
            self.wfile.flush()
            self._discard_request_body()
            return

        if self.path == "/api/launch-check":
            if not self._runner_request():
                self._reject_origin()
                return
            check_status, check_result = 200, {"success": True}
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_EXTENSION_BODY_BYTES:
                    raise ValueError("Invalid Content-Length")
                raw_check = cast(object, json.loads(self.rfile.read(length)))
                if not isinstance(raw_check, dict):
                    raise ValueError("Invalid launch check")
                check = cast(dict[str, object], raw_check)
                launch_id = check.get("gameId")
                if (
                    not isinstance(launch_id, int)
                    or isinstance(launch_id, bool)
                    or launch_id <= 0
                ):
                    raise ValueError("Invalid game ID")
                if api_ref is None:
                    # The server answers before Api() exists; the runner must
                    # not start a game the window has not checked.
                    check_status = 503
                    check_result = {
                        "success": False,
                        **error_fields(msg("game.message.wlib_still_starting")),
                    }
                else:
                    reason = api_ref.reserve_runner_launch(
                        launch_id,
                        str(check.get("prefix") or ""),
                        sandboxed=check.get("sandboxed") is True,
                        umu=check.get("umu") is True,
                        blocked=check.get("blocked") is True,
                        title=str(check.get("title") or ""),
                        launch_id=str(check.get("launchId") or ""),
                    )
                    if reason:
                        check_result = {"success": False, **error_fields(reason)}
            except (ValueError, TypeError, OSError):
                check_status, check_result = (
                    400,
                    {"success": False, "error": "Invalid launch check"},
                )
            self.send_response(check_status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            _ = self.wfile.write(json.dumps(check_result).encode())
            return
        if self.path in (
            "/api/wishlist",
            "/api/add",
            "/api/thread-links",
            "/api/page-marks",
        ) and not self._require_pairing(allowed_origin):
            return
        if self.path == "/api/runner-event":
            if not self._runner_request():
                self._reject_origin()
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_EXTENSION_BODY_BYTES:
                    raise ValueError("Invalid Content-Length")
                raw = cast(object, json.loads(self.rfile.read(length)))
                if not isinstance(raw, dict):
                    raise ValueError("Invalid runner event")
                payload = cast(dict[str, object], raw)
                if payload.get("state") not in ("started", "ended", "error", "warning"):
                    raise ValueError("Invalid runner event")
                if not window_ref:
                    raise ValueError("Application window is not ready")
                ended_id = payload.get("gameId")
                if (
                    payload.get("state") in ("ended", "error")
                    and api_ref is not None
                    and isinstance(ended_id, int)
                ):
                    api_ref.release_runner_launch(
                        ended_id, str(payload.get("launchId") or "")
                    )
                ui_events.post_event("wlib-refresh-library")
                if payload.get("state") == "error":
                    ui_events.post_event(
                        "wlib-launch-error",
                        {
                            "error": read_error(payload)
                            or msg("game.message.launch_failed")
                        },
                    )
                elif payload.get("state") == "warning":
                    # An After exit command or the automatic save backup of a
                    # runner launch failed.
                    warning: dict[str, object] = {
                        "gameId": ended_id if isinstance(ended_id, int) else None,
                        "error": read_error(payload),
                    }
                    if payload.get("saveBackup") is True:
                        ui_events.post_event(
                            "wlib-save-backup", {**warning, "success": False}
                        )
                    else:
                        ui_events.post_event("wlib-launch-command-warning", warning)
                runner_ok = True
                runner_status = 200
            except (ValueError, TypeError, OSError):
                runner_ok = False
                runner_status = 400
            except Exception:
                logging.getLogger(__name__).exception("Runner event failed")
                runner_ok = False
                runner_status = 500
            self.send_response(runner_status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            _ = self.wfile.write(json.dumps({"success": runner_ok}).encode())
        elif self.path == "/api/wishlist":
            status = 200
            wishlist_response: dict[str, object]
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= content_length <= MAX_EXTENSION_BODY_BYTES:
                    raise ValueError("Invalid Content-Length")
                raw_payload = cast(
                    object, json.loads(self.rfile.read(content_length).decode("utf-8"))
                )
                if not isinstance(raw_payload, dict):
                    raise ValueError("Request body must be a JSON object")
                # Preparing the payload resolves store links, which reads the
                # database; wait for startup init_db() so an early wishlist
                # gets the documented 503 instead of a raw SQLite error.
                if not self._wait_for_database() or api_ref is None:
                    status = 503
                    wishlist_response = {
                        "success": False,
                        "error": "Application is not ready",
                    }
                else:
                    body = cast(dict[str, object], raw_payload)
                    if body.get("action") == "attach_lc":
                        wishlist_response = self._attach_lc(body.get("url"))
                    else:
                        from core.sources.base import SourceValues
                        from core.sources.fields import AcquisitionPath
                        from core.sources.resolve import (
                            extract_f95_page_values,
                            extract_lc_page_values,
                            store_page_values_for_game,
                        )

                        raw_source_url = body.get("url")
                        raw_lc_id = lewdcorner.extract_thread_id(raw_source_url)
                        raw_f95_id = (
                            "" if raw_lc_id else extract_thread_id(raw_source_url)
                        )
                        raw_page_values: SourceValues = (
                            extract_lc_page_values(body)
                            if raw_lc_id
                            else extract_f95_page_values(body)
                            if raw_f95_id
                            else {}
                        )
                        payload = self._prepare_game_payload(body)
                        from core.database import (
                            find_game_by_lc_url as find_lc_game,
                        )

                        partner_game = (
                            find_lc_game(payload["lc_suggested"])
                            if payload.get("lc_suggested")
                            else None
                        )
                        # The page's catalog partner thread is already a
                        # library game: it is this game.
                        wishlist_response = (
                            {
                                "success": False,
                                "error": "Game is already in wLib",
                                "error_code": "duplicate_url",
                                "existing_game_id": partner_game["id"],
                            }
                            if partner_game
                            else api_ref.add_game(
                                title=str(payload.get("title") or ""),
                                exe_path="",
                                f95_url=str(payload.get("url") or ""),
                                version=str(payload.get("version") or ""),
                                cover_image=str(payload.get("coverImage") or ""),
                                tags=", ".join(
                                    str(item)
                                    for item in cast(list[object], payload["tags"])
                                )
                                if isinstance(payload.get("tags"), list)
                                else str(payload.get("tags") or ""),
                                rating=str(payload.get("rating") or ""),
                                developer=str(payload.get("developer") or ""),
                                engine=str(payload.get("engine") or ""),
                                links=payload.get("links"),
                                lc_url=str(payload.get("lc_url") or ""),
                                thread_completed=cast(
                                    bool | None, payload.get("thread_completed")
                                ),
                                screenshots=payload.get("screenshots"),
                                thread_onhold=cast(
                                    bool | None, payload.get("thread_onhold")
                                ),
                                thread_abandoned=cast(
                                    bool | None, payload.get("thread_abandoned")
                                ),
                                thread_states_seen_at=str(
                                    payload.get("thread_states_seen_at") or ""
                                ),
                                original_title=str(payload.get("original_title") or ""),
                                ownership=OWNERSHIP_WISHLIST,
                                match_links=cast(
                                    list[Mapping[str, str]],
                                    payload.get("suggested_links") or [],
                                ),
                            )
                        )
                        added_id = wishlist_response.get("id")
                        if (
                            wishlist_response.get("success")
                            and isinstance(added_id, int)
                            and raw_page_values
                        ):
                            if raw_lc_id:
                                _ = store_page_values_for_game(
                                    added_id,
                                    "lc",
                                    raw_lc_id,
                                    raw_page_values,
                                    path=AcquisitionPath.EXTENSION,
                                )
                                api_ref.source_resolver.enqueue([added_id])
                            elif raw_f95_id:
                                _ = store_page_values_for_game(
                                    added_id,
                                    "f95",
                                    raw_f95_id,
                                    raw_page_values,
                                    path=AcquisitionPath.EXTENSION,
                                )
                                api_ref.source_resolver.enqueue([added_id])
                    if wishlist_response.get("attached") is True and not (
                        body.get("action") == "attach_lc"
                        or wishlist_response.get("attached_lc")
                    ):
                        wishlist_response = {
                            **wishlist_response,
                            "success": False,
                            "error": "Game is already in wLib; F95 thread attached",
                            "error_code": "duplicate_url",
                        }
                    if wishlist_response.get("error_code") == "duplicate_url":
                        status = 409
                    elif not wishlist_response.get("success"):
                        status = 400
                    elif window_ref:
                        try:
                            ui_events.post_event("wlib-refresh-library")
                        except Exception as e:
                            print(
                                f"[wLib] Failed to refresh library after wishlist: {e}"
                            )
            except Exception as e:
                status = 400
                wishlist_response = {"success": False, "error": str(e)}

            self.send_response(status)
            self._send_cors_headers(allowed_origin)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            _ = self.wfile.write(json.dumps(wishlist_response).encode())
        elif self.path == "/api/add":
            status = 200
            response: dict[str, object] = {"success": True}
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= content_length <= MAX_EXTENSION_BODY_BYTES:
                    raise ValueError("Invalid Content-Length")
                post_data = self.rfile.read(content_length)
                payload = cast(object, json.loads(post_data.decode("utf-8")))

                # We have the payload. Send it to the Vue frontend via PyWebView javascript evaluation
                if window_ref and self._wait_for_database():
                    from core.database import find_game_by_lc_url

                    incoming_lc = lewdcorner.normalize_thread_url(
                        cast(dict[str, object], payload).get("url")
                        if isinstance(payload, dict)
                        else None
                    )
                    if incoming_lc and find_game_by_lc_url(incoming_lc):
                        status = 409
                        response = {
                            "success": False,
                            "error": "LewdCorner thread is already in wLib",
                            "error_code": "duplicate_url",
                        }
                    else:
                        self._open_add_dialog(
                            self._prepare_game_payload(cast(object, payload))
                        )
                else:
                    status = 503
                    response = {
                        "success": False,
                        "error": "Application window is not ready",
                    }
            except Exception as e:
                status = 400
                response = {"success": False, "error": str(e)}

            self.send_response(status)
            self._send_cors_headers(allowed_origin)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            _ = self.wfile.write(json.dumps(response).encode())
        elif self.path == "/api/page-marks":
            status, response = self._page_marks()
            self.send_response(status)
            self._send_cors_headers(allowed_origin)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            _ = self.wfile.write(json.dumps(response).encode())
        elif self.path == "/api/thread-links":
            status = 200
            response = {"success": True}
            try:
                from core.database import find_game_by_f95_url, replace_game_links
                from core.store_links import coerce_store_links

                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= MAX_EXTENSION_BODY_BYTES:
                    raise ValueError("Invalid Content-Length")
                raw = cast(object, json.loads(self.rfile.read(length).decode("utf-8")))
                if not isinstance(raw, dict):
                    raise ValueError("Request body must be a JSON object")
                body = cast(dict[str, object], raw)
                if not extract_thread_id(body.get("url")) or not isinstance(
                    body.get("links"), list
                ):
                    raise ValueError("A thread URL and links list are required")
                if not self._wait_for_database():
                    status = 503
                    response = {"success": False, "error": "Application is not ready"}
                elif (game := find_game_by_f95_url(body.get("url"))) is None:
                    status = 404
                    response = {"success": False, "error": "Game not found"}
                else:
                    replace_game_links(
                        int(str(game["id"])),
                        "f95_post",
                        coerce_store_links(body["links"]),
                    )
                    if api_ref is not None:
                        api_ref.source_resolver.enqueue([int(str(game["id"]))])
            except Exception as exc:
                status = 400
                response = {"success": False, "error": str(exc)}
            self.send_response(status)
            self._send_cors_headers(allowed_origin)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            _ = self.wfile.write(json.dumps(response).encode())
        else:
            self.send_response(404)
            self.end_headers()


# serve_forever() of the standard library looks every half second whether it
# must stop, which wakes an idle wLib twice a second.
STOP_CHECK_SECONDS = 3600.0


class ExtensionServer(ThreadingHTTPServer):
    # The port doubles as the single-instance lock. Windows SO_REUSEADDR would
    # let a second wLib bind it while the first is still listening.
    allow_reuse_address: bool = sys.platform != "win32"
    sync_api: Api | None = None
    # Set by main() while Api() has not run init_db() yet.
    database_ready: threading.Event | None = None

    @override
    def serve_forever(self, poll_interval: float = STOP_CHECK_SECONDS) -> None:
        super().serve_forever(poll_interval)

    @override
    def shutdown(self) -> None:
        """Stop serve_forever(), which looks for the request only when a
        connection comes or its long wait ends."""
        stopping = threading.Thread(target=super().shutdown, daemon=True)
        stopping.start()
        while stopping.is_alive():
            try:
                with socket.create_connection(
                    ("127.0.0.1", self.server_port), timeout=1
                ):
                    pass
            except OSError:
                pass
            stopping.join(0.05)


def bind_extension_server() -> ThreadingHTTPServer | None:
    try:
        return ExtensionServer(("127.0.0.1", 8183), ExtensionRequestHandler)
    except OSError as e:
        print(f"Failed to start extension HTTP server: {e}")
        return None

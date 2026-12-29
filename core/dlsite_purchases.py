# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the signed-in DLsite account's purchases (design D2).

`read_purchases()` calls `content/count`, `content/sales` and then
`content/works` with `WORKS_PER_CALL` worknos per call, one call at a time,
through `dlsite_account.request_json()`. Game work types become rows of the
device-local `dlsite_purchases` table; other works are only counted.
`PurchaseReader` runs one read at a time in a background thread and holds the
finished read for the preview and import (`dlsite_import.py`).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import cast

from core import dlsite_account
from core.dlsite_account import DlsiteError
from core.messages import msg

COUNT_URL = f"{dlsite_account.API_ROOT}/content/count"
SALES_URL = f"{dlsite_account.API_ROOT}/content/sales"
WORKS_URL = f"{dlsite_account.API_ROOT}/content/works"
WORKS_PER_CALL = 100
PREVIEW_TTL_SECONDS = 2 * 60 * 60

# DLsite work types that are games (Lutris's list, plus the type codes DLsite
# uses for action and quiz games).
GAME_WORK_TYPES = frozenset(
    {"ACN", "ACG", "ADV", "RPG", "STG", "SLN", "TBL", "PZL", "TYP", "ETC", "QIZ", "QZ"}
)

_log = logging.getLogger("wlib.dlsite")


class ReadCancelled(Exception):
    pass


@dataclass
class PurchaseRead:
    """A finished read: game rows by workno, and how many other works there are."""

    games: dict[str, dict[str, object]] = field(default_factory=dict)
    other_works: int = 0
    read_at: str = ""


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _localized(value: object, locale: str) -> str:
    if isinstance(value, dict):
        return _text(cast(dict[str, object], value).get(locale))
    return ""


def purchase_row(work: Mapping[str, object], read_at: str) -> dict[str, object]:
    """A `dlsite_purchases` row from one `content/works` item."""
    maker = work.get("maker")
    maker_fields = cast(dict[str, object], maker) if isinstance(maker, dict) else {}
    maker_names = maker_fields.get("name")
    files = work.get("work_files")
    file_fields = cast(dict[str, object], files) if isinstance(files, dict) else {}
    genre_ids = work.get("genre_ids")
    genres = (
        [
            item
            for item in cast(list[object], genre_ids)
            if isinstance(item, int) and not isinstance(item, bool)
        ]
        if isinstance(genre_ids, list)
        else []
    )
    count = work.get("content_count")
    return {
        "workno": _text(work.get("workno")).upper(),
        "site_id": _text(work.get("site_id")),
        "work_type": _text(work.get("work_type")).upper(),
        "age_category": _text(work.get("age_category")),
        "name_en": _localized(work.get("name"), "en_US"),
        "name_ja": _localized(work.get("name"), "ja_JP"),
        "maker_id": _text(maker_fields.get("id")),
        "maker_name": _localized(maker_names, "en_US")
        or _localized(maker_names, "ja_JP"),
        "image_url": _text(file_fields.get("main")),
        "genre_ids": json.dumps(genres),
        "content_count": count
        if isinstance(count, int) and not isinstance(count, bool) and count > 0
        else 0,
        "regist_date": _text(work.get("regist_date")),
        "sales_date": _text(work.get("sales_date")),
        "upgrade_date": _text(work.get("upgrade_date")),
        "read_at": read_at,
    }


def _worknos(sales: object) -> list[str]:
    """The worknos of a `content/sales` answer, in order, once each."""
    if not isinstance(sales, list):
        raise DlsiteError(dlsite_account.UNREACHABLE_MESSAGE, "network")
    seen: dict[str, None] = {}
    for item in cast(list[object], sales):
        if isinstance(item, dict):
            workno = _text(cast(dict[str, object], item).get("workno")).upper()
            if workno:
                seen[workno] = None
    return list(seen)


def read_purchases(
    *,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[Mapping[str, object]], None] = lambda _item: None,
    fetch: Callable[..., object] = dlsite_account.request_json,
    now: Callable[[], str] = lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
) -> PurchaseRead:
    """Read every purchase. Raises `DlsiteError` or `ReadCancelled`."""
    read_at = now()
    progress({"step": "count"})
    _ = fetch(COUNT_URL)
    if cancelled():
        raise ReadCancelled
    progress({"step": "sales"})
    worknos = _worknos(fetch(SALES_URL))
    result = PurchaseRead(read_at=read_at)
    for start in range(0, len(worknos), WORKS_PER_CALL):
        if cancelled():
            raise ReadCancelled
        chunk = worknos[start : start + WORKS_PER_CALL]
        progress({"step": "works", "done": start, "total": len(worknos)})
        answer = fetch(WORKS_URL, method="POST", payload=chunk)
        works = (
            cast(dict[str, object], answer).get("works")
            if isinstance(answer, dict)
            else None
        )
        if not isinstance(works, list):
            raise DlsiteError(dlsite_account.UNREACHABLE_MESSAGE, "network")
        for work in cast(list[object], works):
            if not isinstance(work, dict):
                continue
            row = purchase_row(cast(dict[str, object], work), read_at)
            if not row["workno"]:
                continue
            if row["work_type"] in GAME_WORK_TYPES:
                result.games[str(row["workno"])] = row
            else:
                result.other_works += 1
    progress({"step": "works", "done": len(worknos), "total": len(worknos)})
    return result


def _error(code: str, message: str) -> dict[str, object]:
    return {"success": False, "error": message, "error_code": code}


class PurchaseReader:
    """One purchase read at a time, in a background thread.

    A finished read replaces the cached purchases, then calls `on_stored`
    (values and preview); the read is held in memory for two hours, or until
    a new read starts or sign-out resets it, so Import applies exactly what
    the user saw. A cancelled or failed read leaves the cache as it was.
    """

    def __init__(
        self,
        read: Callable[..., PurchaseRead] = read_purchases,
        store: Callable[[Sequence[Mapping[str, object]]], None] | None = None,
        on_stored: Callable[[PurchaseRead], dict[str, object]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read: Callable[..., PurchaseRead] = read
        self._store: Callable[[Sequence[Mapping[str, object]]], None] | None = store
        self._on_stored: Callable[[PurchaseRead], dict[str, object]] | None = on_stored
        self._clock: Callable[[], float] = clock
        self._lock: threading.Lock = threading.Lock()
        self._cancel: threading.Event = threading.Event()
        self._read_id: str = ""
        self._state: str = "idle"
        self._progress: dict[str, object] = {}
        self._error: dict[str, object] | None = None
        self._result: PurchaseRead | None = None
        self._preview: dict[str, object] | None = None
        self._finished_at: float = 0.0

    def start(self, *, allow_network_once: bool = False) -> dict[str, object]:
        from core.source_choices import local_only, site_enabled

        if not site_enabled("dlsite"):
            return _error(
                "provider_disabled", msg("add.dlsite.dlsite_turned_off_in_settings")
            )
        if local_only() and not allow_network_once:
            return _error(
                "local_only", msg("common.message.local_only_enabled_on_device")
            )
        with self._lock:
            if self._state == "running":
                return _error(
                    "busy", msg("add.dlsite.wlib_already_reading_dlsite_purchases")
                )
            if not dlsite_account.load_session():
                return _error("not_connected", dlsite_account.NOT_CONNECTED_MESSAGE)
            self._read_id = uuid.uuid4().hex
            self._state = "running"
            self._progress = {}
            self._error = None
            self._result = None
            self._preview = None
            self._cancel.clear()
            read_id = self._read_id
            thread = threading.Thread(
                target=self._run,
                args=(read_id, allow_network_once),
                name="dlsite-purchase-read",
                daemon=True,
            )
            thread.start()
        return {"success": True, "read_id": read_id}

    def _on_progress(self, read_id: str, item: Mapping[str, object]) -> None:
        with self._lock:
            if self._read_id == read_id:
                self._progress = dict(item)

    def _run(self, read_id: str, allow_network_once: bool = False) -> None:
        from core.network_policy import (
            NetworkPolicyBlockedError,
            explicit_network_scope,
        )
        from core.source_choices import local_only, site_enabled

        try:

            def progress(item: Mapping[str, object]) -> None:
                self._on_progress(read_id, item)

            def _do_read() -> PurchaseRead:
                return self._read(
                    cancelled=lambda: (
                        self._cancel.is_set()
                        or not site_enabled("dlsite")
                        or (local_only() and not allow_network_once)
                    ),
                    progress=progress,
                )

            if allow_network_once:
                with explicit_network_scope(sites=("dlsite",)):
                    result = _do_read()
            else:
                result = _do_read()
            if self._cancel.is_set():
                raise ReadCancelled
            if not site_enabled("dlsite"):
                raise DlsiteError(
                    msg("add.dlsite.dlsite_turned_off_in_settings"), "provider_disabled"
                )
            if local_only() and not allow_network_once:
                raise DlsiteError(
                    msg("common.message.local_only_enabled_on_device"), "local_only"
                )
            if dlsite_account.load_session() is None:
                # Signed out during the read: sign-out keeps no purchase.
                raise DlsiteError(dlsite_account.NOT_CONNECTED_MESSAGE, "not_connected")
            store = self._store
            if store is None:
                from core import database

                store = database.replace_dlsite_purchases
            store(list(result.games.values()))
            preview = self._on_stored(result) if self._on_stored is not None else {}
        except NetworkPolicyBlockedError as exc:
            self._finish(read_id, "error", error=_error(exc.code, exc.message))
            return
        except ReadCancelled:
            self._finish(
                read_id,
                "cancelled",
                error=_error("cancelled", msg("add.dlsite.read_cancelled")),
            )
            return
        except DlsiteError as exc:
            self._finish(read_id, "error", error=_error(exc.code, str(exc)))
            return
        except Exception:
            _log.exception("DLsite purchase read failed")
            self._finish(
                read_id,
                "error",
                error=_error("read_failed", dlsite_account.UNREACHABLE_MESSAGE),
            )
            return
        self._finish(read_id, "done", result=result, preview=preview)

    def _finish(
        self,
        read_id: str,
        state: str,
        *,
        error: dict[str, object] | None = None,
        result: PurchaseRead | None = None,
        preview: dict[str, object] | None = None,
    ) -> None:
        with self._lock:
            if self._read_id != read_id:
                return
            self._state = state
            self._error = error
            self._result = result
            self._preview = preview
            self._finished_at = self._clock()

    def _expire_locked(self) -> None:
        if (
            self._state == "done"
            and self._clock() - self._finished_at > PREVIEW_TTL_SECONDS
        ):
            self._state = "expired"
            self._result = None
            self._preview = None

    def status(self) -> dict[str, object]:
        with self._lock:
            self._expire_locked()
            payload: dict[str, object] = {
                "success": True,
                "read_id": self._read_id,
                "state": self._state,
                "progress": dict(self._progress),
            }
            if self._state == "done" and self._preview is not None:
                payload["preview"] = self._preview
            if self._state in ("error", "cancelled") and self._error is not None:
                payload.update(self._error)
            if self._state == "expired":
                payload.update(
                    _error(
                        "expired",
                        msg("add.dlsite.preview_expired"),
                    )
                )
            return payload

    def reset(self) -> None:
        """Cancel any running read and forget the retained preview and import data."""
        with self._lock:
            self._cancel.set()
            self._read_id = uuid.uuid4().hex
            self._state = "idle"
            self._result = None
            self._preview = None
            self._progress = {}
            self._error = None
            self._finished_at = 0.0

    def cancel(self) -> dict[str, object]:
        with self._lock:
            if self._state != "running":
                return _error(
                    "not_running", msg("add.dlsite.wlib_not_reading_dlsite_purchases")
                )
            self._cancel.set()
        return {"success": True}

    def wait(self, timeout: float | None = None) -> None:
        """Tests: wait for the running read to finish."""
        deadline = None if timeout is None else self._clock() + timeout
        while True:
            with self._lock:
                if self._state != "running":
                    return
            if deadline is not None and self._clock() > deadline:
                return
            time.sleep(0.01)

    def held(self, read_id: str) -> PurchaseRead | dict[str, object]:
        """The finished read `read_id` for an import, or an error payload."""
        with self._lock:
            self._expire_locked()
            if not read_id or read_id != self._read_id:
                return _error(
                    "unknown_read", msg("add.dlsite.read_dlsite_purchases_again")
                )
            if self._state == "expired":
                return _error("expired", msg("add.dlsite.preview_expired"))
            if self._state != "done" or self._result is None:
                return _error(
                    "not_ready", msg("add.dlsite.dlsite_read_has_not_finished")
                )
            return self._result

    def set_preview(self, read_id: str, preview: dict[str, object]) -> None:
        """After an import, show the preview of what is left."""
        with self._lock:
            if self._read_id == read_id and self._state == "done":
                self._preview = preview

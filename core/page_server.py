# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep pywebview's local page server from holding the process open.

pywebview 6.2 serves the UI from `webview.http.ThreadedAdapter`: a
`ThreadingMixIn` + `wsgiref` server whose request threads are not daemon
threads and whose connections have no timeout. One idle connection to the
page server then keeps Python in `threading._shutdown()` after the window
closed, with the WebView profile still locked. wLib puts its own adapter in
that module slot before `webview.start()`; `BottleServer.start_server()`
reads the name when it runs.
"""

from __future__ import annotations

import sys
from socketserver import ThreadingMixIn
from types import ModuleType
from typing import ClassVar, cast, final, override
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server
from wsgiref.types import WSGIApplication

# An idle connection closes after this many seconds. A page load sends its
# request line at once, so only preconnects and stalled clients reach it.
REQUEST_TIMEOUT = 30.0
# serve_forever() waits this long for a request before it looks whether to
# stop. Nothing stops this server, it ends with the process, so the default of
# half a second only wakes an idle wLib twice a second.
STOP_CHECK_SECONDS = 3600.0
_ADAPTER_MARKER = "_wlib_page_server_adapter"


@final
class PageServer(ThreadingMixIn, WSGIServer):
    """Request threads never block interpreter exit."""

    daemon_threads = True
    block_on_close = False
    # On Windows SO_REUSEADDR lets a second socket bind a port that another
    # one listens on, so a stuck old wLib and a new one would share it.
    allow_reuse_address = sys.platform != "win32"


class PageRequestHandler(WSGIRequestHandler):
    timeout: ClassVar[float | None] = REQUEST_TIMEOUT
    close_connection: bool

    @override
    def handle(self) -> None:
        try:
            super().handle()
        except TimeoutError:
            # wsgiref does not catch its own read timeout; without this every
            # idle connection would print a traceback to the app log.
            self.close_connection = True


@final
class QuietPageRequestHandler(PageRequestHandler):
    @override
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        pass


def _make_adapter(base: type) -> type:
    def run(self: object, handler: WSGIApplication) -> None:
        # pywebview's own run() only passes a quiet handler class in options.
        quiet = bool(getattr(self, "quiet", False))
        server = make_server(
            cast(str, getattr(self, "host")),
            cast(int, getattr(self, "port")),
            handler,
            server_class=PageServer,
            handler_class=QuietPageRequestHandler if quiet else PageRequestHandler,
        )
        server.serve_forever(poll_interval=STOP_CHECK_SECONDS)

    return type(
        "WlibThreadedAdapter",
        (base,),
        {"run": run, _ADAPTER_MARKER: True, "__module__": __name__},
    )


def install_page_server_adapter(http_module: ModuleType | None) -> bool:
    """Replace `webview.http.ThreadedAdapter`; True when wLib's adapter is in place.

    A missing patch point logs one line; the exit watchdog still bounds the exit.
    """
    base = getattr(http_module, "ThreadedAdapter", None) if http_module else None
    if not isinstance(base, type):
        print(
            "[wLib] pywebview has no ThreadedAdapter; the page server keeps its own threads."
        )
        return False
    if getattr(base, _ADAPTER_MARKER, False):
        return True
    setattr(http_module, "ThreadedAdapter", _make_adapter(base))
    return True

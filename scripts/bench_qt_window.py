#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Open the built UI in a plain Qt WebEngine window, for the frontend benchmark.

The window is the browser engine of the real app without wLib behind it, so the
page uses its mock data. See "Library scale benchmarks" in docs/build.md.
"""

from __future__ import annotations

import os
import re
import sys


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:4173/#/"
    _ = os.environ.setdefault("QTWEBENGINE_REMOTE_DEBUGGING", "9444")

    from PyQt6.QtCore import QUrl
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    view = QWebEngineView()
    page = view.page()
    profile = page.profile() if page is not None else None
    if profile is None:
        return 1
    # With "QtWebEngine" in its name the page waits for the Python side of wLib.
    profile.setHttpUserAgent(re.sub(r"QtWebEngine/\S+ ", "", profile.httpUserAgent()))
    view.resize(1600, 1000)
    view.load(QUrl(url))
    view.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

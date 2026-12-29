# SPDX-License-Identifier: GPL-3.0-or-later
"""The language of the page, and "Try a translation file" (core/i18n.py).

The setting `language` itself is saved like the others, in
`save_settings()` (core/api_mixins/settings.py).
"""

from __future__ import annotations

import os

from core import i18n, ui_events
from core.api_mixins.base import ApiBase
from core.bridge_exposure import python_only
from core.host_platform import is_linux
from core.i18n import file_type
from core.messages import msg
from core.page_unload import page_state

_HIDDEN = msg("settings.message.languages_not_shown")


class LanguageMixin(ApiBase):
    @python_only
    def start_language(self) -> None:
        """Read the language settings. `main.py` calls it once, before the
        window and the tray have text."""
        from core.database import get_setting

        try:
            saved = [
                get_setting(key)
                for key in (i18n.LANGUAGE_SETTING, i18n.TRANSLATION_FILE_SETTING)
            ]
        except Exception as exc:
            print(f"[wLib] Could not read the language: {type(exc).__name__}: {exc}")
            saved = ["", ""]
        i18n.start(*saved)

    def load_page_again(self, state: object = None) -> dict[str, object]:
        """Load the page in the language in use. The page asks for this when
        nothing in it would be lost; `state` is what the next one continues
        with (core/page_unload.py). Work of the backend goes on."""
        self._background.page.load_again(page_state(state))
        if not ui_events.load_page(i18n.page_query()):
            self._background.page.stays()
            return {
                "success": False,
                "error": msg("settings.message.page_cannot_load_again_now"),
            }
        return {"success": True}

    # --- Try a translation file -------------------------------------------

    def get_translation_file(self) -> dict[str, object]:
        """The tried file, for its row in Settings."""
        return {"success": True, "file": self._translation_file()}

    def get_translation_texts(self) -> dict[str, object]:
        """The texts of the language in use, for a page that starts with
        `langFile` in its address."""
        return {"success": True, "texts": dict(i18n.page_texts())}

    def choose_translation_file(self) -> dict[str, object]:
        """Ask for a file and use it. One that cannot be used changes nothing."""
        if not i18n.languages_shown():
            return {"success": False, "error": _HIDDEN}
        tried = i18n.tried_file()
        directory = os.path.dirname(tried.path) if tried is not None else ""
        file_types = (
            file_type("common.file_type.language_files", "*.json"),
            file_type("common.file_type.all_files", "*.*"),
        )
        browse = self._browse_linux_dialog if is_linux() else self._browse_qt_dialog
        path = browse("file", directory=directory, file_types=file_types)
        if not path:
            return {"success": False, "cancelled": True}
        return self._use_translation_file(path)

    def _use_translation_file(self, path: str) -> dict[str, object]:
        found = i18n.read_file(path)
        if found.checked is None:
            return self._translation_failure(found)
        self._save_translation_file(path)
        i18n.use_file(found)
        return self._translation_changed()

    def load_translation_file_again(self) -> dict[str, object]:
        """Read the tried file again. When it cannot be used any more, the
        texts that were read before stay."""
        found = i18n.load_again()
        if found is None:
            return {
                "success": False,
                "error": msg("settings.message.no_translation_file_in_use"),
            }
        if found.error:
            return self._translation_failure(found)
        return self._translation_changed()

    def stop_translation_file(self) -> dict[str, object]:
        self._save_translation_file("")
        i18n.stop_trying()
        return self._translation_changed()

    @staticmethod
    def _save_translation_file(path: str) -> None:
        from core.database import update_setting

        update_setting(i18n.TRANSLATION_FILE_SETTING, path)

    def _translation_changed(self) -> dict[str, object]:
        self._background.language_changed()
        return {
            "success": True,
            "file": self._translation_file(),
            "page_language": i18n.page_language(),
        }

    def _translation_failure(self, found: i18n.TriedFile) -> dict[str, object]:
        error = found.error
        if found.error_line:
            error = msg("settings.message.line", line=found.error_line, reason=error)
        return {
            "success": False,
            "error": error,
            "file": self._translation_file(),
        }

    @staticmethod
    def _translation_file() -> dict[str, object] | None:
        tried = i18n.tried_file()
        if tried is None:
            return None
        checked = tried.checked
        problems = checked.problems if checked is not None else ()
        return {
            "path": tried.path,
            "in_use": checked is not None,
            "error": tried.error,
            "error_line": tried.error_line,
            "language": checked.language if checked is not None else "",
            "translated": checked.translated if checked is not None else 0,
            "total": checked.needed if checked is not None else 0,
            "problem_count": len(problems),
            "problems": [
                {
                    "line": problem.line,
                    "name": problem.name,
                    "message": problem.message,
                }
                for problem in problems[: i18n.MAX_LISTED_PROBLEMS]
            ],
        }

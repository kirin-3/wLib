# SPDX-License-Identifier: GPL-3.0-or-later
"""Find texts of Python that lost their name on the way to the page.

    WLIB_TEXT_AUDIT=/tmp/audit.txt pytest

Reading code cannot see everything: `strip()`, a slice or a `+` far away from an
answer turns a message into plain text, which shows in English in every
language. This writes down each answer of `Api`, each event and each
notification of the test run that has plain words in a field that the page
shows. What is left must be text of the system, a tool, a site or the user
(docs/localization.md, "Messages of Python").

One line for each place and text: where it left Python, the field, the text.
"""

from __future__ import annotations

import functools
import inspect
import re
from collections.abc import Callable, Generator
from contextlib import contextmanager

from core.messages import Message

FIELDS = (
    *("error", "message", "reason", "note", "warning", "label", "title", "detail"),
    *("current", "warnings", "errors", "notes", "reasons", "messages"),
)
WORDS = re.compile(r"[A-Za-z][a-z]+[,;:]? [A-Za-z]|^[A-Z][a-z]+[….!?]?$")


def is_shown_field(name: str) -> bool:
    return any(name == field or name.endswith(f"_{field}") for field in FIELDS)


def plain_texts(value: object, field: str = "") -> list[tuple[str, str]]:
    """The field and the text of each plain text with words in a payload."""
    if isinstance(value, Message):
        return []
    if isinstance(value, str):
        shown = is_shown_field(field) and WORDS.search(value)
        return [(field, value)] if shown else []
    if isinstance(value, dict):
        return [
            found
            for key, item in value.items()
            for found in plain_texts(item, key if isinstance(key, str) else field)
        ]
    if isinstance(value, (list, tuple)):
        return [found for item in value for found in plain_texts(item, field)]
    return []


@contextmanager
def recording(path: str) -> Generator[None]:
    from core import desktop_notify, ui_events
    from core.api import Api

    seen: set[str] = set()

    def note(place: str, value: object, field: str = "") -> None:
        for name, text in plain_texts(value, field):
            seen.add(f"{place}\t{name}\t{' '.join(text.split())}")

    def watched(place: str, method: Callable[..., object]) -> Callable[..., object]:
        @functools.wraps(method)
        def call(*args: object, **kwargs: object) -> object:
            answer = method(*args, **kwargs)
            note(place, answer)
            return answer

        # PyWebView reads the arguments, and does not look through a wrapper.
        setattr(call, "__signature__", inspect.signature(method))  # noqa: B010
        return call

    old: list[tuple[object, str, object]] = []

    def replace(owner: object, name: str, new: object) -> None:
        old.append((owner, name, vars(owner)[name]))
        setattr(owner, name, new)

    for owner in Api.__mro__[:-1]:
        for name, method in list(vars(owner).items()):
            if not name.startswith("_") and type(method).__name__ == "function":
                replace(owner, name, watched(name, method))

    script, send = ui_events.event_script, desktop_notify.send_notification

    def event_script(name: str, detail: object = None) -> str:
        note(f"event {name}", detail)
        return script(name, detail)

    def send_notification(title: str, body: str, route: str = "/updates") -> None:
        note("notification", {"title": title, "message": body})
        send(title, body, route)

    replace(ui_events, "event_script", event_script)
    replace(desktop_notify, "send_notification", send_notification)
    try:
        yield
    finally:
        for owner, name, value in reversed(old):
            setattr(owner, name, value)
        with open(path, "w", encoding="utf-8") as file:
            _ = file.writelines(f"{line}\n" for line in sorted(seen))

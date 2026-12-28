# SPDX-License-Identifier: GPL-3.0-or-later
"""Python has no text of its own: what a user can read is in `locales/en.json`
(docs/localization.md, "Text in code").

The page has the same test in ui/src/i18n/movedFiles.test.ts.
"""

import ast
import json
import re
from pathlib import Path

import pytest

from core.translation_files import split_form

ROOT = Path(__file__).resolve().parents[1]
ENGLISH = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))

# Files whose text is not moved yet, by group of the change.
WAITING: dict[str, tuple[str, ...]] = {
    "shared code": (
        "core/api_mixins/base.py",
        "core/api_mixins/closing.py",
        "core/api_mixins/data_folder.py",
        "core/api_mixins/extension.py",
        "core/api_mixins/language.py",
        "core/api_mixins/login.py",
        "core/api_mixins/native_drop.py",
        "core/api_mixins/onboarding.py",
        "core/api_mixins/schedule.py",
        "core/api_mixins/settings.py",
        "core/background.py",
        "core/background_schedule.py",
        "core/browsers.py",
        "core/controllers.py",
        "core/data_choice.py",
        "core/data_folder.py",
        "core/data_folder_check.py",
        "core/data_folder_move.py",
        "core/data_folder_start.py",
        "core/data_folder_ui.py",
        "core/database.py",
        "core/desktop_notify.py",
        "core/display_server.py",
        "core/dlsite_login.py",
        "core/download_notifications.py",
        "core/extension_bridge.py",
        "core/extension_pairing.py",
        "core/extension_ws.py",
        "core/folder_pattern.py",
        "core/host_platform.py",
        "core/keep_awake.py",
        "core/login_entry.py",
        "core/native_drop.py",
        "core/network_policy.py",
        "core/page_unload.py",
        "core/power.py",
        "core/web_player.py",
        "core/web_variables.py",
        "core/web_variables_pane.py",
        "main.py",
    ),
    "library and game window": (
        "core/added_files.py",
        "core/api_mixins/artwork.py",
        "core/api_mixins/field_preferences.py",
        "core/api_mixins/library.py",
        "core/api_mixins/sources.py",
        "core/api_mixins/stats.py",
        "core/api_mixins/tag_policy.py",
        "core/artwork.py",
        "core/cover_cards.py",
        "core/discover_languages.py",
        "core/gallery_choice.py",
        "core/game_attachments.py",
        "core/game_covers.py",
        "core/game_files.py",
        "core/game_match.py",
        "core/game_native_size.py",
        "core/game_scan.py",
        "core/image_validation.py",
        "core/manual_details.py",
        "core/metadata_locks.py",
        "core/metadata_preferences.py",
        "core/personal_bookmarks.py",
        "core/play_history.py",
        "core/series.py",
        "core/sources/legacy_state.py",
        "core/sources/resolve.py",
        "core/sources/state.py",
        "core/steam_store.py",
        "core/steam_sync.py",
        "core/user_screenshots.py",
        "core/vndb.py",
    ),
    "launching and runtimes": (
        "core/api_mixins/launch.py",
        "core/api_mixins/rpgm_runtime.py",
        "core/api_mixins/runtimes.py",
        "core/catalog_packages.py",
        "core/easyrpg.py",
        "core/game_launch.py",
        "core/game_run_lock.py",
        "core/game_sandbox.py",
        "core/gamescope.py",
        "core/install_prefixes.py",
        "core/launch_commands.py",
        "core/launcher.py",
        "core/locale_emulator.py",
        "core/nwjs_downloads.py",
        "core/nwjs_versions.py",
        "core/rpgmaker_runner.py",
        "core/runner_scripts.py",
        "core/steam_runner.py",
        "core/steam_script.py",
        "core/umu.py",
    ),
    "game tools": (
        "core/_save_io.py",
        "core/api_mixins/game_tools.py",
        "core/api_mixins/mods.py",
        "core/api_mixins/recipes.py",
        "core/api_mixins/saves.py",
        "core/api_mixins/web_media.py",
        "core/changelog.py",
        "core/game_mods.py",
        "core/game_mods_staging.py",
        "core/game_saves.py",
        "core/game_tools.py",
        "core/recipe_apply.py",
        "core/recipes.py",
        "core/renpy_tools.py",
        "core/rgss_saves.py",
        "core/rgss_tools.py",
        "core/rpgm_plugin_shelf.py",
        "core/rpgm_plugins.py",
        "core/rpgm_saves.py",
        "core/rpgm_tools.py",
        "core/save_backup_folder.py",
        "core/save_backup_move.py",
        "core/unity_decensor.py",
        "core/unity_decensor_scan.py",
        "core/unity_tools.py",
        "core/web_video.py",
    ),
    "updates and downloads": (
        "core/api_mixins/download_policy.py",
        "core/api_mixins/downloads.py",
        "core/api_mixins/tracking.py",
        "core/api_mixins/updates.py",
        "core/download_links.py",
        "core/download_policy.py",
        "core/download_ranking.py",
        "core/downloads/bencode.py",
        "core/downloads/failures.py",
        "core/downloads/hosts/buzzheavier.py",
        "core/downloads/hosts/dlsite.py",
        "core/downloads/hosts/mega.py",
        "core/downloads/hosts/pixeldrain.py",
        "core/downloads/hosts/rpdl.py",
        "core/downloads/manager.py",
        "core/downloads/network.py",
        "core/downloads/queue.py",
        "core/downloads/roots.py",
        "core/downloads/torrent_helper.py",
        "core/downloads/torrent_settings.py",
        "core/downloads/torrents.py",
        "core/downloads/transfer.py",
        "core/downloads/workers.py",
        "core/f95_lists.py",
        "core/lewdcorner.py",
        "core/lewdcorner_updates.py",
        "core/ryuugames.py",
        "core/scraper.py",
        "core/sources/base.py",
        "core/sources/checkers.py",
        "core/sources/f95_checks.py",
        "core/sources/registry.py",
        "core/tracking_policy.py",
        "core/update_downloads.py",
    ),
    "add, import and install": (
        "core/add_game_lookup.py",
        "core/api_mixins/dlsite.py",
        "core/api_mixins/match_review.py",
        "core/archive_install.py",
        "core/dlsite_account.py",
        "core/dlsite_purchases.py",
        "core/external_import.py",
        "core/game_lookup.py",
        "core/match_selection.py",
        "core/single_file.py",
        "core/unpack_memory.py",
    ),
    "catalog and Discover": (
        "core/api_mixins/discover.py",
        "core/api_mixins/discover_hidden.py",
        "core/api_mixins/discover_searches.py",
        "core/api_mixins/discover_seen.py",
        "core/api_mixins/discover_taste.py",
        "core/catalog.py",
        "core/catalog_discover.py",
        "core/discover_hidden.py",
        "core/discover_searches.py",
        "core/discover_taste.py",
    ),
    "storage, sync, backup and app updates": (
        "core/api_mixins/app_update.py",
        "core/api_mixins/storage.py",
        "core/api_mixins/sync.py",
        "core/app_update.py",
        "core/library_backup.py",
        "core/library_sync.py",
        "core/render_mode.py",
        "core/storage_cleanup.py",
        "core/storage_usage.py",
    ),
    "file formats": (
        "core/gamelist_hyperfile.py",
        "core/litedb.py",
        "core/lzstring.py",
        "core/ruby_marshal.py",
        "core/steam_shortcuts.py",
        "core/web_storage.py",
        "core/webp_anim.py",
    ),
}
# Files with English on purpose. Each one must have some, or it leaves the list.
OWN_TEXT = {
    "core/app_log.py": "the log",
    "core/catalog_format.py": "shared with the catalog builder, imports no app code",
    "core/diagnostics.py": "bug reports",
    "core/extension_server.py": "answers to the browser extension, which is English",
    "core/page_marks.py": "answers to the browser extension, which is English",
    "core/translation_files.py": "the check runs without the rest of wLib",
}
# Names that no language translates, as in ui/src/i18n/pageText.ts. A longer one
# stands before the one it begins with.
NAMES = re.compile(
    r"\b(wLib|F95Zone|F95Checker|LewdCorner|DLsite|VNDB|Ryuugames|Anime-Sharing"
    r"|Steam Linux Runtime|Steam|itch\.io|Patreon|SubscribeStar|Gumroad|Ko-fi"
    r"|RPG Maker|Ren'Py|Unity|Unreal Engine|Godot|Flash|Java|Tads|Tyrano|Twine"
    r"|EasyRPG|Windows|Linux|Wayland|Chromium|Firefox|GE-Proton|UMU-Proton|Proton"
    r"|Winecfg|Winetricks|Wine|Gamescope|Sandboxie|BepInEx|Playnite|XLibrary|Atlas"
    r"|Pixeldrain|Gofile|Buzzheavier|Mixdrop|Workupload|Catbox|Nopy|Racaty|Bowfile"
    r"|Dropbox|Google Drive|Google)\b"
)
# Read by name in core/i18n.py and by the tools, not with t().
READ_BY_NAME = {"language.code", "language.name"}

READERS = {
    "t": False,
    "t_count": True,
    "msg": False,
    "msg_count": True,
    "file_type": False,
}
NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9][a-z0-9_]*)+")

# Exceptions that only a mistake in the code raises.
FOR_DEVELOPERS = {
    *("AssertionError", "NotImplementedError", "SystemExit"),
    # Wrong arguments of the command line (core/web_player.py).
    "UsageError",
}
# Calls whose words no user reads: the log, SQL, the command line, and code that
# looks for something in a text.
LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
LOGGER = re.compile(r"(\w+\.)*_?(logger|logging|log)", re.IGNORECASE)
SILENT_FUNCTIONS = {"print", "getattr", "setattr", "hasattr", "cast", "TypeVar"}
SILENT_METHODS = {
    *("execute", "executemany", "executescript"),
    *("add_argument", "ArgumentParser"),
    *("compile", "search", "match", "fullmatch", "findall", "finditer", "sub"),
    *("split", "rsplit", "partition", "rpartition", "strip", "lstrip", "rstrip"),
    *("startswith", "endswith", "removeprefix", "removesuffix"),
    *("find", "rfind", "index", "count", "replace"),
}
# The first argument is a key.
KEYED_METHODS = {"get", "pop", "setdefault", "add_header", "get_header", "getheader"}
SQL = re.compile(
    r"\s*(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|PRAGMA|WITH|REPLACE|BEGIN"
    r"|COMMIT|ROLLBACK|ATTACH|DETACH|VACUUM|ANALYZE|FROM|WHERE|AND|OR|ORDER BY|JOIN"
    r"|LEFT JOIN|ON|VALUES|SET|LIMIT|CASE|WHEN|THEN|IS|NOT|IN"
    r"|TEXT|INTEGER|REAL|BLOB|BOOLEAN|EXISTS|CAST|COALESCE|OLD\.|NEW\.)(?![a-z])"
)
# Fields of an answer or an event that the page shows, also at the end of a
# longer name such as `blocked_reason`.
SHOWN_FIELDS = (
    *("error", "message", "reason", "note", "warning", "label", "title", "detail"),
    *("current", "warnings", "errors", "notes", "reasons", "messages"),
)


ONE_WORD = re.compile(r"\s*[A-Z][a-z']+(-[a-z]+)*[….!?:,]*\s*")
TWO_WORDS = re.compile(r"[A-Za-z][,;:]? [A-Za-z]")
WORD_AT_AN_EDGE = re.compile(r" [a-z]{2,}[….!?:,]*\s?|\s?[a-z]{2,}:? ")


def _is_text(value: str, beside_a_value: bool = False) -> bool:
    """Words that a user can read: two of them, or one that starts with a capital
    letter. Names, keys, paths and styles have neither. In an f-string also one
    word with a space to its value."""
    if not re.search(r"[A-Za-z]{2}", NAMES.sub("", value)):
        return False
    return bool(
        ONE_WORD.fullmatch(value)
        or TWO_WORDS.search(value)
        or (beside_a_value and WORD_AT_AN_EDGE.fullmatch(value))
    )


def _called(node: ast.Call) -> tuple[str, str]:
    """("", "print") for a function, ("logger", "debug") for a method."""
    if isinstance(node.func, ast.Name):
        return "", node.func.id
    if isinstance(node.func, ast.Attribute):
        return ast.unparse(node.func.value), node.func.attr
    return "", ""


def _silent_parts(node: ast.AST) -> list[ast.AST]:
    """The parts of a node whose words no user of the app reads."""
    match node:
        case ast.Expr(value=ast.Constant()):
            return [node]
        case ast.Raise(exc=ast.Call(func=ast.Name(id=name))) if name in FOR_DEVELOPERS:
            return [node]
        case ast.Call():
            owner, name = _called(node)
            if not owner and name in SILENT_FUNCTIONS:
                return [node]
            if LOGGER.fullmatch(owner) and name in LOG_METHODS:
                return [node]
            if name in SILENT_METHODS:
                return [*node.args, *node.keywords]
            return list(node.args[:1]) if owner and name in KEYED_METHODS else []
        case ast.Compare() | ast.MatchValue() | ast.Assert():
            return [node]
        case ast.Dict():
            return [key for key in node.keys if key is not None]
        case ast.Subscript():
            return [node.slice]
        case ast.Assign(targets=[ast.Name(id="__all__" | "_fields_")]):
            return [node]
        case ast.AnnAssign() | ast.arg():
            return [node.annotation] if node.annotation else []
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return [node.returns] if node.returns else []
        case ast.JoinedStr():
            # SQL that is put together, known by how it begins.
            first = node.values[0] if node.values else None
            if isinstance(first, ast.Constant) and SQL.match(str(first.value)):
                return list(node.values)
            return []
        case ast.Constant(value=str() as value):
            return [node] if SQL.match(value) else []
        case _:
            return []


def _skipped(tree: ast.AST) -> set[ast.AST]:
    """All nodes inside the silent parts of a file."""
    return {
        inner
        for node in ast.walk(tree)
        for part in _silent_parts(node)
        for inner in ast.walk(part)
    }


def _ignored_lines(tree: ast.AST, source: str) -> set[int]:
    """Lines with `i18n-ignore: why`. On the first or the last line of a
    statement, or of one text, it is for all of it."""
    marked = {
        number
        for number, line in enumerate(source.splitlines(), 1)
        if "# i18n-ignore: " in line
    }
    whole = (
        *(ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return, ast.Expr, ast.Raise),
        *(ast.Constant, ast.JoinedStr, ast.BinOp),
    )
    ignored = set(marked)
    for node in ast.walk(tree):
        if isinstance(node, whole):
            end = node.end_lineno or node.lineno
            if node.lineno in marked or end in marked:
                ignored.update(range(node.lineno, end + 1))
    return ignored


def direct_texts(source: str) -> list[str]:
    tree = ast.parse(source)
    skipped, ignored = _skipped(tree), _ignored_lines(tree, source)
    beside = {
        part
        for node in ast.walk(tree)
        if isinstance(node, ast.JoinedStr) and len(node.values) > 1
        for part in node.values
    }
    return [
        f"line {node.lineno}: {node.value!r}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node not in skipped
        and node.lineno not in ignored
        and _is_text(node.value, node in beside)
    ]


def _is_shown_field(name: str) -> bool:
    return any(name == field or name.endswith(f"_{field}") for field in SHOWN_FIELDS)


def _shown_values(node: ast.AST) -> list[ast.expr]:
    """The values that a node gives to a field that the page shows, to an
    exception or to a notification."""
    match node:
        case ast.Raise(exc=ast.Call() as made):
            _, name = _called(made)
            return [] if name in FOR_DEVELOPERS else list(made.args)
        case ast.Dict():
            return [
                value
                for key, value in zip(node.keys, node.values, strict=True)
                if isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and _is_shown_field(key.value)
            ]
        case ast.Assign(
            targets=[ast.Subscript(slice=ast.Constant(value=str() as key))]
        ):
            return [node.value] if _is_shown_field(key) else []
        case ast.Assign(targets=[ast.Attribute(attr=key)]):
            return [node.value] if _is_shown_field(key) else []
        case ast.Call():
            _, name = _called(node)
            if name == "send_notification":
                return [*node.args, *(keyword.value for keyword in node.keywords)]
            return [
                keyword.value
                for keyword in node.keywords
                if keyword.arg and _is_shown_field(keyword.arg)
            ]
        case _:
            return []


def _is_glued(value: ast.expr) -> bool:
    match value:
        case ast.JoinedStr():
            return any(isinstance(part, ast.FormattedValue) for part in value.values)
        case ast.BinOp(op=ast.Add()):
            return any(
                isinstance(side, (ast.JoinedStr, ast.Constant)) or _is_glued(side)
                for side in (value.left, value.right)
            )
        case ast.Call(func=ast.Attribute(value=ast.Constant(), attr="join")):
            return True
        case ast.IfExp():
            return _is_glued(value.body) or _is_glued(value.orelse)
        case ast.BoolOp():
            return any(_is_glued(part) for part in value.values)
        case _:
            return False


def glued_messages(source: str) -> list[str]:
    """Texts that are put together where the page shows them, so a message in
    them would lose its name. `msg()` with values keeps it."""
    tree = ast.parse(source)
    ignored = _ignored_lines(tree, source)
    return [
        f"line {value.lineno}: {ast.unparse(value)}"
        for node in ast.walk(tree)
        for value in _shown_values(node)
        if value.lineno not in ignored and _is_glued(value)
    ]


def wrong_names(source: str, english: dict[str, str]) -> list[str]:
    """Calls of t() and t_count() for a text that English does not have. The
    name must stand in the call; a part of it may come from a variable."""
    counted = {split_form(name)[0] for name in english if split_form(name)[1]}
    plain = {name for name in english if not split_form(name)[1]}
    wrong = []
    tree = ast.parse(source)
    ignored = _ignored_lines(tree, source)
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in READERS
            and node.lineno not in ignored
        ):
            continue
        known = counted if READERS[node.func.id] else plain
        pattern = _name_pattern(node.args[0]) if node.args else None
        if pattern is None or not any(pattern.fullmatch(name) for name in known):
            wrong.append(f"line {node.lineno}: {ast.unparse(node)}")
    return wrong


def _name_pattern(name: ast.expr) -> re.Pattern[str] | None:
    if isinstance(name, ast.Constant) and isinstance(name.value, str):
        return re.compile(re.escape(name.value))
    if isinstance(name, ast.JoinedStr):
        parts = [
            re.escape(str(part.value)) if isinstance(part, ast.Constant) else r"\w+"
            for part in name.values
        ]
        return re.compile("".join(parts)) if parts and parts[0] != r"\w+" else None
    return None


def unused_texts(english: dict[str, str], sources: list[str]) -> list[str]:
    """English texts whose name no code has. In a template like `stats.${kind}`
    each name that starts the same way counts as used."""
    code = "\n".join(sources)
    used = set(match.group() for match in NAME.finditer(code))
    begins = tuple(set(re.findall(r"[\"'`]([a-z][a-z0-9_.]*\.)(?:\$\{|\{)", code)))
    return [
        name
        for name in english
        if name not in READ_BY_NAME
        and split_form(name)[0] not in used
        and name not in used
        and not (begins and name.startswith(begins))
    ]


def code_files() -> list[Path]:
    ui = ROOT / "ui" / "src"
    return [
        ROOT / "main.py",
        *(ROOT / "core").rglob("*.py"),
        *(
            path
            for ending in ("*.ts", "*.vue")
            for path in ui.rglob(ending)
            if ".test." not in path.name
        ),
    ]


# --- the real files -----------------------------------------------------------------


def python_files() -> dict[str, str]:
    """Each file of the app that has Python code, and its source."""
    paths = (ROOT / "main.py", *sorted((ROOT / "core").rglob("*.py")))
    return {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in paths
    }


def test_python_has_no_text_of_its_own():
    waiting = {name for names in WAITING.values() for name in names}
    found = {
        name: texts
        for name, source in python_files().items()
        if name not in OWN_TEXT
        and name not in waiting
        and (texts := [*direct_texts(source), *glued_messages(source)])
    }
    assert not found, (
        "These files have text that no language can translate. Put it into "
        + "locales/en.json and read it with msg() (docs/localization.md)."
    )


def test_the_lists_have_only_files_that_have_text():
    files = python_files()
    listed = [*OWN_TEXT, *(name for names in WAITING.values() for name in names)]
    assert len(listed) == len(set(listed))
    empty = [
        name
        for name in listed
        if name not in files
        or not (direct_texts(files[name]) or glued_messages(files[name]))
    ]
    assert not empty, "Take these files off the list."


def test_python_asks_only_for_texts_that_english_has():
    for name, source in python_files().items():
        # The readers themselves.
        if name != "core/messages.py":
            assert not wrong_names(source, ENGLISH), name


def test_english_has_no_text_that_no_code_uses():
    sources = [path.read_text(encoding="utf-8") for path in code_files()]
    assert unused_texts(ENGLISH, sources) == []


# --- the test itself ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ('items.append(TrayItem(OPEN, "Open wLib"))', True),
        ('text = f"{count} games are running"', True),
        ('JOBS = {"install": "Installing"}', True),
        ('label = "still waiting"', True),
        ('label = "wLib"', False),
        ('icon = "wlib-tray.png"', False),
        ('print(f"[wLib] Could not read the tray menu: {exc}")', False),
        ('raise RuntimeError("Create the icon first")', True),
        ('raise GameSavesError(f"{title} runs")', True),
        ('raise AssertionError("Create the icon first")', False),
        ('logger.warning("Could not read %s", path)', False),
        ('_LOGGER.info("Could not read " + path)', False),
        ('parser.add_argument("--all", help="Read all games")', False),
        ('conn.execute("SELECT id FROM games WHERE id = ?", (1,))', False),
        ('query = f"UPDATE games SET {column} = ? WHERE id = ?"', False),
        ('query = "Update the games first"', True),
        ('known = status == "Waiting For Update"', False),
        ('label = LABELS.get("Waiting For Update", "Not started")', True),
        ('label = LABELS["Waiting For Update"]', False),
        ('request.add_header("User-Agent", agent)', False),
        ('text = f"{count} games"', True),
        ('text = f"by {name}"', True),
        ('key = f"game-{name}"', False),
        ('site = "F95Zone"', False),
        ('text = "Sign in to F95Zone"', True),
        ('text = "Another wLib"', True),
        ('call(session, "PowerSetRequest")', False),
        ('text = msg("tray.open")', False),
        ('def run():\n    """Show the menu."""', False),
        ('line = " · ".join(parts)', False),
        ('name = "Some Tool"  # i18n-ignore: a name', False),
        ('text = t("tray.open")', False),
    ],
)
def test_text_in_the_code_is_found(line, found):
    assert bool(direct_texts(line)) is found


def test_a_mark_is_for_the_whole_statement():
    table = 'VALUES = (  # i18n-ignore: saved\n    "On Hold",\n    "Playing",\n)\n'
    assert not direct_texts(table)
    assert direct_texts(table + 'LABEL = "On Hold"\n') == ["line 5: 'On Hold'"]
    script = 'SCRIPT = """\nreturn the value\n"""  # i18n-ignore: a script\n'
    assert not direct_texts(script) and direct_texts(script.replace("  # i18n", " # "))
    call = 'show(\n    "On Hold",  # i18n-ignore: saved\n    "Two games",\n)\n'
    assert direct_texts(call) == ["line 3: 'Two games'"]


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ('answer = {"error": f"{name}: {exc}"}', True),
        ('answer = {"error": name + ": " + str(exc)}', True),
        ('answer = {"warnings": " ".join(warnings)}', True),
        ('answer = {"blocked_reason": f"{reason}."}', True),
        ('answer["message"] = f"{count}"', True),
        ('job.last_error = f"{name}: {exc}" if name else ""', True),
        ('show(title=name, reason=f"{exc}")', True),
        ('raise GameSavesError(f"{name}: {exc}")', True),
        ('send_notification(name, f"{name}: {reason}")', True),
        ('answer = {"error": str(exc) or f"{name}!"}', True),
        (
            'answer = {"error": msg("common.named_reason", name=name, reason=exc)}',
            False,
        ),
        ('answer = {"error": msg_join(warnings)}', False),
        ('answer = {"error": str(exc)}', False),
        ('answer = {"path": f"{folder}/{name}"}', False),
        ('print(f"{name}: {exc}")', False),
        ('raise AssertionError(f"{name}: {exc}")', False),
        ('answer = {"error": f"{a}: {b}"}  # i18n-ignore: names only', False),
    ],
)
def test_glued_messages_are_found(line, found):
    assert bool(glued_messages(line)) is found


@pytest.mark.parametrize(
    ("line", "wrong"),
    [
        ('t("tray.open")', False),
        ('t("tray.opne")', True),
        ('t("tray.status.downloads")', True),
        ('t_count("tray.status.downloads", 2)', False),
        ('t_count("tray.open", 2)', True),
        ('t(f"common.size.{unit}")', False),
        ('t(f"common.sizes.{unit}")', True),
        ('msg("tray.opne")', True),
        ('msg("tray.open")', False),
        ('msg_count("tray.status.downloads", 2)', False),
        ('msg_count("tray.open", 2)', True),
        ("t(name)", True),
    ],
)
def test_a_wrong_name_is_found(line, wrong):
    assert bool(wrong_names(line, ENGLISH)) is wrong


def test_an_unused_text_is_found():
    english = {"a.open": "x", "a.games_one": "x", "a.games_other": "x", "b.x": "x"}
    assert unused_texts(english, ['t("a.open")', "tCount('a.games', 2)"]) == ["b.x"]
    assert unused_texts(english, ["t(`b.${kind}`)", "a.games a.open"]) == []

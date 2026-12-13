# SPDX-License-Identifier: GPL-3.0-or-later
"""Install recipes: a shareable list of mod files and where they go.

A recipe names archive files (with size and SHA-256), the folder inside each
archive and the folder in the game it maps to, files the game must have, and
two launch options. It never names a program to run, a command, a URL to
download, a file to delete or a path outside the game folder (design
Decision 10). Recipes live in `<data dir>/recipes/<id>.json`, device-local:
never in backups, sync or diagnostics.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import cast

from core.host_platform import get_recipes_dir

RECIPE_KIND = "wlib-recipe"
RECIPE_FORMAT = 1
RECIPE_EXTENSION = ".wlib-recipe.json"
MAX_RECIPE_BYTES = 256 * 1024
MAX_REQUIRES = 200
MAX_PIECES = 20
MAX_NAME = 200
MAX_VERSION = 100
MAX_NOTES = 4000
MAX_PATH = 400
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_DRIVE = re.compile(r"^[A-Za-z]:")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class RecipeError(ValueError):
    """The recipe is not valid; the message is plain words for the UI."""


class RecipeExists(RecipeError):
    """A recipe with the same ID is already stored; replacing needs a confirm."""

    def __init__(self, recipe: Recipe, existing: Recipe) -> None:
        super().__init__(f'A recipe with this ID is already here: "{existing.name}".')
        self.recipe: Recipe = recipe
        self.existing: Recipe = existing


@dataclass
class RecipeFile:
    name: str
    size: int | None = None
    sha256: str = ""


@dataclass
class RecipePiece:
    name: str
    file: RecipeFile
    page: str = ""
    password: str = ""
    root: str = ""
    target: str = ""


@dataclass
class RequiredFile:
    path: str
    sha256: str = ""


@dataclass
class RecipeGame:
    title: str = ""
    sources: list[str] = field(default_factory=list)
    versions: list[str] = field(default_factory=list)


@dataclass
class RecipeLaunch:
    run_japanese_locale: bool | None = None
    launch_target: str = ""


@dataclass
class Recipe:
    id: str
    name: str
    pieces: list[RecipePiece]
    notes: str = ""
    game: RecipeGame = field(default_factory=RecipeGame)
    requires: list[RequiredFile] = field(default_factory=list)
    launch: RecipeLaunch = field(default_factory=RecipeLaunch)


def new_recipe_id() -> str:
    return str(uuid.uuid4())


def _mapping(value: object, what: str) -> dict[str, object]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise RecipeError(f"{what} is not valid.")
    return cast(dict[str, object], value)


def _text(value: object, what: str, *, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise RecipeError(f"{what} must be text.")
    text = value.strip()
    if required and not text:
        raise RecipeError(f"{what} is missing.")
    if len(text) > limit:
        raise RecipeError(f"{what} is too long.")
    return text


def _sha256(value: object, what: str) -> str:
    text = _text(value, what, limit=64).lower()
    if text and not _SHA256.match(text):
        raise RecipeError(f"{what} is not a SHA-256 hash.")
    return text


def clean_relative_path(value: object, what: str) -> str:
    """A relative path in the game folder with "/" separators; "" for the top.

    Refuses absolute paths, drive letters, ".." and control characters.
    """
    text = _text(value, what, limit=MAX_PATH).replace("\\", "/")
    if _CONTROL.search(text):
        raise RecipeError(f"{what} is not a valid path.")
    if text.startswith("/") or _DRIVE.match(text):
        raise RecipeError(f"{what} must be a path inside the game folder.")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise RecipeError(f"{what} must not leave the game folder.")
    return "/".join(parts)


def _page(value: object, what: str) -> str:
    text = _text(value, what, limit=2000)
    if text and not re.match(r"^https?://[^\s]+$", text, re.IGNORECASE):
        raise RecipeError(f"{what} must be an http or https link.")
    return text


def _string_list(value: object, what: str, *, limit: int, item_limit: int) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise RecipeError(f"{what} must be a list.")
    items = cast(list[object], value)
    if len(items) > limit:
        raise RecipeError(f"{what} has too many entries.")
    result: list[str] = []
    for item in items:
        text = _text(item, what, limit=item_limit)
        if text and text not in result:
            result.append(text)
    return result


def parse_recipe(raw: object) -> Recipe:
    """Check a recipe (bytes, text or parsed JSON) against every format 1 rule."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_RECIPE_BYTES:
            raise RecipeError("The recipe file is larger than 256 KB.")
        try:
            raw = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise RecipeError("The recipe file is not UTF-8 text.") from exc
    if isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_RECIPE_BYTES:
            raise RecipeError("The recipe file is larger than 256 KB.")
        try:
            raw = cast(object, json.loads(raw))
        except ValueError as exc:
            raise RecipeError("The recipe file is not valid JSON.") from exc
    data = _mapping(raw, "The recipe")
    if data.get("kind") != RECIPE_KIND:
        raise RecipeError("This file is not a wLib install recipe.")
    version = data.get("format")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise RecipeError("The recipe format is not valid.")
    if version > RECIPE_FORMAT:
        raise RecipeError("This recipe needs a newer wLib.")
    try:
        recipe_id = str(
            uuid.UUID(_text(data.get("id"), "The recipe ID", limit=64, required=True))
        )
    except ValueError as exc:
        if isinstance(exc, RecipeError):
            raise
        raise RecipeError("The recipe ID is not valid.") from exc

    game_data = _mapping(data.get("game"), "The game section")
    game = RecipeGame(
        title=_text(game_data.get("title"), "The game title", limit=MAX_NAME),
        sources=[
            source.lower()
            for source in _string_list(
                game_data.get("sources"), "The game sources", limit=50, item_limit=200
            )
            if re.match(r"^[a-z0-9_]+:[^\s]+$", source, re.IGNORECASE)
        ],
        versions=_string_list(
            game_data.get("versions"),
            "The game versions",
            limit=100,
            item_limit=MAX_VERSION,
        ),
    )

    requires_raw = data.get("requires")
    if requires_raw is not None and not isinstance(requires_raw, list):
        raise RecipeError("The required files must be a list.")
    requires_list = cast(list[object], requires_raw or [])
    if len(requires_list) > MAX_REQUIRES:
        raise RecipeError(f"The recipe requires more than {MAX_REQUIRES} files.")
    requires: list[RequiredFile] = []
    for item in requires_list:
        entry = _mapping(item, "A required file")
        path = clean_relative_path(entry.get("path"), "A required file path")
        if not path:
            raise RecipeError("A required file path is empty.")
        requires.append(
            RequiredFile(path, _sha256(entry.get("sha256"), "A required file hash"))
        )

    pieces_raw = data.get("pieces")
    if not isinstance(pieces_raw, list) or not pieces_raw:
        raise RecipeError("The recipe has no pieces.")
    pieces_list = cast(list[object], pieces_raw)
    if len(pieces_list) > MAX_PIECES:
        raise RecipeError(f"The recipe has more than {MAX_PIECES} pieces.")
    pieces: list[RecipePiece] = []
    for index, item in enumerate(pieces_list, start=1):
        entry = _mapping(item, f"Piece {index}")
        file_data = _mapping(entry.get("file"), f"The file of piece {index}")
        file_name = _text(
            file_data.get("name"),
            f"The file name of piece {index}",
            limit=MAX_NAME,
            required=True,
        )
        if "/" in file_name or "\\" in file_name or _CONTROL.search(file_name):
            raise RecipeError(
                f"The file name of piece {index} must be a name, not a path."
            )
        size = file_data.get("size")
        if size is not None and (
            not isinstance(size, int) or isinstance(size, bool) or size < 0
        ):
            raise RecipeError(f"The file size of piece {index} is not valid.")
        pieces.append(
            RecipePiece(
                name=_text(
                    entry.get("name"), f"The name of piece {index}", limit=MAX_NAME
                )
                or file_name,
                file=RecipeFile(
                    file_name,
                    size,
                    _sha256(file_data.get("sha256"), f"The file hash of piece {index}"),
                ),
                page=_page(entry.get("page"), f"The page of piece {index}"),
                password=_text(
                    entry.get("password"),
                    f"The password of piece {index}",
                    limit=MAX_NAME,
                ),
                root=clean_relative_path(
                    entry.get("root"), f"The archive folder of piece {index}"
                ),
                target=clean_relative_path(
                    entry.get("target"), f"The game folder of piece {index}"
                ),
            )
        )

    launch_data = _mapping(data.get("launch"), "The launch options")
    locale = launch_data.get("run_japanese_locale")
    launch = RecipeLaunch(
        run_japanese_locale=locale if isinstance(locale, bool) else None,
        launch_target=clean_relative_path(
            launch_data.get("launch_target"), "The launch target"
        ),
    )
    return Recipe(
        id=recipe_id,
        name=_text(data.get("name"), "The recipe name", limit=MAX_NAME, required=True),
        notes=_text(data.get("notes"), "The recipe notes", limit=MAX_NOTES),
        game=game,
        requires=requires,
        pieces=pieces,
        launch=launch,
    )


def recipe_to_json(recipe: Recipe) -> dict[str, object]:
    """The recipe as format 1 JSON, with only the keys this format knows."""
    launch: dict[str, object] = {}
    if recipe.launch.run_japanese_locale is not None:
        launch["run_japanese_locale"] = recipe.launch.run_japanese_locale
    if recipe.launch.launch_target:
        launch["launch_target"] = recipe.launch.launch_target

    def file_json(item: RecipeFile) -> dict[str, object]:
        result: dict[str, object] = {"name": item.name}
        if item.size is not None:
            result["size"] = item.size
        if item.sha256:
            result["sha256"] = item.sha256
        return result

    return {
        "kind": RECIPE_KIND,
        "format": RECIPE_FORMAT,
        "id": recipe.id,
        "name": recipe.name,
        "notes": recipe.notes,
        "game": {
            "title": recipe.game.title,
            "sources": list(recipe.game.sources),
            "versions": list(recipe.game.versions),
        },
        "requires": [
            {"path": item.path, **({"sha256": item.sha256} if item.sha256 else {})}
            for item in recipe.requires
        ],
        "pieces": [
            {
                "name": piece.name,
                "file": file_json(piece.file),
                "page": piece.page,
                "password": piece.password,
                "root": piece.root,
                "target": piece.target,
            }
            for piece in recipe.pieces
        ],
        "launch": launch,
    }


def _recipe_path(recipe_id: str) -> str:
    return os.path.join(get_recipes_dir(), f"{str(uuid.UUID(recipe_id))}.json")


def _write_atomic(path: str, payload: dict[str, object]) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".recipe-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            _ = handle.write("\n")
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def read_file_limited(path: str) -> bytes:
    """Read a recipe file, refusing more than 256 KB."""
    with open(path, "rb") as handle:
        data = handle.read(MAX_RECIPE_BYTES + 1)
    if len(data) > MAX_RECIPE_BYTES:
        raise RecipeError("The recipe file is larger than 256 KB.")
    return data


def get_recipe(recipe_id: str) -> Recipe | None:
    try:
        path = _recipe_path(recipe_id)
    except ValueError:
        return None
    try:
        return parse_recipe(read_file_limited(path))
    except (OSError, RecipeError):
        return None


def list_recipes() -> list[Recipe]:
    """Stored recipes by name; a damaged file is left out."""
    folder = get_recipes_dir()
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    recipes: list[Recipe] = []
    for name in names:
        if not name.endswith(".json") or name.startswith("."):
            continue
        try:
            recipe = parse_recipe(read_file_limited(os.path.join(folder, name)))
        except (OSError, RecipeError):
            continue
        if f"{recipe.id}.json" == name:
            recipes.append(recipe)
    return sorted(recipes, key=lambda recipe: (recipe.name.casefold(), recipe.id))


def save_recipe(recipe: Recipe, *, replace: bool = False) -> Recipe:
    """Store a validated, re-serialised copy; the same ID needs `replace`."""
    existing = get_recipe(recipe.id)
    if existing is not None and not replace:
        raise RecipeExists(recipe, existing)
    _write_atomic(_recipe_path(recipe.id), recipe_to_json(recipe))
    return recipe


def import_recipe_file(path: str, *, replace: bool = False) -> Recipe:
    try:
        data = read_file_limited(path)
    except OSError as exc:
        raise RecipeError(
            f"Could not read the recipe file: {exc.strerror or exc}"
        ) from exc
    return save_recipe(parse_recipe(data), replace=replace)


def delete_recipe(recipe_id: str) -> bool:
    """Remove the recipe file only; mods it added stay."""
    try:
        os.remove(_recipe_path(recipe_id))
    except (OSError, ValueError):
        return False
    return True


def export_file_name(recipe: Recipe) -> str:
    """`<name>.wlib-recipe.json` with characters no file system takes removed."""
    stem = (
        re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", recipe.name).strip().rstrip(".")
        or "recipe"
    )
    return f"{stem[:100]}{RECIPE_EXTENSION}"


# --- Checking a recipe against a game (design Decision 11, step 1 and 2) ---

_SEARCH_DEPTH = 3
_SEARCH_LIMIT = 20000


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def find_case_insensitive(root: str, rel: str) -> str | None:
    """The real path of `rel` under `root`, matching each part without case."""
    current = root
    for part in [p for p in rel.split("/") if p]:
        try:
            entries = os.listdir(current)
        except OSError:
            return None
        if part in entries:
            current = os.path.join(current, part)
            continue
        folded = part.casefold()
        match = next((entry for entry in entries if entry.casefold() == folded), None)
        if match is None:
            return None
        current = os.path.join(current, match)
    return current


def requirement_results(recipe: Recipe, game_root: str) -> list[dict[str, str]]:
    """Each required file: ok, missing or different (SHA-256)."""
    results: list[dict[str, str]] = []
    for item in recipe.requires:
        found = find_case_insensitive(game_root, item.path)
        if found is None or not os.path.isfile(found):
            status = "missing"
        elif item.sha256 and file_sha256(found) != item.sha256:
            status = "different"
        else:
            status = "ok"
        results.append({"path": item.path, "status": status})
    return results


def _candidates(search_dirs: Sequence[str], name: str) -> list[str]:
    """Files called `name` (any case) in the folders, a few levels down."""
    folded = name.casefold()
    found: list[str] = []
    seen = 0
    for base in search_dirs:
        if not base or not os.path.isdir(base):
            continue
        base_depth = base.rstrip(os.sep).count(os.sep)
        for current, dirs, files in os.walk(base):
            depth = current.rstrip(os.sep).count(os.sep) - base_depth
            if depth >= _SEARCH_DEPTH:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for file_name in files:
                seen += 1
                if file_name.casefold() == folded:
                    path = os.path.join(current, file_name)
                    if path not in found:
                        found.append(path)
            if seen > _SEARCH_LIMIT:
                return found
    return found


def picked_file_problem(
    piece: RecipePiece, path: str, *, size: int | None = None, sha256: str = ""
) -> str:
    """Why a file cannot be this piece (size or SHA-256 differs), or "".

    `size` and `sha256`, when the caller already read the file, save a read.
    """
    if size is None:
        try:
            size = os.path.getsize(path)
        except OSError:
            return "The file was not found."
    if piece.file.size is not None and size != piece.file.size:
        return f"The file size is {size} bytes; the recipe expects {piece.file.size} bytes."
    if piece.file.sha256:
        actual = sha256 or file_sha256(path)
        if actual != piece.file.sha256:
            return (
                "The file is not the one the recipe names (SHA-256 "
                + f"{actual} ≠ {piece.file.sha256})."
            )
    return ""


def find_piece_file(piece: RecipePiece, search_dirs: Sequence[str]) -> str:
    """The first file in the folders with the piece's name, size and hash, or ""."""
    for path in _candidates(search_dirs, piece.file.name):
        try:
            if piece.file.size is not None and os.path.getsize(path) != piece.file.size:
                continue
        except OSError:
            continue
        if not picked_file_problem(piece, path):
            return path
    return ""


def check_recipe_files(
    recipe: Recipe,
    *,
    game_root: str,
    identities: Sequence[str],
    version: str,
    search_dirs: Sequence[str],
) -> dict[str, object]:
    """Every check result of a recipe for one installed game.

    A source or version mismatch is a warning the user can accept; a missing
    or different required file blocks the apply.
    """
    keys = {key.casefold() for key in identities}
    source_match = not recipe.game.sources or any(
        source.casefold() in keys for source in recipe.game.sources
    )
    clean_version = version.strip()
    version_match = not recipe.game.versions or clean_version in recipe.game.versions
    warnings: list[str] = []
    if not source_match:
        warnings.append("This recipe was made for another game.")
    if not version_match:
        listed = ", ".join(recipe.game.versions)
        warnings.append(
            f"This recipe was made for version {listed}; the game is at {clean_version or 'an unknown version'}."
        )
    requires = requirement_results(recipe, game_root)
    pieces: list[dict[str, object]] = []
    for index, piece in enumerate(recipe.pieces):
        path = find_piece_file(piece, search_dirs)
        pieces.append(
            {
                "index": index,
                "name": piece.name,
                "file_name": piece.file.name,
                "size": piece.file.size,
                "sha256": piece.file.sha256,
                "page": piece.page,
                "target": piece.target,
                "path": path,
                "status": "found" if path else "missing",
            }
        )
    return {
        "source_match": source_match,
        "version_match": version_match,
        "warnings": warnings,
        "requires": requires,
        "blocked": any(item["status"] != "ok" for item in requires),
        "pieces": pieces,
    }

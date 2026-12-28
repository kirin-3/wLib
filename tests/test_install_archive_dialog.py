# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.downloads import manager as download_manager

UI = Path(__file__).resolve().parents[1] / "ui"
DIALOG = UI / "src/components/modals/InstallArchiveModal.vue"

CHECK_RELEASES = """
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { compileScript, parse } = require("@vue/compiler-sfc");
const ts = require("typescript");
const { createRenderer, h, nextTick, ref } = require("vue");
const { pageModule } = require("../tests/page_module.cjs");

const first = "/downloads/Game-1.zip";
const second = "/downloads/Game-2.zip";
const openArchives = new Set();
const api = {
  getSettings: async () => ({ library_folder: "/library" }),
  listLibraryFolders: async () => [{ path: "/library", available: true }],
  inspectArchive: async (path) => {
    openArchives.add(path);
    return { success: true, downloaded_by_wlib: true, title: "Game" };
  },
  releaseDownloadArchive: async (path) => {
    openArchives.delete(path);
    return { success: true };
  },
};

function load(source, imports = {}) {
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  new Function("require", "exports", outputText)(
    (name) => Object.hasOwn(imports, name) ? imports[name] : require(name),
    exports,
  );
  return exports;
}

const filename = process.argv[1];
const { descriptor } = parse(fs.readFileSync(filename, "utf8"), { filename });
const component = load(compileScript(descriptor, { id: "archive-dialog" }).content, {
  "../../services/api": { api },
  "../../i18n": pageModule("src/i18n/index.ts"),
  "../TText.vue": {},
  "../../utils/installArchive": pageModule("src/utils/installArchive.ts"),
  "../../utils/toast": {},
  "../../utils/updateTrial": { formatVersionTag: (value) => (value ? "v" + value : "") },
  "../../utils/gameMods": { updateModLines: () => [] },
  "../../utils/addedFiles": { addedFilesResultLines: () => [], updateModsToast: () => "" },
  "../../composables/useOpenGameMods": { useOpenGameMods: () => () => {} },
  "../../composables/useVersionDefault": { useVersionDefault: () => ({ makeVersionTargetDefault() {} }) },
  "../../utils/modalKeyboard": { useModalKeyboard() {} },
  "../../utils/libraryGames": {},
  "../../utils/gameParts": pageModule("src/utils/gameParts.ts"),
  "../AddedFilesSection.vue": {},
  "../PathStatus.vue": {},
}).default;
component.render = () => null;

const renderer = createRenderer({
  createComment: () => ({}),
  parentNode: () => null,
  nextSibling: () => null,
  insert() {},
  remove() {},
});
const isOpen = ref(false);
const dialog = ref();
const app = renderer.createApp({
  render: () => h(component, {
    ref: dialog,
    modelValue: isOpen.value,
    "onUpdate:modelValue": (value) => { isOpen.value = value; },
  }),
});

async function check() {
  app.mount({});
  isOpen.value = true;
  await nextTick();
  const form = dialog.value.$.setupState;
  form.archive = first;
  await form.inspect();
  assert.deepEqual([...openArchives], [first]);
  await form.inspect();
  assert.deepEqual([...openArchives], [first], "Re-inspection keeps the current archive open");

  if (process.argv[2] === "replacement") {
    form.archive = second;
    await form.inspect();
    assert.deepEqual([...openArchives], [second], "Replacement releases the original archive");
  } else {
    form.archive = "";
  }
  form.close();
  await nextTick();
  assert.deepEqual([...openArchives], [], "Closing releases the archive held by the dialog");
  app.unmount();
}

check().catch((error) => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize("scenario", ["replacement", "uncommitted-edit"])
def test_archive_dialog_releases_staged_download(scenario: str) -> None:
    node = shutil.which("node")
    if node is None or not (UI / "node_modules/@vue/compiler-sfc").is_dir():
        pytest.skip("Node and the frontend development dependencies are required")

    dialog = os.environ.get("WLIB_TEST_INSTALL_ARCHIVE_DIALOG", str(DIALOG))
    result = subprocess.run(
        [node, "--input-type=commonjs", "-e", CHECK_RELEASES, dialog, scenario],
        cwd=UI,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


CHECK_DOWNLOAD_VERSION = """
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { compileScript, parse } = require("@vue/compiler-sfc");
const ts = require("typescript");
const { createRenderer, h, nextTick, ref } = require("vue");
const { pageModule } = require("../tests/page_module.cjs");

const api = {
  getSettings: async () => ({ library_folder: "/library" }),
  listLibraryFolders: async () => [{ path: "/library", available: true }],
  inspectArchive: async () => ({ success: true, title: "Game", version: "2.0", library_folder: "/library" }),
  releaseDownloadArchive: async () => ({ success: true }),
  previewInstallDestination: async () => ({ destination: "/library/Game", engine_pending: false }),
};

function load(source, imports = {}) {
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  new Function("require", "exports", outputText)(
    (name) => Object.hasOwn(imports, name) ? imports[name] : require(name),
    exports,
  );
  return exports;
}

const filename = process.argv[1];
const { descriptor } = parse(fs.readFileSync(filename, "utf8"), { filename });
const component = load(compileScript(descriptor, { id: "archive-dialog" }).content, {
  "../../services/api": { api },
  "../../i18n": pageModule("src/i18n/index.ts"),
  "../TText.vue": {},
  "../../utils/installArchive": pageModule("src/utils/installArchive.ts"),
  "../../utils/toast": { notifyError() {} },
  "../../utils/updateTrial": { formatVersionTag: (value) => (value ? "v" + value : "") },
  "../../utils/gameMods": { updateModLines: () => [] },
  "../../utils/addedFiles": { addedFilesResultLines: () => [], updateModsToast: () => "" },
  "../../composables/useOpenGameMods": { useOpenGameMods: () => () => {} },
  "../../composables/useVersionDefault": { useVersionDefault: () => ({ makeVersionTargetDefault() {} }) },
  "../../utils/modalKeyboard": { useModalKeyboard() {} },
  "../../utils/gameParts": pageModule("src/utils/gameParts.ts"),
  "../../utils/libraryGames": { formatVersionTargetLabel: (value) => "v" + value, isInstalled: () => true, isWishlisted: () => false, defaultTargetLabel: () => "" },
  "../AddedFilesSection.vue": {},
  "../PathStatus.vue": {},
}).default;
component.render = () => null;

const renderer = createRenderer({
  createComment: () => ({}),
  parentNode: () => null,
  nextSibling: () => null,
  insert() {},
  remove() {},
});
// An update check found 3.0 after the 2.0 download was queued.
const game = { id: 7, title: "Game", developer: "Dev", engine: "Ren'Py", f95_url: "", version: "1.0", latest_version: "3.0", exe_path: "/g/game.sh" };
const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)); };

async function versionFor(downloadVersion) {
  const isOpen = ref(false);
  const dialog = ref();
  const app = renderer.createApp({
    render: () => h(component, {
      ref: dialog,
      modelValue: isOpen.value,
      "onUpdate:modelValue": (value) => { isOpen.value = value; },
      game,
      preselectedArchive: "/downloads/Game-2.0.zip",
      downloadVersion,
    }),
  });
  app.mount({});
  isOpen.value = true;
  await nextTick();
  await settle();
  const form = dialog.value.$.setupState;
  assert.equal(form.phase, "ready");
  const version = form.version;
  isOpen.value = false;
  await nextTick();
  app.unmount();
  return version;
}

async function check() {
  assert.equal(await versionFor("2.0"), "2.0", "A queued download installs under the version it fetched");
  assert.equal(await versionFor(undefined), "3.0", "A manual install keeps the latest version");
}

check().catch((error) => { console.error(error); process.exitCode = 1; });
"""


def test_archive_dialog_keeps_queued_download_version() -> None:
    node = shutil.which("node")
    if node is None or not (UI / "node_modules/@vue/compiler-sfc").is_dir():
        pytest.skip("Node and the frontend development dependencies are required")

    dialog = os.environ.get("WLIB_TEST_INSTALL_ARCHIVE_DIALOG", str(DIALOG))
    result = subprocess.run(
        [node, "--input-type=commonjs", "-e", CHECK_DOWNLOAD_VERSION, dialog],
        cwd=UI,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_release_typed_home_path_allows_deleting_staged_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("core.downloads.roots.default_root", lambda: tmp_path)
    manager = download_manager.DownloadManager()
    archive = tmp_path / "Game.zip"
    archive.touch()

    # Inspection expands the home directory before marking the archive open.
    manager.mark_open(str(archive))
    assert not manager.delete_archive(str(archive))
    manager.release("~/Game.zip")
    assert manager.delete_archive(str(archive))
    assert not archive.exists()


@pytest.fixture
def install_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Api, dict[str, object]]:
    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(Api, "_fetch_added_game_metadata", lambda *_args: None)
    library = tmp_path / "library"
    library.mkdir()
    database.update_setting("library_folder", str(library))
    for name in ("Inbox", "Backlog"):
        _ = database.create_collection(name)
    database.update_setting("new_game_collection", "Inbox")
    archive = tmp_path / "Game.zip"
    with zipfile.ZipFile(archive, "w") as game_zip:
        game_zip.writestr("Game.exe", b"game")
    return Api(), {"archive_path": str(archive), "title": "Game"}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({}, ["Inbox"]),
        ({"collections": []}, []),
        ({"collections": ["backlog"]}, ["Backlog"]),
    ],
)
def test_install_archive_gives_a_new_game_its_collections(
    install_api: tuple[Api, dict[str, object]],
    fields: dict[str, object],
    expected: list[str],
) -> None:
    api, options = install_api
    result = api.install_archive({**options, **fields})
    assert result["success"] is True, result
    assert database.get_all_games()[0]["collections"] == expected


@pytest.mark.parametrize(
    ("collections", "code"),
    [(["Backlog", "Gone"], "unknown_collection"), ("Backlog", "invalid_collections")],
)
def test_install_archive_refuses_wrong_collections_before_unpacking(
    install_api: tuple[Api, dict[str, object]], collections: object, code: str
) -> None:
    api, options = install_api
    result = api.install_archive({**options, "collections": collections})
    assert result["success"] is False
    assert result["error_code"] == code
    library = Path(database.get_setting("library_folder") or "")
    assert list(library.iterdir()) == []
    assert database.get_all_games() == []


def test_install_archive_keeps_the_collections_of_an_existing_game(
    install_api: tuple[Api, dict[str, object]],
) -> None:
    api, options = install_api
    game_id = database.add_game("Game", "", collections=["Inbox"])
    result = api.install_archive(
        {**options, "game_id": game_id, "collections": ["Backlog", "Gone"]}
    )
    assert result["success"] is True, result
    (game,) = database.get_all_games()
    assert game["id"] == game_id and game["collections"] == ["Inbox"]


# --- Single game files -------------------------------------------------------


def _inspected(api: Api, path: Path, **options: object) -> dict[str, object]:
    return api.inspect_archive(str(path), **options)  # pyright: ignore[reportArgumentType]


def test_inspect_a_single_game_file(
    install_api: tuple[Api, dict[str, object]], tmp_path: Path
) -> None:
    api, _options = install_api
    flash = tmp_path / "My_Game-1.2.swf"
    _ = flash.write_bytes(b"FWS")
    result = _inspected(api, flash)
    assert result["success"] is True, result
    assert (result["title"], result["version"]) == ("My Game", "1.2")
    assert result["source_kind"] == "file" and result["source_hints"] == []
    assert result["tool_error"] == "" and result["downloaded_by_wlib"] is False


def test_inspect_reports_hints_and_the_install_still_works(
    install_api: tuple[Api, dict[str, object]], tmp_path: Path
) -> None:
    api, _options = install_api
    folder = tmp_path / "unpacked"
    (folder / "Game_Data").mkdir(parents=True)
    program = folder / "Game.exe"
    _ = program.write_bytes(b"MZ")
    assert _inspected(api, program)["source_hints"] == ["needs_files"]
    result = api.install_archive(
        {"archive_path": str(program), "title": "Game", "source_kind": "file"}
    )
    assert result["success"] is True, result
    assert Path(str(result["exe_path"])).name == "Game.exe"


def test_inspect_an_archive_as_before(
    install_api: tuple[Api, dict[str, object]],
) -> None:
    api, options = install_api
    result = _inspected(api, Path(str(options["archive_path"])))
    assert result["source_kind"] == "archive" and result["source_hints"] == []


@pytest.mark.parametrize("name", ["Game.apk", "Game.sh", "notes.txt"])
def test_inspect_refuses_other_types(
    install_api: tuple[Api, dict[str, object]], tmp_path: Path, name: str
) -> None:
    api, _options = install_api
    path = tmp_path / name
    path.touch()
    result = _inspected(api, path)
    assert result["success"] is False and result["error_code"] == "file_type"
    for suffix in (".zip", ".7z", ".rar", ".exe", ".swf", ".jar", ".html"):
        assert suffix in str(result["error"])


def test_appimage_is_refused_on_windows(
    install_api: tuple[Api, dict[str, object]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, _options = install_api
    monkeypatch.setattr(
        "core.archive_formats._runs_appimages", lambda _platform=None: False
    )
    path = tmp_path / "Game-1.0.AppImage"
    path.touch()
    for result in (
        _inspected(api, path),
        api.install_archive({"archive_path": str(path), "title": "Game"}),
    ):
        assert result["success"] is False
        assert "only on Linux" in str(result["error"])
    other = tmp_path / "Game.apk"
    other.touch()
    assert ".AppImage" not in str(_inspected(api, other)["error"])


def test_only_a_staged_file_is_a_wlib_download(
    install_api: tuple[Api, dict[str, object]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, _options = install_api
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr("core.downloads.roots.known_roots", lambda: [staging])
    staged = staging / f"New_Game-1.5-{'0a' * 16}.exe"
    _ = staged.write_bytes(b"MZ")
    result = _inspected(api, staged)
    assert result["downloaded_by_wlib"] is True
    assert (result["title"], result["version"]) == ("New Game", "1.5")
    own = tmp_path / "Game.exe"
    _ = own.write_bytes(b"MZ")
    assert _inspected(api, own)["downloaded_by_wlib"] is False


@pytest.mark.parametrize("linux", [True, False])
def test_file_picker_lists_game_files_for_installs_only(
    install_api: tuple[Api, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
    linux: bool,
) -> None:
    api, _options = install_api
    monkeypatch.setattr(
        "core.archive_formats._runs_appimages", lambda _platform=None: linux
    )
    seen: list[str] = []

    def browse(_kind: str, *, directory: str, file_types: tuple[str, ...]) -> str:
        assert directory == "/start"
        seen.append(file_types[0])
        return ""

    monkeypatch.setattr(api, "_browse_linux_dialog", browse)
    monkeypatch.setattr(api, "_browse_qt_dialog", browse)
    _ = api.browse_archive_file("/start")
    _ = api.browse_archive_file("/start", True)
    assert "*.zip" in seen[0] and "*.exe" not in seen[0]
    assert "*.zip" in seen[1] and "*.exe" in seen[1] and "*.html" in seen[1]
    assert ("*.AppImage" in seen[1]) is linux


@pytest.mark.parametrize("existing", [False, True])
def test_install_site_tags(
    install_api: tuple[Api, dict[str, object]], existing: bool
) -> None:
    from tests.test_source_tags_catalog import _write_catalog

    api, options = install_api
    if existing:
        options["game_id"] = database.add_game("Game", "", tags="original")
        options["site_tags"] = "ignored"
    else:
        _write_catalog(Path(database.DB_PATH).parent / "catalog.db").close()
        options.update(
            site_tags=["netorare", "outdoor"],
            links=["https://www.dlsite.com/maniax/work/=/product_id/RJ02.html"],
        )
    result = api.install_archive({**options, "tags": "outdoor"})
    assert result["success"], result
    assert api.source_resolver.wait_idle()
    (game,) = database.get_all_games()
    assert game["tags"] == ("original" if existing else "outdoor")
    if not existing:
        assert game["tag_edits"]["removed"] == ["netorare"]


@pytest.mark.parametrize("existing", [False, True])
def test_install_keeps_cleared_fields_empty(
    install_api: tuple[Api, dict[str, object]], existing: bool
) -> None:
    from tests.test_source_tags_catalog import _write_catalog

    api, options = install_api
    _write_catalog(Path(database.DB_PATH).parent / "catalog.db").close()
    link = "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html"
    if existing:
        options["game_id"] = database.add_game("Game", "")
    cleared = {"tags": "netorare", "coverImage": "https://example.com/hidden.jpg"}
    result = api.install_archive(
        {**options, "links": [link], "cleared_fields": cleared}
    )
    assert result["success"], result
    assert api.source_resolver.wait_idle()
    (game,) = database.get_all_games()
    assert bool(game["tags_user_edited"]) is not existing
    assert bool(game["tags"]) is existing
    assert bool(game["cover_image_path"]) is existing

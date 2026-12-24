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
  "../../utils/installArchive": load(fs.readFileSync("src/utils/installArchive.ts", "utf8")),
  "../../utils/toast": {},
  "../../utils/updateTrial": { formatVersionTag: (value) => (value ? "v" + value : "") },
  "../../utils/gameMods": { updateModLines: () => [] },
  "../../utils/addedFiles": { addedFilesResultLines: () => [], updateModsToast: () => "" },
  "../../composables/useOpenGameMods": { useOpenGameMods: () => () => {} },
  "../../composables/useVersionDefault": { useVersionDefault: () => ({ makeVersionTargetDefault() {} }) },
  "../../utils/modalKeyboard": { useModalKeyboard() {} },
  "../../utils/libraryGames": {},
  "../../utils/gameParts": load(fs.readFileSync("src/utils/gameParts.ts", "utf8")),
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
  "../../utils/installArchive": load(fs.readFileSync("src/utils/installArchive.ts", "utf8")),
  "../../utils/toast": { notifyError() {} },
  "../../utils/updateTrial": { formatVersionTag: (value) => (value ? "v" + value : "") },
  "../../utils/gameMods": { updateModLines: () => [] },
  "../../utils/addedFiles": { addedFilesResultLines: () => [], updateModsToast: () => "" },
  "../../composables/useOpenGameMods": { useOpenGameMods: () => () => {} },
  "../../composables/useVersionDefault": { useVersionDefault: () => ({ makeVersionTargetDefault() {} }) },
  "../../utils/modalKeyboard": { useModalKeyboard() {} },
  "../../utils/gameParts": load(fs.readFileSync("src/utils/gameParts.ts", "utf8")),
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

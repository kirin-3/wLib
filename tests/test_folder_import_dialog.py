# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import subprocess
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "ui"
DIALOG = UI / "src/components/modals/ImportFolderModal.vue"

CHECK_PATH_EDIT = """
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { compileScript, parse } = require("@vue/compiler-sfc");
const ts = require("typescript");
const { createRenderer, h, ref } = require("vue");
const { pageModule } = require("../tests/page_module.cjs");

const first = "/games/A";
const second = "/games/B";
const game = (path) => ({ title: path, exe_path: `${path}/Game.exe`, folder: path, in_library: false });
let finishFirstScan;
const firstScan = new Promise((resolve) => { finishFirstScan = resolve; });
const imported = [];
const editing = process.argv[2] === "edit-while-importing";
const copied = [];
const scans = [];
const planRoots = [];
let finishImport;
const api = {
  scanGamesFolder: (path, pattern) => {
    scans.push([path, pattern]);
    return path === first ? firstScan : { success: true, games: [game(path)], root: `${path}/root` };
  },
  getSettings: async () => ({ library_folder_pattern: "{title}/{version}" }),
  matchGameNames: async () => ({ success: true, results: [] }),
  importGames: async (games) => {
    imported.push(...games.map(({ exe_path }) => exe_path));
    if (editing) await new Promise((resolve) => { finishImport = resolve; });
    return { added: games.length, errors: [], games: [] };
  },
  listLibraryFolders: async () => [{ path: "/library", is_default: true, available: true, free_bytes: null }],
  // "Keep in place" is the default: no copy is planned or started.
  planImportCopy: editing ? async (folders, _dest, root) => { planRoots.push(root); return { success: true, free_bytes: 9, folders: folders.map((folder) => ({ folder, problem: "", size_bytes: 1 })) }; } : assert.fail,
  startGameCopy: editing ? async (items, dest, root) => { copied.push([items, dest, root]); return { success: true, queued: [1] }; } : assert.fail,
};

const filename = process.argv[1];
const { descriptor } = parse(fs.readFileSync(filename, "utf8"), { filename });
const { outputText } = ts.transpileModule(compileScript(descriptor, { id: "folder-import" }).content, {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
});
const imports = {
  "../../services/api": { api },
  "../../i18n": pageModule("src/i18n/index.ts"),
  "../TText.vue": {},
  "../../utils/gameMatch": {
    buildImportRowMatchState: () => ({ kind: "none", chosen: null, candidates: [], conflict: null, removed: false }),
    chunkArray: (items) => (items.length ? [items] : []),
    candidateIdentities: () => [],
    formatCandidateLabel: () => "",
    formatMatchReasons: () => "",
    toggleImportRowIdentity: (s) => s,
    removeImportRowMatch: (s) => s,
    selectImportRowCandidate: (s) => s,
    sharedMatchRows: () => new Set(),
    toImportGameInputs: (games) => games,
  },
  "../../utils/importCopy": {
    COPY_PLAN_BATCH: 20,
    copyItems: editing ? (_added, games) => games.map(({ folder }) => folder) : assert.fail,
    copyRowNote: () => "",
    copySpaceProblem: editing ? () => "" : assert.fail,
    copySpaceText: () => "",
    copySummary: () => ({ count: 0, blocked: 0, needed: 0, counting: false }),
    importedText: () => "",
    preselectCopyFolder: () => "/library",
    selectedAfterScan: (games) => games.map(({ exe_path }) => exe_path),
  },
  "../../utils/folderPattern": {
    DEFAULT_FOLDER_PATTERN: "{creator}/{title}/{version}",
    importPatternError: (pattern) => pattern.includes("{title}") ? "" : "The pattern needs {title}.",
    importPatternExample: () => "",
  },
  "../../utils/importPattern": {
    matchNameInput: ({ title }) => ({ name: title, folder: "" }),
    patternCountText: () => "",
    patternRowNote: () => "",
  },
  "../../utils/gameFiles": { formatBytes: () => "" },
  "../../utils/toast": { notify() {}, notifyError: assert.fail },
  "../../utils/modalKeyboard": { useModalKeyboard() {} },
  "../PathStatus.vue": {},
  "../MatchIdentityPicker.vue": {},
};
const compiled = {};
new Function("require", "exports", outputText)(
  (name) => Object.hasOwn(imports, name) ? imports[name] : require(name),
  compiled,
);
const component = compiled.default;
component.render = () => null;

const renderer = createRenderer({ createComment: () => ({}), insert() {}, remove() {} });
const dialog = ref();
const app = renderer.createApp({ render: () => h(component, { ref: dialog, modelValue: true }) });

async function check() {
  app.mount({});
  const form = dialog.value.$.setupState;
  if (process.argv[2] === "add-before-matches") {
    let finishMatch;
    api.matchGameNames = () => new Promise((resolve) => { finishMatch = resolve; });
    form.folder = second;
    const scan = form.scan();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(form.selectedGames.length, 1, "The list shows before the titles are looked up");
    assert.equal(form.matching, true);
    await form.importSelected();
    assert.deepEqual(imported, [], "Games are not added without their links");
    finishMatch({ success: true, results: [] });
    await scan;
    assert.equal(form.matching, false);
    await form.importSelected();
    assert.deepEqual(imported, [game(second).exe_path]);
    app.unmount();
    return;
  }
  if (editing) {
    await new Promise((resolve) => setImmediate(resolve));
    form.folder = second;
    await form.scan();
    form.fileChoice = "copy";
    // Let the sizes be asked for.
    await new Promise((resolve) => setImmediate(resolve));
    const importing = form.importSelected();
    // The user changes the choice and the folder before the games are added.
    form.fileChoice = "keep";
    form.folder = first;
    finishImport();
    await importing;
    assert.deepEqual(copied, [[[second], "/library", `${second}/root`]], "The confirmed copies start, placed by the scanned folder");
    assert.deepEqual([...new Set(planRoots)], [`${second}/root`]);
    app.unmount();
    return;
  }
  if (process.argv[2] === "pattern") {
    // A dropped folder is filled in, but not scanned with a pattern that cannot be read.
    form.pattern = "{creator}";
    assert.equal(dialog.value.useDroppedFolder(second), true);
    assert.equal(form.folder, second);
    assert.deepEqual(scans, []);

    form.pattern = "";
    await form.scan();
    assert.deepEqual(scans, [[second, ""]], "An empty field sends no pattern");
    form.pattern = " {creator} ";
    assert.deepEqual(form.games, [], "A changed pattern clears the rows");
    await form.scan();
    assert.equal(scans.length, 1, "A pattern that cannot be read scans nothing");
    assert.equal(form.patternProblem, "The pattern needs {title}.");
    await form.useSettingsPattern();
    assert.equal(form.pattern, "{title}/{version}");
    assert.equal(scans.length, 1, "The button does not scan");
    assert.equal(form.scanned, false);
    await form.scan();
    assert.deepEqual(scans[1], [second, "{title}/{version}"]);
    assert.equal(form.selectedGames.length, 1);

    form.folder = first;
    const running = form.scan();
    form.pattern = "{title}";
    finishFirstScan({ success: true, games: [game(first)], root: first });
    await running;
    assert.deepEqual(form.games, [], "The answer for the old pattern is dropped");
    assert.equal(form.scanning, false);

    form.close();
    assert.equal(form.pattern, "", "The pattern belonged to that folder");
    app.unmount();
    return;
  }
  form.folder = first;
  const scan = form.scan();
  const complete = () => finishFirstScan({ success: true, games: [game(first)] });

  if (process.argv[2] === "completed") {
    complete();
    await scan;
    assert.equal(form.selectedGames.length, 1, "The first scan selected a game");
    form.folder = second;
  } else {
    form.folder = second;
    complete();
    await scan;
  }

  await form.importSelected();
  assert.deepEqual(imported, [], "A scan for folder A cannot import games under folder B");
  assert.deepEqual(form.games, [], "Old scan results should be gone");
  assert.equal(form.scanning, false, "The next scan must be available");

  await form.scan();
  await form.importSelected();
  assert.deepEqual(imported, [game(second).exe_path], "Import uses the new folder's scan");
  app.unmount();
}

check().catch((error) => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize(
    "scenario", ["completed", "pending", "edit-while-importing", "pattern"]
)
def test_editing_folder_invalidates_scan(scenario: str) -> None:
    node = shutil.which("node")
    if node is None or not (UI / "node_modules/@vue/compiler-sfc").is_dir():
        pytest.skip("Node and the frontend development dependencies are required")

    dialog = os.environ.get("WLIB_TEST_IMPORT_FOLDER_DIALOG", str(DIALOG))
    result = subprocess.run(
        [node, "--input-type=commonjs", "-e", CHECK_PATH_EDIT, dialog, scenario],
        cwd=UI,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_games_are_not_added_while_their_titles_are_looked_up() -> None:
    test_editing_folder_invalidates_scan("add-before-matches")

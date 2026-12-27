// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { createServer } from "vite";

test("game saves preserve order, isolate games, and recover after failures", async () => {
  const calls = [];
  globalThis.window = {
    pywebview: { api: { update_game: (id, fields) => new Promise((resolve, reject) => {
      calls.push({ id, fields, resolve, reject });
    }) } },
    dispatchEvent() {},
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const first = api.updateGame(1, { is_favorite: 1 });
    const fields = { is_favorite: 0 };
    const second = api.updateGame(1, fields);
    fields.is_favorite = 1;
    const other = api.updateGame(2, { play_status: "Playing" });
    await new Promise(setImmediate);
    assert.deepEqual(calls.map(call => call.id), [1, 2]);
    calls[1].resolve({ success: true });
    await other;
    calls[0].resolve({ success: true });
    await first;
    await new Promise(setImmediate);
    assert.equal(calls[2].fields.is_favorite, 0);
    const third = api.updateGame(1, { user_rating: 5 });
    const rejected = assert.rejects(second, /offline/);
    calls[2].reject(new Error("offline"));
    await rejected;
    await new Promise(setImmediate);
    assert.equal(calls[3].fields.user_rating, 5);
    calls[3].resolve({ success: true });
    await third;
    assert.equal(api.gameSaves.size, 0);
  } finally {
    await server.close();
    delete globalThis.window;
  }
});

test("browser mock payloads keep the desktop contract for every bridge method", async () => {
  const storage = new Map();
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  const opened = [];
  globalThis.window = {
    localStorage: mockStorage,
    open: (...args) => opened.push(args),
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");

    // Bridges that need a host still answer with their own payload shape
    // instead of the generic "unavailable outside PyWebView" error.
    assert.deepEqual(await api.checkAllUpdates(), {
      success: true,
      mock: true,
      total: 0,
      delay_seconds: 2,
    });
    assert.deepEqual(await api.cancelUpdateCheck(), { success: true, mock: true });
    assert.deepEqual(await api.setAutoCheckSetting("monthly"), { success: true, mock: true });
    assert.equal((await api.getAutoCheckSetting()).frequency, "monthly");
    assert.equal((await api.getAutoCheckSetting()).catalog_enabled, true);
    assert.deepEqual(await api.openInBrowser("https://example.com"), {
      success: true,
      mock: true,
    });
    assert.deepEqual(opened, [["https://example.com", "_blank", "noopener"]]);
    assert.equal((await api.openInBrowser("javascript:alert(1)")).success, false);
    assert.deepEqual(await api.openFolder("/tmp"), { success: true, mock: true });
    const extension = await api.openExtensionFolder();
    assert.equal(extension.success, true);
    assert.equal(extension.reason, "mock");
    assert.equal(await api.openDevTools(), undefined);
    for (const call of [
      () => api.check_app_updates(),
      () => api.downloadProtonGe(),
      () => api.installRpgmakerDependencies(),
      () => api.installRpgmakerRtp(),
      () => api.downloadCheatEngine(),
    ]) {
      const result = await call();
      assert.equal(result.success, false);
      assert.match(String(result.error), /desktop app runtime/);
    }

    // Status payloads carry every field the desktop backend returns.
    const status = await api.getUpdateStatus();
    assert.equal(status.cancelling, false);
    const sync = await api.getSyncStatus();
    assert.equal(sync.connecting, false);
    const backup = await api.importLibraryBackup("/tmp/x.json", { sections: ["user_state"] });
    assert.equal(backup.deleted, 0);
    assert.deepEqual(backup.created_ids, []);
    assert.deepEqual(backup.updated_ids, []);
    const external = await api.importExternalLibrary("f95checker", "/tmp/x.db", {
      sections: ["user_state"],
    });
    assert.equal(external.source, "f95checker");
    assert.equal(external.deleted, 0);

    const playnite = await api.inspectExternalLibrary("playnite", "/tmp/games.db");
    assert.ok(playnite.available_sections.includes("covers"));
    assert.equal(playnite.counts.covers_to_copy, 2);
    assert.equal(playnite.counts.total_games, 147);
    const addedCoverGame = await api.addGame("Cover fixture", "/tmp/cover-game.sh");
    const coverGameId = addedCoverGame.id;
    const chosen = await api.chooseGameCover(coverGameId);
    assert.equal(chosen.cancelled, true);
    const cover = await api.setGameCoverFile(coverGameId, "data:image/png;base64,fixture");
    assert.equal(cover.game.cover_local_url, "data:image/png;base64,fixture");
    assert.equal((await api.getGames()).find(game => game.id === coverGameId).cover_local, "mock-local-cover.png");
    assert.equal((await api.clearGameCover(coverGameId)).game.cover_local, null);
    assert.equal((await api.setGameCoverFile(999999, "/tmp/image.png")).success, false);
    await api.deleteGame(coverGameId);

    // Payload shapes the desktop backend always returns.
    const installStatus = await api.getInstallStatus();
    assert.equal(installStatus.success, true);
    const extensionService = await api.getExtensionServiceStatus();
    assert.equal(extensionService.success, true);
    assert.equal(extensionService.reachable, false);

    const missingGame = await api.checkGameForUpdates(999999);
    assert.equal(missingGame.success, false);
    assert.equal(missingGame.error_code, "game_not_found");

    // A sync run reports the state SyncManager.start_run() answers with.
    localStorage.setItem("wlib-mock-sync", JSON.stringify({ state: "idle", location: "folder" }));
    const running = await api.syncNow();
    assert.equal(running.state, "syncing");
    assert.equal((await api.getSyncStatus()).connecting, false);

    // Export reports the sections it wrote and the games it serialised.
    const exported = await api.exportLibraryBackup(
      { sections: ["metadata", "user_state"] },
      "/tmp/wlib-library-export.json",
    );
    assert.deepEqual(exported.selected_sections, ["metadata", "user_state"]);
    assert.equal(exported.game_count, 0);

    // Collections and launch targets refuse ids that match no game.
    const missingCollection = await api.createCollection("Ghost", 4242);
    assert.equal(missingCollection.success, false);
    assert.equal(missingCollection.error, "Game not found");
    const missingTarget = await api.createLaunchTarget(4242, "Ghost", "/tmp/ghost.exe");
    assert.equal(missingTarget.success, false);
    assert.equal(missingTarget.error_code, "game_not_found");

    // inspect_archive guesses from the archive name and only fills blanks from
    // the stored game; .7z/.rar report the missing extraction tool.
    const archive = await api.inspectArchive("/tmp/Eternum-0.6.zip");
    assert.equal(archive.title, "Eternum");
    assert.equal(archive.version, "0.6");
    assert.equal(archive.tool_error, "");
    assert.equal(
      (await api.inspectArchive("/tmp/Eternum-0.6.7z")).tool_error,
      "Install 7-Zip (7z) or bsdtar to extract .7z archives.",
    );
    // Inspect must read the target CRUD store after embedded targets migrate.
    const beforePartCheck = new Map(storage);
    storage.set("wlib-mock-settings", JSON.stringify({library_folder: "/one", library_folders: ["/one", "/two"]}));
    storage.set("wlib-mock-games", JSON.stringify([{
      id: 1, title: "Multipart", exe_path: "/one/Multipart/Ep1/Game.sh",
      launch_targets: [{id: 2, game_id: 1, label: "Ep2", exe_path: "/two/Multipart/Ep2/Game.sh", sort_order: 0}],
    }]));
    await api.getGames();
    const partPreview = await api.inspectArchive("/tmp/Multipart-2.0.zip", 1, 2);
    assert.equal(partPreview.success, true);
    assert.equal(partPreview.old_folder, "/two/Multipart/Ep2");
    assert.equal(partPreview.library_folder, "/two");
    assert.equal((await api.inspectArchive("/tmp/Multipart-2.0.zip", 1, 999)).success, false);
    storage.clear();
    for (const [key, value] of beforePartCheck) storage.set(key, value);

    const added = await api.addGame("Eternum", "/tmp/Eternum-0.6-pc/Eternum.exe");
    assert.equal(added.title, "Eternum");

    // Adding from the browser preview stores the same launch and metadata fields
    // the desktop database writes.
    // Locale Emulator: missing until a LEProc.exe path is saved; a wrong file is refused.
    assert.equal((await api.getLocaleEmulatorStatus()).status, "missing");
    assert.deepEqual(await api.saveSettings({ locale_emulator_path: "D:\\LE\\LEGUI.exe" }), {
      success: false,
      error: "Choose the Locale Emulator LEProc.exe executable.",
    });
    assert.equal((await api.saveSettings({ locale_emulator_path: " D:\\LE\\LEProc.exe " })).success, true);
    assert.equal((await api.getSettings()).locale_emulator_path, "D:\\LE\\LEProc.exe");
    assert.deepEqual(await api.recheckLocaleEmulatorStatus(), {
      status: "ready",
      path: "D:\\LE\\LEProc.exe",
      reason: "",
    });
    assert.equal((await api.saveSettings({ locale_emulator_path: "" })).success, true);
    assert.equal((await api.getLocaleEmulatorStatus()).status, "missing");

    assert.equal((await api.getSettings()).source_tags_enabled, true);
    assert.equal((await api.saveSettings({ source_tags_enabled: false })).success, true);
    assert.equal((await api.getSettings()).source_tags_enabled, false);
    assert.equal((await api.saveSettings({ source_tags_enabled: true })).success, true);
    assert.equal((await api.getSettings()).source_tags_enabled, true);
    assert.equal((await api.getSettings()).lc_enabled, false);
    assert.equal((await api.getSettings()).lc_plus, false);
    assert.equal((await api.getSettings()).lc_plus_mode, "auto");
    assert.equal((await api.saveSettings({ lc_enabled: true })).success, true);
    const unknown = await api.checkLcPlus();
    assert.equal(unknown.success, true);
    assert.equal(unknown.checked_without_result, true);
    assert.equal(unknown.lc_plus_detected, "");
    assert.ok(unknown.lc_plus_detected_at);
    storage.set("wlib-mock-lc-plus-result", "plus");
    const plus = await api.checkLcPlus();
    assert.equal(plus.lc_plus_detected, "plus");
    assert.equal(plus.lc_plus, true);
    storage.delete("wlib-mock-lc-plus-result");
    assert.equal((await api.saveSettings({ lc_plus_mode: "no" })).success, true);
    assert.equal((await api.getSettings()).lc_plus, false);
    assert.equal((await api.checkLcPlus()).code, "mode");
    assert.equal((await api.saveSettings({ lc_plus_mode: "yes" })).success, true);
    assert.equal((await api.getSettings()).lc_enabled, true);
    assert.equal((await api.getSettings()).lc_plus, true);
    assert.deepEqual(await api.lookupLcPartner("https://lewdcorner.com/threads/123/"), {});

    const detailed = await api.addGame(
      "Detailed", "/tmp/detailed/game.exe", "", "1.2", "", "one, two", "4.5", "Dev", "Ren'Py",
      true, true, true, "/tmp/prefix", "GE-Proton9-1", "wine_proton", "--flag", [],
      "", "", "", undefined, [], undefined, undefined, "", "日本語オリジナル",
    );
    const detailedGame = (await api.getGames()).find((game) => game.id === detailed.id);
    assert.equal(detailedGame.rating, "4.5");
    assert.equal(detailedGame.tags, "one, two");
    assert.equal(detailedGame.original_title, "日本語オリジナル");
    assert.equal(detailedGame.run_japanese_locale, true);
    assert.equal(detailedGame.run_wayland, true);
    assert.equal(detailedGame.auto_inject_ce, true);
    assert.equal(detailedGame.custom_prefix, "/tmp/prefix");
    assert.equal(detailedGame.proton_version, "GE-Proton9-1");
    assert.equal(detailedGame.launch_mode, "wine_proton");
    assert.equal(detailedGame.command_line_args, "--flag");
    assert.ok(detailedGame.date_added);
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("browser mock persists notes progress and attachment round-trip", async () => {
  const storage = new Map();
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    open: () => {},
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const created = await api.addGame("Noted", "/tmp/noted.exe");
    const gameId = created.id;
    assert.ok(gameId);

    const saved = await api.updateGame(gameId, { progress: "# Notes\nHello" });
    assert.equal(saved.success, true);
    const games = await api.getGames();
    assert.equal(games.find((game) => game.id === gameId).progress, "# Notes\nHello");

    assert.equal(await api.browseAttachmentFile(""), "/mock/guide.md");

    const empty = await api.listGameAttachments(gameId);
    assert.deepEqual(empty.attachments, []);
    const addedAttachment = await api.addGameAttachment(gameId, "/tmp/guide.pdf");
    assert.equal(addedAttachment.success, true);
    assert.equal(addedAttachment.attachment.name, "guide.pdf");
    const listed = await api.listGameAttachments(gameId);
    assert.deepEqual(listed.attachments.map((item) => item.name), ["guide.pdf"]);
    assert.equal((await api.openGameAttachment(gameId, "guide.pdf")).success, true);
    const removed = await api.removeGameAttachment(gameId, "guide.pdf");
    assert.equal(removed.success, true);
    assert.deepEqual((await api.listGameAttachments(gameId)).attachments, []);
    assert.equal((await api.addGameAttachment(gameId, "/tmp/notes.exe")).error_code, "unsupported_attachment");
    assert.equal((await api.listGameAttachments(4242)).error_code, "game_not_found");
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("browser mock game saves keep the desktop payload shape", async () => {
  const storage = new Map();
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    open: () => {},
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const missing = await api.getGameSaves(4242);
    assert.equal(missing.success, false);
    assert.equal(missing.error_code, "game_not_found");

    const gameId = (await api.addGame("Saved", "/tmp/saved.exe")).id;
    const saves = await api.getGameSaves(gameId);
    assert.equal(saves.success, true);
    assert.deepEqual(Object.keys(saves).filter((key) => key !== "mock").sort(), [
      "auto_backup", "auto_keep", "backups", "backups_available", "detected", "effective", "effective_exists", "keep", "override", "override_exists", "success",
    ]);
    assert.equal(saves.override, "");
    assert.equal(saves.keep, "all");
    assert.ok(saves.detected.every((entry) => typeof entry.eligible === "boolean"));
    assert.ok(saves.detected.some((entry) => entry.eligible === false));
    assert.equal(saves.effective, saves.detected.find((entry) => entry.eligible).path);

    const set = await api.setGameSaveFolder(gameId, "/home/me/saves");
    assert.deepEqual([set.success, set.override], [true, "/home/me/saves"]);
    assert.equal((await api.setGameSaveFolder(gameId, "relative")).success, false);
    const withOverride = await api.getGameSaves(gameId);
    assert.deepEqual([withOverride.effective, withOverride.detected], ["/home/me/saves", []]);

    const backup = await api.backupGameSaves(gameId);
    assert.equal(backup.success, true);
    assert.deepEqual(backup.backups.map((entry) => entry.name), [backup.backup]);
    assert.equal((await api.restoreGameSavesBackup(gameId, "2000-01-01_00-00-00")).success, false);
    assert.equal((await api.restoreGameSavesBackup(gameId, backup.backup)).success, true);
    assert.equal((await api.getGameSaves(gameId)).backups.length, 2);
    assert.equal((await api.openGameSaveBackup(gameId, backup.backup)).success, true);

    assert.equal((await api.getSettings()).save_backup_keep, "all");
    assert.equal((await api.saveSettings({ save_backup_keep: 100 })).success, false);
    assert.equal((await api.saveSettings({ save_backup_keep: 5 })).success, true);
    assert.equal((await api.getGameSaves(gameId)).keep, 5);

    assert.equal((await api.getSettings()).previous_versions_keep, 1);
    assert.equal((await api.saveSettings({ previous_versions_keep: 0 })).success, false);
    assert.equal((await api.saveSettings({ previous_versions_keep: 100 })).success, false);
    assert.equal((await api.saveSettings({ previous_versions_keep: 3 })).success, true);
    assert.equal((await api.getSettings()).previous_versions_keep, 3);
    assert.equal((await api.saveSettings({ previous_versions_keep: "all" })).success, true);
    assert.equal((await api.getSettings()).previous_versions_keep, "all");
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("browser mock game tools report support and advance progress across polls", async () => {
  const storage = new Map();
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const { mockBackend } = await server.ssrLoadModule("/src/services/mock/backend.ts");
    mockBackend._mockToolStepMs = 40;
    const game = (id, engine) => ({ id, title: `G${id}`, engine, exe_path: `/g/${id}/run.sh` });
    localStorage.setItem(
      "wlib-mock-games",
      JSON.stringify([game(1, "Ren'Py"), game(2, "RPGM"), game(3, "Unity"), game(4, "RPGM VX Ace")]),
    );

    assert.equal((await api.getGameToolSupport(1)).engine, "renpy");
    assert.equal((await api.getGameToolSupport(2)).engine, "rpgm");
    assert.equal((await api.getGameToolSupport(3)).engine, "unity");
    assert.equal((await api.getGameToolSupport(4)).engine, "rgss");
    assert.equal((await api.getGameToolSupport(99)).success, false);
    assert.equal((await api.getGameTools(1)).renpy.archives.length, 2);
    assert.equal((await api.getGameTools(2)).rpgm.missing, 12);
    assert.equal((await api.getGameTools(3)).unity.build.backend, "il2cpp");
    assert.equal((await api.getGameTools(4)).rgss.missing, 120);
    assert.equal((await api.listBepinexVersions(3)).recommended.major, 6);

    assert.equal((await api.setRenpyConsole(1, true, true)).state, "developer");
    assert.equal((await api.getGameTools(1)).renpy.console, "developer");
    assert.equal((await api.setRenpyConsole(2, true, false)).success, false);
    assert.equal((await api.extractRenpyArchives(1, { mode: "folder" })).success, false);

    assert.equal((await api.setRpgmUseDecrypted(2, true)).success, false);
    const run = api.decryptRpgmAssets(2);
    await new Promise((resolve) => setTimeout(resolve, 120));
    const early = await api.getGameToolStatus(2);
    await new Promise((resolve) => setTimeout(resolve, 200));
    const later = await api.getGameToolStatus(2);
    assert.equal(early.running, true);
    assert.equal(early.total, 12);
    assert.ok(later.done > early.done);
    assert.equal((await api.decryptRpgmAssets(2)).success, false);
    assert.equal((await api.cancelGameTool(2)).success, true);
    const cancelled = await run;
    assert.equal(cancelled.cancelled, true);
    assert.equal((await api.getGameToolStatus(2)).running, false);
    assert.equal((await api.cancelGameTool(2)).success, false);

    const done = await api.decryptRpgmAssets(2);
    assert.equal(done.decrypted, 12);
    assert.equal((await api.setRpgmUseDecrypted(2, true)).use_decrypted, true);
    assert.equal((await api.getGameTools(2)).rpgm.use_decrypted, true);

    assert.equal((await api.setRgssUseExtracted(4, true)).success, false);
    assert.equal((await api.extractRgssArchives(4, { mode: "folder" })).success, false);
    const rgssDone = await api.extractRgssArchives(4, { mode: "in_place" });
    assert.equal(rgssDone.files, 8);
    assert.equal((await api.setRgssUseExtracted(4, true)).use_extracted, true);
    assert.equal((await api.getGameTools(4)).rgss.use_extracted, true);
    assert.equal((await api.setRgssUseExtracted(4, false)).use_extracted, false);
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("browser mock RPG Maker plugins switch, report stale lists and restore", async () => {
  const storage = new Map();
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const { mockBackend } = await server.ssrLoadModule("/src/services/mock/backend.ts");
    mockBackend._mockToolStepMs = 5;
    const game = (id, engine) => ({ id, title: `G${id}`, engine, exe_path: `/g/${id}/Game.exe` });
    localStorage.setItem(
      "wlib-mock-games",
      JSON.stringify([game(1, "RPGM"), game(2, "RPGM"), game(3, "RPGM"), game(4, "Ren'Py")]),
    );
    localStorage.setItem("wlib-mock-rpgm-plugins", JSON.stringify({ 2: "changed", 3: "unreadable" }));

    assert.equal((await api.getRpgmPlugins(4)).success, false);
    assert.equal((await api.getRpgmPlugins(99)).success, false);

    let state = await api.getRpgmPlugins(1);
    assert.equal(state.engine, "mz");
    assert.equal(state.backup.state, "none");
    const core = state.entries.find((entry) => entry.name === "CoreEngine");
    assert.deepEqual(core.needed_by, ["MessagePlus", "BattleHud"]);
    const codes = state.entries.flatMap((entry) => entry.issues.map((issue) => issue.code));
    for (const code of ["duplicate", "missing_file", "case_mismatch", "wrong_order", "unsafe_name"]) {
      assert.ok(codes.includes(code), code);
    }

    // Switch: a backup appears, the users of CoreEngine report the missing dependency.
    state = await api.setRpgmPluginEnabled(1, core.index, false, state.revision);
    assert.equal(state.success, true);
    assert.equal(state.backup.state, "toggles");
    assert.deepEqual(state.entries[1].issues.map((issue) => issue.code), ["case_mismatch", "missing_dependency"]);
    const off = state.entries.find((entry) => entry.name === "GoneOff");
    assert.equal((await api.setRpgmPluginEnabled(1, off.index, true, state.revision)).success, false);

    // Stale: an outside edit makes the old revision fail with code "stale".
    mockBackend._mockRpgmPlugins.touch(1);
    const stale = await api.setRpgmPluginEnabled(1, 0, true, state.revision);
    assert.equal(stale.success, false);
    assert.equal(stale.code, "stale");
    state = await api.getRpgmPlugins(1);

    // Restore of toggles runs without confirmation.
    state = await api.restoreRpgmPlugins(1, state.revision, false);
    assert.equal(state.success, true);
    assert.equal(state.backup.state, "same");
    assert.equal((await api.restoreRpgmPlugins(1, state.revision, false)).success, false);

    // Changed list: refused without confirmation, restored with it.
    let changed = await api.getRpgmPlugins(2);
    assert.equal(changed.backup.state, "changed");
    assert.equal((await api.restoreRpgmPlugins(2, changed.revision, false)).success, false);
    changed = await api.restoreRpgmPlugins(2, changed.revision, true);
    assert.equal(changed.backup.state, "same");
    assert.ok(!changed.entries.some((entry) => entry.name === "UpdateAddon"));

    // Unreadable list: read-only with a reason, Restore puts it back.
    let unreadable = await api.getRpgmPlugins(3);
    assert.equal(unreadable.readable, false);
    assert.match(unreadable.reason, /code after/);
    assert.equal((await api.setRpgmPluginEnabled(3, 0, false, unreadable.revision)).success, false);
    unreadable = await api.restoreRpgmPlugins(3, unreadable.revision, true);
    assert.equal(unreadable.readable, true);

    // Running game: refused.
    mockBackend._mockRunningGames.add(1);
    const running = await api.setRpgmPluginEnabled(1, 0, false, state.revision);
    assert.match(running.error, /Close the game/);
    mockBackend._mockRunningGames.delete(1);
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("companion tools persist definitions, overrides, run support and duplicate guards", async () => {
  const storage = new Map([
    ["wlib-mock-platform", "linux"],
    ["wlib-mock-games", JSON.stringify([
      { id: 1, title: "Wine", exe_path: "/game.exe" },
      { id: 2, title: "Native", exe_path: "/game.sh" },
      { id: 3, title: "Sandbox", exe_path: "/game.exe", sandbox_enabled: true },
    ])],
  ]);
  const mockStorage = { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, String(value)) };
  globalThis.localStorage = mockStorage;
  globalThis.window = { localStorage: mockStorage, dispatchEvent() {}, addEventListener() {} };
  const previousCustomEvent = globalThis.CustomEvent;
  globalThis.CustomEvent ??= class CustomEvent { constructor(type, options) { this.type = type; this.detail = options?.detail; } };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    assert.equal((await api.getPlatformCapabilities()).companion_tools, true);
    const wine = (await api.saveCompanionTool({ name: "Textractor", kind: "wine", path: "/tool.exe", arguments: "", sort_order: 0, show_on_all_games: true })).tool;
    const native = (await api.saveCompanionTool({ name: "OCR", kind: "native", path: "/ocr", arguments: "", sort_order: 1, show_on_all_games: false })).tool;
    assert.equal((await api.saveCompanionTool({ ...native, name: "textractor" })).success, false);
    assert.equal((await api.listCompanionTools()).tools.length, 2);
    assert.equal((await api.getGameCompanionTools(1)).tools[0].overridden, false);
    await api.setGameCompanionToolOverride(1, wine.id, false);
    assert.equal((await api.getGameCompanionTools(1)).tools[0].visible, false);
    await api.setGameCompanionToolOverride(1, wine.id, null);
    await api.setGameCompanionToolOverride(1, native.id, true);
    assert.deepEqual((await api.listLaunchableCompanionTools(1)).tools, []);
    assert.equal((await api.launchCompanionTool(1, wine.id)).success, false);
    await api.launchGame(1, "/game.exe");
    assert.deepEqual((await api.listLaunchableCompanionTools(1)).tools.map(tool => tool.name), ["Textractor", "OCR"]);
    assert.equal((await api.launchCompanionTool(1, wine.id)).success, true);
    assert.equal((await api.launchCompanionTool(1, wine.id)).code, "tool_running");
    await api.setGameCompanionToolOverride(2, native.id, true);
    await api.launchGame(2, "/game.sh");
    assert.deepEqual((await api.listLaunchableCompanionTools(2)).tools.map(tool => tool.name), ["OCR"]);
    await api.launchGame(3, "/game.exe");
    assert.deepEqual((await api.listLaunchableCompanionTools(3)).tools, []);
    await api.stopGame(1);
    assert.deepEqual((await api.listLaunchableCompanionTools(1)).tools, []);
    await api.launchGame(1, "/game.exe");
    assert.equal((await api.launchCompanionTool(1, wine.id)).success, true);
    await api.deleteCompanionTool(native.id);
    assert.equal((await api.getGameCompanionTools(1)).tools.length, 1);
    await api.deleteGame(1);
    assert.equal(JSON.parse(storage.get("wlib-mock-companions")).overrides["1"], undefined);
    storage.set("wlib-mock-platform", "windows");
    assert.equal((await api.getPlatformCapabilities()).companion_tools, false);
    assert.equal((await api.listLaunchableCompanionTools(2)).success, false);
    assert.equal((await api.listCompanionTools()).tools.length, 1);
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
    globalThis.CustomEvent = previousCustomEvent;
  }
});

test("browser mock game listings carry additional launch targets", async () => {
  const storage = new Map([
    ["wlib-mock-games", JSON.stringify([
      {
        id: 9,
        title: "Seeded",
        exe_path: "/tmp/seeded.sh",
        launch_targets: [
          { id: 90, game_id: 9, label: "Seeded target", exe_path: "/tmp/seeded-target.sh", sort_order: 0 },
        ],
      },
    ])],
  ]);
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const game = await api.addGame("Targets", "/tmp/targets.sh");
    const first = await api.createLaunchTarget(game.id, "Part 2", "/tmp/part2.sh");
    const second = await api.createLaunchTarget(game.id, "Extras", "/tmp/extras.sh");
    if (!first.success || !second.success) throw new Error("Could not create the mock targets");

    // get_all_games() embeds the sorted additional targets, which is what the
    // library launch-target menu reads.
    assert.deepEqual(
      (await api.getGames()).find((entry) => entry.id === game.id)?.launch_targets?.map((target) => target.label),
      ["Part 2", "Extras"],
    );
    assert.deepEqual(
      (await api.getLaunchTargets(game.id)).map((target) => target.id),
      [first.target.id, second.target.id],
    );
    // Seeded mock games may carry targets inline; they move into the CRUD
    // store, so adding, editing and deleting targets keeps them consistent.
    assert.deepEqual(
      (await api.getGames()).find((entry) => entry.id === 9)?.launch_targets?.map((target) => target.label),
      ["Seeded target"],
    );
    const added = await api.createLaunchTarget(9, "Seeded extra", "/tmp/seeded-extra.sh");
    if (!added.success) throw new Error("Could not add a target to the seeded game");
    assert.deepEqual(
      (await api.getGames()).find((entry) => entry.id === 9)?.launch_targets?.map((target) => target.label),
      ["Seeded target", "Seeded extra"],
    );
    assert.equal((await api.updateLaunchTarget(90, { label: "Renamed" })).success, true);
    assert.equal((await api.deleteLaunchTarget(added.target?.id)).success, true);
    assert.deepEqual(
      (await api.getLaunchTargets(9)).map((target) => target.label),
      ["Renamed"],
    );

    await api.deleteLaunchTarget(first.target?.id);
    assert.deepEqual(
      (await api.getGames()).find((entry) => entry.id === game.id)?.launch_targets?.map((target) => target.label),
      ["Extras"],
    );
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("browser mock update checks reject non-actionable versions", async () => {
  const emptyUrl = "https://f95zone.to/threads/empty.1/";
  const unknownUrl = "https://f95zone.to/threads/unknown.2/";
  const storage = new Map([
    ["wlib-mock-games", JSON.stringify([
      { id: 1, title: "Empty", exe_path: "/tmp/empty.exe", f95_url: emptyUrl, version: "", latest_version: "" },
      { id: 2, title: "Unknown", exe_path: "/tmp/unknown.exe", f95_url: unknownUrl, version: "Unknown", latest_version: "Unknown" },
    ])],
  ]);
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    for (const id of [1, 2]) {
      const result = await api.checkGameForUpdates(id);
      // check_for_updates reports an extraction failure, never a successful
      // check with a blank/placeholder version (scraper-failure-reporting).
      assert.equal(result.success, false);
      assert.equal(result.error_code, "extract_failed");
    }
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("browser mock checks an LC-only game", async () => {
  const url = "https://lewdcorner.com/threads/42/";
  const storage = new Map([
    ["wlib-mock-games", JSON.stringify([
      { id: 1, title: "LC game", exe_path: "/tmp/game", lc_url: url, version: "0.5", lc_latest_version: "0.6" },
    ])],
  ]);
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const result = await api.checkGameForUpdates(1);
    assert.equal(result.success, true);
    assert.equal(result.version, "0.6");
    assert.equal(result.latest_site, "lc");
    assert.equal(result.has_update, true);
    assert.equal((await api.checkAllUpdates()).total, 1);
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("onWebviewReady waits for the injected bridge API", async () => {
  const listeners = new Map();
  const storage = new Map();
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    pywebview: { api: {} },
    navigator: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) QtWebEngine/6.11.2 Chrome/130" },
    addEventListener: (type, callback) => listeners.set(type, callback),
    dispatchEvent() {},
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { onWebviewReady } = await server.ssrLoadModule("/src/services/api.ts");
    let ready = false;
    onWebviewReady(() => {
      ready = true;
    });
    // pywebview defines window.pywebview with an empty api before _createApi
    // runs; that state must not run startup calls against browser mocks.
    assert.equal(ready, false);

    window.pywebview.api.get_games = () => [];
    listeners.get("pywebviewready")?.();
    assert.equal(ready, true);

    // A plain browser has no bridge to wait for, so the mock callbacks still
    // run immediately.
    delete window.pywebview;
    window.navigator.userAgent = "Mozilla/5.0 Chrome/130";
    let browserReady = false;
    onWebviewReady(() => {
      browserReady = true;
    });
    assert.equal(browserReady, true);
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test("browser mock URM detection matches the tools engine label", async () => {
  const storage = new Map([
    ["wlib-mock-games", JSON.stringify([
      { id: 1, title: "RenPy Game", exe_path: "/games/renpy/game.sh", engine: "RenPy" },
    ])],
    ["wlib-mock-settings", JSON.stringify({ urm_rpa_path: "/mock/urm.rpa" })],
  ]);
  const mockStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.localStorage = mockStorage;
  globalThis.window = {
    localStorage: mockStorage,
    dispatchEvent() {},
    addEventListener() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    assert.equal((await api.getGameToolSupport(1)).engine, "renpy");
    assert.equal((await api.getUrmStatus(1)).renpy, true);
    const installed = await api.setUrmInstalled(1, true);
    assert.equal(installed.success, true);
    assert.equal((await api.getGameTools(1)).renpy?.urm.installed, true);
  } finally {
    await server.close();
    delete globalThis.window;
    delete globalThis.localStorage;
  }
});

test('update downloads expose browser mock payloads', async () => {
  const game = {id:1,title:'Game',exe_path:'/game',f95_url:'https://f95zone.to/threads/1/',
    lc_url:'https://lewdcorner.com/threads/2/',lc_mode:'on',latest_site:'f95'};
  const storage = {getItem:key=>key === 'wlib-mock-games' ? JSON.stringify([game]) : null,setItem(){},removeItem(){}};
  globalThis.localStorage = storage;
  globalThis.window = {localStorage:storage,dispatchEvent(){},addEventListener(){},navigator:{userAgent:'node'}};
  const server = await createServer({server:{middlewareMode:true,watch:null},appType:'custom'});
  try {
    const {api} = await server.ssrLoadModule('/src/services/api.ts');
    const links = await api.getUpdateDownloadLinks(1);
    assert.equal(links.success,true);
    assert.equal(links.site,'f95');
    const lcLinks = await api.getUpdateDownloadLinks(1,'lc');
    assert.equal(lcLinks.site,'lc');
    const full = (response) => response.builds.find((build) => build.kind === 'full');
    assert.equal(full(lcLinks).mirrors[1].host,'buzzheavier');
    assert.equal(full(links).mirrors[0].link_id,'mock-pixeldrain');
    assert.equal(links.builds[0].kind,'old');
    const before = await api.getDownloadQueue();
    assert.equal(before.success,true);
    assert.equal(before.queue.max_active,2);
    const added = await api.startUpdateDownload(1,'mock-pixeldrain');
    assert.equal(added.success,true);
    const after = await api.getDownloadQueue(true);
    assert.equal(after.jobs.find((job)=>job.job_id===added.job_id).source.site,'f95');
    assert.ok(Array.isArray(after.queue.history));
    assert.equal((await api.pauseDownload(added.job_id)).success,true);
    assert.equal((await api.getDownloadQueue()).jobs.find((job)=>job.job_id===added.job_id).state,'paused');
    assert.equal((await api.removeDownload(added.job_id)).success,true);
    assert.equal((await api.removeDownload('missing')).success,false);
    assert.equal((await api.openUpdateDownloadInBrowser(1,'mock-other')).success,true);
  } finally { await server.close(); delete globalThis.window; delete globalThis.localStorage; }
});


test('RPDL bridge methods have browser mocks and forward arguments to the desktop bridge', async () => {
  const data = new Map();
  const storage = {getItem:(k)=>data.has(k)?data.get(k):null,setItem:(k,v)=>data.set(k,String(v)),removeItem:(k)=>data.delete(k)};
  globalThis.localStorage = storage;
  globalThis.window = {localStorage:storage,dispatchEvent(){},addEventListener(){},navigator:{userAgent:'node'}};
  const server = await createServer({server:{middlewareMode:true,watch:null},appType:'custom'});
  try {
    const {api} = await server.ssrLoadModule('/src/services/api.ts');
    assert.equal((await api.getDownloadAccounts()).rpdl.connected,false);
    assert.equal((await api.connectRpdlAccount('','x')).success,false);
    assert.deepEqual(await api.connectRpdlAccount('kim','pw'),{success:true,username:'kim'});
    assert.deepEqual((await api.getDownloadAccounts()).rpdl,{connected:true,username:'kim'});
    const found = await api.findRpdlTorrents(1,'0.8');
    assert.equal(found.success,true);
    assert.equal(found.preselected_id,1);
    assert.equal(found.signed_in,true);
    assert.equal(found.results[0].version_match,true);
    assert.equal(found.results[1].no_seeders,true);
    assert.equal((await api.startRpdlDownload(1,1,'0.8')).success,true);
    assert.deepEqual(await api.disconnectRpdlAccount(),{success:true});
    const failed = await api.startRpdlDownload(1,1,'0.8');
    assert.match(failed.error,/Sign in to RPDL/);
  } finally { await server.close(); delete globalThis.window; delete globalThis.localStorage; }

  const calls = [];
  const record = (name) => async (...args) => { calls.push([name, ...args]); return { success: true }; };
  globalThis.window = { pywebview: { api: {
    connect_rpdl_account: record('connect'), disconnect_rpdl_account: record('disconnect'),
    find_rpdl_torrents: record('find'), start_rpdl_download: record('start'),
    pause_download: record('pause'), resume_download: record('resume'),
    answer_seed_prompt: record('answer'), stop_seeding: record('stop'),
  } }, dispatchEvent() {} };
  const bridge = await createServer({server:{middlewareMode:true,watch:null},appType:'custom'});
  try {
    const {api} = await bridge.ssrLoadModule('/src/services/api.ts');
    await api.connectRpdlAccount('kim','pw');
    await api.disconnectRpdlAccount();
    await api.findRpdlTorrents(3,'1.0',true);
    await api.startRpdlDownload(3,9,'1.0','old');
    await api.pauseDownload('a');
    await api.resumeDownload('a');
    await api.answerSeedPrompt('a',true,true);
    await api.stopSeeding('a');
    assert.deepEqual(calls,[
      ['connect','kim','pw'],['disconnect'],['find',3,'1.0',true,false],['start',3,9,'1.0','old',false],
      ['pause','a'],['resume','a',false],['answer','a',true,true],['stop','a'],
    ]);
  } finally { await bridge.close(); delete globalThis.window; }
});


test("selected update checks forward game ids to the bridge", async () => {
  const calls = [];
  globalThis.window = { pywebview: { api: { check_all_updates: async (...args) => { calls.push(args); return { success: true }; } } }, dispatchEvent() {} };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    await api.checkAllUpdates([2, 5]);
    // game ids, refresh info, allow_network_once (false until the user allows it once)
    assert.deepEqual(calls, [[[2, 5], false, false]]);
  } finally { await server.close(); delete globalThis.window; }
});

test("Local only: an explicit network action asks once and Cancel starts nothing", async () => {
  const calls = [];
  const held = { success: false, error: "Local only is enabled.", error_code: "local_only_confirm", network_action: "download retry" };
  globalThis.window = { pywebview: { api: {
    retry_download: async (...args) => { calls.push(args); return args[args.length - 1] === true ? { success: true } : held; },
  } }, dispatchEvent() {} };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const { confirmQueue, resolveConfirmation } = await server.ssrLoadModule("/src/utils/confirm.ts");

    const cancelled = api.retryDownload("job1");
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.equal(confirmQueue.length, 1);
    assert.match(confirmQueue[0].title, /Allow network access once/);
    assert.match(confirmQueue[0].message, /download retry/);
    resolveConfirmation(false);
    const declined = await cancelled;
    assert.equal(declined.success, false);
    assert.equal(declined.error_code, "local_only_declined");
    assert.deepEqual(calls, [["job1", false]]);

    const allowed = api.retryDownload("job1");
    await new Promise((resolve) => setTimeout(resolve, 20));
    resolveConfirmation(true);
    assert.deepEqual(await allowed, { success: true });
    assert.deepEqual(calls, [["job1", false], ["job1", false], ["job1", true]]);
  } finally { await server.close(); delete globalThis.window; }
});

test("Locale Emulator status methods call their bridge names", async () => {
  const calls = [];
  const status = { status: "ready", path: "C:\\LE\\LEProc.exe", reason: "" };
  globalThis.window = {
    pywebview: { api: {
      get_locale_emulator_status: (...args) => { calls.push(["get", args]); return status; },
      recheck_locale_emulator_status: (...args) => { calls.push(["recheck", args]); return status; },
    } },
    dispatchEvent() {},
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    assert.deepEqual(await api.getLocaleEmulatorStatus(), status);
    assert.deepEqual(await api.recheckLocaleEmulatorStatus(), status);
    assert.deepEqual(calls, [["get", []], ["recheck", []]]);
  } finally {
    await server.close();
    delete globalThis.window;
  }
});

test("addGame keeps cover and collections positions when appending site tags", async () => {
  const calls = [];
  globalThis.window = { pywebview: { api: { add_game: async (...args) => { calls.push(args); return { success: true, id: 1 }; } } }, dispatchEvent() {} };
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const add = (extra) => api.addGame("Game", "", "", "", "", "", "", "", "", false, false, false, "", "", "auto", "",
      [], "", "", "", undefined, [], undefined, undefined, "", "", "", undefined, undefined, extra);
    await add({ request_id: "r" });
    await add({ request_id: "r", dropped_cover_stage: "stage" });
    await add({ request_id: "r", collections: ["Backlog"] });
    await add({ request_id: "r", dropped_cover_stage: "stage", collections: [] });
    await add({ request_id: "r", site_tags: ["one"] });
    await add({ request_id: "r", dropped_cover_stage: "stage", collections: [], site_tags: ["one"] });
    const { readFileSync } = await import("node:fs");
    const surface = JSON.parse(readFileSync(new URL("../../../tests/fixtures/js_api_surface.json", import.meta.url), "utf8"));
    const names = Object.values(surface).find((methods) => methods?.add_game)?.add_game ?? surface.add_game;
    assert.deepEqual(names.slice(32), ["dropped_cover_stage", "collections", "site_tags"]);
    assert.deepEqual(calls.map((args) => args.slice(32)), [[], ["stage"], [null, ["Backlog"]], ["stage", []], [null, null, ["one"]], ["stage", [], ["one"]]]);
    for (const args of calls) assert.equal(args[30], "r");
  } finally { await server.close(); delete globalThis.window; }
});

test("browser mock collections for new games follow the backend rules", async () => {
  const data = new Map();
  const storage = { getItem: (k) => data.has(k) ? data.get(k) : null, setItem: (k, v) => data.set(k, String(v)), removeItem: (k) => data.delete(k) };
  globalThis.localStorage = storage;
  globalThis.window = { localStorage: storage, dispatchEvent() {}, addEventListener() {}, navigator: { userAgent: "node" } };
  storage.setItem("wlib-mock-games", "[]");
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { api } = await server.ssrLoadModule("/src/services/api.ts");
    const chosen = async () => (await api.getSettings()).new_game_collection;
    const add = async (title, extra = {}, links = [], f95 = "") => {
      const result = await api.addGame(title, "", f95, "", "", "", "", "", "", false, false, false, "", "", "auto", "",
        links, "", "", "", undefined, [], undefined, undefined, "", "", "", undefined, undefined, extra);
      const game = (await api.getGames()).find((entry) => entry.id === result.id);
      return { ...result, members: game?.collections };
    };
    for (const name of ["Inbox", "Backlog", "Best of"]) await api.createCollection(name);
    assert.equal((await api.saveSettings({ new_game_collection: "Ghost" })).success, false);
    assert.equal(await chosen(), "");
    assert.equal((await api.saveSettings({ new_game_collection: "inbox" })).success, true);
    assert.equal(await chosen(), "Inbox");

    assert.deepEqual((await add("Default")).members, ["Inbox"]);
    assert.deepEqual((await add("None", { collections: [] })).members, []);
    const refused = await add("Lost", { collections: ["Gone"] });
    assert.equal(refused.error_code, "unknown_collection");
    assert.equal(refused.collection, "Gone");
    const page = "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html";
    await add("Work", { collections: ["Backlog"] }, [page]);
    const attached = await add("Page", { collections: ["Inbox", "Best of"] }, [page], "https://f95zone.to/threads/5/");
    assert.equal(attached.attached, true);
    assert.deepEqual(attached.members, ["Backlog", "Best of"]);

    await api.renameCollection("Inbox", "New");
    assert.equal(await chosen(), "New");
    await api.deleteCollection("Backlog");
    assert.equal(await chosen(), "New");
    await api.deleteCollection("New");
    assert.equal(await chosen(), "");
  } finally { await server.close(); delete globalThis.window; delete globalThis.localStorage; }
});

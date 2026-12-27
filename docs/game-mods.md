# Game Mods

The Mods tab in Game Detail keeps a list of mods, patches and translations for each installed game. Each mod has a switch, and the list order decides which mod wins when two mods give the same file. Mods survive game updates. The same code runs on Linux and Windows.

Code: `core/game_mods.py` (store, planner, executor, recovery, root detection, preview, update helpers), `core/added_files.py` (files added by hand), `core/game_mods_staging.py` (staging), `core/api_mixins/mods.py` (bridge), `ui/src/components/GameModsTab.vue`, `GameModRow.vue`, `ModPreviewDialog.vue`, `ui/src/utils/gameMods.ts`, `ui/src/services/mock/gameMods.ts`.

## Where mods live

Each version keeps its own mod data beside its executable. The Mods tab starts with the default version selected. For another version, wLib resolves the optional target ID against the game’s stored version targets.

```
<game folder>/
  .wlib-mods/
    state.json          mod list and what is deployed now
    journal.json        renames of the change in progress (only during a change)
    mods/<mod id>/...   files of each mod that are NOT in the game folder now
    originals/...       game files that an enabled mod replaces now
    staging/<id>/       extraction target while a mod is added
    trash/<change>/     compiled Ren'Py files removed by a change (only during a change)
```

- Every move is a rename on one drive, so a change copies no file data and each file exists once.
- Moving a game moves its mods. Uninstalling a game deletes them. Neither needs mod code.
- `.wlib-mods` and `<data>/mod-changes.json` are device-local: never in backups, exports, sync or diagnostics (see the Platform Paths table in [architecture.md](architecture.md)).
- `core/game_scan.py` skips `.wlib-mods` (`_INTERNAL_DIR_PREFIXES`), so mod files are never picked as a launcher.

### `state.json`

```json
{
  "format": 1,
  "mods": [{"id": "…", "name": "…", "enabled": true, "made_for": "0.5", "source": "u.zip",
            "target": "www", "files": ["js/plugins.js"], "size": 123, "added_at": "…",
            "note": {"from": "0.5", "to": "0.6", "changed": ["www/js/plugins.js"]}}],
  "deployed": [{"path": "www/js/plugins.js", "mod": "…", "rel": "js/plugins.js"}],
  "originals": ["www/js/plugins.js"],
  "created_dirs": ["game/scenes"],
  "restore_set": ["…"],
  "badge": true,
  "change": "<id of the change that wrote this file>"
}
```

A mod that an update made from files the user had put into the game also has `"added_by_hand": true`. The key is optional, and an older wLib ignores it. The file is escaped ASCII, so it can hold file names that are not valid UTF-8.

`files` are relative to `mods/<id>/`, as the mod spells them. `target` is the game folder they go to (`""` is the game folder). A damaged `state.json` or `journal.json` raises `ModStateDamaged`; wLib never overwrites it.

## Deploying: the per-path stack

`plan_change(tree, state, mods)` compares what is deployed now with the target list and returns renames (`Op("move", src, dst)`) and folder creations (`Op("mkdir", "", dst)`):

1. Each deployed mod file that is not the winner any more goes back to `mods/<id>/`.
2. Compiled Ren'Py files that get a new owner or stop being hidden go to `trash/<change>/`.
3. Game files that no enabled mod replaces any more come back from `originals/`.
4. Each winner (the lowest enabled mod that gives the path) goes into the game folder; the game's own file goes to `originals/` first.
5. The game's `.rpyc`/`.rpymc` beside a replaced `.rpy`/`.rpym` goes to `originals/`.

Reordering is the same plan with the new order.

- **Letter case.** Keys are case-folded paths. A mod file takes the spelling of the game's existing file or folder (`www/img/Pictures/cg.png` goes to `www/img/pictures/cg.png`). Two files of one mod that differ only in case count as one path (`mod_paths()`), and the preview warns.
- **Compiled Ren'Py files.** Turning on `x.rpy` keeps the game's `x.rpyc` in `originals/`. A file at `x.rpyc` while `x.rpy` is deployed is the game's compile of the mod script; turning the mod off moves it to the trash and puts the game's own file back.
- A mod file where the game has a folder, or a mod folder where the game has a file, raises `ModPathConflict`.
- Folders a deploy makes are listed in `created_dirs` and removed when they are empty after a change (`prune_created_dirs()`).

## Executor, journal and recovery

`apply_plan(root, plan, game_id=…)`:

1. `check_plan()` checks each source exists and each target is free, with the renames before it applied. A missing file raises `ModFileMissing` and nothing changes.
2. The game goes into `<data>/mod-changes.json`, then the full plan into `journal.json` (temp file, fsync, rename).
3. Renames run in order. `_rename()` never replaces an existing file.
4. `state.json` is written last, with `change` set to the plan's id. Then the journal, the list entry and the trash go.
5. On an error, the done steps are undone in reverse order and `ModError` names the path. A Windows lock (winerror 5, 32, 33) says the file is in use.

At start, `ApiBase._recover_mod_changes()` checks for `mod-changes.json`. If present, it loads the mod engine and runs `recover_pending_changes()` for the listed games before the API is ready. Archive installation loads the same engine when an install starts. When `state.json` already carries the journal's change id, the change finished and only the journal is removed. Otherwise the done renames are undone (a step whose source is gone and whose target exists was done). A drive that is not mounted keeps its record. Each repaired game becomes a notice; `take_mod_notices()` hands them to `App.vue`, which shows a toast with **Review mods**.

`get_game_mods()` and every change also repair a leftover journal first.

## Adding a mod

1. `inspect_mod_source(game_id, {kind, path, password?, job_id?})` runs on the mod job thread: `stage_archive()` extracts with `core.archive_install.extract_archive()` (format checks, link and path safety, free space check, password, and drive-limited filename handling via `core/drive_names.py` — probing staging once, mapping zip/tar names with `NameMapper` and ` (n)` collision suffixes, passing `-aou` to 7-Zip on Windows, and stopping Linux `.7z`/`.rar` installs early when the game's drive rejects an entry name) or `stage_folder()` copies with `copy_tree_parallel()`. Cancel deletes staging.
2. `detect_mod_root()` scores each folder of the mod down to 3 levels: the share of its entries whose name exists in the game folder, ignoring case. Readmes and notes (`DOC_EXTENSIONS`) are left out of the score. Engine rules: a folder of only Ren'Py files maps to `game/`; a folder with `js/`, `img/`, `data/` or `audio/` maps to `www/` when the game has `www/`. A deeper folder that puts every file at the same place as a shallower one is dropped. The best candidate is clear when it scores at least 0.5 and 0.25 more than the next one. With no candidate and a program file (`.exe`, `.msi`, `.bat`, `.cmd`, `.sh`) at the top, the mod is "not a drop-in mod" and cannot be added.
3. `build_preview()` counts new files, replaced game files, and files that enabled mods also give, and lists case duplicates and `.rpyc` files whose source the game has. `get_mod_preview()` counts again for another mod folder or target.
4. `add_game_mod()` renames the chosen folder to `mods/<id>/`, deletes the rest of staging and adds the mod last, off. With `enable` it then turns it on. `discard_mod_source()` deletes staging.

"Made for" is the game's installed version, or the thread version saved with a mod download. When an update check gave the installed version its words ("0.6" became "0.6 Part 1", `games.f95_full_version`), a mod made for "0.6" is shown as made for "0.6 Part 1" while that version is installed (`follow_renamed_version()`). The state file keeps "0.6", so the next release still warns.

### Source hash, recipe and format check

- A mod added from a file records `source_size`, `source_sha256` (computed while staging, job action `check`, "Checking file…") and `source_root` (the archive folder that became the mod root) in its `state.json` entry. A mod from a folder has none of them. `mods_payload()` returns `has_source_hash`.
- A mod added by an install recipe records `recipe` (`id`, `name`); the Mods tab shows the recipe name.
- `state_from_json()` raises `ModStateDamaged` for a `format` above `STATE_FORMAT` (a newer wLib wrote it): nothing is changed. Older wLib ignores the new keys.

### Install recipes

The Recipes section of the Mods tab applies, makes, imports, exports and deletes install recipes. Recipes reuse the staging, preview and mod change code above; see "Install recipes" in `docs/backend.md`.

## Bridge and busy rules

`get_game_mods`, `mark_game_mods_seen`, `get_game_mod_status`, `cancel_game_mod_job`, `inspect_mod_source`, `get_mod_preview`, `discard_mod_source`, `add_game_mod`, `set_game_mod_enabled`, `set_game_mod_order`, `update_game_mod`, `remove_game_mod`, `restore_mods_after_update`, `take_mod_notices` (`core/api_mixins/mods.py`), and `start_mod_download`, `open_mod_download_in_browser` (`core/api_mixins/downloads.py`).

- Every method takes a game id and resolves the folder from the stored executable. A wishlisted game returns "Mods are only for installed games."
- One mod job per game runs on a daemon thread (`_mod_jobs`, guarded by `_status_lock`); the tab polls `get_game_mod_status()` and the `wlib-mods-changed` event reloads it.
- A running mod job is a busy reason in `_game_files_busy_reason()`: "Mods are being changed for this game. Wait for it to finish." Launch, update install, move, uninstall, mod tools and save restore refuse meanwhile.
- A mod change refuses while the game runs ("Close the game before changing its mods.") or while any other busy reason holds. Reading a mod into the preview (`inspect`) and "Add mod" without turning it on do not need the game closed.
- `update_game_mod` (name, "Made for") changes no game file and only refuses during a mod job.
- `remove_game_mod` always works: deployed files of the mod that are gone are skipped, and the game's files come back.

## After a game update

See [backend.md](backend.md), "`core/archive_install.py` (Install From Archive)", for where these steps sit in the install. When an update replaces the folder of the default executable:

1. After extraction and before turning mods off, `rpgm_plugins.save_added_entries()` saves the current `js/plugins.js` entries of any RPG Maker plugins wLib added (so settings changed by hand, including in a `plugins.js` provided by an enabled mod, come back with **Add again**). Any error is logged and never stops the update.
2. `turn_off_for_update()` turns all mods off in the previous install (journaled), so save carry-over and the new version see the game's own files. Its state already keeps the mods that were on as `restore_set`.
3. `changed_mod_files()`: for each mod that was on, the game files it replaced are compared with the new version (size, then SHA-256). A different or missing file goes into the mod's note as `changed`.
4. After the library row is updated, `move_mods_folder()` moves `.wlib-mods` into the folder of the new default executable: a rename on the same drive, else a copy to `.wlib-mods-partial`, a rename and a delete. For an in-place update it moves out of the `<destination>.wlib-old-*` backup.
5. `finish_update()` writes the new state: all mods off, `restore_set` = the mods that were on, a note on each of them and `badge` set.
6. `add_carried_mod()` copies the files that the user added to the previous version by hand into a new mod (see "List of installed files" and "Files added by hand" in [backend.md](backend.md)). The mod is named "Added files from <version>" (`carried_mod_name()`), is last in the list, off, and part of `restore_set`. A file that the new version has with the same content is left out; one with other content goes into the note as `changed`. This also runs for a game that had no mods. The next update carries this mod like any other, and files added since then become a second one. An error removes the partial copy, and the previous folder is kept.
7. If a step fails or is cancelled before the library row is updated, `undo_update()` turns the earlier set on again in the previous install. If the move fails, the update stays, the earlier set is turned on in the previous folder and that folder is kept.

`core/game_mods_staging.py` holds `stage_archive()` and `stage_folder()`, apart from `core/game_mods.py`, because they use the archive-install extractor and the archive install uses `core/game_mods.py`.

An update of an additional launch target in another folder does not touch the mods. "Turn the same mods on" (`restore_mods_after_update`) turns `restore_set` on in list order; when one of those mods has changed files, the first call returns `error_code: "mods_changed_files"` with their names and the tab asks first.

## Mod downloads

- **Get mod from thread** (Mods tab, for a game with a thread the build picker supports) opens the build picker in mod mode (`useUpdateDownloads().open(game, null, "", "mod")`). `pickerBuilds()` in `ui/src/utils/updateDownloads.ts` lists builds of kind `extra` or `patch` and builds under an Extras, Bonus, Mods or Translations heading, never `old` builds. It preselects nothing and has no RPDL section. A chosen patch shows that it can also be a game update patch. An empty list says "This thread lists no mods or extras." The parser reads more add-ons as `extra`: mods, cheats, walkthroughs, guides, galleries, unlockers, save files, soundtracks, art books, DLC, and uncensor, decensor and translation patches (`classify_build()` in `core/download_links.py`).
- **Additional files** in the game picker: for an installed game, "Download update" lists the thread's extras under a collapsed "Additional files" section. Each row's Download starts the same mod download as "Get mod from thread" (`startModDownload`), and Open in browser the same mod browser row; the picker stays open, so the user can also start the game download. A wishlisted game shows "Install the game first to add mods." instead. "Download selected" never downloads extras.
- **Download** calls `start_mod_download`; **Open in browser** calls `open_mod_download_in_browser`, which adds a mod browser row also for an installed game. "Choose another" on a mod job or row opens the picker in mod mode again.
- **Queue rule**: one unfinished game download per game, plus one unfinished mod download per build. A ready mod download stays beside game downloads. See [backend.md](backend.md), "Download queue".
- **Ready**: a mod download offers **Add as mod** (row, "Ready to install" and notification), never the install dialog, and unfinished mod downloads do not stop the install dialog from opening for a game download (`shouldAutoOpen()`, `jobForGame()` in `ui/src/utils/downloadQueue.ts`). **Add as mod** opens the Mods tab with the archive's preview; "Made for" is the job's thread version. After the mod is added the job leaves the queue: a file wLib downloaded is deleted, a browser row's file stays.
- **Browser rows** match a file by the build label, not the game title, and ask "Is <file> the mod <label> for <game>?" when unclear. They never ask about a file named as the game itself (its guessed title equals the game title, as update offers read it): that file stays a game update offer. A ready mod row that loses its file goes away when an unfinished download of the same build exists; otherwise it waits again.
- **Detection**: an archive in the browser downloads folder that was added as a mod is recorded as handled and is not offered as the game's update until the file changes.

## Tests

- `tests/test_game_mods.py`: state files, planner, case, Ren'Py rule, executor failures at each step, recovery.
- `tests/test_game_mods_add.py`: staging, root detection, preview, confirm, remove.
- `tests/test_api_game_mods.py`: bridge, busy rules, startup recovery, scan skip.
- `tests/test_mod_downloads.py` (queue rule), mod tests in `tests/test_api_update_downloads.py` (mod rows, matching) and `tests/test_api_game_mods.py` (Add as mod, handled archives).
- `tests/test_game_mods_update.py`: updates into a new folder, in place, onto another drive, of another launch target, and failures in save carry-over, cancel and the move.
- `tests/test_added_files.py` (the list, the comparison, the skip rules, `tool_writes()`) and `tests/test_api_added_files.py` (`get_added_game_files()`, `keep_added_files`).
- `ui/src/utils/addedFiles.test.ts` and `tests/added_files_ui_check.js` (Playwright, Vite mocks: `wlib-mock-added-files` = `files`, `one`, `mixed`, `no-list`, `unavailable`, `slow` or `error`).
- `ui/src/utils/gameMods.test.ts` and `tests/game_mods_ui_check.js` (Playwright, Vite mocks: `wlib-mock-mods` = `demo`, `updated`, `added` or `added-only`, `wlib-mock-mod-preview` = `clear`, `unclear` or `patcher`, `wlib-mock-mod-notices` = `repaired`, `wlib-mock-install-mods` = the number of mods an update turned off, `wlib-mock-thread-mods` = `extras` for a thread with mod builds).

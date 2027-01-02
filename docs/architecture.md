# Architecture Overview

wLib uses the same Vue frontend, Python backend, and Qt WebEngine desktop shell on Linux and Windows. Host-specific paths and launcher capabilities are resolved in `core/host_platform.py`.

## High-Level System Diagram

The diagrams show areas, not files. The [module map](#backend-module-map) lists the files of each area.

**Inside wLib:** the page calls Python through the bridge, and Python sends events back.

```mermaid
flowchart TD
    classDef ui fill:#2f8f63,stroke:#333,color:#fff;
    classDef py fill:#336791,stroke:#333,color:#fff;
    classDef disk fill:#b9630a,stroke:#333,color:#fff;

    subgraph WINDOW["Window (Qt WebEngine)"]
        UI["Vue 3 pages"]:::ui
        APITS["ui/src/services/api.ts"]:::ui
    end

    subgraph APP["Python process"]
        BRIDGE["Bridge<br>core/api.py, core/api_mixins/"]:::py
        BG["Tray and background checks"]:::py
        FEATURES["Features<br>library, sources, Discover,<br>downloads, saves, mods,<br>storage, launching, sync"]:::py
        EVENTS["UI events<br>core/ui_events.py"]:::py
    end

    DB[("wlib.db")]:::disk
    CATDB[("catalog.db and<br>Discover index")]:::disk
    FOLDERS[("Game folders and<br>save backups")]:::disk

    UI <--> APITS
    APITS <-->|pywebview bridge| BRIDGE
    BRIDGE --> FEATURES
    BG --> FEATURES
    FEATURES --> EVENTS
    EVENTS -->|window events| UI
    FEATURES <--> DB
    FEATURES <--> CATDB
    FEATURES <--> FOLDERS
```

**Around wLib:** the other processes and services that each area uses.

```mermaid
flowchart LR
    classDef py fill:#336791,stroke:#333,color:#fff;
    classDef proc fill:#7d3c98,stroke:#333,color:#fff;
    classDef ext fill:#5f6a6a,stroke:#333,color:#fff;

    LAUNCH["Launching"]:::py --> GAMES["Games<br>native, Wine, Proton, EasyRPG"]:::proc
    LAUNCH --> PLAYER["Web game player"]:::proc
    STEAM["Steam launch runner<br>(Linux)"]:::proc --> GAMES
    STEAM -->|asks before a start| SERVER["Extension server<br>127.0.0.1:8183"]:::py

    UPD["Sources and<br>update checks"]:::py -->|pages that need a sign-in| SERVER
    SERVER <-->|HTTP, WebSocket| EXT["Browser extension"]:::ext
    EXT -->|the user's browser| SITES["Game sites"]:::ext
    UPD -->|paced HTTP| SITES

    DL["Downloads"]:::py --> HOSTS["File hosts"]:::ext
    DL <-->|JSON lines| TORRENT["Torrent helper"]:::proc
    TORRENT <--> PEERS["Torrent peers"]:::ext
    DL --> SIGNIN["DLsite sign-in window"]:::proc

    CAT["Catalog and Discover"]:::py -->|manifest, snapshot, patches, packages| R2["Cloudflare R2"]:::ext
    SYNC["Sync"]:::py <--> CLOUD["Sync folder, Dropbox,<br>Google Drive"]:::ext
    SELF["wLib updates and tools"]:::py --> GITHUB["GitHub"]:::ext
```

Blue: the wLib process. Purple: a separate process. Gray: outside wLib.

### Separate processes

`main.py` starts all of these. It handles the option before it imports the API, Qt or the server.

| Option | Process | Loads |
|---|---|---|
| (none) | The app | Everything |
| `--torrent-helper` | Torrent engine, `core/downloads/torrent_helper.py` | `libtorrent`; not the API, the database or Qt. A crash there cannot take the app down |
| `--play-web` | Built-in web game player, `core/web_player.py` | Its own window; not the API, the database or the extension server |
| `--dlsite-sign-in` | DLsite sign-in window, `core/dlsite_login.py` | An off-the-record browser profile. It writes the session as one JSON line and exits |
| `--launch <game id>` | Steam launch runner (Linux), `core/steam_runner.py` | The database, but no window. It asks a running wLib before it starts the game |
| `--apply-update` | Update helper of the Windows portable build, `core/app_update.py` | No window. It replaces wLib's own files in the install folder after wLib exits |

A move of the data folder also runs on its own, between two starts of wLib (`core/data_folder_start.py`).

How each one gets its language is in [Localization](localization.md#the-language-in-use).

## Backend Module Map

Files are in `core/` unless a path is shown. The bridge method of a feature is in the module of the same name in `core/api_mixins/`; the table names a mixin only when that is not obvious.

### App, bridge and window

| Area | Modules |
|---|---|
| Start and bridge | `main.py`, `api.py`, `api_mixins/` (`base.py` shared helpers, `types.py`), `bridge_exposure.py` (names hidden from JavaScript), `app_version.py`, `host_platform.py` (paths, capabilities, host commands) |
| Database | `database.py` (schema, migrations, CRUD), `iso_times.py` (local times with UTC offset) |
| One process per data folder | `instance_lock.py`, `exit_watchdog.py` (ends a process that does not exit) |
| Data folder | `data_folder.py`, `data_choice.py` (the saved choice), `data_folder_check.py`, `data_folder_start.py` and `data_folder_ui.py` (the step at start), `data_folder_move.py`, `data_folder_paths.py` (stored paths follow the folder) |
| Main window | `main_window.py` (show the window, run code on the GUI thread), `window_state.py`, `display_info.py`, `render_mode.py` (GPU or software), `controllers.py`, `native_drop.py` (desktop drops) |
| Qt WebEngine page | `ui_events.py` (events to the page), `page_server.py`, `page_unload.py` (may the hidden page go, and its state), `webview_threads.py`, `webview_permissions.py`, `renderer_network_guard.py`, `smooth_scrolling.py` (gliding, a flag at start) |
| Closing and running without a window | `background.py` (connects the parts below for `Api`), `app_close.py` (what a close does), `running_work.py` (what runs right now), `tray.py`, `keep_awake.py`, `api_mixins/closing.py` (the question) |
| Working all day | `background_schedule.py` (the thread with the automatic checks), `update_frequency.py`, `api_mixins/schedule.py` (the jobs of the thread), `login_entry.py` and `api_mixins/login.py` (start at login) |
| Notifications | `desktop_notify.py`, `download_notifications.py` |
| Updates of wLib itself | `app_update.py` (pure steps), `api_mixins/app_update.py` |
| Diagnostics and logs | `app_log.py`, `diagnostics.py` |
| Language ([Localization](localization.md)) | `messages.py` (messages: English text that knows its name, and the records of saved ones), `i18n.py` (the language in use, `shown()` for all that leaves Python), `translation_files.py` (the files in `locales/`, their check and the plural forms), `api_mixins/language.py` |

### Library

| Area | Modules |
|---|---|
| First library list | `first_library.py` (built while the window loads) |
| Game details | `ownership.py` (owned, wishlisted, installed), `manual_details.py`, `thread_details.py`, `personal_bookmarks.py`, `series.py`, `f95_rating.py`, `game_attachments.py`, `user_screenshots.py` (the user's own screenshot files and links) |
| Covers and artwork | `game_covers.py`, `cover_cards.py` (small copies of animated and large covers), `webp_anim.py`, `image_validation.py` (shared file type and size checks), `artwork.py` (content classes, duplicates, the checked `/artwork/` image path, memory-only cache), `gallery_choice.py` |
| Tags | `source_tags.py` and `api_mixins/tag_policy.py` (tag policy and edits), `f95_tags.py` (merge with the user's changes), `tag_keys.py` (compare spellings) |
| Adding and finding games | `add_game_lookup.py` (the Add game input), `game_scan.py` (folder scan), `folder_pattern.py` (folder pattern of an import), `game_match.py` (match folder names), `match_selection.py`, `match_review.py` (background review of unlinked games) |
| Play data and Stats | `play_history.py` (history of removed games, combining two copies of play data), `play_stats.py` (the numbers and badges, pure) |

### Sources, catalog and Discover

| Area | Modules |
|---|---|
| Source providers | `sources/`: `registry.py` (providers and capabilities), `identity.py` (game identities and source use), `state.py`, `legacy_state.py` and `state_storage.py` (version and status), `checkers.py` and `f95_checks.py` (update checks, with `VndbChecker` and `SteamChecker` for live values), `health.py` and `issues.py` (failures and source problems), `game_sources.py` |
| Field values | `sources/`: `service.py`, `resolve.py`, `selection.py` (which source wins), `fields.py`, `field_state.py`, `evidence.py`, `evidence_storage.py`, `preferences.py`. Beside it: `field_evidence.py`, `metadata_preferences.py`, `metadata_locks.py` |
| Tracked version and status | `sources/tracking.py`, `tracking_policy.py`, `versions.py` (version comparison, shared with the UI) |
| Which sites may be used | `source_choices.py` (the user's choices), `network_policy.py` (checks each request, **Local only**) |
| F95Zone | `scraper.py` (paced requests, page parsing), `f95zone.py`, `f95_lists.py` (Watched and Bookmarked lists) |
| LewdCorner | `lewdcorner.py`, `lewdcorner_updates.py`, `lewdcorner_plus.py` |
| VNDB and Steam | `vndb.py` (VNDB kana API, values and development status), `vndb_text.py` (text and tag rules shared with the catalog builder), `steam_store.py` (Steam `GetItems`, values and tags) |
| DLsite and Ryuugames | `dlsite_login.py` (sign-in window), `dlsite_account.py` (session and requests), `dlsite_purchases.py` and `dlsite_import.py` (purchase read and import), `ryuugames.py` (live versions and post downloads) |
| Game changelogs | `changelog.py` |
| Catalog | `catalog.py` (download and read), `catalog_format.py` (contract with the builder), `catalog_packages.py` (optional data), `catalog_updates.py` (updates found in the catalog), `game_lookup.py`, `store_links.py` |
| Discover | `catalog_discover.py` (the index), `discover_languages.py` (one name for every spelling of a language, pure), `recommendations.py` ("For you", pure), `discover_taste.py`, `discover_hidden.py`, `discover_searches.py`, `discover_seen.py` |
| Browser extension | `extension_server.py`, `extension_bridge.py` (page loads through the browser), `extension_ws.py`, `extension_pairing.py` (which extensions may connect), `page_marks.py` (icons and tag colors on forum pages), `browsers.py` (installed browsers) |

### Downloads and installs

| Area | Modules |
|---|---|
| Finding a download | `update_downloads.py`, `download_links.py` (mirrors in a thread), `download_policy.py` (the user's order), `download_ranking.py` |
| Queue | `downloads/`: `queue.py` (one ordered queue, slots, holds and retries), `workers.py`, `queue_settings.py`, `pacing.py` (the shared speed limit), `failures.py`, `roots.py` (download folders). Beside it: `power.py` (battery state) |
| File hosts | `downloads/`: `manager.py`, `transfer.py`, `network.py`, `accounts.py`, `credentials.py`, `hosts/` (one module per host) |
| Torrents | `downloads/`: `torrents.py` (supervises the helper), `torrent_helper.py`, `torrent_settings.py`, `seeding.py`, `torrent_export.py`, `bencode.py`, `rpdl_match.py` |
| Archives and single game files | `archive_install.py`, `archive_formats.py` (the accepted types), `single_file.py` (hints that one file may not be the whole game), `archive_volumes.py` (multi-part archives), `unpack_memory.py`, `drive_names.py` (file names a drive allows), `install_prefixes.py` (a Wine prefix inside the game folder), `added_files.py` (files the user added by hand) |

### Game files, saves, mods and storage

| Area | Modules |
|---|---|
| Uninstall, move, import copies, parts | `game_files.py`, `game_parts.py` (seasons and episodes) |
| Storage page | `storage_usage.py` (the scan), `storage_cleanup.py`, `filesystems.py` |
| Saves | `game_saves.py`, `web_storage.py`, `save_backup_folder.py`, `save_backup_move.py`, `rpgm_saves.py`, `rgss_saves.py`, `ruby_marshal.py`, `lzstring.py`, `_save_io.py` |
| Mods and recipes | `game_mods.py`, `game_mods_staging.py`, `recipes.py`, `recipe_apply.py` ([Game Mods](game-mods.md)) |
| Engine tools | `game_tools.py`, `renpy_tools.py`, `rpgm_tools.py`, `rpgm_plugins.py`, `rpgm_plugin_shelf.py`, `rgss_tools.py`, `unity_tools.py`, `unity_decensor.py`, `unity_decensor_scan.py` |

### Launching

| Area | Modules |
|---|---|
| Start and track a game | `launcher.py` (command and process), `game_launch.py` (tracked launch and play sessions), `game_run_lock.py`, `launch_commands.py` (before and after), `nwjs_compat.py`, `wine_process_names.py` |
| Sandbox | `game_sandbox.py` |
| Wine and Proton (Linux) | `umu.py`, `umu_launch_wrapper.py`, `host_jobs.py` (installers that can be cancelled), `api_mixins/runtimes.py`, `api_mixins/rpgm_runtime.py` |
| Other runners | `rpgmaker_runner.py`, `runner_scripts.py`, `nwjs_versions.py` and `nwjs_downloads.py` (Linux), `easyrpg.py`, `locale_emulator.py` (Windows) |
| Display (Linux) | `gamescope.py`, `game_native_size.py`, `display_server.py` |
| Built-in web player | `web_launch.py`, `web_player.py`, `web_variables.py`, `web_variables_pane.py`, `web_video.py`, `api_mixins/web_media.py` |
| Steam (Linux) | `steam_env.py`, `steam_shortcuts.py`, `steam_sync.py` (keeps the shortcuts up to date), `steam_script.py` (what a shortcut starts), `steam_runner.py` |

### Backup, sync and import

| Area | Modules |
|---|---|
| Backup and sync | `library_backup.py`, `backup_format.py`, `library_sync.py` (folder, Dropbox, Google Drive) |
| Own covers in the sync location | `own_covers.py` (rules, names, encryption), `cover_sync.py` (the worker), `cover_store.py` (the files in the location), `cover_paths.py` (paths in cover links), `cover_links.py` |
| Import from other apps | `external_import.py`, `litedb.py`, `gamelist_hyperfile.py` |

### How sources work together

F95Zone, LewdCorner, DLsite, VNDB, Ryuugames, Steam, itch.io and Anime-Sharing are source providers. VNDB and Steam also read their values live during update checks (`live_values`; VNDB also `dev_status`), at most once per game link in 20 hours. itch.io and Anime-Sharing values come only from the catalog. `game_identities()` reads a game's own identities. `sources_in_use()` applies per-game choices (an own link turned off, a site turned off in Settings with `sources_off`), and `has_version_source()` decides whether a game can be checked. Each provider with builds reads its own build picker site (`read_builds()`). An own LC thread is used unless it is turned off in Sources. **Find LewdCorner threads** controls discovery and LC catalog-group matches. `check_game_for_updates(game_id)` and bulk checks use the registered version checkers. F95 and LC identities live in the legacy thread columns. Provider state lives in `game_source_state`, with version and status also written to the legacy columns that older wLib, backups and sync read. [Backend Systems](backend.md#coresources-source-provider-registry-and-field-resolver)

See [Backend Systems](backend.md) for runtime behavior and [Database & Schema](database.md) for persistence.

## Tech Stack Overview

- **Backend Environment**: Python 3.12
- **Desktop Window Manager**: PyWebView with Qt WebEngine on Linux and Windows (Windows releases bundle PyQt6)
- **Frontend Framework**: Vue 3 (Composition API) + TypeScript + Vite + TailwindCSS
- **Database**: SQLite3 (Local file-based database)
- **F95 Requests**: Python urllib with TLS verification, batch version checks, HTML metadata parsing, and an optional browser-extension fallback for challenged or login-gated pages
- **Game Catalog**: Optional read-only SQLite snapshot downloaded from Cloudflare R2, used for store-page metadata and catalog-backed version checks
- **Packaging**: PyInstaller and release scripts for Linux AppImage/tar.gz/DEB/RPM/AUR/Flatpak, a source-built Nix flake, plus Windows x64 portable ZIP and per-user MSI

## Platform Paths

`core/host_platform.py` owns the default locations used by the database, scraper, extension sync, and diagnostics.

There are two folders. The **base folder** (`get_base_data_dir()`) is the platform default in the table below. The **data folder** (`get_data_dir()`) is the same folder until the user chooses another one in Settings → Advanced or in the Windows setup; then every row below moves there, except the rows marked "base folder". `<data dir>` in these docs means the data folder. See [Data folder](backend.md#data-folder).

| Resource | Linux default | Windows default |
|----------|---------------|-----------------|
| App data | `~/.local/share/wLib` | `%LOCALAPPDATA%\wLib` |
| Database | `~/.local/share/wLib/wlib.db` | `%LOCALAPPDATA%\wLib\wlib.db` |
| Data folder choice (base folder, device-local): `{version, path, move, created}`; no file means the base folder | `~/.local/share/wLib/data-location.json` | `%LOCALAPPDATA%\wLib\data-location.json` |
| Data folder move in progress and its result (base folder, device-local, removed after the user read the result) | `~/.local/share/wLib/data-move.json` + `data-move-files.txt` | `%LOCALAPPDATA%\wLib\data-move.json` + `data-move-files.txt` |
| Lock between a data folder move and Steam launches (base folder) | `~/.local/share/wLib/.wlib-data-use.lock` | `%LOCALAPPDATA%\wLib\.wlib-data-use.lock` |
| Proof files of a data folder move, in the old and the new folder until the old copy is deleted | `.wlib-move-<token>` | `.wlib-move-<token>` |
| Steam launch script and shortcut pictures (base folder) | `~/.local/share/wLib/steam/` | Unavailable (Linux only) |
| Launcher logs (base folder) | `~/.local/share/wLib/wlib-launch.log`, `appimage-launch.log` | Unavailable |
| Browser extension copies (base folder: browsers load the unpacked extension from there) | `~/.local/share/wLib/extension/` | `%LOCALAPPDATA%\wLib\extension` |
| PyWebView storage | `~/.local/share/wLib/webview/` | `%LOCALAPPDATA%\wLib\webview` |
| Cache root (Windows: base folder, because Qt writes its caches there itself) | `~/.cache` | `%LOCALAPPDATA%\wLib\cache` |
| WebView page cache (packaged builds, device-local) and the `.webview-cache-version` marker beside it | `~/.cache/wlib-bin/QtWebEngine/pywebview/` + `../.webview-cache-version` | `%LOCALAPPDATA%\wLib\cache\QtWebEngine\pywebview\` + `..\.webview-cache-version` |
| Renderer diagnostics | `~/.local/share/wLib/renderer-diagnostics.log` | `%LOCALAPPDATA%\wLib\renderer-diagnostics.log` |
| GPU crash guard (device-local; written by wLib only while its window renders with the GPU) | `~/.local/share/wLib/.gpu_crash_guard` | `%LOCALAPPDATA%\wLib\.gpu_crash_guard` |
| App log | `~/.local/share/wLib/logs/wlib.log` | `%LOCALAPPDATA%\wLib\logs\wlib.log` |
| Game catalog cache | `~/.local/share/wLib/catalog.db` + `catalog.json` | `%LOCALAPPDATA%\wLib\catalog.db` + `catalog.json` |
| Optional catalog data (device-local, off by default; `<kind>-<sha256>.db` and `packages.json`, temporary `.package-*` downloads) | `~/.local/share/wLib/catalog-packages/` | `%LOCALAPPDATA%\wLib\catalog-packages\` |
| Local covers (device-local; shared only with "Sync your own covers") | `~/.local/share/wLib/covers/` | `%LOCALAPPDATA%\wLib\covers\` |
| Local covers of games that a sync removed | `~/.local/share/wLib/covers/held/` | `%LOCALAPPDATA%\wLib\covers\held\` |
| Remote cover cache | `~/.local/share/wLib/covers/cache/` | `%LOCALAPPDATA%\wLib\covers\cache\` |
| Generated small copies of covers (device-local; animated covers, and static ones wider than 640 px) | `~/.local/share/wLib/covers/cards/` | `%LOCALAPPDATA%\wLib\covers\cards\` |
| Sandbox storage | `~/.local/share/wLib/sandbox/<game id>/` | `%LOCALAPPDATA%\wLib\sandbox\<game id>\` |
| Save backups, with hidden `.<name>.info.json` / `.<name>.source.json` notes | `~/.local/share/wLib/save-backups/<game id>/` | `%LOCALAPPDATA%\wLib\save-backups\<game id>\` |
| Save backups in a chosen folder (setting "Save backup folder", device-local) | `<chosen folder>/wLib save backups/<computer name>-<8 hex digits>/<game id> - <title>/` | The same below the chosen folder |
| PDF, TXT and MD attachments | `~/.local/share/wLib/attachments/<game id>/` | `%LOCALAPPDATA%\wLib\attachments\<game id>\` |
| Screenshots that the user added (device-local), each with a small still copy `<name>.thumb.webp` | `~/.local/share/wLib/attachments/<game id>/screenshots/` | `%LOCALAPPDATA%\wLib\attachments\<game id>\screenshots\` |
| Downloaded umu-launcher | `~/.local/share/wLib/umu/umu-run` | Unavailable (Linux only) |
| BepInEx builds, Unity base libraries and Unity decensor pack archives (device-local download cache) | `~/.local/share/wLib/bepinex-cache/` | `%LOCALAPPDATA%\wLib\bepinex-cache\` |
| Database copies made before a schema update (last three) | `~/.local/share/wLib/db-backups/` | `%LOCALAPPDATA%\wLib\db-backups\` |
| Pictures of own covers in a sync folder (only with "Sync your own covers" on) | `<sync folder>/wlib-covers/` | `<sync folder>\wlib-covers\` |
| Sync snapshots (last five) | `~/.local/share/wLib/sync/snapshots/` | `%LOCALAPPDATA%\wLib\sync\snapshots\` |
| Sandboxes of removed games (30 days) | `~/.local/share/wLib/sandbox/removed/` | `%LOCALAPPDATA%\wLib\sandbox\removed\` |
| Built-in player profiles, including removed games for 30 days | `~/.local/share/wLib/web-player/` | `%LOCALAPPDATA%\wLib\web-player\` |
| Built-in player video scan cache | `~/.local/share/wLib/web-video-scan/` | `%LOCALAPPDATA%\wLib\web-video-scan\` |
| In-app download staging (default) | `~/.local/share/wLib/downloads/` | `%LOCALAPPDATA%\wLib\downloads\` |
| In-app download staging (custom folder) | `<in_app_download_folder>/wLib downloads/` | `<in_app_download_folder>\wLib downloads\` |
| Torrent data, resume and seeding state | `<download root>/torrents/` (default `~/.local/share/wLib/downloads/torrents/`) | `<download root>\torrents\` (default `%LOCALAPPDATA%\wLib\downloads\torrents\`) |
| Allowed extension token hashes | `~/.local/share/wLib/extension-pairing.json` | `%LOCALAPPDATA%\wLib\extension-pairing.json` |
| Uninstall and move job records (device-local, never exported or synced) | `~/.local/share/wLib/game-file-jobs.json` | `%LOCALAPPDATA%\wLib\game-file-jobs.json` |
| Game mods: mod list, mod files and replaced game files (device-local, never exported or synced) | `<game folder>/.wlib-mods/` (folder of the default executable) | `<game folder>\.wlib-mods\` |
| List of the files that came with an install: path, size and date (`core/added_files.py`; device-local, never exported or synced) | `<install folder>/.wlib-files.json` | `<install folder>\.wlib-files.json` |
| EasyRPG Player copy that wLib installed, one folder per pinned version (device-local download cache) | `~/.local/share/wLib/easyrpg/<version>/easyrpg-player` | `%LOCALAPPDATA%\wLib\easyrpg\<version>\Player.exe` |
| Scripts and package file for the RPG Maker Linux runner: `loader.js`, `start.js` and `package.json`, written again when they change (device-local). NW.js versions are in the runner's own folder: `<runner>/nwjs/nwjs/nwjs/` | `~/.local/share/wLib/runner-scripts/` | Unavailable (Linux only) |
| NW.js profile of each version that is older than the newest one that is installed or used the shared profile, and `shared-version`, the note of that newest one (device-local, never exported or synced; a sandboxed game has the profile in its own home and the note in its sandbox folder) | `~/.config/wLib/nwjs-profiles/<version>/`, `~/.config/wLib/nwjs-profiles/shared-version` | Unavailable (Linux only) |
| Install recipes, one `<recipe id>.json` each (device-local, never exported or synced) | `~/.local/share/wLib/recipes/` | `%LOCALAPPDATA%\wLib\recipes\` |
| RPG Maker plugin shelf (`shelf.json` and `files/<sha256>.js`) and per-game added plugin records (device-local, never exported or synced) | `~/.local/share/wLib/rpgm-plugins/` | `%LOCALAPPDATA%\wLib\rpgm-plugins\` |
| Mod changes in progress, for recovery at start (device-local, never exported or synced) | `~/.local/share/wLib/mod-changes.json` | `%LOCALAPPDATA%\wLib\mod-changes.json` |
| Main window size and maximized state (device-local, never exported or synced) | `~/.local/share/wLib/window-state.json` | `%LOCALAPPDATA%\wLib\window-state.json` |
| Start at login (device-local; written only by the switch in Settings and, for its own entry, at start) | `~/.config/autostart/io.github.kirin_3.wLib.desktop` (Flatpak: the host's folder) | Value `wLib` in `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` |
| Marker for a restart that stays in the tray (device-local, removed at the next start) | `~/.local/share/wLib/app-update-hidden.json` | `%LOCALAPPDATA%\wLib\app-update-hidden.json` |
| In-app wLib update staging (device-local; portable ZIP, MSI and its log) | `~/.cache/wLib/app-update/` | `%LOCALAPPDATA%\wLib\cache\wLib\app-update\` |
| In-app wLib update records (device-local) | `~/.local/share/wLib/app-update-pending.json` + `app-update-result.json` | `%LOCALAPPDATA%\wLib\app-update-pending.json` + `app-update-result.json` |
| In-app wLib update download beside the install (device-local) | AppImage: `<AppImage folder>/.wlib-update-<version>.part`; deb/rpm: the Downloads folder (`XDG_DOWNLOAD_DIR`, else `~/Downloads`) | Portable: `<install folder>\.wlib-app-update\` and, until the next start, `<install folder>\.wlib-app-old-<pid>\` |

Attachment copies are limited to PDF, TXT and MD. PDF files must start with `%PDF-`; text files must contain no NUL in their first 8 KiB. The bridge exposes `browse_attachment_file` and reports rejected types as `unsupported_attachment`.

The in-app wLib update files are device-local: backup, import and sync never read or write them, and wLib removes the ones no pending update names at start (see [Backend Systems](backend.md), "App updates"). Game mod folders and `mod-changes.json` are device-local too (see [Game Mods](game-mods.md)). The generated cover copies, player profiles and scan cache, in-app download staging and torrent data, the `in_app_download_folder` and `download_roots` settings, and the extension pairing file are device-local and are not exported or synced. Torrent files and resume data can contain tracker credentials. See [Backend Systems](backend.md) for their lifecycle and [the privacy policy](../PRIVACY.md) for the data included in backups and sync.

`WLIB_DATA_DIR` overrides the app-data root for both folders, so a chosen data folder is ignored, and `WLIB_CACHE_DIR` overrides the cache root. Linux also respects `XDG_DATA_HOME` and `XDG_CACHE_HOME`; an existing legacy `~/.local/share/wLib` library is retained when the configured XDG data directory does not yet exist. On Windows, a missing `LOCALAPPDATA` falls back to `~/AppData/Local/wLib`.

`game-file-jobs.json` lists each `.wlib-trash-*` folder that an uninstall or a move made outside the library folders, and each `.wlib-move-*` copy folder, with the device of each folder's parent. It also records each same-device move (game ID, old and new folder) from before its rename until its library update is saved. At start, wLib first finishes such a move when only the new folder is there (it points the game's paths at it), then deletes the recorded folders that remain and drops the records of the folders that are gone. A record whose parent folder is missing or is on another device (an offline drive, or the empty mount point of an unmounted one) stays for a later start.

MSI and portable Windows builds share the same user-data location; extracting a portable ZIP does not move the library beside the executable.

Upgrade cleanup removes legacy `browser_session/` and `playwright/` directories inside the app data root in the background. Shared caches such as `~/.cache/ms-playwright` and custom browser paths are left untouched. The legacy `playwright_browsers_path` setting is removed from the database and skipped during backup import.

## Platform Capabilities

`Api.get_platform_capabilities()` exposes host capabilities and paths through the typed frontend bridge. Windows offers Auto Detect for native `.exe`, `.bat`, `.cmd`, `.jar`, and HTML targets. Linux additionally offers Linux Native, Wine/Proton, and the optional RPG Maker Linux runner, plus runtime installers, Wayland options, and Cheat Engine injection.

The frontend hides unavailable actions, while backend guards reject unsupported runtime operations. Imported per-game Linux launch options remain stored on Windows; users select Auto detect before launching. JSON import skips global path settings written for the other OS and reports them in the inspection warnings.

On Flatpak, `core/host_platform.py` keeps game processes and external tools on the host through `flatpak-spawn --host`, with process supervision for tracked launches. Sandbox-only environment variables such as `LD_LIBRARY_PATH` are not forwarded. The same lookup and command helpers cover runner discovery, archive tools, runtime installers, and notifications.

On Linux, `core/umu.py` discovers or installs umu-launcher, checks the shared Steam Linux Runtime, and constructs Proton invocations. Proton games, Wine companion tools, Cheat Engine and prefix installers run through umu; plain Wine keeps its existing host path. Existing Proton compatibility-data folders remain in place. A small host-Python wrapper skips umu's runtime update request when its runtime is already installed; preparation in Settings performs updates separately. Sandboxed Proton launches expose the shared runtime read-only with a per-game writable working directory, and do not support Cheat Engine injection. Proton games sharing a prefix cannot run simultaneously.

Both platforms support per-game network isolation (**No internet** / `block_network`), carried across backup and sync. Linux runs network-blocked games in a private network namespace using bubblewrap (`--unshare-net` inside the sandbox, or a thin root-loopback wrapper when sandboxing is off). Windows requires Sandboxie-Plus to isolate network access. On Linux, offline Proton launches resolve runner codenames to an installed build before launching.

## Process Isolation & Communication

The app itself runs in two contexts that never directly share memory. The other processes are listed under [Separate processes](#separate-processes).

1. **Python Backend Process (`main.py`)**:
   - Manages the entire lifecycle of the application.
   - Configures SSL certificates and Qt runtime environment.
   - Installs the rotating app log under the data directory.
   - Bootstraps the local SQLite database.
   - Starts the background game-catalog refresh when the catalog is enabled.
   - Removes app-owned legacy browser data in a background thread.
   - Binds the extension server from `core/extension_server.py` and serves it on a daemon thread for the browser extension.
   - Builds the library list on a thread as soon as the database is ready (`core/first_library.py`), except for a start in the tray.
   - Starts the library sync watcher and allows a final sync push on exit.
   - Instantiates the `pywebview` window and maps a Python class object (`Api`) to the JavaScript runtime.
   - After the window's `loaded` event, starts `controller_watcher` at once, then waits for `report_first_library_load()` (up to 5 seconds) before starting `cover_cache` and `cover_cards`.
   - Decides GPU or software rendering before Qt starts and keeps the GPU crash guard (`core/render_mode.py`), on both platforms and in runs from source; Linux release launchers add GPU detection.
   - Logs Qt and browser renderer diagnostics on both platforms.

2. **TypeScript UI Context (Vue / Vite)**:
   - Runs purely inside the WebView constraint and lacks direct Node.js or native filesystem access.
   - Interacts with Python backend purely through async calls routed strictly via `window.pywebview.api`.
   - Python also sends events to the page on its own: `post_event(name, detail)` (`core/ui_events.py`; in `Api` code `self._post_ui_event()`) dispatches a window `Event` or `CustomEvent` (JSON `detail`) such as `wlib-playtime-tick` or `wlib-extension-add`, which the Vue code listens for.
   - Starts in two steps: `ui/src/main.ts` loads the styles, the error reporter and the texts of the language that the address names (`lang`), then `startApp.ts` with everything else ([Localization](localization.md#the-language-in-use)).

### UI event flow

1. A sender on any thread (game monitor, extension server request, background job) calls `post_event()`. It returns at once: it never waits for the page.
2. Before the page has loaded, the script waits in a queue (at most 200, the oldest is dropped first). The window's first `shown` event (it fires at each show) creates a `UiEventDispatcher` (a `QObject` moved to the Qt GUI thread); its `loaded` event sends the queue in order. The app itself mounts a moment after `loaded`, so the page holds these events until then (`utils/earlyEvents.ts`).
3. After that, `post_event()` emits a queued Qt signal. The dispatcher's slot runs on the GUI thread and calls `page.runJavaScript(script)` with no result callback.
4. After the window's `closed` event, events are dropped.

`window.evaluate_js()` is not used for events: it waits without a time limit until the page has run the script, so a busy, hidden or closed page stopped the sender (a game monitor missed its exit check). Only the renderer diagnostics probe in `main.py` still calls it, because it needs the result.

### Desktop drop flow

1. `native_drop.install(window)` subscribes to the main window's `shown` and `closed` events. A Qt event filter watches the library WebView and its focus proxy on the GUI thread. It checks the loopback origin against the app URL that PyWebView resolved for the window. Replacing or closing the view removes the old filter and clears pending tokens and cover stages.
2. The filter intercepts external URL drags before QtWebEngine can navigate. It accepts a copy action only. Text drags and internal drags continue to the page. Qt decodes Unicode and escaped file names. The whole batch is refused for a remote URL, network share, relative path or more than 64 distinct items.
3. The receiver keeps absolute local paths under random, single-use tokens for up to 120 seconds (16 pending). It immediately posts `wlib-native-drop` through `ui_events.post_event()`. The event carries the capture time, token and base names. Kind hints are empty until the bridge checks the files. Refusals have no token.
4. The UI chooses the active surface before filesystem access. The bridge worker validates the entire batch and returns one path for the chosen workflow or a staged preview. The UI discards late answers after a change of editor or draft. See [desktop drops](backend.md#desktop-drops-coreapi_mixinsnative_droppy).

The web game player is its own process (`core/web_player.py`) and never imports the receiver. In a normal browser (mock mode) the page only stops the browser from opening a dropped file; mocks model the event with `window.__wlibMockNativeDrop()`.

The same dispatcher keeps the page's visibility in step with minimize. KDE Wayland reports a minimized window only as not exposed (the Qt window state stays normal), and Chromium then keeps the page `visible`, so animations and timers ran on. An event filter on the native window and its `QWindow` checks each `WindowStateChange` and `Expose` and calls `page.setVisible(False)` while the window is minimized, hidden (in the tray) or (on Wayland only) not exposed, and `setVisible(True)` first on restore. `Show` and `Hide` of the window start the same check. On X11 the page was already hidden; the call changes nothing there. After 60 s hidden, and only while the UI reports no running user work, the page is frozen (`setLifecycleState(Frozen)`; about 30-36 MiB less renderer memory, design D6). Events posted to a frozen page are held and sent as soon as the page is Active again (wLib sets it Active before visible on restore; on Windows Qt does it first).

**A page in the tray is unloaded.** Ten minutes after the window was hidden (hidden, not minimized), wLib sets a frozen page to `Discarded`, which ends its process, and asks again every minute while it may not:

- The page says that it may go and what it needs to come back: `report_page_state()`, every 3 s while it is hidden and once more when it freezes ([rules](frontend.md#a-page-that-was-unloaded)). No answer means no. A page that froze while a request had no answer yet runs again for five seconds, so that it can answer. The answer and the state live in memory only (`core/page_unload.py`) and end when the window shows.
- `running_work()` is empty, no wLib update downloads or waits for its restart, and no close question is open.

From then on events wait as before the first load. Events that only say "read again" (`wlib-refresh-library`, playtime ticks without the end of an update test, and a few more, `_READ_AGAIN` in `core/ui_events.py`) are dropped, because a page that loads reads everything. Showing the window sets the page Active first, and Qt loads it again at the same address; one that has not loaded after 20 s is loaded once more. `take_page_resume()` tells the new page that it continues an old one. `loaded` stays set for the whole run, so the work of a start (`run_loaded_services()`) runs once.

**A page in use loads again for another language.** The page asks with `load_page_again(state)` when nothing in it would be lost. `ui_events.load_page()` marks it as not loaded from that moment, so events wait, and sets the same address with another `lang`. The time limit and `take_page_resume()` are the same as above.

## Process Lifetime

One wLib process owns a data folder from start to process exit. The rules are in `main.py` unless noted.

- **Data folder step**: before the lock, the log and the database, `main()` asks `data_folder.needs_start_step()` (two small reads in the base folder). Only when a move is requested or was stopped, the chosen folder is missing, or the Windows setup left a wish, it imports `core/data_folder_start.py`. That step can show small PyQt6 windows; a process that showed one starts wLib again and ends. While a move runs, a second start says so at once and ends.

- **Closing the window**: PyWebView sends every end of the window through its `closing` event, on the GUI thread. The one handler that may refuse it is `CloseController.on_closing()` (`core/app_close.py`). `decide_close()` chooses from the device setting `close_behavior` (`ask`, `finish`, `tray`, `quit`), the running work, the tray and Gaming Mode:

  | Setting | Nothing runs | Work runs |
  |---|---|---|
  | `ask` (default) | quit | ask |
  | `finish` | quit | hide the window, quit when the work is done |
  | `tray` | hide the window | hide the window |
  | `quit` | quit | quit |

  Without a tray, `tray` works like `finish`. Gaming Mode always quits.
- **Hidden start** (`wlib --hidden`, used by the login entry): the window is made but not shown, and `CloseController.start_hidden()` keeps wLib running like `tray` until the user opens the window; then the close setting counts again. `wants_hidden_start()` in `main.py` ignores the argument in Gaming Mode and after a graphics failure, and an unfinished first setup shows the window. With no tray after 60 s wLib shows its window. When wLib runs already, a hidden start ends without showing anything.
- **Login entry** (`core/login_entry.py`): Linux `<config>/autostart/io.github.kirin_3.wLib.desktop`, Windows the value `wLib` of the user's Run key. Nothing is stored in the database: every read looks at the entry, also at the switches of the desktop (`Hidden`, `X-GNOME-Autostart-enabled`) and of Task Manager (`StartupApproved`). `follow_login_entry()` runs at each start: it repairs an entry whose program is gone or whose command is old, and never changes an entry of another copy that still exists, one that is switched off, or one without `--hidden` (the user made it). Not offered: a source run, `WLIB_DATA_DIR`, a path that systemd cannot start (`\`, `$`, `` ` ``), and a desktop without a tray. `wlib --remove-login-entry` removes the entry of this copy, for the MSI uninstall.
- **Restart that stays hidden**: a wLib that restarts for its own update while its window is hidden writes `app-update-hidden.json` first. The next start removes it and starts hidden only when it is younger than 15 minutes and the new version runs; after a failed update the window shows the error.
- **Automatic checks** (`core/background_schedule.py`): one thread that wakes once a minute, also with a frozen or unloaded page. See [Automatic checks](backend.md#automatic-checks).
- **Updates from the catalog** (`core/catalog_updates.py`): the catalog thread compares each installed catalog with the library, without a request. See [Updates from the catalog](backend.md#catalog-updates).
- **Running work** (`core/running_work.py`): `running_work()` reads memory only, because it runs on the GUI thread. `unfinished_work()` waits at most 0.2 s for the lock of the queue, which a write to a busy database can hold for many seconds, and then reads without it. It lists unfinished downloads (`DownloadQueue.unfinished_work()`: not paused ones, not ones that need the user, not ones held for battery or Local only), file jobs, imports, games that wLib tracks (from their launch until the save backup and the After commands end; games of the Steam runner do not count), and user work that the page reports. `file_jobs()` is also the busy check of the restart for an app update and of the data folder change.
- **The question** (`ask` with work): wLib shows the window, posts `wlib-close-request` and waits. The page calls `close_request_shown()` when the dialog is open and `answer_close_request(answer, remember)` with the answer. Without `close_request_shown()` within 8 s, wLib quits, so a page that hangs or crashed cannot block closing. A second close shows the window again (it can be minimized by then), asks the page again and gives it 8 s again.
- **Hidden with work** (`finishing`): a thread checks every 2 s and quits after 10 s without work. Showing the window stops that. "Pause all" in the tray keeps wLib running until "Resume all", Quit or the window. When the tray is gone for 60 s, a wLib that was hidden with `tray` also quits when its work is done.
- **Quitting from code**: `request_quit()` is the only way. It marks the exit before it closes the window, so it never asks and never hides. The shutdown signals, the tray's Quit, the restart for an app update and the data folder change use it; `tests/test_main.py` fails when other code destroys the main window. Qt's `commitDataRequest` (Windows shutdown) makes a close in the next 60 s quit. On Linux the session ends with SIGTERM; on Plasma Wayland KWin first asks a visible window to close, so the question can appear.
- **End of a Windows session** (shutdown, restart, log off): Windows kills wLib right after Qt's `aboutToQuit`, so the `finally` block of `start_desktop()` never runs. `finish_with_session()` (`main.py`) runs inside that signal: it removes the graphics guard, writes the playtime of running games and syncs for at most 3 s (Windows gives about 5 s in all). It does nothing when wLib quits by itself. Qt gets the messages only through a native window, so `Background` keeps one `QWindow` that is never shown. To test this from source, start the base interpreter, not the `python.exe` of a venv: that one is a second process, and Windows ends the real one with it.
- **Showing the window**: `show_main_window()` (`core/main_window.py`) is the one way to bring it back, for a second start, the extension, the tray, a notification and the question. During a hidden start, a request that comes before Qt runs waits until the window exists (`stays_hidden()`). `track_window_state()` in `main.py` keeps the window's normal size while it is hidden, because Qt forgets it on Linux (on Windows Qt keeps it, and nothing may touch it), and saves the state when the window hides.
- **Tray** (`core/tray.py`): a `QSystemTrayIcon`, used on the GUI thread only and made once the desktop has a tray: on X11 Qt never registers an icon that is older than the tray. wLib looks each second for the first 60 s and then every 10 s. The first icon shows after the window exists, because it renames the Qt app and the window class comes from the old name. It shows while the window is hidden, or always with the choice `tray`. `build_menu()` makes the menu from the state; a thread refreshes it every 5 s and when the queue changes. "Check for game updates" does the same as **Check all games** and always ends with a notification; when it needs a permission, the Updates page opens. "wLib X.Y.Z is available" opens `/updates#app-update`. A recent game starts with `launch_saved_game()`, in Python, because the page may be frozen. `setQuitOnLastWindowClosed(False)` stops a closed file dialog from ending a hidden wLib.
- **Keep awake** (`core/keep_awake.py`, device setting `keep_awake_downloads`, off by default): holds back the automatic sleep while a download runs and the computer is not on battery power. Linux: `org.freedesktop.PowerManagement`, then `org.gnome.SessionManager`, then `systemd-inhibit`. Windows: `PowerSetRequest`. The screen still turns off, and each hold ends with the process.
- **Single-instance lock**: `main()` takes `.wlib-instance.lock` in the data folder with `acquire_instance_lock()` (`core/instance_lock.py`) and keeps the file open in `_instance_lock` until the process ends. It is not released when the window closes, so a process that is still closing counts as a running wLib. The OS frees the lock on any exit, including a hard one.
- **Second launch**: when the lock is held, `wait_for_instance_lock()` asks the running copy to show its window (`focus_running_instance()`, port 8183) at once and then about every 2 s, and tries the lock every 0.25 s, for up to 45 s (`INSTANCE_WAIT_SECONDS`). A copy that answers ends the wait (also a copy that is still starting). A freed lock starts wLib normally. A timeout shows `STILL_CLOSING_MESSAGE` with `show_fatal_startup_error()` and exits with code 1.
- **Page server**: pywebview serves the UI from a local `wsgiref` server on the fixed port 42001 (`PYWEBVIEW_HTTP_PORT`), so the page origin and its `localStorage` (UI preferences) stay the same across runs. Before `webview.start()`, `start_webview()` calls `install_page_server_adapter()` (`core/page_server.py`), which replaces `webview.http.ThreadedAdapter`. Its request threads are daemon threads, idle connections close after 30 s, and the port is bound without `SO_REUSEADDR` on Windows. Without this, one idle connection kept the process alive after the window closed, with the WebView profile still locked. Both this server and the extension server sleep until a request comes: `serve_forever()` would otherwise look twice a second whether it must stop. `ExtensionServer.shutdown()` therefore connects to itself once. If pywebview has no `ThreadedAdapter`, wLib logs one line and goes on.
- **Bridge call threads**: pywebview runs each JavaScript-to-Python call on a new `webview.util.Thread` and sends the result with `evaluate_js()`, which waits for the Qt GUI thread. A call that ends after the window closed would wait forever on a non-daemon thread. `start_webview()` calls `install_daemon_bridge_threads()` (`core/webview_threads.py`), which puts a daemon `Thread` subclass in `webview.util`. A missing patch point logs one line. On the main window, `guard_bridge_replies()` recognizes PyWebView's callback delivery scripts and uses `run_js()` with a callback existence check. Reloading a page can destroy the bridge while a slow call is pending. This skips stale replies without requiring the bridge to serialize a return value. Renderer diagnostics and other scripts keep the normal evaluation path.
- **Busy page server port**: `start_webview()` waits up to 10 s for port 42001 (`wait_for_port_free()`; the probe uses `SO_REUSEADDR` only on POSIX). If the port stays busy, it raises `PageServerPortBusyError`, and `start_desktop()` shows a startup error that names the port. There is no fallback port: pywebview turns a missing port into 42001, and a window on another process's server cannot read or keep its UI state.
- **Exit watchdog**: when `start_desktop()` has returned or raised (final sync and playtime flush done) and a staged update has started, `main()` calls `exit_watchdog.arm()` (`core/exit_watchdog.py`). It logs `[wLib] Exit watchdog armed (20 s).` and starts `faulthandler.dump_traceback_later(20, exit=True)` on `logs/wlib.log`. If the process still runs 20 s later, the log gets a `Timeout (0:00:20)!` line and the stack of every thread, and the process ends with code 1. A normal exit takes under a second and writes nothing more.
- **Updates**: `--after-update <pid>` waits for the old PID (60 s), then for the lock. `finish_app_update_on_exit()` starts the update helper while the lock is still held; the helper waits for this PID.

## The `DEV_MODE=1` Loop

When executing in development mode (`DEV_MODE=1`), the Python backend skips loading the static built Vue files `ui/dist/`. Instead, it forcefully navigates the Webview frame to `http://localhost:5173`, allowing Vite's Hot Module Replacement (HMR) to work perfectly alongside the native Python app.

PowerShell sets this with `$env:DEV_MODE = "1"`. `main.py` starts `npm` on Linux and `npm.cmd` on Windows; see [Running the App Locally](../CONTRIBUTING.md#running-the-app-locally) for the browser-only development and desktop build/run paths.

## Renderer Diagnostics System

wLib logs Qt backend selection and WebGL renderer details on both platforms. Windows uses Qt's native platform selection and writes to `%LOCALAPPDATA%\wLib\renderer-diagnostics.log`. Linux release launchers add the following GPU compatibility behavior:

- **GPU Detection**: Probes GPU capabilities using `glxinfo`, `/sys/class/drm/`, and environment variables to determine hardware acceleration availability
- **Diagnostic Logging**: Logs Qt backend selection, GPU detection reason, renderer details, and WebGL probe results to `<data dir>/renderer-diagnostics.log`
- **Browser Renderer Probe**: Executes WebGL detector scripts in the PyWebView to capture the browser's GPU renderer information
- **AppImage Integration**: The AppRun script performs parallel GPU detection and logs launch context to `appimage-launch.log` in the default data folder

This system ensures wLib works reliably across diverse Linux configurations with varying GPU drivers and display servers.

### Rendering decision (all builds)

`main.py` (`prepare_render_mode()`, `core/render_mode.py`) chooses GPU or software rendering after `Api()` opened the database and before `webview.start()`: the user's environment, then the Linux launcher's choice (`WLIB_GPU_REASON`), then the device-local Graphics rendering setting (`graphics_rendering`, `graphics_fallback`), else the GPU. wLib itself owns `<data dir>/.gpu_crash_guard` on Linux and Windows: it writes the guard right before the window renderer starts in GPU mode, a Qt message handler adds GPU failure messages to it, and it removes it after the window closed unless it holds a message. After the page has loaded and run for 60 s, the guard is marked stable; a stable guard without a message (power cut, hard reset, killed process) does not count. A start that finds any other guard switches the setting to Software until the user chooses Automatic. The decision is stored in the `startup` renderer stage and shown on the Diagnostics page ("Rendering", "Rendering reason"). Details: `docs/build.md` "Rendering decision and GPU crash guard".

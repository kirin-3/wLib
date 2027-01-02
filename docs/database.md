# Database & Schema

## Tag colors

`tag_colors` is a general setting containing a JSON object with trimmed, lowercase,
case-insensitive tag names as keys and swatch names as values: `red`, `orange`,
`yellow`, `green`, `teal`, `blue`, `purple`, `pink`. `get_tag_colors()` returns `{}`
when absent and drops invalid entries on read. A color counts for every spelling
with the same `tag_keys.color_key()` (no case, spaces, punctuation or Latin accents;
letters of every script count). Two stored spellings can still exist from an older
version, a backup or sync: the exact name wins, then the first stored one. General-settings backup, import,
sync, and local change tracking include this setting; omitting general settings
from an import leaves local colors intact.

## Library sync change tracking

`init_db()` adds idempotent `sync_games_insert`, `sync_games_delete`, and `sync_games_update` SQLite triggers. Updates track only metadata/user-state columns, including ratings, favorites, play status, finished version, thread completion and the thread On Hold and Abandoned states, notes, links, block_network (No internet), playtime, and dates. Executable paths, launch modes/configuration, launch targets, and path settings do not mark shared data as changed. Settings insert/update/delete triggers track only `GENERAL_SETTINGS_KEYS`. `play_sessions`, `removed_games`, `removed_play_sessions` and `forgotten_games` have insert/update/delete triggers of their own. No-op updates do not advance the time; writes within one millisecond advance monotonically. A background resolve pass (`SourceResolveService.enqueue()`) writes its values in `database.no_sync_change(conn)`, which puts the time back in the same transaction: each computer works these values out from its own sites, catalog and page reads, so uploading them would make two idle computers take turns forever. They travel with the next real change. A pass that follows the user's action on a game (`resolve_now()`) still counts. Triggers write UTC ISO `sync_local_modified_at` and never react to their own state writes. If the stored timestamp cannot be parsed by SQLite, the bump falls back to the current time instead of failing the original write. Because `CREATE TRIGGER IF NOT EXISTS` would keep a pre-existing trigger's SQL and column list, `init_db()` drops and recreates every sync trigger on each start so databases upgraded after new columns (such as `thread_completed`) or trigger changes watch them too.

Local settings keys, all excluded from manual exports/imports and the sync file:

- `sync_location`, `sync_folder_path`: configured provider and folder.
- `sync_dropbox_refresh_token`, `sync_dropbox_account`: local credential and display name; access tokens stay in memory.
- `sync_gdrive_refresh_token`, `sync_gdrive_account`: the same for Google Drive; the account is the Google email.
- `sync_encryption_key`, `sync_encryption_salt`: base64 derived key and salt, never a passphrase.
- `sync_encryption_change`: pending encryption-format change requiring a write.
- `sync_local_modified_at`, `sync_last_synced_at`, `sync_last_revision`: change detection and successful file revision.
- `sync_last_error`, `sync_last_device`: display status. `sync_last_error_message` holds the record of `sync_last_error` (`to_record()` in `core/messages.py`), so that it shows in the language in use.

`update_settings` commits several state keys atomically. Mirror imports use one write transaction, preserve local launch data, delete unmatched games with foreign-key cascade to their targets, and protect ambiguous candidates. Pulls set the winning timestamps in that transaction to cancel self-triggered change bumps. Snapshots in `<data dir>/sync/snapshots/` (the last five, written before each pull or sync merge) contain all allowlisted backup sections for undoing a mistaken pull.

wLib manages its relational library state in one SQLite database file. The optional game catalog is a separate read-only cache (`catalog.db`) downloaded by `core/catalog.py`; the app never writes library data to it, and it is not part of backups or sync.

**Location**: `~/.local/share/wLib/wlib.db` on Linux or `%LOCALAPPDATA%\wLib\wlib.db` on Windows. `WLIB_DATA_DIR` overrides the root for isolated smoke and packaging tests.

Both platforms use the same schema and additive migrations. Windows MSI and portable ZIP builds share the same database location; MSI uninstall preserves user data. See [Platform Paths](architecture.md#platform-paths) for data-directory overrides and Linux XDG behavior.

## Engine Configuration
Upon startup, `init_db()` in `core/database.py` executes `PRAGMA journal_mode=WAL` (Write-Ahead Logging). The mode is stored in the database file, so later connections inherit it. This is crucial because `pywebview`, the extension server, and HTTP scraping workers all operate on independent threads. `WAL` mode allows concurrent readers alongside a single active writer.

### WAL Mode Advantages

- **Concurrent Access**: Multiple threads can read from the database simultaneously while one thread writes
- **Crash Recovery**: WAL mode provides better crash recovery guarantees with atomic commit semantics
- **Performance**: Write operations don't block read operations, improving UI responsiveness during background tasks
- **Thread Safety**: Essential for wLib's multi-threaded architecture where the UI, extension server, and scraper all access the database concurrently

### An idle wLib does not open the database

Each connection to a database that nobody else has open makes `wlib.db-wal` and `wlib.db-shm`, and its close deletes them. Polls that read a setting every few seconds therefore kept the disk busy. `read_while_unchanged(key, read)` keeps the answer of `read` until `wlib.db` changes. `get_setting()`, the recent games of the tray and the question whether any game can be checked use it. An answer counts only while there is no WAL file (then no connection is open in any process, and the file time is final) and while the last change is at least 3 s old. So a change is seen at the next read, also one by the Steam runner. `read` may depend on the database only.

## Schema Versioning
wLib avoids heavyweight migration libraries like Alembic in favor of a lightweight auto-patching approach.
**Safety net**: every `init_db()` call first runs `PRAGMA quick_check(1)`. A damaged file raises `DatabaseDamagedError`; `main()` shows its message in the fatal-start dialog and exits, and the file is left as it is. Before migrations change a database that already has a `games` table, `init_db()` copies it with the SQLite backup API to `<data dir>/db-backups/wlib-<YYYYMMDD-HHMMSS>.db` and keeps the newest three (`DB_BACKUP_KEEP`). The copy and the migrations run under one write lock (`BEGIN IMMEDIATE`), so a second wLib process that starts the same update waits, sees the new schema and skips it; a copy never replaces one that already exists. A failed copy is logged and does not stop the start. The copies are device-local and are never exported or synced. Because `wlib.db` holds host account secrets, wLib makes it owner-only (`0600`): `get_connection()` creates a missing file with that mode before SQLite opens it (SQLite gives new `-wal`, `-shm` and `-journal` files the same mode), and every `init_db()` call removes group and other access from an existing `wlib.db`, its `-wal`/`-shm`/`-journal` files, `db-backups/` (`0700`) and the copies in it. Each new copy is created as `0600`. To restore one, close wLib, move `wlib.db`, `wlib.db-wal` and `wlib.db-shm` away, and put the copy in the data folder as `wlib.db`.

`init_db()` stores, in `PRAGMA user_version`, a hash of its migrations' fingerprint (the code of `_migrate_schema`, the module helpers it calls and the constants they read) combined with the table, index and trigger SQL they left, and skips the migrations when it still matches. An older wLib that ran its own migrations on the file changes that SQL, so the next start migrates again; so a normal start does no schema work; changing any of that code reruns them once, with no version number to bump. Tests rerun the migrations on every call unless marked `schema_fingerprint`. When they run, they create missing tables and indexes, inserts missing default settings with `INSERT OR IGNORE`, and programmatically inspects `PRAGMA table_info(games)` during boot. If the application updates require new columns, `init_db` automatically executes `ALTER TABLE` statements conditionally to bring the schema up to date. It also performs additive data normalization for evolved fields such as `play_status` and `launch_mode`, allowing older stored values to be mapped into the current canonical sets during startup.

For example, the `0.3.3` to `0.3.4` upgrade adds `games.launch_mode`, the `game_launch_targets` table/index, and the `rpgmaker_linux_runner_path` setting without rewriting existing game rows or settings.

### Play Status Normalization

The `play_status` field supports canonical values `Not Started`, `Plan to Play`, `Playing`, `Waiting For Update`, `On Hold`, `Completed`, `Archived`, plus custom values. The UI shows the built-in values as sentence-case labels (`PLAY_STATUS_LABELS` in `ui/src/utils/playStatus.ts`, for example "Not started"); the stored values do not change. The stored value `Completed` is shown as **Finished** on purpose: the user finished the game, while "Completed" on screen is the thread state that the developer set. `PLAY_STATUS_LABELS` and `play_status_label()` in `core/database.py` hold the same names for the browser extension, and a test compares both lists. `Archived` replaced the former `Abandoned` status: `normalize_play_status` maps `abandoned` (any case) to `Archived`, and a custom status cannot use either name. A new custom status also cannot use a shown name ("Finished": "already exists") or the stored name `Completed` ("is reserved"). A custom "Finished" that is already stored (from an older version, sync or a backup) stays with its games. Unknown non-empty names are trimmed and capped at 40 characters before legacy fallback, preserving custom statuses during saves, startup migration, and backup import. During startup, `init_db()` normalizes legacy values:

- Empty or NULL values → `Not Started`
- Legacy `status` field values are migrated to `play_status`, then cleared so the migration runs once and later user choices are kept
- New games default to `Not Started` automatically
- Games with `Abandoned` change to `Archived`. `_migrate_archived_status_settings` removes `archived` and `abandoned` from `custom_play_statuses` and selects `Archived` instead of `Abandoned` in `library_filter_presets`. `normalize_filter_preset` does the same for presets that later imports and sync bring in. Running the migration again changes nothing.

This ensures consistent status values across the UI and API responses.

### Ownership inference and transitions

`games.ownership` separates user intent (`owned`, `wishlist`, `unknown`) from local installation (a nonblank `exe_path` after stripping whitespace) and `play_status`. Pre-upgrade rows keep `''` (unset) until an explicit change or path transition happens.

- **Inference (`resolve_ownership`)**: `owned`, `wishlist`, and `unknown` return as-is. Unset `''` (or invalid values) resolve to `owned` when `exe_path` is nonblank and `wishlist` when `exe_path` is empty or whitespace-only.
- **Export and sync**: `get_all_games()` resolves legacy `''` before `build_library_backup()` and `build_sync_backup()` serialize `USER_STATE_FIELDS`, so stripping `exe_path` for sync never turns a legacy installed game into `wishlist`.
- **Import and sync merge**: Missing or invalid `ownership` in older v1 files leaves an existing game's stored ownership unchanged. A newly inserted legacy record materializes `owned` with a nonblank `exe_path` and `wishlist` without one. Explicit `unknown` survives export, import, and sync round trips. In `fill_missing` merge mode, existing ownership is never overwritten.
- **Upgrade review state**: When `_migrate_schema()` adds `ownership`, it captures pre-upgrade pathless rows with historical evidence (`playtime_seconds > 0`, nonblank `last_installed_at`, or `play_sessions` rows) once into device-local settings (`ownership_review_candidates`, `ownership_review_captured`, `ownership_review_dismissed`). None of these settings are exported or synced.

| Event | Stored `ownership` before | Resulting `ownership` | Local `exe_path` |
|---|---|---|---|
| New game with file/folder | — | `owned` (or explicit choice) | Configured path |
| New game without file (title/Discover/extension Wishlist/F95 list) | — | `wishlist` (or explicit choice) | `''` |
| DLsite purchase import (new entry) | — | `owned` | `''` |
| DLsite purchase import (matched entry) | Any | Unchanged | Unchanged |
| Clear `exe_path` manually (`update_game`) | `''` (was installed) | `owned` (materialized) | `''` |
| Clear `exe_path` manually (`update_game`) | `owned` / `wishlist` / `unknown` | Unchanged | `''` |
| Successful uninstall (keep entry) | Any | `owned` | `''` (launch targets cleared) |
| Cancelled or failed setup / uninstall undo | Any | Unchanged | Unchanged |
| First executable configured manually or by archive | `wishlist` or `''` | `owned` | Installed exe |
| First executable configured manually or by archive | `owned` or `unknown` | Unchanged | Installed exe |
| Archive extracted without a launcher | Any existing value | Unchanged until an executable is chosen | Empty |
| Manual ownership edit (e.g. to `wishlist` or `unknown`) | Any | Chosen value | Unchanged |
| Sync pull with explicit `ownership` | Any | Incoming value | Local path preserved |
| Sync pull / backup without `ownership` key | Any | Local value preserved | Unchanged (sync) / backup path |

## Tables & Structures

### Table: `games`
Stores the library records and their associated configuration flags.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `INTEGER` | Primary Key. |
| `title` | `TEXT` | Game name. |
| `developer` | `TEXT` | Extracted developer name. |
| `engine` | `TEXT` | Detected engine label (for example Ren'Py, RPGM, Unity, Unreal Engine, Godot, Wolf RPG, HTML). |
| `tags` | `TEXT` | Comma-separated list of tags. |
| `tags_user_edited` | `BOOLEAN DEFAULT 0` | Set when the user changed the tags (Game Detail or bulk Add/Remove tag). F95 metadata backfill can merge thread tags into a recorded empty F95 tag list regardless of this mark. Exported and synced with `tags`. An older backup without the field leaves the local value unchanged. |
| `f95_tags` | `TEXT` (nullable) | The last F95 tag list that wLib saw for the game (comma list, same format as `tags`). NULL means no baseline yet. An empty string records an empty list. F95 metadata backfill and Refresh F95 info record the thread list when writing tags. Catalog fill and ordinary bulk update checks also record it when filling an empty F95 tag list. Every tag merge uses this list, with the other sources' lists in `source_tags`, to identify user-added and user-removed tags (`core/f95_tags.py`, `core/source_tags.py`). Exported and synced with `tags`. An older backup without the field imports as NULL for a new game and keeps the local value for an existing one. |
| `user_f95_tags` | `TEXT DEFAULT ''` | Kept user tags: the user-added tags that a last tag list of any source has, the F95 list (`f95_tags`) or an LC, DLsite or VNDB list (`source_tags`). The name stays from when only F95 counted. Comma list, same format as `tags`. NULL and `''` both mean no kept tags. Every tag merge records them (`core/source_tags.py`): Refresh F95 info, the fill of an empty F95 tag list and the source resolve pass. A kept tag counts while it is also in `tags`, so it stays when its source later drops it. Exported and synced with `tags`. An older backup without the field keeps the local value for an existing game and gives a new game `''`. |
| `source_tags` | `TEXT` (nullable) | The last tag list of the game's LC, DLsite and VNDB sources, as a JSON object such as `{"lc": ["big tits"], "dlsite": ["pure love"]}`. A missing key means that the source never gave a list; NULL means none did. An empty list records that the source gives no tags now (it left the game or its tags all map to nothing). A source that the setting `source_tags_enabled` or the game's `tag_policy` leaves out keeps its list: it only stops counting, so its tags come back when it counts again. Only the source resolve pass writes the lists (`core/sources/service.py`, merge in `core/source_tags.py`); user tag edits never change them. The F95 list stays in `f95_tags`. Added by migration; for each game whose `thread_details_baseline` has `tags` (an earlier LC fill), the migration seeds the `lc` list with those tags. Exported and synced with `tags`. An older backup without the field keeps the local value for an existing game and gives a new game NULL. |
| `tag_policy` | `TEXT NOT NULL DEFAULT ''` | The game's tag contributor policy (`core/source_tags.py`), a JSON object: `mode` (`all`, `preferred` or `selected`), `sources` (site IDs: for `preferred` the order to try, the others follow built-in; for `selected` the sources that count) and `exclude` (tags no source adds, compared like tags: no case, spaces or punctuation). `all` counts every enabled source. `preferred` takes the first source in its order whose last list is not empty. The setting `source_tags_enabled` gates every source but F95 first, whatever the policy. Personal additions stay even when excluded. Blank means never written and exports as `null`; `{}` is an explicit return to the default. Missing and `null` keep the local value on import; an object replaces it. In `SYNC_GAME_COLUMNS`. `update_game` from the UI refuses it: use `set_game_tag_policy` / `reset_game_tag_policy`. |
| `tag_edits` | `TEXT NOT NULL DEFAULT ''` | The user's explicit tag changes, kept apart from the source lists so a policy or switch change never looks like a removal: JSON `{"removed": [...], "added": [...], "visible": [...]}`. `removed` tags never come back from any source until the user adds them again or uses Restore; `added` tags stay whatever the sources do. `visible` is the tag list the last merge wrote: when `tags` differs from it (an older wLib on a synced device, a fill), the next merge reads the difference as the user's edits (a removed tag a source lists becomes a removal, a new tag no source lists becomes an addition). Blank means never written: the merge then infers the edits from `tags` and the last lists, as before (`merge_source_tags`), and writes this column only once the tags change. A user tag edit (`update_game` with `tags_user_edited`) records it. Exported, imported and synced like `tag_policy`. |
| `gallery_choice` | `TEXT NOT NULL DEFAULT ''` | The game's gallery choice (`core/artwork.py`), JSON `{"mode": "auto" \| "provider" \| "combine", "sources": [...]}` with gallery sources `f95`, `lc`, `stored`, `itch`, `steam`, `dlsite`, `vndb`. `auto` follows F95 → LC → saved screenshots → store galleries; `provider` shows one source (forum and personal images stay when it has none); `combine` joins the listed sources in order, one copy per verified duplicate. Blank means never written and exports as `null`; `{}` is an explicit return to automatic. Missing and `null` keep the local value on import; an object replaces it. In `SYNC_GAME_COLUMNS`. Write it with `set_game_gallery_choice`. Device content switches never change it. |
| `tracking_policy` | `TEXT NOT NULL DEFAULT ''` | Version and development-status tracking for this game (`core/tracking_policy.py`, configure-independent-game-tracking): JSON `{role: {"mode": "automatic" \| "preferred" \| "multiple", "sources": [...]}}` with roles `version` (sources `f95`, `lc`, `ryuugames`) and `status` (`f95`, `lc`, `vndb`). Sparse: a role that is not in the object inherits the global `game_tracking_policy`; `{"mode": "automatic"}` keeps the game automatic under an explicit global policy. `preferred` uses the first usable listed source (the rest are fallbacks); `multiple` compares every usable listed source. F95 and LC follow the thread in `f95_url` and `lc_url`. Unknown and incapable providers are dropped on read and import. Portable intent only: what each source reported stays device-local in `game_source_state`. Blank means never written and exports as `null`; `{}` is an explicit clear. Missing, `null` and an object with no usable role keep the local value on import; fill-missing keeps a written local value. In `SYNC_GAME_COLUMNS` and the `update_game` allowlist (`None` restores never written, for Undo). The legacy columns (`latest_version`, `latest_site`, thread flags) never follow it: they keep the automatic projection. |
| `download_policy` | `TEXT NOT NULL DEFAULT ''` | Download source preference for this game (`core/download_policy.py`, configure-game-download-sources): JSON `{"order": [site, ...], "prefer_purchases": bool}` with sites `f95`, `lc`, `dlsite`, `ryuugames` (the providers with builds). Sparse: a key that is not in the object inherits the global `download_policy` setting; `"order": []` keeps the game on the automatic choice under a global order. Unknown sites are dropped on read and import; an order with only unknown sites is unusable and ignored. Portable intent only: DLsite sign-in, the purchase cache and file links stay on the device. Blank means never written and exports as `null`; `{}` is an explicit clear. Missing, `null` and an object with no usable key keep the local value on import; fill-missing keeps a written local value. In `SYNC_GAME_COLUMNS` and the `update_game` allowlist (`None` restores never written, for Undo). Write it with `set_game_download_policy`. |
| `f95_url` | `TEXT` | F95Zone thread URL. Unique index protects against exact duplicates; the app also rejects equivalent F95 thread URL variants by thread identity. |
| `version` | `TEXT` | The local downloaded version string. |
| `latest_version` | `TEXT` | The winning remote version used for updates, skips, and notifications. |
| `f95_latest_version` | `TEXT` | The latest F95Zone version. The migration seeds it from `latest_version` for existing F95Zone games. |
| `f95_latest_at` | `TEXT` | The F95Zone version timestamp in ISO UTC, or empty if unknown. |
| `lc_latest_version` | `TEXT` | The latest LewdCorner version. |
| `lc_latest_at` | `TEXT` | The LewdCorner version timestamp in ISO UTC, or empty if unknown. |
| `latest_site` | `TEXT` | The winning site (`f95` or `lc`), `both` for equal versions, or empty when unset. |
| `last_played_version` | `TEXT DEFAULT ''` | Launch-time version whose normalized session durations reached 300 seconds. Empty for existing games until played. Written by play ticks and user-state import. |
| `skipped_version` | `TEXT DEFAULT ''` | Latest release the user chose to skip. `update_game` accepts it and clears it when the installed version changes after normalization. |
| `update_checks_off` | `INTEGER NOT NULL DEFAULT 0` | Boolean user choice independent of Archived. Checks start enabled. Backups and sync preserve the local choice when the key is missing. |
| `update_checked_at` | `TEXT NOT NULL DEFAULT ''` | When an update check of this device last read the game's version (UTC ISO), `''` never. Written by `record_update_checks()`. Device-local: never exported or synced. `update_game()` and a sync or backup merge clear it when the game gets an F95, LC or Ryuugames source that no check has read; undo of a thread change restores it. |
| `update_check_failed_at` | `TEXT NOT NULL DEFAULT ''` | When a check last failed to read a version source of the game, `''` after a check that read them all. Later than `update_checked_at`: the last check failed. Equal to it: one source gave a version and another failed. Device-local, cleared with `update_checked_at`. |
| `f95_full_version` | `TEXT` | `NULL` until a wLib that keeps the words of an F95 version stored one for the game's thread. Then `''`, or the installed version when that read gave it its words (`0.6 Part 1` for `0.6`). Written by `store_thread_update()`; another F95 thread sets it back to `NULL`. Device-local: never exported or synced. |
| `exe_path` | `TEXT` | Absolute path to the executable binary. |
| `cover_image_path` | `TEXT` | Remote cover image URL. |
| `cover_cache` | `TEXT` | Device-only random filename in `<data dir>/covers/cache/`; nullable. |
| `cover_cache_url` | `TEXT` | Remote URL used to create the cached file; nullable. |
| `cover_local` | `TEXT` | Device-only random filename under `<data dir>/covers/`; NULL when unset. |
| `cover_local_sha256` | `TEXT NOT NULL DEFAULT ''` | Device-only SHA-256 of the file in `cover_local`; `''` means not worked out yet. |
| `own_cover` | `TEXT NOT NULL DEFAULT ''` | The own cover that the synced computers agreed on (`core/own_covers.py`): JSON with `sha256`, `ext`, `size` and `changed_at`; a removed cover has an empty `sha256`. `''` is unknown. Synced, never exported. |
| `note_links` | `TEXT DEFAULT '[]'` | Ordered JSON array of `{url, label}` objects, decoded on read and carried by backups and sync. URLs must be absolute HTTP(S), at most 2048 characters and unique by exact value; labels are trimmed and capped at 200 characters. |
| `progress` | `TEXT` | Notes markdown shown in the game detail Notes tab (empty by default, saved when the notes field loses focus, carried by backups and sync). |
| `rating` | `TEXT` | F95 community rating as text, `X.X/5 (count)` or `X.X/5`. Written by the extension add flow, by each thread-page read that finds a rating (update checks, Refresh F95 info), and by the catalog fill after a new catalog snapshot installs. The UI sorts by its first number. |
| `rating_count` | `INTEGER` | Positive F95 review count, or `NULL` when unknown. Set with `rating` by F95 thread-page reads and F95 catalog fills (when the catalog supplies a positive count). Any other writer of `rating` clears it to `NULL` (`update_game` does this automatically when `rating` is updated without `rating_count`). Added additively in `init_db()`, which backfills it once from the stored `rating` text of games with an `f95_url`. Exported, imported and synced with `rating`; imports and sync entries without the key parse the count from `rating` text for F95 games, while entries with the key keep its value (`NULL` included). |
| `rating_updated_at` | `TEXT DEFAULT ''` | When `rating` was read: UTC ISO time of the thread-page read, or the catalog's `built_at` for a catalog fill. Empty means unknown. The catalog replaces a rating only when it was built after this time (or the time is empty) and either the value at one decimal differs or the catalog supplies a different positive count. Exported, imported and synced with `rating`. |
| `rating_graphics` | `REAL` | Graphics rating (0-5). |
| `rating_story` | `REAL` | Story rating (0-5). |
| `rating_fappability` | `REAL` | Fappability rating (0-5). |
| `rating_gameplay` | `REAL` | Gameplay rating (0-5). |
| `command_line_args` | `TEXT` | Launch arguments, or the complete command for Linux `custom` mode. |
| `run_japanese_locale` | `BOOLEAN` | Overrides `LC_ALL` to Japanese on Linux; preserved but ignored on Windows. |
| `run_wayland` | `BOOLEAN` | Enables Xwayland fixes on Linux. Windows preserves the value and launches with its usual display environment. |
| `display_server` | `TEXT DEFAULT 'default'` | Linux display choice for all of the game's launch targets. `default` follows `game_display_server`. Other values are `auto`, `x11`, and `wayland`. Included in launch configuration backups and synced with user state. Windows preserves the value and launches with its usual display environment. |
| `auto_inject_ce` | `BOOLEAN` | Enables Cheat Engine injection for Linux Wine/Proton launches. |
| `block_network` | `BOOLEAN DEFAULT 0` | Per-game No internet preference, shared by all launch targets and carried by backup and sync. New games follow `block_network_new_games` unless explicitly set (on Windows, only when the new game starts sandboxed). Backup and sync imports without `block_network` create games with it off even when the default is on. |
| `html_player` | `TEXT DEFAULT ''` | Where an `.html`/`.htm` target opens: `''` (follow the `html_builtin_player` setting), `builtin` or `browser`. Unknown values normalize to `''`. Included in launch configuration backups and synced. |
| `gamemode`, `mangohud` | `TEXT DEFAULT 'default'` | Per-game launch overrides: `default`, `on`, or `off`. Included in launch configuration backups, not synced. |
| `gamescope` | `TEXT DEFAULT 'default'` | Per-game gamescope override: `default`, `on`, or `off` (`normalize_tool_override`). Launch configuration backups, not synced. |
| `gamescope_resolution`, `gamescope_scaler`, `gamescope_filter`, `gamescope_args` | `TEXT DEFAULT ''` | Per-game gamescope overrides; empty uses the global value. `update_game` and backup import normalize them with `core/gamescope.py` (`WxH` with sides 1–16384; a known scaler or filter; extra arguments that `shlex.split` accepts with no standalone `--`); an invalid value becomes empty. Launch configuration backups, not synced. |
| `sandbox_enabled` | `BOOLEAN DEFAULT 0` | Per-game sandbox preference, shared by all launch targets. Added additively with sandboxing off for existing games. New games follow `sandbox_new_games` unless explicitly set. Machine-specific launch configuration: exported when selected, never synced. |
| `custom_prefix` | `TEXT` | Per-game Wine prefix override, used on Linux. |
| `proton_version` | `TEXT` | Per-game Proton path override, used on Linux. |
| `save_path_override` | `TEXT DEFAULT ''` | Absolute saves folder chosen for the game; empty means use detection. Machine-specific: exported with launch configuration, never synced. Added additively; `update_game` accepts it, the UI sets it through `set_game_save_folder`. |
| `default_target_label` | `TEXT DEFAULT ''` | Optional name of the canonical default launch target (`games.exe_path`); empty shows "Default". Spaces at both ends are removed on save. Exported with the launch-targets backup section as a game-level `default_target_label` key; an import applies it only when that section is selected and the key is present. Added additively; `update_game` accepts it. |
| `default_part` | `TEXT DEFAULT ''` | Version of the default target when the default is a part (season, episode) that does not hold the installed release: JSON `{"exe_path", "version"}`, empty otherwise. `games.version` stays the thread's installed release, which syncs. The value counts only while its `exe_path` equals `games.exe_path`; read it through `default_target_version()`. Device-local: never synced. A backup carries it as `default_part_version` beside `default_target_label`. Written by installs, `add_game_part()` and `swap_default_with_launch_target()`; `clear_game_install()` empties it. Added additively. |
| `synced_version` | `TEXT` | The installed version that the synced computers share while the files on this computer are of another one; `NULL` without a difference. A sync never changes `version` of a game that is installed here (it has an executable and a known version): the other version goes into this column, so the update still shows here. The sync file gets this value in place of `version`, so an edit here does not tell other computers that the old version is installed. Any change of `version` clears it (trigger `games_clear_synced_version`). "Unplayed update" and "New since finished" count a version equal to it as known. A backup holds `version`; an import or a restored library copy stores its version as it is. Device-local: never exported or synced under its own name. |
| `default_launch_mode` | `TEXT NOT NULL DEFAULT ''` | The default target's own launch mode (Linux): `auto`, `native`, `wine_proton` or `rpgmaker_linux`. Empty means "Same as game": the default follows `launch_mode`, also when that changes later. `custom` is refused, because `command_line_args` holds the game's only custom command; unknown stored values read as empty (`normalize_target_launch_mode()`). "Make default" swaps it with the target's `launch_mode`; an update of the default, a new part as default, an uninstall and an emptied `exe_path` clear it; a move keeps it. Device-local: never synced. A backup carries it as `default_launch_mode` beside `default_target_label`; a backup without the key keeps the local value. Added additively. |
| `series`, `series_order` | `TEXT NOT NULL DEFAULT ''` | The game's series name (1–80 characters, `''` for none) and its free position label (at most 20 characters), normalized by `core/series.py`. `update_game` stores a name in the spelling another game already uses. User state: exported in `USER_STATE_FIELDS` and synced. |
| `pre_launch_command`, `post_exit_command` | `TEXT NOT NULL DEFAULT ''` | The game's Before-launch and After-exit commands (one line, at most 2000 characters, `core/launch_commands.py`). Launch configuration: exported, never synced. `update_game` writes them only from the Game Detail form; a backup import marks changed commands for review. |
| `launch_commands_review` | `INTEGER NOT NULL DEFAULT 0` | 1 while imported commands wait for Allow; the launch refuses to run them. Device-local: never exported or synced. |
| `easyrpg_mode` | `TEXT NOT NULL DEFAULT ''` | EasyRPG Player for RPG Maker 2000/2003 games: `''` (default), `on` or `off` (`normalize_easyrpg_mode`). Not a `launch_mode` value, because wLib 1.1.0 resets unknown launch modes. Launch configuration: exported, never synced. |
| `runner_scripts` | `TEXT NOT NULL DEFAULT ''` | Scripts of the RPG Maker Linux runner that load when an MV or MZ game starts (`core/runner_scripts.py`): `''` follows the setting `rpgmaker_runner_scripts`, `none` loads nothing, else ids with commas: `cheat_menu`, `cheat_buttons`, `message_skip`, `text_hooker`, `save_slots`. `normalize_scripts()` drops unknown ids and duplicates and keeps this order; only unknown ids give `''`. Launch configuration: exported, never synced. An import with only unknown ids keeps the local value. |
| `nwjs_version` | `TEXT NOT NULL DEFAULT ''` | NW.js version of an MV or MZ game in the runner: `''` is the newest installed version, else a version such as `0.90.0`, without `v` (`core/nwjs_versions.py`). `update_game` refuses anything else, an import ignores it. Removing a version empties the column of the games that chose it. Launch configuration: exported, never synced. |
| `ownership` | `TEXT NOT NULL DEFAULT ''` | Independent ownership classification (`core/ownership.py`): `owned`, `wishlist`, `unknown`, or `''` (unset legacy sentinel). Unset rows resolve to `owned` when `exe_path` is nonblank and `wishlist` otherwise. Exported and synced in `USER_STATE_FIELDS` and watched in `SYNC_GAME_COLUMNS`. |
| `publisher` | `TEXT NOT NULL DEFAULT ''` | User-authored publisher name (trimmed, at most 200 characters, `core/manual_details.py`). Exported and synced with game metadata and watched in `SYNC_GAME_COLUMNS`. |
| `release_date` | `TEXT NOT NULL DEFAULT ''` | User-authored release date as a real ISO calendar date `YYYY-MM-DD`, or `''` when unset (`core/manual_details.py`). Invalid dates fail before any write. Exported and synced with game metadata and watched in `SYNC_GAME_COLUMNS`. |
| `translation_status` | `TEXT NOT NULL DEFAULT ''` | User-authored translation status (`original`, `official`, `fan`, `machine`, `partial`, `untranslated`, or `''`, `core/manual_details.py`). Exported and synced with game metadata and watched in `SYNC_GAME_COLUMNS`. |
| `development_status` | `TEXT NOT NULL DEFAULT ''` | User-authored development status (`ongoing`, `completed`, `on_hold`, `abandoned`, or `''`, `core/manual_details.py`). Kept distinct from source-observed thread flags (`thread_completed`, `thread_onhold`, `thread_abandoned`) and `play_status`. Exported and synced with game metadata and watched in `SYNC_GAME_COLUMNS`. |
| `user_screenshots` | `TEXT NOT NULL DEFAULT '[]'` | JSON list of user-authored `http://` or `https://` screenshot web URLs (up to 50, validated before write, decoded as `list[str]`, `core/manual_details.py`). Kept distinct from source-refreshed `screenshots` and never cleared by metadata refresh or thread unlink. Exported and synced with game metadata and watched in `SYNC_GAME_COLUMNS`. |
| `user_screenshot_files` | `TEXT NOT NULL DEFAULT '[]'` | Places of the screenshot files that the user added: ordered JSON array of `{"name": "<32 hex>.<ext>", "after": <number>}`, where `after` is how many links of `user_screenshots` stand before the file. The files are in `<data dir>/attachments/<game id>/screenshots/`, and the folder decides which exist: a place without a file is skipped, a file without a place goes to the end (`core/user_screenshots.py`). Read and written only by `get_own_screenshots()` and `change_own_screenshots()`. Device-local: never exported or synced, not watched by the sync trigger and not in game records. |
| `personal_bookmarks` | `TEXT NOT NULL DEFAULT '[]'` | Ordered JSON array of `{label, url}` personal web bookmarks (up to 50, validated by `core/personal_bookmarks.py`). Deduplicated by normalized scheme, host, port, path, query and fragment while preserving order and meaningful fragments. Never stored in `game_links`, never matched as a work identity, and never promoted to a provider source if a later release recognizes its host. Exported and synced in `METADATA_FIELDS` and watched in `SYNC_GAME_COLUMNS`. An omitted key, a non-list value or a nonempty list containing no valid URLs preserves existing bookmarks on merge. An explicit `[]` clears them in overwrite mode. |
| `metadata_locked` | `BOOLEAN DEFAULT 0` | Whole-game descriptive metadata lock (`core/metadata_locks.py`). When `1`, blocks automatic writes to all lockable descriptive metadata while masking and preserving individual `locked_fields` choices underneath. Operational version checks, release tracking, launch settings and play history stay active. Exported and synced in `METADATA_FIELDS`, listed in `BOOLEAN_GAME_FIELDS`, and watched in `SYNC_GAME_COLUMNS`. An omitted or invalid key in an older backup or sync file keeps the local lock value. |
| `locked_fields` | `TEXT NOT NULL DEFAULT '[]'` | JSON list of canonical lockable descriptive field IDs (`title`, `original_title`, `developer`, `engine`, `cover_image_path`, `overview`, `language`, `tags`, `screenshots`, `rating`, `aliases`, `external_links`) decoded as `list[str]` in canonical order (`core/metadata_locks.py`). `rating` locks `rating`, `rating_count` and `rating_updated_at` as one tuple. `tags` locks `tags` and all source tag baselines (`f95_tags`, `source_tags`, `user_f95_tags`). Explicit writes reject unknown or malformed IDs. Read and import paths drop unrecognized IDs. Exported and synced in `METADATA_FIELDS` and watched in `SYNC_GAME_COLUMNS`. An omitted key, non-list value or unrecognized-only list keeps existing local locks on merge. An explicit `[]` clears them in overwrite mode. |
| `sync_uid` | `TEXT` | Random 32-hex per-game identity. `init_db()` backfills empty values and the `games_assign_sync_uid` insert trigger fills new rows. Exported as each game record's `uid`; imports and sync match on it before F95 URL, store link, or title, so a game renamed or re-linked on another device is updated instead of deleted and re-created. A metadata match adopts the incoming `uid` unless another row holds it. Not in `SYNC_GAME_COLUMNS`, so writing it never advances `sync_local_modified_at`. |
| `launch_mode` | `TEXT` | Per-game runtime selector: `auto`, `native`, `wine_proton`, `rpgmaker_linux`, or `custom`. Defaults and invalid values normalize to `auto`; Windows launches support only `auto`. Launch targets without their own launch mode follow it. |
| `playtime_seconds` | `INTEGER` | Total accumulated seconds played. |
| `last_played` | `TIMESTAMP` | ISO timestamp of last launch. |
| `last_installed_at` | `TIMESTAMP` | ISO timestamp of the last successful archive or folder install, including updates. Exported and synced as user state, and changes advance the sync timestamp. A blank or missing imported value preserves the local time. |
| `date_added` | `TIMESTAMP` | ISO timestamp when added to library. |
| `status` | `TEXT` | Legacy status field (migrated to `play_status`, then cleared on startup). |
| `play_status` | `TEXT` | Canonical or custom status, at most 40 characters. New games default to `Not Started`; legacy values are normalized during startup. |
| `finished_version` | `TEXT` | Free-text version the user finished, independent of `version`. Empty means not finished. Values are trimmed on save. Added with `TEXT DEFAULT ''`; existing games are never backfilled — a `Completed` game may have been updated since it was finished, so copying the installed version would be a guess. |
| `completed_at` | `TEXT NOT NULL DEFAULT ''` | When the user set the play status to `Completed` (shown as "Finished") (local ISO time with UTC offset), `''` when unknown. `update_game()` sets it when `play_status` changes to `Completed` from another status, also when the installed version is empty, keeps it on every other status change, and clears it when an explicit empty `finished_version` replaces a stored one. An explicit `completed_at` in the call wins (Undo sends the old value back); a value that is not a date is refused. Existing games stay blank. User state: exported and synced. A missing key keeps the local value, a blank one that is present counts. |
| `is_favorite` | `BOOLEAN` | Favorite flag for library filtering. |
| `thread_main_post_last_edit_at` | `TIMESTAMP` | Last edit timestamp from F95Zone thread main post. |
| `thread_main_post_checked_at` | `TIMESTAMP` | When the thread was last checked for updates. |
| `thread_completed` | `BOOLEAN DEFAULT 0` | Whether the F95 thread currently has a `Completed` prefix. Added to existing databases during `init_db()`. |
| `lc_thread_completed` | `INTEGER` | Whether the last live LewdCorner read (feed or thread page prefixes) had the `Completed` prefix: `1`, `0`, or `NULL` before such a read. An F95 page read without the prefix keeps `thread_completed` on a game with an active LC thread only while this is not `0`; an LC read without the prefix clears `thread_completed` on an LC-only game. Reset to `NULL` when the LC thread changes. Device-local: not exported, synced, or watched by the sync triggers. |
| `lc_thread_completed_at` | `TEXT` (nullable) | LC time (the feed item's or catalog entry's release time) of the feed or catalog observation that set `lc_thread_completed`, so older feed or catalog observations cannot overwrite a newer prefix change even for the same version. A live thread page read has no LC time: it clears this column, and later feed or catalog data is then compared with `lc_latest_at` only. Reset to `NULL` with `lc_thread_completed` when the LC thread changes. Device-local: not exported, synced, or watched by the sync triggers. |
| `thread_onhold` | `INTEGER` (nullable) | The thread's On Hold prefix (F95 `Onhold`, LC `On Hold`): `NULL` = unknown (existing games, games without a thread, before the first prefix read), `0` = not set, `1` = set. `update_game` keeps all three values (`coerce_thread_state`), a new F95 thread URL resets it to `NULL`. Exported in backups with the thread metadata and synced; a backup without the key keeps the stored value. |
| `thread_abandoned` | `INTEGER` (nullable) | The thread's `Abandoned` prefix, with the same three values and rules as `thread_onhold`. A change from `0` to `1` on a game that is not Archived is reported as `newly_abandoned`. |
| `thread_states_at` | `TEXT` (nullable) | When the stored `thread_onhold` and `thread_abandoned` were read, as a UTC ISO time: the time of a live read (thread page, LC feed or page), or the catalog builder's `last_seen` for the thread. Catalog states with an older or equal `last_seen` are ignored, so a stale catalog never undoes a newer read. `NULL` with the states; reset with them on a new F95 thread URL, a first F95 URL, and an LC thread change of a game with no F95 thread; exported and synced with them, but not in `SYNC_GAME_COLUMNS`, so a read that changes no state does not mark the game as changed. |
| `collections` | `TEXT DEFAULT '[]'` | JSON array of collection names the game belongs to. Read back as a decoded `list[str]`, matched against the collection list case-insensitively; names that no longer exist are hidden. Part of `SYNC_GAME_COLUMNS`, so membership changes bump the sync time. |
| `screenshots` | `TEXT DEFAULT '[]'` | JSON list of remote screenshot URLs collected from the thread starter post. Refreshed from thread page reads alongside thread edit metadata; an empty page result keeps the stored list. Read back as a decoded `list[str]` of non-empty strings, empty when none are stored. Not user-editable (`update_game` ignores it) and not part of `SYNC_GAME_COLUMNS`, so a refresh alone does not bump the sync time. |
| `overview` | `TEXT DEFAULT ''` | Overview text from the F95 thread's first post. Filled from the catalog (`f95_thread_details`), user-editable in the Info tab (see "F95 thread details" below). |
| `original_title` | `TEXT DEFAULT ''` | Original (often Japanese) title from the first post. Same fill and edit rules as `overview`. |
| `aliases` | `TEXT DEFAULT '[]'` | JSON list of other titles. `update_game` also takes plain text with one title per line (never split on commas); read back as `list[str]`. Same fill and edit rules. |
| `language` | `TEXT DEFAULT ''` | The first post's Language text as written, e.g. `English (Sonnet 5.5 & Opus 5.5), Japanese`. The UI makes `Language: <name>` filter tags from it. Same fill and edit rules. |
| `external_links` | `TEXT DEFAULT '[]'` | JSON list of the developer's http(s) links (Patreon, SubscribeStar, itch, Ko-fi, Steam, Discord) from the first post; read back as `list[str]`. Same fill and edit rules. |
| `thread_details_baseline` | `TEXT` (nullable) | Source baseline: JSON object of the resolved and detail field values wLib applied last (`title`, `developer`, `cover_image_path`, `rating`, `engine`, `overview`, `original_title`, `language`, plus `aliases`, `external_links`, and LC-only `tags`, `version`, `thread_completed`). `NULL` means never filled. A field whose stored value differs from its baseline (including a field cleared after wLib applied a value) counts as user-set and is kept until reset. Exported and synced with game metadata; accepted by `update_game` for Undo. |
| `primary_source` | `TEXT DEFAULT ''` | User-chosen primary source provider id (for example `f95`, `lc`, `dlsite`, `vndb`, `ryuugames`), or `''` for automatic order (`f95`, `lc`, `dlsite`, `vndb`, `ryuugames`). Exported and synced with game metadata; in `SYNC_GAME_COLUMNS` and the `update_game` allowlist. |
| `ignored_sources` | `TEXT DEFAULT '[]'` | JSON array of `"site:id"` strings for ignored catalog partners and saved sources turned off for this game (decoded as `list[str]` on read). Turning off an F95 thread stores `f95:<thread id>` and keeps `f95_url`. LC still uses `lc_mode`. Ignored entries are never re-added by future catalog snapshots. Exported and synced with game metadata; in `SYNC_GAME_COLUMNS` and the `update_game` allowlist. |
| `source_listings` | `TEXT NOT NULL DEFAULT ''` | JSON mapping from non-forum provider to normalized listing ID. An ID may reference a catalog listing without creating a link. The default blank value means never chosen and exports as `null`. Missing and null values preserve existing choices on import. An explicit `{}` clears choices and counts as set for fill-missing. The column participates in v1 metadata backups and sync. `update_game()` accepts `None` to undo the first choice. The migration leaves sync timestamps unchanged. |
| `metadata_field_choices` | `TEXT NOT NULL DEFAULT ''` | Field preferences (`core/metadata_preferences.py`): JSON object from field (`title`, `developer`, `cover_image_path`, `rating`, `engine`, `overview`, `original_title`, `language`) to the source the field follows on this game. A choice is a provider id (`"steam"`) or an exact listing (`"dlsite:RJ01234567"`, the ID in its provider's form). F95 and LC choices are always a bare `f95` or `lc`: they follow the thread in `f95_url` or `lc_url` and never store a thread ID. A provider that cannot give the field is dropped. A choice whose listing is not a source now stays stored (dormant) and resumes when the listing returns. Blank means never chosen and exports as `null`; missing and `null` keep local choices on import; an explicit `{}` clears them and counts as set for fill-missing. In `SYNC_GAME_COLUMNS` and the `update_game` allowlist (`None` restores never chosen, for Undo). Read back as `dict[str, str]` or `None`. |
| `metadata_personal_fields` | `TEXT NOT NULL DEFAULT ''` | JSON list of the fields the user copied as personal values (Copy in game details). A copied field stays the user's value even when it equals the source value: the resolver never applies over it and never records it as a baseline. Reset removes the field from the list. `rating` is never in it (site ratings stay read-only). Blank means never written and exports as `null`; missing and `null` keep the local list; an explicit `[]` clears it. In `SYNC_GAME_COLUMNS` and the `update_game` allowlist (`None` restores never written). Read back as `list[str]` or `None`. Separate from `thread_details_baseline` and from `locked_fields`. |
| `match_excluded` | `INTEGER NOT NULL DEFAULT 0` | 1 when the user marked the game local only: the background match review (`core/match_review.py`) never suggests a catalog match for it. Explicit Find sources and Migrate still work, and the game stays a complete entry. Decoded as `bool`. Exported with game metadata (`BOOLEAN_GAME_FIELDS`) and synced; in `SYNC_GAME_COLUMNS` and the `update_game` allowlist. A file without the key leaves the local value. |
| `match_rejections` | `TEXT NOT NULL DEFAULT '[]'` | JSON array of `"kind:id"` catalog identities the user rejected for this game (decoded as `list[str]` by `normalize_match_rejections()`: lowercase kind, deduplicated casefolded, newest 200 kept). A rejection stores every identity of the rejected group, its shown `entry_ids` and the `hidden_ids` of sites turned off, so it holds when the group key, title or grouping changes and when a site is turned on again. A group sharing any of these keys is left out of the review and of Find sources for this game only. Starts empty: nothing is inferred from missing links. Exported with game metadata and synced like `ignored_sources`; a file without the key leaves the local list. |

### Table: `game_source_state`

Device-local per-source state (`core/sources/`): metadata values, and the latest version and dev status of every identity of a game (F95 and LC included). It is never exported or synced, has no sync triggers, and is rebuilt from the installed catalog, live thread reads and the legacy `games` columns. Deleting a game cascades to its rows. Rows are kept for every identity from `game_identities()`, so an LC thread keeps its row while LC is not active for the game.

For F95 and LC the legacy `games` columns (`f95_latest_version`, `f95_latest_at`, `lc_latest_version`, `lc_latest_at`, `thread_completed`, `thread_onhold`, `thread_abandoned`, `thread_states_at`, `lc_thread_completed`, `lc_thread_completed_at`) stay the truth, because older wLib, backups and sync read and write only them. `reconcile_legacy_state()` (`core/sources/legacy_state.py`) reads the device’s disabled sites once per transaction and evaluates each game’s F95 preference once for both rows. It sets the F95 and LC rows from the columns, in the same transaction as writes by `add_game()`, `insert_wishlist_game()`, `update_game()`, `store_thread_update()`, `attach_lc_thread()`, `fill_lc_threads()`, the F95 page-read store (`update_thread_edit_metadata()`) and the catalog details fill. Backup imports and sync merges first commit their game and setting changes and invalidate the `sites_off()` cache, then reconcile in a separate `BEGIN IMMEDIATE` transaction before repicking latest values for changed source choices. This makes reconciliation use the imported `sources_off` setting. It also runs at every start (`init_db()`), for the edits of an older wLib. It never writes the columns. Code that writes these columns with its own SQL calls `reconcile_source_state_in()`. `legacy_from_rows()` (`core/sources/state.py`) is its inverse: rows built from the columns give the same columns back, and a new version or status writes only its own columns. `latest_version` and `latest_site` keep the rules of wLib 1.1.0 (see [Backend Systems](backend.md#coresources-source-provider-registry-and-field-resolver)).

| Column | Type | Description |
|--------|------|-------------|
| `game_id` | `INTEGER NOT NULL` | References `games.id` with `ON DELETE CASCADE`. |
| `source` | `TEXT NOT NULL` | Provider id (`f95`, `lc`, `dlsite`, `vndb`, `ryuugames`, `steam`, `itch`, `animesharing`). Primary key is `(game_id, source)`. |
| `external_id` | `TEXT NOT NULL` | Stable site identity for this source. |
| `origin` | `TEXT NOT NULL` | `'own'` (from the game's own thread URL or store link) or `'group'` (added via catalog `game_groups`). |
| `field_values` | `TEXT NOT NULL DEFAULT '{}'` | JSON object of resolved-candidate field values (`SourceValues`) from this source. |
| `values_at` | `TEXT NOT NULL DEFAULT ''` | ISO timestamp of the catalog build or thread page read that produced `field_values`. |
| `latest_version` | `TEXT NOT NULL DEFAULT ''` | Latest observed version of this identity. For F95 and LC it follows `f95_latest_version` / `lc_latest_version`. |
| `latest_at` | `TEXT NOT NULL DEFAULT ''` | ISO timestamp of `latest_version`, or empty when unknown. |
| `dev_status` | `TEXT NOT NULL DEFAULT ''` | Added after wLib 1.1.0. `''`, `completed`, `onhold` or `abandoned`. F95: from `thread_completed`, `thread_abandoned`, `thread_onhold` (in that order). LC-only game: from the same thread flags (LC decides them). LC thread of a game on both sites: `completed` when `lc_thread_completed` is 1, else the row keeps its own On Hold or Abandoned status (phase 1 records none: LC reads of such a game write only the legacy columns, which have no LC On Hold or Abandoned flag). |
| `status_at` | `TEXT NOT NULL DEFAULT ''` | Added after wLib 1.1.0. ISO time of `dev_status` (`thread_states_at`, or `lc_thread_completed_at` for LC Completed). |
| `live_at` | `TEXT NOT NULL DEFAULT ''` | Added after wLib 1.1.0. ISO time of the last live VNDB or Steam read of `external_id` (`LiveValuesChecker.mark_read()`). A full update check reads the source again only 20 hours later; a row for another `external_id` counts as never read. VNDB rows also get `dev_status` from VNDB (`completed`, `''` in development, `abandoned` cancelled) with its `status_at`. |

`idx_game_source_state_source(source, external_id)` indexes lookups by source identity.

`field_values` and `values_at` are the compatibility projection of the field evidence below: the resolver prefers `source_field_evidence` and reads `field_values` only for fields that have no evidence yet.

### Table: `source_field_evidence`

Device-local, added after wLib 1.1.0 (metadata-resolution foundations, `core/sources/evidence_storage.py`). The current, freshest observation of each field of each exact listing a game uses. Never exported, synced or backed up, and no sync trigger watches it, so writing it never moves `sync_local_modified_at`. Older wLib ignores the table. Deleting a game cascades to its rows.

| Column | Type | Description |
|--------|------|-------------|
| `game_id` | `INTEGER NOT NULL` | References `games.id` with `ON DELETE CASCADE`. |
| `source` | `TEXT NOT NULL` | Provider id. |
| `external_id` | `TEXT NOT NULL` | Normalized listing ID at that provider. |
| `scope` | `TEXT NOT NULL DEFAULT ''` | `''` for the listing's own (selected) edition; another qualifier (such as `release:<id>`) is kept but never selected. |
| `field` | `TEXT NOT NULL` | A resolved field (`title`, `developer`, `cover_image_path`, `rating`, `engine`, `overview`, `original_title`, `language`). Primary key is `(game_id, source, external_id, scope, field)`. |
| `path` | `TEXT NOT NULL` | `catalog`, `page`, `live`, `purchase`, `extension`, or `unknown` (seeded from a `game_source_state` row written before field evidence). |
| `observed_at` | `TEXT NOT NULL DEFAULT ''` | ISO time the source was observed: the catalog row's `last_seen` (detail fields: `fetched_at`), or the read time. Never the snapshot publication time. `''` when unknown. |
| `value` | `TEXT NOT NULL DEFAULT ''` | JSON: a string, or `{"rating", "rating_count"}` for the rating pair. |
| `availability` | `TEXT NOT NULL DEFAULT 'usable'` | Stored rows are usable observations; missing, failed and partial reads are never stored and never erase a row. |

**Retention**: one row per key; an observation replaces the stored one only when it is fresher (a known time beats an unknown one, a later time wins, equal times prefer direct evidence to a catalog copy). A resolve pass with the catalog on removes the rows of listings that are no longer an identity or an active source of the game. Availability changes that depend on the device (a site turned off, LC Plus, a removed catalog listing) are evaluated when reading, not stored.

### Table: `game_field_origins`

Device-local, added after wLib 1.1.0. Where each applied field value came from. Same export, sync and trigger rules as `source_field_evidence`; deleting a game cascades. A field without a row has an unknown origin: values applied before this table existed stay unknown until a resolve pass accepts a value again.

| Column | Type | Description |
|--------|------|-------------|
| `game_id` | `INTEGER NOT NULL` | References `games.id` with `ON DELETE CASCADE`. |
| `field` | `TEXT NOT NULL` | Resolved field. Primary key is `(game_id, field)`. |
| `source`, `external_id`, `scope` | `TEXT NOT NULL` | The listing the accepted value came from. |
| `path`, `observed_at` | `TEXT NOT NULL` | The evidence the value came from (`unknown` and `''` for a projection value). |
| `reason` | `TEXT NOT NULL` | Selector reason when accepted: `selected`, `inherited` or `automatic`. |
| `value` | `TEXT NOT NULL DEFAULT ''` | The normalized accepted value; when the game's value differs, the user changed it since. |

A row changes only when the baseline rules accept the chosen value (written, or equal and recorded in `thread_details_baseline`). Locked fields, user edits and intentional blanks keep their row. The rating site shown in the library (`rating_site`) comes from this row only.

### Table: `game_links`

Store identities are added by `init_db()` without changing `games.f95_url`.
Existing games start with no links.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `INTEGER PRIMARY KEY` | Local link identity. |
| `game_id` | `INTEGER NOT NULL` | References `games.id`, with `ON DELETE CASCADE`. |
| `source` | `TEXT NOT NULL` | `dlsite`, `steam`, `itch`, `fanza`, `patreon`, `subscribestar`, `gumroad`, `vndb`, `ryuugames`, or `other`. |
| `external_id` | `TEXT NOT NULL` | Stable site identity derived by `core/store_links.py`. |
| `url` | `TEXT NOT NULL` | HTTP(S) URL, without fragment or tracking query. Product identity queries (`cid` and `p`) are retained. |
| `origin` | `TEXT NOT NULL` | `f95_post`, `page`, `user`, or `backup`. |
| `created_at` | `TIMESTAMP` | ISO timestamp when the row was inserted. |

`UNIQUE(game_id, source, external_id)` prevents duplicate identities within a
game. The non-unique `idx_game_links_identity(source, external_id)` index allows
lookups to report multiple matching games without choosing one to merge.
`find_games_by_links` matches exact work IDs only; `patreon`, `subscribestar`,
`gumroad`, and `other` never match games. F95 URLs are not stored here.

`get_game_links(game_id)` returns `{source, id, url}` records in insertion order.
`replace_game_links(game_id, origin, links)` normalizes incoming URLs and replaces
only rows from that origin. An identity already held by another origin stays
with that origin. Identical rows are not rewritten; changed URLs are deleted
and inserted. `sync_game_links_insert` and `sync_game_links_delete` advance
`sync_local_modified_at` using the same monotonic UTC rule as game changes.
No-op replacements leave the sync timestamp unchanged.

### Table: `steam_shortcuts`

Records device-local Steam shortcut state by `(account_id, game_id)`. `game_id`
references `games.id` with `ON DELETE CASCADE`; `app_id` holds the Steam shortcut
ID, while `state` and `art_key` track synchronization and artwork. The records
and Steam account settings are not exported or synced. See [Steam shortcuts and headless launches](backend.md#steam-shortcuts-and-headless-launches)
for how shortcut files are updated.

### Table: `game_launch_targets`
Stores additional executable targets for games that ship with multiple playable parts or hold extra installed versions. The canonical default executable remains `games.exe_path`; this table only contains extra named targets.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `INTEGER` | Primary Key. |
| `game_id` | `INTEGER` | Parent `games.id`. Deleted automatically with the parent game. |
| `label` | `TEXT` | User-facing target name, such as `Part 2`, `Bonus`, or `v0.8.2`. |
| `exe_path` | `TEXT` | Absolute path to the additional executable. |
| `sort_order` | `INTEGER` | Display order after the canonical default target (for ordinary targets). |
| `version` | `TEXT NOT NULL DEFAULT ''` | Version string of a version target, or empty for ordinary targets (or kept versions whose version text was unknown). Added additively by `_migrate_schema()`. |
| `install_root` | `TEXT NOT NULL DEFAULT ''` | Install folder of a version target when known (`''` means detect when needed). Checked against the host on backup import like executable paths. Added additively by `_migrate_schema()`. |
| `version_kind` | `TEXT NOT NULL DEFAULT ''` | `''` for an ordinary target, `kept` for a version kept by an update, `installed` for a version installed or manually marked by the user, or `part` for a part of the game (season, episode, chapter; its `label` is the part's name). Any non-empty kind gives the row its own install folder, even when `version` is empty; `is_part_target()` tells parts from versions. wLib 2.0.0 reads `part` as `installed`. Unknown non-empty kinds written by a newer wLib read as `installed`. Added additively by `_migrate_schema()`. |
| `trial_root` | `TEXT NOT NULL DEFAULT ''` | Install folder of the version being tried after an update with "Keep until I've tried the new version"; empty means no open question. The question is open when `version_kind` is `kept`, `trial_root` is non-empty, and `games.exe_path` is inside `trial_root`. Device-local: never exported or synced, preserved by executable on local backup import, and rebased when the game moves. Added additively by `_migrate_schema()`. |
| `trial_seconds` | `INTEGER NOT NULL DEFAULT 0` | Play time in seconds recorded for the version inside `trial_root` since the update. Device-local: never exported or synced, preserved by executable on local backup import. Added additively by `_migrate_schema()`. |
| `launch_mode` | `TEXT NOT NULL DEFAULT ''` | The target's own launch mode, with the same values and rules as `games.default_launch_mode`; empty means "Same as game". A kept version gets the old default's mode; an update that installs new files for the target clears it. Device-local: never synced. Exported with the launch targets in backups; an import without the key keeps the mode of the local target with the same executable. Added additively by `_migrate_schema()`. |
| `created_at` | `TIMESTAMP` | ISO timestamp when the target was created. |
| `updated_at` | `TIMESTAMP` | ISO timestamp when the target was last changed. |

### Tables: `companion_tools` and `game_companion_tools`

`init_db()` creates both tables additively. Existing libraries start with no tools or overrides. Tool names have a unique index using `COLLATE NOCASE`; definitions are listed by `sort_order, id`.

| `companion_tools` column | Type / default | Meaning |
|---|---|---|
| `id` | INTEGER primary key, autoincrement | Local tool identity. |
| `name` | TEXT NOT NULL | Unique display name, ignoring case. |
| `kind` | TEXT NOT NULL | `wine`, `native`, or `command`. |
| `path` | TEXT NOT NULL DEFAULT '' | Executable path; empty for Command tools. |
| `arguments` | TEXT NOT NULL DEFAULT '' | Arguments, or the full Command line. |
| `show_on_all_games` | INTEGER NOT NULL DEFAULT 1 | Inherited visibility. |
| `sort_order` | INTEGER NOT NULL DEFAULT 0 | Display order. |
| `created_at` | TIMESTAMP | Creation timestamp. |
| `updated_at` | TIMESTAMP | Last change timestamp. |

| `game_companion_tools` column | Type | Meaning |
|---|---|---|
| `game_id` | INTEGER NOT NULL | References `games(id) ON DELETE CASCADE`. |
| `tool_id` | INTEGER NOT NULL | References `companion_tools(id) ON DELETE CASCADE`. |
| `visible` | INTEGER NOT NULL | Explicit visibility override. |

`(game_id, tool_id)` is the composite primary key. No row means follow the tool's default; resetting removes the row. Deleting either the game or tool removes its overrides. These machine-specific tables do not mark shared sync data changed.

Semantic backups export definitions without IDs under `settings.paths.companion_tools`, and explicit overrides by tool name under each game's `launch_config.companion_tools`. Imports merge names ignoring case and retain local IDs. On Linux, definitions whose executable is not on the host are skipped; Windows keeps imported Linux definitions unchanged because tools only run on Linux. Overrides resolve after importing tools; backups without these fields preserve local data.

### Table: `play_sessions`

Each tracked launch adds one row. `(game_id, started_at)` is indexed; deleting a game cascades to its sessions.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `INTEGER` | Local primary key; excluded from JSON backups. |
| `game_id` | `INTEGER NOT NULL` | Foreign key to `games(id) ON DELETE CASCADE`. |
| `version` | `TEXT NOT NULL DEFAULT ''` | Raw installed version captured before launch. |
| `started_at` | `TEXT NOT NULL` | ISO start timestamp. |
| `ended_at` | `TEXT` | ISO exit timestamp, null until the final tick. A crash leaves it null. |
| `duration_seconds` | `INTEGER NOT NULL DEFAULT 0` | Time counted toward the game's playtime. |

`(game_id, started_at)` names a session: two rows of one game with the same start moment are the same session (`core/play_history.py`). wLib before 1.0 wrote times without a UTC offset. `_add_session_offsets()` adds the local offset to those values once and leaves all others byte for byte. The update trigger is dropped before it and created again after it, so the step does not mark the library as changed.

INSERT, UPDATE, and DELETE triggers on this table bump `sync_local_modified_at` using the same monotonic timestamp statement as game changes. Both new game version columns belong to `SYNC_GAME_COLUMNS`. Settings triggers are recreated on startup so upgrades also track the new `update_notifications` general setting (`on` by default, `off` to disable).

### Tables: `removed_games`, `removed_play_sessions` and `forgotten_games`

Play history of games that left the library (`core/play_history.py`; the operations are in [Backend](backend.md)). `removed_games` has one row per kept history:

| Column | Type | Description |
|--------|------|-------------|
| `uid` | `TEXT PRIMARY KEY` | The `sync_uid` the game had. |
| `title`, `developer`, `engine`, `tags`, `f95_url`, `lc_url` | `TEXT NOT NULL DEFAULT ''` | As they were at the removal. |
| `links` | `TEXT NOT NULL DEFAULT '[]'` | Store links as JSON. |
| `playtime_seconds` | `INTEGER NOT NULL DEFAULT 0` | Total playtime, also the part without a session. |
| `last_played`, `last_played_version`, `play_status`, `completed_at`, `date_added` | `TEXT NOT NULL DEFAULT ''` | Copies of the game's columns. |
| `removed_at` | `TEXT NOT NULL DEFAULT ''` | Local ISO time with UTC offset of the removal. |

`removed_play_sessions` has the columns of `play_sessions` with `uid` in place of `game_id`; it references `removed_games(uid) ON DELETE CASCADE` and is indexed on `(uid, started_at)`. `forgotten_games` holds only `uid` (primary key) and `at` (the time): identities whose history must never be kept again. It names no game.

All three have sync triggers, and they travel with the user-state section of backups and sync (`play_history`, see **JSON Migration Backups**). No library query reads them, so a removed game shows in no list and gets no update check. Older wLib versions ignore the tables.

### Table: `removed_game_numbers`

The number (`games.id`) of each game that a sync or a restored library copy removed, by its `sync_uid`. Save backups, sandboxes and web player data are kept in folders with that number, so `apply_library_backup()` gives it back when a game with the same `uid` is created again (`database.keep_game_number()`, `take_game_number()`). Numbers are never used twice (`AUTOINCREMENT`), so the old one is free. Device-local: not exported, not synced, watched by no sync trigger. Older wLib ignores the table.

| Column | Type | Description |
|---|---|---|
| `uid` | `TEXT PRIMARY KEY` | The `sync_uid` the game had. |
| `game_id` | `INTEGER` | The number it had. The row goes when the game gets it back. |

### Table: `game_version_events`

Device-local install and version lifecycle history for each game, shown alongside sessions in the Journal tab. Created additively by `_migrate_schema()` with `CREATE TABLE IF NOT EXISTS` and indexed on `(game_id, at)` (`idx_game_version_events_game_at`). Deleting a game cascades to its rows; uninstalling a game while keeping it in the library keeps its rows. Never exported, synced, or watched by sync triggers; older wLib versions ignore it. Writers record events after their main database step commits, and a failed event write is logged and never fails the action.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Local primary key. |
| `game_id` | `INTEGER NOT NULL` | Foreign key to `games(id) ON DELETE CASCADE`. |
| `version` | `TEXT NOT NULL DEFAULT ''` | Trimmed version string for the event, or empty when unknown. |
| `kind` | `TEXT NOT NULL` | Event kind: `installed` (archive install or update), `kept` (previous version kept during an update), `added` (another version installed side-by-side), `made_default` ("Make default" swap), or `removed` (pruned by the kept-version limit, "Uninstall this version", or full uninstall). Unknown kinds written by a newer wLib are preserved on read and shown as "Changed". |
| `at` | `TEXT NOT NULL` | Local ISO timestamp with UTC offset when the event occurred. |

### Table: `download_jobs`

The device-local download queue that `core/downloads/queue.py` owns. One row per in-app download (file host or torrent). It is never exported, synced or included in diagnostics, has no sync triggers, and holds no download link, tracker address or passkey. `game_id` has no foreign key: the queue removes a deleted game's jobs together with their data (`DownloadQueue.forget_game`). Access goes through `list_download_jobs`, `insert_download_job` (appends at the end unless a `position` is given), `update_download_job` (refuses `id`, `kind` and `created_at`), `reorder_download_jobs` and `delete_download_job`.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `TEXT PRIMARY KEY` | Job id; also the worker's job id. |
| `kind` | `TEXT NOT NULL` | `host` or `torrent`. |
| `game_id` | `INTEGER NOT NULL` | The game the download is for. |
| `title`, `version` | `TEXT NOT NULL DEFAULT ''` | Shown on the row; `version` is the build's version. |
| `position` | `INTEGER NOT NULL DEFAULT 0` | Queue order, lowest first (indexed). |
| `state` | `TEXT NOT NULL` | `preparing`, `queued`, `retry_wait`, `held`, `running`, `paused`, `attention` or `ready`. |
| `reason` | `TEXT NOT NULL DEFAULT ''` | Extra state detail, such as `game` or `battery` for `held`, or `seed_prompt`. |
| `error_code`, `error_text` | `TEXT NOT NULL DEFAULT ''` | Failure code from `core/downloads/failures.py` and the original message, in English. |
| `error_message` | `TEXT NOT NULL DEFAULT ''` | JSON. The same message with its name and values (`to_record()` in `core/messages.py`), so that the reason shows in the language in use. When its English text is not `error_text`, an older wLib changed the row, and `error_text` counts. Empty for a text that is no message. Added with `ALTER TABLE`; older versions ignore it. |
| `source` | `TEXT NOT NULL DEFAULT '{}'` | JSON. Host: the build identity (`site`, `label`, `section`, `platform`, `host`, `part`, plus the mirror's own label `mirror` and `copy`, the count of earlier identical mirrors in the thread). `site` is `f95`, `lc`, `dlsite` or `ryuugames`; a job without it is F95. A DLsite job adds `workno` and `site_id`, and when it is done `archive_parts` (the file names of every part). Torrent: `rpdl_id` and `info_hash`. |
| `bytes_done`, `bytes_total` | `INTEGER` | Last known progress; `bytes_total` is null when unknown. |
| `retries`, `retry_at` | `INTEGER`, `REAL` | Automatic network retries used, and the epoch time of the next one. |
| `created_at`, `updated_at`, `finished_at` | `REAL` | Epoch seconds. |

### Table: `dlsite_purchases`

The device-local cache of the signed-in DLsite account's purchases (design D2), written by `core/dlsite_purchases.py`. It is never exported, synced or included in diagnostics and has no sync triggers. `replace_dlsite_purchases(rows)` replaces the whole list after a read, `get_dlsite_purchases()` returns it by work number, `dlsite_purchase_summary()` gives the count and read time, and `clear_dlsite_purchases()` empties it on sign-out. The migration creates it with `CREATE TABLE IF NOT EXISTS`; wLib 1.1.0 ignores it.

| Column | Type | Description |
|--------|------|-------------|
| `workno` | `TEXT PRIMARY KEY` | DLsite work number (`RJ…`, `VJ…`, ...). |
| `site_id` | `TEXT` | DLsite folder of the work (`maniax`, `pro`, `soft`, ...); the download page lives under it. |
| `work_type`, `age_category` | `TEXT` | DLsite work type (`RPG`, `ADV`, ...) and age category; only game work types are offered for import. |
| `name_en`, `name_ja` | `TEXT` | Work titles. |
| `maker_id`, `maker_name` | `TEXT` | Circle. |
| `image_url` | `TEXT` | Cover. |
| `genre_ids` | `TEXT DEFAULT '[]'` | JSON list of DLsite genre ids; only ids the catalog tag map knows become tags. |
| `content_count` | `INTEGER DEFAULT 0` | Number of files of the work (split downloads). |
| `regist_date`, `sales_date`, `upgrade_date` | `TEXT` | DLsite dates; `upgrade_date` is stored for later update detection and not read yet. |
| `read_at` | `TEXT` | UTC time of the read that wrote the row. |

### Table: `source_health`

Device-local record of the last provider update-check outcome per `(site, operation)` (`core/sources/health.py`). It is never exported, synced, or watched by sync triggers; older wLib versions ignore it. `write_source_health()` writes every outcome of one check in one `BEGIN IMMEDIATE` transaction when the check ends (also on cancel). A success sets `last_success_at` and clears `state`, `code`, `first_failed_at`, `last_failed_at`, `retry_at`, `game_ids`, and `pending`. `get_source_health()` drops `game_ids` that are no longer in `games`, and `mark_source_health_seen()` clears `pending` on every row.

| Column | Type | Description |
|--------|------|-------------|
| `site` | `TEXT NOT NULL` | Provider id (`f95`, `lc`, `vndb`, `ryuugames`, `steam`, …). Composite primary key is `(site, operation)`. |
| `operation` | `TEXT NOT NULL` | Check operation: `versions` (F95, LC, Ryuugames) or `values` (VNDB, Steam, F95 info refresh). |
| `state` | `TEXT NOT NULL DEFAULT ''` | Provider failure state (`cooldown`, `sign_in_required`, `extension_required`, `browser_check`, `unreachable`, `server_error`), or `''` when the last outcome succeeded. |
| `code` | `TEXT NOT NULL DEFAULT ''` | Error code or HTTP status code; holds no URLs or titles. |
| `first_failed_at` | `TEXT NOT NULL DEFAULT ''` | UTC ISO timestamp when the current failure streak started, or `''`. |
| `last_failed_at` | `TEXT NOT NULL DEFAULT ''` | UTC ISO timestamp of the latest recorded failure, or `''`. |
| `last_success_at` | `TEXT NOT NULL DEFAULT ''` | UTC ISO timestamp of the latest recorded success, or `''`. |
| `retry_at` | `TEXT NOT NULL DEFAULT ''` | UTC ISO timestamp when retry is allowed (for example F95 cooldown), or `''`. |
| `game_ids` | `TEXT NOT NULL DEFAULT '[]'` | JSON list of affected `games.id` integers from the last failing check. |
| `pending` | `INTEGER NOT NULL DEFAULT 0` | `1` when a bulk check recorded a new failure that the user has not seen on the Updates page yet, else `0`. |

### Table: `settings`
A simple generic key-value store for application-wide persistence.

| Column | Type | Description |
|--------|------|-------------|
| `key` | `TEXT` | Primary Key string matching a setting name (e.g. `proton_path`). |
| `value` | `TEXT` | Setting string value. Rehydrated in Python/Vue depending on type. |

Notable launcher settings include `proton_path`, `wine_prefix_path`, `enable_logging` (per-game launch output, default `false`), and `rpgmaker_linux_runner_path`. The RPG Maker Linux runner path is optional; when empty, wLib detects common external install locations at runtime instead of storing a derived path.

The global launch commands are the settings `pre_launch_command` and `post_exit_command` (exported with the machine settings in `PATH_SETTINGS_KEYS`, not checked against the host, never synced) and `launch_commands_review` (`"1"` while imported global commands wait for Allow; device-local). The EasyRPG settings `easyrpg_player_path`, `easyrpg_rtp_2000` and `easyrpg_rtp_2003` are machine paths in `PATH_SETTINGS_KEYS`; empty means the host player or wLib's own copy, and the default RTP.

`sandbox_new_games` and `block_network_new_games` both default to `false` and
belong to `GENERAL_SETTINGS_KEYS` and `BOOLEAN_SETTINGS_KEYS`, so general-settings
backups and sync carry them and changes advance the local sync timestamp (files
without either key leave the local value unchanged).
`resolve_new_game_isolation_defaults()` resolves both defaults in one place for
`add_game()`, `insert_wishlist_game()`, and external-library imports
(`apply_library_backup(..., apply_block_network_default=True)`): explicit values
always win, and on Windows `block_network_new_games` applies only when the new
game starts with `sandbox_enabled` on. wLib backups and sync leave a missing
`block_network` at `0` so older devices do not enable network blocking across
synced libraries, while still applying `sandbox_new_games` for missing sandbox
values. Changing either default leaves existing games unchanged.
`sandboxie_custom_path` defaults to an empty string and belongs to the
machine-specific `PATH_SETTINGS_KEYS`; path backups include it when selected,
while foreign-host paths are reported and skipped on import.

`set_sandbox_for_all_games(enabled)` updates the preference in one `UPDATE` and
returns the IDs of the games whose value changed; `set_sandbox_for_games(ids, enabled)`
sets it for some games, which gives an exact Undo. Like other launch configuration,
this preference does not advance the shared metadata sync timestamp. Sandbox
storage under `<data dir>/sandbox/<game id>/` is excluded from JSON backups and
sync. Missing sandbox fields in older backups preserve a matched game's local
value.

`stats_enabled` (`"true"`/`"false"`, missing or blank means on) decides if the Stats page exists and if wLib keeps the play history of a removed game (`play_history.stats_enabled()`). It is in `GENERAL_SETTINGS_KEYS` and `BOOLEAN_SETTINGS_KEYS`. Turning it off deletes nothing; while it is off, a removal stores only the identity in `forgotten_games`.

`auto_update_check_frequency` (`start`, `daily`, `weekly`, `monthly`, `catalog` or `off`) is how often wLib checks the library by itself (`core/update_frequency.py`). It is in `GENERAL_SETTINGS_KEYS`. `auto_update_check` stays for wLib 2.0.0 and older, which know only `weekly`, `monthly` and `off`: both keys are written in one transaction, and the old one gets `weekly` for `start` and `daily`, and `off` for `catalog` ("Catalog only": no check, updates come from the game catalog). The new key counts only while the old key still has the value that belongs to it; else an older wLib or an old backup changed the old key, and that one wins. A missing or unknown new key also means the old one.

Other persisted keys: `auto_update_check` (`weekly` by default), `last_update_check` (the last completed check of the whole library) and `last_update_check_try` (the last one, however it ended) and `last_update_check_failures` (failed ones in a row, or `cancelled`; all three local-only), `update_notifications` (`on` by default), `library_folder` (default), `library_folders` (JSON array of paths, seeded from the existing default), `library_folder_pattern` (`{creator}/{title}/{version}`), `downloads_folder` (XDG Downloads with a `~/Downloads` fallback), `download_detection_enabled` (`true`), `dismissed_download_archives` (`[]`, local-only), `catalog_enabled` (`"1"`/`"0"`, missing means on, local-only), `urm_rpa_path` (empty by default), `f95_full_versions_since` (UTC time when this database first met a wLib that keeps the words of an F95 version, see "Skipped releases" in [backend.md](backend.md); local-only), `whats_new_seen_version` (the last app version whose "wLib updated" notice this device showed or skipped, empty by default, local-only: never exported or synced), `language` and `translation_file` ([Localization](localization.md#the-language-in-use); local-only), and `language_notice_seen` (`"true"` once the notice about the language has shown or the user chose a language; local-only).

`metadata_field_order` is the user's global source order per field (`core/metadata_preferences.py`): a JSON object `{field: [provider, ...]}`. It is sparse: a field that is not in the object uses the automatic order, and providers left out of a list follow it in built-in order. Only providers that can give the field are kept; repeats, unknown fields and unknown providers are dropped on read and import (a newer wLib may know more). Blank (never set) and `{}` (an explicit reset of every field) both mean automatic, but only `{}` replaces another device's orders in a backup or sync: a file without the key, or with a blank value, keeps the local orders. It is in `GENERAL_SETTINGS_KEYS` (wLib 1.1.0 ignores it). The bridge writes one field at a time with `modify_setting()`, a read and write in one `BEGIN IMMEDIATE` transaction, so two saves of different fields never lose each other. A device that turns a provider off keeps the order unchanged; the provider is skipped there.

`discover_hidden` is the Hidden list of the Discover page (`core/discover_hidden.py`): the JSON object `{"games": [{"title": "…", "ids": ["f95:123", "dlsite:RJ…"]}], "developers": ["Studio X"], "tags": ["netorare"]}`, newest entries last. A game entry holds the listings its card showed as its own. `normalize()` drops unusable items and duplicates (a shared listing ID, `developer_key()` or `tag_key()`) and keeps at most 5,000 games, 1,000 developers and 500 tags with 300 characters per text; `add()` refuses a new entry of a full kind. Every write goes through `modify_setting()`. The setting is in `GENERAL_SETTINGS_KEYS`, so exports, backups and sync carry it and the settings triggers watch it. It is not in `get_settings()`; only Discover reads it. **Import rule** (`_import_setting_groups()`): a missing, blank, malformed or unreadable value keeps the local list, also in a mirror. A mirror (a sync that applies a newer file) replaces the list; an emptied list is an object with three empty lists, so it travels. Every other import, in both merge modes, adds the file's entries to the local ones (`merge()`): local entries keep their title and order, a game that shares a listing with a local entry adds its other listings to it, and an entry over a limit is not added. wLib 2.0.0 and older ignore the key and leave it in the database.

`discover_saved_searches` holds the saved searches of the Discover page and the default one (`core/discover_searches.py`): the JSON object `{"searches": [{"name": "My VNs", "search": "academy", "filters": {"includeSites": ["vndb"], "sort": "rating"}}], "default": "My VNs"}`, in the order they were saved. The name is the identity, compared without case; `default` is one of the names or `""`. `filters` uses the field names of `DiscoverViewState` in `ui/src/utils/discoverView.ts`; a field with its default value is left out. `includeDevelopers` holds the exact developer filter; an older wLib keeps the key but shows the search without it. The same goes for `includeLanguages` (names of `DISCOVER_LANGUAGES`) and `unknownLanguage` (also games without a known language), which is stored only together with a language. Limits: 50 searches, names of 1 to 40 characters, 200 characters of search text, 32 filter keys, 200 values per list and 200 characters per value. `normalize()` checks only the shape: an unknown site, sort or filter key (a string, number, boolean or list of strings) stays, so an entry of a newer wLib survives a change to another entry. Every write goes through `modify_setting()`. The setting is in `GENERAL_SETTINGS_KEYS`, so exports, backups and sync carry it and the settings triggers watch it. It is not in `get_settings()`; only Discover reads it. **Import rule** (`_import_setting_groups()`): a missing, blank, malformed or unreadable value (also `{}`, or a list with only unusable entries) keeps the local ones, also in a mirror; one bad entry among good ones is dropped. A mirror replaces the searches and the default; an emptied list is an object with an empty `searches` list, so it travels. Every other import, in both merge modes, uses `merge()`: local searches win on the same name, new names go last up to the limit, and the file's default is taken only when there is no local one and that search exists after the merge. wLib 2.0.0 and older ignore the key and leave it in the database.

`discover_taste` holds the choices of the "Your taste" window of Discover (`core/discover_taste.py`): the JSON object `{"boost": ["strategy"], "ignore": ["sandbox"]}`, newest tags last. Names compare by `tag_key()`, and a tag is in one list only. `normalize()` drops unusable names and repeats (a tag in both lists stays boosted) and keeps at most 200 tags per list with 300 characters per name; `set_choice()` refuses a new tag of a full list. A tag that the catalog does not know stays stored. Every write goes through `modify_setting()`. The setting is in `GENERAL_SETTINGS_KEYS`, so exports, backups and sync carry it and the settings triggers watch it. It is not in `get_settings()`; only Discover reads it. **Import rule** (`_import_setting_groups()`): a missing, blank, malformed or unreadable value (also `{}`, or lists with only unusable names) keeps the local choices, also in a mirror. A mirror replaces both lists; a reset is an object with two empty lists, so it travels. Every other import, in both merge modes, adds the file's tags up to the limit (`merge()`), and the local choice wins for a tag in both. wLib 2.0.0 and older ignore the key and leave it in the database.

`discover_seen_until` holds the date of the last "Mark all as seen" in Discover (`core/discover_seen.py`): a UTC time in the format of the catalog builder, `2026-12-25T06:00:22Z`. Games that the catalog added later are new. Blank means not set, also after an Undo of the first mark. Every write goes through `modify_setting()`. The setting is in `GENERAL_SETTINGS_KEYS`, so exports, backups and sync carry it and the settings triggers watch it. It is not in `get_settings()`; only Discover reads it. **Import rule** (`_import_setting_groups()`): the later of the local and the incoming date stays, in both merge modes and also in a mirror, because an earlier date would bring back games that the user has marked. A missing, blank or malformed date, and one more than a day in the future, keeps the local one. So an Undo does not travel to a device that already has the later date, and that device can bring the later date back. wLib 2.0.0 and older ignore the key and leave it in the database.

`discover_seen_start` is the start date: the newest date of the first catalog with dates that this device had. It counts only while `discover_seen_until` is not set. It is written once, when the Discover index gets ready. It is **device-local** (not in `GENERAL_SETTINGS_KEYS`) and is never exported, backed up or synced: the start date of a fresh install is today, and as the later date it would clear the new games of the other devices.

`game_tracking_policy` is the global version and status tracking policy (`core/tracking_policy.py`): the same JSON shape as `games.tracking_policy`. A role that is not in the object, or `{"mode": "automatic"}`, is automatic (automatic roles are not stored). Blank (never set) and `{}` (an explicit reset) both mean automatic, but only `{}` replaces another device's policy in a backup or sync; a file without the key, a blank value or only unknown sources keeps the local policy. It is in `GENERAL_SETTINGS_KEYS` (wLib 1.1.0 ignores it). The bridge writes one role at a time with `modify_setting()`. A device that turns a provider off keeps the policy; the provider is skipped there.

`download_policy` is the global download source preference (`core/download_policy.py`): `{"order": [site, ...], "prefer_purchases": true}`. A missing or empty `order` is automatic (the newest version's site opens first), and `prefer_purchases` false is not stored. Sites left out of the order follow it in the automatic order. Blank (never set) and `{}` (an explicit reset) both mean automatic, but only `{}` replaces another device's policy in a backup or sync; a file without the key, a blank value or only unknown sites keeps the local policy. It is in `GENERAL_SETTINGS_KEYS` (wLib 1.1.0 ignores it). The bridge writes it with `modify_setting()` (`set_download_policy`, `reset_download_policy`). A device that turns a site off keeps the order; the site is skipped there and the picker says why.

`sources_off` is a JSON list of provider ids the user turned off in Settings or setup (design D11), kept in provider order with unknown ids dropped; missing means `[]`. It is in `GENERAL_SETTINGS_KEYS`, so backups and sync carry it (wLib 1.1.0 ignores it). Three device-local policy keys sit outside `GENERAL_SETTINGS_KEYS` (never exported, synced, or included in sync change timestamps): `sources_override_enabled` (`"true"`/`"false"`, default `"false"`), `sources_off_override` (normalized JSON list of provider ids turned off on this device when `sources_override_enabled` is `"true"`, where `[]` explicitly enables every site even when shared `sources_off` disables some), and `local_only` (`"true"`/`"false"`, default `"false"`, suppresses automatic game-related network activity on this device). `get_settings()` publishes these stored keys plus the read-only derived `effective_sources_off` list; `save_settings()` writes only the supplied keys and never writes effective values back to `sources_off`. The process-wide policy cache reads the database independently of a caller’s settings snapshot. If a save invalidates the cache during a read, the reader retries. A database read error temporarily blocks automatic requests and leaves the cache empty. `dlsite_session` (the DLsite cookies and User-Agent, JSON) and `dlsite_session_state` (`connected` or `expired`) are device-local credentials: never exported, synced, logged or included in diagnostics.

`lc_feed_read_at` (`Games`), `lc_feed_read_at_ai` (`AI`) and `lc_feed_read_at_ai_plus` (`AI+`) store the newest LewdCorner feed item timestamp from a successful read of that feed category. A missing value means the category was never read. A category that failed, was refused, was empty or hit the page limit before its old cursor keeps its value, while the others move. Only a library-wide update check that applied the feed to every LC game saves them, at the end of the check; a check of selected games or a cancelled check (also one cancelled after the LC step) keeps the old values, so the next check reads the skipped items again. The library-wide check stores the feed items it read for the Archived LC games it leaves out (no request, no result), so the saved values never hide their items once they are unarchived. They are device-local and excluded from backups and sync. The per-game version fields travel with library metadata.

Download queue settings (`core/downloads/queue_settings.py`) are device-local and not in `GENERAL_SETTINGS_KEYS`: `download_limit_kib` (shared download speed limit for file hosts and torrents in KiB/s, `0` = unlimited), `download_max_active` (downloads at once, `1`–`5`, default `2`), `download_pause_while_playing` (`true` by default) and `download_pause_on_battery` (`false` by default). A missing or invalid value reads as the default. When `download_limit_kib` was never saved, startup copies `torrent_download_limit_kib` into it once; the old key stays in place for older versions and is no longer read.

Closing and notifications: `close_behavior` (`ask` by default, `finish`, `tray` or `quit`; an unknown value counts as `ask`; what closing the window does) and `keep_awake_downloads` (`false` by default; no automatic sleep while a download runs) are device-local and not in `GENERAL_SETTINGS_KEYS`. `smooth_scrolling` (a missing value means on; only `"false"` turns it off) is device-local too: whether scrolling glides from the next start on. The page writes it from the Animations setting; the system's reduced motion is read at each start and not stored (`core/smooth_scrolling.py`). `download_notifications` (`on` by default, `off`; a missing value means on) is in `GENERAL_SETTINGS_KEYS`, so backups and sync carry it; an invalid or blank imported value is skipped, like `update_notifications`. See [Process Lifetime](architecture.md#process-lifetime).

`get_library_folders()` returns `(folders, default)` and repairs drift: a missing default is prepended, or the first listed folder becomes the default when none is set. A non-empty list always contains exactly one default. Settings strip paths and deduplicate by realpath; both keys can be cleared together.

`custom_play_statuses` stores a JSON list of user-defined names (default `[]`). Removing a name through Settings resets affected games to `Not Started` atomically with the setting update. `urm_rpa_path` stores the optional URM source archive path (default empty). Neither requires a schema change. Backups include the status list under general settings and URM under machine-specific paths; game statuses survive imports without settings.

`collections` stores the ordered JSON list of user-defined collection names (default `[]`). `get_collections()` validates it on read like custom play statuses: names of 1–40 characters, unique ignoring case, never `All` (reserved for the built-in tab). `create_collection`, `rename_collection`, `delete_collection`, and `set_game_collections` rewrite the setting and the affected games' `collections` column in one transaction; `reorder_collections` rewrites only the setting. `create_collection` and `rename_collection` also read `library_filter_presets` inside the same `BEGIN IMMEDIATE` transaction and refuse any name already used by a smart collection (case ignored) with `A collection named '<name>' already exists`. Renames rewrite matching memberships (case-insensitive) so members are kept; deletes strip only that membership. `collections`, `library_filter_presets`, `tag_colors`, and `save_backup_keep` sit in `GENERAL_SETTINGS_KEYS`, so backups and sync carry them and the settings triggers watch them.

`new_game_collection` is the manual collection that new games join: one name, or blank for None (the default). `get_new_game_collection()` compares it with the collection list, ignoring case, and returns the name as the list writes it; a leftover name counts as None. `rename_collection` and `delete_collection` change it in their own transaction (the new name, or blank). It is in `GENERAL_SETTINGS_KEYS`: a sync carries None to the other device, a backup import keeps the local choice when the file has no name, and wLib 1.3 and older ignore the key. Which new games join it: docs/backend.md "Collections of new games".

`library_filter_presets` stores the smart collections as a JSON list of `{name, filterCollection, filterStatuses, filterInstallState, filterMinRating, filterThreadStates, filterSources, filterEngines, filterTags, filterExcludedSources, filterExcludedEngines, filterExcludedTags, sortBy, sortDir}` objects (default `[]`). `get_library_filter_presets()` drops entries without a 1–40 character name, `All`, and case-insensitive duplicate names. `save_library_filter_presets()` validates the whole list inside a `BEGIN IMMEDIATE` transaction, refuses `All`, duplicate names, and any name matching a manual collection unless that name is already in the stored `library_filter_presets` list (so clashes from sync or older backups stay savable on reorder or unrelated edits, while new or renamed smart collections cannot introduce a clash). On the frontend, smart tabs normalize structural fields without dropping engines or tags that no loaded game has, so those rules stay literal until edited. The three `filterExcluded*` lists are optional: a missing or non-list value becomes `[]`, so presets saved before exclusion existed load with nothing excluded. The backend does not remove a value that is both included and excluded; the frontend normalize keeps it as included only.

`save_backup_keep` stores how many save backups to keep per game: `all` or `1`–`99` (default missing, meaning keep all). `get_save_backup_keep()` returns `None` for `all`, missing or invalid values and an int otherwise. It is in `GENERAL_SETTINGS_KEYS`, so backups and sync carry it and the settings triggers watch it.

`auto_backup_saves` (`"true"`/`"false"`, missing means off) backs up saves after a play session, and `auto_save_backup_keep` (`all` or `1`–`99`, missing or invalid means 5) is the limit for these automatic backups. Both are in `GENERAL_SETTINGS_KEYS`; `save_backup_keep` does not count automatic backups. wLib 2.0 and older ignore the two keys and apply `save_backup_keep` to all backups.

`save_backup_folder` (missing or blank: `<data dir>/save-backups`), `save_backup_device_folder` (this device's folder name, made once) and `save_backup_move` (JSON list of the moves that are not finished) are device-local: never exported or synced. Only `core/save_backup_folder.py` and `core/save_backup_move.py` write them. See docs/backend.md "Save backup folder".

`onboarding` stores the first-run setup state (`""` while unfinished, `"done"` or `"skipped"` once finished) and sits in `GENERAL_SETTINGS_KEYS`, so exports and sync carry it and the settings triggers watch it. `_import_setting_groups` applies a one-way rule for `onboarding`: an incoming `"done"` or `"skipped"` marks an unfinished device as finished, while a finished device keeps its local value across overwrite, fill-missing, sync, and mirror imports (blank or invalid values are ignored). `onboarding_step` (`welcome|catalog|import`; the old ids `lc`, `extension` and `done` are read through `LEGACY_ONBOARDING_STEPS`) and `onboarding_intro` (`"fresh"`, `"pending"` or `"seen"`) are device-local and excluded from exports and sync. Before creating tables, the migration checks whether the database already has settings or games. Only a new database gets `"fresh"`. An older empty database without a saved step qualifies for the introduction even if it has no catalog. On a new install `ApiBase` holds every automatic game request until `release_catalog_hold()` or `finish_onboarding()` clears the hold (see `docs/backend.md`).

### Data folder root

`data_folder_root` is the folder that the stored paths belong to. It is device-local: never exported or synced. `init_db()` calls `follow_data_folder()` (`core/data_folder_paths.py`); when the library opens in another folder, after a move or a copy by hand, every stored path inside the old folder gets the same place in the new one. The changes and the new root are one transaction. An older library without the setting belongs to the default folder.

The rewrite looks at **every** `TEXT` column and setting, plain or inside JSON, so a new path column needs no extra work. Only text that the user typed as a command is left alone: add such a column to `USER_TEXT_COLUMNS`, or such a setting to `USER_TEXT_SETTINGS`. `tests/test_data_folder_paths.py` fails when a column is not covered. `storage-roots.json` and `game-file-jobs.json` in the data folder are rewritten too, and on Linux absolute symbolic links that point into the old folder (`rewrite_links()`). `sync_local_modified_at` does not change, because the user changed nothing.

## JSON Migration Backups

wLib's import/export flow uses a semantic JSON file rather than copying `wlib.db` directly. This avoids WAL sidecar issues, schema drift, and local primary-key coupling when moving a library between machines.

- **Format metadata**: Exports include `format`, `format_version`, `exported_at`, app metadata, and the selected optional sections.
- **Always-included game metadata**: Every exported game includes title, developer, engine, tags, F95 URL, local/latest version fields, thread completion flag, store links, screenshot URLs, and a cover reference.
- **Optional sections**: Users can include user state (play status, ratings, notes, favorites, playtime, timestamps), launch configuration, executable paths, additional launch targets, general settings, and machine-specific path settings. External-library imports also offer a `covers` section that copies the source app's local cover images.
- **Import matching**: Imports match by normalized F95 thread identity first, then by an exact shared store identity. Games without F95 URLs fall back to normalized title/developer only when the match is unambiguous; records with no developer or executable match a unique same-title local game that has no F95 URL or developer. A record whose thread URL is not in the library merges into a unique URL-less local game with the same title/developer.
- **Merge semantics**: For matched games, backup values win for always-included metadata and selected optional sections; unselected optional sections preserve local values. A manual import overwrites playtime from the backup when user state is selected and does not sum it; for sync see **Play history** below.
- **Excluded data**: Cookies, webview storage, downloaded runtimes, extension copies, caches, logs, local cover files, cover cache files, save backups, game attachments (PDF, TXT, MD), added screenshot files, and embedded cover image files are not part of JSON backups. Screenshot links are.
- **Journal user state**: `last_played_version`, `skipped_version`, `update_checks_off`, and `play_sessions` travel with user state. Sessions include only version, start/end time, and duration. Manual imports replace sessions only when that key is present, and fill-missing imports keep a game's existing sessions; missing scalar fields also preserve local values. The additive fields keep format version 1. Sync does not replace: it combines the sessions of both machines, and playtime follows from the combined sessions (next entry). An invalid session is skipped with an `invalid_play_session` preview warning instead of failing the import, and a list with no valid session keeps the local ones.
- **Play history** (`core/play_history.py`). The top-level key `play_history` is written with the user-state section: `{"removed_games": [{uid, title, developer, engine, tags, f95_url, lc_url, links, playtime_seconds, last_played, last_played_version, play_status, completed_at, date_added, removed_at, play_sessions}], "forgotten": [{uid, at}]}`. Entries are not under `games`, because older wLib versions would import them as games. A bad entry or session is skipped, never the file. Inspection counts the valid entries as `counts.removed_games`. `apply_library_backup(play_mode=...)` decides what happens:

  | `play_mode` | Used by | Sessions of matched games | Kept histories |
  |---|---|---|---|
  | `import` (default) | Manual import, other launchers | Replaced (kept with fill-missing) | Combined |
  | `combine` | Sync pull, "Use sync file", "Merge once" | Combined | Combined |
  | `replace` | Restore of an earlier library | Replaced | Replaced by the copy's when it has the key; forgotten games stay forgotten |

  Combining two copies: sessions with the same start moment are one session (longer duration, later end). Playtime is the sum of the combined sessions plus the larger of the two parts without a session. The later last-played time counts, with its version. A copy without a session list (a file from before the journal) adds no session, and the larger total counts. The order does not matter, and combining the same data again changes nothing. One exception is accepted: a computer that has no sessions of a game takes the total of a file from wLib 0.4.0 or older as playtime without a session, so a later sync with the computer that has the sessions counts the same hours twice.
- **Fill-missing defaults**. A launch mode of `auto` or an override of `default` for GameMode, MangoHud, gamescope, or the display server counts as empty. An imported or synced display server of `default`, including a missing or unknown value, preserves an explicit local choice in every merge mode.
- **Cover link** (`cover_image_path`). A blank link in a sync file clears the local link only when `metadata.cover_image_cleared` is `true` beside it, the file replaces the library here (a sync pull or a restored copy, not "Merge once"), and the local value is a web address without a temporary access key (the file never holds such a link). wLib writes that key only for a game with no cover link at all. A cover that only its own computer can show is sent as blank without the key, as in files from an older wLib (which ignores the key), and changes nothing on the other computers.
- **Duplicate weak matches**: when several imported games claim one local game only by store link or title, the one titled exactly like the local game keeps the match (the first in file order on a tie) and the others are imported as new games, so none overwrites another.
- **Game attachments**: attached PDF, TXT and MD files live under `<data dir>/attachments/<game id>/` and are local-only; exports and sync never include attachment data or attachment names. The same holds for the added screenshots in the `screenshots` subfolder and for their places (`user_screenshot_files`). Deleting a game removes its folder; mirror imports and sync deletions prune orphan numeric folders after the commit, and startup prunes folders for IDs not in the library. A reset or replaced database therefore removes orphan attachment folders (IDs are `AUTOINCREMENT` and never reused).
- **Linux/Windows migration**: Per-game paths and runtime options can be imported without automatic path conversion. Update missing executable/launch-target paths on the destination and select Auto detect for Windows launches. Foreign global path settings (for example, a Linux Wine prefix imported on Windows) are reported as `foreign_path` during inspection and skipped during import, preserving the destination setting.

### Device-local covers

`init_db()` adds `cover_local` without rebuilding existing tables. Only
`set_game_local_cover` and `clear_game_local_cover` write it; the generic
`update_game` allowlist, `SYNC_GAME_COLUMNS`, and backup/import field lists omit
it. Changes to this column do not advance `sync_local_modified_at`. The
`covers/` folder is created on first use. Files and references are excluded
from exports; applying backups preserves existing covers. Sync shares them only
with the switch below.

### Own covers that sync

With `sync_own_covers` (`"true"` or blank) the covers that the user picked go to
the user's other computers; the rules are in [Backend Systems](backend.md),
"Library sync". The setting is device-local and is cleared with the connection.

- **Two values per game**: `own_cover` is the wanted picture, `cover_local_sha256`
  the present one. A game where they differ, or whose file is gone, waits for a
  download. `own_cover` is in `SYNC_GAME_COLUMNS`, so a change counts for sync.
  Neither column is in the records of `get_all_games()` and `get_game()`.
- **Who writes them**: `set_game_local_cover(..., chosen=True)` marks a choice of the
  user or of an import. With the switch on it also writes `own_cover`, in the same
  transaction, with a time that is later than the one it replaces. For a file that
  wLib puts in place itself (a download, a game that came back) nothing passes
  `chosen`, so it never counts as the newest choice. The trigger
  `games_clear_cover_checksum` blanks the checksum when anything else replaces the
  file, also an older wLib.
- **`retired_covers`** (device-local): pictures in the sync location that wLib may
  delete later. Columns: `sha256`, `ext`, `name` and `since`, with the primary key
  `(sha256, name)`. A row with a blank `name` is a picture that this computer saw go
  out of use; the triggers `own_covers_replaced` and `own_covers_deleted` write it. A
  row with a `name` is a file under an old passphrase.
- **The end of a connection** (`forget_own_covers()`) clears `own_cover` and
  `retired_covers` without counting as a change. The cover files stay.


### Device-local remote cover cache

`init_db()` adds nullable `cover_cache` and `cover_cache_url` columns. Dedicated helpers read the work list, list referenced names, clear one/all rows, and set both fields guarded by the current `cover_image_path`. Neither column is in `SYNC_GAME_COLUMNS` or the generic `update_game` allowlist. Cache writes and purge never change the sync timestamp. JSON exports, semantic backups and sync omit both columns and all files in `covers/cache/`; imports preserve existing cache columns. The background downloader shares F95 pacing, and purge removes only this cache while disabling downloads until the next launch.

`rpgmaker_runner_scripts` is the default for games with an empty `runner_scripts`: a general setting (exported and synced). Blank means never set and loads nothing, `none` is the user's choice of no scripts, else the ids with commas as in `runner_scripts`. `save_settings` writes `none` instead of blank, because a blank value in a backup or sync file never replaces the local one; a file with only unknown ids does not either.

`gamemode_enabled` and `mangohud_enabled` are general boolean settings, both defaulting to `false`. The gamescope settings are general settings (exported and synced) with `INSERT OR IGNORE` defaults: `gamescope_enabled` (`false`), `gamescope_window_mode` (`fullscreen|borderless|windowed`, default `fullscreen`), `gamescope_output_resolution` and `gamescope_game_resolution` (`WxH` or empty for Auto), `gamescope_scaler` (`auto|integer|fit|fill|stretch`, default `auto`), `gamescope_filter` (`linear|nearest|fsr|nis|pixel`, default `linear`), `gamescope_fps_limit` (1–1000 or empty for Off) and `gamescope_args` (empty). `save_settings` refuses an invalid value with `{"success": false, "field": <key>, "error": ...}` and saves nothing; backup import turns an invalid value into the default. `html_builtin_player` ("Play HTML games in the built-in player") is a general boolean setting that is exported and synced; an absent row reads as `true`. `web_player_devtools` ("Web player DevTools (F12)") works the same way: general, boolean, exported and synced, and an absent row reads as `true`. `html_player_notice_shown` is a device-local flag (not exported or synced) set after the one-time built-in player note.


`artwork_show_mature` and `artwork_show_unclassified` (Settings → Sources → Store artwork) are device-local boolean settings (not exported or synced, not in `GENERAL_SETTINGS_KEYS`). A missing value means on; only `"false"` (or `"0"`, `"off"`) turns one off. They decide which store artwork classes (`mature`, `unclassified`; see `core/artwork.py`) this device shows and requests, for the gallery, the cover picker, the library cover of a game whose applied cover is a VNDB cover, and `/artwork/` requests (a cached copy included). A change clears the in-memory artwork cache.

`source_tags_enabled` ("Add tags from LC, DLsite, VNDB, Steam and itch.io") is a general boolean setting (exported and synced). It has no stored default: a missing value means on, and only `"false"` (or `"0"`) turns it off. While it is off, the LC, DLsite, VNDB, Steam and itch.io lists are kept but do not count; a game's `tag_policy` cannot turn them on. `source_tags_merged_once` is device-local (not exported or synced): `"1"` after the first resolve pass that merged the LC, DLsite and VNDB tags of every game.

### F95 thread details

`ApiBase._fill_thread_details_from_catalog` applies the catalog's
`f95_thread_details` rows (status `ok` only) to games by F95 thread ID. It runs
from the catalog install callback (`_on_catalog_installed`, after the rating
fill): with a new snapshot (`catalog_details_fill_sha` setting differs) it checks
every F95 game, otherwise only games never filled. A newly added F95 game is
filled right after its metadata fetch. The five fields and the baseline are
exported and imported in the metadata section and are in `SYNC_GAME_COLUMNS`.

## LewdCorner identity

- `games.lc_url` stores a canonical `https://lewdcorner.com/threads/<id>/` URL or an empty string. A partial unique index reserves each thread for one game.
- `games.lc_mode` stores the per-game thread choice. Untouched legacy rows can have an empty mode, which enables their LC thread in current wLib.
- `lc_enabled` is the stored key for **Find LewdCorner threads**. It controls discovery and catalog-group matches.

| Event | Mode saved |
|---|---|
| Add a thread, turn it on, or Undo a turn-off | `on` |
| Turn the thread off | `off` |
| Remove the thread | Empty |
| Import or sync | Incoming value |

- `games.lc_dismissed` stores the numeric ID of the last LC thread the user cleared or replaced, or an empty string.
- `lc_enabled` is a library setting stored as `0` (off, the default) or `1` (on).
- `lc_plus_mode` is the "LC Plus" setting: `auto` (the default), `yes` or `no`. It is in `GENERAL_SETTINGS_KEYS`, so backups and sync carry it; an unknown imported value is `auto`. `init_db()` sets it once from the old `lc_plus` switch when it is missing (`1` gives `yes`, anything else `auto`).
- `lc_plus` is kept for older wLib versions: each save of the mode writes `1` for `yes` and `0` otherwise. It is still exported, but wLib no longer reads it for decisions. A backup that has `lc_plus` and no mode restores as `yes` (on) or `auto` (off); a sync merge applies only an old `1` and keeps the local mode for an old `0`.
- `lc_plus_detected` (`plus`, `standard` or empty) and `lc_plus_detected_at` (UTC ISO time of the last detection) are device-local: they are not in `GENERAL_SETTINGS_KEYS`, so they are never exported or synced. `database.lc_plus_effective()` (`lewdcorner.plus_effective`) gives the effective state: `yes`, or `auto` with `plus` detected.
- `init_db()` changes `games.engine = 'Other'` to `'Others'` (LC's "Other" engine is F95's "Others"); backup and sync game imports map an incoming `Other` the same way.

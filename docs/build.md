# Build & Packaging

`libtorrent==2.1.1` is the torrent engine for RPDL downloads. Only the `wlib --torrent-helper` child process imports it, so the app runs without it and torrent downloads then report that they are unavailable. Its wheels are one statically linked module (OpenSSL and Boost included) with type stubs, for Linux x86_64 (manylinux2014) and Windows x64. `scripts/build.sh` collects it with `--collect-all "libtorrent"`, `packaging/windows/wlib.spec` with `collect_all("libtorrent")`, and the Nix environment uses `libtorrent-rasterbar`. The AUR, Flatpak and native packages repackage the PyInstaller folder, so they carry the bundled copy. `python scripts/smoke_backend.py` starts the helper and checks that it answers `hello` and exits when its stdin closes.

`cryptography>=44.0.0` is a runtime dependency for library backup and sync encryption. Linux `scripts/build.sh` collects the package with `--collect-all`; the Windows script uses `packaging/windows/wlib.spec`, which collects its data, modules, and native binaries. `main.py --smoke-test` imports the AEAD module to verify packaging. AUR metadata and its PKGBUILD template include `python-cryptography`.

## Locked dependencies

[uv](https://docs.astral.sh/uv/) manages the Python dependencies. `pyproject.toml` states what wLib needs: `[project].dependencies` for the app (Pillow only on Windows) and the `dev` dependency group for `basedpyright`, `hypothesis`, `pytest` and `ruff`. `uv.lock` pins every package with hashes for Linux x86_64 and Windows x64 (`[tool.uv].environments`); the lock fails when a package has no wheel for one of them. `.python-version` selects Python 3.12.

CI and release builds install the lock with `uv sync --locked`, which stops when `pyproject.toml` and `uv.lock` do not agree. Builds add `--no-dev --inexact`, so they skip the dev tools but keep them in a developer's `.venv`. CI uses the uv version pinned in the `setup-uv` steps and the Python from `setup-python` (`UV_PYTHON_DOWNLOADS=never`). `wlib.sh` installs the `pyproject.toml` ranges with pip instead, since a user's system Python varies.

After changing a dependency in `pyproject.toml`, update the lock:

```bash
uv lock                          # keep the other pins
uv lock --upgrade-package ruff   # move one package forward
uv lock --upgrade                # move every package forward
```

Some versions are limited on purpose. `pyproject.toml` has the reason next to each one:

- **Qt:** the four Qt packages have exact pins and move together. Bindings and libraries of one pair have the same major and minor version: `PyQt6` with `PyQt6-Qt6` (6.12), and `PyQt6-WebEngine` with `PyQt6-WebEngine-Qt6` (6.140). Qt WebEngine has its own version numbers, so the two pairs differ. Before a release ships a new Qt set, check the features that use Qt in the packaged app on Linux and Windows. A window that opens is not enough. For a check without a visible window (`QT_QPA_PLATFORM=offscreen`), unset `DISPLAY` first: with a GPU-backed X display, WebEngine 6.140.1 crashes on its GPU thread (SIGTRAP) after a few frames. Windows on X11 and Wayland are not affected.
- **pywebview:** stays below 7, which changes the JavaScript bridge. wLib replaces parts of the 6.x Qt backend.
- **libtorrent:** stays at 2.1.1. With 2.1.3 a running client does not reconnect to a restarted peer within 20 seconds. Update it only when `pytest tests/test_torrent_engine.py -k test_resume_does_not_redownload_finished_pieces` passes with the newer version.

The lock covers Python 3.12 to 3.14. libtorrent has no wheels for 3.14, so its requirement stops at 3.13: on 3.14 `wlib.sh` uses the distribution's libtorrent package when there is one, else it starts wLib without torrent downloads and says so. Builds use 3.12.

The pinned Qt wheels need glibc 2.34 or newer, so Linux builds run on Ubuntu 22.04 (the CI runner) or newer. `tests/test_release_version.py` fails when `uv.lock` no longer has an exact pin from `pyproject.toml`, when a Qt pair does not match, or when the pywebview limit is missing.

## Bundled Ruffle

The built-in web game player runs Flash with Ruffle's self-hosted web build.

- `@ruffle-rs/ruffle` is a `ui` devDependency pinned to an exact nightly version in `ui/package.json` and locked by `package-lock.json`.
- The `wlib-copy-ruffle` plugin in `ui/vite.config.js` copies `ruffle.js`, the `.wasm` files and the `LICENSE_*` files into `ui/dist/ruffle/` after `npm run build`. Nothing imports them, so the app bundle size does not change.
- `scripts/build.sh` bundles all of `ui/dist`, so AppImage, tar.gz, Flatpak, Windows and AUR builds ship `ui/dist/ruffle/` without extra steps. The player serves it at `wlib-game://ruffle/`.
- To update Ruffle, run `cd ui && npm install --save-dev --save-exact @ruffle-rs/ruffle@<version>`, rebuild, and check one AS2 and one AS3 `.swf` in the player. Ruffle is dual-licensed MIT and Apache-2.0; both license files stay in the bundle.

## App icons

Two drawings are the source: `icon.svg`, and `packaging/icon-small.svg` for 32 pixels and less (a larger mark without its thin lines). `python3 scripts/make_icons.py` (needs `rsvg-convert`) makes the other files:

| File | Used by |
|---|---|
| `icon.svg`, `wlib.png` | The Linux app menu and taskbar, the app window, Steam |
| `wlib-tray.png` | The tray (`core/tray.py` scales it) |
| `packaging/windows/wlib.ico` | `wLib.exe`, the Start menu and Installed apps |
| `extension/icon.svg`, `icon-16.png` to `icon-128.png` | The collapsed box on the forums, the browser toolbar, the extension stores |

`extension/logo.svg` is the logo with the name (`ui/src/components/AppLogo.vue`) in fixed colors, `halftone.svg` the dots of the sidebar, `overpass.woff2` the Latin file of `@fontsource-variable/overpass` with its license. A unit test compares the logo with the app; copy the other two again when they change.

After a change, raise `version` in `extension/manifest.json` too. The icon does not follow the accent or the style of the app. `ui/public/icon.svg` and `icon-dark.svg` are the older logo of the Classic sidebar: the script leaves them alone.

## Release version check

The release workflow's first job runs `scripts/check-release-version.py <tag>` on tag pushes. It fails when the tag is not `v` + `APP_VERSION` from `core/app_version.py`, or when `extension/manifest.json` has the version the previous release tag shipped (AMO signs each version once). Manual dry runs skip it.

wLib ships Linux artifacts through `scripts/build.sh` and Windows x64 artifacts through `scripts/build-windows.ps1`. Windows output is a portable ZIP plus a per-user MSI, both derived from one canonical PyInstaller onedir payload.

The packaging pipeline integrates the Python backend, Vue frontend, bundled browser extension, release launcher, desktop file, icon, and license into one staged PyInstaller folder. Every release format is then produced from that same staged folder.

## Continuous Verification

Backend changes are validated through `.github/workflows/python-checks.yml`, which runs the backend checks on Linux and Windows and the frontend and extension checks on both. All actions are pinned to commit SHAs.

- The workflow runs on pull requests, pushes to `master`, and manual dispatches on Ubuntu and Windows runners.
- It targets Python 3.12, matching the supported backend development toolchain and the GitHub Actions build environment.
- The Ubuntu job runs `bash scripts/check-python-clean.sh`, which creates a fresh virtual environment from `uv.lock` (`uv sync --locked`).
- The clean check executes `ruff check`, `ruff format --check`, `basedpyright`, `scripts/smoke_backend.py`, and the full `pytest` suite.
- A new push to `master` or to a pull request stops the older run of the same branch, so a commit that was followed quickly by another one can have no finished run. Manual runs and the checks of a release are never stopped.
- The tests run in 4 parallel Windows jobs, because one Windows job took 40 to 60 minutes. Each runs `pytest --shard PART/PARTS`, which keeps files whole and in order and gives each part about the same number of tests (`tests/sharding.py`). To change the number of parts, change the `shard` list in the workflow.
- Each Windows job creates `.venv` with `uv sync --locked` and runs those tools directly in PowerShell; the Bash wrappers assume Linux virtual-environment paths.
- Each Windows job also builds the frontend with Node 22, because some tests skip themselves without `ui/dist` or `ui/node_modules`. The last one also runs the frontend unit tests, typecheck, `ruff`, `basedpyright` and the smoke check. For local development, use Node 22.12+ to meet both Vite and unit-test requirements.

### Security scan

`.github/workflows/codeql.yml` runs GitHub's CodeQL on the Python code, the TypeScript/JavaScript code and the workflows. It starts by hand only: `gh workflow run codeql.yml`, or **Run workflow** on the Actions tab. Run it before a release and after merging a larger outside pull request. Results are under Security and quality > Code scanning.

- It skips `tests/`, `*.test.ts` and `ui/src/services/mock/`, which hold made-up data and never run in the app.
- Keep CodeQL's default setup off in the repository settings. GitHub refuses results from a workflow while it is on.
- Dismiss a false alarm with a reason; it stays dismissed in later scans.

### Mutation testing

[mutmut](https://mutmut.readthedocs.io/en/latest/) shows which lines can break without a failing test. It makes one small change in the code, runs the tests that reach it, and lists the changes that no test caught. Run it by hand, on Linux, for one module at a time. It is not a CI check: many of the changes it lists make no difference, so read the list and don't aim for a score.

```bash
uv run --with mutmut mutmut run       # change the module and run its tests
uv run --with mutmut mutmut results   # the changes that no test caught
uv run --with mutmut mutmut show core.versions.x_compare_versions__mutmut_37
```

- `[tool.mutmut]` in `pyproject.toml` names the module and its tests. Change both for another module, delete the old `.mutmut/` folder, and don't commit the change.
- It suits small modules with fast tests, such as `versions.py`, `store_links.py` or `play_history.py` (about 20 minutes). It doesn't suit `database.py` (hours), or Qt, launcher and torrent code, where tests wait for processes.
- It only changes code inside functions. Tables, regular expressions at the top of a file and functions with a decorator stay as they are.
- [Hypothesis](https://hypothesis.readthedocs.io/en/latest/) tests use the `mutmut` profile from `tests/conftest.py`: the same examples for every change.

### Compatibility suite

`tests/compat` (in the normal `pytest` run) and `scripts/compat_check.py` (the `compat` CI job) keep this tree compatible with older wLib releases. Every run uses temporary data folders and a dead HTTP proxy, so it never reads a real library or sends a request.

- `tests/compat/fixtures/backup-<tag>.json` and `sync-<tag>.json` were exported by each stable release from v0.4.0 on. `python scripts/compat_make_fixtures.py` writes them again (one temporary worktree and venv per tag).
- `tests/compat/probe.py` drives the backend of any tree. `seed --source-rich` writes the source-rich library: every per-game preference column of the multisource milestone (`source_listings`, `metadata_field_choices`, `metadata_personal_fields`, `tag_policy`, `tag_edits`, `gallery_choice`, `tracking_policy`, `download_policy`, metadata locks), the three portable preference settings, protected blanks (blank means never written, `{}` / `[]` is an explicit clear), two DLsite editions of one game with the second chosen, a local game whose only source is turned off, and device-local account data (a DLsite session, a file-host key and a purchase row) with a marker string. A tree without a column skips it, so the baseline seeds the legacy part of the same library.
- `pytest tests/compat/test_source_rich.py` is the smoke test of that fixture on this tree: its own round trip, an older file without the newer keys (the newer choices stay, the legacy edit arrives), explicit clears, and no account data in any file.
- `python scripts/compat_check.py --only source-rich` crosses the same library with the baseline: new files into the baseline, the baseline's legacy edit back by backup, sync file, database downgrade and re-upgrade and mixed folder sync, the baseline's own files of the library into this tree, latest sites, and the account marker on every device and in the sync folder.
- `seed --game-versions` writes the game-versions library: one game with default `0.9`, a `kept` version `v0.8` with a real folder, an `installed` version `JP 0.9`, an ordinary target `Config`, version events and both version settings (`previous_versions_keep`, `backup_saves_on_version_switch`). `--versions-root DIR` sets the folder of the version folders and `--no-files` writes POSIX paths without files. `tests/compat/fixtures/backup-game-versions.json` and `sync-game-versions.json` were exported by this tree from `seed --game-versions --versions-root /games/compat-versions --no-files` in a temporary home. The baseline cannot write them, and `compat_make_fixtures.py` does not touch them. Export them again only for a reviewed, intended change.
- `pytest tests/compat/test_version_compat.py` imports those fixtures, checks the round trip and an older backup without the version keys (local version data, events and the keep limit stay), and checks that the schema diff fails when a version column of `game_launch_targets` is removed.
- `python scripts/compat_check.py --only game-versions` crosses the same library with the baseline: the backup imports there with version targets as ordinary targets (same name and executable) and comes back without losing version data, the sync file imports, and the baseline opens the database, launches `v0.8` and deletes `Config`. When this tree opens the database again, the other targets keep their version, folder and kind, and the events and settings stay. The default and the targets also have their own launch modes, which must survive the round trip and the downgrade and never reach the sync file. `check_schema` also requires the version columns and the `game_version_events` table (`REQUIRED_VERSION_SCHEMA`) and prints the added columns.

To reproduce one result, run the named check alone (`--only NAME`, see the script header for the list). A baseline that cannot be checked out or built fails the run; it never counts as a pass. Before any check runs, each tree's backend must report a data folder inside its temporary home (`probe.py where`); otherwise the run fails.

`scripts/compat_tools.py` keeps three references apart:

- `BASELINE_TAG`: the newest stable release, used by every compatibility check. Move it at each release.
- `PRE_MILESTONE_REF`: the source revision measured before the multisource metadata milestone (`df961a55`). Benchmarks compare candidates against it. It is not a release and no compatibility check uses it.
- `DATASET_SEED`: the seed of every generated benchmark library and catalog, so baseline and candidate runs measure the same input.

`tests/test_compat_references.py` checks that the three stay separate and resolvable, and that a missing baseline or a data folder outside the temporary home fails the run.

## Release Automation

`.github/workflows/release.yml` first runs `python-checks.yml` as a reusable workflow, then validates the browser extension, signing the Firefox XPI for tagged releases and producing an unsigned XPI for manual branch builds. Tagged signing uses the `JWT_USER` and `JWT_SECRET` repository secrets for the add-on developer account. Linux (`ubuntu-22.04`) and Windows (`windows-2022`) then build in parallel using the same extension artifact. The Windows job runs both the frozen smoke check and MSI lifecycle validation before uploading its ZIP, MSI, and checksums; the Linux job runs `--smoke-test` against the extracted tarball and the AppImage. Release jobs use Node from `.nvmrc` and read-only repository access; only the publish job can write.

Publishing waits for both platform builds and attaches their artifacts to one GitHub Release. The release body starts with the hand-written notes from `release-notes/<version>.md` between `<!-- wlib-release-notes:start -->` and `<!-- wlib-release-notes:end -->` markers (`scripts/release_notes.py github`), followed by the commit list in a collapsed "Commits" block. A release with no notes file shows the commit list open under "Changes". The `version` job runs `scripts/release_notes.py check` first: a stable `vX.Y.0` tag (or manual dispatch version) fails without a valid `release-notes/X.Y.0.md`, and any existing notes file must be valid. See [Release notes](#release-notes) for the release steps. The publish job also adds the signed Firefox XPI as `wlib-firefox-<extension version>.xpi` and an `updates.json` manifest pointing at it, so installed Firefox add-ons update themselves. Before "Create Release" it writes `SHA256SUMS.txt` with one `<sha256>  <asset name>` line for every other release file (a file whose name starts with a dot is listed as `default.<name>`, the name GitHub publishes), and links it under Downloads. See [In-app update inputs](#in-app-update-inputs). Releases are immutable on GitHub: files and tag cannot change after publishing, so every file is uploaded to a draft first. The action does this itself for stable tags; for a tag with a suffix the job keeps the draft and publishes it in its own step. Branch dispatches upload test artifacts without publishing a release. Windows versions use three numeric parts; CI removes the leading `v` from the tag or dispatch input. Use a three-part tag such as `v1.2.3` for a release (or the same form for a manual dispatch), because the Windows MSI and frozen build reject suffixes such as `-rc1` or `-test`. Optional Authenticode signing uses the `WLIB_SIGNING_CERT_BASE64` and `WLIB_SIGNING_CERT_PASSWORD` repository secrets and the `WLIB_SIGNING_TIMESTAMP_URL` repository variable.

A separate `aur` job pushes the generated `wlib-bin` `PKGBUILD` and `.SRCINFO` to the AUR for stable `vX.Y.Z` tags when the `AUR_SSH_PRIVATE_KEY` secret is configured. Tags with suffixes such as `v1.2.3-rc1` cannot complete the Windows build, so they do not reach the AUR. Set the `WLIB_MAINTAINER` repository variable before a release; native package metadata and the AUR commit use it.

A separate `website` job rebuilds [wlib.app](https://wlib.app) after a stable tag is published. The site reads the latest release, `release-notes/` and `PRIVACY.md` when it builds, so it needs no change of its own for a release. The job calls the Netlify build hook in the `WLIB_SITE_BUILD_HOOK` repository secret and waits until the download page shows the new version. Without the secret it only prints a warning. If it fails, the release is not affected: rerun the job, or start a deploy on Netlify.

### In-app update inputs

wLib updates itself from the newest stable release (`core/app_update.py`). The builds give it these inputs:

| File | Where | Made by | Used for |
|---|---|---|---|
| `SHA256SUMS.txt` | Release asset | `release.yml` publish job | wLib downloads it and needs exactly one line for the file it updates from. A release without it makes every app show Latest release; removing it from a bad release turns in-app updates off for that release. |
| `install-kind` (`deb` or `rpm`) | `/opt/wlib/install-kind` in the deb and the rpm only | `packaging/nfpm.yaml` entries with `packager: deb` / `packager: rpm` (`packaging/install-kind/`) | Tells a deb/rpm install from the tar.gz and the AUR package, which also live in `/opt/wlib`. |
| `VERSION` | App folder of the tar.gz, AppImage, deb and rpm (`/opt/wlib/VERSION`) | `scripts/build.sh` (the version without `v`) | A running deb/rpm install reads it to see that the package manager installed a newer version. |
| `install-kind` (`portable`) | Root of the Windows portable ZIP only | `scripts/build-windows.ps1`, added to the finished ZIP, so the MSI (built from the same payload folder) does not have it | Tells a portable copy from other Windows copies. The MSI is detected from `HKCU\Software\wLib\wLib\InstallPath`. |
| `WLIB_RELAUNCH` | MSI property | `packaging/windows/wLib.wxs` | `msiexec /i <msi> /passive WLIB_RELAUNCH=1` starts wLib after the install (`LaunchWLib` after `InstallFinalize`, not on uninstall). Without the property an install behaves as before. |

The release asset names are part of the contract: the app picks the asset by its suffix (`-x86_64.AppImage`, `-windows-x64-portable.zip`, `-windows-x64.msi`, `-linux-x86_64.deb`, `-linux-x86_64.rpm`), so a release must have exactly one of each. For a local end-to-end check, `WLIB_UPDATE_TEST_SERVER=http://127.0.0.1:<port>` makes the app read `/repos/kirin-3/wLib/releases` and the assets from a local server; any other host is ignored.

### Translations

Do this before you push the tag. The first command shows how much of each language is translated, and every mistake. The others list the texts whose English changed after the last release, so that their translation may be wrong now:

```bash
python3 scripts/locales.py check
python3 scripts/locales.py outdated de --since v2.2.0
python3 scripts/locales.py outdated tr --since v2.2.0
python3 scripts/locales.py outdated zh-CN --since v2.2.0
```

Use the tag of the last release after `--since`; a language that this release did not have yet needs no look. A text without a translation shows in English, in the middle of a page in another language. [Localization](localization.md#add-or-change-a-text) says how to add it.

### Release notes

Each major or minor release (`vX.Y.0`) needs a notes file, `release-notes/X.Y.0.md`. The `version` job fails the release without it. Patch tags (`v1.2.1`) may have no notes; a notes file that exists must still be valid. The format (front matter `date`, sections `## New`, `## Performance`, `## Fixes`, `## Updating`) is described in `scripts/release_notes.py`.

1. Write `release-notes/1.2.0.md` and commit it before you push the tag.
2. Check it:

   ```bash
   python3 scripts/release_notes.py check v1.2.0
   ```

3. After the release is published, print the posts and post them by hand. Without a version, each command uses the newest stable notes file:

   ```bash
   python3 scripts/release_notes.py forum
   python3 scripts/release_notes.py lewdcorner
   python3 scripts/release_notes.py discord
   ```

   `forum` and `lewdcorner` print the same BBCode post. Only the F95Zone one ends with a line that asks for a review, because LewdCorner threads have no reviews.

   The Discord post has one line for each `###` group in **New** and **Performance** (its heading and first sentence), and one line for all fixes (how many, and their groups). When the first bullet does not sum up a group well, write one short sentence as a paragraph between the `###` heading and its bullets: Discord uses it, and the app and forum show it as an intro. The post stays within 4000 characters: when it is longer, the longest sentences are left out and their headings stay. The command warns on stderr when that is not enough.

4. If the rating on F95Zone changed, update the F95Zone badge in `README.md` and `src/data/numbers.ts` in the website repository.

The app bundles every notes file for its "What's new" page and reads the notes part of newer releases from GitHub, so the notes are the text users see in the app.

### Google Drive client secret

Google Drive sync uses a Google Desktop OAuth client. Google requires the client secret in token requests even with PKCE, but does not treat it as confidential for installed apps. It still stays out of the repository (GitHub push protection blocks `GOCSPX-` values).

- **Release builds:** add the repository secret `WLIB_GDRIVE_CLIENT_SECRET`. `release.yml` passes it to `scripts/build.sh` and `scripts/build-windows.ps1`. Each script writes it to the gitignored `core/_gdrive_secret.py` before PyInstaller runs and deletes the module afterwards (also on failure). Without the secret the build still succeeds and the Google Drive option reports that the build has no credentials; Folder and Dropbox sync are unaffected.
- **Development and source runs:** export the variable before starting wLib. The environment variable takes precedence over the generated module.

```bash
WLIB_GDRIVE_CLIENT_SECRET=GOCSPX-your-secret DEV_MODE=1 python main.py
```

- **Consent screen:** the OAuth consent screen must be set to **In production**. In Testing, Google expires refresh tokens after 7 days and users are silently disconnected.

## Windows Build Pipeline (`scripts/build-windows.ps1`)

Build on Windows x64 with 64-bit Python 3.12, [uv](https://docs.astral.sh/uv/) and npm. The current Vite build needs Node 20.19+ or 22.12+; Node 22.12+ also supports the frontend unit tests. MSI builds additionally need the .NET SDK and WiX 6.0.2 on `PATH`. From the repository root in PowerShell:

```powershell
dotnet tool install --global wix --version 6.0.2
.\scripts\build-windows.ps1 -Version 1.2.0
```

The script validates the MSI-compatible version, installs `uv.lock` into the project `.venv` (`uv sync --locked --no-dev --inexact`), runs frontend typecheck/build, stages the common Chrome extension plus a supplied signed Firefox XPI (or an explicitly unsigned local fallback), and freezes `wLib.exe` with `packaging/windows/wlib.spec`. The onedir payload includes Qt WebEngine/PyWebView, certifi, Vue assets, and extension assets. Frozen `--smoke-test` runs against an isolated data directory without opening the UI or downloading external content.

Intermediate files are recreated under `build/windows/`; the canonical payload is `build/windows/frozen/wLib/`. Artifacts are written to `dist/windows/` by default:

- `wLib-<version>-windows-x64-portable.zip` (with an `install-kind` file that holds `portable`)
- `wLib-<version>-windows-x64.msi`
- `wLib-<version>-windows-x64-SHA256SUMS.txt`

Build options:

| Option | Behavior |
|--------|----------|
| `-Version 1.2.0` | Three numeric parts without a `v` prefix; defaults to `APP_VERSION` in `core/app_version.py` when omitted |
| `-Python <path>` | Python interpreter that runs PyInstaller; needs `-SkipDependencies`. Defaults to `.venv\Scripts\python.exe`, which the script fills from `uv.lock` |
| `-SignedFirefoxXpi <path>` | Bundles an existing signed Firefox XPI; omitting it creates an unsigned local fallback |
| `-OutputDirectory <path>` | Overrides `dist/windows/` |
| `-SkipDependencies` | Reuses already-installed Python dependencies |
| `-SkipFrontend` | Reuses an existing `ui/dist/` build |
| `-SkipMsi` | Builds only the portable ZIP and checksums; does not require WiX |

Keep the whole extracted portable folder, including `_internal/`, beside `wLib.exe`. A new file or folder at the top of the payload must be added to `PORTABLE_NAMES` in `core/app_update.py`: an update replaces only those names. Both ZIP and MSI launches use `%LOCALAPPDATA%\wLib` for user data and browser downloads, so the portable ZIP does not store the library in its extraction directory.

The MSI installs per-user beneath `%LOCALAPPDATA%\Programs\wLib`, creates a Start Menu shortcut, and never targets `%LOCALAPPDATA%\wLib` user data. Its setup wizard (WiX UI extension, added automatically by the build script) offers an unchecked desktop-shortcut option and a "Launch wLib" option on the finish page; silent installs can pass `INSTALLDESKTOPSHORTCUT=1`. Validate install, repair, major upgrade, installed smoke, uninstall, shortcut cleanup, and data retention with the script below. An uninstall runs `wLib.exe --remove-login-entry` before the files go (custom action `RemoveLoginEntry`, not in a major upgrade, result ignored), so no entry for a removed program stays at login. Run:

For a new user the setup also shows a **Data folder** page. A library or a chosen folder in `%LOCALAPPDATA%\wLib` skips it. The public property `WLIBDATAFOLDER` does the same for a silent install:

```powershell
msiexec /i wLib-1.2.0-windows-x64.msi /qn WLIBDATAFOLDER="D:\wLib"
```

The setup creates no folder and touches no data. It only writes `HKCU\Software\wLib\wLib\RequestedDataFolder`; wLib checks that folder at its first start (`core/data_folder_start.py`) and ignores the value as soon as a library or a choice exists. Updates, repairs and uninstalls may therefore rewrite or remove it.

```powershell
.\scripts\test-windows-msi.ps1 -MsiPath .\dist\windows\wLib-1.2.0-windows-x64.msi
```

Run the lifecycle check after a full local build, in a Windows account without an existing wLib MSI installation. It uses the canonical frozen payload and WiX to build a higher-version MSI, writes logs under `build/windows/msi-lifecycle/`, and refuses to replace an existing installation.

Authenticode signing is optional and requires `signtool.exe` on `PATH` (from the Windows SDK). Set `WLIB_SIGNING_CERT_PATH` to a PFX, optionally set `WLIB_SIGNING_CERT_PASSWORD`, and optionally override `WLIB_SIGNING_TIMESTAMP_URL`. Credentials are read only from the environment; unsigned builds emit a warning. Cross-compiling Windows releases from Linux is unsupported.

### Windows release qualification

The initial pipeline has been exercised on Windows 11 x64 with source/frozen smoke tests, normal UI startup, portable ZIP creation, and silent MSI install/repair/major-upgrade/uninstall. GitHub's `windows-2022` runner provides clean x64 packaging coverage. Before calling a release broadly Windows 10-qualified, repeat the visible UI and game-launch checks on a clean, fully patched Windows 10 x64 machine; that manual hardware/OS pass is not represented by the Server 2022 runner. Scraping uses guest HTTP requests with no browser download. Unsigned local artifacts may show Windows publisher warnings.

### Smoke Backend Test

The smoke test (`scripts/smoke_backend.py`) is a lightweight verification tool that:

- Runs backend initialization without opening the UI
- Uses temporary HOME and `WLIB_DATA_DIR` paths to avoid touching the user's library on either platform
- Tests Qt platform configuration and backend initialization
- Exercises extension file synchronization

Use it for quick CI checks or to verify backend changes before running the full app. It runs the same way on Linux and Windows: `uv run python scripts/smoke_backend.py`. Linux contributors can run the same checks with `bash scripts/check-python.sh` inside an activated `.venv`, or use `bash scripts/check-python-clean.sh` to verify a fresh environment end-to-end.

### Library scale benchmarks

Two developer tools measure wLib with a large generated library (1000 games by default). They do not read or change your real library, and they are not part of CI. Compare two runs only on the same machine.

**Backend** (`scripts/bench_library_scale.py`) builds N games with real cover files (JPEGs from 600 to 1920 pixels wide, and animated GIFs for 10 % of the games) in a temporary data folder. It then starts the cover server and measures:

- the game list (`get_all_games` alone and `get_games` as the UI gets it): cold run, median and slowest of 10 runs, and the JSON size;
- cover serving from `127.0.0.1:8183` with 6 parallel requests;
- the card copies that Qt makes (animated covers, and static ones wider than 640 px), with the list timed again after they exist.

```bash
.venv/bin/python scripts/bench_library_scale.py
.venv/bin/python scripts/bench_library_scale.py --games 2000 --json /tmp/bench-backend.json
```

Options: `--games N`, `--seed N` (the same seed builds the same library), `--animated-share 0.1`, `--json PATH`, `--keep` and `--list-only`. The cover URLs only work on port 8183, so close wLib first; the script stops if the port is in use. `--list-only` measures only the game list and starts no cover server, so it also runs while wLib is open.

Numbers on the development machine (2026-12-14, 1000 games, seed 1, `--list-only`): `get_games` median 102 ms before the faster list build (design D9) and 48 ms after it. The catalog download is turned off in the temporary library. With `--keep`, the script keeps the library and prints the command that opens it in the real app (after `npm run build`, without `DEV_MODE`, because Vue dev mode is several times slower). Delete the folder when you are done.

**Frontend** (`tests/library_scale_bench.js`) loads N generated games into the browser mock app. Each game has its own real JPEG cover (600, 1280 or 1920 pixels wide), which the script serves through a Playwright route. It measures first render, scrolling to the end one screen height per step, search, clearing the search, reversing the sort, card size, Ctrl-click, Shift-click range, clearing the selection, library refresh and grid/list switches. Each action runs 3 times. The library keeps only the cards near the screen, so each run starts at a fixed place: the end of the library for search, sort, card size and layout, the top for selection and refresh. The Shift-click range goes from the 6th to the 401st game; the script scrolls that game into the page first and reads the selected count from the bulk bar. The script also reports rendered cards, DOM nodes, JS heap and long tasks, at the end of the scroll and the most seen during it. It restores the browser storage it changes.

```bash
(cd ui && npm run build && npm run preview -- --port 4173 --strictPort)   # in another terminal
playwright-cli -s=bench open "http://localhost:4173/?benchGames=1000&benchCommit=$(git rev-parse --short HEAD)#/"
playwright-cli -s=bench run-code --filename tests/library_scale_bench.js | sed -n '/^### Result/{n;p}' > /tmp/bench-frontend.json
playwright-cli -s=bench console info   # the results table
playwright-cli -s=bench close
```

The query options are `benchGames` (default 1000), `benchSeed` (default 1), `benchCommit` and `benchOnly=covers`. Use the production build: Vue dev mode (`npm run dev`) is several times slower. Each time includes the two frames after the change, so at 60 Hz no time is lower than about 17–33 ms. The search time also includes the 150 ms pause that the search box waits after typing. Headless Chromium is not the QtWebEngine that wLib uses, so use these numbers to compare runs. To check the real app, use the backend benchmark's `--keep` library.

The last part is the **quick scroll**: 183 games with one kind of large cover (1920×1080 JPEG, 2000×3000 PNG, 1920×1080 AVIF), each once with originals only and once with small copies. The script scrolls down and up twice at 150 px per frame. `missing` is the share of recorded pictures in which at least 25 % of the cover area is blank; `slow frames` are frames over 25 ms, measured in a separate pass, because recording slows frames itself. With copies, `missing` should be at most 5 %. Add `benchOnly=covers` to the address to run only this part (about 15 seconds per case).

Headless Chromium draws and decodes without the GPU, so its quick scroll differs from the real window. To run the same scroll in Qt WebEngine, open the page in a plain Qt window (`scripts/bench_qt_window.py`) and attach to it. Keep `npm run preview` running:

```bash
.venv/bin/python scripts/bench_qt_window.py "http://localhost:4173/?benchOnly=covers#/"   # in another terminal
playwright-cli -s=qt attach --cdp=http://127.0.0.1:9444
playwright-cli -s=qt run-code --filename tests/library_scale_bench.js | sed -n '/^### Result/{n;p}' > /tmp/bench-qt.json
playwright-cli -s=qt console info   # the results table
playwright-cli -s=qt detach
```

On Linux, this starts the window in an invisible session that still uses the GPU, in place of the first line:

```bash
XDG_RUNTIME_DIR=$(mktemp -d) QT_QPA_PLATFORM=wayland env -u DISPLAY -u WAYLAND_DISPLAY dbus-run-session -- \
  kwin_wayland --virtual --width 1700 --height 1100 --socket wl-bench \
  --exit-with-session "$PWD/.venv/bin/python $PWD/scripts/bench_qt_window.py http://localhost:4173/?benchOnly=covers#/"
```

### Source-rich benchmarks

The multisource milestone has its own deterministic dataset (`scripts/bench_dataset.py`). One `--games` count and `--seed` (default `DATASET_SEED` in `scripts/compat_tools.py`) always give the same input:

- a catalog built and published with this tree's builder to a local bucket folder: one F95 thread per library game, `CATALOG_EXTRA` (4) more threads per game for Discover, LC threads (30 % of games), DLsite works (40 %, a quarter of them with a second edition), VNDB (25 %), Steam (15 %) and itch.io games (15 %), their links and groups, and an itch.io gallery package;
- a library that uses those listings, with per-game preferences and a locked title on 20 % of the games, and F95 and LC version rows.

`bench_library_scale.py --profile source-rich` seeds the library and installs the catalog in one process (`--stage prepare`), then measures in a fresh process (`--stage measure`): backend start (`init_db` + `Api()`), the game list, batched source resolution (cold: the first pass fills values; warm: a pass with nothing to change), the Discover index build and searches, eight game detail calls on up to 50 games, peak memory, catalog transfer, and disk. The library timer starts with the first call and records `--repeat` warm reads. Resolution records the first pass and at least one warm pass (one third of `--repeat`, rounded down). Each detail call reports the first result, median and maximum across sampled games. `--optional` enables optional data and verifies that the installed gallery is readable. The run uses a temporary home and a dead HTTP proxy, so it never reads your library or sends a request.

```bash
.venv/bin/python scripts/bench_library_scale.py --profile source-rich --games 1000 --json /tmp/rich.json
.venv/bin/python scripts/bench_discover.py --generate 1000 --runs 5 --json /tmp/discover.json
.venv/bin/python scripts/bench_compare.py --games 1000 --samples 5 --repeat 10 --json /tmp/compare.json
```

`scripts/bench_compare.py` runs the same dataset on the pre-milestone reference (`PRE_MILESTONE_REF`, a temporary worktree with its own venv) and on this tree with optional data off and on. Each sample is a fresh data folder and fresh processes; the variants alternate order (ABBA). It reports every metric's median and range over the samples and a disposition: `regression` (the candidate's best sample is worse than the baseline's worst and the medians differ by more than `--tolerance`, default 10 %, and `--floor`, default 2), `improvement`, `within noise`, or `unverified` when the baseline has no value (a call it lacks). An unverified row is not a pass. `--accept FILE` (`{"metric": "reason"}`) marks an explained regression as accepted. The script exits 1 when the reference cannot be built or a run fails, and 2 when an unexplained regression remains. The report records both revisions, the dataset counts, the sample and repeat counts, the OS, CPU model, CPU count, RAM and Python version. Compare numbers only from the same machine. The comparison needs at least two samples. Both the reference comparison and the optional-data comparison contribute to the exit status. Blank reasons cannot accept regressions. The comparison process samples peak disk use about every 50 ms during preparation and measurement, including SQLite journals and the separate index. Shorter peaks may go unseen. Use a fresh workspace for staged measurements. Preparation refuses a populated data directory, and measurement checks the fixture marker and parameters before opening the library. Building the dataset twice with the same `--games` and `--seed` gives byte-identical files.

`bench_discover.py --generate N` measures the generated catalog instead of the real one; `--runs K` repeats the whole pass and prints the median and range.

### Startup benchmark

`scripts/bench_startup.py` (Linux only) starts the real desktop app and measures the time from process spawn until the Library is on screen, not only until the window opens. It copies your data folder (it only reads the real one; `--data-from PATH` picks another), then runs rounds of two starts each:

- **cold**: the WebView profile (HTTP, code and GPU caches, local storage) and the wLib cache folder start empty, and the app files (Python runtime, `.venv` with Qt, `core/`, `ui/dist`, or `/opt/wlib`) and the data copy are dropped from the OS page cache with `posix_fadvise(DONTNEED)` (no root). The font and GPU shader caches that all desktop apps share are linked from your real cache folder; `--empty-system-caches` leaves them out too.
- **warm**: a second start on the same folders, with every cache the cold start filled.

The script reads the page over the Qt WebEngine remote-debugging port. A probe in the page checks the Library on each animation frame. It reports, in ms after spawn: `debug_port`, `page_start`, `first_paint`, `library_shown` (game cards or the empty state, no loading skeletons), `covers_loaded` (every cover in view has loaded: the main result) and `lcp` (largest contentful paint). The table shows the median and range of each mode.

```bash
.venv/bin/python scripts/bench_startup.py                       # source: .venv + main.py + ui/dist
.venv/bin/python scripts/bench_startup.py --app installed --rounds 5
.venv/bin/python scripts/bench_startup.py --mock-games 1500     # generated library
.venv/bin/python scripts/bench_startup.py --json /tmp/startup.json --screenshots /tmp/startup-shots
```

`--mock-games N` measures a generated library instead of your data: the backend benchmark's games and covers (real JPEGs from 600 to 1920 pixels wide, animated GIFs for 10 %), with onboarding and the first-start passes marked done and the card copies already made before the first measured start (so measured starts do not build card copies). `--mock-seed N` (default 1) builds the same library each time. Building 1500 games and their card copies takes about a minute.

Close wLib first (the script stops if port 8183 is in use) and run `npm run build` first for the source mode (the script warns when `ui/dist` is older than `ui/src`). The copy turns off update checks, the catalog download and library sync so the network does not change the numbers; `--keep-network` keeps the copied settings. The app windows open on your desktop one after another; do not use the machine while it runs. The starts run one at a time, and the script stops when less than 3 GiB of RAM is free.

Numbers on the development machine (2026-12-14, 3 rounds, source mode, median `library_shown` / `covers_loaded`; generated library with card copies prebuilt):

- 36 games: before startup bridge changes — cold 2892 / 3059 ms, warm 758 / 924 ms; after — cold 2963 / 3167 ms, warm 721 / 888 ms (installed 1.2.0 build, 1 round: cold 3761 ms, warm 1309 ms `covers_loaded`).
- `--mock-games 1500`: before startup bridge changes — cold 3697 / 3980 ms, warm 1312 / 1570 ms (`library_shown` 547 ms after `first_paint`); after startup bridge changes — cold 3602 / 3902 ms, warm 1126 / 1397 ms (`library_shown` 380 ms after `first_paint`); before deferring cover services and mmap GIF check — cold 3574 / 3874 ms, warm 1142 / 1426 ms (`library_shown` 398 ms after `first_paint`); after — cold 3286 / 3594 ms, warm 950 / 1216 ms (`library_shown` 214 ms after `first_paint`).

## Linux Build Pipeline (`scripts/build.sh`)

When the build script executes, it follows these precise steps:

1. **Frontend Compilation**: 
   - (Recommended pre-check) run `npm run typecheck` in `ui/` to validate the TypeScript frontend before packaging.
   - Navigates into `ui/` and runs `npm run build`.
   - The Vite bundler compiles the Vue application and outputs static HTML/JS/CSS assets into `ui/dist/`.
2. **PyInstaller Bundling**: 
   - Executes PyInstaller against `main.py` to freeze the Python environment.
   - Uses `--add-data` explicitly to bundle the entire `ui/dist/` web root, the browser `extension/` assets, and application icons directly alongside the binary.
   - Outputs a standard dynamic binary folder into `dist/wlib-bin/`.
3. **Library Cleanup (Crucial for Binary Releases)**:
   - PyInstaller often aggressively scoops up core system libraries (`libstdc++`, `libvulkan`, `libdrm`, `GLib`, `GTK`) that should instead be provided by the host OS.
   - `build.sh` explicitly strips and deletes these bundled low-level libraries from the PyInstaller output. This ensures the application respects the host's Mesa/Nvidia drivers and doesn't crash on driver mismatch.
4. **Release Staging**:
   - Copies the PyInstaller output into `build/wLib-<version>-linux-x86_64/`.
   - Adds `wlib`, the shared release launcher from `packaging/wlib-launcher`.
   - Adds `wlib.desktop`, `wlib.png`, `icon.svg`, and `LICENSE`.
5. **Artifact Creation**:
   - Creates `dist/wLib-<version>-linux-x86_64.tar.gz` from the staged folder.
   - When `nfpm` is available and the version is package-manager valid, or when `WLIB_BUILD_NATIVE_PACKAGES=1`, creates `.deb` and `.rpm` from `packaging/nfpm.yaml`.
   - When the version is release-like, or when `WLIB_BUILD_AUR=1`, generates AUR `PKGBUILD` and `.SRCINFO` under `dist/aur/`.
   - Uses `appimagetool` to convert an AppDir copy of the staged folder into a single executable `.AppImage`.

Set `WLIB_SIGNED_FIREFOX_XPI=/path/to/wLib.xpi` to bundle a signed Firefox add-on; without it, the build generates an unsigned local fallback. The release workflow sets it from the signed extension artifact.

## Shared Release Launcher

Release execution begins at the shared `wlib` bash launcher instead of directly hitting `wlib-bin`.

- tar.gz users run `./wlib` from the extracted folder.
- Native package users run `/usr/bin/wlib`, which resolves to `/opt/wlib/wlib`.
- AppImage users run `AppRun`, which delegates to the staged `wlib` launcher with AppImage-specific environment variables.

This script acts as a safety layer for cross-distro GPU compatibility:

### GPU Detection Pipeline

The shared launcher executes a multi-stage GPU detection pipeline:

1. **Environment Variable Checks**: Respects `LIBGL_ALWAYS_SOFTWARE=1` and `GALLIUM_DRIVER=llvmpipe|softpipe` for forced software rendering
2. **glxinfo Probe**: Uses `glxinfo -B` to detect the OpenGL renderer string and direct rendering status
3. **DRM Render Nodes**: Checks for `/dev/dri/renderD*` devices as a fallback detection method
4. **GPU Vendor Detection**: Reads `/sys/class/drm/card*/device/vendor` to identify AMD (0x1002), Intel (0x8086), or NVIDIA (0x10de) GPUs
5. **Final Fallback**: Defaults to software rendering if no GPU is detected

### Renderer Selection Logic

- **Software Rendering**: Sets `QT_QUICK_BACKEND=software` when no GPU is usable or a software renderer is detected, marks it wLib-owned (`WLIB_OWNED_ENV`) and exports `WLIB_GPU_REASON=<detection reason>` (also wLib-owned), so wLib shows the reason in Diagnostics.
- **Hardware Acceleration**: Leaves Qt to auto-select the renderer when a capable GPU is detected with direct rendering enabled
- **Crash guard owner**: the launcher does not write, read or remove `<data dir>/.gpu_crash_guard`. wLib owns it in every build (Linux release formats, Windows, runs from source); see "Rendering decision and GPU crash guard" below.

### Rendering decision and GPU crash guard

`main.py` decides the rendering mode before Qt starts, after `Api()` opened the database (`prepare_render_mode()`, `core/render_mode.py`):

1. The user's environment forces software (`LIBGL_ALWAYS_SOFTWARE=1`, `GALLIUM_DRIVER=llvmpipe|softpipe`, or a `QT_QUICK_BACKEND=software` that wLib does not own): software, reason `environment`.
2. The launcher chose software (wLib-owned `QT_QUICK_BACKEND` and `WLIB_GPU_REASON`): software, reason `launcher:<reason>`.
3. The device-local `graphics_rendering` setting is `software`: software, reason `fallback` (after an automatic switch) or `setting`.
4. Otherwise: the GPU, reason `automatic`.

For its own software choice wLib sets `QT_QUICK_BACKEND=software` and marks it wLib-owned; Qt WebEngine turns that into `--disable-gpu` for the page. Game launches and host openers drop it; the built-in web player keeps it (`PLAYER_ENV_NAMES`).

The crash guard is JSON (`{"pid", "started_at", "messages", "stable"}`). `start_webview()` writes it right before `webview.start()`, only in GPU mode and only after the page server port check, and removes it after the window closed. A Qt message handler (`qInstallMessageHandler`) writes every Qt message to stderr in Qt's own format (`qFormatLogMessage`) and adds GPU failure messages (`GPU_FAILURE_PATTERNS`: GBM buffer, OpenGL context, graphics backend, QRhi/RHI, D3D11 smoke test) to the guard; a guard that holds a message stays after a normal close. `watch_gpu_guard_stable()` marks the guard `stable` once the page has loaded and run for `STABLE_AFTER_SECONDS` (60 s). A stable guard without a message (left by a power cut, a hard reset or a killed process) is removed at the next start without a fallback. A start that finds any other guard (also an older launcher's bare-PID file) sets `graphics_rendering=software` and `graphics_fallback={"at", "reason": "crash"|"qt-message", "message"}`, then deletes the file. The setting stays Software until the user chooses Automatic in Settings > Advanced > Graphics rendering, which clears `graphics_fallback`. Startup errors before the window (damaged database, busy port) leave no guard.

### Renderer Diagnostics Logging

The shared launcher logs comprehensive launch context to `wlib-launch.log` in the default data folder. AppImage launches log to `appimage-launch.log` there. The logs stay there when the user chose another data folder; with `WLIB_DATA_DIR` they are in that folder:

- Session type (X11/Wayland) and display server variables
- Qt platform selection source and renderer backend choice
- GPU detection reason, detected renderer, and direct rendering status
- SSL certificate paths and library path restoration

The Python backend mirrors this information to `<data dir>/renderer-diagnostics.log` with additional Qt webview introspection and WebGL renderer probing from the browser context.

### Environment Restoration

Before launching the Python binary, the shared launcher:

- Restores the host's `LD_LIBRARY_PATH` from `LD_LIBRARY_PATH_ORIG` to prevent bundled libraries from shadowing host GPU drivers
- Adds `QT_QUICK_BACKEND` to `WLIB_OWNED_ENV` when the GPU check sets it and the user had not, so host programs that wLib opens do not inherit software rendering (`wlib.sh` does the same)
- Configures SSL certificates from bundled certifi or system paths
- Sets `WLIB_LAUNCH_LOG` for Python-side diagnostic mirroring
- Sets `WLIB_APPIMAGE_LAUNCH_LOG` as a compatibility alias for AppImage launches

## Native Package Builds

Native package builds use nFPM.

```bash
# Build AppImage/tar.gz and, if nfpm is installed, native packages
bash scripts/build.sh "1.2.0"

# Force native package generation and fail if nfpm is unavailable
WLIB_BUILD_NATIVE_PACKAGES=1 \
WLIB_MAINTAINER="Kirin <maintainer@example.com>" \
bash scripts/build.sh "1.2.0"
```

nFPM reads `packaging/nfpm.yaml` and receives these environment variables from the build script:

- `WLIB_PACKAGE_SOURCE`: staged release folder path.
- `WLIB_PACKAGE_VERSION`: package-manager version without a leading `v`.
- `WLIB_PACKAGE_RELEASE`: package revision, default `1`.
- `WLIB_MAINTAINER`: maintainer metadata for deb/rpm packages.

Each package also gets `/opt/wlib/install-kind` (`deb` or `rpm`) through `packager:` entries, and the staged folder holds `VERSION`. See [In-app update inputs](#in-app-update-inputs).

Package dependencies:

- `depends` lists only what the app needs to start: GTK 3, the xcb and xkbcommon libraries Qt loads, CA certificates and `glxinfo` (the launcher's GPU probe).
- Wine and winetricks are `recommends`. The app works without them and reports a missing tool when a feature needs it. Debian ships winetricks only in `contrib`, which stock installs do not enable, so a hard dependency made the `.deb` uninstallable there. apt, dnf and zypper install recommends by default when the package is available.
- The `.rpm` requires library sonames (`libgtk-3.so.0()(64bit)`) and the `/usr/bin/glxinfo` path, not package names, because Fedora and openSUSE name the packages differently. Both resolve these.
- The packages are not signed. Fedora's `dnf` installs a local unsigned rpm. openSUSE's `zypper` needs `--allow-unsigned-rpm`.
- To check a dependency change, build stub packages with the `goreleaser/nfpm` image and install them on `debian:stable`, `ubuntu:latest`, `fedora:latest` (`dnf install ./…`) and `opensuse/tumbleweed` (`zypper install --allow-unsigned-rpm ./…`).

## Flatpak Bundle

The Flatpak bundle repackages the same staged PyInstaller release folder used by the tar.gz, deb and rpm. It needs `flatpak` and either Flathub's `org.flatpak.Builder` or a `flatpak-builder` on `PATH`, plus the Flathub remote for the `org.freedesktop.Platform`/`Sdk` 26.08 runtime. The matching runtime is fetched on first install if needed.

Controller navigation uses the `input` device permission introduced in [Flatpak 1.15.6](https://github.com/flatpak/flatpak/releases/tag/1.15.6). Older clients ignore the unknown permission in the installed app's metadata, so the permission itself does not block installation or launch. Controller access through `/dev/input` requires a client that supports the permission. See the [Flatpak permission documentation](https://docs.flatpak.org/en/latest/sandbox-permissions.html#device-access) and the [Flatpak 1.14 metadata loader](https://github.com/flatpak/flatpak/blob/1.14.10/common/flatpak-context.c#L1548-L1568).

QtWebEngine identifies controllers using udev’s device database. The manifest mounts `/run/udev/data` read-only alongside the input device nodes. In the Flatpak test, a controller connected before launch moved library focus. QtWebEngine did not recognize a controller connected after launch in the sandbox.

The manifest also builds 7-Zip 26.05 from pinned upstream sources verified by SHA-256. It installs `/app/bin/7zz` with RAR decoding support and `/app/share/licenses/7zip/License.txt`, so `.7z` and `.rar` installs need no host extractor. This module is exclusive to Flatpak; other release formats keep using system archive tools.

The source archive has no enclosing directory, so extraction uses `strip-components: 0`. The SDK's GCC emits an array-bounds diagnostic in upstream COM progress code; the build keeps that diagnostic as a warning while retaining errors for other warnings.

```bash
# Build AppImage/tar.gz and, when Flatpak tooling is available, the Flatpak bundle
bash scripts/build.sh "1.2.0"

# Force Flatpak generation and fail if no Flatpak builder is available
WLIB_BUILD_FLATPAK=1 bash scripts/build.sh "1.2.0"

# Skip the Flatpak bundle explicitly
WLIB_BUILD_FLATPAK=0 bash scripts/build.sh "1.2.0"
```

`WLIB_BUILD_FLATPAK` accepts `auto|1|0` like `WLIB_BUILD_NATIVE_PACKAGES`. `auto` builds when `flatpak-builder` is on `PATH` or Flathub's `org.flatpak.Builder` is installed, so local builds without Flatpak tooling still produce the other artifacts. The bundle is written to `dist/wLib-<version>-x86_64.flatpak` and starts through the shared `packaging/wlib-launcher`, keeping GPU detection, crash guard handling, SSL setup and launch logging.

The build prefers Flathub's `org.flatpak.Builder` when it is installed (the release workflow installs it): distro `flatpak-builder` packages as old as 1.2.x invoke the legacy `appstream-compose` binary that current SDKs no longer ship, while the modern builder runs `appstreamcli compose`. Its dependency install is wrapped in `dbus-run-session` when available, since headless runners provide no session bus. A `flatpak-builder` on `PATH` is used as fallback.

## Nix Package

`flake.nix` exposes `packages.x86_64-linux.wlib` (also `default`) and `overlays.default`; the derivation is `nix/package.nix`. Unlike the other Linux formats it builds from source instead of repackaging the PyInstaller folder:

- The Vue frontend builds with `buildNpmPackage` and Node 22. Dependencies come from `ui/package-lock.json` through `importNpmLock`, so there is no npm dependency hash to update when the lockfile changes.
- The Python side is a `python3.withPackages` environment from nixpkgs (pywebview, QtPy, PyQt6, PyQt6-WebEngine, certifi, cryptography, libtorrent-rasterbar). Add any new runtime dependency in `pyproject.toml` to that list too.
- The version is read from `APP_VERSION` in `core/app_version.py`.
- `bin/wlib` runs the shared `packaging/wlib-launcher` with `WLIB_APP_DIR` pointing at `share/wlib`. The launcher's `./wlib-bin` is a wrapper that runs `main.py` with the Python environment and the Qt wrapper environment, so GPU detection, crash guard, SSL setup and launch logging work as in the other formats.
- Runtime tools (glxinfo, xdg-open, gdbus, 7zz, bsdtar, bubblewrap and, unless `withWine = false`, Wine and winetricks) are appended to `PATH`, so user-installed versions win.
- The install check runs `main.py --smoke-test` against temporary HOME and data directories.
- No signed Firefox XPI is bundled, so the extension sync writes the unsigned fallback; Firefox users install the signed XPI from the GitHub release.
- Store files are read-only with a 1970 mtime. The extension sync makes its copies owner-writable and builds the fallback XPI with `strict_timestamps=False`, so keep both when changing it.
- `flake.lock` pins nixpkgs; run `nix flake update` to move it forward.

```bash
nix build .#wlib
./result/bin/wlib
```

## AUR Metadata

The AUR package is `wlib-bin` because it repackages a prebuilt upstream binary release.

```bash
WLIB_MAINTAINER="Kirin <maintainer@example.com>" \
scripts/generate-aur-package.sh "v1.2.0"
```

The script expects the matching release tarball in `dist/`, computes its SHA-256 checksum, and writes:

- `dist/aur/PKGBUILD`
- `dist/aur/.SRCINFO`

The script itself does not publish to the AUR. The release workflow's `aur` job pushes these files to `wlib-bin` on stable tags when `AUR_SSH_PRIVATE_KEY` is configured. `.SRCINFO` takes its `pkgdesc` from `packaging/aur/PKGBUILD.in`, so change the description only in the template.

## Package copy checklist

The primary description is “An open-source adult game manager and launcher”. Each package keeps its own static copy. When the description changes, update every row, keep F95Zone and LewdCorner in longer texts and in search keywords, and say that any game is welcome where there is room.

| Source | Field | Current text |
|---|---|---|
| `wlib.desktop` (AppImage, tar.gz, deb, rpm, Nix, AUR; Flatpak renames it) | `Comment`, `Keywords` | “Adult game manager and launcher”; keywords include `adult`, `launcher`, `f95zone`, `lewdcorner` |
| `packaging/flatpak/io.github.kirin_3.wLib.metainfo.xml` | `<summary>`, `<description>`, `<keywords>` | Summary “Adult game manager and launcher”; the description names both forums and the other sites as optional |
| `packaging/nfpm.yaml` (deb, rpm) | `description` | First line “Open-source adult game manager and launcher.” |
| `flake.nix` | `description` | “wLib - Open-source adult game manager and launcher” |
| `nix/package.nix` | `meta.description` | “Adult game manager and launcher” (Nix style: no article, no final period) |
| `packaging/aur/PKGBUILD.in` (read by `scripts/generate-aur-package.sh`) | `pkgdesc` | “Open-source adult game manager and launcher for F95Zone, LewdCorner and local games” |
| `scripts/build-windows.ps1` | `FileDescription` | “wLib adult game manager and launcher” |
| `packaging/windows/wLib.wxs` | `SummaryInformation Description` | “wLib adult game manager and launcher” |

Before a release with copy changes:

1. Run `desktop-file-validate wlib.desktop` and `appstreamcli validate --no-net packaging/flatpak/io.github.kirin_3.wLib.metainfo.xml`.
2. Generate the AUR files from a test tarball in a scratch copy and compare `makepkg --printsrcinfo` with `.SRCINFO`.
3. Check with `git diff` that no app ID (`io.github.kirin_3.wLib`, `wlib-bin`, `wlib`), `Exec`, icon, artwork, homepage or update URL changed. These keep desktop integration, existing installs and in-app updates working.
4. The README, the wiki and the empty Library use the same description. Leave historical release notes as they are.

## Manual Build Example

If you want to produce a release build locally:

```bash
# Provide an explicit version string
bash scripts/build.sh "1.2.0"
```

The resulting artifacts are placed in `dist/`. With nFPM available, the output includes:

- `wLib-1.2.0-x86_64.AppImage`
- `wLib-1.2.0-linux-x86_64.tar.gz`
- `wLib-1.2.0-linux-x86_64.deb`
- `wLib-1.2.0-linux-x86_64.rpm`
- `dist/aur/PKGBUILD`
- `dist/aur/.SRCINFO`

With Flatpak tooling available, or with `WLIB_BUILD_FLATPAK=1`, it also includes:

- `wLib-1.2.0-x86_64.flatpak`

## Testing Steam Deck integration without a Deck

On a Linux desktop with Steam, gamescope and a controller installed, a Steam Deck-like session can be started with:

```bash
gamescope -e -- steam -gamepadui -steamdeck
```

Set `WLIB_STEAM_DECK=1` when starting wLib to test the Deck default mode; `WLIB_STEAM_DECK=0` forces desktop detection. Add wLib in Settings, choose the games mode, and close Steam so queued shortcut changes and artwork can be applied. Start Steam again to inspect them. For an isolated headless-launch check, run `.venv/bin/python main.py --launch <game-id>` against a library with a native game; verify its play session after exit. Test a Proton game separately, including Steam's Exit game and Stop in an open wLib window. The Steam overlay in Flatpak host launches is experimental.

A desktop session hides Flatpak problems, because Flatpak's session helper already has `DISPLAY` there. To test what gamescope focuses without Steam or a screen, run `env -u DISPLAY -u WAYLAND_DISPLAY dbus-run-session -- gamescope --backend headless -e --xwayland-count 2 -- <script>`. In the script, set `GAMESCOPECTRL_BASELAYER_APPID` on the first display's root window to `<id>, 769`, start wLib on the second display with `SteamGameId=<id * 2^32 + 33554432>` under a program named `reaper` with the arguments `SteamLaunch AppId=<id> --`, and read `GAMESCOPE_FOCUSED_APP` and `GAMESCOPE_FOCUSABLE_WINDOWS` with `xprop -root`.

The same works in the real Game Mode of a SteamOS VM without a Steam account (checked with SteamOS 3.9.10): `steamosctl switch-to-game-mode`, take the environment of the `steam` process and `/run/user/1000/gamescope-environment`, set `DISPLAY=:1` and `SteamGameId`, set the atom on display `:0`, and start wLib under `~/.local/share/Steam/ubuntu12_32/reaper`.

For controller navigation, configure the wLib Steam shortcut with Steam Input's **Gamepad** layout. To test the Gaming Mode and TV mode Auto path on a desktop, launch `gamescope -e -- steam -gamepadui`, open the wLib shortcut, and check navigation, Steam's on-screen keyboard, and that controller input stops reaching wLib while a game has focus. Also test on the normal desktop, where Auto should leave TV mode off.

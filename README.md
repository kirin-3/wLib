<p align="center">
  <img src="docs/readme/wordmark.svg" alt="wLib" width="196">
</p>

<p align="center">
  <strong>An open-source adult game manager and launcher</strong><br>
  Organize and launch local games, check for updates and back up saves on Linux, Windows and Steam Deck.<br>
  Any game is welcome. Connect F95Zone, LewdCorner and other sites when you want them.
</p>

<p align="center">
  <a href="https://github.com/kirin-3/wLib/releases/latest"><strong>Download wLib</strong></a> ·
  <a href="#installing">Install</a> ·
  <a href="#features">Features</a> ·
  <a href="https://github.com/kirin-3/wLib/wiki/Getting-Started">Getting started</a> ·
  <a href="https://github.com/kirin-3/wLib/wiki">User guide</a> ·
  <a href="https://github.com/users/kirin-3/projects/2">Roadmap</a>&nbsp;·&nbsp;<a href="https://thekirin.net/discord">Discord</a>
</p>

![The wLib library with four updates marked in green on the game covers](docs/screenshots/library.png)

<p align="center">
  No ads. No wLib account. No site account needed to start. Your library stays on your computer unless you turn on <a href="https://github.com/kirin-3/wLib/wiki/Sync-and-Backup">sync</a>.
</p>

## Installing

Pick a package from the [latest release](https://github.com/kirin-3/wLib/releases/latest). All builds are for x64.

| System | What to download |
| --- | --- |
| Linux | **AppImage** for most distros, or a `.tar.gz` archive |
| Steam Deck | **Flatpak** or AppImage in Desktop Mode |
| Debian, Ubuntu, Mint | `.deb` |
| Fedora, openSUSE | `.rpm` |
| Windows | **MSI installer** or portable `.zip` |

On Arch, use `wlib-bin` from the AUR. On Nix, use the [flake](https://github.com/kirin-3/wLib/wiki/Installing#nixos-and-nix). See the [installation guide](https://github.com/kirin-3/wLib/wiki/Installing) for commands and optional tools.

<details>
<summary>Quick start for AppImage and Windows</summary>

On Linux, open a terminal in the download folder and run this command. On Ubuntu 22.04 or newer, install `libfuse2` first.

```bash
chmod +x wLib-*.AppImage && ./wLib-*.AppImage
```

On Windows, run the installer or extract the portable archive to a folder you can write to and open `wLib.exe`. Windows may show a warning because the builds are unsigned. Each release includes SHA-256 checksums.

</details>

## Features

### Organize your library

Choose **Import a folder of games** in an empty library. wLib reads each folder to suggest a title, version and engine. If you have the game catalog, wLib also looks for matches offline. Review the suggestions before importing.

For a single game, open **Add game** and type a title, choose a file or paste a link. You can also drop a game file, folder or archive on the window. A title is enough to save a game. Add the files later from the game's details.

Choose which sites to use in **Settings → Sources**. F95Zone, LewdCorner, DLsite, VNDB, Ryuugames, Steam, itch.io and Anime-Sharing are all optional. Turn on **Local only** during setup to stop automatic game requests on this device, including remote covers and update checks.

Already tracking games elsewhere? [Import your library](https://github.com/kirin-3/wLib/wiki/Sync-and-Backup#import-from-another-app) from F95Checker, Atlas, XLibrary, f69, Game-List, Playnite, F95zone Library or LewdCorner Launcher.

- **Smart collections** turn a filter into a tab that updates itself. Try one for installed RPG Maker games you haven’t started, then use **Random** to pick one from that tab.
- **Unplayed update** finds games where the installed version differs from the one you last played. Open the **Journal** to see when you played each version and for how long.
- **Bulk actions** let you tag a whole series, change launch settings or back up saves for several games at once. You can undo most edits with **Ctrl+Z**.

<p align="center">
  <img src="docs/screenshots/library-list.png" width="49%" alt="List view with versions, play status and ratings">
  <img src="docs/screenshots/game-journal.png" width="49%" alt="A game’s play journal grouped by version">
</p>

<details>
<summary>Library views, filters and personal notes</summary>

- Switch between grid, list, compact and banner views. Choose a card size and whether animated covers play on hover, always or never.
- Combine up to four filter groups with **OR**. Include or exclude tags, match any or all of them, and sort by recent activity or a rating weighted by review count.
- Group games by series and put them in play order. Add custom statuses, colored tags, Markdown notes and PDF or text attachments.
- Choose a light or dark theme, set an accent color, scale the interface from 80% to 150% and adjust text size separately.

[Library guide](https://github.com/kirin-3/wLib/wiki/Getting-Started#use-the-library) · [Compact view](docs/screenshots/library-compact.png) · [Banner view](docs/screenshots/library-banner.png) · [Appearance settings](docs/screenshots/settings-appearance.png)

</details>

### Launch games on Linux, Windows and Steam Deck

Choose a default executable for **Play** and keep alternate launch options for the same game. You can [set up each game](https://github.com/kirin-3/wLib/wiki/Launching-Games) separately, including commands to run before it starts and after it closes.

- **Linux** runs native builds, Windows games through Wine or Proton via umu-launcher, and RPG Maker games through a dedicated Linux runner or EasyRPG Player.
- **Windows** runs games directly, supports Java games and can use Locale Emulator for Japanese titles.
- **Steam Deck** switches to TV mode in Gaming Mode. Navigate the whole app with a controller and use Steam’s on-screen keyboard. On Linux, [add games to Steam](https://github.com/kirin-3/wLib/wiki/Steam-and-Steam-Deck) and keep your wLib settings and playtime tracking.

<p align="center">
  <img src="docs/screenshots/game-launch.png" width="49%" alt="Launch settings for an individual game">
  <img src="docs/screenshots/tv-mode.png" width="49%" alt="TV mode with a focused game and controller shortcuts">
</p>

**Sandboxing** uses bubblewrap on Linux and Sandboxie-Plus on Windows. If you enable it for a game and the sandbox can’t start, wLib refuses to launch that game. You can also block internet access per game.

<details>
<summary>Proton-GE, Winetricks, gamescope and the built-in HTML and Flash player</summary>

On Linux, download Proton-GE, give a game its own Wine prefix and install missing runtimes, fonts or RPG Maker RTPs. You can also set a Japanese locale, launch custom tools and use Cheat Engine with Wine or Proton. Open Winecfg or Winetricks, choose X11 or Wayland, or set up GameMode, MangoHud and gamescope. wLib applies fixes for common RPG Maker and NW.js black screens automatically.

On both platforms, the built-in player keeps separate saves for each HTML or Flash game and records playtime. Flash runs through Ruffle. wLib can use ffmpeg to convert videos that the player can’t play.

</details>

### Update games without starting over

For games linked to F95Zone, LewdCorner or Ryuugames, check the whole library on demand or on a schedule. Click the green **Update** tag on a cover to [choose a build](https://github.com/kirin-3/wLib/wiki/Updates-and-Downloads). Skip a release if you’d rather wait for the next one.

<p align="center">
  <img src="docs/screenshots/updates.png" width="49%" alt="Updates showing installed and available versions">
  <img src="docs/screenshots/downloads.png" width="49%" alt="Downloads with two games in progress and one queued">
</p>

- **Downloads** puts file hosts, RPDL torrents and files you’re getting through your browser in one queue. Reorder downloads, cap their speed or pause them while you play or run on battery.
- **Archive installs** work with ZIP, 7z, RAR and tar, including multipart and password-protected builds. wLib can spot matching files in your Downloads folder and fill in passwords from the thread.
- **[Game versions](https://github.com/kirin-3/wLib/wiki/Game-Versions)** let you keep the old version when you update, or install a second build next to it. Both stay under one library card, and wLib backs up your saves before you switch.
- **After an update**, wLib moves your saves across and keeps your mods switched off. It shows which mods replace files the update changed so you can review them before turning them back on.

<details>
<summary>File hosts, RPDL torrents and DLsite purchases</summary>

The [browser extension](#browser-extension) reads thread links and separates full builds from compressed editions, episodes, patches and extras. Download directly from hosts such as MEGA, Pixeldrain and Buzzheavier, or open a mirror in your browser.

**RPDL** torrents appear alongside thread links when the title and version match. Resume after restarting wLib, set a seeding time or ratio, or send the torrent to your own client’s watch folder.

Sign in to **DLsite** on its own page to import your purchases and download them in wLib, including works split into several parts.

</details>

### Back up saves and manage mods

Keep a copy of your saves before trying a different ending. When you restore a backup or import saves from another folder, wLib backs up your current saves first, then merges the files.

Add [mods and patches](https://github.com/kirin-3/wLib/wiki/Game-Mods) from folders, archives or thread downloads. Reorder mods that replace the same file, switch them off to restore the original files, or share an **install recipe** with file names and checksums.

| Engine | [Built-in tools](https://github.com/kirin-3/wLib/wiki/Saves-and-Game-Tools) |
| --- | --- |
| Ren’Py | Toggle the developer console or Universal Ren’Py Mod and extract `.rpa` archives. |
| RPG Maker MV and MZ | Edit saves, decrypt assets and manage plugins. MZ also checks dependencies and load order. |
| RPG Maker XP, VX and VX Ace | Extract RGSS archives and edit gold, items, actors, switches and variables. |
| Unity | Manage BepInEx 5 or 6 with a backup. For Windows games, try the experimental Decensor tool. |

<p align="center">
  <img src="docs/screenshots/game-tools.png" width="49%" alt="RPG Maker tools and plugin switches">
  <img src="docs/screenshots/sync.png" width="49%" alt="Library sync settings with Google Drive selected">
</p>

### Keep your library in sync

[Export your library](https://github.com/kirin-3/wLib/wiki/Sync-and-Backup) to one JSON file or sync through a shared folder, Dropbox or Google Drive. Both support optional encryption. If you make changes on two computers, wLib asks how to handle them and keeps the last five local copies for recovery.

**Collections, notes, ratings and playtime** follow you between computers. Game files, save backups, mods and per-game launch options stay on each device.

### Discover games across eight sites

[Discover](https://github.com/kirin-3/wLib/wiki/Discover) combines listings from F95Zone, LewdCorner, DLsite, VNDB, Ryuugames, Steam, itch.io and Anime-Sharing. A game listed on several sites gets one card. Search by original title or developer, filter by tags, engine and rating, or hide games already in your library. Open a card to preview screenshots.

Waiting for a game to be finished? Put it on your **Wishlist** and wLib can notify you when it’s marked complete. You can also track abandoned or on-hold threads, choose which site supplies a game’s details and turn off sites you don’t use.

### Free up disk space

[Storage](https://github.com/kirin-3/wLib/wiki/Storage) shows how much room each game takes, including save backups, torrent data and Wine prefixes on Linux. Preview cleanup suggestions for old archives, caches and leftover files before confirming anything.

Move games to another drive and wLib updates their paths. Uninstalling a game keeps it in your library as **Owned**, with your notes and playtime intact, unless you also choose to remove the entry.

## How it compares

With an empty library, **wLib 1.3.0 used about 170 MiB of RAM** at idle on Linux. The chart shows the median over four minutes for each app, measured on December 14–15, 2026.

![Idle RAM on Linux in MiB. f69 10, wLib 170, LewdCorner Launcher 174, F95zone Library 201, Atlas 244, XLibrary 276 and F95Checker 286.](docs/readme/idle-memory.svg)

[See the test method, app versions and CPU results](https://github.com/kirin-3/wLib/wiki/Performance-Comparison)

<details>
<summary>Compare features with other game managers</summary>

Based on the December 2026 comparison for wLib 1.2.0. The Atlas comparison dates from November 2026.

| | wLib | XLibrary | Atlas | F95Checker | F95zone Library |
|---|---|---|---|---|---|
| Source | Open, GPLv3+ | Closed | Open, GPLv3 | Open, GPLv3 | Closed |
| Ads | No | Yes | No | No | Yes (sponsored spots) |
| Platforms | Linux, Windows | Windows, Linux, macOS | Windows, Linux | Windows, Linux, macOS | Windows, Linux |
| In-app update downloads | Yes | Yes | Yes | F95 Donor DDL only | No (installs a file you downloaded) |
| Torrents (RPDL) | Yes | Yes | No | Opens in your torrent client | No |
| Proton / umu-launcher | Yes | Yes | Manual | Manual | Yes |
| Sandbox and per-game internet block | Yes | Yes (sandbox Windows only) | No | No | Partial (sandbox Windows only, internet block Linux only) |
| Controller / Steam Deck UI | Yes | Yes | No | No | Yes |
| Add games to Steam | Yes (Linux) | Yes | No | No | Yes |
| Ren'Py and RPG Maker tools | Yes | No | No | No | Yes |
| Save editor, RPG Maker plugin manager | Yes | No | No | No | Save editor only |
| Mods and patches, with undo | Yes | Yes | No | No | Yes |
| GameMode, MangoHud, Winetricks | Yes | No | No | No | Yes |
| Cloud sync | Folder, Dropbox, Google Drive | Google Drive | No | No | Folder only |
| LewdCorner | Yes | Yes | Yes | No | No |
| Steam and itch.io game data | Yes | Yes | Steam library only | No | No |
| Browse the full catalog | Yes | Yes | Yes | No | Yes (sign-in needed) |
| Import from other apps | 8 apps | 4 apps | 2 apps | None | 5 apps (+ CSV) |

The [full comparison](https://github.com/kirin-3/wLib/wiki/Comparison) covers more apps and features wLib lacks, such as machine translation.

</details>

## Browser extension

The extension is optional. Add a game to your library or wishlist straight from an F95Zone or LewdCorner thread, or from a DLsite, VNDB, Ryuugames or Steam page, in Chrome, Firefox, Brave or Edge. You can also import your F95Zone **Watched** and **Bookmarked** lists. The extension uses your browser’s sign-in to read thread links for downloads.

In wLib, go to **Extension → Open Extension Folder**. [Install the extension for your browser](https://github.com/kirin-3/wLib/wiki/Browser-Extension) and approve the connection in wLib. Keep the app running while you use it.

## Help and development

The **What’s new** page shows release notes. You can [update wLib](https://github.com/kirin-3/wLib/wiki/Installing#update-wlib) directly from the app on Windows and with AppImage, DEB and RPM builds on Linux.

- [Troubleshooting](https://github.com/kirin-3/wLib/wiki/Troubleshooting) covers startup crashes, blank windows and games that won’t launch.
- [Report a bug](https://github.com/kirin-3/wLib/issues/new?template=bug_report.yml) with your OS, installation method and steps to reproduce it. You can copy a report from **Settings → Diagnostics**.
- [Check the roadmap](https://github.com/users/kirin-3/projects/2), [explore the code](docs/README.md) or [contribute a change](CONTRIBUTING.md).

<details>
<summary>Build from source on Linux or Windows</summary>

You need Python 3.12, Node.js 22.12 or newer, and Git.

**Linux**

```bash
git clone https://github.com/kirin-3/wLib.git
cd wLib
cd ui && npm ci && npm run build && cd ..
./wlib.sh
```

`wlib.sh` sets up a virtual environment the first time you run it. GTK 3 and PyGObject are optional and add native desktop integration.

**Windows (PowerShell)**

```powershell
git clone https://github.com/kirin-3/wLib.git
Set-Location wLib
uv sync --no-dev   # needs uv: https://docs.astral.sh/uv/
Set-Location ui; npm ci; npm run build; Set-Location ..
.\.venv\Scripts\python.exe main.py
```

Release packages are covered in [Build & Packaging](docs/build.md).

</details>

## License

wLib is licensed under the [GNU General Public License v3.0 or later](LICENSE). The [privacy policy](PRIVACY.md) explains what wLib stores and sends.

The Flatpak bundle includes [7-Zip](https://www.7-zip.org/) for `.7z` and `.rar` extraction, under the [GNU LGPL, BSD 3-clause license and unRAR restriction](https://www.7-zip.org/license.txt). Its license ships at `/app/share/licenses/7zip/License.txt`.

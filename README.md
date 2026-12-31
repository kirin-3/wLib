<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/readme/banner-still.png">
    <img src="docs/readme/banner.gif" width="100%" alt="wLib, an adult game manager and launcher. Free, open source, no ads. For Linux, Windows and Steam Deck.">
  </picture>
</p>

<p align="center">
  <strong>All your adult games in one library.</strong><br>
  wLib launches them, finds updates, downloads new versions and carries your saves over.<br>
  Use it for local games only, or connect F95Zone, LewdCorner and six more sites.
</p>

<p align="center">
  <a href="https://github.com/kirin-3/wLib/releases/latest"><img src="docs/readme/button-windows.svg" height="48" alt="Download for Windows"></a>&nbsp;
  <a href="https://github.com/kirin-3/wLib/releases/latest"><img src="docs/readme/button-linux.svg" height="48" alt="Download for Linux"></a>&nbsp;
  <a href="https://github.com/kirin-3/wLib/wiki/Steam-and-Steam-Deck#steam-deck"><img src="docs/readme/button-steam-deck.svg" height="48" alt="Install on Steam Deck"></a>
</p>

<p align="center">
  <a href="https://github.com/kirin-3/wLib/releases/latest"><img src="https://img.shields.io/github/v/release/kirin-3/wLib?style=flat-square&label=version&labelColor=17101c&color=ff4f93" alt="Latest version"></a>
  <a href="https://github.com/kirin-3/wLib/releases"><img src="https://img.shields.io/github/downloads/kirin-3/wLib/total?style=flat-square&label=downloads&labelColor=17101c&color=ff4f93" alt="Total downloads"></a>
  <a href="https://f95zone.to/threads/288927/reviews/"><img src="https://img.shields.io/badge/F95Zone-5%20%E2%98%85-ff4f93?style=flat-square&labelColor=17101c" alt="Rated 5 stars on F95Zone"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPLv3%2B-ff4f93?style=flat-square&labelColor=17101c" alt="License: GPLv3 or later"></a>
</p>

<p align="center">
  <a href="#installing">Install</a> ·
  <a href="#features">Features</a> ·
  <a href="https://github.com/kirin-3/wLib/wiki/Getting-Started">Getting started</a> ·
  <a href="https://github.com/kirin-3/wLib/wiki">User guide</a> ·
  <a href="https://github.com/users/kirin-3/projects/2">Roadmap</a>&nbsp;·&nbsp;<a href="https://thekirin.net/discord">Discord</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/screenshots/library.png">
    <img src="docs/readme/update-demo.webp" width="100%" alt="A game gets an update in wLib: choose a build, download it, install it and press Play">
  </picture>
</p>

<p align="center">
  No ads. No wLib account. No site account needed to start. Your library stays on your computer unless you turn on <a href="https://github.com/kirin-3/wLib/wiki/Sync-and-Backup">sync</a>.
</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="https://github.com/kirin-3/wLib/wiki/Discover"><img src="docs/readme/tile-discover.webp" width="100%" alt="Game covers with ratings on the Discover page"></a><br>
      <strong>Find your next game</strong><br>
      Browse about 110,000 games from eight sites. A game listed on several sites gets one card.
    </td>
    <td width="50%" valign="top">
      <a href="https://github.com/kirin-3/wLib/wiki/Updates"><img src="docs/readme/tile-updates.webp" width="100%" alt="Three games with a new version on the Updates page"></a><br>
      <strong>Check every game at once</strong><br>
      Run a check when you want or on a schedule, then download the new versions inside wLib.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="https://github.com/kirin-3/wLib/wiki/Launching-Games"><img src="docs/readme/tile-proton.webp" width="100%" alt="A game set to run with GE-Proton in a sandbox"></a><br>
      <strong>Run Windows games on Linux</strong><br>
      Pick Wine or Proton for each game. Put the ones you don’t trust in a sandbox.
    </td>
    <td width="50%" valign="top">
      <a href="https://github.com/kirin-3/wLib/wiki/Steam-and-Steam-Deck"><img src="docs/readme/tile-deck.webp" width="100%" alt="TV mode with a focused game and controller hints"></a><br>
      <strong>Play on Steam Deck or a TV</strong><br>
      TV mode puts the whole app on a controller, from the library to the settings.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="https://github.com/kirin-3/wLib/wiki/Game-Mods"><img src="docs/readme/tile-mods.webp" width="100%" alt="Two mods switched on and one switched off"></a><br>
      <strong>Add mods and undo them</strong><br>
      Switch a mod off and the game’s original files come back.
    </td>
    <td width="50%" valign="top">
      <a href="https://github.com/kirin-3/wLib/wiki/Saves-and-Game-Tools"><img src="docs/readme/tile-saves.webp" width="100%" alt="The save editor with the gold set to 999999"></a><br>
      <strong>Back up and edit saves</strong><br>
      Change gold, items and variables in RPG Maker games. wLib backs up the saves first.
    </td>
  </tr>
</table>

## How it compares

| | wLib | XLibrary | Atlas | F95Checker | F95zone Library |
|---|:---:|:---:|:---:|:---:|:---:|
| Open source | ✅ | ❌ | ✅ | ✅ | ❌ |
| No ads | ✅ | ❌ | ✅ | ✅ | ❌ |
| Proton support | ✅ | ✅ | Manual | Manual | ✅ |
| Mods with undo | ✅ | ✅ | ❌ | ❌ | ✅ |
| RPG Maker save editor and plugin manager | ✅ | ❌ | ❌ | ❌ | Save editor only |
| Cloud sync | Folder, Dropbox, Google Drive | Google Drive | ❌ | ❌ | Folder only |

<details>
<summary>Full feature comparison</summary>

Based on the December 2026 comparison for wLib 2.1.0.

| | wLib | XLibrary | Atlas | F95Checker | F95zone Library |
|---|---|---|---|---|---|
| Source | Open, GPLv3+ | Closed | Open, GPLv3 | Open, GPLv3 | Closed |
| Ads | No | Yes | No | No | Yes (sponsored spots) |
| Platforms | Linux, Windows | Windows, Linux, macOS | Windows, Linux | Windows, Linux, macOS | Windows, Linux |
| In-app update downloads | Yes | Yes | Yes | F95 Donor DDL only | No (installs a file you downloaded) |
| Torrents (RPDL) | Yes | Yes | No | Opens in your torrent client | No |
| Proton / umu-launcher | Yes | Yes | Partial (nightly only, you install both) | Manual | Yes |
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

With an empty library, **wLib 2.1.1 used about 170 MiB of RAM** at idle on Linux. The chart shows the median over four minutes for each app, measured on December 28, 2026.

![Idle RAM on Linux in MiB. wLib 170, LewdCorner Launcher 170, F95zone Library 198, Atlas 237, F95Checker 275 and XLibrary 300.](docs/readme/idle-memory.svg)

[See all tested apps, their versions, CPU results and the test method](https://github.com/kirin-3/wLib/wiki/Performance-Comparison)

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

Open a section for the details, or read the [user guide](https://github.com/kirin-3/wLib/wiki).

wLib is in **English**, **German**, **Simplified Chinese** and **Turkish**. It uses the language of your computer, and you can choose another one in **Settings → Appearance**. Found a wrong translation? [You can correct it](locales/README.md) on the GitHub website.

<details>
<summary><strong>Library: import, collections, filters and notes</strong></summary>

Choose **Import a folder of games** in an empty library. wLib reads each folder to suggest a title, version and engine. If you have the game catalog, wLib also looks for matches offline. Review the suggestions before importing. If your folders are sorted by developer or version, a **Folder pattern** tells wLib how to read them. wLib can also copy the games into your library folder.

For a single game, open **Add game** and type a title, choose a file or paste a link. You can also drop a game file, folder or archive on the window. A title is enough to save a game. Add the files later from the game's details.

Choose which sites to use in **Settings → Sources**. F95Zone, LewdCorner, DLsite, VNDB, Ryuugames, Steam, itch.io and Anime-Sharing are all optional. Turn on **Local only** during setup to stop automatic game requests on this device, including remote covers and update checks.

Already tracking games elsewhere? [Import your library](https://github.com/kirin-3/wLib/wiki/Sync-and-Backup#import-from-another-app) from F95Checker, Atlas, XLibrary, f69, Game-List, Playnite, F95zone Library or LewdCorner Launcher.

- **Smart collections** turn a filter into a tab that updates itself. Try one for installed RPG Maker games you haven’t started, then use **Random** to pick one from that tab.
- **Unplayed update** finds games where the installed version differs from the one you last played. Open the **Journal** to see when you played each version and for how long.
- **Bulk actions** let you tag a whole series, change launch settings or back up saves for several games at once. You can undo most edits with **Ctrl+Z**.
- **[Stats](https://github.com/kirin-3/wLib/wiki/Stats)** shows your playtime, most played games, tags and records for a month, a year or all time. wLib works it out on your computer and sends it to nobody.

**Library views, filters and personal notes**

- Switch between grid, list, compact and banner views. Choose a card size and whether animated covers play on hover, always or never.
- Combine up to four filter groups with **OR**. Include or exclude tags, match any or all of them, and sort by recent activity or a rating weighted by review count.
- Click a tag, developer or engine to find similar games in your library or in Discover.
- Group games by series and put them in play order. Add custom statuses, colored tags, your own screenshots, Markdown notes and PDF or text attachments.
- Choose the **New** or **Classic** look with a light or dark theme, set an accent color, scale the interface from 80% to 150% and adjust text size separately.

[Library guide](https://github.com/kirin-3/wLib/wiki/Using-the-Library) · Screenshots: [grid](docs/screenshots/library.png), [list](docs/screenshots/library-list.png), [compact](docs/screenshots/library-compact.png), [banner](docs/screenshots/library-banner.png), [play journal](docs/screenshots/game-journal.png), [appearance settings](docs/screenshots/settings-appearance.png)

</details>

<details>
<summary><strong>Launching: Wine, Proton, Steam Deck and sandboxing</strong></summary>

Choose a default executable for **Play** and keep alternate launch options for the same game. You can [set up each game](https://github.com/kirin-3/wLib/wiki/Launching-Games) separately, including commands to run before it starts and after it closes.

- **Linux** runs native builds, Windows games through Wine or Proton via umu-launcher, and RPG Maker games through a dedicated Linux runner or EasyRPG Player. Each version of a game can have its own runtime mode.
- **Windows** runs games directly, supports Java games and can use Locale Emulator for Japanese titles.
- **Steam Deck** switches to TV mode in Gaming Mode. Navigate the whole app with a controller and use Steam’s on-screen keyboard. On Linux, [add games to Steam](https://github.com/kirin-3/wLib/wiki/Steam-and-Steam-Deck) and keep your wLib settings and playtime tracking.

**Sandboxing** uses bubblewrap on Linux and Sandboxie-Plus on Windows. If you enable it for a game and the sandbox can’t start, wLib refuses to launch that game. You can also block internet access for one game or for every new game.

**Proton-GE, Winetricks, gamescope and the built-in HTML and Flash player**

On Linux, download Proton-GE, give a game its own Wine prefix and install missing runtimes, fonts or RPG Maker RTPs. You can also set a Japanese locale, launch custom tools and use Cheat Engine with Wine or Proton. Open Winecfg or Winetricks, choose X11 or Wayland, or set up GameMode, MangoHud and gamescope. wLib applies fixes for common RPG Maker and NW.js black screens automatically. For RPG Maker MV and MZ, the Linux runner can load a cheat menu, message skip and other scripts without changing the game files.

On both platforms, the built-in player keeps separate saves for each HTML or Flash game and records playtime. In Twine games made with SugarCube, you can change variables while you play. Flash runs through Ruffle. wLib can use ffmpeg to convert videos that the player can’t play.

[Launch guide](https://github.com/kirin-3/wLib/wiki/Launching-Games) · Screenshots: [launch settings](docs/screenshots/game-launch.png), [TV mode](docs/screenshots/tv-mode.png)

</details>

<details>
<summary><strong>Updates and downloads: file hosts, torrents, archives and game versions</strong></summary>

For games linked to F95Zone, LewdCorner or Ryuugames, check the whole library on demand or on a schedule. Between checks, wLib also finds updates in the game catalog. Read a game’s changelog first if you like, then click the green **Update** tag on a cover to [choose a build](https://github.com/kirin-3/wLib/wiki/Downloads#download-an-update). Skip a release if you’d rather wait for the next one.

- **Downloads** puts file hosts, RPDL torrents and files you’re getting through your browser in one queue. Reorder downloads, cap their speed or pause them while you play or run on battery.
- **Archive installs** work with ZIP, 7z, RAR and tar, including multipart and password-protected builds. Games that are a single file work too. wLib can spot matching files in your Downloads folder and fill in passwords from the thread.
- **[Game versions](https://github.com/kirin-3/wLib/wiki/Game-Versions)** let you keep the old version until you’ve tried the new one, or install a second build next to it. One game can also hold several seasons or episodes. All of them stay under one library card, and wLib backs up your saves before you switch.
- **After an update**, wLib moves your saves across and keeps your mods switched off. It shows which mods replace files the update changed so you can review them before turning them back on. Translations and patches that you copied into the game folder by hand become a mod too.
- **Close the window** while something runs, and wLib can finish the work in the background. It can also stay in the system tray and start when you log in.

**File hosts, RPDL torrents and DLsite purchases**

The [browser extension](#browser-extension) reads thread links and separates full builds from compressed editions, episodes, patches and extras. Download directly from hosts such as MEGA, Pixeldrain and Buzzheavier, or open a mirror in your browser.

**RPDL** torrents appear alongside thread links when the title and version match. Resume after restarting wLib, set a seeding time or ratio, or send the torrent to your own client’s watch folder.

Sign in to **DLsite** on its own page to import your purchases and download them in wLib, including works split into several parts.

[Update guide](https://github.com/kirin-3/wLib/wiki/Updates) · Screenshots: [updates](docs/screenshots/updates.png), [downloads](docs/screenshots/downloads.png)

</details>

<details>
<summary><strong>Saves, mods and engine tools</strong></summary>

Keep a copy of your saves before trying a different ending, or let wLib back them up each time you close a game. When you restore a backup or import saves from another folder, wLib backs up your current saves first, then merges the files.

Add [mods and patches](https://github.com/kirin-3/wLib/wiki/Game-Mods) from folders, archives or thread downloads. Reorder mods that replace the same file, switch them off to restore the original files, or share an **install recipe** with file names and checksums.

| Engine | [Built-in tools](https://github.com/kirin-3/wLib/wiki/Saves-and-Game-Tools) |
| --- | --- |
| Ren’Py | Toggle the developer console or Universal Ren’Py Mod and extract `.rpa` archives. |
| RPG Maker MV and MZ | Edit saves, decrypt assets, and add or manage plugins. MZ also checks dependencies and load order. |
| RPG Maker XP, VX and VX Ace | Extract RGSS archives and edit gold, items, actors, switches and variables. |
| Unity | Manage BepInEx 5 or 6 with a backup. For Windows games, try the experimental Decensor tool. |

Screenshots: [RPG Maker tools](docs/screenshots/game-tools.png)

</details>

<details>
<summary><strong>Sync and backup</strong></summary>

[Export your library](https://github.com/kirin-3/wLib/wiki/Sync-and-Backup) to one JSON file or sync through a shared folder, Dropbox or Google Drive. Both support optional encryption. If you make changes on two computers, wLib asks how to handle them and keeps the last five local copies for recovery.

**Collections, notes, ratings and playtime** follow you between computers. Game files, save backups, mods and per-game launch options stay on each device. You can also choose the folder for save backups, for example one that your own sync tool copies.

Screenshots: [sync settings](docs/screenshots/sync.png)

</details>

<details>
<summary><strong>Discover and wishlist</strong></summary>

[Discover](https://github.com/kirin-3/wLib/wiki/Discover) combines listings from F95Zone, LewdCorner, DLsite, VNDB, Ryuugames, Steam, itch.io and Anime-Sharing. A game listed on several sites gets one card. Search by original title or developer, filter by tags, engine, language and rating, or hide games already in your library. Open a card to preview screenshots.

Sort by **For you** to see games that fit the ones you have, or open **New games** to see what the catalog added since your last visit. Save searches you use often, and hide the games, developers and tags you never want to see.

Waiting for a game to be completed? Put it on your **Wishlist** and wLib can notify you when its developer marks it **Completed**. You can also track abandoned or on-hold threads, choose which site supplies a game’s details and turn off sites you don’t use.

</details>

<details>
<summary><strong>Storage and cleanup</strong></summary>

[Storage](https://github.com/kirin-3/wLib/wiki/Storage) shows how much room each game takes, including save backups, torrent data and Wine prefixes on Linux. Preview cleanup suggestions for old archives, caches and leftover files before confirming anything.

Move games to another drive and wLib updates their paths. You can also move wLib’s own data folder. Uninstalling a game keeps it in your library as **Owned**, with your notes and playtime intact, unless you also choose to remove the entry.

</details>

## Browser extension

The extension is optional. Add a game to your library or wishlist straight from an F95Zone or LewdCorner thread, or from a DLsite, VNDB, Ryuugames or Steam page, in Chrome, Firefox, Brave or Edge. You can also import your F95Zone **Watched** and **Bookmarked** lists. The extension uses your browser’s sign-in to read thread links for downloads. On both forums, links to your games get a small icon and tags show your wLib colors.

In wLib, go to **Extension → Open Extension Folder**. [Install the extension for your browser](https://github.com/kirin-3/wLib/wiki/Browser-Extension) and approve the connection in wLib. Keep the app running while you use it.

## Help and development

The **What’s new** page shows release notes. You can [update wLib](https://github.com/kirin-3/wLib/wiki/Installing#update-wlib) directly from the app on Windows and with AppImage, DEB and RPM builds on Linux.

- [Troubleshooting](https://github.com/kirin-3/wLib/wiki/Troubleshooting) covers startup crashes, blank windows and games that won’t launch.
- [Report a bug](https://github.com/kirin-3/wLib/issues/new?template=bug_report.yml) with your OS, installation method and steps to reproduce it. You can copy a report from **Settings → Diagnostics**.
- [Check the roadmap](https://github.com/users/kirin-3/projects/2), [explore the code](docs/README.md) or [contribute a change](CONTRIBUTING.md).

<details>
<summary>Build from source on Linux or Windows</summary>

You need Python 3.12 or newer, Node.js 22.12 or newer, and Git.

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

The game catalog server is only for wLib. Do not use it in other apps or scripts without asking first: see the [catalog terms](CATALOG_TERMS.md).

The Flatpak bundle includes [7-Zip](https://www.7-zip.org/) for `.7z` and `.rar` extraction, under the [GNU LGPL, BSD 3-clause license and unRAR restriction](https://www.7-zip.org/license.txt). Its license ships at `/app/share/licenses/7zip/License.txt`.

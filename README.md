<p align="center">
  <img src="icon.svg" alt="wLib Logo" width="120" />
</p>

<h1 align="center">wLib</h1>

<p align="center">
  <b>An open-source game manager for F95Zone, built for Linux and Windows</b>
</p>

<p align="center">
  <a href="https://github.com/kirin-3/wLib/releases"><img src="https://img.shields.io/github/downloads/kirin-3/wLib/total.svg" alt="Downloads" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPLv3%2B-blue.svg" alt="License: GPLv3 or later" /></a>
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-lightgrey.svg" alt="Platform: Linux and Windows" />
  <img src="https://img.shields.io/badge/python-3.12+-yellow.svg" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/vue-3-brightgreen.svg" alt="Vue 3" />
  <a href="https://github.com/users/kirin-3/projects/2"><img src="https://img.shields.io/badge/roadmap-view-0969DA.svg?logo=github&amp;logoColor=white" alt="View the wLib roadmap" /></a>
  <a href="https://thekirin.net/discord"><img src="https://img.shields.io/badge/discord-join-5865F2.svg?logo=discord&logoColor=white" alt="Join our Discord" /></a>
</p>

<p align="center">
  <a href="#installing">Install</a> ·
  <a href="#features">Features</a> ·
  <a href="https://github.com/users/kirin-3/projects/2">Roadmap</a> ·
  <a href="#how-it-compares">Comparison</a> ·
  <a href="#browser-extension">Browser extension</a> ·
  <a href="https://github.com/kirin-3/wLib/wiki">User guide</a> ·
  <a href="docs/README.md">Developer docs</a>
</p>

---

wLib keeps your F95Zone games in one place. It tells you when a game has an update, downloads and installs it, keeps your saves, and launches the game, natively, through Wine or Proton, or straight from Steam.

wLib began as an open-source, Linux-first alternative to XLibrary, back when XLibrary only ran on Windows. XLibrary has since added Linux builds, and wLib still puts Linux first. It runs on Windows too, has no ads or accounts, and the app, interface and extension are all open source.

**Highlights**

- **Find new games.** **Discover** lets you browse the whole game catalog (F95Zone, LewdCorner, DLsite, VNDB, Ryuugames, Steam, itch.io and Anime-Sharing), with one card per game, and add or download a game from there.
- **Updates in one click.** Check the whole library against F95Zone, LewdCorner and the other sites, download the new build through the browser extension, as an RPDL torrent or from your DLsite account, and install it over the old one. Your saves move across, and your mods stay.
- **Made for Linux.** Wine, Proton through umu-launcher, an RPG Maker runner, GameMode, MangoHud, gamescope, Winetricks and per-game sandboxing are built in.
- **Steam Deck ready.** Controller navigation, a TV mode that turns on in Gaming Mode, and games added to Steam as shortcuts.
- **Light.** About 170 MiB of RAM when idle on Linux, less than Atlas (about 244 MiB) and XLibrary (about 276 MiB), with almost no CPU use ([details](https://github.com/kirin-3/wLib/wiki/Performance-Comparison)).
- **Your data stays yours.** Back up to a single JSON file, sync through a folder, Dropbox or Google Drive with optional encryption, and import from F95Checker, Atlas, XLibrary, f69, Game-List, Playnite, F95zone Library or LewdCorner Launcher.

## Features

### Library

- Grid, list, compact and banner views, with five card sizes (Smallest to Largest) in the **View** menu.
- Cover art (animated covers play always, on hover or never, and pause while a game runs), tags with colors, ratings, play status (including your own statuses), Markdown notes and PDF, TXT or MD attachments.
- Collections as tabs, and smart collections: saved filters that show as live tabs with their own sort. Every filter is a pill: click to include a value, and use the **-** button, Alt+click or the - key to exclude it. Active filters show as removable chips. Combine up to four filter groups with **OR**, and match tags and sites with **All of** or **Any of**.
- A **Weighted rating** sort and filter (3.5+, 4.0+, 4.5+) that count the number of F95 reviews, so a game with a few high votes does not rank above a game with hundreds. A **Recent activity** sort shows the games you added, played or installed last, or that got a new version.
- Cards and the list show an **Update** tag with the new version; click it to download the update. In a small window, the filters open as a drawer and one **View** menu holds layout, sort, order and card size.
- LewdCorner threads next to F95 threads: wLib fills in the other site's thread for games on both sites, reads LC covers and screenshots, and detects LC Plus. **Find LewdCorner threads** in Settings looks for LC threads of your F95 games.
- Select several games at once to change status, collections, favorites, tags, engine, launch mode, sandbox or Wine/Proton prefix, back up saves, refresh F95 covers, ratings and tags, check for updates, uninstall, move or remove them. Most actions can be undone for a few seconds, also with Ctrl+Z.
- A wishlist that tells you when a game is marked Completed, and downloads a wishlisted game straight from its F95 thread.
- On Hold and Abandoned thread states from F95 and LewdCorner, with a **Thread state** filter and an alert when a game is abandoned. The **Archived** play status keeps a game out of automatic update checks.
- **Series**: put the games of one series together in order, and filter or sort by series. **Random** picks an installed game from the current view.
- Playtime tracking and a per-version **Journal**. **Unplayed update** and **New since finished** collections show what's new.
- Thread screenshots in the detail window, served from the shared game catalog.
- View and edit thread details such as the overview, original title, aliases, languages and developer links. Search aliases and filter by developer or language.
- Import a whole folder of installed games at once. wLib guesses the title, version and engine, and you can fix them afterwards. With the game catalog on, it also links each folder to its F95 or LewdCorner thread, offline, and **Find links** does the same for games already in your library.
- When wLib cannot read an F95 thread and the browser extension is not connected, it fills the empty developer, cover, engine, tags and rating from the game catalog. DLsite games use English titles, circles and tags when DLsite has them.
- The **Sources** section of a game lists every site that has it (F95Zone, LewdCorner, DLsite, VNDB, Ryuugames, Steam, itch.io). Pick the site that gives the game's data, or ignore a site. Tags come from all sites, and your own edits always stay. Turn off a site you don't use in **Settings > Sources > Sites**, and wLib uses no data, update checks or downloads from it.
- Every field in the game window saves on its own. **Update** sits next to **Play**.
- More than one executable per game, with one as the default for Play.
- Uninstall a game (it can stay in the library as Wishlist, with an optional save backup first) or move its folder to another drive. Moves run in the background and update every path for you.

### Discover

- Browse every game in the shared game catalog, not only your library. A game that is on more than one site shows as one card.
- Search titles, original titles and developers. Filter by site, status, F95 rating, engine and tags (all or any of them), and sort by latest update, highest rated, latest release or title.
- The game preview shows screenshots and the sites that list the game, with **Wishlist**, **Download** and **Open in library** buttons. Discover adds games from catalog data only, with no F95 request.
- Steam's adult games, itch.io's NSFW list and Anime-Sharing release threads of DLsite and FANZA games are in Discover too.
- Right-click a card to preview, wishlist or open the game, or to open or copy its thread link. **Download update** shows the old and new version.

### Updates and downloads

- Check every game against F95Zone and LewdCorner at once, or on a schedule. For a game on both sites, the newest post wins. Ryuugames versions and VNDB and Steam details are read live from the sites.
- **Download update** reads the F95 or LewdCorner thread's links through the extension, sorts its builds into full, compressed, editions, episodes and additional files such as mods and patches, picks a suitable build, and downloads it from MEGA, Pixeldrain, Gofile, Buzzheavier, Mediafire and other hosts. F95 links open in a browser window where you press **Continue** once. Sign in to your own Pixeldrain or MEGA account to use it for downloads.
- **DLsite account:** sign in on DLsite's own page in a wLib window, import your purchases as wishlisted games, and download the works you bought, also when they come in several parts.
- **RPDL torrents** show up next to the thread's links, matched to the game's title and version. Downloads resume after a restart, and you choose whether to keep seeding, up to a ratio or time limit. You can also save the `.torrent`, copy the magnet link, or send it to your own torrent client's watch folder.
- **Downloads page** lists every download in one queue: reorder it, start one now, pause and resume, and see why one failed with the next step to take. Set how many run at once and a speed limit for file hosts and torrents together, and let downloads wait while you play or run on battery.
- Install a new game or an update from a `.zip`, `.7z` or `.rar`, including multi-part archives, or from a tar archive (`.tar`, `.tar.gz`/`.tgz`, `.tar.bz2`/`.tbz2`/`.tbz`, `.tar.xz`/`.txz`), the format of many Ren'Py Linux builds. Password-protected archives work too: wLib reads the password from the thread's first post, shows it with a **Copy** button, and fills it in for the install. wLib moves your saves over and removes the old version, and it also spots matching archives in your Downloads folder. Installs use every CPU core and are fast on NFS and SMB network drives too.
- Choose the drive for in-app downloads. A wishlisted game that you download in your browser is picked up from your Downloads folder, ready to install.
- Skip a version you don't want, and undo the skip any time.
- The **Updates** page lists the games that could not be checked, with a **Re-check** button, and shows when the last check ran.
- Desktop notifications for new releases and completed wishlist games (Linux).

### Saves, mods and tools

- Save backups with restore and merge after an update. Backups stay on your computer and are never synced.
- **Ren'Py:** developer console switch, `.rpa` extraction and the URM toggle.
- **RPG Maker MV/MZ:** decrypt encrypted assets and switch the game to load them, edit saves (gold, items, actors, switches, variables, or the raw data) with a backup before each write, and switch plugins on or off with a backup and one-click restore. The plugin list warns about missing files, duplicates and, for MZ only, declared dependencies and load order. Game updates do not keep plugin changes.
- **RPG Maker XP/VX/VX Ace:** extract `.rgssad`, `.rgss2a` and `.rgss3a` archives to a folder or into the game folder, switch the game to load the extracted files, and edit saves (gold, items, actors, switches, variables, or the raw data) with a backup before each write.
- **Unity:** install, update or remove BepInEx 5 or 6, with a backup. A best-effort **Decensor** card scans the game, suggests a decensor pack and tries its options one at a time.
- **Mods:** add mods from an archive or a folder, turn them on and off at any time, and keep them across game updates. **Get mod from thread** downloads a thread's extras and patches. **Install recipes** list a setup's mod files with checksums, so you can share it and apply it in one step.

### Storage

- See how much space your games and wLib's files use on disk: per category, and per game with its parts (game files, save backups, Wine prefix, sandbox and torrent data). The scan runs only when you start it, in the background, and stops when a game starts.
- Free space with seven cleanup actions, each marked **Safe**, **Review** or **Risky**: finished download archives, temporary install files, data of removed games, old save backups, unused Proton builds, the cover cache and the BepInEx download cache. Each one shows a preview, and nothing is deleted before you confirm.

### Launching

- Detects Ren'Py, Unity, Unreal, Godot, RPG Maker (XP to MZ), Wolf RPG and native Linux games.
- On Linux you can pick native, Wine, Proton (through umu-launcher, with a Proton-GE download), an RPG Maker Linux runner or your own command for each game. When the RPGMaker Linux runner is installed, Auto Detect uses it for RPG Maker XP, VX, VX Ace, MV and MZ games. **Settings > Wine / Proton** installs the runner and mkxp-z with one click. You also get:
  - automatic fixes for common black screens in RPG Maker and NW.js games
  - a Japanese locale option, and a choice of X11 or Wayland for each game
  - Winecfg, Winetricks and one-click runtime installs (DirectX, VC++, fonts, RPG Maker RTPs)
  - GameMode, MangoHud and gamescope, globally or per game
  - Cheat Engine (Lunar Engine) for Wine and Proton games
  - your own tools in **Settings > Custom tools**, opened from a running game's menu
- RPG Maker 2000 and 2003 games play with EasyRPG Player, without Wine. wLib installs it with one click.
- Run your own commands before a game starts and after it closes, per game or for all games.
- Add wLib and your installed games to Steam as non-Steam shortcuts (Linux). Games started from Steam still go through wLib's launcher and record playtime.
- **Run in sandbox** uses bubblewrap on Linux and Sandboxie-Plus on Windows. If the tool is missing, the game doesn't launch, so it never runs unsandboxed by accident.
- **No internet** cuts a single game off from the network on both Linux and Windows.
- HTML and Flash games play in a built-in player with playtime, Stop, sandbox and No internet. Each game keeps its own saves. Flash runs through Ruffle. wLib warns you about videos the player can't play (H.264, H.265, AAC) and can convert them with ffmpeg. F12 opens DevTools. You can still open a game in your browser instead.
- On Windows, `.exe`, `.bat` and `.cmd` files run directly, `.jar` games run through Java, and the Japanese locale option uses Locale Emulator.

### Controller and Steam Deck

- Navigate the whole app with a gamepad, including dialogs, menus and Settings, with on-screen button hints.
- TV mode makes the interface bigger and collapses the sidebar. It turns on by itself in Steam Gaming Mode, where text fields open Steam's on-screen keyboard.

### Sync and backup

- Back up everything to one JSON file, optionally protected with a passphrase, and restore it on another machine, including between Linux and Windows.
- Sync between computers through a shared folder (Syncthing, MEGA and so on), Dropbox or Google Drive, with optional encryption. wLib keeps the last five synced copies so you can go back, and asks you when both computers changed. File paths and launch settings stay on each computer. The [privacy policy](PRIVACY.md) explains exactly what is synced.
- Import your library from F95Checker, Atlas, XLibrary, f69, Game-List, Playnite, F95zone Library or LewdCorner Launcher, and your F95 **Watched** and **Bookmarked** games through the extension.

### Interface

A short first-time setup helps you turn on the catalog, choose your sites, import from another app and pair the browser extension. wLib updates itself from the app (AppImage, Windows, deb and rpm), and the **What's new** page shows the notes of each release. Light and dark themes, an accent color, text size, interface scale from 80% to 150%, and an animations toggle. Settings are grouped by task, save as you change them and have a search box. The **Diagnostics** page copies a report for bug reports.

## How it compares

A short version of the [comparison on the wiki](https://github.com/kirin-3/wLib/wiki/Comparison), checked on 2026-12-12 for wLib 1.2.0, XLibrary, F95Checker and F95zone Library, and on 2026-11-23 for Atlas. The wiki also has one page for each app: [wLib vs XLibrary](https://github.com/kirin-3/wLib/wiki/wLib-vs-XLibrary), [wLib vs Atlas](https://github.com/kirin-3/wLib/wiki/wLib-vs-Atlas), [wLib vs f69](https://github.com/kirin-3/wLib/wiki/wLib-vs-f69), [wLib vs F95Checker](https://github.com/kirin-3/wLib/wiki/wLib-vs-F95Checker), [wLib vs F95zone Library](https://github.com/kirin-3/wLib/wiki/wLib-vs-F95zone-Library) and [wLib vs LewdCorner Launcher](https://github.com/kirin-3/wLib/wiki/wLib-vs-LewdCorner-Launcher).

| | wLib | XLibrary | Atlas | F95Checker | F95zone Library |
|---|---|---|---|---|---|
| Source | Open, GPLv3+ | Closed | Open, GPLv3 | Open, GPLv3 | Closed |
| Ads | No | Yes | No | No | Yes (sponsored spots) |
| RAM when idle (Linux)\* | ~170 MiB | ~276 MiB | ~244 MiB | ~286 MiB | ~201 MiB |
| Platforms | Linux, Windows | Windows, Linux, macOS | Windows, Linux | Windows, Linux, macOS | Windows, Linux |
| In-app update downloads | Yes | Yes | Yes | F95 Donor DDL only | No (installs a file you downloaded) |
| Torrents (RPDL) | Yes | Yes | No | Opens in your torrent client | No |
| Proton / umu-launcher | Yes | Yes | Manual | Manual | Yes |
| Sandbox and per-game internet block | Yes | Yes (sandbox Windows only) | No | No | Partial (sandbox Windows only, internet block Linux only) |
| Controller / Steam Deck UI | Yes | Yes | No | No | Yes |
| Add games to Steam | Yes (Linux) | Yes | No | No | No |
| Ren'Py and RPG Maker tools | Yes | No | No | No | Yes |
| Save editor, RPG Maker plugin manager | Yes | No | No | No | Save editor only |
| Mods and patches, with undo | Yes | Yes | No | No | No |
| GameMode, MangoHud, Winetricks | Yes | No | No | No | Yes |
| Cloud sync | Folder, Dropbox, Google Drive | Google Drive | No | No | No |
| LewdCorner | Yes | Yes | Yes | No | No |
| Steam and itch.io game data | Yes | Yes | Steam library only | No | No |
| Browse the full catalog | Yes | Yes | Yes | No | Yes (sign-in needed) |
| Import from other apps | 8 apps | 4 apps | 2 apps | None | 3 apps (+ CSV) |

\* Tested on 2026-12-14 and 2026-12-15 on Linux (KDE Plasma 6.8, Wayland) with empty libraries, using XLibrary 3.21.2, Atlas 0.9.15, F95Checker 11.2.1, F95zone Library 1.9.17, and wLib 1.3.0. The number is the median memory that the app and all its processes made for themselves over 4 minutes. The [performance comparison on the wiki](https://github.com/kirin-3/wLib/wiki/Performance-Comparison) has more apps, PSS and CPU numbers, and the full test method.

Other apps have things wLib doesn't yet, such as machine translation, keeping older versions of a game and signing in to F95Zone in the app. The [comparison pages](https://github.com/kirin-3/wLib/wiki/Comparison) list them.

## Screenshots

<table>
  <tr>
    <td align="center"><b>Library</b></td>
    <td align="center"><b>Game details</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/library.png" alt="Library" /></td>
    <td><img src="docs/screenshots/game-overview.png" alt="Game details" /></td>
  </tr>
  <tr>
    <td align="center"><b>Updates</b></td>
    <td align="center"><b>Downloads</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/updates.png" alt="Updates" /></td>
    <td><img src="docs/screenshots/downloads.png" alt="Downloads queue" /></td>
  </tr>
  <tr>
    <td align="center"><b>Launch options</b></td>
    <td align="center"><b>TV mode on Steam Deck</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/game-launch.png" alt="Launch options" /></td>
    <td><img src="docs/screenshots/tv-mode.png" alt="TV mode on Steam Deck" /></td>
  </tr>
</table>

<details>
<summary>More screenshots</summary>

<table>
  <tr>
    <td align="center"><b>List view</b></td>
    <td align="center"><b>Compact view</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/library-list.png" alt="List view" /></td>
    <td><img src="docs/screenshots/library-compact.png" alt="Compact view" /></td>
  </tr>
  <tr>
    <td align="center"><b>Banner view</b></td>
    <td align="center"><b>Selecting several games</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/library-banner.png" alt="Banner view" /></td>
    <td><img src="docs/screenshots/library-bulk.png" alt="Selecting several games" /></td>
  </tr>
  <tr>
    <td align="center"><b>Play journal</b></td>
    <td align="center"><b>RPG Maker tools</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/game-journal.png" alt="Play journal" /></td>
    <td><img src="docs/screenshots/game-tools.png" alt="RPG Maker tools" /></td>
  </tr>
  <tr>
    <td align="center"><b>Game info</b></td>
    <td align="center"><b>Browser extension</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/game-info.png" alt="Game info" /></td>
    <td><img src="docs/screenshots/extension.png" alt="Browser extension" /></td>
  </tr>
  <tr>
    <td align="center"><b>Sync</b></td>
    <td align="center"><b>Backup and restore</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/sync.png" alt="Sync" /></td>
    <td><img src="docs/screenshots/import-export.png" alt="Backup and restore" /></td>
  </tr>
  <tr>
    <td align="center"><b>Import from another app</b></td>
    <td align="center"><b>Settings</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/import-other-apps.png" alt="Import from another app" /></td>
    <td><img src="docs/screenshots/settings-general.png" alt="Settings" /></td>
  </tr>
  <tr>
    <td align="center"><b>Appearance</b></td>
    <td align="center"><b>Running games: Wine and Proton</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/settings-appearance.png" alt="Appearance" /></td>
    <td><img src="docs/screenshots/settings-wine.png" alt="Running games: Wine and Proton" /></td>
  </tr>
  <tr>
    <td align="center"><b>Steam and advanced</b></td>
    <td align="center"><b>Library folders and collections</b></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/settings-steam.png" alt="Steam and advanced" /></td>
    <td><img src="docs/screenshots/settings-library.png" alt="Library folders and collections" /></td>
  </tr>
</table>

</details>

## Installing

Download wLib from the [Releases](https://github.com/kirin-3/wLib/releases) page. The [user guide](https://github.com/kirin-3/wLib/wiki) on the wiki explains each step, with screenshots.

| System | Download |
|---|---|
| Windows | `.msi` installer or portable `.zip` |
| Any Linux distro | AppImage, `.tar.gz` or Flatpak |
| Debian, Ubuntu, Mint | `.deb` |
| Fedora, openSUSE | `.rpm` |
| Arch | AUR package `wlib-bin` |
| NixOS and Nix | the repository's flake |

Your library is stored in `~/.local/share/wLib` on Linux and `%LOCALAPPDATA%\wLib` on Windows. Every Linux format uses the same folder, so you can switch formats without losing games.

### Windows

- **Installer** (`wLib-<version>-windows-x64.msi`) installs for your user account and adds a Start Menu shortcut. Later versions install over it.
- **Portable** (`wLib-<version>-windows-x64-portable.zip`): extract it anywhere and run `wLib.exe`.

You don't need Python, Wine or anything else. The builds aren't signed yet, so the first time Windows shows "Windows protected your PC". Click **More info**, then **Run anyway**. The downloads come with SHA-256 checksums.

### Linux

```bash
# AppImage (needs libfuse2 on Ubuntu 22.04 and newer)
chmod +x wLib-*.AppImage && ./wLib-*.AppImage

# Debian, Ubuntu, Mint
sudo apt install ./wLib-*-linux-x86_64.deb

# Fedora
sudo dnf install ./wLib-*-linux-x86_64.rpm

# openSUSE (the package is not signed yet)
sudo zypper install --allow-unsigned-rpm ./wLib-*-linux-x86_64.rpm

# Arch
paru -S wlib-bin

# Plain archive
tar xzf wLib-*-linux-x86_64.tar.gz && ./wLib-*/wlib
```

<details>
<summary><b>Flatpak</b> (immutable distros, Steam Deck desktop mode)</summary>

```bash
flatpak install --user wLib-<version>-x86_64.flatpak
flatpak run io.github.kirin_3.wLib
```

Games and runners still run on the host, so install Wine/Proton and winetricks on the host. The bundle includes 7-Zip, so you don't need an extractor on the host for `.7z` and `.rar` installs.

</details>

<details>
<summary><b>NixOS and Nix</b></summary>

```bash
nix run github:kirin-3/wLib
```

To install it, add the flake as an input and put `inputs.wlib.packages.x86_64-linux.default` in `environment.systemPackages` or `home.packages`, or apply `inputs.wlib.overlays.default` and use `pkgs.wlib`. The package brings Wine, winetricks, 7-Zip, bsdtar and bubblewrap. A Wine or winetricks you install yourself takes precedence, and `wlib.override { withWine = false; }` leaves them out. Proton-GE, native Linux games and the RPG Maker runner are built for regular distros, so on NixOS they need `programs.nix-ld.enable = true;` (or `steam-run`). The Nix build has no signed Firefox add-on, so install `wlib-firefox-<version>.xpi` from the [releases page](https://github.com/kirin-3/wLib/releases).

</details>

### Optional extras

| You want to | Install |
|---|---|
| Play Windows games on Linux | Wine, or Proton (wLib can download Proton-GE) |
| Use the runtime installers on Linux | Winetricks |
| Play `.jar` games | Java |
| Install from `.7z` or `.rar` | 7-Zip on Windows; `7z`, `bsdtar` or `unrar` on Linux (included in Flatpak and Nix). Password-protected `.7z` needs `7z`; password-protected `.rar` needs `7z` or `unrar` |
| Install from `.zip` or a tar archive (`.tar`, `.tar.gz`, `.tar.bz2`, `.tar.xz`) | Nothing: wLib extracts these itself |
| Run games in a sandbox | bubblewrap on Linux, Sandboxie-Plus on Windows (wLib can install either from **Settings > Sandbox**) |
| Use GameMode, MangoHud or gamescope | `gamemode`, `mangohud`, `gamescope` |
| Convert HTML game videos for the built-in player | `ffmpeg` |

## Browser extension

The Chrome and Firefox extension adds **Add to wLib**, **Wishlist** and **Open in wLib** buttons to F95Zone threads, and to LewdCorner, DLsite, VNDB, Ryuugames and Steam pages once you turn those sites on in its options. It also handles in-app downloads, and it retries requests with your browser's sign-in when F95Zone challenges wLib.

It only talks to wLib on your own computer (port `8183`), so wLib has to be running. The first time it connects, wLib asks you to allow it, and you can remove it later on the Extension page. It updates itself, so you only install it once. Click **Open Extension Folder** in wLib to find the files.

**Chrome, Brave, Edge and other Chromium browsers:** open `chrome://extensions/`, turn on **Developer mode**, click **Load unpacked** and pick the `chrome` folder.

**Firefox:** open **Add-ons and themes**, click the gear icon, choose **Install Add-on From File...** and pick `firefox/wLib.xpi`. Use the `.xpi`, not the `extension/` folder from this repository.

If you installed the extension before wLib 0.3.9, restart Chrome once, or install the Firefox `.xpi` one more time, to get automatic updates. If the extension says wLib is out of date, update the app.

## Troubleshooting

More problems and fixes are on the wiki's [Troubleshooting](https://github.com/kirin-3/wLib/wiki/Troubleshooting) page.

**The window is blank or crashes on startup.** After a GPU crash or a GPU error, wLib uses software rendering from the next start, on Linux and Windows. To try the GPU again, choose **Automatic** in **Settings > Advanced > Graphics rendering**. Details are in `renderer-diagnostics.log` in the data folder.

**A Windows game shows a black screen on Linux.** Try Proton instead of Wine, and install the game's runtimes with the one-click installers.

**Logs for a bug report.** Open **Diagnostics** from the Settings footer to copy a report or open the log folder (`logs/wlib.log` in the data folder). **Enable Debug Logging** in Settings saves a game's launch output next to its executable.

## Reporting bugs

[Open an issue](https://github.com/kirin-3/wLib/issues/new?template=bug_report.yml) with:

- what you did, what you expected, and what happened
- your OS: the Windows version, or your Linux distro and X11 or Wayland
- how you installed wLib
- your Wine or Proton version, if the game uses one
- logs, if you have them

## Building from source

You need Python 3.12, Node.js 22.12 or newer, and Git.

**Linux:**

```bash
git clone https://github.com/kirin-3/wLib.git
cd wLib
cd ui && npm ci && npm run build && cd ..
./wlib.sh
```

`wlib.sh` sets up a virtual environment the first time you run it. GTK 3 and PyGObject are optional and add native desktop integration.

**Windows (PowerShell):**

```powershell
git clone https://github.com/kirin-3/wLib.git
Set-Location wLib
uv sync --no-dev   # needs uv: https://docs.astral.sh/uv/
Set-Location ui; npm ci; npm run build; Set-Location ..
.\.venv\Scripts\python.exe main.py
```

Release packages are covered in [Build & Packaging](docs/build.md).

## Contributing

Help is welcome, from an RPG Maker quirk you tracked down to a cleanup in the interface code. Read the [contributing guide](CONTRIBUTING.md) before opening a pull request.

For live reload, run `DEV_MODE=1 python main.py` from the repository root after `npm ci` in `ui/` (on PowerShell, set `$env:DEV_MODE = "1"` first). wLib starts the Vite dev server and loads the interface from it. `npm run dev` in `ui/` also works on its own in a normal browser, with fake data. `python scripts/smoke_backend.py` checks the backend without opening a window.

The [developer documentation](docs/README.md) explains how the code fits together.

## License

wLib is licensed under the [GNU General Public License v3.0 or later](LICENSE). The [privacy policy](PRIVACY.md) explains what wLib stores and sends.

The Flatpak bundle includes [7-Zip](https://www.7-zip.org/) for `.7z` and `.rar` extraction, under the [GNU LGPL, BSD 3-clause license and unRAR restriction](https://www.7-zip.org/license.txt). Its license ships at `/app/share/licenses/7zip/License.txt`.

# wLib Privacy Policy

wLib is a desktop app that runs on your computer. The wLib project does not collect, receive, or store any of your data. The app has no wLib account, no ads and no usage tracking.

- Your library stays on your computer, unless you turn on sync.
- wLib contacts game sites to find updates, covers and downloads. Like any website you visit, they see your IP address.
- You can turn off each site, or stop all automatic game requests with **Local only**.

## What stays on your computer

wLib keeps your library, settings, play history, covers, save backups and logs in its data folder: `~/.local/share/wLib` on Linux, `%LOCALAPPDATA%\wLib` on Windows. Mods and lists of installed files are in the game folders. wLib uploads none of these files. If you turn on [Library sync](#library-sync), it sends only the details listed there.

- **Your own folders.** You can choose other folders for the data, save backups and downloads. If another program syncs or shares such a folder, that program's rules apply. Save backup folders show your computer's name and game titles.
- **Backup files.** A backup that you export can hold your library, notes, play history, settings, folder paths and launch commands. It never holds your sign-ins.
- **Stats** are worked out on your computer and sent to nobody.
- **Notifications** can show game titles, also on the Windows lock screen. You can turn them off.

## Sign-ins

All of these are optional. wLib keeps them as plain text in its local database, and they are never part of backups, sync or diagnostics.

| Account | What wLib keeps |
| --- | --- |
| DLsite | Session cookies and the list of works you bought. You sign in on DLsite's own page, so wLib never sees your password. |
| MEGA | The session and your email address, not your password. |
| Pixeldrain | Your API key and username. |
| RPDL | Your username, password and session token. |
| Dropbox, Google Drive | A sync token. |

Each sign-in is sent only to its own service. Signing out deletes it from your computer.

Other users of your computer normally cannot read this database. If you move the data folder to a drive that cannot limit files to one user, such as exFAT, they may be able to. wLib tells you before it moves.

**F95Zone and LewdCorner:** wLib has no sign-in for these. When a page needs one, the wLib browser extension loads the page in your browser, where you are signed in, and passes it to wLib. wLib never gets your password or cookies. The extension works only on F95Zone and the sites you turn on, and sends what it reads only to wLib on your own computer.

## Who wLib contacts

Everyone in this table sees your IP address. Nobody in it gets your library, but a site can tell which of its games wLib asks about.

| Who | When | What they get | How to stop it |
| --- | --- | --- | --- |
| wLib's game catalog, hosted by Cloudflare ([privacy](https://www.cloudflare.com/privacypolicy/)) | At start, then at most every 6 hours | wLib's version, and which catalog version you have | Settings → Sources → Game catalog |
| F95Zone, LewdCorner | Update checks, game details, changelogs, covers, download links | Thread numbers or addresses | Settings → Sources → Sites |
| VNDB ([privacy](https://vndb.org/d17)), Steam ([privacy](https://store.steampowered.com/privacy_agreement/)), Ryuugames | Update checks for games linked to them | Game or post numbers | Settings → Sources → Sites |
| DLsite | When you read or download your purchases | Your DLsite session and work numbers | Sign out |
| Sites that host covers and screenshots, also ones you add yourself | When wLib shows or saves a picture | The picture's address | Turn off the site. Pictures on independent image hosts can still load. |
| Pixeldrain, MEGA, Buzzheavier | When you download from them | The file's address, and your sign-in if you added one | Use another download |
| RPDL (torrent site) | When you open the download window of a game, also without an RPDL account | The game's title, sometimes its developer | **Local only** |
| RPDL torrents | When you download or seed one | Your RPDL sign-in. **Other people in the torrent can see your IP address.** | Use another download, or stop seeding |
| GitHub | At start and once a day, to look for a new wLib version | Nothing about you or your library | No switch |
| GitHub and the makers of tools such as Proton, NW.js or EasyRPG Player | When you install a tool, open the tools of a Unity game or the list of NW.js versions, or update wLib | Nothing about you or your library | Do not use these |

wLib's own server only builds the public game catalog. The app never contacts it.

**Local only** (Settings → Sources → Network) stops automatic requests to game sites and the catalog, and pauses automatic downloads and seeding. When you ask for something online, wLib asks you first. Update checks for wLib itself and library sync go on.

**On a new install,** wLib contacts no game site or catalog until you leave the setup step where you choose your sites, or finish or skip setup.

Links you open in your browser, and games you launch, use the network on their own.

## Library sync

Sync is off until you turn it on. wLib then writes one file, `wlib-library.json`, to the place you choose:

- **A folder:** wLib also keeps a copy of the previous version there. The program that syncs the folder, such as Syncthing, handles the files under its own privacy policy.
- **Dropbox:** wLib asks for access only to its own app folder, `/Apps/wLib`. It cannot see any other files in your Dropbox. Data goes directly to Dropbox, under [Dropbox's privacy policy](https://www.dropbox.com/privacy).
- **Google Drive:** wLib asks for one Google permission, access to its own hidden app data folder in your Drive (the `drive.appdata` scope), and reads and writes only that file there, and your own covers if you turn them on. wLib cannot see or change any other file in your Drive, and these files do not appear in My Drive. Data goes directly between your computer and Google, under [Google's privacy policy](https://policies.google.com/privacy). wLib's use of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements. wLib uses that access only to sync your library, does not transfer it to anyone, and does not use it for advertising.

**In the file:**

- your games with their details, site links, screenshot links and personal bookmarks (full addresses, so do not save private links there)
- your play status, ratings, notes, collections, playtime and play sessions, also of games you removed
- your Discover choices: hidden games, developers and tags, saved searches, your taste, and which new games you marked as seen
- general settings, and your computer's name

**Not in the file:** file paths, launch commands, sign-ins, passwords, save backups, cover files and PDFs.

**Your own covers.** If you turn on **Sync your own covers**, wLib also puts the covers you picked from your own files there. Without a passphrase, anyone who can open that place can see them. wLib deletes a replaced cover there after 30 days.

**Encryption.** You can protect the file and your covers with a passphrase. wLib then encrypts them before they leave your computer. wLib cannot recover a forgotten passphrase.

**Credentials.** The Dropbox or Google token and the encryption key are stored only in wLib's local database on your computer. A token is sent only to Dropbox or Google. Signing in to Google also shows wLib your Google account email address, which it displays in the sync settings and does not send anywhere.

**Disconnecting.** Use **Disconnect** in wLib's sync settings, or remove wLib in your Dropbox or Google account. Disconnecting in wLib deletes the token from your computer and asks Dropbox or Google to revoke it. The sync file and your covers (the `wlib-covers` folder) stay until you delete them. In Google Drive, delete wLib's hidden app data.

## Delete your data

- **A removed game:** wLib keeps its play history, in case you add the game again. **Forget** on the Stats page deletes it, also on your synced computers at their next sync. Older backups and sync copies still hold it until you delete them.
- **Everything:** turn off **Start wLib when I log in**, then delete wLib's data folder, its cache (`~/.cache/wlib-bin` on Linux), and the folders you chose for save backups and downloads.

## Logs and bug reports

wLib writes its logs only on your computer. The **Diagnostics** page can make a report for you to copy into a bug report. It holds versions, folder paths, the status of each site and the number of games, and it hides your login name in paths. Nothing is sent automatically.

## Contact

Questions or concerns: open an issue at https://github.com/kirin-3/wLib/issues.

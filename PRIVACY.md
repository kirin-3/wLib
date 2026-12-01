# wLib Privacy Policy

wLib is a desktop app that runs on your computer. The wLib project does not collect, receive, or store any of your data. Its only server builds a public game catalog, described below, and receives nothing from the app.

**What wLib stores on your computer.** Your game library, settings, and app data stay in wLib's data folder on your machine (`~/.local/share/wLib` on Linux, `%LOCALAPPDATA%\wLib` on Windows). That folder also holds local-only save backups, attached PDFs, local cover images, cached remote cover images, sandbox storage, the downloaded game catalog, the main window's last size and position, diagnostics logs, and the app log. If you choose a custom **In-app download folder** in Settings, wLib also writes in-app download files and torrent data inside a `wLib downloads` subfolder there. All of these files stay on your computer and are never included in JSON exports or sync.

**Download queue.** wLib can keep a resolved Pixeldrain or MEGA address with a queued download so it can start or resume after a restart. The queue and these addresses stay on this device and are excluded from logs, diagnostics, backups, exports and sync. F95Zone and LewdCorner download links and the browser's User-Agent stay in memory.

**Library sync (optional).** If you turn on sync, wLib writes one library file, `wlib-library.json`, to the place you choose:

- **A folder:** wLib writes the file to that folder and keeps a `wlib-library.json.bak` copy of the previous version. Whatever program syncs that folder (for example Syncthing, MEGA, Dropbox, or Google Drive) handles it under that program's own privacy policy.
- **Dropbox:** wLib asks for access only to its own app folder, `/Apps/wLib`, and reads and writes only that file. wLib cannot see any other files in your Dropbox. Data goes directly between your computer and Dropbox, under [Dropbox's privacy policy](https://www.dropbox.com/privacy).
- **Google Drive:** wLib asks for one Google permission, access to its own hidden app data folder in your Drive (the `drive.appdata` scope), and reads and writes only that file there. wLib cannot see or change any other file in your Drive, and the file does not appear in My Drive. Data goes directly between your computer and Google, under [Google's privacy policy](https://policies.google.com/privacy). wLib's use of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements. wLib uses that access only to sync your library, does not transfer it to anyone, and does not use it for advertising.

The sync file contains your game list (titles, developers, tags, F95Zone thread links, store links, versions including the finished, skipped and last-played versions, cover and screenshot links), your play status, favorites, ratings, notes, collections, playtime and journal sessions, and general wLib settings. It also contains your computer's name, so you can see which machine synced last. It does not contain file paths, launch settings, login sessions, passwords, save backups, local cover files, or attached PDFs.

**Encryption.** You can protect the sync file with a passphrase. wLib then encrypts it on your computer before writing it, so the folder, Dropbox, or Google Drive only holds encrypted data. wLib cannot recover a forgotten passphrase.

**Credentials.** The Dropbox or Google refresh token and the encryption key are stored only in wLib's local database on your computer. A token is never sent anywhere except to Dropbox or Google, to sign in and to keep the connection alive. Signing in to Google also shows wLib your Google account email address, which it displays in the sync settings and does not send anywhere.

**Disconnecting.** Use "Disconnect" in wLib's sync settings, or remove wLib under Dropbox > Settings > Connected apps, or under Google Account > Security > Third-party apps & services. Disconnecting removes the token from your computer and asks Dropbox or Google to revoke it. The sync file stays where it is until you delete it.

**Game catalog (on by default).** The wLib project builds a catalog of games from public pages and APIs of F95Zone, DLsite, Ryuugames and VNDB on its own server, and publishes it as a file on Cloudflare R2 at `wlib-db.thekirin.net`. At startup, and at most every 6 hours or when you choose "Check now", wLib downloads a small manifest from that address and, when it changed, the catalog file. These are plain downloads: they carry no query parameters, cookies, account data or library data, only a user agent with wLib's version. Cloudflare sees your IP address, as with any download, under [Cloudflare's privacy policy](https://www.cloudflare.com/privacypolicy/). The app never contacts the project's server. The catalog is stored as `catalog.db` in wLib's data folder and is never exported, synced or backed up. You can turn it off in Settings → Game catalog, which also deletes the local copy. VNDB data is available under the Open Database License.

**Other network requests.** wLib contacts F95Zone to check game versions and thread details and download game cover images, and checks GitHub for a newer version of itself when you ask. When you ask it to, it also downloads runtimes and tools such as Proton, RPG Maker RTP, Cheat Engine, or Sandboxie-Plus from their publishers or GitHub releases. These requests send no library data. The interface loads its fonts and other assets from the app bundle and makes no requests to font or CDN hosts.

**wLib updates.** When you choose **Update now** on the Updates page, wLib downloads the new release file and the `SHA256SUMS.txt` checksum file from the wLib GitHub releases (`github.com/kirin-3/wLib`), the same files the release page offers. The request sends no library data. wLib checks the file against the checksum and deletes it when it does not match. The files stay on your computer and are never exported, synced or backed up:

- **AppImage:** the download is a hidden `.wlib-update-<version>.part` file next to your AppImage, which then replaces the AppImage at the same path.
- **Windows portable ZIP:** the ZIP is in `%LOCALAPPDATA%\wLib\cache\wLib\app-update`, and the new version is unpacked next to your wLib folder as `<wLib folder>.update`. The old version is kept as `<wLib folder>.old` until the next start, so a failed update can go back to it.
- **Windows MSI:** the installer and its log are in `%LOCALAPPDATA%\wLib\cache\wLib\app-update`.
- **deb and rpm:** the package goes to your Downloads folder, so your installer app can read it. wLib deletes it when the new version is installed.

wLib also writes two small files in its data folder, `app-update-pending.json` (a Windows update that finishes after wLib closes) and `app-update-result.json` (the result of that step). At the next start, wLib reads them, shows a failed update once, and removes them and any update files it no longer needs.

**Diagnostics.** wLib writes logs locally. The **Diagnostics** page can build a report on request and copy it for a bug report; it replaces your home folder and login name in paths and includes app/OS versions, paths, database size, and game count. Nothing is sent automatically.

**Contact.** Questions or concerns: open an issue at https://github.com/kirin-3/wLib/issues.

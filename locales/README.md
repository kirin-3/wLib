# Translate wLib

Each file here is one language. You don't need to write code, and you can do everything on the GitHub website.

wLib does not show other languages yet, because most texts have no translation. What you translate now will be used once a language can be chosen.

- `en.json` is the English text. Please don't change it, only read it.
- Every other file is a translation. `tr.json` is Turkish, for example.

## Change a translation

1. Open the file of your language and choose the pencil ("Edit this file"). GitHub makes your own copy of wLib when it needs one.
2. Write your text between the last two quotation marks of a line. A text that is still `""` is not translated yet, so search the file for `""` to find what is left.
3. Choose **Commit changes**, then **Propose changes**, then **Create pull request**.

You can translate as much or as little as you like. wLib shows English where a translation is missing.

```json
"tray.open": "wLib'i aç",
"tray.quit": "",
```

Change only what is on the right. The name on the left says where the text is used, and wLib finds the text by it. Every line but the last one ends with a comma.

A quotation mark inside a text needs a backslash before it:

```json
"stats.never_played.title": "Henüz \"oyun\" yok",
```

## Where a text is used

The first part of a name is the area of the app:

| Name | Where |
| --- | --- |
| `common` | Buttons, units, play statuses, quick filters and field names that several places use |
| `frame` | The sidebar, notices, closing wLib, controller hints and other parts around the pages |
| `library` | The Library with its filters, cards and dialogs |
| `game` | The window of one game |
| `tools` | Mods, saves, recipes, and the tools for RPG Maker, Unity and videos |
| `discover`, `updates`, `downloads`, `stats` | The pages with these names |
| `add` | Adding games: the dialog, a folder of games, other apps, DLsite, and installing a game from an archive |
| `storage`, `sync`, `backup`, `extension`, `diagnostics` | The pages with these names; `backup` is Import / Export |
| `news` | What's new, and updates of wLib itself |
| `setup` | The steps of the first start |
| `settings` | Settings; the next part is the section |
| `tray` | The menu of the tray icon |
| `notice` | Notifications of the desktop |
| `window` | Small windows of wLib's own: moving the data folder, "wLib cannot start", the DLsite sign-in, and the player for web games |
| `internal` | Rare technical errors, such as a broken file; the next part is the module |

When the next part is `message` (`game.message.launch_failed`), wLib shows the text after something happened, most often an error. A value such as `{{reason}}` can be another text of the file, or a text of the system.

**Start with the other areas.** `internal` can wait or stay empty: those texts almost never show, and English is fine there.

**Search words:** a text whose name ends with `.keywords` is not a sentence and never shows. It has the words that find a row in the search of Settings. Write the words that people in your language would search for, with spaces between them. You don't need to keep the English ones: they always work too.

## Keep these parts

**Values** in two braces are filled in by wLib. Keep them as they are, and put them where your language needs them:

```json
"stats.date_range": "{{end}} tarihine kadar, {{start}} tarihinden beri",
```

**Emphasis** stands between two marks like `<time>` and `</time>`. Keep both marks, and put them around the same part of your sentence:

```json
"stats.recap.lead": "Oynadığın süre: <time>{{time}}</time>",
```

## Use the same words

wLib has many terms, such as library, collection, prefix or save. [The word list](https://github.com/kirin-3/wLib/blob/master/docs/translation-words.md) has the translation of each one. Please use it, so that a thing has the same name everywhere. To change a word, change it in the list and in all texts of your language.

## Texts with a number

A text with a number has one line for each form that your language needs. The end of the name says which one:

```json
"stats.sessions_one": "{{count}} oturum",
"stats.sessions_other": "{{count}} oturum",
```

English has `_one` (1 session) and `_other` (2 sessions). Polish has `_one` (1), `_few` (2, 3, 4, 22) and `_many` (5, 11, 25). Chinese has only `_other`. Your file already has the right lines. Write the same text twice when your language does not change the word.

You may leave out `{{count}}` when a form reads better without it, such as "one session".

## See your translation in wLib

You need a wLib that shows languages. Until they are complete, that is a [run from source](../CONTRIBUTING.md#running-the-app-locally) with the environment variable `WLIB_LANGUAGES=1`.

1. Download your file. On GitHub, open it and choose "Download raw file".
2. In wLib, open **Settings → Appearance** and choose **Choose file** next to "Try a translation file".
3. After you change the file, choose **Load again**. **Stop** goes back to wLib's own texts.

Settings lists the lines that wLib cannot use. wLib never changes your file and sends it to nobody.

## What the check says

GitHub checks each pull request and shows a mistake at its line. These are the most common ones:

| Message | What to do |
| --- | --- |
| There is no comma at the end of this line. | Add `,` after the last quotation mark. |
| The last text must not have a comma after it. | Remove the comma before the `}`. |
| A comma is missing here, or a quotation mark inside the text has no backslash before it. | Write `\"` for a quotation mark inside the text. |
| This text has {{peroid}}, but English has {{period}}. | Copy the value from `en.json`. |
| The emphasis \<time\> is missing. | Put `<time>` and `</time>` around that part. |
| English has no text with this name. | The name on the left was changed. Copy it from `en.json`. |

An empty text is never a mistake.

## Ask for a new language

Open an [issue](https://github.com/kirin-3/wLib/issues/new/choose) with the name of the language. You get a file with every line ready to fill in. If you have Python, you can make it yourself:

```bash
python3 scripts/locales.py new tr Türkçe
```

Languages that are written from right to left don't work yet, because wLib's pages can't turn around.

# Localization

How text gets into `locales/`, and how Python and the page read it. The guide for translators is [locales/README.md](../locales/README.md), and [translation-words.md](translation-words.md) has the fixed translation of each term.

wLib starts in the language of the computer when it has it, and **Settings → Appearance → Language** changes it. To start a development run in another one on Linux, without a change to the computer:

```bash
LANGUAGE=de WLIB_DATA_DIR=~/wlib-dev DEV_MODE=1 uv run python main.py
```

All text of the page is in these files: `ui/src/i18n/movedFiles.test.ts` refuses text in the code of every file of the page, also of a new one. `tests/test_moved_text.py` does the same for Python.

## The files

`locales/<code>.json` is a flat JSON object, one text per line, in the [i18next v4](https://www.i18next.com/misc/json-format) format, which Weblate and other tools read. `en.json` is the source. The other files have the same names in the same order.

- **Names** say where a text is used: `stats.recap.lead`. Lowercase, digits and `_`, with dots between the parts. The endings `_zero`, `_one`, `_two`, `_few`, `_many` and `_other` are only for plural forms. The first part is the area of the app, and [locales/README.md](../locales/README.md#where-a-text-is-used) has the list. `en.json` has one block for each area.
- **Values** are `{{name}}`. **Emphasis and links** are `<name>…</name>`, once each and not nested.
- **A text with a number** has one line for each plural form that the language has for whole numbers: `stats.sessions_one` and `stats.sessions_other` in English.
- `""` means not translated. `language.code` and `language.name` describe the file itself.

`core/messages.py` reads the English texts, and `core/translation_files.py` has all rules: reading a file with the line of each mistake, the check, and `RULES`, the plural forms and number marks of each language. The page takes both from `Intl`. `tests/fixtures/plural_cases.json` holds the page's answers, and tests compare both sides with it.

## Read a text

| | Python (`core/i18n.py`), for text that shows at once | Page (`ui/src/i18n/`) |
| --- | --- | --- |
| Text | `t("tray.release", version="2.2.0")` | `t("stats.no_play.title", { period })` |
| Text with a number | `t_count("tray.status.downloads", 3)` | `tCount("stats.sessions", 3)` |
| The same, without a mark between thousands in English | | `tCountPlain("stats.sessions", 3)` |
| Text with emphasis or a link | | `<TText name="stats.recap.lead" :values="{ time }">` with a slot for each mark |
| Number | `format_number(12.5, 1)` | `formatNumber(12.5)`, `formatFixed(12.5, 1)` |
| Date and time | | `formatDate(day, { month: "long" })`, `formatTime(day)`, `formatDateTime(day)`, or `formatLocale()` for `Intl` |
| List | | `formatList(["A", "B", "C"])` |
| Search words in Settings | | `searchWords("settings.x.keywords", "settings.x.label")` |

- A missing translation shows in English; for a number, in the English form of that number.
- A name that `en.json` does not have fails `npm run typecheck`, and in Python the tests. In a release the name shows, and the log has one line.
- Values go in once and as plain text. Never put a translation into `v-html`.
- **Not translated:** log files, the copied diagnostics, bug reports, release notes, names of games, tags and sites, and text that the user wrote.
- Text from Python comes in the language in use and goes in as a value (`{{reason}}`). The page never compares it: Python sends a code beside it, such as `error_code`.

### Messages of Python

Almost all text of Python goes somewhere else first: into an exception, the log, the database, or an answer that the browser extension can get too. Those need English, and the page needs the language in use. So Python makes a **message** (`core/messages.py`): a normal `str` with the finished English text, which also knows its name and its values.

```python
raise GameSavesError(msg("tools.message.game_runs"))
return {"success": False, "error": msg("common.message.could_not_open", path=path, reason=exc)}
return {"message": msg_count("library.message.games_removed", len(games))}
```

`shown()` in `core/i18n.py` writes it in the language in use, only where it leaves Python:

| Exit | Where |
| --- | --- |
| Answers to the page | `ShownJson` in `core/webview_threads.py`, for every bridge method |
| Events to the page | `event_script()` in `core/ui_events.py` |
| Notifications | `desktop_notify.send_notification()` |
| wLib's own windows and file pickers | the place itself, with `t()`, or `shown()` for a message that it got |

Everything between passes the message on. `t()` in Python is only for text that shows at once: the tray and wLib's own windows.

- For all other code a message is English: `==`, `startswith()`, a key, `json.dumps()`, SQLite and `print()`.
- It keeps its name in an exception, `str(exc)`, a dict, a copy and `pickle`. It loses it in `strip()`, a slice, `+`, `", ".join()` and an f-string with other text. It then shows in English.
- A constant may call `msg()` when its module loads. It must not call `t()`, `shown()` or `file_type()`, because the language can change later.
- D-Bus takes only an exact `str`, and refuses a message. Give it plain text from `t()`.

| Value | Write |
| --- | --- |
| Text of the user, a site, the system or a tool | as it is. It is not translated |
| A caught exception | `reason=exc`. A message inside it is translated with the sentence |
| A number | `number(12.5, 1)`, with `grouped=True` for a mark between thousands in English. A plain `int` never gets marks: ports, versions, error numbers |
| A size | `size_text(amount, "mb")`, or the size function of the area, which has its own steps |
| A list | `msg_list(names)` for "A, B, C", `msg_list(names, last="and")` for "A, B and C" |
| Several messages in a row | `msg_join(warnings)`, as one message |
| "Name: reason" | `msg("common.named_reason", name=name, reason=exc)` |

**A saved message** keeps its name in a record beside its English text: `to_record()` or `record_text()` when it is written, `read_message(english, record)` when it is read. The English text stays the main one, because an older wLib reads and writes it. When it is not the text of the record any more, or the record is missing or broken, the English text shows. Failed downloads do this (column `error_message`), the results of a data folder move and of a portable update, the last errors of the sync and of the catalog check, and the reasons in `storage-report.json`.

**Another process** of wLib sends its messages the same way, as English and a record. One that opens a window of its own gets the language from `language_arguments()`.

**A value that the page sends back** and that wLib then saves must not be a message: the translated text would be saved. Send the saved value and a label for it.

### Sentences

Never build a sentence from pieces: "12 h" + "of play" has another order in other languages. Make it one text with `{{time}}`.

- That holds for messages too: a "game"/"games" or "runs"/"run" in an f-string is `msg_count()`, and a chosen noun is one text for each noun.
- A choice inside a sentence is two texts: `on ? t("a.on") : t("a.off")`, not a text with a translated word in it. Never change the first letter of a text to fit it into another one.
- A sentence with two numbers takes its form from one of them and gets the other as a finished text: `tCount("x.moved", games, { size: tCount("x.files", files) })`.
- Share a text only when it means the same thing in the same role. "Open" on a button and "Open" as a state are two texts, because many languages need two words. `common` has buttons, units, play statuses, quick filters and names of fields.

### Numbers

English numbers and dates look as they did before languages existed. Another language uses the computer's region when that is one of its own: German on an Austrian computer has "Jänner". Each helper gives in English exactly what the plain call gives:

| Instead of | Write |
| --- | --- |
| `n.toLocaleString()` | `formatNumber(n)` |
| `n.toLocaleString("en-US")` | `formatNumber(n, undefined, "en-US")`: the third value is the locale for English |
| `n.toFixed(1)` | `formatFixed(n, 1)`, but not for CSS and SVG |
| `${n}` for a number that can be large | `formatFixed(n)` |
| `date.toLocaleTimeString()`, `date.toLocaleString()` | `formatTime(date)`, `formatDateTime(date)` |

`formatList(items)` gives "A, B and C"; `formatList(items, "conjunction", "en")` has a comma before the last "and" in English.

### Values that wLib saves

What is saved, sent, compared or put into an address stays the English value, and a table gives the label of each one, such as `PLAY_STATUSES` and `PLAY_STATUS_LABELS`. Do not find an element by its text or `aria-label`: use a `data-` attribute.

### Search in Settings

A row has its search words in `data-keywords`: `searchWords("settings.<row>.keywords", "settings.<row>.label")`. In another language it adds the English words and the English label, so that both languages find the row. The search compares with `foldForSearch()`, without case and accents.

## Add or change a text

1. Write it into `en.json`, beside the texts of the same place.
2. Read it with `t()`, `tCount()` or `TText` in the page, and with `msg()` or `msg_count()` in Python.
3. Bring the other languages up to date:

```bash
python3 scripts/locales.py fill
```

4. Translate it into every language of `locales/`, with the words of [translation-words.md](translation-words.md), and look at it there with `?language=` ([below](#look-at-the-layout)). Then check the files:

```bash
python3 scripts/locales.py check
```

A text that is still `""` shows in English, in the middle of a page in another language. `fill` adds new texts as `""`, removes the ones that English lost, and keeps the order of `en.json`. A test fails when it was forgotten. When you change what an English text says, its translations stay. This lists them for a release:

```bash
python3 scripts/locales.py outdated tr --since v2.2.0
```

## Text in code

The page and Python have no text of their own, so these rules hold for every change.

1. Put every text that the user can read into `en.json`; an old one moves letter for letter. Attributes such as `title`, `aria-label` and `placeholder` count too.
2. Read it as above. A constant may call `t()` when its module loads, because the language is known before the app loads and never changes in an open page. Only the modules that `main.ts` imports itself run earlier and must not; a test checks them.
3. Use the helpers above for numbers, dates and lists in it.
4. The first part of a name is the area. In Python the next part is `message`: `downloads.message.disk_full`. `notice` has the notifications, `window` wLib's own windows. `internal.<module>` has what only a broken file or a mistake in wLib can cause, such as "must be text". In doubt use the normal area.
5. When you move text, the existing tests must pass without a change to their English text.
6. Look at it in the test language with `tests/localization_ui_check.js`; its head says how. A new view or dialog gets a step there.

What the test for the page finds: every text in a template, and a string in the script with two words in a row, with a word beside a value (`${count} games`), with one word that starts with a capital letter ("Installed"), or in a field such as `label`. It leaves out what is compared, keys, types, styles, the log and errors for developers. For the rest there are

- `NAMES` in `ui/src/i18n/pageText.ts`: names that no language translates,
- `// i18n-ignore: why` on the line, or on the first line of a constant with a list of saved values,
- `OWN_TEXT` in the test: files with English on purpose, with the reason.

One word in lower case ("days") cannot be told from a key by reading code. The test language shows it.

What the test for Python finds: the same strings in the code, also in an exception, because many answers pass on `str(exc)`. It leaves out the log, `print()`, SQL, the command line, what is compared, keys, and exceptions for developers (`AssertionError`, `NotImplementedError`). It also refuses a **glued message**: an f-string, `+` or `.join()` directly in a field that the page shows (`error`, `message`, `reason`, `label`, `title` and others, or a name that ends with one of them), in a `raise`, or in a notification. For the rest it has the same `NAMES`, `OWN_TEXT` and `# i18n-ignore: why`, on the first or the last line of the text.

### The audit

Reading code cannot see a message that loses its name on the way. With `WLIB_TEXT_AUDIT` the tests write down every answer, event and notification that has plain text in one of these fields:

```bash
WLIB_TEXT_AUDIT=/tmp/wlib-audit.txt uv run pytest -q
```

Each line has the bridge method or event, the field and the text. All that is there must be text of the system, a tool, a site, the user or the test itself. Read it after a change with new bridge methods.

In a test, the fixture `in_language` of `tests/conftest.py` puts every text into ⟦brackets⟧ and gives `shown()`:

```python
def test_the_reason_is_translated(in_language):
    shown = in_language()
    assert shown(api.start_game(7))["error"].startswith("⟦")
```

## Add a language

```bash
python3 scripts/locales.py new tr Türkçe
```

wLib offers each file in `locales/` under its own name, without a change in the code. A language that `RULES` does not have needs an entry there and in `tests/fixtures/plural_cases.mjs`; then make the cases again with `node tests/fixtures/plural_cases.mjs`. Languages that are written from right to left are refused, because the page cannot turn around yet.

## The language in use

Python decides it, once for both sides, because the tray and the notifications have text without a page.

Other processes and early windows have no settings to read:

| Process or window | Its language |
| --- | --- |
| Steam launch (`--launch`) | The two settings, from the database |
| Game player, DLsite sign-in | `--language <code>` from wLib, and wLib's own file of it |
| Torrent engine | None. It sends records |
| Move of the data folder | The key `language` in `data-move.json` |
| The data folder is missing, wLib cannot start | The languages of the computer |

- Setting `language`: a code, or `""` for "Same as computer". Then the first language of the computer that wLib has wins (`host_platform.preferred_languages()`); `de-AT` takes `de`, but Traditional and Simplified Chinese never stand in for each other.
- Setting `translation_file`: the file of "Try a translation file". Both settings stay on the device and are never in a backup or the sync file.

**The page** gets its language in its address: `lang=de`, and `langFile=1` when the texts come from a tried file. `ui/src/main.ts` loads the texts first and only then the app (`startApp.ts`), so the first text on screen is in the right language. Each language is its own file of the build. Without its texts the page starts in English and the log says why. Events of the backend wait until the app is there (`utils/earlyEvents.ts`).

**A changed language** (`utils/languageChange.ts`): the backend uses it at once, so the next refresh of the tray menu has it. The page loads again when `unloadBlocker()` finds nothing that would be lost ([rules](frontend.md#a-page-that-was-unloaded)): `load_page_again(state)` marks it as not loaded, so events wait, and changes `lang` in its address. Otherwise the row says that the language comes with the next start, and the page puts the new `lang` into its own address, for the case that it is unloaded in the tray before that.

**The notice about the language** (`utils/languageNotice.ts`): an update can change the language of somebody who never asked for it. So a page that took the language of the computer says so once, with **Use English**. It does not show for a language that was chosen, or for a tried file. Setting `language_notice_seen` is saved when it shows and with every choice of a language, and stays on the device. [Frontend](frontend.md#a-page-that-was-unloaded) says how it comes back on a page that loads again.

## Try a translation file

**Settings → Appearance → Try a translation file** shows wLib with a file from the computer, in place of wLib's own one for that language. The file is read when it is chosen, on **Load again** and at each start.

- Texts that the file does not have come from wLib's own file, then from English. A text with a mistake shows in English, and Settings lists the first 50 of them with their lines.
- When the file cannot be read, wLib keeps what it has and says why. At a start it then uses its own language.
- wLib never writes to the file and sends it to nobody. The largest size is 4 MB.

## Look at the layout

To test a part of the app, use the test language. Each text is in brackets, has accents and is about 40 % longer. Text without brackets is not from `en.json`, and a missing bracket shows text that is cut off:

```bash
python3 scripts/locales.py pseudo /tmp/wlib-test-language
```

Then choose `/tmp/wlib-test-language/en-XA.json` in Settings.

In the browser preview (`npm run dev`), `?lang=de` in the address shows the page in German. The key `wlib-mock-languages` in `localStorage` can hold another list of languages, for example `[{"code":"en-XA","name":"[Test language]"}]`, and `wlib-mock-language-texts` other texts of the page.

`tests/localization_ui_check.js` opens the views in the test language and finds text that is not from `en.json`, is cut off or lies on other text. With `?check=library&language=de` it does the same with the real texts of a language, and finds two more mistakes: a Chinese label with one character on each line, and a line break inside a word.

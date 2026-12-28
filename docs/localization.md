# Localization

How text gets into `locales/`, and how Python and the page read it. The guide for translators is [locales/README.md](../locales/README.md).

**Languages are hidden** until all text is translated: `LANGUAGES_SHOWN = False` in `core/i18n.py`. wLib then shows English everywhere, whatever the computer, the saved settings or a tried file say, and Settings has no row for it. To see them, start wLib with `WLIB_LANGUAGES=1`:

```bash
WLIB_LANGUAGES=1 WLIB_DATA_DIR=~/wlib-dev DEV_MODE=1 uv run python main.py
```

The text of the page moves into these files part by part. `WAITING` in `ui/src/i18n/movedFiles.test.ts` lists the files that still have text in their code; every other file of the page, also a new one, must have none. In Python only the tray menu is moved.

## The files

`locales/<code>.json` is a flat JSON object, one text per line, in the [i18next v4](https://www.i18next.com/misc/json-format) format, which Weblate and other tools read. `en.json` is the source. The other files have the same names in the same order.

- **Names** say where a text is used: `stats.recap.lead`. Lowercase, digits and `_`, with dots between the parts. The endings `_zero`, `_one`, `_two`, `_few`, `_many` and `_other` are only for plural forms. The first part is the area of the app, and [locales/README.md](../locales/README.md#where-a-text-is-used) has the list. `en.json` has one block for each area.
- **Values** are `{{name}}`. **Emphasis and links** are `<name>…</name>`, once each and not nested.
- **A text with a number** has one line for each plural form that the language has for whole numbers: `stats.sessions_one` and `stats.sessions_other` in English.
- `""` means not translated. `language.code` and `language.name` describe the file itself.

`core/translation_files.py` has all rules: reading a file with the line of each mistake, the check, and `RULES`, the plural forms and number marks of each language. The page takes both from `Intl`. `tests/fixtures/plural_cases.json` holds the page's answers, and tests compare both sides with it.

## Read a text

| | Python (`core/i18n.py`) | Page (`ui/src/i18n/`) |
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
- Text from Python is English and goes in as a value (`{{reason}}`). The few places of the page that read Python's English have the comment `python-text:`.

### Sentences

Never build a sentence from pieces: "12 h" + "of play" has another order in other languages. Make it one text with `{{time}}`.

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
2. Read it with `t()`, `tCount()`, `t_count()` or `TText`.
3. Bring the other languages up to date and check them:

```bash
python3 scripts/locales.py fill
python3 scripts/locales.py check
```

`fill` adds new texts as `""`, removes the ones that English lost, and keeps the order of `en.json`. A test fails when it was forgotten. When you change what an English text says, its translations stay. This lists them for a release:

```bash
python3 scripts/locales.py outdated tr --since v2.2.0
```

## Move the text of a file

1. Move every text that the user can read into `en.json`, letter for letter. Attributes such as `title`, `aria-label` and `placeholder` count too.
2. Read it as above. A constant may call `t()` when its module loads, because the language is known before the app loads and never changes in an open page. Only the modules that `main.ts` imports itself run earlier and must not; a test checks them.
3. Use the helpers above for numbers, dates and lists in it.
4. For the page, take the file out of `WAITING` in `ui/src/i18n/movedFiles.test.ts`; for Python, add it to `MOVED` in `tests/test_moved_text.py`. From then on the tests refuse new text in its code.
5. The existing tests must pass without a change to their English text.
6. Run `node --experimental-strip-types scripts/moved_text_diff.mjs`. It lists the old texts that `en.json` does not have. Only sentences that were built from pieces may be left.
7. Look at it in the test language with `tests/localization_ui_check.js`; its head says how. A new view or dialog gets a step there.

What the test for the page finds: every text in a template, and a string in the script with two words in a row, with a word beside a value (`${count} games`), with one word that starts with a capital letter ("Installed"), or in a field such as `label`. It leaves out what is compared, keys, types, styles, the log and errors for developers. For the rest there are

- `NAMES` in `ui/src/i18n/pageText.ts`: names that no language translates,
- `// i18n-ignore: why` on the line, or on the first line of a constant with a list of saved values,
- `OWN_TEXT` in the test: files with English on purpose, with the reason.

One word in lower case ("days") cannot be told from a key by reading code. The test language shows it.

## Add a language

```bash
python3 scripts/locales.py new tr Türkçe
```

wLib offers each file in `locales/` under its own name, without a change in the code. A language that `RULES` does not have needs an entry there and in `tests/fixtures/plural_cases.mjs`; then make the cases again with `node tests/fixtures/plural_cases.mjs`. Languages that are written from right to left are refused, because the page cannot turn around yet.

## The language in use

Python decides it, once for both sides, because the tray and the notifications have text without a page.

- Setting `language`: a code, or `""` for "Same as computer". Then the first language of the computer that wLib has wins (`host_platform.preferred_languages()`); `de-AT` takes `de`, but Traditional and Simplified Chinese never stand in for each other.
- Setting `translation_file`: the file of "Try a translation file". Both settings stay on the device and are never in a backup or the sync file.

**The page** gets its language in its address: `lang=de`, and `langFile=1` when the texts come from a tried file. `ui/src/main.ts` loads the texts first and only then the app (`startApp.ts`), so the first text on screen is in the right language. Each language is its own file of the build. Without its texts the page starts in English and the log says why. Events of the backend wait until the app is there (`utils/earlyEvents.ts`).

**A changed language** (`utils/languageChange.ts`): the backend uses it at once, so the next refresh of the tray menu has it. The page loads again when `unloadBlocker()` finds nothing that would be lost ([rules](frontend.md#a-page-that-was-unloaded)): `load_page_again(state)` marks it as not loaded, so events wait, and changes `lang` in its address. Otherwise the row says that the language comes with the next start, and the page puts the new `lang` into its own address, for the case that it is unloaded in the tray before that.

## Try a translation file

**Settings → Appearance → Try a translation file** shows wLib with a file from the computer, in place of wLib's own one for that language. The file is read when it is chosen, on **Load again** and at each start.

- Texts that the file does not have come from wLib's own file, then from English. A text with a mistake shows in English, and Settings lists the first 50 of them with their lines.
- When the file cannot be read, wLib keeps what it has and says why. At a start it then uses its own language.
- wLib never writes to the file and sends it to nobody. The largest size is 4 MB.

To test a part of the app, use the test language. Each text is in brackets, has accents and is about 40 % longer. Text without brackets was not moved, and a missing bracket shows text that is cut off:

```bash
python3 scripts/locales.py pseudo /tmp/wlib-test-language
```

Then choose `/tmp/wlib-test-language/en-XA.json` in Settings.

In the browser preview (`npm run dev`), the key `wlib-mock-languages` in `localStorage` holds the languages, for example `[{"code":"de","name":"Deutsch"}]`, and `wlib-mock-language-texts` the texts of the page. `tests/localization_ui_check.js` uses them: it opens the views in the test language and finds text that was not moved, is cut off or lies on other text.

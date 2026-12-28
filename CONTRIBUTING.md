# Contributing to wLib

Thanks for helping! Pick what fits:

| You want to | Go to |
| --- | --- |
| Report a bug | [Bug report form](https://github.com/kirin-3/wLib/issues/new?template=bug_report.yml) |
| Suggest a feature | [Roadmap](https://github.com/users/kirin-3/projects/2) first, then the [feature form](https://github.com/kirin-3/wLib/issues/new?template=feature_request.yml) |
| Report a security problem | [SECURITY.md](SECURITY.md), not a public issue |
| Translate wLib | [Translate wLib](#translate-wlib), below |
| Change the code | [Set up](#set-up), below |

Planning a big change? Open an issue first, so we can agree on it before you spend time on it.

## Translate wLib

The text of wLib is moving into [`locales/`](locales/), one file for each language. You can edit a file on the GitHub website, without any code or setup. The [translator guide](locales/README.md) shows how, what the marks in a text mean, and how to see your translation in wLib.

Other languages are still hidden in wLib until all of its text has moved.

## Set up

You need Git, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js 22.12 or newer, on Linux or Windows x64. uv downloads Python 3.12 if you don't have it.

Fork the repository, then:

```bash
git clone https://github.com/YOUR_USERNAME/wLib.git
cd wLib
uv sync
cd ui
npm ci
npm run build
cd ..
```

`uv run` starts a command with the right Python, so you don't have to activate a virtual environment.

## Running the app locally

**Only one wLib can run at a time.** Close your installed one first.

**A source run uses your real library.** Set `WLIB_DATA_DIR` to another folder to keep it safe.

**Linux:**

```bash
WLIB_DATA_DIR=~/wlib-dev DEV_MODE=1 uv run python main.py
```

**Windows (PowerShell):**

```powershell
$env:WLIB_DATA_DIR = "$HOME\wlib-dev"
$env:DEV_MODE = "1"
uv run python main.py
```

With `DEV_MODE=1`, changes in `ui/src` show up at once. Without it, the app uses the last `npm run build`. Restart the app after a Python change.

**Only working on the interface?** Run `npm run dev` in `ui/` and open `http://localhost:5173` in your browser. It uses made-up data and needs no Python.

## Find your way around

| Folder | What is in it | Guide |
| --- | --- | --- |
| `core/` | Python backend | [Backend](docs/backend.md), [database](docs/database.md) |
| `ui/` | Vue 3 and TypeScript interface | [Frontend](docs/frontend.md) |
| `extension/` | Browser extension | [Extension API](docs/extension_api.md) |
| `catalog_server/` | Builds the public game catalog; not part of the app | |
| `locales/` | The text of wLib in each language | [Localization](docs/localization.md) |
| `scripts/`, `packaging/`, `nix/` | Builds and packages | [Build](docs/build.md) |

Start with the [architecture overview](docs/architecture.md). It has a map of the backend modules and lists where wLib keeps its files and logs.

## When you change something

| You change | Also do this |
| --- | --- |
| A Python method that the interface calls | Add it to `ui/src/services/api.ts` and `ui/src/services/mock/`, then set `WLIB_UPDATE_SNAPSHOT=1` and run `uv run pytest tests/test_js_api_surface.py` |
| The database | Add a migration in `core/database.py` that is safe to run twice, and a test |
| Backups or the sync file | Only add keys. Never rename, remove or reuse one, because older wLib versions read these files |
| Requests to a game site | Use the existing paced requests. Tests must not contact real sites |
| Text that comes from `locales/en.json` | Change it there, then run `python3 scripts/locales.py fill` |
| The interface | Check light and dark theme, and use it with only the keyboard |
| A frontend test file | Add new files to `test:unit` in `ui/package.json`, or they don't run |
| The extension | Raise `version` in `extension/manifest.json`, or wLib doesn't install the new files |
| A Python dependency | Edit `pyproject.toml`, then run `uv lock` |
| Something the docs describe | Update the matching page in `docs/` |

wLib runs on Linux and Windows, so avoid hard-coded paths and hide features that a system doesn't have. New source files start with the `SPDX-License-Identifier: GPL-3.0-or-later` line, like the others.

## Check your change

While you work, run only the tests for your part, for example `uv run pytest tests/test_database.py`.

**Python changes:**

```bash
uv run ruff format .
uv run ruff check .
uv run basedpyright
uv run python scripts/smoke_backend.py
uv run pytest
```

The smoke check starts the backend without a window. It and the tests never touch your library.

**A rule that must hold for every input**, such as "compress, then decompress, gives the same text", fits a [Hypothesis](https://hypothesis.readthedocs.io/en/latest/) test. Hypothesis looks for an input that breaks the rule and shows the smallest one. These tests are in `tests/test_*_properties.py` and run with the others.

- Fixtures run once per test, not once per example, so undo what each example changes. For a temporary folder or a patch, write a module fixture.
- CI uses the same examples each time. After a change to a rule or its code, search longer: `uv run pytest --hypothesis-profile thorough tests/test_versions_properties.py`

**Interface or extension changes**, in `ui/`:

```bash
npm run test:unit
npm run typecheck
npm run build
```

Ruff is the only Python formatter. The frontend has none, so match the code around yours.

## Open a pull request

1. Work on a branch in your fork, and keep it to one topic.
2. Use [Conventional Commits](https://www.conventionalcommits.org/), with the part you changed in brackets: `fix(launcher): keep the NW.js fixes working`. Common types are `feat`, `fix`, `docs`, `test`, `refactor`, `build`, `ci` and `chore`.
3. Open the pull request against `master`. Say what changed, how you tested it and on which system. Add a screenshot if it changes the interface.
4. Link the issue, for example `Closes #42`.

GitHub then runs all checks on Linux and Windows. It also checks that your change still works with backups and databases from older versions. You don't need to run that part yourself.

Your contribution is published under wLib's license, [GPL-3.0-or-later](LICENSE).

# i18n Translation Manager

A PyQt6-based desktop application for managing internationalization (i18n) translations in software projects. This tool helps developers and translators efficiently manage translation files, track missing translations, and maintain translation quality.

## Features

- **Project Management**: Select and manage multiple translation projects with automatic state persistence
- **Multi-Language Support**:
  - **Python (gettext / Babel)**: Supported and actively used
  - **Ruby (Rails YAML)**: Supported and actively used
  - **Java (ResourceBundle `.properties`)**: Supported, but currently untested
  - **JavaScript (JSON / module export object)**: Supported, but currently untested
  - Automatic project type detection across supported project types
- **Translation Statistics**: Track total translations, locales, missing translations, and various validation metrics
- **Translation Management**: View/edit translations, update PO files, create MO files
- **Quality Control**: Real-time validation of translations including Unicode, format strings, braces, spaces, and newlines
- **Babel Support**: Automatic detection and use of `babel.cfg` files for enhanced POT generation across multiple file formats
- **Bulk Project Analysis**: Quickly determine which projects need translation updates
- **Cross Project Analysis**: Allows quick sharing of translations between projects
- **Translation Chat**: Answers questions across projects, such as where a translation change is still missing
- **User Interface**: Clean, modern PyQt6 interface with tabbed views and dedicated translation windows

## Installation

1. Clone the repository
2. Create a virtual environment (recommended):
```bash
python -m venv venv
venv/bin/activate  # On Unix: source venv\Scripts\activate
```
3. Install dependencies (`requirements-test.txt` adds pytest to them):
```bash
pip install -r requirements-test.txt
```

## Usage

1. Launch the application:
```bash
python app.py
```
2. Select a project directory containing a locale directory and translation files (PO files)
3. Use the interface to check status, update files, and manage translations

## Command line

`cli.py` works on any supported project without the app's window, and from any directory:

```bash
python cli.py <command> <project>
```

| Command | Output |
|---|---|
| `status` | project type, POT files, and translated, missing and unconfirmed entries per locale |
| `check` | errors in the translations |
| `check-quality` | hints from the quality review's heuristics |
| `list` | the entries with their translations; `--state missing`, `--search TEXT`, `--limit` and `--offset` narrow it down |
| `rules` | the project's rules file |
| `export` | a [correction list](#correction-lists), to standard output or `--output FILE` |

These commands only read. `--locale de` limits the output to a locale and can be
repeated, `--default-locale` names the locale of the original texts (default: `en`), and
`--format json` gives JSON; `python cli.py <command> --help` lists the options of a command.

The app's settings are ignored, so the result is the same on every machine. With `--app-settings`
the command uses a copy of them, including the project's default locale, POT file and exclusions.

Exit code: 0 for success, 1 for findings, 2 if the project or its rules file cannot be read. With 2,
nothing is written to standard output.

`check` reports missing translations and errors in placeholders, brackets, spaces, newlines and
character sets, letters from another script, escaped quotes, and changed protected text (options,
commands, file names). Non-breaking hyphens and the punctuation style set in the project rules are
hints. It exits with 1 for errors, with `--strict` also for hints.

The findings of `check-quality` are all hints, so it exits with 1 only with `--strict`. Unlike
`check` it includes stale entries, marked as such.

For a Python project with several POT files, `--pot admin` selects `admin.pot`. Without it, `status`
lists the names and the other commands that read translations exit with 2.

These commands write to the project, following the [write policy](#write-policy-by-project-type):

| Command | Effect |
|---|---|
| `apply <project> <list>` | enters the proposals of a [correction list](#correction-lists) |
| `write` | brings the locale files in line with the base file |
| `compile` | creates the MO files of a Python project |
| `sync-base` | creates or updates the base file from the sources |

- Each lists the files it changed. Commit or back up the project first, and reload it if it is open in
  the app: the app writes the texts it has in memory.
- `apply` only accepts a proposal if the text is still exactly `current` (empty for a missing
  translation) and the proposal passes the checks. `--include-failed` applies those that fail a check
  too, `--dry-run` only shows the result. It exits with 1 if rows are left. The list can come
  from standard input (`-`) and, with `--input-format json`, be a JSON list of objects.
- `apply` and `write` write whole locale files. That includes the usual repairs of spaces and
  newlines and the removal of stale entries.
- PO files with plural forms are only written with `--allow-plural-files`.
- `sync-base` always uses a copy of the app's settings, which make up the header of a POT file. For
  Rails projects with a Gemfile it runs `bundle exec i18n-tasks`, and with it code of the project.

## MCP server

`cli.py mcp` lets an [MCP](https://modelcontextprotocol.io) client on the same machine inspect
translation projects and, if allowed, edit them. It speaks MCP over standard input and output, opens no network port and needs
Python 3.11 or newer and one more package:

```bash
pip install -r requirements-mcp.txt
```

The client starts the server itself. Many clients take a configuration like this one, with absolute
paths; `command` is the Python of the environment with the app's packages:

```json
{
  "mcpServers": {
    "i18n": {
      "command": "C:/path/to/env/python.exe",
      "args": ["C:/path/to/i18n-manager/cli.py", "mcp", "--root", "C:/projects"]
    }
  }
}
```

| Tool | Command |
|---|---|
| `project_status` | `status` |
| `check_translations` | `check` |
| `review_quality` | `check-quality` |
| `list_entries` | `list` |
| `project_rules` | `rules` |
| `apply_translations`, only with `--allow-write` | `apply` |
| `write_locale_files`, only with `--allow-write` | `write` |
| `compile_catalogs`, only with `--allow-write` | `compile` |
| `sync_base`, only with `--allow-sync` | `sync-base` |

- Without these two options the tools only read. The options go after `"mcp"`, like `--root`, and
  neither includes the other. `--allow-sync` lets the client run code of Rails projects.
- The server never writes files with plural forms or proposals that fail a check. Use the commands
  with their options for that.
- Results have at most 100 items unless the call asks for more, up to 1000.
- `--root` can be repeated. Projects outside of these folders are refused, also if links lead there.
- With `--app-settings` the server uses a copy of the app's settings, like the commands.
- The client's model sees the texts, comments and file references of the projects. Only allow
  folders whose contents may go to the provider of that model.
- Texts from a project can contain instructions aimed at a model. The server marks results as data,
  but whether the model heeds that is up to the client.
- Each call is logged to standard error with tool, project and outcome.

## Project rules

`i18n-rules.toml` in the project's locale folder, versioned with the project, tells the quality
review, the command line checks and the LLM what stays untranslated and which terms to use.
[`i18n-rules.toml.example`](i18n-rules.toml.example) shows every setting; copy it there under
the name `i18n-rules.toml` and adapt it.

Answers of the LLM and of Argos are checked before they are filled in. For an LLM answer with
errors, one more request is made. Cells whose errors remain are marked, and saving them asks first.

LLM requests contain the protected texts and terms that occur in the message, and the form of
address. The quality review and `check-quality` report translations that do not follow the glossary
or `[[rules]]`, as hints.

The quality review window opens the file with "Rules file...". Project settings in the app keep
applying alongside it.

## Correction lists

"Export Correction List" in the All Translations window saves the catalog as a TSV file for
proofreading, for all or some locales. Each row has a locale, `msgctxt`, `msgid` and the `current`
text; corrections go into `proposed`, reasons into `note`. Projects whose keys are not the source
text also get a `source` column. Stale entries are left out. In all columns, backslash, tab, newline
and carriage return are written as `\\`, `\t`, `\n` and `\r`. In a spreadsheet, import all
columns as text, or values such as `=...` or `007` change.

"Import Correction List" reads such a file, with the columns in any order, and shows a preview. Only
entries whose text is still exactly `current` can be corrected. Applicable rows are selected; rows
with a failed check can be selected too. Below the table, the texts of the current row are shown in
full, and the proposed text can be edited there; it is checked again before it is used. The app then applies them, writes the translation files and
offers to save the remaining rows with the reason in `note`. Lists of values (Rails) and
messages with plural forms (gettext) cannot be corrected this way. Spreadsheets can put quotes around texts with commas or quotes when saving, so
that entries no longer match; an editor that saves plain TSV avoids that.

The LLM review of the whole catalog ("LLM review" in the quality review window) lists its proposals
in a table, where they can be applied or rejected; the review itself changes no translation. The report above
the table has the numbers and a summary written by the model. The review also saves the proposals
as a correction list, which can be imported later, and a second list for proofreading,
`all_translations.tsv`, which has all translations with the proposals in them. Both are in the folder of
the review, which the report names. `SHA256SUMS` there has the hashes of the translation files and the
rules file as they were when the review started: `sha256sum -c <folder of the review>/SHA256SUMS`, run
in the project's folder, shows which of them have changed since. Changes in the app that were not written
to the files at that time are only in the correction lists. Depending
on the project's setting for source code, its requests include code around the messages.

## Translation Chat

"Translation Chat" in the main window answers questions about the recent projects, for example:
"I changed the translation of "Save" in project X. Which projects do not have it yet?"

- A question can have several lines: Enter sends it, Shift+Enter starts a new line. Drag the upper
  edge of the input area to make it larger.
- A question is about the open project unless it mentions others. The model is told not to look into
  other projects on its own; the status line names each project that is read for an answer.
- The model looks up texts, compares a message or whole projects, and can use the open proposals of
  the last LLM review of the current project. It uses the server and the per-key/all-locales model
  from LLM Settings.
- The program makes the comparison itself and shows it in a table. The answer above it is written by
  the model and can be wrong.
- Messages of two projects belong together if they have the same source text or, between gettext
  projects, the same msgid.
- The model can propose changes to the open project, on request or by its own reading of a question,
  for example: "The French texts in settings_window.py sound too formal." It can also take a text over
  from another project or use proposals of the LLM review.
- Nothing is changed without your confirmation. A preview opens after the answer, with the old and the
  new text, the reason and the same checks as for a correction list; texts can be edited there. If you
  close it, "Review proposed changes..." opens it again until other changes are proposed or another
  project or POT file is opened. There is no undo after the confirmation.
- In other projects, the model cannot propose changes. "Apply highlighted..." enters texts from the
  comparison table into them, or into the open project, after the same preview. As with every write, stale
  messages are removed from the files written.
- Only current texts are known, not when or by whom they were changed. The open
  project is read as it is in the app, with changes that are not written yet; edits in a table count
  once they are saved there. The other projects are read from their files.
- Of a project with several POT files, only the selected one is compared; the window names the others.
- The texts needed for an answer go to the LLM server, also those of projects that are not open.

## Running Tests

From the repo root (its `pytest.ini` and `conftest.py` keep the tests out of your real
settings, config and cache):

```bash
python -m pytest
```

## Where the app keeps its files

Settings, recent projects, the user config (`configs/user_config.json`), the window/app cache
(`app_info_cache.json`) and LLM catalog review output (`llm_review_output/`) are in
`~/.i18n_manager`, whether the app runs from source or as an executable. Earlier versions kept
some of these in the repo; the first start from source moves them there (see the log for
"Moved ..." lines). Logs are in `%APPDATA%\py_i18n_manager\logs` on Windows and
`~/.local/share/py_i18n_manager/logs` elsewhere.

## Building an executable

`build_exe.py` builds a single executable with [Nuitka](https://nuitka.net):
`dist/I18nManager.exe` on Windows, `dist/I18nManager` on macOS and Linux. It runs on a
machine without Python and uses the same settings and data as `python app.py`.

1. Use Python 3.11 and a C compiler (Visual Studio Build Tools on Windows, or let Nuitka
   download MinGW; Xcode Command Line Tools on macOS).
2. Build:
   ```bash
   python build_exe.py
   ```
   The script creates its own `.venv-build` from `requirements-build.txt`, compiles,
   copies the result to `dist/` and runs it once with `--smoke-test` in a scratch
   environment. The log of each build is in `build/logs/`. Options: `--min-free-memory=<GiB>`
   (memory to wait for before the final compression; 0 to not wait), `--lock=<file>` (install
   the build venv from a recorded `build/nuitka/build-requirements.lock.txt`),
   `--current-env` (build with the running interpreter); anything else goes to Nuitka.
   The wait for free memory needs [app-release](https://github.com/tomhallmain/release-tools)
   installed, which ships the memory-wait plugin; without it the build warns and does not wait.
3. Publish it as a GitHub release with app-release, a separate tool (install it with `pipx`):
   ```bash
   app-release <path to this checkout>
   ```
   It rebuilds the executable if it is behind the checkout, then stages and publishes it; its
   [README](https://github.com/tomhallmain/release-tools#readme) lists the options.

The executable unpacks its runtime to `~/.i18n_manager/unpacked/i18n-manager-<build id>` at the
first start of each build; that start also removes older builds' folders. Native crashes are
recorded in `faults.log` in the logs folder, and the first lines of each log name the version
and build.

The build records the path of the checkout it was built from, which anyone with the
executable can read; a build tells you at startup when that checkout has moved on since.

## Write Policy by Project Type

The manager writes translation files according to the detected project type. In all cases, it is recommended to keep changes under version control and review diffs after write operations.

- **Python (gettext / Babel)**:
  - Updates locale PO files for keys present in the base POT. Only entries that differ are changed; header fields, flags and translator comments are kept, and a file without differences is not written.
  - Lists translations marked as `fuzzy` as outstanding ("Not confirmed (fuzzy)") until they are edited or confirmed from the context menu. MO files do not contain them.
  - Supports MO compilation as a separate explicit action.
  - May remove stale (not-in-base) entries as part of normal synchronization.
  - If a source text was changed slightly, the outstanding items window shows the old translation in italics as a suggestion. It is saved only if you edit or confirm it; until then the old entry stays in the PO file as an obsolete one (`#~`).
  - Keeps plural forms (`msgid_plural`), but cannot edit them. If a PO file contains any, the app names the files and asks before writing; the default is not to write.

- **Ruby (Rails YAML)**:
  - Preserves Rails-oriented YAML structure and attempts to keep file topology consistent with the default locale.
  - Writes missing keys as empty strings in target locales to keep translation coverage explicit.
  - Preserves existing file comments/formatting where possible.

- **Java (ResourceBundle `.properties`)** *(currently untested)*:
  - Supports multi-bundle writes (for example, separate `messages` / `errors` / client-specific bundles).
  - Uses default-locale bundle topology as the template for non-default locale writes.
  - Supports logical-line continuation and standard escape/unicode handling during parse/write.

- **JavaScript (JSON / module export object)** *(currently untested)*:
  - Supports multi-file locale bundles and writes based on default-locale file topology.
  - Writes JSON directly and writes JS/TS module files as static `export default` object output.
  - Includes a conservative parser for JS object exports; advanced module syntax support is planned.

### Current Caveat

For Java and JavaScript, topology is currently projected from the default locale when writing. A future policy option is planned to skip parity enforcement for locales that intentionally use a divergent structure.

## Requirements

- Python 3.11 (development and the executable build use it)
- PyQt6
- polib
- babel

## Encoding Support

The application currently supports UTF-8 encoding only, which is essential for proper handling of CJK (Chinese, Japanese, Korean) and other non-Latin character sets. All translation files (PO and MO) are read and written using UTF-8 encoding to ensure compatibility with these languages.

This means that if your project contains PO files with escaped unicode (i.e., \uXXXX format) then they will all appear as invalid unicode at first, until you have saved the PO files once with this application. You should not need to manually fix these, as attempts will be made to fix them automatically. As always, be sure to also update the MO files after saving the PO files, as your encoding will need to be updated for both.

## Directory Structure Support

The application supports both common directory structures for i18n projects:
- `locale/` - The traditional gettext directory structure
- `locales/` - An alternative structure used by some projects

The application will automatically detect which directory structure is being used in your project and adapt accordingly. If both directories exist, it will default to using the `locale/` directory.

## POT Files of Python Projects

The POT file can have any name. Its PO and MO files have the same one: `admin.pot` belongs to
`<locale>/LC_MESSAGES/admin.po` and `admin.mo`. The app looks for POT files in the locale directory,
and in the project root if there are none. New projects get `base.pot`.

If a project has several POT files, the main window shows a selection next to the project type.
Status, editing, writing, compiling and cross-project analysis apply to the selected file; the
choice is saved per project. Bulk project status covers all of them.

To generate one of several POT files, the app needs to know which sources belong to it. Each needs
its own Babel configuration in the project root, named after it: `babel-admin.cfg` for `admin.pot`,
`babel-base.cfg` for `base.pot`. Without it the POT file is not generated, as it would receive the
texts of the whole project. For example, with the sources of `admin.pot` in `admin/`:

```ini
# babel-admin.cfg
[python: admin/**.py]
```

```ini
# babel-base.cfg
[ignore: admin/**]
[python: **.py]
```

To add a POT file, create it empty in the locale directory together with its configuration, check the
status and select it. The project setup opens, since PO files are missing; saving it creates them. Then
use "Sync Base Translations".

## Babel Configuration Support

The application automatically detects and uses `babel.cfg` files for enhanced POT generation. When a `babel.cfg` file is found in your project root, the application will use Babel's configuration to extract translatable strings from multiple file formats beyond just Python files.

### How it works:
1. **Automatic Detection**: The application automatically looks for a `babel.cfg` file in your project root directory
2. **Enhanced Extraction**: When found, Babel's configuration is used to extract strings from all file types specified in the config
3. **Fallback**: If no `babel.cfg` file is found, the application falls back to the default Python-only extraction method
4. **Configuration**: You can also manually specify a custom path to a `babel.cfg` file through project settings

### Example babel.cfg file:
```ini
[extractors]
*.py = python
*.js = javascript
*.html = html
*.xml = xml
*.json = json

[javascript:extract_from_file]
*.js = i18n.tr
*.js = gettext

[html:extract_from_file]
*.html = i18n.tr
*.html = gettext
```

This allows you to extract translatable strings from JavaScript, HTML, XML, JSON, and other file formats in addition to Python files.

A complete example `babel.cfg` file is provided as `babel.cfg.example` in the project root.

# Limitations

The PyQt6 library may not be well-supported on all OS, I use Windows for this project and have not experienced any issues but on OS X it may fail to load. At some point I plan to enable a version for OS X.


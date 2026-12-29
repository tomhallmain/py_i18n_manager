"""Environment and projects for tests that run ``cli.py``. Imports nothing from the app."""

import json
import site

HEADER = 'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'


def user_folders(home, temp):
    """Variables that place all folders of the user in *home*, and temporary files in *temp*."""
    names = (
        "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
    )
    return {
        **dict.fromkeys(names, str(home)),
        **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temp)),
        "PYTHONDONTWRITEBYTECODE": "1",
        # Packages installed with ``pip install --user`` are found through the home directory.
        "PYTHONUSERBASE": site.getuserbase(),
    }


def entry(msgid, msgstr=""):
    return f"msgid {json.dumps(msgid)}\nmsgstr {json.dumps(msgstr, ensure_ascii=False)}\n\n"


def gettext_project(root, **catalogs):
    """A project whose POT has every msgid used in *catalogs* ({locale: {msgid: msgstr}})."""
    root.mkdir()
    (root / "requirements.txt").write_text("", encoding="utf-8")
    msgids = list(dict.fromkeys(msgid for entries in catalogs.values() for msgid in entries))
    (root / "locale").mkdir()
    (root / "locale" / "base.pot").write_text(HEADER + "".join(map(entry, msgids)), encoding="utf-8")
    for locale, entries in catalogs.items():
        folder = root / "locale" / locale / "LC_MESSAGES"
        folder.mkdir(parents=True)
        text = HEADER + "".join(entry(msgid, msgstr) for msgid, msgstr in entries.items())
        (folder / "base.po").write_text(text, encoding="utf-8")
    return root


def files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

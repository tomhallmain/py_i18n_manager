"""Tests for ``python -m i18n.check`` and ``python -m i18n.check_quality``.

Each runs in a subprocess: the command points the process's user paths elsewhere, and
modules other tests have imported would hide what it loads itself.
"""

import json
import os
import re
import site
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_BLOCKED_IMPORTS_RUNNER = """
import runpy, sys

class _Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("PyQt6", "ui", "lib"):
            raise AssertionError("the command imported " + name)
        return None

sys.meta_path.insert(0, _Block())
sys.path.insert(0, sys.argv.pop(1))
runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)
"""


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    return path


def _run(home, *args, command=("-m", "i18n.check")):
    env = {name: value for name, value in os.environ.items() if not name.startswith("PY_I18N_MANAGER")}
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home), PYTHONDONTWRITEBYTECODE="1")
    # Packages installed with ``pip install --user`` are found through the home directory.
    env["PYTHONUSERBASE"] = site.getuserbase()
    return subprocess.run(
        [sys.executable, *command, *map(str, args)],
        cwd=REPO_ROOT, env=env, capture_output=True, encoding="utf-8", timeout=120,
    )


def _entry(msgid, msgstr=""):
    return f"msgid {json.dumps(msgid)}\nmsgstr {json.dumps(msgstr, ensure_ascii=False)}\n\n"


def _gettext_project(root, **catalogs):
    """A project whose POT has every msgid used in *catalogs* ({locale: {msgid: msgstr}})."""
    header = 'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'
    root.mkdir()
    (root / "requirements.txt").write_text("", encoding="utf-8")
    msgids = list(dict.fromkeys(msgid for entries in catalogs.values() for msgid in entries))
    (root / "locale").mkdir()
    (root / "locale" / "base.pot").write_text(header + "".join(map(_entry, msgids)), encoding="utf-8")
    for locale, entries in catalogs.items():
        folder = root / "locale" / locale / "LC_MESSAGES"
        folder.mkdir(parents=True)
        text = header + "".join(_entry(msgid, msgstr) for msgid, msgstr in entries.items())
        (folder / "base.po").write_text(text, encoding="utf-8")
    return root


def _files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_valid_project_exits_with_0_and_writes_nothing(tmp_path, home):
    project = _gettext_project(tmp_path / "p", de={"Hello {0}": "Hallo {0}"})
    before = _files(project)
    result = _run(home, project)
    assert result.returncode == 0, result.stderr
    assert str(project) in result.stderr
    assert _files(project) == before
    assert list(home.iterdir()) == []


def test_findings_exit_with_1_and_json_is_the_whole_output(tmp_path, home):
    project = _gettext_project(
        tmp_path / "p",
        de={"Hello {0}": "Grüße {1}", "Use --notes": "--Notizen verwenden", "Open": ""},
    )
    result = _run(home, project, "--format", "json")
    assert result.returncode == 1, result.stderr
    data = json.loads(result.stdout)
    assert data["format_version"] == 1
    assert (data["errors"], data["hints"]) == (3, 0)
    found = {(f["check"], f["severity"], f["locale"], f["msgid"], f["text"]) for f in data["findings"]}
    assert found == {
        ("placeholders", "error", "de", "Hello {0}", "Grüße {1}"),
        ("protected_text", "error", "de", "Use --notes", "--Notizen verwenden"),
        ("missing", "error", "de", "Open", ""),
    }


def test_non_breaking_hyphen_in_an_option_is_an_error(tmp_path, home):
    original = "gh (GitHub CLI) is not installed; install it, run `gh auth login`, or pass --no-upload."
    translation = (
        "gh (GitHub CLI) n’est pas installé\u202f; installez\u2011le, "
        "exécutez `gh auth login` ou utilisez {0}upload."
    )
    project = _gettext_project(tmp_path / "p", fr={original: translation.format("--no\u2011")})
    result = _run(home, project, "--format", "json")
    assert result.returncode == 1, result.stderr
    assert [f["check"] for f in json.loads(result.stdout)["findings"]] == ["protected_text"]

    fixed = _gettext_project(tmp_path / "fixed", fr={original: translation.format("--no-")})
    assert _run(home, fixed).returncode == 0


def test_rules_file_applies_and_its_errors_exit_with_2(tmp_path, home):
    project = _gettext_project(tmp_path / "p", de={"Open GitHub": "Git-Hub öffnen"})
    assert _run(home, project).returncode == 0
    rules = project / "locale" / "i18n-rules.toml"
    rules.write_text('protected = ["GitHub"]', encoding="utf-8")
    assert _run(home, project).returncode == 1
    rules.write_text("protected_patterns = ['[']", encoding="utf-8")
    result = _run(home, project)
    assert result.returncode == 2
    assert "protected_patterns[1]" in result.stderr


def test_stale_entries_are_skipped_and_counted(tmp_path, home):
    project = _gettext_project(tmp_path / "p", de={"Open": "Öffnen"})
    with open(project / "locale" / "de" / "LC_MESSAGES" / "base.po", "a", encoding="utf-8") as f:
        f.write(_entry("Use --notes", "--Notizen verwenden"))
    result = _run(home, project)
    assert result.returncode == 0, result.stdout
    # One entry checked, one skipped. The path can contain digits too.
    summary = result.stderr.splitlines()[-1].replace(str(project), "")
    assert re.findall(r"\d+", summary) == ["1", "1"]


def test_untranslated_default_locale_is_not_a_finding(tmp_path, home):
    project = _gettext_project(tmp_path / "p", en={"Hello {0}": ""}, de={"Hello {0}": "Hallo {0}"})
    result = _run(home, project)
    assert result.returncode == 0, result.stdout + result.stderr


def test_locale_option_limits_the_check(tmp_path, home):
    project = _gettext_project(tmp_path / "p", de={"Hello {0}": "Hallo"}, fr={"Hello {0}": "Bonjour {0}"})
    assert _run(home, project, "--locale", "fr").returncode == 0
    assert _run(home, project, "--locale", "de").returncode == 1
    assert _run(home, project, "--locale", "xx").returncode == 2


def test_projects_that_cannot_be_read_exit_with_2(tmp_path, home):
    project = _gettext_project(tmp_path / "p", de={"Hello": "Hallo"})
    (project / "locale" / "base.pot").unlink()
    for path in (project, tmp_path / "absent"):
        result = _run(home, path, "--format", "json")
        assert result.returncode == 2
        assert result.stdout == ""
        assert result.stderr.strip()


def test_unreadable_ruby_file_exits_with_2(tmp_path, home):
    locales = tmp_path / "r" / "config" / "locales"
    locales.mkdir(parents=True)
    (tmp_path / "r" / "Gemfile").write_text("", encoding="utf-8")
    (locales / "en.yml").write_text('en:\n  hello: "Hello %{name}"\n', encoding="utf-8")
    (locales / "de.yml").write_text('de:\n  hello: "Hallo %{name}"\n', encoding="utf-8")
    assert _run(home, tmp_path / "r").returncode == 0
    (locales / "de.yml").write_text('de:\n  hello: "Hallo\n', encoding="utf-8")
    result = _run(home, tmp_path / "r")
    assert result.returncode == 2
    assert "de.yml" in result.stderr


def test_quality_review_reports_hints_and_marks_stale_entries(tmp_path, home):
    project = _gettext_project(tmp_path / "p", de={"Pass --notes": "--Notizen angeben"})
    with open(project / "locale" / "de" / "LC_MESSAGES" / "base.po", "a", encoding="utf-8") as f:
        f.write(_entry("Use --quiet", "--leise verwenden"))
    before = _files(project)
    command = ("-m", "i18n.check_quality")

    result = _run(home, project, "--format", "json", command=command)
    assert result.returncode == 0, result.stderr
    found = {
        (f["signal"], tuple(f["locales"]), f["msgid"], f["texts"]["de"], f["stale"])
        for f in json.loads(result.stdout)["findings"]
    }
    assert found == {
        ("protected_text_changed", ("de",), "Pass --notes", "--Notizen angeben", False),
        ("protected_text_changed", ("de",), "Use --quiet", "--leise verwenden", True),
    }
    assert _files(project) == before
    assert list(home.iterdir()) == []

    result = _run(home, project, "--strict", command=command)
    assert result.returncode == 1, result.stderr
    assert "--leise verwenden" in result.stdout
    assert _run(home, tmp_path / "absent", command=command).returncode == 2


@pytest.mark.parametrize("module", ["i18n.check", "i18n.check_quality"])
def test_imports_no_user_interface(tmp_path, home, module):
    project = _gettext_project(tmp_path / "p", de={"Hello": "Hallo"})
    result = _run(home, REPO_ROOT, module, project, command=("-c", _BLOCKED_IMPORTS_RUNNER))
    assert result.returncode == 0, result.stderr


def test_several_pot_files_need_a_choice(tmp_path, home):
    project = _gettext_project(tmp_path / "p", de={"Hello {0}": "Hallo {0}"})
    locale = project / "locale"
    (locale / "admin.pot").write_bytes((locale / "base.pot").read_bytes())
    broken = (locale / "de" / "LC_MESSAGES" / "base.po").read_text(encoding="utf-8").replace("Hallo {0}", "Hallo")
    (locale / "de" / "LC_MESSAGES" / "admin.po").write_text(broken, encoding="utf-8")

    unchosen = _run(home, project)
    assert unchosen.returncode == 2
    assert "admin, base" in unchosen.stderr
    assert _run(home, project, "--pot", "base").returncode == 0
    assert _run(home, project, "--pot", "admin").returncode == 1
    assert _run(home, project, "--pot", "other").returncode == 2

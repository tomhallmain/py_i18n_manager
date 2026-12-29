"""Tests for the commands of ``cli.py`` that only read a project.

Each runs in a subprocess: the command points the process's user paths elsewhere, and
modules other tests have imported would hide what it loads itself. This module imports nothing
from the app, whose loggers open a file in the user's log folder as they load.
"""

import json
import os
import re
import subprocess
import sys

import pytest

from cli_helpers import entry, files, gettext_project, user_folders

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(REPO_ROOT, "cli.py")

_BLOCKED_IMPORTS_RUNNER = """
import runpy, sys

class _Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("PyQt6", "ui", "lib"):
            raise AssertionError("the command imported " + name)
        return None

sys.meta_path.insert(0, _Block())
sys.path.insert(0, sys.argv.pop(1))
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@pytest.fixture
def home(tmp_path):
    """The home folder of the commands; ``temp`` next to it is their folder for temporary files."""
    path = tmp_path / "home"
    path.mkdir()
    (tmp_path / "temp").mkdir()
    return path


def _run(home, *args, command="check", start=(CLI,), cwd=None):
    env = {name: value for name, value in os.environ.items() if not name.startswith("PY_I18N_MANAGER")}
    env.update(user_folders(home, home.parent / "temp"))
    return subprocess.run(
        [sys.executable, *start, command, *map(str, args)],
        cwd=cwd or home, env=env, capture_output=True, encoding="utf-8", timeout=120,
    )


def test_valid_project_exits_with_0_and_writes_nothing(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Hello {0}": "Hallo {0}"})
    before = files(project)
    result = _run(home, project)
    assert result.returncode == 0, result.stderr
    assert str(project) in result.stderr
    assert files(project) == before
    assert list(home.iterdir()) == []


def test_findings_exit_with_1_and_json_is_the_whole_output(tmp_path, home):
    project = gettext_project(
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
    project = gettext_project(tmp_path / "p", fr={original: translation.format("--no\u2011")})
    result = _run(home, project, "--format", "json")
    assert result.returncode == 1, result.stderr
    assert [f["check"] for f in json.loads(result.stdout)["findings"]] == ["protected_text"]

    fixed = gettext_project(tmp_path / "fixed", fr={original: translation.format("--no-")})
    assert _run(home, fixed).returncode == 0


def test_rules_file_applies_and_its_errors_exit_with_2(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Open GitHub": "Git-Hub öffnen"})
    assert _run(home, project).returncode == 0
    rules = project / "locale" / "i18n-rules.toml"
    rules.write_text('protected = ["GitHub"]', encoding="utf-8")
    assert _run(home, project).returncode == 1
    rules.write_text("protected_patterns = ['[']", encoding="utf-8")
    result = _run(home, project)
    assert result.returncode == 2
    assert "protected_patterns[1]" in result.stderr


def test_stale_entries_are_skipped_and_counted(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Open": "Öffnen"})
    with open(project / "locale" / "de" / "LC_MESSAGES" / "base.po", "a", encoding="utf-8") as f:
        f.write(entry("Use --notes", "--Notizen verwenden"))
    result = _run(home, project)
    assert result.returncode == 0, result.stdout
    # One entry checked, one skipped. The path can contain digits too.
    summary = result.stderr.splitlines()[-1].replace(str(project), "")
    assert re.findall(r"\d+", summary) == ["1", "1"]


def test_untranslated_default_locale_is_not_a_finding(tmp_path, home):
    project = gettext_project(tmp_path / "p", en={"Hello {0}": ""}, de={"Hello {0}": "Hallo {0}"})
    result = _run(home, project)
    assert result.returncode == 0, result.stdout + result.stderr


def test_locale_option_limits_the_check(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Hello {0}": "Hallo"}, fr={"Hello {0}": "Bonjour {0}"})
    assert _run(home, project, "--locale", "fr").returncode == 0
    assert _run(home, project, "--locale", "de").returncode == 1
    assert _run(home, project, "--locale", "xx").returncode == 2


def test_projects_that_cannot_be_read_exit_with_2(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Hello": "Hallo"})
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
    project = gettext_project(tmp_path / "p", de={"Pass --notes": "--Notizen angeben"})
    with open(project / "locale" / "de" / "LC_MESSAGES" / "base.po", "a", encoding="utf-8") as f:
        f.write(entry("Use --quiet", "--leise verwenden"))
    before = files(project)
    command = "check-quality"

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
    assert files(project) == before
    assert list(home.iterdir()) == []

    result = _run(home, project, "--strict", command=command)
    assert result.returncode == 1, result.stderr
    assert "--leise verwenden" in result.stdout
    assert _run(home, tmp_path / "absent", command=command).returncode == 2


@pytest.mark.parametrize("command", ["status", "check", "check-quality", "list", "rules", "export"])
def test_imports_no_user_interface_and_writes_nothing(tmp_path, home, command):
    project = gettext_project(tmp_path / "p", de={"Hello": "Hallo"})
    before = files(project)
    result = _run(home, project, command=command, start=("-c", _BLOCKED_IMPORTS_RUNNER, REPO_ROOT, CLI))
    assert result.returncode == 0, result.stderr
    assert result.stdout
    assert files(project) == before
    assert list(home.iterdir()) == []


def test_several_pot_files_need_a_choice(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Hello {0}": "Hallo {0}"})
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


def _two_pot_project(root):
    project = gettext_project(root, de={"Hello": "Hallo", "Open": ""})
    locale = project / "locale"
    (locale / "admin.pot").write_bytes((locale / "base.pot").read_bytes())
    (locale / "de" / "LC_MESSAGES" / "admin.po").write_text(entry("Hello", "Hallo"), encoding="utf-8")
    return project


def _json(result):
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _add_fuzzy(project, msgid, msgstr):
    for name, text in (
        ("base.pot", entry(msgid)), ("de/LC_MESSAGES/base.po", "#, fuzzy\n" + entry(msgid, msgstr)),
    ):
        with open(project / "locale" / name, "a", encoding="utf-8") as f:
            f.write(text)


def test_relative_project_path_counts_from_the_current_directory(tmp_path, home):
    gettext_project(tmp_path / "p", de={"Hello": "Hallo"})
    assert _run(home, "p", cwd=tmp_path).returncode == 0


def test_status_counts_the_states_per_locale(tmp_path, home):
    project = gettext_project(
        tmp_path / "p", de={"Hello": "Hallo", "Open": ""}, fr={"Hello": "Bonjour", "Open": "Ouvrir"},
    )
    _add_fuzzy(project, "Close", "Schließen")
    status = _json(_run(home, project, "--format", "json", command="status"))
    assert (status["type"], status["default_locale"], status["pot"]) == ("python", "en", "base")
    assert (status["entries"], status["stale"], status["rules_file"]) == (3, 0, None)
    assert status["locales"] == {
        "de": {"translated": 1, "missing": 1, "fuzzy": 1},
        "fr": {"translated": 2, "missing": 1, "fuzzy": 0},
    }
    assert _run(home, project, command="status").returncode == 0


def test_status_names_the_pot_files_without_a_choice(tmp_path, home):
    project = _two_pot_project(tmp_path / "p")
    status = _json(_run(home, project, "--format", "json", command="status"))
    assert (status["pot_files"], status["pot"], status["locales"]) == (["admin", "base"], None, None)
    assert "admin, base" in _run(home, project, command="status").stdout
    status = _json(_run(home, project, "--format", "json", "--pot", "admin", command="status"))
    assert (status["pot"], status["locales"]["de"]["missing"]) == ("admin", 1)


def test_list_filters_and_limits(tmp_path, home):
    project = gettext_project(
        tmp_path / "p", de={"Hello": "Hallo", "Open": "", "Close": ""}, fr={"Hello": "", "Open": "Ouvrir"},
    )

    def entries(*options):
        data = _json(_run(home, project, "--format", "json", *options, command="list"))
        return data["total"], {e["msgid"]: e["translations"] for e in data["entries"]}

    assert entries("--state", "missing", "--locale", "de") == (2, {
        "Open": {"de": {"text": "", "state": "missing"}},
        "Close": {"de": {"text": "", "state": "missing"}},
    })
    assert entries("--search", "OUVR") == (1, {
        "Open": {"de": {"text": "", "state": "missing"}, "fr": {"text": "Ouvrir", "state": "translated"}},
    })
    total, page = entries("--limit", "1", "--offset", "1")
    assert (total, list(page)) == (3, ["Open"])
    assert entries("--limit", "0") == (3, {})
    assert entries("--search=--open") == (0, {})
    assert _run(home, project, "--limit", "-1", command="list").returncode == 2
    assert _run(home, project, "--locale", "xx", command="list").returncode == 2


def test_rules_are_given_as_written(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Hello": "Hallo"})
    assert _json(_run(home, project, "--format", "json", command="rules"))["rules"] == {}
    path = project / "locale" / "i18n-rules.toml"
    path.write_text('protected = ["GitHub"]\n[[terms]]\nsource = "release"\nde = "Release"\n', encoding="utf-8")
    data = _json(_run(home, project, "--format", "json", command="rules"))
    assert data["rules_file"] == str(path)
    assert data["rules"] == {"protected": ["GitHub"], "terms": [{"source": "release", "de": "Release"}]}
    path.write_text("unknown = 1", encoding="utf-8")
    result = _run(home, project, command="rules")
    assert (result.returncode, result.stdout) == (2, "")


def test_export_writes_a_correction_list(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Hello": "Grüße", "Two\nlines": ""}, fr={"Hello": "Bonjour"})
    expected = (
        "locale\tmsgctxt\tmsgid\tcurrent\tproposed\tseverity\tnote\n"
        "de\t\tHello\tGrüße\t\t\t\n"
        "de\t\tTwo\\nlines\t\t\t\t\n"
    )
    target = tmp_path / "list.tsv"
    result = _run(home, project, "--locale", "de", "--output", target, command="export")
    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert target.read_bytes() == expected.encode("utf-8")
    assert _run(home, project, "--locale", "de", command="export").stdout == expected


def test_app_settings_apply_only_on_request_and_stay_unchanged(tmp_path, home):
    project = _two_pot_project(tmp_path / "p")
    settings = home / ".i18n_manager" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({
        "project_settings": {str(project): {"pot_domain": "admin", "default_locale": "fr"}},
    }), encoding="utf-8")
    before = files(home)

    def status(*options):
        data = _json(_run(home, project, "--format", "json", *options, command="status"))
        return data["pot"], data["default_locale"]

    assert status() == (None, "en")
    assert status("--app-settings") == ("admin", "fr")
    assert status("--app-settings", "--pot", "base", "--default-locale", "en") == ("base", "en")
    assert _run(home, project, "--app-settings", command="check").returncode == 1
    assert files(home) == before
    # The copy can contain an API key, so none may stay behind.
    assert list((tmp_path / "temp").iterdir()) == []


def test_files_outside_of_the_given_folder_are_refused(tmp_path, home):
    project = gettext_project(tmp_path / "p", de={"Hello": "Hallo"})
    assert _run(home, project, "--inside", tmp_path).returncode == 0
    assert _run(home, project, "--inside", tmp_path / "other", "--inside", project).returncode == 0
    result = _run(home, project, "--inside", tmp_path / "other")
    assert (result.returncode, result.stdout) == (2, "")


def test_server_needs_a_folder_and_the_sdk(tmp_path, home):
    assert _run(home, command="mcp").returncode == 2
    assert _run(home, "--root", tmp_path / "absent", command="mcp").returncode == 2
    without_sdk = "import runpy, sys; sys.modules['mcp'] = None; sys.path.insert(0, sys.argv.pop(1)); " \
        "sys.argv.pop(0); runpy.run_path(sys.argv[0], run_name='__main__')"
    result = _run(home, "--root", tmp_path, command="mcp", start=("-c", without_sdk, REPO_ROOT, CLI))
    assert (result.returncode, result.stdout) == (2, "")
    assert "requirements-mcp.txt" in result.stderr


def test_status_of_a_rails_project_with_python_files(tmp_path, home):
    project = tmp_path / "r"
    for name, text in {
        "Gemfile": "", "requirements.txt": "", "node_modules/gyp/main.py": "",
        "config/locales/en.yml": "en:\n  hello: Hello\n  open: Open\n",
        "config/locales/de.yml": "de:\n  hello: Hallo\n",
    }.items():
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(text, encoding="utf-8")
    status = _json(_run(home, project, "--format", "json", command="status"))
    assert (status["type"], status["pot_files"], status["entries"]) == ("ruby", [], 2)
    assert status["locales"] == {"de": {"translated": 1, "missing": 1, "fuzzy": 0}}

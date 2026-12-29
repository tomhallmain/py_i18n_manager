"""Tests for the commands of ``cli.py`` that write to a project. Each runs in a subprocess."""

import json
import os
import subprocess
import sys

import pytest

from cli_helpers import entry, files, gettext_project, user_folders

CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cli.py")
COLUMNS = ("locale", "msgctxt", "msgid", "current", "proposed")


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    (tmp_path / "temp").mkdir()
    return path


@pytest.fixture
def run(home):
    def run(command, *args, stdin="", **variables):
        env = {name: value for name, value in os.environ.items() if not name.startswith("PY_I18N_MANAGER")}
        env.update(user_folders(home, home.parent / "temp"), **variables)
        return subprocess.run(
            [sys.executable, CLI, command, *map(str, args)],
            cwd=home, env=env, input=stdin, capture_output=True, encoding="utf-8", timeout=120,
        )

    return run


def _json(result, exit_code=0):
    assert result.returncode == exit_code, result.stderr
    return json.loads(result.stdout)


def _rows(*rows):
    return [dict(zip(COLUMNS, row)) for row in rows]


def _tsv(*rows):
    return "".join("\t".join(row) + "\n" for row in (COLUMNS, *rows))


def _po(project, locale="de"):
    return project / "locale" / locale / "LC_MESSAGES" / "base.po"


def _changed(before, project):
    after = files(project)
    return {path.as_posix() for path in {*before, *after} if before.get(path) != after.get(path)}


def _add_plural(project):
    with open(_po(project), "a", encoding="utf-8") as f:
        f.write('msgid "{0} file"\nmsgid_plural "{0} files"\nmsgstr[0] "{0} Datei"\nmsgstr[1] "{0} Dateien"\n')


PROPOSALS = (
    ("de", "", "Open", "", "Öffnen"),
    ("de", "", "Hello {0}", "Hallo {0}", "Guten Tag"),
    ("de", "", "Save", "Sichern", "Abspeichern"),
    ("de", "", "Close", "Schließen", "Schließen"),
    ("de", "", "Absent", "", "Fehlt"),
    ("xx", "", "Open", "", "?"),
)


@pytest.fixture
def project(tmp_path):
    return gettext_project(
        tmp_path / "p",
        de={"Hello {0}": "Hallo {0}", "Open": "", "Save": "Speichern", "Close": "Schließen"},
        fr={"Hello {0}": "Bonjour {0}"},
    )


def test_apply_enters_only_matching_and_correct_proposals(tmp_path, project, run):
    corrections = tmp_path / "list.tsv"
    corrections.write_text(_tsv(*PROPOSALS, ("de", "", "incomplete")), encoding="utf-8")
    before = files(project)

    dry = _json(run("apply", project, corrections, "--dry-run", "--format", "json"), 1)
    assert (dry["applied"], dry["changed_files"], files(project)) == (0, [], before)

    result = _json(run("apply", project, corrections, "--format", "json"), 1)
    assert [row["status"] for row in result["rows"]] == [
        "applied", "check_failed", "differs", "done", "unknown_message", "unknown_locale",
    ]
    assert dry["rows"] == result["rows"]
    assert result["rows"][2]["catalog_text"] == "Speichern"
    assert [line["line"] for line in result["unreadable_lines"]] == [8]
    assert result["applied"] == 1
    assert result["changed_files"] == [str(_po(project))]
    assert _changed(before, project) == {"locale/de/LC_MESSAGES/base.po"}
    text = _po(project).read_text(encoding="utf-8")
    assert "Öffnen" in text and "Hallo {0}" in text and "Speichern" in text


def test_apply_takes_json_from_standard_input(project, run):
    rows = [{k: v for k, v in row.items() if k != "msgctxt"} for row in _rows(*PROPOSALS[:2])]
    options = ("--input-format", "json", "--format", "json", "--include-failed")
    result = _json(run("apply", project, "-", *options, stdin=json.dumps(rows)))
    assert result["applied"] == 2
    assert "Guten Tag" in _po(project).read_text(encoding="utf-8")
    before = files(project)
    number_as_text = [{**rows[0], "msgid": 1}]
    for content in ("{", "{}", '["x"]', '[{"locale": "de"}]', json.dumps(number_as_text)):
        failed = run("apply", project, "-", *options, stdin=content)
        assert (failed.returncode, failed.stdout) == (2, ""), content
    assert files(project) == before


def test_files_with_plural_forms_need_an_option(project, run):
    _add_plural(project)
    before = files(project)
    corrections = _tsv(PROPOSALS[0])
    for command, *args in (("write", project), ("apply", project, "-"), ("apply", project, "-", "--dry-run")):
        result = run(command, *args, stdin=corrections)
        assert (result.returncode, result.stdout) == (2, "")
        assert "--allow-plural-files" in result.stderr
    assert files(project) == before
    assert run("apply", project, "-", "--allow-plural-files", stdin=corrections).returncode == 0
    assert "Öffnen" in _po(project).read_text(encoding="utf-8")


def test_write_brings_locale_files_in_line_with_the_base(project, run):
    with open(_po(project), "a", encoding="utf-8") as f:
        f.write(entry("Stale", "Veraltet"))
    before = files(project)
    result = _json(run("write", project, "--locale", "fr", "--format", "json"))
    assert result["changed_files"] == [str(_po(project, "fr"))]
    assert _changed(before, project) == {"locale/fr/LC_MESSAGES/base.po"}
    assert 'msgid "Save"' in _po(project, "fr").read_text(encoding="utf-8")

    assert _json(run("write", project, "--format", "json"))["changed_files"] == [str(_po(project))]
    text = _po(project).read_text(encoding="utf-8")
    assert "Stale" not in text and "Speichern" in text
    assert _json(run("write", project, "--format", "json"))["changed_files"] == []


def test_nothing_is_written_without_a_base_or_with_invalid_rules(project, run):
    rules = project / "locale" / "i18n-rules.toml"
    rules.write_text("unknown = 1", encoding="utf-8")
    before = files(project)
    assert run("write", project).returncode == 2
    assert run("apply", project, "-", stdin=_tsv(PROPOSALS[0])).returncode == 2
    assert files(project) == before
    rules.unlink()
    pot = project / "locale" / "base.pot"
    pot.write_text(pot.read_text(encoding="utf-8").split("\n\n")[0] + "\n", encoding="utf-8")
    before = files(project)
    assert run("write", project).returncode == 2
    assert files(project) == before


def test_compile_creates_the_catalogs(project, run):
    before = files(project)
    result = _json(run("compile", project, "--locale", "de", "--format", "json"))
    assert result["changed_files"] == [str(_po(project).with_suffix(".mo"))]
    assert _changed(before, project) == {"locale/de/LC_MESSAGES/base.mo"}
    assert _json(run("compile", project, "--locale", "de", "--format", "json"))["changed_files"] == []


def test_sync_base_uses_the_settings_of_the_app(project, home, run):
    (project / "main.py").write_text('_("From the sources")\n', encoding="utf-8")
    config = home / ".i18n_manager" / "configs" / "user_config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"intro_details": {"default_application_name": "Testname"}}), encoding="utf-8")
    before, home_before = files(project), files(home)
    result = _json(run("sync-base", project, "--format", "json"))
    pot = project / "locale" / "base.pot"
    assert result["changed_files"] == [str(pot)]
    assert _changed(before, project) == {"locale/base.pot"}
    text = pot.read_text(encoding="utf-8")
    assert "Testname" in text and "From the sources" in text
    assert files(home) == home_before


def test_bundler_gets_the_environment_of_the_user(tmp_path, home, run):
    project = tmp_path / "r"
    (project / "config" / "locales").mkdir(parents=True)
    (project / "Gemfile").write_text("", encoding="utf-8")
    (project / "config" / "locales" / "en.yml").write_text("en:\n  hello: Hello\n", encoding="utf-8")
    record = tmp_path / "record.json"
    script = tmp_path / "bundle.py"
    script.write_text(
        "import json, os, pathlib\n"
        f"pathlib.Path({str(record)!r}).write_text(json.dumps([os.environ['HOME'], os.environ['APPDATA']]))\n"
        "raise SystemExit(1)\n", encoding="utf-8",
    )
    if sys.platform == "win32":
        bundle = tmp_path / "bundle.cmd"
        bundle.write_text(f'@"{sys.executable}" "{script}"\n', encoding="utf-8")
    else:
        bundle = tmp_path / "bundle"
        bundle.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}"\n', encoding="utf-8")
        bundle.chmod(0o755)
    result = run("sync-base", project, I18N_MANAGER_BUNDLE=str(bundle))
    assert (result.returncode, result.stdout) == (2, "")
    assert json.loads(record.read_text()) == [str(home), str(home)]


def _link(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symlinks are not available")


@pytest.mark.parametrize("linked", ["locale/de/LC_MESSAGES/base.mo", "locale/it"])
def test_links_do_not_lead_a_write_out_of_the_given_folder(tmp_path, project, run, linked):
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "target"
    if linked.endswith("it"):
        target.mkdir()
    else:
        target.write_bytes(b"x")
    _link(project / linked, target)
    before, outside_before = files(project), files(outside)
    for command in ("write", "compile", "sync-base"):
        assert run(command, project, "--inside", project).returncode == 2
    assert (files(project), files(outside)) == (before, outside_before)

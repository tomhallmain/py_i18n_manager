"""Tests for the MCP server. Its commands run as real child processes."""

import json
import os
import subprocess
import sys
import threading

import pytest

pytest.importorskip("mcp.server.mcpserver", reason="needs requirements-mcp.txt")

import anyio
from mcp import Client

from cli_helpers import files, gettext_project, user_folders
from mcp_server import commands
from mcp_server.server import create_server

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = {"project_status", "check_translations", "review_quality", "list_entries", "project_rules"}
WRITE_TOOLS = {"apply_translations", "write_locale_files", "compile_catalogs"}
WRITING = {"allow_write": True}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The home folder of the commands, which inherit the environment."""
    path = tmp_path / "home"
    path.mkdir()
    (tmp_path / "temp").mkdir()
    for name in [name for name in os.environ if name.startswith("PY_I18N_MANAGER")]:
        monkeypatch.delenv(name)
    for name, value in user_folders(path, tmp_path / "temp").items():
        monkeypatch.setenv(name, value)
    return path


@pytest.fixture
def root(tmp_path, home):
    path = tmp_path / "root"
    path.mkdir()
    return path


def _with_client(root, action, **options):
    async def run():
        async with Client(create_server([str(root)], **options)) as client:
            return await action(client)

    return anyio.run(run)


def _call(root, tool, project, options=None, **arguments):
    result = _with_client(
        root, lambda client: client.call_tool(tool, {"project": str(project), **arguments}), **(options or {})
    )
    assert not result.is_error, result.content
    return result.structured_content


def _error(root, tool, project, options=None, **arguments):
    result = _with_client(
        root, lambda client: client.call_tool(tool, {"project": str(project), **arguments}), **(options or {})
    )
    assert result.is_error
    return result.content[0].text


@pytest.mark.parametrize("options, more", [
    ({}, set()),
    ({"allow_write": True}, WRITE_TOOLS),
    ({"allow_sync": True}, {"sync_base"}),
    ({"allow_write": True, "allow_sync": True}, WRITE_TOOLS | {"sync_base"}),
])
def test_offers_only_the_allowed_tools(root, options, more):
    tools = {tool.name: tool for tool in _with_client(root, lambda client: client.list_tools(), **options).tools}
    assert set(tools) == TOOLS | more
    for name, tool in tools.items():
        assert tool.annotations.read_only_hint == (name in TOOLS)
        assert tool.description and tool.output_schema


def test_tools_return_the_results_of_the_commands(root, home):
    project = gettext_project(root / "p", de={"Hello {0}": "Grüße {1}", "Pass --notes": "--Notizen angeben", "Open": ""})
    (project / "locale" / "i18n-rules.toml").write_text('protected = ["GitHub"]', encoding="utf-8")
    before = files(project)

    status = _call(root, "project_status", project)
    assert (status["type"], status["pot"], status["entries"]) == ("python", "base", 3)
    assert status["locales"] == {"de": {"translated": 2, "missing": 1, "fuzzy": 0}}

    found = _call(root, "check_translations", project, limit=1, offset=1)
    assert (found["total"], found["errors"], len(found["findings"])) == (3, 3, 1)
    checks = _call(root, "check_translations", project)["findings"]
    assert {(f["check"], f["msgid"]) for f in checks} == {
        ("placeholders", "Hello {0}"), ("protected_text", "Pass --notes"), ("missing", "Open"),
    }
    # In English, whatever the user's language is.
    assert "Missing" in {f["description"] for f in checks}

    quality = _call(root, "review_quality", project, locales=["de"])
    assert "protected_text_changed" in {f["signal"] for f in quality["findings"]}

    missing = _call(root, "list_entries", project, state="missing", locales=["de"])
    assert [(e["msgid"], e["translations"]["de"]["state"]) for e in missing["entries"]] == [("Open", "missing")]
    assert _call(root, "list_entries", project, search="GRÜSSE")["total"] == 1

    assert _call(root, "project_rules", project)["rules"] == {"protected": ["GitHub"]}
    assert files(project) == before
    assert list(home.iterdir()) == []
    assert list((home.parent / "temp").iterdir()) == []


def test_a_value_does_not_become_an_option(root):
    project = gettext_project(root / "p", de={"Hello": "Hallo"})
    assert _call(root, "list_entries", project, search="--help")["total"] == 0
    assert "--app-settings" in _error(root, "project_status", project, pot="--app-settings")


def test_projects_outside_of_the_roots_are_refused(root, tmp_path):
    outside = gettext_project(tmp_path / "outside", de={"Hello": "Hallo"})
    gettext_project(tmp_path / "root2", de={"Hello": "Hallo"})
    for path in (outside, root / ".." / "outside", tmp_path / "root2"):
        assert "Outside" in _error(root, "project_status", path)
    assert "absolute" in _error(root, "project_status", "outside")
    assert "does not exist" in _error(root, "project_status", root / "absent")


def _link(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symlinks are not available")


@pytest.mark.parametrize("linked", [".", "locale", "locale/base.pot", "locale/de/LC_MESSAGES/base.po"])
def test_links_out_of_the_roots_are_refused(root, tmp_path, linked):
    outside = gettext_project(tmp_path / "outside", de={"Hello": "Geheim"})
    project = root / "p"
    if linked == ".":
        _link(project, outside)
    else:
        gettext_project(project, de={"Hello": "Hallo"})
        target = project / linked
        target.rename(tmp_path / "removed")
        _link(target, outside / linked)
    for tool in ("list_entries", "check_translations"):
        assert "Geheim" not in _error(root, tool, project)


def test_app_settings_are_used_on_request(root, home):
    project = gettext_project(root / "p", de={"Hello": "Hallo"}, fr={"Hello": "Bonjour"})
    settings = home / ".i18n_manager" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"project_settings": {str(project): {"default_locale": "fr"}}}), encoding="utf-8")
    assert _call(root, "project_status", project)["default_locale"] == "en"
    assert _call(root, "project_status", project, {"app_settings": True})["default_locale"] == "fr"


def _po(project):
    return project / "locale" / "de" / "LC_MESSAGES" / "base.po"


def _proposal(msgid, current, proposed):
    return {"locale": "de", "msgid": msgid, "current": current, "proposed": proposed}


def test_applies_and_compiles_translations(root):
    project = gettext_project(root / "p", de={"Hello {0}": "Hallo {0}", "Open": "", "Save": "Speichern"})
    before = files(project)
    proposals = [
        _proposal("Open", "", "Öffnen"), _proposal("Hello {0}", "Hallo {0}", "Hi"), _proposal("Save", "?", "Sichern"),
    ]
    dry = _call(root, "apply_translations", project, WRITING, translations=proposals, dry_run=True)
    assert (dry["dry_run"], dry["applied"], files(project)) == (True, 0, before)

    result = _call(root, "apply_translations", project, WRITING, translations=proposals)
    assert [row["status"] for row in result["rows"]] == ["applied", "check_failed", "differs"]
    assert (result["applied"], result["changed_files"]) == (1, [str(_po(project))])
    assert "Öffnen" in _po(project).read_text(encoding="utf-8")

    compiled = _call(root, "compile_catalogs", project, WRITING)
    assert compiled["changed_files"] == [str(_po(project).with_suffix(".mo"))]


def test_simultaneous_writes_do_not_lose_translations(root):
    msgids = ["Open", "Save", "Close"]
    project = gettext_project(root / "p", de=dict.fromkeys(msgids, ""))

    async def apply_all(client):
        async with anyio.create_task_group() as tasks:
            for msgid in msgids:
                tasks.start_soon(client.call_tool, "apply_translations", {
                    "project": str(project), "translations": [_proposal(msgid, "", f"{msgid} auf Deutsch")],
                })

    _with_client(root, apply_all, **WRITING)
    text = _po(project).read_text(encoding="utf-8")
    assert all(f"{msgid} auf Deutsch" in text for msgid in msgids)


def test_a_cancelled_write_is_finished(root):
    project = gettext_project(root / "p", de={"Hello": "Hallo"}, fr={"Hello": "Bonjour", "Open": "Ouvrir"})

    async def run():
        with anyio.move_on_after(0.01):
            await commands.run_command("write", ["--", str(project)], timeout=None, finish=True)

    anyio.run(run)
    assert 'msgid "Open"' in _po(project).read_text(encoding="utf-8")


def test_write_and_sync(root):
    project = gettext_project(root / "p", de={"Hello": "Hallo"})
    (project / "main.py").write_text('_("Hello")\n_("From the sources")\n', encoding="utf-8")
    synced = _call(root, "sync_base", project, {"allow_sync": True})
    assert synced["changed_files"] == [str(project / "locale" / "base.pot")]
    written = _call(root, "write_locale_files", project, WRITING, locales=["de"])
    assert written["changed_files"] == [str(_po(project))]
    assert "From the sources" in _po(project).read_text(encoding="utf-8")


def test_refuses_writes_to_plural_files_and_outside_of_the_roots(root, tmp_path):
    outside = gettext_project(tmp_path / "outside", de={"Hello": "Hallo", "Open": ""})
    before = files(outside)
    proposals = [_proposal("Open", "", "Öffnen")]
    assert "Outside" in _error(root, "apply_translations", outside, WRITING, translations=proposals)
    assert "Outside" in _error(root, "write_locale_files", outside, WRITING)
    assert "Outside" in _error(root, "sync_base", outside, {"allow_sync": True})
    assert files(outside) == before

    project = gettext_project(root / "p", de={"Hello": "Hallo", "Open": ""})
    with open(_po(project), "a", encoding="utf-8") as f:
        f.write('msgid "file"\nmsgid_plural "files"\nmsgstr[0] "Datei"\nmsgstr[1] "Dateien"\n')
    before = files(project)
    assert "plural" in _error(root, "apply_translations", project, WRITING, translations=proposals)
    assert files(project) == before


def test_a_command_that_takes_too_long_is_ended(root):
    project = gettext_project(root / "p", de={"Hello": "Hallo"})

    async def run():
        await commands.run_command("status", ["--", str(project)], timeout=0.01)

    with pytest.raises(commands.CommandFailed):
        anyio.run(run)


def test_serves_the_protocol_on_standard_output(root):
    process = subprocess.Popen(
        [sys.executable, os.path.join(REPO_ROOT, "cli.py"), "mcp", "--root", str(root)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
    )
    timer = threading.Timer(60, process.kill)
    timer.start()
    try:
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
        }}) + "\n")
        process.stdin.flush()
        answer = json.loads(process.stdout.readline())
        assert (answer["id"], answer["result"]["serverInfo"]["name"]) == (1, "i18n-translation-manager")
        process.stdin.close()
        assert process.stdout.read() == ""
        assert process.wait() == 0
    finally:
        timer.cancel()
        process.kill()
        process.wait()

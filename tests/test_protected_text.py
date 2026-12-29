"""Tests for :mod:`i18n.protected_text`."""

import re

import pytest

from i18n.protected_text import find_protected_spans, keeps_protected_text, remove_protected_text


def _protected(text):
    return [text[start:end] for start, end in find_protected_spans(text)]


@pytest.mark.parametrize("text, expected", [
    ("Use --no-build here", ["--no-build"]),
    ("Run `git status` first", ["`git status`"]),
    ('Set EDITOR="code --wait"', ['EDITOR="code --wait"']),
    ("See [tool.app] in config/app.toml.", ["[tool.app]", "config/app.toml"]),
    ("Set $HOME or MY_PATH", ["$HOME", "MY_PATH"]),
    ("Run `app --notes MY_FILE`", ["`app --notes MY_FILE`"]),
])
def test_protected_parts(text, expected):
    assert _protected(text) == expected


@pytest.mark.parametrize("text", [
    "A word [optional] in brackets",
    "Text -- with a dash",
    '<a title="Open the file">',
    "{MY_NAME} and %(MY_NAME)s",
    "TSV files (*.tsv)",
    "Version 1.2, e.g. today",
    "OK or CSV",
    "",
])
def test_ordinary_text_is_not_protected(text):
    assert _protected(text) == []


@pytest.mark.parametrize("original, translation, expected", [
    ("Use --notes", "Verwenden Sie --notes", True),
    ("Use --notes", "Verwenden Sie --Notizen", False),
    ("Use --no-build", "Verwenden Sie --no\u2011build", False),
    ("Use --no or --no-build", "--no-build oder --no", True),
    ("Use --no or --no-build", "--no-build", False),
    ("Open base.pot", "base.pot-Datei öffnen", True),
    ("Open base.pot", "base.potファイルを開く", True),
    ('EDITOR="code --wait"', 'EDITOR=\\"code --wait\\"', False),
    ("Use the option", "Verwenden Sie --notes", True),
])
def test_keeps_protected_text(original, translation, expected):
    assert keeps_protected_text(original, translation) is expected


def test_extra_patterns():
    patterns = [re.compile("GitHub"), re.compile("x*")]
    assert keeps_protected_text("Open GitHub", "GitHub öffnen", patterns)
    assert not keeps_protected_text("Open GitHub", "Гитхаб", patterns)
    assert keeps_protected_text("Open GitHub", "Гитхаб")
    assert "GitHub" not in remove_protected_text("Open GitHub", "Открыть GitHub", patterns)


def test_remove_protected_text_leaves_the_rest():
    original = 'Set EDITOR="code" first'
    assert '"' not in remove_protected_text(original, 'Setzen Sie EDITOR="code"')
    assert remove_protected_text(original, "Hallo „Welt“") == "Hallo „Welt“"

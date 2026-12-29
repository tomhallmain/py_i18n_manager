"""Tests for the format of correction lists."""

import pytest

from i18n.correction_list import COLUMNS, SOURCE_COLUMN, catalog_rows, escape_field, format_rows, unescape_field
from i18n.translation_group import TranslationGroup


def _catalog(*entries):
    """entries: (msgid, values, constructor arguments)"""
    groups = {}
    for msgid, values, kwargs in entries:
        group = TranslationGroup(msgid, **{"is_in_base": True, **kwargs})
        for locale, text in values.items():
            group.add_translation(locale, text)
        groups[group.key] = group
    return groups


def _parse(content):
    header, *lines = content.removesuffix("\n").split("\n")
    names = header.split("\t")
    return [dict(zip(names, map(unescape_field, line.split("\t")), strict=True)) for line in lines]


@pytest.mark.parametrize("text, escaped", [
    ("", ""),
    ("a\tb\r\nc", r"a\tb\r\nc"),
    (r"C:\new\table", r"C:\\new\\table"),
    ("\\\n", r"\\\n"),
    (" \"x\" \u2028 é ", " \"x\" \u2028 é "),
])
def test_escaping_is_reversible(text, escaped):
    assert escape_field(text) == escaped
    assert unescape_field(escaped) == text


@pytest.mark.parametrize("field", [r"C:\x", "end\\", "\\\\\\"])
def test_unknown_escape_is_an_error(field):
    with pytest.raises(ValueError):
        unescape_field(field)


def test_catalog_is_exported_unchanged():
    long_text = " x\t" * 200 + "\n"
    translations = _catalog(
        ("Path", {"en": "Path", "de": "C:\\new\n\u2028", "fr": r"caf\u00e9"}, {}),
        ("Open", {"de": long_text}, {"context": "menu"}),
        ("Old", {"de": "Alt"}, {"is_in_base": False}),
    )
    content = format_rows(catalog_rows(translations, ["de", "fr"], "en"))
    rows = _parse(content)
    assert content.split("\n")[0] == "\t".join(COLUMNS)
    assert [(r["locale"], r["msgctxt"], r["msgid"], r["current"]) for r in rows] == [
        ("de", "", "Path", "C:\\new\n\u2028"),
        ("fr", "", "Path", r"caf\u00e9"),
        ("de", "menu", "Open", long_text),
        ("fr", "menu", "Open", ""),
    ]
    assert not any(r["proposed"] or r["severity"] or r["note"] for r in rows)


def test_source_column_only_if_keys_are_not_the_source_text():
    translations = _catalog(("views.title", {"en": "Title", "de": "Titel"}, {}))
    row, = _parse(format_rows(catalog_rows(translations, ["de"], "en")))
    assert row[SOURCE_COLUMN] == "Title"

    translations = _catalog(("Title", {"en": "", "de": "Titel"}, {}))
    assert SOURCE_COLUMN not in format_rows(catalog_rows(translations, ["de"], "en"))


def test_list_values_are_exported_as_text():
    translations = _catalog(("days", {"en": ["Mon", "Tue"], "de": ["Mo", "Di"]}, {}))
    row, = _parse(format_rows(catalog_rows(translations, ["de"], "en")))
    assert (row["current"], row[SOURCE_COLUMN]) == ("Mo\nDi", "Mon\nTue")

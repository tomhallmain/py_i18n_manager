"""Tests for the format of correction lists."""

import pytest

from i18n.correction_list import (
    COLUMNS, SOURCE_COLUMN, CorrectionListError, CorrectionStatus, catalog_rows, compare_rows, escape_field,
    format_rows, read_rows, rows_not_applied, unescape_field,
)
from i18n.translation_checks import AnswerChecker
from i18n.translation_group import TranslationGroup, TranslationKey
from utils.translations import _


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


HEADER = "locale\tmsgctxt\tmsgid\tcurrent\tproposed\n"


def _row(msgid, current, proposed, locale="de", context="", **more):
    return {"locale": locale, "msgctxt": context, "msgid": msgid, "current": current, "proposed": proposed, **more}


def _statuses(rows, translations, locales=("en", "de")):
    return [c.status for c in compare_rows(rows, translations, locales, AnswerChecker("en"))]


def test_export_and_import_without_change():
    translations = _catalog(
        ("Path", {"en": "Path", "de": "C:\\new\t\r\n\u2028"}, {}),
        ("Open", {"de": "Öffnen"}, {"context": "menu"}),
        ("Quoted", {"de": '"x"'}, {}),
        ("Missing", {}, {}),
    )
    exported = catalog_rows(translations, ["en", "de"], "en")
    rows, errors = read_rows(format_rows(exported).encode("utf-8"))
    assert errors == []
    assert [row["current"] for row in rows] == [row["current"] for row in exported]
    assert set(_statuses(rows, translations)) == {CorrectionStatus.NO_PROPOSAL}


def test_columns_are_found_by_name():
    content = "\ufeffproposed\textra\tcurrent\tmsgid\tmsgctxt\tlocale\r\nneu\t\\x\talt\tid\tctx\tde\r\n"
    rows, errors = read_rows(content.encode("utf-8"))
    assert errors == []
    assert rows == [_row("id", "alt", "neu", context="ctx")]


def test_invalid_lines_are_named_and_skipped():
    content = HEADER + "de\t\ta\tb\n" + "de\t\ta\tb\tC:\\x\n" + "\n" + "de\t\ta\tb\tc\n"
    rows, errors = read_rows(content.encode("utf-8"))
    assert rows == [_row("a", "b", "c")]
    assert errors == [
        (2, _("{0} fields, expected {1}").format(4, 5)),
        (3, _("Unknown escape sequence: {0}").format("\\x")),
        (4, _("{0} fields, expected {1}").format(1, 5)),
    ]


@pytest.mark.parametrize("content", [
    b"", b"locale\tmsgid\tcurrent\tproposed\n", (HEADER.strip() + "\tmsgid\n").encode(), HEADER.encode("utf-16"),
])
def test_file_that_is_no_correction_list(content):
    with pytest.raises(CorrectionListError):
        read_rows(content)


@pytest.mark.parametrize("row, status", [
    (_row("Open {0}", "Auf {0}", "{0} öffnen"), CorrectionStatus.APPLICABLE),
    (_row("Open {0}", "Auf {0}", "Öffnen"), CorrectionStatus.CHECK_FAILED),
    (_row("Open {0}", "Auf {0}", '"{0} öffnen"'), CorrectionStatus.CHECK_FAILED),
    (_row("Open {0}", "Auf {0} ", "{0} öffnen"), CorrectionStatus.DIFFERS),
    (_row("Open {0}", "alt", "Auf {0}"), CorrectionStatus.DONE),
    (_row("Open {0}", "Auf {0}", " "), CorrectionStatus.NO_PROPOSAL),
    (_row("Open {0}", "Auf {0}", "{0} öffnen", context="menu"), CorrectionStatus.UNKNOWN_MESSAGE),
    (_row("Stale", "Alt", "Neu"), CorrectionStatus.UNKNOWN_MESSAGE),
    (_row("Open {0}", "", "Ouvrir {0}", locale="fr"), CorrectionStatus.UNKNOWN_LOCALE),
    (_row("days", "Mo\nDi", "Mo\nDo"), CorrectionStatus.LIST_VALUE),
    (_row("New", "", "Neu"), CorrectionStatus.APPLICABLE),
])
def test_status(row, status):
    translations = _catalog(
        ("Open {0}", {"de": "Auf {0}"}, {}),
        ("Stale", {"de": "Alt"}, {"is_in_base": False}),
        ("days", {"en": ["Mon", "Tue"], "de": ["Mo", "Di"]}, {}),
        ("New", {}, {}),
    )
    assert _statuses([row], translations) == [status]


def test_context_selects_the_message():
    translations = _catalog(
        ("Open", {"de": "Offen"}, {"context": "state"}), ("Open", {"de": "Offen"}, {"context": "menu"})
    )
    correction, = compare_rows(
        [_row("Open", "Offen", "Öffnen", context="menu")], translations, ["de"], AnswerChecker("en")
    )
    assert correction.key == TranslationKey("Open", context="menu")
    assert correction.status == CorrectionStatus.APPLICABLE


def test_different_proposals_for_one_entry_conflict():
    translations = _catalog(("Open", {"de": "Auf"}, {}))
    rows = [_row("Open", "Auf", "Öffnen"), _row("Open", "Auf", "Offen"), _row("Open", "Auf", "")]
    conflicting = CorrectionStatus.CONFLICTING
    assert _statuses(rows, translations) == [conflicting, conflicting, CorrectionStatus.NO_PROPOSAL]
    assert _statuses([rows[0], rows[0]], translations) == [CorrectionStatus.APPLICABLE] * 2


def test_rows_not_applied_name_the_reason():
    translations = _catalog(("Open", {"de": "Auf"}, {}), ("Close", {"de": "Zu"}, {}))
    corrections = compare_rows([
        _row("Open", "Auf", "Öffnen", note="better"),
        _row("Close", "alt", "Schließen", severity="A"),
        _row("Close", "Zu", ""),
    ], translations, ["de"], AnswerChecker("en"))
    rows = rows_not_applied(corrections, [])
    assert rows[0]["note"] == _("Not selected") + " | better"
    assert rows[1]["note"] == _("Current text differs") + ": Zu"
    assert rows[1]["severity"] == "A" and len(rows) == 2
    assert len(rows_not_applied(corrections, corrections[:1])) == 1


def test_a_message_with_plural_forms_cannot_be_corrected():
    group = TranslationGroup("{0} file", is_in_base=True)
    group.has_plural = True
    group.add_translation("de", "")
    row = {"locale": "de", "msgctxt": "", "msgid": "{0} file", "current": "", "proposed": "{0} Datei"}
    correction, = compare_rows([row], {group.key: group}, ["de"], AnswerChecker("en"))
    assert correction.status == CorrectionStatus.PLURAL_FORMS and not correction.is_selectable

"""Tests for finding the former version of a message whose source text was changed."""

import pytest

from i18n.changed_messages import link_former_messages
from i18n.translation_group import TranslationGroup


def _group(msgid, in_base, context=None, **values):
    group = TranslationGroup(msgid, is_in_base=in_base, context=context)
    for locale, text in values.items():
        group.add_translation(locale, text)
    return group


def _former(message, *removed):
    link_former_messages([message, *removed], ["en", "de", "fr"])
    return message.former


@pytest.mark.parametrize("old, new, similar", [
    ("Save file", "Save file\u2026", True),
    ("Open", "Close", False),
    ("a long text with many words " * 12, "a long text with many words " * 12 + "now", True),
])
def test_only_a_similar_message_is_linked(old, new, similar):
    removed = _group(old, False, de="Alt")
    assert _former(_group(new, True), removed) is (removed if similar else None)


def test_most_similar_message_wins():
    far, near = _group("Save the files", False, de="A"), _group("Save the file", False, de="B")
    message = _group("Save the file!", True)
    assert _former(message, far, near) is near
    assert _former(message, near, far) is near


def test_context_and_missing_locale_have_to_match():
    assert _former(_group("Save file.", True, context="menu"), _group("Save file", False, de="A")) is None
    assert _former(_group("Save file.", True, de="Neu"), _group("Save file", False, de="A")) is None
    assert _former(_group("Save file.", True), _group("Save file", False, en="Save file", de=" ")) is None


def test_suggestion_only_while_the_translation_is_missing():
    message = _group("Save file.", True, fr="Enregistrer.")
    _former(message, _group("Save file", False, en="Save file", de="Speichern", fr="Enregistrer"))
    assert [message.get_former_translation(locale) for locale in ("en", "de", "fr")] == ["", "Speichern", ""]
    message.add_translation("de", "Sichern")
    assert message.get_former_translation("de") == ""

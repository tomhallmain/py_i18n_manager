"""Tests for the message context sent with LLM translation requests."""

from i18n.prompt_context import MAX_OCCURRENCES, build_prompt_context, format_context_for_prompt
from i18n.translation_group import TranslationGroup


def test_gettext_entry_with_all_facts():
    g = TranslationGroup("at {0}", usage_comment="{0} is a\ncommit hash", tcomment="short", context="git")
    g.occurrences = [("app/release.py", "214")]
    assert build_prompt_context([g], "at {0}") == (
        "Message context: git\n"
        "Translator comment: {0} is a commit hash\n"
        "Translator note: short\n"
        "Used in: app/release.py:214"
    )


def test_entry_without_facts_has_no_context():
    assert build_prompt_context([TranslationGroup("Hello")], "Hello") is None
    assert format_context_for_prompt(None) == ""


def test_key_is_included_where_it_differs_from_the_source_text():
    g = TranslationGroup("views.home.title")
    assert build_prompt_context([g], "Home") == "Translation key: views.home.title"


def test_occurrences_are_limited_and_not_repeated():
    g = TranslationGroup("Hello")
    g.occurrences = [("a.py", "1"), ("a.py", "1"), ("b.py", "")] + [("c.py", str(n)) for n in range(1, 9)]
    context = build_prompt_context([g], "Hello")
    assert context == "Used in: a.py:1, b.py, c.py:1"
    assert context.count(",") == MAX_OCCURRENCES - 1


def test_formatted_context_keeps_every_line():
    formatted = format_context_for_prompt("Message context: git\nUsed in: a.py:1")
    assert formatted.endswith("\nMessage context: git\nUsed in: a.py:1")


def test_combined_entries_contribute_all_keys_and_comments():
    a = TranslationGroup("menu.save", usage_comment="menu item")
    b = TranslationGroup("dialog.save", usage_comment="button")
    c = TranslationGroup("toolbar.save", usage_comment="button")
    assert build_prompt_context([a, b, c], "Save") == (
        "Translation key: menu.save, dialog.save, toolbar.save\n"
        "Translator comment: menu item / button"
    )


def test_bundle_is_not_labelled_as_message_context():
    g = TranslationGroup("title", context="errors", context_is_bundle=True)
    assert build_prompt_context([g], "Error") == "Translation key: title\nResource bundle: errors"

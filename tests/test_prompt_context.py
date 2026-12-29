"""Tests for the message context sent with LLM translation requests."""

from i18n.prompt_context import (
    MAX_OCCURRENCES,
    build_prompt_context,
    build_rules_context,
    format_context_for_prompt,
)
from i18n.project_rules import ProjectRules, Style, Term, whole_text_pattern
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


def test_rules_that_apply_to_the_message():
    rules = ProjectRules(
        protected_patterns=(whole_text_pattern("GitHub"),),
        terms=(
            Term("asset", "A file of a release", {"de": "Asset", "ja": "アセット"}, {"de": ("Vermögenswert",)}),
            Term("branch", translations={"de": "Branch"}),
        ),
        styles={"de": Style(address="Sie")},
    )
    assert build_rules_context(rules, "Upload Assets to GitHub with --notes", ["de_AT", "fr"]) == (
        "Project rules, to be followed even where existing translations differ:\n"
        '- Keep unchanged: "GitHub", "--notes"\n'
        '- Form of address in de_AT: "Sie"\n'
        '- Term "asset": meaning: A file of a release; de_AT: "Asset"; not in de_AT: "Vermögenswert"'
    )


def test_without_a_matching_rule_there_is_no_rules_context():
    rules = ProjectRules(terms=(Term("asset", translations={"de": "Asset"}),))
    assert build_rules_context(rules, "Hello", ["de"]) is None
    assert build_rules_context(rules, "An asset", ["fr"]) is None
    assert build_rules_context(ProjectRules(), "Pass --notes", ["fr"]).endswith('- Keep unchanged: "--notes"')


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

"""Tests for i18n.translation_chat with a scripted model."""

import json
from pathlib import Path

import pytest

from cli_helpers import gettext_project
from i18n.project_comparison import ProjectCatalogs
from i18n.translation_chat import INVALID_ANSWER_PROMPT, MAX_QUERIES, ChatError, TranslationChat
from lib.llm import LLMGenerationCancelled
from test_utils import isolated_settings_and_cache_env
from utils.settings_manager import SettingsManager


class ScriptedLlm:
    """Gives the answers in turn, the last one again and again; dicts as JSON."""

    def __init__(self, *answers):
        self._answers = [a if isinstance(a, str) else json.dumps(a) for a in answers]
        self.conversations = []

    def generate_reply(self, messages, *, timeout=None, priority=None):
        self.conversations.append([(message.role, message.text) for message in messages])
        return self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]

    def last_result(self):
        """The query result that the last request ended with."""
        text = self.conversations[-1][-1][1]
        return json.loads(text[text.index("{"):])


@pytest.fixture
def paths(tmp_path):
    return [
        str(gettext_project(tmp_path / "ref", de={"Save": "Sichern"})),
        str(gettext_project(tmp_path / "old", de={"Save": "Speichern"})),
        str(gettext_project(tmp_path / "same", de={"Save": "Sichern"})),
    ]


@pytest.fixture
def chat(paths):
    with isolated_settings_and_cache_env(prefix=".tmp_translation_chat_", base_dir=Path(__file__).parent):
        yield TranslationChat(ProjectCatalogs(SettingsManager(), paths))


def test_a_change_is_looked_up_in_the_other_projects(chat):
    llm = ScriptedLlm(
        {"query": "search", "text": "save", "projects": ["REF"]},
        {"query": "compare", "project": "ref", "msgid": "Save"},
        {"answer": "Only old lacks it."},
    )
    answer = chat.ask(llm, "Where is my change missing?")
    assert answer.text == "Only old lacks it."
    assert [(row.project, row.current, row.wanted) for row in answer.comparison.rows if row.is_applicable] == [
        ("old", "Speichern", "Sichern")
    ]
    result = llm.last_result()
    assert result["projects_with_only_the_same_text"] == ["same"]
    assert [row["project"] for row in result["other_rows"]] == ["old"]


def test_without_msgid_all_common_messages_are_compared(chat):
    llm = ScriptedLlm({"query": "compare", "project": "ref"}, {"answer": "ok"})
    answer = chat.ask(llm, "?")
    assert len(answer.comparison.rows) == 2
    assert llm.last_result()["other_rows"][0]["source"] == "Save"


def test_a_review_proposal_is_compared_with_the_other_projects(chat, paths):
    proposal = {"locale": "de", "msgctxt": "", "msgid": "Save", "source": "Save", "current": "Sichern",
                "proposed": "Speichern", "note": ""}
    llm = ScriptedLlm({"query": "review_proposals"}, {"query": "compare", "proposal": "p1"}, {"answer": "ok"})
    answer = chat.ask(llm, "?", paths[0], [proposal])
    assert [row.project for row in answer.comparison.rows if row.is_applicable] == ["same"]


@pytest.mark.parametrize("query", [
    {"query": "delete"},
    {"query": "search"},
    {"query": "search", "text": ["Save"]},
    {"query": "compare", "project": "unknown", "msgid": "Save"},
    {"query": "compare", "project": "ref", "msgid": "Nothing"},
    {"query": "compare", "project": "ref", "msgid": "Save", "locales": ["xx"]},
    {"query": "compare", "proposal": "p9"},
])
def test_the_model_is_told_about_a_query_that_cannot_run(chat, query):
    llm = ScriptedLlm(query, {"answer": "ok"})
    assert chat.ask(llm, "?").comparison is None
    assert "error" in llm.last_result()


def test_an_invalid_answer_is_asked_for_again_and_then_given_up(chat):
    llm = ScriptedLlm('{"something": 1}', {"answer": "ok"})
    assert chat.ask(llm, "?").text == "ok"
    assert llm.conversations[-1][-1] == ("user", INVALID_ANSWER_PROMPT)
    with pytest.raises(ChatError):
        chat.ask(ScriptedLlm('{"something": 1}'), "?")


def test_an_answer_without_json_is_accepted(chat):
    assert chat.ask(ScriptedLlm("Which project do you mean?"), "?").text == "Which project do you mean?"


def test_the_number_of_queries_is_limited(chat):
    llm = ScriptedLlm({"query": "search", "text": "Save"})
    with pytest.raises(ChatError):
        chat.ask(llm, "?")
    assert len(llm.conversations) == MAX_QUERIES + 1


def test_earlier_questions_are_sent_along_but_not_failed_ones(chat):
    chat.ask(ScriptedLlm({"answer": "first answer"}), "first question")
    with pytest.raises(ChatError):
        chat.ask(ScriptedLlm("{}"), "failed question")
    llm = ScriptedLlm({"answer": "ok"})
    chat.ask(llm, "second question")
    texts = [text for _role, text in llm.conversations[0]]
    assert "first question" in texts and texts[-1] == "second question"
    assert "failed question" not in texts


def test_cancelling_stops_before_the_next_request(chat):
    llm = ScriptedLlm({"answer": "ok"})
    with pytest.raises(LLMGenerationCancelled):
        chat.ask(llm, "?", should_cancel=lambda: True)
    assert llm.conversations == []

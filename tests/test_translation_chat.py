"""Tests for i18n.translation_chat with a scripted model."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from cli_helpers import gettext_project
from i18n.project_comparison import ProjectCatalogs
from i18n.translation_chat import (
    INVALID_ANSWER_PROMPT, MAX_QUERIES, MAX_SEARCH_HITS, REMOVED_RESULT, ChatError, TranslationChat,
)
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


def test_a_search_stays_in_the_current_project_unless_others_are_named(chat, paths):
    for projects, expected in (({}, ["old"]), ({"projects": ["*"]}, ["ref", "old", "same"]),
                               ({"projects": ["same"]}, ["same"])):
        llm = ScriptedLlm({"query": "search", "text": "Save", **projects}, {"answer": "ok"})
        chat.ask(llm, "?", paths[1])
        result = llm.last_result()
        assert result["searched_projects"] == expected
        assert {message["project"] for message in result["messages"]} == set(expected)


def test_all_search_hits_can_be_reached(chat, paths, tmp_path):
    count = 2 * MAX_SEARCH_HITS - 3
    path = str(gettext_project(tmp_path / "many", de={f"LLM {n}": f"LLM-Text {n}" for n in range(count)}))
    chat._catalogs.set_paths([*paths, path])
    llm = ScriptedLlm({"query": "search", "text": "LLM"}, {"answer": "ok"})
    chat.ask(llm, "?", path)
    first = llm.last_result()
    assert first["found"] == count
    llm = ScriptedLlm({"query": "search", "text": "LLM", "skip": first["continue_with_skip"]}, {"answer": "ok"})
    chat.ask(llm, "?", path)
    second = llm.last_result()
    assert "continue_with_skip" not in second
    assert len({message["msgid"] for result in (first, second) for message in result["messages"]}) == count


def test_the_model_knows_how_many_queries_are_left(chat):
    llm = ScriptedLlm({"query": "search", "text": "Save"}, {"answer": "ok"})
    chat.ask(llm, "?")
    assert f"{MAX_QUERIES - 1} queries left" in llm.conversations[-1][-1][1]


def test_older_long_results_make_room(chat):
    search = {"query": "search", "text": "Save"}
    with patch("i18n.translation_chat.MAX_QUESTION_CHARS", 100), \
            patch("i18n.translation_chat.LONG_RESULT_CHARS", 50):
        llm = ScriptedLlm(search, search, search, {"answer": "ok"})
        chat.ask(llm, "question")
    last = [text for _role, text in llm.conversations[-1]]
    results = [text for text in last if text.startswith("Result of")]
    assert [REMOVED_RESULT in text for text in results] == [True, False, False]
    assert "question" in last

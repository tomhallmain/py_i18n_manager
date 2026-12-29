"""Tests for the proposals of the LLM review in the quality review window."""

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication, QMessageBox

from i18n.catalog_review_findings import CatalogFinding
from i18n.correction_list import read_rows
from i18n.llm_catalog_review import CatalogLlmReviewResult, run_catalog_llm_review
from i18n.translation_group import TranslationGroup
from test_utils import isolated_settings_and_cache_env


class _Manager:
    locales = ["en", "de"]
    default_locale = "en"

    def __init__(self):
        self.translations = {}
        for msgid, text in (("At {0}", "Um {0}"), ("Building", "Gebäude"), ("Open", "Offen")):
            group = TranslationGroup(msgid, is_in_base=True)
            group.add_translation("de", text)
            self.translations[group.key] = group


class TestProposals:
    def setup_method(self):
        self.app = QApplication.instance() or QApplication([])
        self._env_ctx = isolated_settings_and_cache_env(prefix=".tmp_catalog_review_proposals_")
        self._env_ctx.__enter__()
        from ui.translation_windows.translation_quality_review_window import TranslationQualityReviewWindow

        self.manager = _Manager()
        self.window = TranslationQualityReviewWindow(None, "project", None, self.manager)
        self.table = self.window._proposal_table
        self.updates = []
        self.window.translation_updated.connect(lambda *args: self.updates.append(args))

    def teardown_method(self):
        self.window.deleteLater()
        self._env_ctx.__exit__(None, None, None)

    def _finish_review(self):
        def finding(number, kind, severity, proposed):
            key = list(self.manager.translations)[number]
            current = self.manager.translations[key].get_translation("de")
            return CatalogFinding(key, "de", kind, severity, key.msgid, current, proposed, "Because.")

        self.window._llm_result_wanted = True
        self.window._on_llm_finished(CatalogLlmReviewResult(findings=[
            finding(0, "style", "low", "Bei {0}"),
            finding(1, "wrong_meaning", "high", "Wird gebaut"),
            finding(2, "wrong_meaning", "medium", "Öffnen"),
        ]))

    def _shown(self):
        proxy = self.table.proxy
        return [self.table.correction_at(proxy.index(row, 0)).row["msgid"] for row in range(proxy.rowCount())]

    def _texts(self):
        return [group.get_translation("de") for group in self.manager.translations.values()]

    def test_shown_by_severity_and_filtered_by_kind(self):
        self._finish_review()
        assert self._shown() == ["Building", "Open", "At {0}"]
        kinds = self.table.filters["kind"]
        kinds.setCurrentIndex(kinds.findData(self.table.model.corrections[0].row["kind"]))
        assert self._shown() == ["Building", "Open"]
        severities = self.table.filters["severity"]
        severities.setCurrentIndex(severities.findData("medium"))
        assert self._shown() == ["Open"]

    def test_apply_changes_only_the_highlighted_ones(self):
        self._finish_review()
        assert not self.window._apply_proposals_btn.isEnabled()
        self.table.view.selectRow(0)
        assert self.window._apply_proposals_btn.isEnabled()
        self.window._on_apply_proposals()
        assert self._texts() == ["Um {0}", "Wird gebaut", "Offen"]
        assert self.updates == [("de", [(list(self.manager.translations)[1], "Wird gebaut")])]
        assert [c.status.value for c in self.table.model.corrections] == ["done", "applicable", "applicable"]

    def test_text_edited_since_the_review_is_kept(self):
        self._finish_review()
        list(self.manager.translations.values())[1].add_translation("de", "Im Bau")
        self.table.view.selectRow(0)
        with patch.object(QMessageBox, "information") as information:
            self.window._on_apply_proposals()
        information.assert_called_once()
        assert self._texts()[1] == "Im Bau" and self.updates == []
        assert self.table.model.corrections[0].status.value == "differs"

    def test_reject_save_and_go_to_translation(self, tmp_path):
        self._finish_review()
        self.table.view.selectRow(1)
        self.window._on_reject_proposals()
        assert self._shown() == ["Building", "At {0}"]
        assert self._texts() == ["Um {0}", "Gebäude", "Offen"]

        path = tmp_path / "list.tsv"
        with patch(
            "ui.translation_windows.correction_list_import.QFileDialog.getSaveFileName",
            return_value=(str(path), ""),
        ):
            self.window._on_save_proposals()
        rows, errors = read_rows(path.read_bytes())
        assert [row["msgid"] for row in rows] == ["Building", "At {0}"] and errors == []

        requested = []
        self.window.navigate_to_all_translations_requested.connect(lambda *args: requested.append(args))
        self.table.view.selectRow(1)
        self.window._on_show_proposal()
        assert requested == [(list(self.manager.translations)[0], "de")]

    def test_project_change_drops_the_proposals(self):
        self._finish_review()
        self.window.set_project_path("project")
        assert len(self._shown()) == 3
        self.window.set_project_path("other")
        assert self._shown() == []
        assert not self.window._llm_result_wanted

    def test_simulated_proposals_cannot_be_applied(self):
        from ui.translation_windows.translation_quality_review_window import _FakeInstantLlm

        catalog = self.manager.translations, self.manager.locales, "en"
        result = run_catalog_llm_review(_FakeInstantLlm(), *catalog, None, "", log_responses=False)
        assert len(result.findings) == 3 and not result.rejected
        assert "[simulated summary]" in result.final_report

        with patch.object(self.window, "_launch_llm_worker"):
            self.window._on_run_simulated_llm_analysis()
        self.window._on_llm_finished(result)
        self.table.view.selectRow(0)
        assert not self.window._apply_proposals_btn.isEnabled()
        self.window._on_apply_proposals()
        assert self._texts() == ["Um {0}", "Gebäude", "Offen"]

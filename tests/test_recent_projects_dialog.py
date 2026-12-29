"""Tests for choosing a project in RecentProjectsDialog."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication, QDialog, QPushButton

from test_utils import isolated_settings_and_cache_env
from ui.recent_projects_dialog import RecentProjectsDialog
from utils.translations import _

PROJECTS = ["C:/tmp/project-a", "C:/tmp/project-b"]


@pytest.fixture(scope="module")
def app():
    # Referenced for the whole module: PyQt destroys an unreferenced QApplication.
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(app):
    with isolated_settings_and_cache_env(prefix=".tmp_recent_projects_"):
        dialog = RecentProjectsDialog(PROJECTS)
        dialog.selected = []
        dialog.project_selected.connect(dialog.selected.append)
        yield dialog
        # No processEvents() here: it would also run events that windows of other test
        # modules left in the shared queue.
        dialog.deleteLater()


def _click_row_select(dialog, row):
    widget = dialog.list_widget.itemWidget(dialog.list_widget.item(row))
    button = next(b for b in widget.findChildren(QPushButton) if b.text() == _("Select"))
    button.click()


def test_row_button_selects_its_project_without_a_highlighted_row(dialog):
    dialog.list_widget.clearSelection()
    _click_row_select(dialog, 1)
    assert dialog.selected == [PROJECTS[1]]
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_row_button_wins_over_the_highlighted_row(dialog):
    dialog.list_widget.setCurrentRow(0)
    _click_row_select(dialog, 1)
    assert dialog.selected == [PROJECTS[1]]


def test_highlighted_row_is_selected_by_the_dialog_button(dialog):
    dialog.list_widget.setCurrentRow(0)
    dialog.handle_selection()
    assert dialog.selected == [PROJECTS[0]]

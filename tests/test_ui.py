"""
Automated UI tests for the main window (pytest-qt).

These tests instantiate the real ``UI`` main window and exercise it
through ``qtbot``: widget presence and texts, the Exit button, live
language switching, browse/compare flows and button state updates.
"""
import os
import sys
import pytest
from pathlib import Path
from datetime import datetime
from unittest.mock import patch, MagicMock

# Add the script directory to the path so we can import our modules
sys.path.insert(0, str(Path(__file__).parent.parent / 'script'))

from PyQt6.QtWidgets import QMessageBox, QListWidgetItem
from PyQt6.QtCore import Qt, QSettings

pytestmark = pytest.mark.ui


@pytest.fixture
def ui(qtbot, tmp_path, monkeypatch):
    """Create the real main window in an isolated working directory.

    ``chdir`` keeps config/, logs/ and cache/ writes out of the repo;
    the QSettings flags prevent the startup update check and pin the
    language so tests are deterministic regardless of prior runs.
    """
    monkeypatch.chdir(tmp_path)
    settings = QSettings("ImageDeduplicator", "ImageDeduplicator")
    settings.setValue('last_update_check', datetime.now().strftime('%Y-%m-%d'))
    settings.setValue('language', 'en')

    from UI import UI as UIClass
    window = UIClass({}, 'en')
    qtbot.addWidget(window)
    yield window
    window.close()


def test_main_window_widgets(ui):
    """Core widgets exist and carry translated texts."""
    assert 'Image Deduplicator' in ui.windowTitle()
    assert ui.browse_button.text() == 'Browse...'
    assert ui.compare_button.text() == 'Compare Images'
    assert ui.select_all_button.text() == 'Select All'
    assert ui.delete_all_button.text() == 'Delete All Duplicates'
    assert ui.exit_button.text() == 'Exit'


def test_exit_button_closes_window(ui, qtbot):
    """The bottom-right Exit button closes the main window."""
    ui.show()
    assert ui.isVisible()
    qtbot.mouseClick(ui.exit_button, Qt.MouseButton.LeftButton)
    assert not ui.isVisible()


def test_exit_button_style(ui):
    """The Exit button uses the red-background/white-text convention."""
    style = ui.exit_button.styleSheet()
    assert 'background-color: red' in style
    assert 'color: white' in style


def test_language_switch_retranslates(ui):
    """Switching to Italian retranslates the main buttons."""
    ui.set_language('it')
    assert ui.exit_button.text() == 'Esci'
    assert ui.compare_button.text() == 'Confronta Immagini'
    assert ui.select_all_button.text() == 'Seleziona Tutto'

    ui.set_language('en')
    assert ui.exit_button.text() == 'Exit'
    assert ui.compare_button.text() == 'Compare Images'


def test_compare_with_empty_folder_warns(ui, qtbot):
    """Compare with no folder selected shows a warning, not a crash."""
    ui.folder_entry.setText('')
    with patch('PyQt6.QtWidgets.QMessageBox.warning') as mock_warning:
        qtbot.mouseClick(ui.compare_button, Qt.MouseButton.LeftButton)
    mock_warning.assert_called_once()


def test_browse_button_sets_folder(ui, qtbot, tmp_path):
    """The Browse button puts the chosen directory into the entry."""
    target = str(tmp_path / 'images')
    with patch('PyQt6.QtWidgets.QFileDialog.getExistingDirectory',
               return_value=target):
        qtbot.mouseClick(ui.browse_button, Qt.MouseButton.LeftButton)
    assert ui.folder_entry.text() == target


def test_select_all_and_none(ui, qtbot):
    """Select All / Select None toggle the duplicates list selection."""
    for i in range(3):
        QListWidgetItem(f'group {i}', ui.duplicates_list)

    qtbot.mouseClick(ui.select_all_button, Qt.MouseButton.LeftButton)
    assert len(ui.duplicates_list.selectedItems()) == 3

    qtbot.mouseClick(ui.select_none_button, Qt.MouseButton.LeftButton)
    assert len(ui.duplicates_list.selectedItems()) == 0


def test_delete_buttons_need_selection(ui, qtbot):
    """Delete Selected follows the current selection state."""
    ui.update_button_states()  # normalize: no selection -> disabled
    assert not ui.delete_selected_button.isEnabled()

    QListWidgetItem('dup', ui.duplicates_list)
    ui.duplicates_list.item(0).setSelected(True)
    ui.update_button_states()
    assert ui.delete_selected_button.isEnabled()


def test_status_bar_shows_ready(ui):
    """The status bar shows the translated 'ready' message."""
    assert ui.status_bar.currentMessage() == 'Ready'


def test_preview_button_language_fallback(ui):
    """Unknown language codes are rejected and leave the UI untouched."""
    assert not ui.set_language('fr')
    assert ui.exit_button.text() == 'Exit'

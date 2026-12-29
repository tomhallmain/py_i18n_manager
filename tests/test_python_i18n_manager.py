"""Integration tests for PythonI18NManager using real temp-file fixtures."""

import os
import tempfile
import textwrap

from i18n.python.python_i18n_manager import PythonI18NManager
from i18n.translation_checks import find_problems
from i18n.translation_group import TranslationKey
from i18n.translation_manager_results import TranslationAction

# Minimal valid POT / PO content
_POT_CONTENT = textwrap.dedent("""\
    msgid ""
    msgstr ""
    "Content-Type: text/plain; charset=UTF-8\\n"

    msgid "Hello"
    msgstr ""

    msgid "Item {0} of {1}"
    msgstr ""
""")

_PO_FR_CONTENT = textwrap.dedent("""\
    msgid ""
    msgstr ""
    "Content-Type: text/plain; charset=UTF-8\\n"
    "Language: fr\\n"

    msgid "Hello"
    msgstr "Bonjour"

    msgid "Item {0} of {1}"
    msgstr "Élément {0} sur {1}"
""")


def _build_python_project(root: str) -> str:
    """Create a minimal Python gettext project under *root* and return the root."""
    locale_dir = os.path.join(root, "locale")
    os.makedirs(locale_dir)

    # POT file
    with open(os.path.join(locale_dir, "base.pot"), "w", encoding="utf-8") as f:
        f.write(_POT_CONTENT)

    # FR PO file
    fr_lc = os.path.join(locale_dir, "fr", "LC_MESSAGES")
    os.makedirs(fr_lc)
    with open(os.path.join(fr_lc, "base.po"), "w", encoding="utf-8") as f:
        f.write(_PO_FR_CONTENT)

    return root


class TestPythonI18NManagerLocaleDirectory:
    def test_detects_locale_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, "locale"))
            mgr = PythonI18NManager(tmpdir)
            assert mgr._locale_dir == "locale"

    def test_detects_locales_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, "locales"))
            mgr = PythonI18NManager(tmpdir)
            assert mgr._locale_dir == "locales"

    def test_defaults_to_locale_when_neither_exists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = PythonI18NManager(tmpdir)
            assert mgr._locale_dir == "locale"

    def test_prefers_locale_when_both_exist(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, "locale"))
            os.makedirs(os.path.join(tmpdir, "locales"))
            mgr = PythonI18NManager(tmpdir)
            assert mgr._locale_dir == "locale"


class TestPythonI18NManagerSetDirectory:
    def test_set_directory_resets_translations(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            mgr = PythonI18NManager(d1)
            from i18n.translation_group import TranslationKey, TranslationGroup
            mgr.translations[TranslationKey("x")] = TranslationGroup("x")
            mgr.set_directory(d2)
            assert mgr.translations == {}

    def test_set_directory_resets_locales_and_written(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            mgr = PythonI18NManager(d1)
            mgr.locales = ["en", "fr"]
            mgr.written_locales = {"en"}
            mgr.set_directory(d2)
            assert mgr.locales == []
            assert mgr.written_locales == set()

    def test_set_directory_updates_locale_dir(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            mgr = PythonI18NManager(d1)
            os.makedirs(os.path.join(d2, "locales"))
            mgr.set_directory(d2)
            assert mgr._locale_dir == "locales"


class TestPythonI18NManagerFilePaths:
    def test_get_pot_file_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = PythonI18NManager(tmpdir)
            expected = os.path.join(tmpdir, "locale", "base.pot")
            assert os.path.normpath(mgr.get_pot_file_path()) == os.path.normpath(expected)

    def test_get_po_file_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = PythonI18NManager(tmpdir)
            expected = os.path.join(tmpdir, "locale", "fr", "LC_MESSAGES", "base.po")
            assert os.path.normpath(mgr.get_po_file_path("fr")) == os.path.normpath(expected)


class TestPythonI18NManagerGatherFiles:
    def test_gather_files_finds_pot_and_po(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            pot, po_files = mgr.gather_files()
            assert pot.endswith("base.pot")
            assert len(po_files) == 1
            assert po_files[0].endswith("base.po")

    def test_gather_files_raises_when_no_pot(self):
        import pytest
        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, "locale"))
            mgr = PythonI18NManager(tmpdir)
            with pytest.raises(Exception):
                mgr.gather_files()


class TestPythonI18NManagerParsing:
    def test_parse_pot_populates_translations_as_base(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            pot_path = os.path.join(tmpdir, "locale", "base.pot")
            mgr._parse_pot(pot_path)
            msgids = [k.msgid for k in mgr.translations]
            assert "Hello" in msgids
            assert "Item {0} of {1}" in msgids

    def test_parse_pot_marks_groups_as_in_base(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            pot_path = os.path.join(tmpdir, "locale", "base.pot")
            mgr._parse_pot(pot_path)
            for group in mgr.translations.values():
                assert group.is_in_base

    def test_parse_po_adds_locale_translation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            pot_path = os.path.join(tmpdir, "locale", "base.pot")
            po_path = os.path.join(tmpdir, "locale", "fr", "LC_MESSAGES", "base.po")
            mgr._parse_pot(pot_path)
            mgr._parse_po(po_path, "fr")
            from i18n.translation_group import TranslationKey
            hello_group = mgr.translations[TranslationKey("Hello")]
            assert hello_group.get_translation("fr") == "Bonjour"

    def test_fill_translations_populates_locales_list(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            pot_path = os.path.join(tmpdir, "locale", "base.pot")
            mgr._parse_pot(pot_path)
            _, po_files = mgr.gather_files()
            mgr._fill_translations(po_files)
            assert "fr" in mgr.locales


class TestPythonI18NManagerManageTranslations:
    def test_check_status_returns_successful_result(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            result = mgr.manage_translations(TranslationAction.CHECK_STATUS)
            assert result.action_successful
            assert result.error_message is None

    def test_check_status_populates_total_strings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            result = mgr.manage_translations(TranslationAction.CHECK_STATUS)
            assert result.total_strings > 0

    def test_check_status_detects_fr_locale(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            mgr.manage_translations(TranslationAction.CHECK_STATUS)
            assert "fr" in mgr.locales

    def test_check_status_sets_latest_mtime(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            result = mgr.manage_translations(TranslationAction.CHECK_STATUS)
            assert result.latest_translation_file_mtime is not None

    def test_check_status_on_empty_project_returns_result(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, "locale"))
            mgr = PythonI18NManager(tmpdir)
            # No POT file → gather_files raises, manage_translations catches it
            result = mgr.manage_translations(TranslationAction.CHECK_STATUS)
            # Should return a result (even on failure), not propagate the exception
            assert result is not None

    def test_list_translation_file_paths_includes_pot_and_po(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            paths = mgr.list_translation_file_paths()
            assert any(p.endswith(".pot") for p in paths)
            assert any(p.endswith(".po") for p in paths)


class TestPythonI18NManagerWritePOFile:
    def test_write_po_file_creates_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            mgr.manage_translations(TranslationAction.CHECK_STATUS)
            po_path = mgr.get_po_file_path("fr")
            mgr.write_po_file(po_path, "fr")
            assert os.path.exists(po_path)

    def test_write_po_file_contains_translation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            mgr = PythonI18NManager(tmpdir)
            mgr.manage_translations(TranslationAction.CHECK_STATUS)
            po_path = mgr.get_po_file_path("fr")
            mgr.write_po_file(po_path, "fr")
            with open(po_path, encoding="utf-8") as f:
                content = f.read()
            assert "Bonjour" in content


_PLURAL_ENTRY = textwrap.dedent("""\

    msgid "{0} file"
    msgid_plural "{0} files"
    msgstr[0] "{0} fichier"
    msgstr[1] "{0} fichiers"
""")


class TestPythonI18NManagerPluralForms:
    """Plural forms cannot be edited, so writing files that have any needs explicit consent."""

    @staticmethod
    def _project_with_plural(root, entry=_PLURAL_ENTRY):
        _build_python_project(root)
        mgr = PythonI18NManager(root)
        po_path = mgr.get_po_file_path("fr")
        with open(po_path, "a", encoding="utf-8") as f:
            f.write(entry)
        mgr.manage_translations(TranslationAction.CHECK_STATUS)
        return mgr, po_path

    @staticmethod
    def _read(path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_find_plural_entries_names_file_and_count(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._project_with_plural(tmpdir)
            assert mgr.find_plural_entries() == {po_path: 1}
            assert mgr.find_plural_entries(["fr"]) == {po_path: 1}
            assert mgr.find_plural_entries(["de"]) == {}

    def test_obsolete_plural_entries_are_ignored(self):
        obsolete = '\n#~ msgid "a"\n#~ msgid_plural "b"\n#~ msgstr[0] "c"\n#~ msgstr[1] "d"\n'
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, _po_path = self._project_with_plural(tmpdir, obsolete)
            assert mgr.find_plural_entries() == {}

    def test_write_action_is_refused_and_leaves_file_untouched(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._project_with_plural(tmpdir)
            before = self._read(po_path)
            result = mgr.manage_translations(TranslationAction.WRITE_PO_FILES, {"fr"})
            assert not result.action_successful
            assert po_path in result.error_message
            assert self._read(po_path) == before

    def test_direct_write_is_refused(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._project_with_plural(tmpdir)
            before = self._read(po_path)
            assert not mgr.write_locale_po_file("fr")
            assert self._read(po_path) == before

    def test_write_goes_ahead_with_consent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._project_with_plural(tmpdir)
            mgr.set_plural_loss_allowed(True)
            result = mgr.manage_translations(TranslationAction.WRITE_PO_FILES, {"fr"})
            assert result.action_successful
            assert "Bonjour" in self._read(po_path)


class TestPythonI18NManagerKeepsFileContent:
    """Writing changes only what differs from the existing PO file."""

    _POT = _POT_CONTENT + textwrap.dedent("""\

        #: app.py:7
        msgctxt "menu"
        msgid "Open"
        msgstr ""

        msgid "{0} file"
        msgid_plural "{0} files"
        msgstr[0] ""
        msgstr[1] ""
    """)
    _PO = textwrap.dedent("""\
        # Header comment
        msgid ""
        msgstr ""
        "Project-Id-Version: Mine 2\\n"
        "PO-Revision-Date: 2020-01-01 10:00+0000\\n"
        "Language-Team: French <fr@example.org>\\n"
        "Language: fr\\n"
        "Content-Type: text/plain; charset=UTF-8\\n"
        "Plural-Forms: nplurals=2; plural=(n > 1);\\n"
        "X-Generator: Tool\\n"

        msgid "{0} file"
        msgid_plural "{0} files"
        msgstr[0] "{0} fichier"
        msgstr[1] "{0} fichiers"

        # Note of a translator
        #, python-brace-format
        msgid "Item {0} of {1}"
        msgstr "Élément {0} sur {1}"

        #: app.py:7
        #, fuzzy
        #| msgid "Open file"
        msgctxt "menu"
        msgid "Open"
        msgstr "Ouvrir"
    """)

    @classmethod
    def _load(cls, root, po=None, newline="\n"):
        _build_python_project(root)
        mgr = PythonI18NManager(root)
        po_path = mgr.get_po_file_path("fr")
        for path, content in ((mgr.get_pot_file_path(), cls._POT), (po_path, po or cls._PO + cls._hello())):
            with open(path, "w", encoding="utf-8", newline=newline) as f:
                f.write(content)
        mgr.manage_translations(TranslationAction.CHECK_STATUS)
        mgr.set_plural_loss_allowed(True)
        return mgr, po_path

    @staticmethod
    def _hello():
        return '\nmsgid "Hello"\nmsgstr "Bonjour"\n'

    @staticmethod
    def _read(path):
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()

    def test_file_without_changes_is_not_written(self):
        for newline in ("\n", "\r\n"):
            with tempfile.TemporaryDirectory() as tmpdir:
                mgr, po_path = self._load(tmpdir, newline=newline)
                before = self._read(po_path)
                mgr.write_po_file(po_path, "fr")
                assert self._read(po_path) == before

    def test_edit_changes_only_its_entry_and_the_revision_date(self):
        for newline in ("\n", "\r\n"):
            with tempfile.TemporaryDirectory() as tmpdir:
                mgr, po_path = self._load(tmpdir, newline=newline)
                before = self._read(po_path)
                mgr.translations[TranslationKey("Hello")].add_translation("fr", "Salut")
                mgr.write_po_file(po_path, "fr")
                after = self._read(po_path)
                old, new = before.split(newline), after.split(newline)
                changed = [(a, b) for a, b in zip(old, new) if a != b]
                assert len(old) == len(new) and len(changed) == 2
                assert changed[0][1].startswith('"PO-Revision-Date: ') and "2020" not in changed[0][1]
                assert changed[1] == ('msgstr "Bonjour"', 'msgstr "Salut"')

    def test_new_entry_follows_its_predecessor_and_removed_one_disappears(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._load(tmpdir, self._PO + '\nmsgid "Gone"\nmsgstr "Parti"\n')
            mgr.write_po_file(po_path, "fr")
            after = self._read(po_path)
            assert after.index('msgid "Hello"') < after.index('msgid "{0} file"')
            assert "Gone" not in after and "fichiers" in after

    def test_fuzzy_is_open_until_the_text_is_edited_or_confirmed(self):
        key = TranslationKey("Open", context="menu")
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._load(tmpdir)
            group = mgr.translations[key]
            assert group.get_other_errors() == {"fr": ["fuzzy"]}
            assert "fuzzy" in [f.check_id for f in find_problems(group, ["en", "fr"])]

            group.add_translation("fr", "Ouvrir")
            assert group.fuzzy_locales == {"fr"}
            group.add_translation("fr", "Ouvre")
            assert group.fuzzy_locales == set() and group.get_other_errors() == {}
            mgr.write_po_file(po_path, "fr")
            after = self._read(po_path)
            assert "fuzzy" not in after and "#|" not in after and "#, python-brace-format" in after

    def test_active_entry_wins_over_obsolete_one(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._load(
                tmpdir, self._PO + self._hello() + '\n#~ msgid "Hello"\n#~ msgstr "Ancien"\n'
            )
            assert mgr.translations[TranslationKey("Hello")].get_translation("fr") == "Bonjour"
            mgr.write_po_file(po_path, "fr")
            assert "Ancien" not in self._read(po_path) and "Bonjour" in self._read(po_path)

    def test_translation_of_changed_message_is_kept_while_it_is_suggested(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._load(tmpdir, self._PO + '\nmsgid "Hello!"\nmsgstr "Bonjour !"\n')
            key = TranslationKey("Hello")
            # Written twice: the second time the entry is already obsolete.
            for _round in range(2):
                assert mgr.translations[key].get_former_translation("fr") == "Bonjour !"
                mgr.write_po_file(po_path, "fr")
                after = self._read(po_path)
                assert 'msgid "Hello"\nmsgstr ""\n' in after
                assert '#~ msgid "Hello!"\n#~ msgstr "Bonjour !"' in after
                mgr.set_directory(tmpdir)
                mgr.manage_translations(TranslationAction.CHECK_STATUS)

            mgr.translations[key].add_translation("fr", "Salut")
            mgr.write_po_file(po_path, "fr")
            assert "Bonjour" not in self._read(po_path)

    def test_deleted_message_is_not_suggested(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, _po_path = self._load(tmpdir, self._PO + '\nmsgid "Hello!"\nmsgstr "Bonjour !"\n')
            mgr.queue_deleted_keys([TranslationKey("Hello!")])
            assert mgr.translations[TranslationKey("Hello")].former is None

    def test_message_removed_from_the_pot_during_the_session_is_suggested(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, _po_path = self._load(tmpdir)
            with open(mgr.get_pot_file_path(), "w", encoding="utf-8") as f:
                f.write(self._POT.replace('msgid "Hello"', 'msgid "Hello!"'))
            mgr.manage_translations(TranslationAction.CHECK_STATUS)
            assert not mgr.translations[TranslationKey("Hello")].is_in_base
            assert mgr.translations[TranslationKey("Hello!")].get_former_translation("fr") == "Bonjour"

    def test_obsolete_entry_is_revived_when_its_message_is_back(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, po_path = self._load(tmpdir, self._PO + '\n#~ msgid "Hello"\n#~ msgstr "Bonjour"\n')
            mgr.write_po_file(po_path, "fr")
            assert '\nmsgid "Hello"\nmsgstr "Bonjour"\n' in self._read(po_path)


class TestPythonI18NManagerMessageContext:
    def test_pgettext_calls_become_entries_with_msgctxt(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            with open(os.path.join(tmpdir, "app.py"), "w", encoding="utf-8") as f:
                f.write('pgettext("menu", "Open")\npgettext("status", "Open")\n_("Plain")\n')
            mgr = PythonI18NManager(tmpdir)
            assert mgr.generate_pot_file()
            mgr.manage_translations(TranslationAction.CHECK_STATUS)
            in_base = {(k.context, k.msgid) for k, g in mgr.translations.items() if g.is_in_base}
            assert in_base == {("menu", "Open"), ("status", "Open"), ("", "Plain")}

    def test_npgettext_keeps_context_out_of_the_text(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _build_python_project(tmpdir)
            with open(os.path.join(tmpdir, "app.py"), "w", encoding="utf-8") as f:
                f.write('npgettext("disk", "{0} file", "{0} files", n)\n')
            mgr = PythonI18NManager(tmpdir)
            assert mgr.generate_pot_file()
            with open(mgr.get_pot_file_path(), encoding="utf-8") as f:
                pot = f.read()
            assert 'msgctxt "disk"\nmsgid "{0} file"\nmsgid_plural "{0} files"' in pot

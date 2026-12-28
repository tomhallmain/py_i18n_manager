"""Tests for the source code excerpts sent with LLM translation requests."""

import os
import textwrap

import pytest

from i18n.source_excerpts import MAX_EXCERPTS, MAX_STATEMENT_LINES, SourceExcerpts, source_root
from i18n.translation_group import TranslationGroup


def _excerpt(root, occurrences, msgid="at {0}", is_allowed=lambda: True):
    group = TranslationGroup(msgid)
    group.occurrences = occurrences
    excerpts = SourceExcerpts(str(root), is_allowed)
    excerpts.add("key", [group])
    return excerpts.text_for("key")


def _write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def test_whole_statement_with_format_on_a_later_line(tmp_path):
    _write(tmp_path, "app/release.py", """\
        def show(commit):
            unrelated = 1
            status = _(
                "at {0}"
            ).format(
                commit.short_hash,
            )
            other = 2
        """)
    text = _excerpt(tmp_path, [("app/release.py", "3")])
    assert text.startswith("Source code (app/release.py:3):\n    status = _(\n")
    assert "commit.short_hash" in text
    assert "unrelated" not in text and "other" not in text


def test_statement_with_a_body_ends_where_the_body_starts(tmp_path):
    _write(tmp_path, "a.py", """\
        if ask(_("at {0}")):
            secret = 1
        """)
    text = _excerpt(tmp_path, [("a.py", "1")])
    assert 'if ask(_("at {0}")):' in text
    assert "secret" not in text


def test_long_statement_is_cut_around_the_message(tmp_path):
    items = "".join(f"    'item {n}',\n" for n in range(40))
    (tmp_path / "a.py").write_text(f"x = [\n{items}    _('at {{0}}'),\n{items}]\n", encoding="utf-8")
    text = _excerpt(tmp_path, [("a.py", "42")])
    assert "_('at {0}')" in text
    assert len(text.splitlines()) == MAX_STATEMENT_LINES + 1


@pytest.mark.parametrize("line", ["1", "99", "x", ""])
def test_moved_message_gives_no_excerpt(tmp_path, line):
    _write(tmp_path, "a.py", """\
        moved = 1
        x = _("at {0}")
        """)
    assert _excerpt(tmp_path, [("a.py", line)]) == ""


def test_other_file_types_use_surrounding_lines_containing_the_message(tmp_path):
    (tmp_path / "a.html").write_text("".join(f"<p>{n}</p>\n" for n in range(1, 21)), encoding="utf-8")
    text = _excerpt(tmp_path, [("a.html", "10")], msgid="<p>11</p>")
    assert [line.strip() for line in text.splitlines()[1:]] == [f"<p>{n}</p>" for n in range(7, 14)]
    assert _excerpt(tmp_path, [("a.html", "10")], msgid="<p>18</p>") == ""


def test_python_file_that_cannot_be_parsed_uses_surrounding_lines(tmp_path):
    _write(tmp_path, "a.py", """\
        print "old"
        x = _("at {0}")
        """)
    assert '_("at {0}")' in _excerpt(tmp_path, [("a.py", "2")])


def test_files_outside_the_project_and_hidden_files_are_not_read(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = _write(tmp_path, "outside.py", 'x = _("at {0}")\n')
    _write(root, ".env", "at {0}\n")
    _write(root, ".ssh/config", "at {0}\n")
    for path in ("../outside.py", str(outside), ".env", ".ssh/config", "missing.py", "bad\0name.py"):
        assert _excerpt(root, [(path, "1")]) == "", path


def test_link_out_of_the_project_is_not_followed(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = _write(tmp_path, "outside.py", 'x = _("at {0}")\n')
    try:
        os.symlink(outside, root / "link.py")
    except OSError:
        pytest.skip("symbolic links are not available")
    assert _excerpt(root, [("link.py", "1")]) == ""


def test_number_of_excerpts_is_limited(tmp_path):
    for name in ("a.py", "b.py", "c.py"):
        _write(tmp_path, name, 'x = _("at {0}")\n')
    text = _excerpt(tmp_path, [("a.py", "1"), ("b.py", "1"), ("c.py", "1")])
    assert text.count("Source code (") == MAX_EXCERPTS


def test_permission_is_checked_for_every_request(tmp_path):
    _write(tmp_path, "a.py", 'x = _("at {0}")\n')
    allowed = [True]
    group = TranslationGroup("at {0}")
    group.occurrences = [("a.py", "1")]
    excerpts = SourceExcerpts(str(tmp_path), lambda: allowed[0])
    excerpts.add("key", [group])
    assert excerpts.text_for("key")
    allowed[0] = False
    assert excerpts.text_for("key") == ""
    assert excerpts.text_for("unknown") == ""


def test_source_root_is_the_parent_of_an_opened_locale_folder(tmp_path):
    assert source_root(str(tmp_path / "locale")) == str(tmp_path)
    assert source_root(str(tmp_path / "mylocale")) == str(tmp_path / "mylocale")

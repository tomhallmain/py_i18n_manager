"""Source code around a message, for LLM translation prompts.

References come from a catalog file of the target project and the excerpts may be sent to an
LLM service, so only files inside the project folder are read, and only lines that belong to
the message. Python files are parsed, never executed.
"""

import ast
import functools
import os
import textwrap
import tokenize
from typing import Callable, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from utils.logging_setup import get_logger

from .prompt_context import MAX_OCCURRENCES
from .translation_group import TranslationGroup

logger = get_logger("source_excerpts")

MAX_EXCERPTS = 2
MAX_STATEMENT_LINES = 12
SURROUNDING_LINES = 3
MAX_LINE_LENGTH = 200
MAX_FILE_BYTES = 2_000_000
# How much of a message has to appear in an excerpt of a file that cannot be parsed.
MSGID_CHECK_LENGTH = 20

_PYTHON_SUFFIXES = (".py", ".pyw")
_LOCALE_DIR_NAMES = ("locale", "locales")


class _SourceFile(NamedTuple):
    lines: List[str]
    tree: Optional[ast.AST]


def source_root(project_path: str) -> str:
    """Folder that references are relative to; the parent if the locale folder was opened."""
    path = os.path.abspath(project_path)
    return os.path.dirname(path) if os.path.basename(path) in _LOCALE_DIR_NAMES else path


def _strings_with_lines(node: ast.AST, first: int = 0, last: int = 0) -> Iterator[Tuple[ast.Constant, int, int]]:
    """Every string literal with the line range of the statement it is in.

    A statement with a body, such as ``if`` or ``def``, counts up to where the body starts.
    """
    if isinstance(node, ast.stmt):
        first, last = node.lineno, node.end_lineno
        body = getattr(node, "body", None)
        if body:
            last = max(first, body[0].lineno - 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node, min(first, node.lineno), max(last, node.end_lineno)
    for child in ast.iter_child_nodes(node):
        yield from _strings_with_lines(child, first, last)


def _python_range(tree: ast.AST, line: int, msgids: Sequence[str]) -> Optional[Tuple[int, int]]:
    """Lines of the statement at ``line`` that contains one of ``msgids``; None if it moved."""
    candidates = [
        (last - first, first, last, node.lineno)
        for node, first, last in _strings_with_lines(tree)
        if node.value in msgids and first <= line <= last
    ]
    if not candidates:
        return None
    _size, first, last, literal_line = min(candidates)
    if last - first >= MAX_STATEMENT_LINES:
        first = max(first, min(literal_line - SURROUNDING_LINES, last - MAX_STATEMENT_LINES + 1))
        last = first + MAX_STATEMENT_LINES - 1
    return first, last


def _surrounding_range(lines: Sequence[str], line: int, msgids: Sequence[str]) -> Optional[Tuple[int, int]]:
    """Lines around ``line``; None if the start of the message is not among them."""
    first, last = max(1, line - SURROUNDING_LINES), min(len(lines), line + SURROUNDING_LINES)
    text = " ".join(" ".join(lines[first - 1:last]).split())
    starts = (" ".join(msgid.split())[:MSGID_CHECK_LENGTH] for msgid in msgids)
    return (first, last) if any(start and start in text for start in starts) else None


class SourceExcerpts:
    """Reads excerpts on demand for messages registered beforehand.

    ``add`` copies what it needs from the catalog, so ``text_for`` can run on a worker thread
    while the GUI thread changes the catalog. ``is_allowed`` is asked before every excerpt,
    because the server can be changed while a batch is running.
    """

    def __init__(self, root: str, is_allowed: Callable[[], bool]):
        self._root = os.path.realpath(root)
        self._is_allowed = is_allowed
        self._messages = {}
        self._load = functools.lru_cache(maxsize=8)(self._load_file)
        self._read = functools.lru_cache(maxsize=8)(self._read_excerpts)

    def add(self, key, groups: Iterable[TranslationGroup]) -> None:
        groups = list(groups)
        self._messages[key] = (
            tuple(dict.fromkeys((str(path), str(line)) for g in groups for path, line in g.occurrences or ())),
            tuple(dict.fromkeys(g.key.msgid for g in groups)),
        )

    def is_allowed(self) -> bool:
        """Whether source code may be sent to the server that is configured now."""
        return self._is_allowed()

    def text_for(self, key) -> str:
        """Labelled excerpts for the message; empty if there are none or they are not allowed."""
        if key not in self._messages or not self._is_allowed():
            return ""
        return self._read(*self._messages[key])

    def _read_excerpts(self, occurrences, msgids) -> str:
        excerpts = []
        for path, line in occurrences[:MAX_OCCURRENCES]:
            if len(excerpts) == MAX_EXCERPTS:
                break
            code = self._excerpt(path, line, msgids)
            if code:
                excerpts.append(f"Source code ({path}:{line}):\n{textwrap.indent(code, '    ')}")
        return "\n".join(excerpts)

    def _excerpt(self, path: str, line: str, msgids: Sequence[str]) -> str:
        real_path = self._resolve(path)
        if real_path is None or not line.isdecimal():
            return ""
        try:
            source = self._load(real_path)
        except (OSError, UnicodeError, SyntaxError) as e:
            logger.debug(f"No source excerpt from {path}: {e}")
            return ""
        if source is None:
            return ""
        if source.tree is not None:
            line_range = _python_range(source.tree, int(line), msgids)
        else:
            line_range = _surrounding_range(source.lines, int(line), msgids)
        if line_range is None:
            return ""
        first, last = line_range
        code = textwrap.dedent("\n".join(source.lines[first - 1:last])).strip("\n")
        return "\n".join(text[:MAX_LINE_LENGTH].rstrip() for text in code.split("\n"))

    def _resolve(self, path: str) -> Optional[str]:
        """Real path of a file inside the project, or None. Hidden files such as ``.env`` are out."""
        try:
            real_path = os.path.realpath(os.path.join(self._root, path))
            relative = os.path.relpath(real_path, self._root)
        except ValueError:  # another drive on Windows, or a null byte
            return None
        if any(part.startswith(".") for part in relative.split(os.sep)):  # includes ".."
            return None
        return real_path if os.path.isfile(real_path) else None

    @staticmethod
    def _load_file(real_path: str) -> Optional[_SourceFile]:
        if os.path.getsize(real_path) > MAX_FILE_BYTES:
            return None
        if not real_path.lower().endswith(_PYTHON_SUFFIXES):
            with open(real_path, encoding="utf-8", errors="replace") as f:
                return _SourceFile(f.read().split("\n"), None)
        with tokenize.open(real_path) as f:
            text = f.read()
        try:
            tree = ast.parse(text)
            # Walked once here so that later walks cannot exceed the recursion limit.
            for _node in _strings_with_lines(tree):
                pass
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            tree = None
        return _SourceFile(text.split("\n"), tree)

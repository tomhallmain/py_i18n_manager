"""Detection of gettext plural forms, which are kept in PO files but cannot be edited."""

from typing import Dict

from utils.translations import _


def count_plural_entries(po_path: str) -> int:
    """Number of active ``msgid_plural`` entries in a PO file; obsolete (``#~``) ones are ignored."""
    with open(po_path, "rb") as f:
        return sum(1 for line in f if line.lstrip().startswith(b"msgid_plural"))


def describe_plural_files(plural_files: Dict[str, int]) -> str:
    """One line per file with its number of plural entries."""
    return "\n".join(
        _("{0}: {1} plural entries").format(path, count)
        for path, count in sorted(plural_files.items())
    )


class PluralFormsError(Exception):
    """Raised before a write to files with plural forms that the user has not agreed to.

    ``plural_files`` maps each affected PO file path to its number of plural entries.
    """

    def __init__(self, plural_files: Dict[str, int]):
        self.plural_files = dict(plural_files)
        super().__init__(
            _("Nothing was written, because these files contain plural forms, which cannot be edited here:\n{0}").format(
                describe_plural_files(self.plural_files),
            )
        )

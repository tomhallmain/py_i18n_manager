"""Whether paths lie in allowed folders."""

import os
from typing import Iterable


def is_inside(path: str, roots: Iterable[str]) -> bool:
    """Whether *path*, with links and ``..`` resolved, is one of *roots* or lies in one of them."""
    resolved = os.path.normcase(os.path.realpath(path))
    for root in roots:
        root = os.path.normcase(os.path.realpath(root))
        try:
            if os.path.commonpath([resolved, root]) == root:
                return True
        except ValueError:
            # Different drives.
            continue
    return False

import pytest

from lib.llm import usage
from lib.llm.client import reset_shared_state


@pytest.fixture(autouse=True)
def _fresh_llm_shared_state():
    """Failure counts, health cache, request gates and request counts are process-wide."""
    reset_shared_state()
    usage.reset_usage()
    yield
    reset_shared_state()
    usage.reset_usage()

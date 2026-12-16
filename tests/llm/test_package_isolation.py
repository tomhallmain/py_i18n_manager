"""Guards that lib.llm imports nothing from the app beyond utils, and no Qt, so it
can be moved out of the repository.

Runs in a subprocess: once another test has imported these packages,
sys.modules already holds them and an in-process check proves nothing.
"""

import os
import subprocess
import sys
import textwrap

_PROBE = textwrap.dedent(
    """
    import sys

    BLOCKED = ("PyQt6", "i18n", "ui", "workers", "argostranslate")

    class _Block:
        def find_spec(self, name, path=None, target=None):
            top = name.split(".")[0]
            other_lib = top == "lib" and name != "lib" and not name.startswith("lib.llm")
            if top in BLOCKED or other_lib:
                raise AssertionError("lib.llm imported " + name)
            return None

    sys.meta_path.insert(0, _Block())

    import lib.llm
    import lib.llm.backends.anthropic
    import lib.llm.backends.ollama
    import lib.llm.backends.openai_compat

    print("LLM_ISOLATED_OK")
    """
)


def test_llm_package_imports_only_utils():
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    env = os.environ.copy()
    env["PYTHONPATH"] = project_root + os.pathsep + env.get("PYTHONPATH", "")

    result = subprocess.run(
        [sys.executable, "-c", _PROBE],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    assert "LLM_ISOLATED_OK" in result.stdout

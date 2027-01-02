"""The example repository from the README has the history and the rule that the README shows."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="bash can be the one from WSL. CI runs the script in Git Bash."
)


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("demo") / "repo"
    script = ROOT / "scripts" / "make_demo_repo.sh"
    subprocess.run(["bash", str(script), str(path)], check=True, capture_output=True)
    return path


def test_the_pinned_rule_has_the_id_from_the_readme(demo: Path) -> None:
    rules = json.loads((demo / ".scarfile" / "rules.json").read_text(encoding="utf-8"))

    assert [rule["symbol_id"] for rule in rules] == ["auth/session.py::refresh_session"]
    assert f"  {rules[0]['id']}  refresh_session: " in (ROOT / "README.md").read_text(encoding="utf-8")

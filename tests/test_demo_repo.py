"""The example repository from the README has the history and the rule that the README shows."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from scarfile.cli import app

ROOT = Path(__file__).parent.parent

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="bash can be the one from WSL. CI runs the script in Git Bash."
)


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("demo") / "repo"
    script = ROOT / "scripts" / "make_demo_repo.sh"
    subprocess.run(["bash", str(script), str(path)], check=True, capture_output=True)
    assert CliRunner().invoke(app, ["scan", str(path)]).exit_code == 0
    return path


def _scars(demo: Path, file_path: str) -> dict[str, list[str]]:
    """Return the kinds of scars of each symbol in a file."""
    result = CliRunner().invoke(app, ["explain", file_path, "--format", "json", "--repo", str(demo)])
    places = json.loads(result.stdout)["places"]
    return {
        place["symbol_id"].partition("::")[2]: sorted(scar["signal_type"] for scar in place["scars"])
        for place in places
    }


def test_the_pinned_rule_has_the_id_from_the_readme(demo: Path) -> None:
    rules = json.loads((demo / ".scarfile" / "rules.json").read_text(encoding="utf-8"))

    assert [rule["symbol_id"] for rule in rules] == ["auth/session.py::refresh_session"]
    assert f"  {rules[0]['id']}  refresh_session: " in (ROOT / "README.md").read_text(encoding="utf-8")


def test_the_session_story(demo: Path) -> None:
    assert _scars(demo, "auth/session.py")["refresh_session"] == ["race_condition", "revert"]


def test_the_go_method_broke_twice(demo: Path) -> None:
    assert _scars(demo, "limiter/limiter.go") == {"Limiter.Allow": ["bugfix", "race_condition"]}

"""The README only shows commands and options that exist."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
import typer

from scarfile.cli import app

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")

_BLOCKS = "\n".join(re.findall(r"```(?:bash|json|yaml)\n(.*?)```", README, re.DOTALL))
_INLINE_CODE = "\n".join(re.findall(r"(?<!`)`([^`\n]+)`(?!`)", README))
_COMMAND = re.compile(r"(?:^|\buvx )scarfile(?:@latest)? ([a-z-]+(?: .+?)?)(?:\"\}\]|$)", re.MULTILINE)
COMMANDS = sorted(set(_COMMAND.findall(f"{_BLOCKS}\n{_INLINE_CODE}")))


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_and_option_exists(command: str) -> None:
    name, *arguments = shlex.split(command, comments=True)
    commands = typer.main.get_command(app).commands  # type: ignore[attr-defined]
    if name == "--version":
        return
    assert name in commands
    known = {option for parameter in commands[name].params for option in parameter.opts}
    used = {argument.partition("=")[0] for argument in arguments if argument.startswith("-")}
    assert used <= known


def test_the_readme_has_commands_to_check() -> None:
    names = {command.split()[0] for command in COMMANDS}
    assert {"scan", "explain", "top", "pin", "check", "ack", "claude-hook", "mcp"} <= names

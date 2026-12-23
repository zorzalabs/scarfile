from typer.testing import CliRunner

from scarfile import cli


def test_version_option(monkeypatch) -> None:
    monkeypatch.setattr(cli, "package_version", lambda _name: "1.2.3")

    result = CliRunner().invoke(cli.app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "scarfile 1.2.3"

from importlib.metadata import PackageNotFoundError

from typer.testing import CliRunner

from scarfile import cli, version


def test_version_option(monkeypatch) -> None:
    monkeypatch.setattr(cli, "installed_version", lambda: "1.2.3")

    result = CliRunner().invoke(cli.app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "scarfile 1.2.3"


def test_version_without_an_installed_package(monkeypatch) -> None:
    def not_installed(name: str) -> str:
        raise PackageNotFoundError(name)

    monkeypatch.setattr(version, "version", not_installed)

    result = CliRunner().invoke(cli.app, ["--version"])

    assert result.stdout.strip() == "scarfile unknown"

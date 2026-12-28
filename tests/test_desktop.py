from pathlib import Path

import pytest

from endnote_web import desktop
from endnote_web.desktop import Desktop, DesktopError, on_host, run


def test_a_toolbox_uses_the_keyring_and_the_timer_of_the_host(tmp_path: Path) -> None:
    lookup = ["secret-tool", "lookup", "service", "x"]
    assert on_host(lookup, tmp_path) == ["flatpak-spawn", "--host", *lookup]
    assert on_host(["systemctl", "--user"], tmp_path)[:2] == ["flatpak-spawn", "--host"]
    assert on_host(["pixi", "install"], tmp_path) == ["pixi", "install"]


def test_the_host_runs_each_program_itself(tmp_path: Path) -> None:
    assert on_host(["secret-tool", "lookup"], tmp_path / "missing") == ["secret-tool", "lookup"]


def test_a_program_gets_its_input_and_returns_its_output() -> None:
    assert run(["cat"], "a secret") == "a secret"


def test_a_missing_or_failed_program_is_named() -> None:
    with pytest.raises(DesktopError, match="no-such-program is not installed"):
        run(["no-such-program"])
    with pytest.raises(DesktopError, match="false failed: status 1"):
        run(["false"])


def test_the_installed_program_can_install_itself_through_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = tmp_path / "var/.local/share/endnote-web-sync"
    program.mkdir(parents=True)
    (program / "pixi.toml").write_text("the installed one")
    (tmp_path / "home").symlink_to(tmp_path / "var")
    monkeypatch.setattr(desktop, "SOURCE", program)
    Desktop(tmp_path / "home", lambda _, stdin: stdin).install()
    assert (program / "pixi.toml").read_text() == "the installed one"

import sqlite3
from functools import partial
from pathlib import Path

import httpx
import pytest
from tests.fake import EMAIL, PASSWORD, Fake, reference

from endnote_web import cli
from endnote_web.desktop import OFFLINE, SOURCE, Desktop, DesktopError, Settings
from endnote_web.service import Service


class Programs:
    """Stands in for the keyring, systemd, pixi and the notifications."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.secrets: dict[str, str] = {}
        self.missing: str = "nothing"

    def run(self, command: list[str], stdin: str) -> str:
        self.calls.append(command)
        if self.missing in command:
            msg = f"which failed: no {self.missing}"
            raise DesktopError(msg)
        if command[0] == "secret-tool":
            account = command[-1]
            if command[1] == "store":
                self.secrets[account] = stdin
            elif account not in self.secrets:
                msg = "secret-tool failed: status 1"
                raise DesktopError(msg)
            elif command[1] == "clear":
                del self.secrets[account]
            else:
                return self.secrets[account]
        return ""

    def said(self, program: str) -> list[list[str]]:
        return [call for call in self.calls if call[0] == program]


class Computer:
    """A home folder with the programs of a desktop and a connection to the fake service."""

    def __init__(self, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.home: Path = home
        self.library: Path = home / "Papers" / "Papers.enl"
        self.fake: Fake = Fake([reference(1)])
        self.programs: Programs = Programs()
        self.typed: str = PASSWORD
        monkeypatch.setattr(cli, "Client", self._client)
        monkeypatch.setattr(cli, "Service", partial(Service, wait=self._skip_the_pause))
        monkeypatch.setattr(cli, "getpass", self._type_password)
        monkeypatch.setattr("builtins.input", self._type_email)

    def _skip_the_pause(self, seconds: float) -> None:
        assert seconds > 0

    def _type_password(self, prompt: str) -> str:
        assert prompt
        return self.typed

    def _type_email(self, prompt: str) -> str:
        assert prompt
        return EMAIL

    def _client(self, timeout: float) -> httpx.Client:
        assert timeout > 0
        return self.fake.http()

    def run(self, *arguments: str) -> int:
        return cli.main(list(arguments), Desktop(self.home, self.programs.run))

    def setup(self, *more: str) -> int:
        return self.run("setup", "--output", str(self.library.parent), "--name", "Papers", *more)


@pytest.fixture
def computer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Computer:
    return Computer(tmp_path, monkeypatch)


def test_the_setup_installs_the_program_and_copies_the_library(computer: Computer) -> None:
    assert computer.setup() == 0
    assert computer.library.is_file()
    program = computer.home / ".local/share/endnote-web-sync"
    assert (program / "src/endnote_web/cli.py").is_file()
    assert (program / "pixi.lock").is_file()
    assert computer.programs.said("pixi")[0][-1] == str(program / "pixi.toml")
    link = computer.home / ".local/bin/endnote-sync"
    assert link.readlink() == program / ".pixi/envs/sync/bin/endnote-sync"


def test_the_timer_starts_only_on_request(computer: Computer) -> None:
    computer.setup()
    units = computer.home / ".config/systemd/user"
    assert not units.exists()
    assert computer.programs.said("systemctl") == []
    computer.setup("--timer")
    unit = (units / "endnote-web-sync.service").read_text()
    assert ".pixi/envs/sync/bin/endnote-sync --scheduled" in unit
    assert computer.programs.said("systemctl")[-1][-1] == "endnote-web-sync.timer"


def test_the_password_is_only_in_the_keyring(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    computer.setup()
    assert computer.programs.secrets == {EMAIL: PASSWORD}
    out = capsys.readouterr()
    assert PASSWORD not in out.out + out.err
    assert all(PASSWORD not in part for call in computer.programs.calls for part in call)
    files = [p for p in computer.home.rglob("*") if p.is_file()]
    assert [p for p in files if PASSWORD.encode() in p.read_bytes()] == []


def test_a_wrong_password_changes_nothing(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    computer.typed = "wrong"
    assert computer.setup() == 1
    assert "did not accept" in capsys.readouterr().err
    assert [call[0] for call in computer.programs.calls] == ["which"]
    assert list(computer.home.iterdir()) == []


def test_a_missing_program_stops_the_setup_before_the_password(
    computer: Computer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    computer.programs.missing = "secret-tool"
    monkeypatch.delattr(cli, "getpass")
    assert computer.setup() == 1
    assert "no secret-tool" in capsys.readouterr().err
    assert list(computer.home.iterdir()) == []


def test_a_later_sync_needs_no_person(computer: Computer) -> None:
    computer.setup()
    computer.fake.references.append(reference(2))
    computer.fake.quantity = 2
    assert computer.run("--scheduled") == 0
    assert len(list(computer.library.parent.rglob("*.pdf"))) == 2
    assert computer.programs.said("notify-send") == []


def test_a_scheduled_sync_says_when_it_needs_a_person(computer: Computer) -> None:
    computer.setup()
    computer.programs.secrets.clear()
    assert computer.run("--scheduled") == 1
    assert "endnote-sync setup" in computer.programs.said("notify-send")[0][-1]


def test_a_scheduled_sync_without_a_connection_is_quiet(computer: Computer) -> None:
    computer.setup()
    next(computer.library.parent.rglob("*.pdf")).unlink()
    computer.fake.is_offline = True
    computer.fake.faults = []
    assert computer.run("--scheduled") == OFFLINE
    assert computer.programs.said("notify-send") == []


def test_a_sync_before_the_setup_names_the_command(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    assert computer.run() == 1
    assert "endnote-sync setup" in capsys.readouterr().err


def test_the_missing_files_are_listed_without_a_connection(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    computer.fake.references.append(reference(2, files=[]))
    computer.fake.quantity = 2
    computer.setup()
    capsys.readouterr()
    computer.programs.secrets.clear()
    assert computer.run("missing") == 0
    out = capsys.readouterr().out
    assert "Paper 2" in out
    assert "Paper 1" not in out


def test_a_list_before_the_first_copy_names_the_command(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    computer.setup()
    computer.library.with_suffix(".library.json").unlink()
    assert computer.run("missing") == 1
    assert "run: endnote-sync" in capsys.readouterr().err


def test_the_version_is_the_one_in_both_manifests(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["--version"])
    assert stop.value.code == 0
    shown = capsys.readouterr().out.split()[-1]
    for name in ("pixi.toml", "pyproject.toml"):
        assert f'\nversion = "{shown}"\n' in (SOURCE / name).read_text()


def test_a_later_setup_keeps_the_place_of_the_library(computer: Computer) -> None:
    computer.setup()
    assert computer.run("setup") == 0
    assert Desktop(computer.home).settings().library == computer.library


def test_a_setup_with_another_account_forgets_the_old_password(computer: Computer) -> None:
    desktop = Desktop(computer.home, computer.programs.run)
    desktop.save(Settings("old@example.org", computer.library), "old")
    computer.setup()
    assert list(computer.programs.secrets) == [EMAIL]


@pytest.mark.parametrize("option", [["--output", "x"], ["--name", "x"], ["--timer"]])
def test_an_option_of_the_setup_is_refused_elsewhere(computer: Computer, option: list[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        computer.run(*option)
    assert stop.value.code == 2


def test_damaged_settings_name_the_command(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    computer.setup()
    (computer.home / ".config/endnote-web-sync.json").write_text("{")
    assert computer.run() == 1
    assert "endnote-sync setup" in capsys.readouterr().err


def test_a_full_disk_has_a_plain_message(
    computer: Computer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object, **_options: object) -> None:
        msg = "database or disk is full"
        raise sqlite3.OperationalError(msg)

    computer.setup()
    monkeypatch.setattr(cli, "sync", fail)
    assert computer.run() == 1
    assert capsys.readouterr().err == "endnote-sync: database or disk is full\n"


def test_a_failed_notification_does_not_stop_the_command(computer: Computer) -> None:
    computer.setup()
    computer.programs.secrets.clear()
    computer.programs.missing = "--app-name=EndNote sync"
    assert computer.run("--scheduled") == 1


def test_the_removal_works_without_a_password_in_the_keyring(computer: Computer) -> None:
    computer.setup()
    computer.programs.secrets.clear()
    assert computer.run("remove") == 0
    assert list(computer.home.rglob("*endnote*")) == []


def test_the_removal_keeps_the_library(computer: Computer) -> None:
    computer.setup("--timer")
    assert computer.run("remove") == 0
    assert computer.programs.secrets == {}
    assert computer.library.is_file()
    left = {p.name for p in computer.home.rglob("*endnote*")}
    assert left == set()


def test_a_command_of_another_program_is_not_replaced(computer: Computer) -> None:
    link = computer.home / ".local/bin/endnote-sync"
    link.parent.mkdir(parents=True)
    link.write_text("other")
    assert computer.setup() == 1
    assert link.read_text() == "other"

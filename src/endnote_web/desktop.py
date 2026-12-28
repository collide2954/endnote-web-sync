"""The parts of the desktop that a sync without a person needs.

The password is in the keyring of the desktop, through secret-tool. A timer of systemd starts the
sync, and a notification says when it needs a person.
"""

import json
import shutil
import subprocess
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import cast

NAME = "endnote-web-sync"
COMMAND = "endnote-sync"
SOURCE = Path(__file__).parents[2]
TOOLBOX = Path("/run/.toolboxenv")  # a file that each Toolbx container has
HOST_PROGRAMS = ("secret-tool", "systemctl", "notify-send")
OFFLINE = 75  # the exit status for "try again later" of sysexits.h
UNIT = f"""\
[Unit]
Description=Sync the EndNote Web library

[Service]
Type=oneshot
ExecStart=%h/.local/share/{NAME}/.pixi/envs/sync/bin/{COMMAND} --scheduled
SuccessExitStatus={OFFLINE}
"""
TIMER = """\
[Unit]
Description=Sync the EndNote Web library every four hours

[Timer]
OnCalendar=*-*-* 00/4:00:00
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
"""

type Runner = Callable[[list[str], str], str]


class DesktopError(Exception):
    """A program of the desktop is missing or has failed."""


@dataclass(frozen=True, slots=True)
class Settings:
    """The account, and the .enl file of its copy."""

    email: str
    library: Path


def on_host(command: list[str], toolbox: Path = TOOLBOX) -> list[str]:
    """Return `command` in the form that runs it on the host, also from a Toolbx container.

    The keyring, the timer and the notifications belong to the host. pixi runs where it is, since a
    container shares the home folder.
    """
    is_for_host = command[0] in {"which", *HOST_PROGRAMS}
    return ["flatpak-spawn", "--host", *command] if is_for_host and toolbox.exists() else command


def run(command: list[str], stdin: str = "") -> str:
    """Run a program and return its output.

    Raises:
        DesktopError: when the program is missing or fails.
    """
    name = command[0]
    command = on_host(command)
    program = shutil.which(command[0])
    if program is None:
        msg = f"the program {command[0]} is not installed"
        raise DesktopError(msg)
    done = subprocess.run(  # noqa: S603 - the commands are lists of this module, never a shell
        [program, *command[1:]], input=stdin, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        msg = f"{name} failed: {done.stderr.strip() or f'status {done.returncode}'}"
        raise DesktopError(msg)
    return done.stdout


class Desktop:
    """The settings, the keyring entry, the installed program and the timer in a home folder."""

    def __init__(self, home: Path | None = None, runner: Runner = run) -> None:
        """Use `home` for the files and `runner` for the programs."""
        home = home or Path.home()
        self._run: Runner = runner
        self._settings: Path = home / ".config" / f"{NAME}.json"
        self._units: Path = home / ".config" / "systemd" / "user"
        self._program: Path = home / ".local" / "share" / NAME
        self._link: Path = home / ".local" / "bin" / COMMAND

    def check(self) -> None:
        """Check that the programs of the desktop are there, before a person types a password.

        Raises:
            DesktopError: when a program is missing.
        """
        self._run(["which", *HOST_PROGRAMS], "")

    def last_settings(self) -> Settings | None:
        """Return the saved settings, or nothing when they are missing or damaged."""
        try:
            own = cast("dict[str, str]", json.loads(self._settings.read_text("utf-8")))
            return Settings(own["email"], Path(own["library"]))
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return None

    def settings(self) -> Settings:
        """Return the saved settings.

        Raises:
            DesktopError: when the setup did not run yet, or its file is damaged.
        """
        own = self.last_settings()
        if own is None:
            msg = f"there are no settings to read, so run: {COMMAND} setup"
            raise DesktopError(msg)
        return own

    def save(self, settings: Settings, password: str) -> None:
        """Save the settings in a file, and the password in the keyring.

        The keyring forgets the password of an account that was used before.
        """
        old = self.last_settings()
        key = _key(settings.email)
        self._run(["secret-tool", "store", "--label=EndNote Web sync", *key], password)
        if self.password(settings.email) != password:
            msg = "the keyring did not return the password that was saved"
            raise DesktopError(msg)
        if old is not None and old.email != settings.email:
            self._forget(old.email)
        self._settings.parent.mkdir(parents=True, exist_ok=True)
        content = {"email": settings.email, "library": str(settings.library)}
        self._settings.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")

    def password(self, email: str) -> str:
        """Return the password from the keyring.

        Raises:
            DesktopError: when the keyring is locked or does not have it.
        """
        try:
            return self._run(["secret-tool", "lookup", *_key(email)], "").removesuffix("\n")
        except DesktopError as error:
            msg = f"the keyring has no password for EndNote Web, so run: {COMMAND} setup"
            raise DesktopError(msg) from error

    def _forget(self, email: str) -> None:
        """Remove a password from the keyring, if there is one."""
        try:
            self.password(email)
        except DesktopError:
            return
        self._run(["secret-tool", "clear", *_key(email)], "")

    def install(self) -> None:
        """Copy the program to the home folder, so the timer does not need this folder."""
        if self._link.exists() and not self._link.is_symlink():
            msg = f"{self._link} is a file of another program"
            raise DesktopError(msg)
        if self._program.resolve() != SOURCE.resolve():
            self._program.mkdir(parents=True, exist_ok=True)
            for name in ("pixi.toml", "pixi.lock", "pyproject.toml"):
                shutil.copyfile(SOURCE / name, self._program / name)
            skip = shutil.ignore_patterns("__pycache__")
            shutil.copytree(SOURCE / "src", self._program / "src", ignore=skip, dirs_exist_ok=True)
        manifest = str(self._program / "pixi.toml")
        self._run(["pixi", "install", "--frozen", "-e", "sync", "--manifest-path", manifest], "")
        self._link.parent.mkdir(parents=True, exist_ok=True)
        self._link.unlink(missing_ok=True)
        self._link.symlink_to(self._program / ".pixi" / "envs" / "sync" / "bin" / COMMAND)

    def start_timer(self) -> None:
        """Start the sync every four hours, from now on and after each login."""
        self._units.mkdir(parents=True, exist_ok=True)
        (self._units / f"{NAME}.service").write_text(UNIT, encoding="utf-8")
        (self._units / f"{NAME}.timer").write_text(TIMER, encoding="utf-8")
        self._run(["systemctl", "--user", "daemon-reload"], "")
        self._run(["systemctl", "--user", "enable", "--now", f"{NAME}.timer"], "")

    def remove(self) -> None:
        """Remove the timer, the password, the settings and the program. The library stays."""
        settings = self.settings()
        if (self._units / f"{NAME}.timer").is_file():
            self._run(["systemctl", "--user", "disable", "--now", f"{NAME}.timer"], "")
        for suffix in ("service", "timer"):
            (self._units / f"{NAME}.{suffix}").unlink(missing_ok=True)
        self._run(["systemctl", "--user", "daemon-reload"], "")
        self._forget(settings.email)
        if self._link.is_symlink():
            self._link.unlink()
        self._settings.unlink()
        shutil.rmtree(self._program, ignore_errors=True)

    def notify(self, message: str) -> None:
        """Show a notification, if the desktop can."""
        with suppress(DesktopError):
            self._run(
                ["notify-send", "--app-name=EndNote sync", "EndNote sync stopped", message], ""
            )


def _key(email: str) -> list[str]:
    return ["service", NAME, "account", email]

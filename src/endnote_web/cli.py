"""The endnote-sync command."""

import argparse
import sqlite3
import sys
from contextlib import closing
from getpass import getpass
from importlib.metadata import version
from pathlib import Path

from httpx import Client, HTTPError, TransportError

from endnote_web.desktop import NAME as PROGRAM
from endnote_web.desktop import OFFLINE, Desktop, DesktopError, Settings
from endnote_web.screen import Screen, missing, summary
from endnote_web.service import Service, ServiceError
from endnote_web.sync import Result, SyncError, saved_references, sync

FOLDER = Path.home() / "Documents" / "EndNote"
NAME = "My EndNote Library"


class Options(argparse.Namespace):
    """The options of the command."""

    action: str = "sync"
    output: Path | None = None
    name: str | None = None
    accept_removals: bool = False
    timer: bool = False
    scheduled: bool = False


def _parse(arguments: list[str] | None) -> Options:
    parser = argparse.ArgumentParser(
        prog="endnote-sync",
        description="Keep a copy of your EndNote Web library and its PDF files on this computer.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version(PROGRAM)}")
    parser.add_argument(
        "action",
        nargs="?",
        default="sync",
        choices=["sync", "missing", "setup", "remove"],
        help="sync now (default), list what has no file, set up, or remove and keep the library",
    )
    parser.add_argument("--output", type=Path, help=f"for setup, the folder ({FOLDER})")
    parser.add_argument("--name", help=f"for setup, the name of the library ({NAME})")
    parser.add_argument(
        "--accept-removals",
        action="store_true",
        help="sync although more than half of the references are gone from EndNote Web",
    )
    parser.add_argument(
        "--timer", action="store_true", help="for setup, also sync every four hours without you"
    )
    parser.add_argument("--scheduled", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args(arguments, Options())
    if options.action != "setup" and (options.output or options.name or options.timer):
        parser.error("--output, --name and --timer belong to the setup: endnote-sync setup ...")
    return options


def _library(options: Options, last: Settings | None) -> Path:
    """Return the .enl file for a setup. A later setup keeps the place unless told otherwise."""
    folder = options.output or (last.library.parent if last else FOLDER)
    name = options.name or (last.library.stem if last else NAME)
    return folder.expanduser().absolute() / f"{name}.enl"


def _setup(desktop: Desktop, http: Client, options: Options, screen: Screen) -> Result:
    desktop.check()
    email = input("EndNote email: ").strip()
    password = getpass("EndNote password: ")
    service = Service(http)
    screen.wait("Signing in …")
    service.sign_in(email, password)
    library = _library(options, desktop.last_settings())
    screen.wait("Installing the program …")
    desktop.save(Settings(email, library), password)
    desktop.install()
    screen.wait("Copying the library …")
    result = sync(service, library, screen.downloaded, accept_removals=options.accept_removals)
    if options.timer:
        desktop.start_timer()
    return result


def _sync(desktop: Desktop, http: Client, options: Options, screen: Screen) -> Result:
    settings = desktop.settings()
    service = Service(http)
    screen.wait("Checking EndNote Web …")
    service.sign_in(settings.email, desktop.password(settings.email))
    accept = options.accept_removals
    return sync(service, settings.library, screen.downloaded, accept_removals=accept)


def _missing(desktop: Desktop, screen: Screen) -> str:
    references = saved_references(desktop.settings().library)
    if not references:
        msg = "this computer has no copy yet, so run: endnote-sync"
        raise SyncError(msg)
    return missing(references, screen)


def main(arguments: list[str] | None = None, desktop: Desktop | None = None) -> int:
    """Run the command and return its exit status."""
    options = _parse(arguments)
    desktop = desktop or Desktop()
    screen = Screen()
    try:
        if options.action == "remove":
            desktop.remove()
            print("the sync is removed, and the library stays where it is")
            return 0
        if options.action == "missing":
            print(_missing(desktop, screen))
            return 0
        is_setup = options.action == "setup"
        with closing(screen), Client(timeout=60) as http:
            result = (_setup if is_setup else _sync)(desktop, http, options, screen)
        if options.scheduled and result.failed:
            desktop.notify(
                f"{len(result.failed)} files did not arrive. To see them, run endnote-sync"
            )
    except TransportError as error:
        print(f"endnote-sync: no connection to EndNote Web: {error}", file=sys.stderr)
        return OFFLINE
    except (ServiceError, SyncError, DesktopError, HTTPError, OSError, sqlite3.Error) as error:
        print(f"endnote-sync: {error}", file=sys.stderr)
        if options.scheduled:
            desktop.notify(str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nstopped", file=sys.stderr)
        return 130
    print(summary(result, screen))
    if is_setup:
        print(f"\nThe library is {desktop.settings().library}\nTo sync it again, run: endnote-sync")
    return 1 if result.failed else 0


if __name__ == "__main__":
    sys.exit(main())

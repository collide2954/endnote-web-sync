"""The endnote-sync command."""

import argparse
import sys
from getpass import getpass
from pathlib import Path

from httpx import Client, HTTPError, TransportError

from endnote_web.desktop import OFFLINE, Desktop, DesktopError, Settings
from endnote_web.service import Service, ServiceError
from endnote_web.sync import Result, SyncError, sync

FOLDER = Path.home() / "Documents" / "EndNote"
NAME = "My EndNote Library"


class Options(argparse.Namespace):
    """The options of the command."""

    action: str = "sync"
    output: Path = FOLDER
    name: str = NAME
    accept_removals: bool = False
    timer: bool = False
    scheduled: bool = False


def _parse(arguments: list[str] | None) -> Options:
    parser = argparse.ArgumentParser(
        prog="endnote-sync",
        description="Keep a copy of your EndNote Web library and its PDF files on this computer.",
    )
    parser.add_argument(
        "action",
        nargs="?",
        default="sync",
        choices=["sync", "setup", "remove"],
        help="sync now (the default), set up the sync, or remove it and keep the library",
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
    return parser.parse_args(arguments, Options())


def summary(result: Result) -> str:
    """Return what a sync did, for a person."""
    lines = [
        f"{result.references} references, {result.files} files, {result.downloaded} new downloads"
    ]
    parts = [
        (result.without_files, "references have no file in EndNote Web"),
        (result.edited, "files were edited here and stay as they are"),
        (
            result.set_aside,
            "edited files changed in EndNote Web too, and were kept under new names",
        ),
        (result.failed, "files are missing, and the next sync tries them again"),
    ]
    for names, meaning in parts:
        if names:
            lines += [f"{len(names)} {meaning}:", *(f"  {name}" for name in names)]
    return "\n".join(lines)


def _setup(desktop: Desktop, http: Client, options: Options) -> Result:
    desktop.check()
    email = input("EndNote email: ").strip()
    password = getpass("EndNote password: ")
    service = Service(http)
    service.sign_in(email, password)
    library = options.output.expanduser().absolute() / f"{options.name}.enl"
    print("signed in, now installing the program")
    desktop.save(Settings(email, library), password)
    desktop.install()
    result = sync(service, library, print, accept_removals=options.accept_removals)
    if options.timer:
        desktop.start_timer()
    print(f"the library is {library}\nto sync it again, run: endnote-sync")
    return result


def _sync(desktop: Desktop, http: Client, options: Options) -> Result:
    settings = desktop.settings()
    service = Service(http)
    service.sign_in(settings.email, desktop.password(settings.email))
    return sync(service, settings.library, print, accept_removals=options.accept_removals)


def main(arguments: list[str] | None = None, desktop: Desktop | None = None) -> int:
    """Run the command and return its exit status."""
    options = _parse(arguments)
    desktop = desktop or Desktop()
    try:
        if options.action == "remove":
            desktop.remove()
            print("the sync is removed, and the library stays where it is")
            return 0
        with Client(timeout=60) as http:
            is_setup = options.action == "setup"
            result = (_setup if is_setup else _sync)(desktop, http, options)
        if options.scheduled and result.failed:
            desktop.notify(f"{len(result.failed)} files are missing. To see them, run endnote-sync")
    except TransportError as error:
        print(f"endnote-sync: no connection to EndNote Web: {error}", file=sys.stderr)
        return OFFLINE
    except (ServiceError, SyncError, DesktopError, HTTPError, OSError) as error:
        print(f"endnote-sync: {error}", file=sys.stderr)
        if options.scheduled:
            desktop.notify(str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nstopped", file=sys.stderr)
        return 130
    print(summary(result))
    return 1 if result.failed else 0


if __name__ == "__main__":
    sys.exit(main())

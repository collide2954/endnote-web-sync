"""Brings the copy on this computer in line with EndNote Web: references, groups and files.

The sync goes one way. A file that somebody edited on this computer is never overwritten.
"""

import fcntl
import hashlib
import json
import re
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import httpx

from endnote_web.library import FIGURE, Attachment, write
from endnote_web.service import Json, Record, Service, ServiceError, StopError, records, text

LONGEST_NAME = 200  # bytes, since Linux allows 255 for a file name
SMALL_LIBRARY = 20  # references, below which a large loss is no sign of a fault
EXTENSION = re.compile(r"\.\w{1,10}")
UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
GUID = re.compile(r"[\w-]+")


class SyncError(Exception):
    """The sync stopped before it changed the library."""


@dataclass(slots=True)
class Result:
    """What a sync did. `failed` has a line for each file that did not arrive."""

    references: int = 0
    files: int = 0
    downloaded: int = 0
    without_files: int = 0
    edited: list[str] = field(default_factory=list)
    set_aside: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def file_name(name: str) -> str:
    """Return `name` as a safe name for a file, with its extension."""
    name = UNSAFE.sub("_", name).strip().lstrip(".") or "file"
    suffix = Path(name).suffix
    if EXTENSION.fullmatch(suffix) is None:
        suffix = ""  # the text after a full stop in a title is no extension
    stem = name.removesuffix(suffix).encode()[: LONGEST_NAME - len(suffix.encode())]
    return stem.decode(errors="ignore") + suffix


def _guid(value: str) -> str:
    if GUID.fullmatch(value) is None:
        msg = f"EndNote Web sent an identifier with an unknown form: {value!r}"
        raise ServiceError(msg)
    return value


def _folder(key: str) -> str:
    """Return a folder of ten digits, as EndNote has. The same file always gets the same one."""
    return f"{int(hashlib.sha256(key.encode()).hexdigest(), 16) % 10**10:010}"


def attachments(record: Record) -> list[Attachment]:
    """Return the attached files of a reference, and its figure."""
    reference = _guid(text(record["guid"]))
    out: list[Attachment] = []
    for file in records(record.get("files")):
        guid = _guid(text(file["guid"]))
        size = text(file.get("size"))
        out.append(
            Attachment(
                reference=reference,
                path=f"{_folder(guid)}/{file_name(text(file.get('name')))}",
                address=f"/download/references/{reference}/files/{guid}",
                size=int(size) if size.isdecimal() else None,
            )
        )
    figure = text(record.get("figureUrl"))
    if figure.startswith("/"):
        name = file_name(text(record.get("figureFilename")))
        path = f"{_folder(reference + figure)}/{name}"
        out.append(Attachment(reference, path, f"/download{figure}", None, FIGURE))
    return out


def read_references(service: Service, outline: Record) -> list[Record]:
    """Return all references outside the trash, the oldest first.

    Raises:
        ServiceError: when the number of references differs from the number in `outline`.
    """
    stats = outline.get("referenceStats")
    counts = stats if isinstance(stats, dict) else {}
    pages, expected = (text(counts.get(k)) for k in ("referencePages", "referencesQuantity"))
    if not pages.isdecimal() or not expected.isdecimal():
        msg = "EndNote Web did not send the number of references"
        raise ServiceError(msg)
    found: dict[str, Record] = {}
    for page in range(1, int(pages) + 1):
        found |= {text(record["guid"]): record for record in service.references(page)}
    if len(found) != int(expected):
        msg = f"EndNote Web has {expected} references but sent {len(found)}, so nothing changed"
        raise ServiceError(msg)
    return sorted(found.values(), key=lambda r: (text(r.get("createdTimestamp")), text(r["guid"])))


def _saved_json(path: Path) -> dict[str, Json]:
    """Return a JSON file of an earlier sync. A missing or damaged one is empty, and comes back."""
    try:
        content = cast("Json", json.loads(path.read_text("utf-8")))
    except (FileNotFoundError, ValueError):
        return {}
    return content if isinstance(content, dict) else {}


@dataclass(frozen=True, slots=True)
class Download:
    """The size and the SHA-256 of a file after its download."""

    size: int
    digest: str


def _measure(path: Path) -> Download:
    with path.open("rb") as file:
        return Download(path.stat().st_size, hashlib.file_digest(file, "sha256").hexdigest())


class Files:
    """The folder with the attached files, and the state that each one had after its download.

    A file with another state than after its download was edited on this computer.
    """

    def __init__(self, data: Path) -> None:
        """Use the PDF folder in `data`, the data folder of a library."""
        self._folder: Path = data / "PDF"
        self._list: Path = data / "sync.json"
        self._downloads: dict[str, Download] = {}
        for name, saved in _saved_json(self._list).items():
            own = saved if isinstance(saved, dict) else {}  # it was a number before 2026.12.28.2
            size, digest = text(own.get("size")), text(own.get("sha256"))
            if size.isdecimal() and digest:
                self._downloads[name] = Download(int(size), digest)

    def has(self, file: Attachment) -> bool:
        """Return whether this computer has `file`, maybe in an older state."""
        return (self._folder / file.path).is_file()

    def update(self, service: Service, file: Attachment, result: Result) -> None:
        """Download `file` if it is missing or has changed in EndNote Web."""
        self._follow_new_name(file)
        path = self._folder / file.path
        own = path.stat().st_size if path.is_file() else None
        before = self._downloads.get(file.path)
        if own is not None and file.size in {None, own}:
            if before is None or before.size != own:
                self._downloads[file.path] = _measure(path)
            return
        is_edited = own is not None and _measure(path) != before
        if is_edited and before is not None and file.size == before.size:
            result.edited.append(path.name)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        try:
            size = service.download(file.address, part)
            if file.size is not None and size != file.size:
                msg = f"got {size} bytes in place of {file.size}"
                raise ServiceError(msg)
            if is_edited:
                result.set_aside.append(path.rename(_free(path)).name)
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
        self._downloads[file.path] = _measure(path)
        result.downloaded += 1

    def _follow_new_name(self, file: Attachment) -> None:
        """Give a file the name that it now has in EndNote Web. Each file has its own folder."""
        path = self._folder / file.path
        for old in [name for name in self._downloads if Path(name).parent.name == path.parent.name]:
            if old != file.path and (self._folder / old).is_file() and not path.exists():
                (self._folder / old).rename(path)
                self._downloads[file.path] = self._downloads.pop(old)

    def save(self) -> None:
        """Write the list of downloads."""
        content = {k: {"size": v.size, "sha256": v.digest} for k, v in self._downloads.items()}
        _replace(self._list, json.dumps(content, indent=2, ensure_ascii=False) + "\n")


def _free(path: Path) -> Path:
    """Return a name beside `path` that no file has, for a copy that was edited here."""
    number = 1
    while True:
        mark = "edited here" if number == 1 else f"edited here {number}"
        own = path.with_name(f"{path.stem} ({mark}){path.suffix}")
        if not own.exists():
            return own
        number += 1


def _replace(path: Path, content: str) -> None:
    new = path.with_name(path.name + ".new")
    new.write_text(content, encoding="utf-8")
    new.replace(path)


@contextmanager
def _only_one(data: Path) -> Generator[None]:
    """Keep a second sync of the same library out."""
    data.mkdir(parents=True, exist_ok=True)
    with (data / "sync.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            msg = "another sync of this library is running"
            raise SyncError(msg) from error
        yield


def saved_references(library: Path) -> list[Record]:
    """Return the references of the copy on this computer, and none before the first sync."""
    return records(_saved_json(library.with_suffix(".library.json")).get("references"))


def _check_loss(library: Path, count: int) -> None:
    """Stop when more than half of the references are gone, which points to a fault."""
    before = len(saved_references(library))
    if before >= SMALL_LIBRARY and count < before / 2:
        msg = (
            f"EndNote Web has {count} references, and this computer has {before}. Nothing changed."
            " If you deleted them, run: endnote-sync --accept-removals"
        )
        raise SyncError(msg)


def sync(
    service: Service,
    library: Path,
    report: Callable[[str], None],
    *,
    accept_removals: bool = False,
) -> Result:
    """Bring `library`, an .enl file, and its data folder in line with EndNote Web.

    No file is deleted. The library is written again only when something has changed. `report` gets
    the name of each new file.
    """
    data = library.with_suffix(".Data")
    raw = library.with_suffix(".library.json")
    with _only_one(data):
        outline = service.outline()
        references = read_references(service, outline)
        if not accept_removals:
            _check_loss(library, len(references))
        files = Files(data)
        result = Result(references=len(references))
        present: list[Attachment] = []
        try:
            for record in references:
                own = attachments(record)
                for file in own:
                    before = result.downloaded
                    name = Path(file.path).name
                    try:
                        files.update(service, file, result)
                    except (httpx.ConnectError, httpx.ConnectTimeout, StopError):
                        raise  # every other file would fail too
                    except (ServiceError, httpx.HTTPError) as error:
                        result.failed.append(f"{name}: {error}")
                    if result.downloaded > before:
                        report(name)
                    if files.has(file):
                        present.append(file)
                if not own:
                    result.without_files += 1
        finally:
            files.save()
        result.files = len(present)
        content = {"outline": outline, "references": references}
        new = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
        is_same = library.is_file() and raw.is_file() and raw.read_text("utf-8") == new
        if not is_same or result.downloaded or result.failed:
            write(library, references, present)
            _replace(raw, new)  # last, so a stopped sync writes the library again
        return result

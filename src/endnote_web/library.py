"""Writes references as an EndNote library, which is an SQLite database.

The tables hold the columns that open source readers of EndNote libraries use. EndNote itself has
more tables, so this file is for those readers. Nobody has opened it with the desktop program.
"""

import shutil
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from endnote_web.service import Json, Record, ServiceError, text

ATTACHMENT = 1
FIGURE = 2
# The number of a reference type in the web service, and its number in a library.
TYPES = {
    2: 13, 3: 12, 4: 17, 5: 7, 6: 1, 7: 18, 8: 44, 9: 6, 10: 3, 12: 16, 13: 31, 14: 19, 17: 0,
    19: 8, 20: 11, 21: 21, 23: 5, 24: 45, 25: 15, 26: 4, 27: 10, 28: 9, 31: 22, 32: 2, 34: 37,
    36: 20, 37: 25, 38: 26, 39: 27, 40: 14, 41: 23, 42: 24, 43: 28, 44: 29, 45: 30, 46: 32,
    47: 33, 48: 34, 49: 35, 50: 36, 51: 38, 52: 39, 53: 40, 54: 41, 55: 42, 56: 43, 57: 46,
    58: 47, 59: 48, 60: 49, 61: 50, 62: 51, 63: 52, 64: 53, 65: 54, 66: 55, 67: 56, 68: 57,
}  # fmt: skip
# The columns with text, and the field of the web service that fills each one.
COLUMNS = {
    "author": "authors",
    "year": "year",
    "title": "title",
    "pages": "pages",
    "secondary_title": "secondaryTitle",
    "volume": "volume",
    "number": "number",
    "number_of_volumes": "numberOfVolumes",
    "secondary_author": "secondaryAuthors",
    "place_published": "placePublished",
    "publisher": "publisher",
    "subsidiary_author": "subsidiaryAuthors",
    "edition": "edition",
    "keywords": "keywords",
    "type_of_work": "typeOfWork",
    "date": "date",
    "abstract": "abstract",
    "label": "label",
    "url": "url",
    "tertiary_title": "tertiaryTitle",
    "tertiary_author": "tertiaryAuthors",
    "notes": "notes",
    "isbn": "isbn",
    "custom_1": "custom1",
    "custom_2": "custom2",
    "custom_3": "custom3",
    "custom_4": "custom4",
    "alternate_title": "alternateTitle",
    "accession_number": "accessionNumber",
    "call_number": "callNumber",
    "short_title": "shortTitle",
    "custom_5": "custom5",
    "custom_6": "custom6",
    "section": "section",
    "original_publication": "originalPublication",
    "reprint_edition": "reprintEdition",
    "reviewed_item": "reviewedItem",
    "author_address": "authorAddress",
    "caption": "caption",
    "custom_7": "custom7",
    "electronic_resource_number": "electronicResourceNumber",
    "translated_author": "translatedAuthors",
    "translated_title": "translatedTitle",
    "name_of_database": "nameOfDatabase",
    "database_provider": "databaseProvider",
    "research_notes": "researchNotes",
    "language": "language",
    "access_date": "accessDate",
    "read_status": "readStatus",
    "custom_8": "custom8",
}

NUMBERS = ("reference_type", "added_to_library", "record_last_updated")
NAMES = (*NUMBERS, *COLUMNS)
REFS = f"""
CREATE TABLE refs(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trash_state INTEGER NOT NULL DEFAULT 0,
    {", ".join(f"{name} INTEGER NOT NULL DEFAULT 0" for name in NUMBERS)},
    {", ".join(f"{name} TEXT NOT NULL DEFAULT ''" for name in COLUMNS)}
)"""
FILES = """
CREATE TABLE file_res(refs_id INTEGER, file_path TEXT, file_type INTEGER, file_pos INTEGER)"""
# Every name in this statement is a constant of this module.
INSERT = f"INSERT INTO refs({', '.join(NAMES)}) VALUES ({', '.join('?' * len(NAMES))})"  # noqa: S608


@dataclass(frozen=True, slots=True)
class Attachment:
    """A file of a reference, with its path in the PDF folder of the library."""

    reference: str
    path: str
    address: str
    size: int | None
    kind: int = ATTACHMENT


def reference_type(record: Record) -> int:
    """Return the number that a library has for the type of `record`.

    Raises:
        ServiceError: when the web service sends a type that is not in `TYPES`.
    """
    own = text(record.get("referenceType"))
    if not own.isdecimal() or int(own) not in TYPES:
        msg = f"EndNote Web sent the unknown reference type {own!r}"
        raise ServiceError(msg)
    return TYPES[int(own)]


def _seconds(value: Json) -> int:
    own = text(value)
    return int(own) if own.isdecimal() else 0


def _column(value: Json) -> str:
    """Return a field as a library stores it. Persons, keywords and links end with a return."""
    return "\r".join(map(text, value)) if isinstance(value, list) else text(value)


def write(path: Path, references: Iterable[Record], attachments: Iterable[Attachment]) -> None:
    """Write the library `path`, and the second copy of it that EndNote keeps in its data folder.

    An older library at `path` stays as it is until the new one is complete.
    """
    new = path.with_name(path.name + ".new")
    new.unlink(missing_ok=True)
    with closing(sqlite3.connect(new)) as database, database:
        database.execute(REFS)
        database.execute(FILES)
        numbers: dict[str, int | None] = {}
        for record in references:
            row = (
                reference_type(record),
                _seconds(record.get("createdTimestamp")),
                _seconds(record.get("updatedTimestamp")),
                *(_column(record.get(field)) for field in COLUMNS.values()),
            )
            numbers[text(record["guid"])] = database.execute(INSERT, row).lastrowid
        places = dict.fromkeys(numbers, 0)
        for file in attachments:
            row = (numbers[file.reference], file.path, file.kind, places[file.reference])
            database.execute("INSERT INTO file_res VALUES (?, ?, ?, ?)", row)
            places[file.reference] += 1
    copy = path.with_suffix(".Data") / "sdb" / "sdb.eni"
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(new, copy)
    new.replace(path)

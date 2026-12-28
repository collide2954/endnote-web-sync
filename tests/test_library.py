import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.fake import record

from endnote_web.library import FIGURE, Attachment, reference_type, write
from endnote_web.service import ServiceError


def rows(path: Path, query: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(path)) as database:
        return database.execute(query).fetchall()


def test_a_type_gets_the_number_of_the_desktop_program() -> None:
    assert reference_type(record(1, referenceType="17")) == 0  # Journal Article
    assert reference_type(record(1, referenceType="12")) == 16  # Web Page
    assert reference_type(record(1, referenceType="34")) == 37  # Unpublished Work


@pytest.mark.parametrize("kind", ["999", "", None])
def test_an_unknown_type_is_an_error(kind: str | None) -> None:
    with pytest.raises(ServiceError, match="unknown reference type"):
        reference_type(record(1, referenceType=kind))


def test_the_library_has_the_fields_of_each_reference(tmp_path: Path) -> None:
    library = tmp_path / "Papers.enl"
    write(library, [record(1), record(2, url=["https://a.example", "https://b.example"])], [])
    query = "SELECT id, trash_state, author, year, secondary_title, volume, url FROM refs"
    authors = "Garcia, Ana\rMüller, Jörg"
    assert rows(library, query) == [
        (1, 0, authors, "2019", "Journal of Rivers", "", ""),
        (2, 0, authors, "2019", "Journal of Rivers", "", "https://a.example\rhttps://b.example"),
    ]
    assert rows(library, "SELECT added_to_library FROM refs WHERE id = 1") == [(1_700_000_001,)]


def test_files_keep_their_order_and_kind(tmp_path: Path) -> None:
    library = tmp_path / "Papers.enl"
    files = [
        Attachment("ref-2", "0000000001/a.pdf", "", None),
        Attachment("ref-2", "0000000002/b.png", "", None, FIGURE),
    ]
    write(library, [record(1), record(2)], files)
    assert rows(library, "SELECT * FROM file_res") == [
        (2, "0000000001/a.pdf", 1, 0),
        (2, "0000000002/b.png", 2, 1),
    ]


def test_the_data_folder_has_a_copy_of_the_database(tmp_path: Path) -> None:
    library = tmp_path / "Papers.enl"
    write(library, [record(1)], [])
    assert (tmp_path / "Papers.Data/sdb/sdb.eni").read_bytes() == library.read_bytes()


def test_a_failed_write_keeps_the_older_library(tmp_path: Path) -> None:
    library = tmp_path / "Papers.enl"
    write(library, [record(1)], [])
    with pytest.raises(ServiceError):
        write(library, [record(2, referenceType="999")], [])
    assert rows(library, "SELECT title FROM refs") == [("Paper 1",)]

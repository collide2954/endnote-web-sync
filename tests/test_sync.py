import fcntl
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import httpx
import pytest
from tests.fake import PDF, Fake, record, reference

from endnote_web.library import FIGURE
from endnote_web.service import PAGE_SIZE, ServiceError
from endnote_web.sync import Result, SyncError, attachments, file_name, sync

NEW = PDF + b" with a highlight from EndNote Web"
MINE = PDF + b" with my own notes"


def run(fake: Fake, folder: Path, *, accept_removals: bool = False) -> Result:
    library = folder / "Papers.enl"
    return sync(fake.service(), library, lambda _: None, accept_removals=accept_removals)


def pdfs(folder: Path) -> dict[str, bytes]:
    paths = (folder / "Papers.Data/PDF").rglob("*")
    return {p.name: p.read_bytes() for p in sorted(paths) if p.is_file()}


def pdf(folder: Path, name: str = "Garcia 1.pdf") -> Path:
    return next((folder / "Papers.Data/PDF").rglob(name))


def change_online(fake: Fake, content: bytes = NEW) -> None:
    fake.references[0] = reference(
        1, files=[{"guid": "file-1", "name": "Garcia 1.pdf", "size": str(len(content))}]
    )
    fake.content["/download/references/ref-1/files/file-1"] = content


def titles(folder: Path) -> list[str]:
    with closing(sqlite3.connect(folder / "Papers.enl")) as database:
        rows = cast("list[tuple[str]]", database.execute("SELECT title FROM refs").fetchall())
    return [row[0] for row in rows]


def test_every_page_is_read(tmp_path: Path) -> None:
    result = run(Fake(reference(n, files=[]) for n in range(PAGE_SIZE + 5)), tmp_path)
    assert result.references == PAGE_SIZE + 5


def test_each_file_is_saved_with_its_bytes(tmp_path: Path) -> None:
    result = run(Fake([reference(1), reference(2, files=[])]), tmp_path)
    assert pdfs(tmp_path) == {"Garcia 1.pdf": PDF}
    assert (result.files, result.downloaded, result.without_files) == (1, 1, 1)


def test_a_new_reference_arrives_and_a_deleted_one_goes(tmp_path: Path) -> None:
    fake = Fake([reference(1), reference(2)])
    run(fake, tmp_path)
    run(Fake([reference(2), reference(3)]), tmp_path)
    assert titles(tmp_path) == ["Paper 2", "Paper 3"]
    assert sorted(pdfs(tmp_path)) == ["Garcia 1.pdf", "Garcia 2.pdf", "Garcia 3.pdf"]


def test_a_sync_without_changes_writes_and_downloads_nothing(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    before = (tmp_path / "Papers.enl").stat()
    fake.downloads.clear()
    run(fake, tmp_path)
    after = (tmp_path / "Papers.enl").stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert fake.downloads == []


def test_a_missing_file_is_downloaded_again(tmp_path: Path) -> None:
    fake = Fake([reference(1), reference(2)])
    run(fake, tmp_path)
    pdf(tmp_path).unlink()
    assert run(fake, tmp_path).downloaded == 1
    assert len(pdfs(tmp_path)) == 2


def test_a_file_that_changed_online_is_replaced(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    change_online(fake)
    run(fake, tmp_path)
    assert pdfs(tmp_path) == {"Garcia 1.pdf": NEW}


def test_a_file_that_was_edited_here_stays(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    pdf(tmp_path).write_bytes(MINE)
    for _ in range(2):
        result = run(fake, tmp_path)
        assert (result.edited, result.files) == (["Garcia 1.pdf"], 1)
    assert pdfs(tmp_path) == {"Garcia 1.pdf": MINE}


def test_a_file_that_changed_on_both_sides_is_kept_twice(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    pdf(tmp_path).write_bytes(MINE)
    change_online(fake)
    assert run(fake, tmp_path).set_aside == ["Garcia 1 (edited here).pdf"]
    assert pdfs(tmp_path) == {"Garcia 1.pdf": NEW, "Garcia 1 (edited here).pdf": MINE}
    pdf(tmp_path).write_bytes(MINE + b"!")
    change_online(fake, NEW + b"!")
    assert run(fake, tmp_path).set_aside == ["Garcia 1 (edited here 2).pdf"]
    assert len(pdfs(tmp_path)) == 3


def test_an_edit_that_keeps_the_size_is_never_overwritten(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    mine = PDF.replace(b"short", b"MINE!")
    pdf(tmp_path).write_bytes(mine)
    run(fake, tmp_path)
    change_online(fake)
    assert run(fake, tmp_path).set_aside == ["Garcia 1 (edited here).pdf"]
    assert pdfs(tmp_path) == {"Garcia 1.pdf": NEW, "Garcia 1 (edited here).pdf": mine}


def test_a_new_name_online_keeps_the_edits_here(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    pdf(tmp_path).write_bytes(MINE)
    fake.references[0] = reference(
        1, files=[{"guid": "file-1", "name": "River.pdf", "size": len(PDF)}]
    )
    assert run(fake, tmp_path).edited == ["River.pdf"]
    assert pdfs(tmp_path) == {"River.pdf": MINE}


@pytest.mark.parametrize("damage", ["{", "[]", '{"x/Garcia 1.pdf": {"size": null}}'])
def test_a_damaged_list_of_downloads_loses_no_edit(tmp_path: Path, damage: str) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    pdf(tmp_path).write_bytes(MINE)
    (tmp_path / "Papers.Data/sync.json").write_text(damage)
    run(fake, tmp_path)
    assert pdfs(tmp_path) == {"Garcia 1.pdf": PDF, "Garcia 1 (edited here).pdf": MINE}


def test_a_damaged_json_file_is_written_again(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    raw = tmp_path / "Papers.library.json"
    good = raw.read_bytes()
    raw.write_text("{")
    run(fake, tmp_path)
    assert raw.read_bytes() == good


def test_the_list_of_an_older_version_starts_no_download(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    path = pdf(tmp_path)
    older = {f"{path.parent.name}/{path.name}": len(PDF)}
    (tmp_path / "Papers.Data/sync.json").write_text(json.dumps(older))
    assert run(fake, tmp_path).downloaded == 0
    path.write_bytes(MINE)
    assert run(fake, tmp_path).edited == ["Garcia 1.pdf"]


def test_an_older_file_stays_in_the_library_when_the_new_one_fails(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    change_online(fake)
    fake.content.clear()
    result = run(fake, tmp_path)
    assert (len(result.failed), result.files) == (1, 1)
    with closing(sqlite3.connect(tmp_path / "Papers.enl")) as database:
        assert database.execute("SELECT count(*) FROM file_res").fetchone() == (1,)


@pytest.mark.parametrize(
    ("status", "message", "attempts"), [(401, "has expired", 1), (429, "asks for a pause", 4)]
)
def test_a_refusal_of_all_requests_stops_the_sync(
    tmp_path: Path, status: int, message: str, attempts: int
) -> None:
    fake = Fake(reference(n) for n in range(9))
    fake.refusal = status
    with pytest.raises(ServiceError, match=message):
        run(fake, tmp_path)
    assert len(fake.downloads) == attempts


def test_an_unknown_type_does_not_stop_the_sync(tmp_path: Path) -> None:
    assert run(Fake([reference(1), reference(2, referenceType="999")]), tmp_path).files == 2


def test_a_failed_download_leaves_the_edited_file_in_its_place(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    run(fake, tmp_path)
    pdf(tmp_path).write_bytes(MINE)
    change_online(fake)
    fake.content["/download/references/ref-1/files/file-1"] = b"short"
    assert run(fake, tmp_path).failed == [f"Garcia 1.pdf: got 5 bytes in place of {len(NEW)}"]
    assert pdfs(tmp_path) == {"Garcia 1.pdf": MINE}


def test_a_file_with_the_wrong_size_is_reported_and_tried_again(tmp_path: Path) -> None:
    fake = Fake([reference(1), reference(2)])
    fake.content["/download/references/ref-1/files/file-1"] = PDF[:5]
    assert run(fake, tmp_path).failed == ["Garcia 1.pdf: got 5 bytes in place of 22"]
    assert list(pdfs(tmp_path)) == ["Garcia 2.pdf"]
    fake.content.clear()
    result = run(fake, tmp_path)
    assert (result.failed, result.files) == ([], 2)


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
def test_a_lost_connection_stops_the_sync(
    tmp_path: Path, error: type[httpx.TransportError]
) -> None:
    fake = Fake([reference(1), reference(2)])
    fake.is_offline = True
    fake.offline_error = error
    with pytest.raises(error):
        run(fake, tmp_path)
    fake.is_offline = False
    assert run(fake, tmp_path).files == 2


def test_a_short_list_of_references_changes_nothing(tmp_path: Path) -> None:
    fake = Fake([reference(1)])
    fake.quantity = 2
    with pytest.raises(ServiceError, match="has 2 references but sent 1"):
        run(fake, tmp_path)
    assert not (tmp_path / "Papers.enl").exists()


def test_a_large_loss_needs_a_confirmation(tmp_path: Path) -> None:
    run(Fake(reference(n, files=[]) for n in range(30)), tmp_path)
    small = Fake([reference(1, files=[])])
    with pytest.raises(SyncError, match="has 1 references, and this computer has 30"):
        run(small, tmp_path)
    assert len(titles(tmp_path)) == 30
    run(small, tmp_path, accept_removals=True)
    assert len(titles(tmp_path)) == 1


def test_two_syncs_do_not_run_at_the_same_time(tmp_path: Path) -> None:
    data = tmp_path / "Papers.Data"
    data.mkdir()
    with (data / "sync.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(SyncError, match="another sync"):
            run(Fake([]), tmp_path)


def test_the_json_file_keeps_every_field(tmp_path: Path) -> None:
    fake = Fake([reference(1, styleRun=[{"id": "4", "styles": [{"start": "0"}]}])])
    run(fake, tmp_path)
    raw = (tmp_path / "Papers.library.json").read_text("utf-8")
    content = cast("dict[str, object]", json.loads(raw))
    assert content["references"] == fake.references


@pytest.mark.parametrize(
    ("name", "safe"),
    [
        ("../../.bashrc", "_.._.bashrc"),
        ("a/b\\c.pdf", "a_b_c.pdf"),
        ("", "file"),
        ("Müller 2019.pdf", "Müller 2019.pdf"),
        ("é" * 300 + ".pdf", "é" * 98 + ".pdf"),
        ("Garcia et al. " + "a long title " * 30, ("Garcia et al. " + "a long title " * 30)[:200]),
    ],
)
def test_a_file_name_cannot_leave_its_folder(name: str, safe: str) -> None:
    assert file_name(name) == safe


def test_an_identifier_cannot_change_the_address() -> None:
    with pytest.raises(ServiceError, match="unknown form"):
        attachments(record(1, files=[{"guid": "../../login", "name": "a.pdf", "size": "1"}]))


def test_a_figure_is_an_attachment_of_its_own_kind() -> None:
    own = record(1, files=[], figureUrl="/figures/1", figureFilename="map.png")
    figure = attachments(own)[0]
    assert (figure.kind, figure.address) == (FIGURE, "/download/figures/1")
    assert figure.path.endswith("/map.png")

import io
import re

import pytest
from tests.fake import record

from endnote_web.screen import CLEAR, Screen, address, missing, summary
from endnote_web.sync import Result

CODES = re.compile(r"\x1b\]8;;.*?\x1b\\|\x1b\[[\d;]*[mK]")
LONG = "Solanidine is present in sera of healthy individuals and in amounts dependent on their diet"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> Terminal:
    monkeypatch.setenv("COLUMNS", "60")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)
    return Terminal()


def test_a_sync_without_news_is_one_line_and_a_note() -> None:
    lines = summary(Result(references=206, files=193, without_files=15), Screen()).splitlines()
    assert lines[0] == "✓ Up to date  206 references, 193 files"
    assert lines[1] == "  15 references have no file online. To list, run: endnote-sync missing"
    assert len(lines) == 2


def test_new_files_are_counted() -> None:
    assert summary(Result(1, 1, 1), Screen()) == "✓ Synced  1 reference, 1 file, 1 new"


def test_a_failure_keeps_its_whole_reason(terminal: Terminal) -> None:
    reason = "Garcia 1.pdf: " + "got 3 bytes in place of 22, " * 5 + "and stopped"
    out = CODES.sub("", summary(Result(1, failed=[reason]), Screen(terminal)))
    assert out.startswith("✗ Not complete")
    assert reason in out
    assert terminal.getvalue() == ""


def test_each_missing_reference_takes_one_line_of_the_terminal(terminal: Terminal) -> None:
    rows = [record(n, title=LONG, files=[], authors=["Harvey, M. H."]) for n in range(3)]
    lines = CODES.sub("", missing([*rows, record(9)], Screen(terminal))).splitlines()
    assert lines[0] == "3 references have no file in EndNote Web"
    assert [line for line in lines if "Solanidine" in line] == lines[2:5]
    assert max(map(len, lines)) == 60
    assert lines[2].endswith("…")


def test_a_title_links_to_its_page(terminal: Terminal) -> None:
    row = record(1, files=[], electronicResourceNumber="doi: 10.1000/a<b>")
    assert "\x1b]8;;https://doi.org/10.1000/a%3Cb%3E\x1b\\Paper 1\x1b]8;;" in missing(
        [row], Screen(terminal)
    )


def test_a_pipe_gets_whole_titles_and_addresses_without_codes() -> None:
    rows = [
        record(1, title=LONG, files=[], authors=["Zuse, K."], url="https://example.org/a b"),
        record(2, files=[], authors=None, year=None),
    ]
    lines = missing(rows, Screen()).splitlines()
    assert lines[2:] == [
        "              Paper 2",
        f"  Zuse  2019  {LONG}  https://example.org/a",
    ]


def test_a_library_with_all_files_has_no_table() -> None:
    assert missing([record(1)], Screen()) == "✓ Every reference has a file"


def test_an_address_comes_from_the_doi_before_the_page() -> None:
    page = "http://example.org/1"
    assert address(record(1, electronicResourceNumber="10.1000/x", url=page)).endswith("10.1000/x")
    assert address(record(1, url=page)) == page
    assert address(record(1, url=[page, "http://example.org/2"])) == page
    assert address(record(1, url="javascript:alert(1)")) == ""
    encoded = "https://doi.org/10.1002/(SICI)1097%3C1::AID%3E3.0"
    assert address(record(1, electronicResourceNumber=encoded)) == encoded
    assert address(record(1, electronicResourceNumber="10.1000/x, PMID 3")).endswith("/x")


def test_control_characters_do_not_reach_the_terminal(terminal: Terminal) -> None:
    Screen(terminal).downloaded("a\x1b]0;b\x07\nc.pdf")
    assert terminal.getvalue().endswith("a]0;b c.pdf\n")


def test_the_waiting_line_stays_below_the_new_files(terminal: Terminal) -> None:
    screen = Screen(terminal)
    screen.wait("Checking")
    screen.downloaded("a.pdf")
    screen.close()
    shown = terminal.getvalue()
    assert shown.endswith(CLEAR)
    assert CODES.sub("", shown) == "\rChecking\r↓ a.pdf\n\rChecking\r"


def test_no_color_is_respected(terminal: Terminal, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    assert "\x1b[3" not in summary(Result(1, 1), Screen(terminal))
    assert terminal.getvalue() == ""


def test_a_pipe_gets_no_waiting_line(capsys: pytest.CaptureFixture[str]) -> None:
    screen = Screen()
    screen.wait("Checking")
    screen.downloaded("a.pdf")
    screen.close()
    assert capsys.readouterr().out == "↓ a.pdf\n"

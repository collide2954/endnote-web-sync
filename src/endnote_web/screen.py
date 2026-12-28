"""What the command shows: colors and links in a terminal, and plain text everywhere else."""

import os
import re
import shutil
import sys
from typing import TextIO
from urllib.parse import quote, unquote

from endnote_web.service import Json, Record, text
from endnote_web.sync import Result, attachments

GREEN, YELLOW, RED, DIM = "32", "33", "31", "2"
CLEAR = "\r\x1b[K"
LONGEST_AUTHOR = 16
SHORTEST_TITLE = 20
DOI = re.compile(r"10\.\d{4,9}/\S+")
ADDRESS = re.compile(r"https?://\S+")


class Screen:
    """The output, with a line at the bottom that says what the command waits for."""

    def __init__(self, out: TextIO | None = None) -> None:
        """Use `out`, or the standard output, as a terminal if it is one."""
        self._out: TextIO = out or sys.stdout
        self.is_terminal: bool = self._out.isatty() and os.environ.get("TERM") != "dumb"
        self.width: int = shutil.get_terminal_size().columns
        self._has_color: bool = self.is_terminal and not os.environ.get("NO_COLOR")
        self._waiting: str = ""

    def paint(self, words: str, color: str) -> str:
        """Return `words` in a color of the terminal theme."""
        return f"\x1b[{color}m{words}\x1b[0m" if self._has_color else words

    def link(self, words: str, address: str) -> str:
        """Return `words` as a link that a terminal opens."""
        if not self.is_terminal or not address:
            return words
        return f"\x1b]8;;{address}\x1b\\{words}\x1b]8;;\x1b\\"

    def show(self, line: str) -> None:
        """Print a line above the waiting line."""
        clear = CLEAR if self._waiting else ""
        self._out.write(f"{clear}{line}\n")
        self.wait(self._waiting)

    def wait(self, words: str) -> None:
        """Say what the command waits for, until the next call. No words remove the line."""
        if self.is_terminal and (words or self._waiting):
            self._out.write(CLEAR + (words and self.paint(words, DIM)))
            self._out.flush()
            self._waiting = words

    def close(self) -> None:
        """Remove the waiting line."""
        self.wait("")

    def downloaded(self, name: str) -> None:
        """Name a new file."""
        self.show(f"{self.paint('↓', GREEN)} {self.fit(name, self.width - 2)}")

    def fit(self, words: str, width: int) -> str:
        """Return `words` on one line, and cut to `width` in a terminal."""
        line = one_line(words)
        if not self.is_terminal or len(line) <= width:
            return line
        return line[: width - 1].rstrip() + "…"


def one_line(words: str) -> str:
    """Return `words` on one line, without the control characters that could change a terminal."""
    return "".join(c for c in " ".join(words.split()) if c.isprintable())


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def summary(result: Result, screen: Screen) -> str:
    """Return what a sync did."""
    state = ("✓ Synced" if result.downloaded else "✓ Up to date", GREEN)
    if result.failed:
        state = ("✗ Not complete", RED)
    counts = [
        _count(result.references, "reference", "references"),
        _count(result.files, "file", "files"),
    ]
    if result.downloaded:
        counts.append(f"{result.downloaded} new")
    lines = [f"{screen.paint(*state)}  {', '.join(counts)}"]
    parts = [
        (result.failed, RED, "not downloaded, and the next sync tries again"),
        (
            result.set_aside,
            YELLOW,
            "edited here and changed online, so your version has a new name",
        ),
        (result.edited, YELLOW, "edited here and left as is"),
    ]
    for names, color, meaning in parts:
        if names:
            lines.append(screen.paint(f"  {_count(len(names), 'file', 'files')} {meaning}", color))
            lines += [f"    {one_line(name)}" for name in names]
    if result.without_files:
        few = _count(result.without_files, "reference has", "references have")
        note = f"  {few} no file online. To list, run: endnote-sync missing"
        lines.append(screen.paint(note, DIM))
    return "\n".join(lines)


def _words(value: Json) -> str:
    """Return a field as text. EndNote Web sends some fields as a list."""
    return " ".join(map(text, value)) if isinstance(value, list) else text(value)


def address(record: Record) -> str:
    """Return the web address of a reference, or nothing when it has none."""
    doi = DOI.search(_words(record.get("electronicResourceNumber")))
    if doi is not None:
        return "https://doi.org/" + quote(unquote(doi[0].rstrip(".,;")), safe="/:;()")
    page = ADDRESS.search(_words(record.get("url")))
    return "" if page is None else quote(page[0], safe="/:;()?&=#%+,~@!$'*")


def missing(references: list[Record], screen: Screen) -> str:
    """Return a table of the references that have no file."""
    rows: list[tuple[str, str, str, str]] = []
    for record in references:
        if not attachments(record):
            authors = record.get("authors")
            first = text(authors[0]) if isinstance(authors, list) and authors else ""
            author = screen.fit(first.partition(",")[0], LONGEST_AUTHOR)
            rows.append((author, text(record.get("year")), text(record["title"]), address(record)))
    if not rows:
        return f"{screen.paint('✓', GREEN)} Every reference has a file"
    wide = max(len(author) for author, *_ in rows)
    room = max(screen.width - wide - 10, SHORTEST_TITLE)
    lines = [f"{_count(len(rows), 'reference has', 'references have')} no file in EndNote Web", ""]
    for author, year, title, page in sorted(rows, key=lambda row: (row[0].casefold(), row[1])):
        start = f"  {author:<{wide}}  {screen.paint(f'{year:4}', DIM)}  "
        end = "" if screen.is_terminal or not page else f"  {page}"
        lines.append(start + screen.link(screen.fit(title, room), page) + end)
    if screen.is_terminal and any(page for *_, page in rows):
        lines += ["", screen.paint("  Ctrl+click a title to open its page", DIM)]
    return "\n".join(lines)

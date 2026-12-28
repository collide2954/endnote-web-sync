"""Keep the directory map in README.md in step with the files."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
NAME = re.compile(r"^((?:│   |    )*)(?:├── |└── )(\S+)", re.MULTILINE)


def mapped() -> set[str]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    parents: list[str] = []
    out: set[str] = set()
    for match in NAME.finditer(text.split("<!-- map -->")[1].split("<!-- /map -->")[0]):
        parents = [*parents[: len(match[1]) // 4], match[2]]
        out.add("".join(parents))
    return out


def test_every_mapped_path_exists() -> None:
    assert [path for path in mapped() if not (ROOT / path).exists()] == []


def test_every_source_file_is_mapped() -> None:
    files = {str(p.relative_to(ROOT)) for d in ("src", "tests") for p in (ROOT / d).rglob("*.py")}
    assert files <= mapped()

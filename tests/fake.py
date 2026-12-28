"""A stand-in for the web service, with invented references."""

import json
import re
import secrets
from collections.abc import Iterable
from typing import cast
from urllib.parse import parse_qs

import httpx

from endnote_web.service import PAGE_SIZE, Record, Service

PDF = b"%PDF-1.7 a short paper"
EMAIL = "ana@example.org"
PASSWORD = secrets.token_hex()


def reference(number: int, **fields: object) -> dict[str, object]:
    """Return a reference with one attached file."""
    return {
        "guid": f"ref-{number}",
        "referenceType": "17",
        "title": f"Paper {number}",
        "authors": ["Garcia, Ana", "Müller, Jörg"],
        "year": "2019",
        "secondaryTitle": "Journal of Rivers",
        "volume": None,
        "createdTimestamp": str(1_700_000_000 + number),
        "files": [{"guid": f"file-{number}", "name": f"Garcia {number}.pdf", "size": len(PDF)}],
        **fields,
    }


class Fake:
    """Answers the requests that the exporter sends, and records them."""

    def __init__(self, references: Iterable[dict[str, object]]) -> None:
        self.references: list[dict[str, object]] = list(references)
        self.quantity: int = len(self.references)
        self.content: dict[str, bytes] = {}
        self.faults: list[int] = []
        self.downloads: list[str] = []
        self.is_offline: bool = False
        self.offline_error: type[httpx.TransportError] = httpx.ConnectError
        self.refusal: int = 0
        self.token: str = secrets.token_hex()

    def answer(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "malcolm.endnote.com"
        if request.url.path == "/login":
            form = parse_qs(request.content.decode())
            if form["username"] != [EMAIL] or form["password"] != [PASSWORD]:
                return httpx.Response(401)
            return httpx.Response(200, json={"token": self.token})
        if request.headers["Authorization"] != self.token:
            return httpx.Response(401)
        if self.faults:
            return httpx.Response(self.faults.pop(0))
        if request.url.path == "/graphql":
            return httpx.Response(200, json={"data": {"user": self._query(request.content)}})
        return self._download(request.url.path)

    def _download(self, path: str) -> httpx.Response:
        if self.is_offline:
            msg = "offline"
            raise self.offline_error(msg)
        self.downloads.append(path)
        if self.refusal:
            return httpx.Response(self.refusal)
        return httpx.Response(200, content=self.content.get(path, PDF))

    def _query(self, body: bytes) -> dict[str, object]:
        query = cast("dict[str, str]", json.loads(body))["query"]
        page = re.search(r"referencesPage: (\d+)", query)
        if page is None:
            pages = -(-len(self.references) // PAGE_SIZE)
            stats = {"referencesQuantity": self.quantity, "referencePages": pages}
            return {"referenceStats": stats, "groups": [], "groupSets": [], "tags": []}
        start = (int(page[1]) - 1) * PAGE_SIZE
        return {"references": self.references[start : start + PAGE_SIZE]}

    def service(self) -> Service:
        """Return a service that is signed in to this fake."""
        service = Service(self.http(), wait=lambda _: None)
        service.sign_in(EMAIL, PASSWORD)
        return service

    def http(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.answer))


def record(number: int, **fields: object) -> Record:
    """Return a reference as the service returns it."""
    fake = Fake([reference(number, **fields)])
    return fake.service().references(1)[0]

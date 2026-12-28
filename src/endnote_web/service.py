"""The web service behind https://web.endnote.com.

The service has no public documentation. The addresses, the queries and the names of the fields are
the ones that the EndNote Web page used on 2026-12-28. This module only reads: it sends no mutation.
"""

import time
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import cast

import httpx

type Json = dict[str, Json] | list[Json] | str | int | float | bool | None
type Record = dict[str, Json]

BASE = "https://malcolm.endnote.com"
PAGE_SIZE = 113  # the page size of the EndNote Web page
ATTEMPTS = 4
FIELDS = (
    "authors year title secondaryAuthors secondaryTitle placePublished publisher volume"
    " numberOfVolumes number pages section tertiaryAuthors tertiaryTitle edition date typeOfWork"
    " subsidiaryAuthors shortTitle alternateTitle isbn electronicResourceNumber"
    " originalPublication reprintEdition reviewedItem custom1 custom2 custom3 custom4 custom5"
    " custom6 custom7 custom8 accessionNumber callNumber label keywords abstract notes"
    " researchNotes url authorAddress caption accessDate translatedAuthors translatedTitle"
    " nameOfDatabase databaseProvider language readStatus recordStatus referenceType isRetracted"
)
OUTLINE = (
    f"{{ user {{ referenceStats(pageSize: {PAGE_SIZE}) {{ referencesQuantity referencePages }}"
    " groups { guid parentGuid name } groupSets { guid name } tags { guid name color } } }"
)
REFERENCES = (
    f"{{ user {{ references(pageSize: {PAGE_SIZE}, trashedPage: 0, referencesPage: %d,"
    f" queryTags: true) {{ guid groupGuids tagGuids {FIELDS} files {{ guid name url size }}"
    " figureUrl figureFilename createdTimestamp updatedTimestamp"
    " retractionDetails { doi originalDoi pubmedId originalPubmedId retractionDate reason url }"
    " styleRun { id styles { start length bold italic position underline } } } } }"
)


class ServiceError(Exception):
    """EndNote Web refused a request, or its answer has an unknown form."""


class StopError(ServiceError):
    """EndNote Web would refuse every later request too, so the sync has to stop."""


def records(value: Json) -> list[Record]:
    """Return the objects of a list, and an empty list for null."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def text(value: Json) -> str:
    """Return a value as text, and an empty text for null."""
    return "" if value is None else str(value)


class Service:
    """A signed-in connection. The password and the token stay in memory."""

    def __init__(self, http: httpx.Client, wait: Callable[[float], None] = time.sleep) -> None:
        """Use `http` for the requests and `wait` for the pause before a new attempt."""
        self._http: httpx.Client = http
        self._wait: Callable[[float], None] = wait
        self._token: str = ""

    def sign_in(self, email: str, password: str) -> None:
        """Sign in with an EndNote account.

        Raises:
            ServiceError: when the account or the password is wrong, or lacks EndNote 21 or later.
        """
        form = {"username": email, "password": password, "remember_me": "true"}
        response = self._repeat(lambda: self._http.post(f"{BASE}/login", data=form))
        if response.status_code == HTTPStatus.UNAUTHORIZED:
            msg = "EndNote Web did not accept this email and password"
            raise ServiceError(msg)
        if response.status_code == HTTPStatus.FORBIDDEN:
            msg = "this account has no access to EndNote Web, which needs EndNote 21 or later"
            raise ServiceError(msg)
        _expect_success(response)
        body = _json(response)
        token = body.get("token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            msg = "the answer to the sign-in has no token"
            raise ServiceError(msg)
        self._token = token

    def outline(self) -> Record:
        """Return the number of references and pages, the groups and the tags."""
        return self._user(OUTLINE)

    def references(self, page: int) -> list[Record]:
        """Return one page of references outside the trash. The first page is 1."""
        return records(self._user(REFERENCES % page).get("references"))

    def download(self, address: str, path: Path) -> int:
        """Write the file at `address` to `path` and return its size in bytes."""

        def attempt() -> int:
            request = self._http.stream("GET", BASE + address, headers=self._headers())
            with request as response, path.open("wb") as file:
                _expect_success(response)
                self._renew(response)
                return sum(file.write(part) for part in response.iter_bytes())

        return self._repeat(attempt)

    def _user(self, query: str) -> Record:
        def attempt() -> Json:
            response = self._http.post(
                f"{BASE}/graphql", json={"query": query}, headers=self._headers()
            )
            _expect_success(response)
            self._renew(response)
            return _json(response)

        body = self._repeat(attempt)
        if isinstance(body, dict):
            data = body.get("data")
            user = data.get("user") if isinstance(data, dict) else None
            if isinstance(user, dict) and not body.get("errors"):
                return user
            msg = f"EndNote Web reports an error: {body.get('errors') or 'an empty answer'}"
            raise ServiceError(msg)
        msg = "the answer of EndNote Web has an unknown form"
        raise ServiceError(msg)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": self._token}

    def _renew(self, response: httpx.Response) -> None:
        """Keep the new token that the service sends before the old one expires."""
        self._token = cast("str", response.headers.get("token", self._token))

    def _repeat[T](self, attempt: Callable[[], T]) -> T:
        """Return the result of `attempt`, and try again after a fault of the network or server."""
        for number in range(1, ATTEMPTS):
            try:
                return attempt()
            except httpx.TransportError:
                pass
            except httpx.HTTPStatusError as error:
                code = error.response.status_code
                if code < HTTPStatus.INTERNAL_SERVER_ERROR and code != HTTPStatus.TOO_MANY_REQUESTS:
                    raise
            self._wait(2.0**number)
        try:
            return attempt()
        except httpx.HTTPStatusError as error:
            if error.response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                msg = "EndNote Web asks for a pause, so try again later"
                raise StopError(msg) from error
            raise


def _expect_success(response: httpx.Response) -> None:
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        msg = "the sign-in has expired, so start the sync again"
        raise StopError(msg)
    response.raise_for_status()


def _json(response: httpx.Response) -> Json:
    try:
        return cast("Json", response.json())
    except ValueError as error:
        msg = "the answer of EndNote Web is not JSON"
        raise ServiceError(msg) from error

import secrets
from pathlib import Path

import httpx
import pytest
from tests.fake import EMAIL, PASSWORD, PDF, Fake, reference

from endnote_web.service import Service, ServiceError


def test_a_wrong_password_has_a_plain_message() -> None:
    with pytest.raises(ServiceError, match="did not accept this email and password"):
        Service(Fake([]).http()).sign_in(EMAIL, "wrong")


def test_an_account_without_access_has_a_plain_message() -> None:
    http = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(403)))
    with pytest.raises(ServiceError, match="EndNote 21 or later"):
        Service(http).sign_in(EMAIL, PASSWORD)


def test_a_fault_of_the_server_is_tried_again() -> None:
    fake = Fake([reference(1)])
    service = fake.service()
    fake.faults = [503, 429]
    assert [r["guid"] for r in service.references(1)] == ["ref-1"]


def test_a_missing_file_is_not_tried_again(tmp_path: Path) -> None:
    fake = Fake([])
    service = fake.service()
    fake.faults = [404, 404]
    with pytest.raises(httpx.HTTPStatusError):
        service.download("/download/x", tmp_path / "x")
    assert fake.faults == [404]


def test_an_expired_sign_in_has_a_plain_message() -> None:
    fake = Fake([])
    service = fake.service()
    fake.token = secrets.token_hex()
    with pytest.raises(ServiceError, match="sign-in has expired"):
        service.outline()


def test_a_new_token_replaces_the_old_one(tmp_path: Path) -> None:
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login":
            return httpx.Response(200, json={"token": "old"})
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, content=PDF, headers={"token": "new"})

    service = Service(httpx.Client(transport=httpx.MockTransport(answer)))
    service.sign_in(EMAIL, PASSWORD)
    assert service.download("/download/x", tmp_path / "x") == len(PDF)
    service.download("/download/x", tmp_path / "x")
    assert seen == ["old", "new"]


def test_an_error_in_the_answer_stops_the_export() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login":
            return httpx.Response(200, json={"token": "t"})
        return httpx.Response(200, json={"errors": [{"message": "Unknown field"}]})

    service = Service(httpx.Client(transport=httpx.MockTransport(answer)))
    service.sign_in(EMAIL, PASSWORD)
    with pytest.raises(ServiceError, match="Unknown field"):
        service.outline()

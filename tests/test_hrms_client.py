from dataclasses import asdict

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clients.errors import (
    HrmsAuthError,
    HrmsBadRequestError,
    HrmsError,
    HrmsForbiddenError,
    HrmsNotFoundError,
    HrmsRateLimitedError,
    HrmsTooLargeError,
    HrmsUnavailableError,
)
from app.clients.hrms import HrmsClient
from app.main import create_app

BASE = "http://django.test"
TOKEN = "tok-abc"


@pytest.fixture
async def hrms():
    async with httpx.AsyncClient(base_url=BASE) as http:
        yield HrmsClient(http, max_pages=3)


# ---------- token passthrough ----------

async def test_sends_user_bearer_token(hrms, respx_mock):
    route = respx_mock.get(f"{BASE}/api/hrms/leave-types/active/").mock(
        return_value=httpx.Response(200, json=[])
    )
    await hrms.get("/api/hrms/leave-types/active/", TOKEN)
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {TOKEN}"


async def test_missing_token_never_calls_django(hrms, respx_mock):
    route = respx_mock.get(f"{BASE}/api/hrms/leave-types/active/")
    with pytest.raises(HrmsAuthError):
        await hrms.get("/api/hrms/leave-types/active/", "")
    assert not route.called


@pytest.mark.parametrize(
    "bad",
    ["http://evil.test/api/x/", "/api/../admin/", "/admin/", "api/hrms/"],
)
async def test_rejects_non_api_paths(hrms, bad):
    with pytest.raises(ValueError):
        await hrms.get(bad, TOKEN)


# ---------- error mapping ----------

@pytest.mark.parametrize(
    ("status", "exc"),
    [
        (400, HrmsBadRequestError),
        (401, HrmsAuthError),
        (403, HrmsForbiddenError),
        (404, HrmsNotFoundError),
        (429, HrmsRateLimitedError),
        (500, HrmsUnavailableError),
        (503, HrmsUnavailableError),
        (418, HrmsError),
    ],
)
async def test_status_maps_to_typed_error(hrms, respx_mock, status, exc):
    respx_mock.get(f"{BASE}/api/hrms/x/").mock(
        return_value=httpx.Response(status, json={"detail": "boom"})
    )
    with pytest.raises(exc) as ei:
        await hrms.get("/api/hrms/x/", TOKEN)
    assert type(ei.value) is exc
    assert ei.value.status == status
    assert ei.value.detail == "boom"


@pytest.mark.parametrize(
    "side_effect", [httpx.ConnectTimeout("t"), httpx.ConnectError("refused")]
)
async def test_network_failures_are_unavailable(hrms, respx_mock, side_effect):
    respx_mock.get(f"{BASE}/api/hrms/x/").mock(side_effect=side_effect)
    with pytest.raises(HrmsUnavailableError):
        await hrms.get("/api/hrms/x/", TOKEN)


async def test_non_json_success_is_unavailable(hrms, respx_mock):
    respx_mock.get(f"{BASE}/api/hrms/x/").mock(
        return_value=httpx.Response(200, text="<html>proxy page</html>")
    )
    with pytest.raises(HrmsUnavailableError):
        await hrms.get("/api/hrms/x/", TOKEN)


@pytest.mark.parametrize(
    "exc",
    [
        HrmsError, HrmsBadRequestError, HrmsAuthError, HrmsForbiddenError,
        HrmsNotFoundError, HrmsRateLimitedError, HrmsUnavailableError,
        HrmsTooLargeError,
    ],
)
def test_public_messages_leak_nothing(exc):
    msg = exc.public_message.lower()
    for banned in ("/api/", "bearer", "localhost", "127.0.0.1", ":8000", "django"):
        assert banned not in msg


# ---------- pagination ----------

async def test_get_all_walks_pages(hrms, respx_mock):
    def pages(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        assert request.url.params["page_size"] == "100"
        body = {
            1: {"next": "more", "results": [{"id": 1}, {"id": 2}]},
            2: {"next": None, "results": [{"id": 3}]},
        }[page]
        return httpx.Response(200, json={"count": 3, "previous": None, **body})

    respx_mock.get(f"{BASE}/api/hrms/attendance/").mock(side_effect=pages)
    rows = await hrms.get_all("/api/hrms/attendance/", TOKEN, {"year": 2026})
    assert [r["id"] for r in rows] == [1, 2, 3]


async def test_get_all_accepts_unpaginated_list(hrms, respx_mock):
    respx_mock.get(f"{BASE}/api/hrms/leave-types/active/").mock(
        return_value=httpx.Response(200, json=[{"code": "CL"}, {"code": "PL"}])
    )
    rows = await hrms.get_all("/api/hrms/leave-types/active/", TOKEN)
    assert [r["code"] for r in rows] == ["CL", "PL"]


async def test_get_all_refuses_to_truncate(hrms, respx_mock):
    route = respx_mock.get(f"{BASE}/api/hrms/attendance/").mock(
        return_value=httpx.Response(200, json={"next": "more", "results": [{"id": 1}]})
    )
    with pytest.raises(HrmsTooLargeError):
        await hrms.get_all("/api/hrms/attendance/", TOKEN)
    assert route.call_count == 3  # max_pages


# ---------- me() ----------

async def test_me_keeps_only_allowlisted_fields(hrms, respx_mock):
    respx_mock.get(f"{BASE}/api/hrms/employees/me/").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "59f66304-693d-428f-8770-624c88378a3a",
                "employee_id": "ODN-EMP01",
                "full_name": "Aarav Mehta",
                "passport_number": "Z1234567",
                "national_id": "XXXX",
                "bank_accounts": [{"account_number": "000111"}],
            },
        )
    )
    me = await hrms.me(TOKEN)
    assert asdict(me) == {
        "employee_uuid": "59f66304-693d-428f-8770-624c88378a3a",
        "employee_code": "ODN-EMP01",
        "full_name": "Aarav Mehta",
        "employment_status": None,
        "probation_end_date": None,
    }


async def test_me_without_employee_profile_is_not_found(hrms, respx_mock):
    respx_mock.get(f"{BASE}/api/hrms/employees/me/").mock(
        return_value=httpx.Response(
            404, json={"detail": "No employee profile found for this account."}
        )
    )
    with pytest.raises(HrmsNotFoundError):
        await hrms.me(TOKEN)


# ---------- wiring ----------

def test_lifespan_creates_shared_client():
    with TestClient(create_app()) as client:
        assert isinstance(client.app.state.hrms, HrmsClient)
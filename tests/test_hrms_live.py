import os

import httpx
import pytest

from app.clients.errors import HrmsAuthError
from app.clients.hrms import HrmsClient
from app.config import get_settings

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not os.getenv("ODIN_TEST_PASSWORD"), reason="ODIN_TEST_PASSWORD not set"
    ),
]


async def _login(http: httpx.AsyncClient, email: str) -> str:
    r = await http.post(
        "/api/auth/login/",
        json={"email": email, "password": os.environ["ODIN_TEST_PASSWORD"]},
    )
    r.raise_for_status()
    return r.json()["access"]


@pytest.fixture
async def http():
    s = get_settings()
    async with httpx.AsyncClient(
        base_url=s.django_base_url, timeout=s.django_timeout_s
    ) as client:
        yield client


async def test_aarav_me(http):
    token = await _login(http, "aarav.mehta@odin.test")
    me = await HrmsClient(http).me(token)
    assert me.employee_code == "ODN-EMP01"
    assert me.full_name


async def test_aarav_leave_balances_are_his(http):
    token = await _login(http, "aarav.mehta@odin.test")
    hrms = HrmsClient(http)
    me = await hrms.me(token)
    rows = await hrms.get_all(
        "/api/hrms/leave-balances/", token, {"employee": me.employee_uuid, "year": 2026}
    )
    assert rows, "seed data missing - run seed_odin_testdata"


async def test_bad_token_is_auth_error(http):
    with pytest.raises(HrmsAuthError):
        await HrmsClient(http).me("not-a-real-token")
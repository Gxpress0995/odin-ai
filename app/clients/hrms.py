import logging
from dataclasses import dataclass
from typing import Any

import httpx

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

log = logging.getLogger(__name__)

_STATUS_ERRORS: dict[int, type[HrmsError]] = {
    400: HrmsBadRequestError,
    401: HrmsAuthError,
    403: HrmsForbiddenError,
    404: HrmsNotFoundError,
    429: HrmsRateLimitedError,
}

PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is asking. Only these fields leave /employees/me/."""

    employee_uuid: str
    employee_code: str
    full_name: str
    employment_status: str | None = None   # PROBATION / CONFIRMED / NOTICE_PERIOD ...
    probation_end_date: str | None = None  # "YYYY-MM-DD"


class HrmsClient:
    """Read-only client for Main-Backend.

    The user's JWT is passed in on each call and never stored. Django enforces
    permissions; Odin never has more access than the user.
    """

    def __init__(self, http: httpx.AsyncClient, max_pages: int = 10) -> None:
        self._http = http
        self._max_pages = max_pages

    async def get(
        self,
        path: str,
        token: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        _check_path(path)

        if not token:
            raise HrmsAuthError(None, "Missing token")

        try:
            r = await self._http.get(
                path, params=params, headers={"Authorization": f"Bearer {token}"}
            )

        except httpx.TimeoutException as e:
            raise HrmsUnavailableError(None, f"timeout: GET {path}") from e

        except httpx.TransportError as e:
            raise HrmsUnavailableError(None, f"{type(e).__name__}: GET {path}") from e

        if r.is_success:
            try:
                return r.json()
            except ValueError as e:
                raise HrmsUnavailableError(
                    r.status_code, f"non-JSON body: GET {path}"
                ) from e

        err = _to_error(r)
        log.warning("hrms GET %s -> %s %s", path, r.status_code, err.detail)
        raise err

    async def get_all(
            self,
            path: str,
            token: str,
            params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch every page of a DRF list endpoint, up to max_pages."""
        base = {**(params or {}), "page_size": PAGE_SIZE}
        rows: list[dict[str, Any]] = []

        for page in range(1, self._max_pages + 1):
            data = await self.get(path, token, {**base, "page": page})

            if isinstance(data, list):  # unpaginated custom action
                return data

            rows.extend(data.get("results", []))
            if not data.get("next"):
                return rows

        raise HrmsTooLargeError(None, f"more than {self._max_pages} pages: GET {path}")

    async def me(self, token: str) -> Principal:
        data = await self.get("/api/hrms/employees/me/", token)

        try:
            return Principal(
                employee_uuid=str(data["id"]),
                employee_code=str(data["employee_id"]),
                full_name=str(data.get("full_name") or ""),
                employment_status=data.get("employment_status") or None,
                probation_end_date=data.get("probation_end_date") or None,
            )
        except (KeyError, TypeError) as e:
            raise HrmsError(200, "unexpected /employees/me/ shape") from e

def _check_path(path: str) -> None:
    # Paths are always fixed strings in our code, never URLs. This guard makes
    # sure nothing (e.g. LLM output) can point the client at another host.
    if not path.startswith("/api/") or "://" in path or ".." in path:
        raise ValueError(f"invalid HRMS path: {path!r}")

def _to_error(r: httpx.Response) -> HrmsError:
    cls = _STATUS_ERRORS.get(r.status_code)
    if cls is None:
        cls = HrmsUnavailableError if r.status_code >= 500 else HrmsError
    return cls(r.status_code, _extract_detail(r))

def _extract_detail(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return r.text[:200]
    if isinstance(body, dict) and "detail" in body:
        return str(body["detail"])[:200]
    return str(body)[:200]
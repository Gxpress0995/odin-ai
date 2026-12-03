class HrmsError(Exception):
    """Base error for calls to the HRMS (Django) backend.

    public_message: safe to show the user or pass to the LLM.
    detail:         internal only. Log it, never show it.
    """
    public_message = "The HR system returned an unexpected error."

    def __init__(self, status: int | None = None, detail: str = "") -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"{type(self).__name__} status={status} detail={detail!r}")

class HrmsBadRequestError(HrmsError):
    public_message = "The HR system could not process that request."

class HrmsAuthError(HrmsError):
    public_message = "Your session has expired. Please sign in again."


class HrmsForbiddenError(HrmsError):
    public_message = "You don't have access to that information."


class HrmsNotFoundError(HrmsError):
    public_message = "That record was not found."


class HrmsRateLimitedError(HrmsError):
    public_message = "The HR system is busy. Please try again in a minute."


class HrmsUnavailableError(HrmsError):
    public_message = "The HR system is unavailable right now. Please try again shortly."


class HrmsTooLargeError(HrmsError):
    public_message = "That's too much data at once. Try a shorter date range."

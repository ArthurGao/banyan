"""Domain errors. The API turns them into RFC 7807 problem responses (api/errors.py)."""

from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from banyan.llm import RoleError


class BanyanError(Exception):
    status = 500
    code = "internal"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotFound(BanyanError):
    status = 404
    code = "not_found"


class Conflict(BanyanError):
    status = 409
    code = "conflict"


class GeminiWarningNotAccepted(Conflict):
    """Gemini was chosen before the learner accepted Google's risk (client edition, C5)."""

    code = "gemini_warning_not_accepted"


class CliNotReady(Conflict):
    """The chosen AI CLI is not installed or not signed in (client edition, C5)."""

    code = "cli_not_ready"


class Unprocessable(BanyanError):
    status = 422
    code = "unprocessable"


class ImportActive(Conflict):
    """Another chat import is not finished (design §15): runs share the watermarks."""

    code = "import_active"


class PayloadTooLarge(BanyanError):
    status = 413
    code = "too_large"


class UnsupportedExport(Unprocessable):
    """The upload is not a Claude or ChatGPT export; `code` says why (design §15)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class NotSupported(BanyanError):
    """The knowledge backend cannot do this (e.g. steward takes no hand-written memories)."""

    status = 404
    code = "not_supported"


class StewardNotConfigured(BanyanError):
    status = 503
    code = "steward_not_configured"


class RoleFailed(BanyanError):
    """A model call a JSON request needed failed (design §6.4 row 7): no fallback, a 502."""

    status = 502

    def __init__(self, code: str, detail: str) -> None:
        """`code`: the role error's (`role_<kind>`, or `connector_offline` and the like)."""
        super().__init__(detail)
        self.code = code

    @classmethod
    def from_role(cls, exc: "RoleError") -> Self:
        return cls(exc.code, str(exc))

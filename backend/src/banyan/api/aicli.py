"""The lite-aicli hub in Banyan's process (design §7.1, provider `aicli`).

`liteaicli connect` on the owner's computer dials `/aicli/connect` (a WebSocket, published through
Caddy); the roles mapped to provider `aicli` call the facade `/aicli/a/<account>/v1` on loopback,
an OpenAI-compatible endpoint, with LITEAICLI_FACADE_KEY. Only this module and `banyan.main` import
lite_aicli. The connections live in this process's memory: one replica serves `/aicli/`.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from fastapi import FastAPI

from banyan.config import Settings
from banyan.llm import Role, RoleClient
from banyan.services.health import CheckStatus

if TYPE_CHECKING:  # lite_aicli is imported only when the hub is configured: it is POSIX-only
    from lite_aicli.hub import Hub

PREFIX = "/aicli"


def mount(app: FastAPI, settings: Settings) -> "Hub | None":
    """Mounts the hub when configured (before the app shell's catch-all, which would answer
    `/aicli/...` otherwise); `app.state.hub` is the hub or None."""
    hub = None
    if settings.aicli_tokens_file is not None:
        from lite_aicli.hub import FileTokenStore, Hub

        assert settings.aicli_facade_key is not None  # Settings requires it with the tokens file
        hub = Hub(
            FileTokenStore(settings.aicli_tokens_file),
            settings.aicli_facade_key.get_secret_value(),
        )
        app.mount(PREFIX, hub.asgi())
    app.state.hub = hub
    return hub


def connected(hub: "Hub", account: str) -> bool:
    return hub.registry.get(account) is not None


def online(hub: "Hub", settings: Settings) -> Callable[[], bool]:
    """Whether the configured account's connector is live, asked of the hub in memory."""
    account = settings.aicli_account
    assert account is not None  # Settings requires it with the tokens file
    return lambda: connected(hub, account)


def serves(llm: RoleClient, settings: Settings) -> Callable[[Role], bool]:
    """Whether a role's model is this hub's facade (its provider's base_url)."""
    facade = f"{PREFIX}/a/{settings.aicli_account}/v1"
    return lambda role: (llm.base_url(role) or "").rstrip("/").endswith(facade)


def status(hub: "Hub | None", account: str | None) -> CheckStatus:
    """/health's `aicli`: is the owner's connector online right now (no probe, no request)."""
    if hub is None or account is None:
        return "not_configured"
    return "ok" if connected(hub, account) else "unreachable"

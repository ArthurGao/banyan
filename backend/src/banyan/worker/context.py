"""What every handler may use."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from banyan.config import Settings
from banyan.llm import Role, RoleClient
from banyan.steward import StewardClient
from banyan.tools.web import Web
from banyan.worker.connector import Connector


@dataclass(frozen=True)
class WorkerContext:
    sessions: async_sessionmaker[AsyncSession]
    llm: RoleClient
    steward: StewardClient | None
    settings: Settings
    web: Web | None = None
    # The lite-aicli hub in this process (design §7.1); None without one.
    connector: Connector | None = None

    def connector_online(self, role: Role) -> bool | None:
        """Whether `role`'s model is reachable now through the hub's connector; None when this
        process cannot tell (no hub here, or the role does not go through it)."""
        if self.connector is None or not self.connector.serves(role):
            return None
        return self.connector.online()

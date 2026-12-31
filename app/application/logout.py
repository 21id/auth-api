from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.application.ports import HydraClient


class LogoutService:
    def __init__(self, *, hydra: HydraClient) -> None:
        self._hydra = hydra

    async def accept(self, challenge: str) -> str:
        return await self._hydra.accept_logout(challenge)

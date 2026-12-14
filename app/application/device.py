"""RFC 8628 device grant: confirm the user code shown on the screen."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.application.ports import HydraClient
    from app.domain.attempt import AuditLog


class DeviceService:
    def __init__(self, *, hydra: HydraClient, audit: AuditLog) -> None:
        self._hydra = hydra
        self._audit = audit

    async def confirm(self, device_challenge: str, user_code: str) -> str:
        """Accept the user code; Hydra then continues with the normal login/consent flow."""
        url = await self._hydra.accept_device(device_challenge, user_code=user_code)
        await self._audit.record("device.code_confirmed")
        return url

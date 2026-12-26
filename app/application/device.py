"""RFC 8628 device grant: confirm the user code shown on the screen."""

from typing import TYPE_CHECKING

from app.application.ports import DeviceRequest
from app.domain.policy import source_of

if TYPE_CHECKING:
    from app.application.ports import AttemptLimiter, DeviceRequests, HydraClient
    from app.domain.attempt import AuditLog, RequestContext


class DeviceService:
    def __init__(
        self,
        *,
        hydra: HydraClient,
        audit: AuditLog,
        requests: DeviceRequests | None = None,
        limiter: AttemptLimiter | None = None,
    ) -> None:
        self._hydra = hydra
        self._audit = audit
        self._requests = requests
        self._limiter = limiter

    async def admit(self, ip: str) -> None:
        """Count a code request of the address, apart from its sign-in budget."""
        if self._limiter and ip:
            await self._limiter.admit_source(f"device:{source_of(ip)}")

    async def remember(
        self, user_code: str, client_id: str, context: RequestContext, ttl: int
    ) -> None:
        """Keep who asked for a code for as long as the code lives."""
        if self._requests:
            request = DeviceRequest(
                client_id, context.ip, context.device, context.city, context.country
            )
            await self._requests.put(user_code, request, ttl)

    async def origin(self, user_code: str) -> DeviceRequest | None:
        return await self._requests.get(user_code) if self._requests and user_code else None

    async def confirm(self, device_challenge: str, user_code: str) -> str:
        """Accept the user code; Hydra then continues with the normal login/consent flow."""
        url = await self._hydra.accept_device(device_challenge, user_code=user_code)
        await self._audit.record("device.code_confirmed")
        return url

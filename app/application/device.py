"""RFC 8628 device grant: confirm the user code shown on the screen."""

from typing import TYPE_CHECKING

from app.application.ports import DeviceRequest
from app.domain.errors import NotFoundError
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

    async def _wrong_code(self, ip: str) -> None:
        """Count a code nobody asked for, so codes and their origins cannot be guessed."""
        if self._limiter and ip:
            await self._limiter.admit_source(f"usercode:{source_of(ip)}")

    async def origin(self, user_code: str, ip: str = "") -> DeviceRequest | None:
        if not self._requests or not user_code:
            return None
        found = await self._requests.get(user_code)
        if found is None:
            await self._wrong_code(ip)
        return found

    async def confirm(self, device_challenge: str, user_code: str, ip: str = "") -> str:
        """Accept the user code; Hydra then continues with the normal login/consent flow."""
        try:
            url = await self._hydra.accept_device(device_challenge, user_code=user_code)
        except NotFoundError:
            await self._wrong_code(ip)
            raise
        await self._audit.record("device.code_confirmed")
        return url

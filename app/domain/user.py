from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class UserView:
    """Read-only projection of the bot-owned `user` document."""

    id: str
    login: str
    is_verified: bool
    telegram_id: int | None = None
    name: str | None = None
    surname: str | None = None
    campus: str | None = None
    wave: str | None = None
    parallel: str | None = None
    personal_email: str | None = None
    phone: str | None = None
    language: str | None = None
    # "adm" or "sup" for staff without a School 21 login; None for students. Grants no rights.
    account_type: str | None = None


class UserRepository(Protocol):
    """Read-only access to student records shared by the bot and student portal."""

    async def get_by_login(self, login: str) -> UserView | None: ...

    async def get_by_id(self, user_id: str) -> UserView | None: ...

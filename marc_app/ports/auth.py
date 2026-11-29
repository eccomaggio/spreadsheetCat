from typing import Protocol, runtime_checkable

from marc_app.domain.models import UserContext


@runtime_checkable
class UserProvider(Protocol):
    async def get_current_user(self) -> UserContext:
        """Resolve the authenticated user for the current request or local session."""
        ...

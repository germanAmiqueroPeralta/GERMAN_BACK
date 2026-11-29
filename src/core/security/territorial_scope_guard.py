from uuid import UUID

from fastapi import HTTPException, Request

from ...modules.user_region.services.user_regions_service import userRegionService
from .territorial_scope import TerritorialScope


async def territorial_scope(request: Request) -> TerritorialScope:
    """Dependencia de FastAPI: alcance territorial del usuario autenticado (se recalcula en cada peticion)."""
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="No autenticado")

    return await userRegionService.scope_of(UUID(user["sub"]))

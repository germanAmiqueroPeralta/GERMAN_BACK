from .user_region_create_service import create
from .user_region_delete_service import delete
from .user_region_get_all_service import get_all
from .user_region_get_by_id_service import get_by_id
from .user_region_scope_service import scope_of


class UserRegionService:
    create = staticmethod(create)
    get_all = staticmethod(get_all)
    get_by_id = staticmethod(get_by_id)
    delete = staticmethod(delete)
    # Alcance territorial del usuario (spec 007)
    scope_of = staticmethod(scope_of)


userRegionService = UserRegionService()

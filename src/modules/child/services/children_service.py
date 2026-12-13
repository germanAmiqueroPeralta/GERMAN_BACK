from .child_create_service import create
from .child_delete_service import delete
from .child_get_all_service import get_all
from .child_get_by_id_service import get_by_id
from .child_get_page_service import get_page
from .child_scope_service import ids_in_scope
from .child_update_service import update
from ..repositories.child_repositories import childRepository


class ChildService:
    create = staticmethod(create)
    get_all = staticmethod(get_all)
    get_page = staticmethod(get_page)
    get_by_id = staticmethod(get_by_id)
    update = staticmethod(update)
    delete = staticmethod(delete)
    find_by_identifier = staticmethod(childRepository.find_by_identifier)
    # Alcance territorial (spec 007): ids de los ninos visibles para otros modulos
    ids_in_scope = staticmethod(ids_in_scope)


childService = ChildService()

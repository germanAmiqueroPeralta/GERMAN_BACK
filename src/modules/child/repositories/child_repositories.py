from .child_create_repository import create_child
from .child_delete_repository import delete_child
from .child_find_by_identifier_repository import find_child_by_identifier
from .child_get_all_repository import get_all_children
from .child_get_page_repository import get_children_page
from .child_get_by_id_repository import get_child_by_id
from .child_ids_by_facilities_repository import get_child_ids_by_facilities
from .child_update_repository import update_child


class ChildRepository:
    create = staticmethod(create_child)
    get_all = staticmethod(get_all_children)
    get_page = staticmethod(get_children_page)
    get_by_id = staticmethod(get_child_by_id)
    update = staticmethod(update_child)
    delete = staticmethod(delete_child)
    find_by_identifier = staticmethod(find_child_by_identifier)
    ids_by_facilities = staticmethod(get_child_ids_by_facilities)


childRepository = ChildRepository()

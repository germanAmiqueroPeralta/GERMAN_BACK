from .guardian_account_service import check_account, create_account, validate_new_account
from ..repositories.guardian_repositories import guardianRepository
from .guardian_create_service import create
from .guardian_delete_service import delete
from .guardian_get_all_service import get_all
from .guardian_get_by_id_service import get_by_id
from .guardian_link_child_service import attach_child, find_child, link_child_self_service
from .guardian_register_service import register
from .guardian_update_service import update


class GuardianService:
    create = staticmethod(create)
    get_all = staticmethod(get_all)
    get_by_id = staticmethod(get_by_id)
    update = staticmethod(update)
    delete = staticmethod(delete)
    approve_pending_link = staticmethod(guardianRepository.approve_pending_link)
    check_account = staticmethod(check_account)
    create_account = staticmethod(create_account)
    validate_new_account = staticmethod(validate_new_account)
    discard_new = staticmethod(guardianRepository.discard_new)
    find_child = staticmethod(find_child)
    attach_child = staticmethod(attach_child)
    link_child_self_service = staticmethod(link_child_self_service)
    register = staticmethod(register)


guardianService = GuardianService()

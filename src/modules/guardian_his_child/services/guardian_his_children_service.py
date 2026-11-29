from .guardian_his_child_create_service import create
from .guardian_his_child_delete_service import delete
from .guardian_his_child_get_all_service import get_all
from .guardian_his_child_get_by_id_service import get_by_id
from ..repositories.guardian_his_child_repositories import guardianHisChildRepository
from ..repositories.guardian_his_exclusion_repository import add_exclusion, remove_exclusion


class GuardianHisChildService:
    create = staticmethod(create)
    get_all = staticmethod(get_all)
    get_by_id = staticmethod(get_by_id)
    update = staticmethod(guardianHisChildRepository.update)
    delete = staticmethod(delete)
    # Guarda el vinculo sin repetir las validaciones de create (quien llama ya las hizo)
    save = staticmethod(guardianHisChildRepository.create)
    add_exclusion = staticmethod(add_exclusion)
    remove_exclusion = staticmethod(remove_exclusion)


guardianHisChildService = GuardianHisChildService()

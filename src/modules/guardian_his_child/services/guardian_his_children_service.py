from .guardian_his_child_create_service import create
from ..repositories.guardian_his_child_repositories import guardianHisChildRepository
from ..repositories.guardian_his_exclusion_repository import add_exclusion, remove_exclusion


class GuardianHisChildService:
    create = staticmethod(create)
    get_all = staticmethod(guardianHisChildRepository.get_all)
    update = staticmethod(guardianHisChildRepository.update)
    delete = staticmethod(guardianHisChildRepository.delete)
    # Guarda el vinculo sin repetir las validaciones de create (quien llama ya las hizo)
    save = staticmethod(guardianHisChildRepository.create)
    add_exclusion = staticmethod(add_exclusion)
    remove_exclusion = staticmethod(remove_exclusion)


guardianHisChildService = GuardianHisChildService()

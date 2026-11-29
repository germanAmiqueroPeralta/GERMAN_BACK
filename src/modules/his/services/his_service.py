from .his_find_child_service import find_child
from .his_followup_service import followup
from .his_guardians_service import children_of, confirm_guardian, guardians_of
from .his_scope_service import documents_in_scope, filter_documents
from ..repositories.his_population_repository import get_children_by_documents


class HisService:
    find_child = staticmethod(find_child)
    followup = staticmethod(followup)
    guardians_of = staticmethod(guardians_of)
    children_of = staticmethod(children_of)
    confirm_guardian = staticmethod(confirm_guardian)
    children_by_documents = staticmethod(get_children_by_documents)
    # Alcance territorial de los ninos de HIS (spec 007)
    documents_in_scope = staticmethod(documents_in_scope)
    filter_documents = staticmethod(filter_documents)


hisService = HisService()

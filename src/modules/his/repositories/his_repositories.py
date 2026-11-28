from .his_attentions_get_repository import get_his_attentions
from .his_children_find_repository import find_his_children
from .his_guardians_repository import get_his_children_of_guardian, get_his_guardians_of_children, has_guardian_tables
from .his_rules_get_all_repository import get_all_his_rules


class HisRepository:
    find_children = staticmethod(find_his_children)
    get_attentions = staticmethod(get_his_attentions)
    get_rules = staticmethod(get_all_his_rules)
    has_guardian_tables = staticmethod(has_guardian_tables)
    get_guardians_of_children = staticmethod(get_his_guardians_of_children)
    get_children_of_guardian = staticmethod(get_his_children_of_guardian)


hisRepository = HisRepository()

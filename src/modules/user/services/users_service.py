from .user_create_service import create
from .user_delete_service import delete
from .user_get_all_service import get_all
from .user_get_by_id_service import get_by_id
from .user_get_by_username_service import get_by_username
from .user_update_service import update
from ..repositories.user_repositories import userRepository


class UserService:
    create = staticmethod(create)
    get_all = staticmethod(get_all)
    get_by_id = staticmethod(get_by_id)
    get_by_username = staticmethod(get_by_username)
    update = staticmethod(update)
    delete = staticmethod(delete)
    # Datos de seguridad de la cuenta (login, bloqueo por intentos, cambio de contrasena)
    security = staticmethod(userRepository.security)
    locked_until = staticmethod(userRepository.locked_until)
    register_login_failure = staticmethod(userRepository.register_login_failure)
    reset_login_failures = staticmethod(userRepository.reset_login_failures)
    rehash_password = staticmethod(userRepository.rehash_password)
    set_password = staticmethod(userRepository.set_password)
    mark_temporary = staticmethod(userRepository.mark_temporary)
    # MFA (TOTP y codigos de recuperacion)
    set_mfa_pending = staticmethod(userRepository.set_mfa_pending)
    set_mfa_step = staticmethod(userRepository.set_mfa_step)
    enable_mfa = staticmethod(userRepository.enable_mfa)
    clear_mfa = staticmethod(userRepository.clear_mfa)
    consume_recovery_code = staticmethod(userRepository.consume_recovery_code)


userService = UserService()

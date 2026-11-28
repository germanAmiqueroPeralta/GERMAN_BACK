"""Registro de eventos de autenticacion (login, logout, MFA...) para la auditoria de seguridad."""

from ..repositories.auth_event_repository import log_auth_event

__all__ = ["log_auth_event"]

"""Configuracion comun de las pruebas.

Fija variables de entorno de prueba ANTES de importar la app, para que las pruebas no dependan
del .env local ni de una base de datos real (en CI no hay PostgreSQL ni SQL Server).
"""

import os

TEST_ENV = {
    "APP_ENV": "development",
    "JWT_SECRET": "clave-de-pruebas-automatizadas-0123456789abcdef",
    "JWT_ALGORITHM": "HS256",
    "DB_PASSWORD": "pruebas",
    "DB_SSLMODE": "disable",
    "MSSQL_ENCRYPTION": "off",
    "AUDIT_CHAIN_KEY": "",
    "MFA_ENCRYPTION_KEY": "",
    "MFA_REQUIRED": "false",
    "INSTANCE_ID": "backend-pruebas",
}
os.environ.update(TEST_ENV)

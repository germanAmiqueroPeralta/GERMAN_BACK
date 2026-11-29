"""Cabecera X-Instance: identifica que replica del backend respondio (demostracion de balanceo).

El valor es INSTANCE_ID (o el hostname del contenedor): un nombre corto, sin IPs ni datos del
servidor. Es un middleware ASGI puro, asi se agrega tambien a las respuestas de error (401, 403,
404, 422...) y a las respuestas en streaming. Los 500 de excepciones no controladas los arma
ServerErrorMiddleware, que queda por fuera de todo middleware: por eso exception_handlers.py
llama tambien a set_instance_header.
"""

from starlette.datastructures import MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..config.config import config

INSTANCE_HEADER = "X-Instance"


def set_instance_header(response: Response) -> Response:
    response.headers[INSTANCE_HEADER] = config.instance_id
    return response


class InstanceHeaderMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_instance(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[INSTANCE_HEADER] = config.instance_id
            await send(message)

        await self.app(scope, receive, send_with_instance)

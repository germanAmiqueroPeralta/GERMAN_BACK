from urllib.parse import quote

from fastapi.responses import Response


def content_disposition(filename: str) -> str:
    """Misma cabecera que FileResponse(filename=...) de Starlette (attachment, nombre en UTF-8 si hace falta)."""
    quoted = quote(filename)
    if quoted != filename:
        return f"attachment; filename*=utf-8''{quoted}"
    return f'attachment; filename="{filename}"'


def download(content: bytes, media_type: str, filename: str) -> Response:
    """Descarga de un archivo ya leido en memoria (disco local o S3; las evidencias miden hasta 10 MB)."""
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": content_disposition(filename)})

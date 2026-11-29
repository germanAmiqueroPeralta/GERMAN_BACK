import re

from ....core.db.sqlserver import SqlServerUnavailableError
from ....core.http.error import error
from ....core.http.succes import success
from ....core.http.uuid_param import InvalidUUIDError, parse_uuid
from ...guardian.services.guardians_service import guardianService
from ...guardian_his_child.services.guardian_his_child_sync_service import safe_sync_from_his
from ...guardian_his_child.services.guardian_his_children_service import guardianHisChildService
from ..services.his_service import hisService


async def child_handler(document_number: str, scope=None):
    try:
        if not re.fullmatch(r"\d{8}", document_number):
            return error(400, "El DNI o CNV debe tener 8 digitos", ValueError(document_number))

        # Alcance territorial (spec 007): un nino de un establecimiento ajeno se trata como no encontrado.
        if not await hisService.filter_documents([document_number], scope):
            return error(404, f"No hay ningun nino con documento {document_number} en HIS-MINSA", ValueError(document_number))

        data = await hisService.followup([{"document_number": document_number}], with_attentions=True)

        if not data["children"]:
            return error(404, f"No hay ningun nino con documento {document_number} en HIS-MINSA", ValueError(document_number))

        child = data["children"][0]
        links = await guardianHisChildService.get_all(None, document_number)
        his_guardians = (await hisService.guardians_of([document_number])).get(document_number, [])
        return success(
            200,
            "Nino encontrado en HIS-MINSA",
            {
                "child": child,
                "controls": data["controls"],
                "attentions": data["attentions"].get(child["id"], []),
                "links": [link.to_dict() for link in links],
                "his_guardians": [guardian.to_dict() for guardian in his_guardians],
            },
        )

    except SqlServerUnavailableError as err:
        return error(503, str(err), err)

    except Exception as err:
        return error(500, "Error al consultar HIS-MINSA", err)


async def guardian_handler(guardian_id: str, scope=None, caller_id=None):
    try:
        guardian_uuid = parse_uuid(guardian_id, "guardian_id")
        # Alcance territorial (spec 007): un padre sin hijos en el territorio no existe para el coordinador.
        guardian = await (guardianService.get_by_id(guardian_uuid, scope) if scope is not None else guardianService.get_by_id(guardian_uuid))
        if guardian is None and scope is not None and not scope.unrestricted:
            return error(404, "Apoderado no encontrado", ValueError(f"guardian_id={guardian_id}"))
        # Si ya tiene algun vinculo verificado, se le agregan solos los hijos que HIS asocia a su DNI
        # (linked_by = el personal que abrio la ficha).
        await safe_sync_from_his(guardian, linked_by=caller_id)
        links = await guardianHisChildService.get_all(guardian_uuid, None)
        data = await hisService.followup([link.to_dict() for link in links])

        # Hijos que HIS asocia al DNI de este padre y que aun no estan vinculados (p. ej. desvinculados a
        # proposito, o padre aun sin vinculo verificado): se sugieren al admin.
        linked = {link.document_number for link in links}
        suggestions = [
            child.to_dict()
            for child in (await hisService.children_of(guardian.dni) if guardian and guardian.dni else [])
            if child.document_number not in linked
        ]
        return success(
            200,
            "Hijos de HIS-MINSA obtenidos correctamente",
            {"children": data["children"], "controls": data["controls"], "suggestions": suggestions},
        )

    except InvalidUUIDError as err:
        return error(400, str(err), err)

    except SqlServerUnavailableError as err:
        return error(503, str(err), err)

    except Exception as err:
        return error(500, "Error al consultar HIS-MINSA", err)

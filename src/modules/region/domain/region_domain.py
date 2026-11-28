from dataclasses import dataclass
from typing import Optional
from uuid import UUID


@dataclass
class Region:
    id: UUID
    name: str
    health_network: Optional[str] = None
    active: bool = True
    # Codigo de la micro red en HIS-MINSA (DISA-RED-MICRORED) si se sincroniza con HIS.
    his_code: Optional[str] = None

    @classmethod
    def from_row(cls, row) -> "Region":
        return cls(
            id=row["id"],
            name=row["name"],
            health_network=row["health_network"],
            active=row["active"],
            his_code=row.get("his_code"),
        )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "name": self.name,
            "health_network": self.health_network,
            "active": self.active,
            "his_code": self.his_code,
        }

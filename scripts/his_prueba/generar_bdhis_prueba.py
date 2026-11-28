"""
Genera el script SQL de BDHIS_PRUEBA: una copia de prueba del HIS-MINSA con 500 ninos,
sus padres/apoderados y sus atenciones (vacunas, CRED, hierro, hemoglobina, visitas...).

- Mismas tablas y columnas que BDHIS_MINSA (las lee el programa sin cambiar codigo).
  Los catalogos (CIE/CPMS, dosis, establecimientos) se copian de BDHIS_MINSA, que debe existir
  en la misma instancia.
- Dos tablas nuevas que el HIS real no tiene: MAESTRO_APODERADO (padre, madre o apoderado)
  y PACIENTE_APODERADO (que adulto es responsable de que nino y con que parentesco).
- Los datos son ficticios y reproducibles (semilla fija). DNIs: ninos 9xxxxxxx, adultos 4xxxxxxx-7xxxxxxx.

Uso (desde srs-back):
    python scripts/his_prueba/generar_bdhis_prueba.py --salida bdhis_prueba.sql
    sqlcmd -S . -E -C -f 65001 -i bdhis_prueba.sql
Con --recrear, el SQL borra BDHIS_PRUEBA si ya existe (sin el, falla si existe).
"""

import argparse
import datetime as dt
import random
from collections import Counter, defaultdict

DB = "BDHIS_PRUEBA"
SOURCE_DB = "BDHIS_MINSA"
TOTAL_CHILDREN = 500

# Establecimientos reales de la Red Huamanga (Id_Establecimiento de MAESTRO_HIS_ESTABLECIMIENTO) y su ubigeo.
FACILITIES = [
    (3596, "050110", 14),  # C.S. San Juan Bautista
    (3574, "050115", 14),  # C.S. Los Licenciados
    (3552, "050101", 11),  # C.S. Belen
    (3600, "050101", 9),   # C.S. Santa Elena
    (3558, "050104", 8),   # C.S. Carmen Alto
    (3560, "050104", 7),   # C.S. Vista Alegre
    (64682, "050115", 6),  # C.S. Nazareno
    (6860, "050110", 6),   # Los Olivos
    (3601, "050116", 6),   # C.S. Conchopata
    (3597, "050110", 5),   # P.S. Nahuinpuquio
    (6876, "050115", 5),   # C.S. Mollepata
]
HOSPITAL = (3573, "050115")  # Hospital Jesus Nazareno: donde nacen muchos

SURNAMES = [
    "Quispe", "Huaman", "Mendoza", "Gutierrez", "Palomino", "Cardenas", "Ccahuana", "Huancahuari",
    "Pariona", "Taipe", "Yupanqui", "Ramos", "Flores", "Rojas", "Vargas", "Sulca", "Tineo", "Pacheco",
    "Medina", "Ore", "Gomez", "Prado", "Bautista", "Lapa", "Ayala", "Conde", "Janampa", "Huaylla",
    "Garcia", "Cisneros", "Altamirano", "Chavez", "Tito", "Ccorahua", "Vilca", "Navarro", "Barboza",
    "Romero", "Torres", "Escalante", "Cuadros", "Allcca", "Mitma", "Najarro", "Infanzon", "Uribe",
]
FEMALE_NAMES = [
    "Maria", "Rosa", "Carmen", "Lucia", "Ana", "Juana", "Elena", "Sofia", "Valeria", "Camila", "Luz",
    "Milagros", "Yesenia", "Gladys", "Nelly", "Ruth", "Flor", "Karina", "Maribel", "Rocio", "Diana",
    "Isabel", "Fiorella", "Yolanda", "Edith", "Jhoselyn", "Nayeli", "Ximena", "Abigail", "Luana",
]
MALE_NAMES = [
    "Juan", "Jose", "Luis", "Carlos", "Pedro", "Miguel", "Jorge", "Victor", "Edwin", "Wilber", "Raul",
    "Hector", "Julio", "Fredy", "Ruben", "Elmer", "Cesar", "Alex", "Rodrigo", "Diego", "Mateo",
    "Santiago", "Thiago", "Gael", "Liam", "Dylan", "Adrian", "Joaquin", "Fabricio", "Angel",
]
STREETS = [
    "Jr. Libertad", "Av. Independencia", "Jr. 28 de Julio", "Av. Mariscal Caceres", "Jr. Bellido",
    "Av. Cusco", "Jr. Asamblea", "Av. Ramon Castilla", "Jr. Quinua", "Av. Javier Perez de Cuellar",
    "Jr. Callao", "Psje. Los Pinos", "Av. Los Licenciados", "Jr. Manco Capac", "Asoc. Santa Rosa Mz. B",
]

# Calendario de atenciones por edad (dias): (dia, codigo HIS, Id_Dosis, Valor_Lab, tipo).
# Usa los mismos codigos que his_service_rules del programa, para que salgan como cumplidas.
SCHEDULE = [
    # Recien nacido
    (0, "90585", 1, None, "vac"), (0, "90744", 1, None, "vac"),
    (2, "99381.01", None, "1", "cred"), (2, "99401.03", None, None, "x"), (2, "99401.08", None, None, "x"),
    (5, "36416", None, None, "x"),
    (7, "99381.01", None, "2", "cred"), (7, "99401.04", None, None, "x"), (7, "99401.10", None, None, "x"),
    (8, "C0011", None, None, "x"), (10, "99502", None, None, "x"),
    (14, "99381.01", None, "3", "cred"), (21, "99381.01", None, "4", "cred"),
    # Vacunas del primer ano
    (60, "90713", 2, None, "vac"), (60, "90670", 2, None, "vac"), (60, "90722", 2, None, "vac"), (60, "90681", 2, None, "vac"),
    (120, "90713", 3, None, "vac"), (120, "90670", 3, None, "vac"), (120, "90722", 3, None, "vac"), (120, "90681", 3, None, "vac"),
    (180, "90713", 4, None, "vac"), (180, "90722", 4, None, "vac"),
    (210, "90685", 2, None, "vac"),
    # Hierro, hemoglobina, visitas, sesion ALI, odontologia
    (120, "Z2982", None, None, "x"), (150, "99199.17", None, None, "x"), (180, "85018", None, None, "hb"),
    (125, "C0011", None, None, "x"), (185, "C0011", None, None, "x"), (240, "C0011", None, None, "x"), (275, "C0011", None, None, "x"),
    (200, "C0010", None, "ALI", "x"), (205, "D0150", None, None, "x"),
    # 1 ano
    (365, "90707", 2, None, "vac"), (370, "85018", None, None, "hb"), (400, "99199.17", None, None, "x"),
    (410, "D1206", None, None, "x"), (540, "90701", 5, None, "vac"),
    # 2, 3 y 4 anos
    (735, "85018", None, None, "hb"), (740, "99199.28", None, None, "x"), (760, "99199.17", None, None, "x"), (800, "D1206", None, None, "x"),
    (1100, "85018", None, None, "hb"), (1105, "99199.28", None, None, "x"), (1120, "99199.17", None, None, "x"),
    (1460, "90701", 9, None, "vac"), (1465, "85018", None, None, "hb"), (1470, "99199.28", None, None, "x"), (1480, "99199.17", None, None, "x"),
]
# CRED: mensual el primer ano, bimestral el segundo, trimestral el tercero, semestral el cuarto y quinto; anual de 5 a 11.
SCHEDULE += [(int(30.4 * m), "99381", None, None, "cred") for m in range(1, 12)]
SCHEDULE += [(365 + 61 * k, "99382", None, None, "cred") for k in range(6)]
SCHEDULE += [(730 + 91 * k, "99382", None, None, "cred") for k in range(4)]
SCHEDULE += [(1095 + 182 * k, "99382", None, None, "cred") for k in range(2)]
SCHEDULE += [(1460 + 182 * k, "99382", None, None, "cred") for k in range(2)]
for year in range(5, 12):
    base = 365 * year + 5
    SCHEDULE += [(base, "99383", None, None, "cred"), (base + 3, "85018", None, None, "hb"),
                 (base + 5, "99199.28", None, None, "x"), (base + 10, "Z2982", None, None, "x")]

# Perfil de cumplimiento: probabilidad de que cada atencion se haya hecho.
PROFILES = [("al_dia", 0.55, 0.96), ("regular", 0.30, 0.75), ("atrasado", 0.15, 0.40)]


class Generator:
    def __init__(self, seed: int, today: dt.date):
        self.r = random.Random(seed)
        self.today = today
        self.used_dnis: set[str] = set()
        self.parents: list[dict] = []
        self.children: list[dict] = []
        self.links: list[dict] = []
        self.attentions: list[dict] = []
        self.cita_seq = 700000000
        self.fathers_pool: list[dict] = []

    # ---------- utilidades ----------
    def dni(self, low: int, high: int) -> str:
        while True:
            value = str(self.r.randint(low, high))
            if value not in self.used_dnis:
                self.used_dnis.add(value)
                return value

    def weighted(self, items, weights):
        return self.r.choices(items, weights=weights, k=1)[0]

    def phone(self) -> str:
        return "9" + "".join(str(self.r.randint(0, 9)) for _ in range(8))

    def address(self) -> str:
        return f"{self.r.choice(STREETS)} {self.r.randint(100, 1999)}, Huamanga"

    # ---------- adultos ----------
    def new_parent(self, gender: str, min_age: int, max_age: int, ubigeo: str, address: str) -> dict:
        names = FEMALE_NAMES if gender == "F" else MALE_NAMES
        first = " ".join(self.r.sample(names, 2 if self.r.random() < 0.6 else 1))
        p_last, m_last = self.r.sample(SURNAMES, 2)
        birth = self.today - dt.timedelta(days=self.r.randint(min_age * 365, max_age * 365))
        email = None
        if self.r.random() < 0.6:
            email = f"{first.split()[0].lower()}.{p_last.lower()}{self.r.randint(1, 99)}@example.com"
        parent = {
            "Id_Apoderado": f"A{len(self.parents) + 1:06d}",
            "Id_Tipo_Documento": 1,
            "Numero_Documento": self.dni(40000000, 79999999),
            "Apellido_Paterno": p_last,
            "Apellido_Materno": m_last,
            "Nombres": first,
            "Fecha_Nacimiento": birth,
            "Id_Genero": gender,
            "Telefono": self.phone(),
            "Correo": email,
            "Domicilio": address,
            "Ubigeo": ubigeo,
            "Fecha_Alta": dt.datetime.combine(self.today - dt.timedelta(days=self.r.randint(30, 2000)), dt.time(9, 0)),
        }
        self.parents.append(parent)
        return parent

    # ---------- familias ----------
    def youngest_age_days(self) -> int:
        band = self.weighted([(5, 365), (366, 730), (731, 1095), (1096, 1460), (1461, 1825), (1826, 3650)],
                             [35, 22, 17, 13, 8, 5])
        return self.r.randint(*band)

    def family(self, family_no: int, max_children: int) -> None:
        structure = self.weighted(["ambos", "madre", "padre", "apoderado"], [55, 33, 7, 5])
        n_children = min(self.weighted([1, 2, 3, 4], [60, 28, 10, 2]), max_children)
        facility_id, ubigeo, _ = self.weighted(FACILITIES, [f[2] for f in FACILITIES])
        address = self.address()

        mother = father = guardian = None
        if structure in ("ambos", "madre"):
            mother = self.new_parent("F", 18, 42, ubigeo, address)
        if structure in ("ambos", "padre"):
            # Algunos papas tienen hijos en otra familia (con otra mama).
            if self.fathers_pool and self.r.random() < 0.06:
                father = self.fathers_pool.pop(self.r.randrange(len(self.fathers_pool)))  # solo una familia extra
            else:
                father = self.new_parent("M", 19, 50, ubigeo, address)
                self.fathers_pool.append(father)
        if structure == "apoderado":
            guardian = self.new_parent(self.weighted(["F", "M"], [75, 25]), 40, 70, ubigeo, address)
            guardian_relationship = ("ABUELA" if guardian["Id_Genero"] == "F" else "ABUELO") if self.r.random() < 0.7 else (
                "TIA" if guardian["Id_Genero"] == "F" else "TIO")

        if father and mother:
            surnames = (father["Apellido_Paterno"], mother["Apellido_Paterno"])
        elif mother:
            surnames = (mother["Apellido_Paterno"], mother["Apellido_Materno"])
        elif father:
            surnames = (father["Apellido_Paterno"], self.r.choice(SURNAMES))
        else:
            surnames = tuple(self.r.sample(SURNAMES, 2))

        age = self.youngest_age_days()
        ages = [age]
        for _ in range(n_children - 1):
            age += self.r.randint(420, 1300)
            if age > 4300:
                break
            ages.append(age)

        for age_days in ages:
            child = self.new_child(family_no, age_days, surnames, facility_id, ubigeo, address)
            if mother:
                self.links.append({"Id_Paciente": child["Id_Paciente"], "Id_Apoderado": mother["Id_Apoderado"],
                                   "Parentesco": "MADRE", "Es_Responsable": 1})
            if father:
                self.links.append({"Id_Paciente": child["Id_Paciente"], "Id_Apoderado": father["Id_Apoderado"],
                                   "Parentesco": "PADRE", "Es_Responsable": 0 if mother else 1})
            if guardian:
                self.links.append({"Id_Paciente": child["Id_Paciente"], "Id_Apoderado": guardian["Id_Apoderado"],
                                   "Parentesco": guardian_relationship, "Es_Responsable": 1})

    # ---------- ninos ----------
    def new_child(self, family_no, age_days, surnames, facility_id, ubigeo, address) -> dict:
        gender = self.weighted(["F", "M"], [51, 49])
        names = FEMALE_NAMES if gender == "F" else MALE_NAMES
        first = self.r.choice(names[-15:])
        if self.r.random() < 0.5:
            first += " " + self.r.choice([n for n in names if n != first])
        birth = self.today - dt.timedelta(days=age_days)
        doc_type = 6 if age_days < 365 and self.r.random() < 0.35 else 1
        seq = len(self.children) + 1
        child = {
            "Id_Paciente": f"9{seq:011d}",
            "Id_Tipo_Documento_Paciente": doc_type,
            "Numero_Documento_Paciente": self.dni(90000000, 99999999),
            "Apellido_Paterno_Paciente": surnames[0],
            "Apellido_Materno_Paciente": surnames[1],
            "Nombres_Paciente": first,
            "Fecha_Nacimiento_Paciente": birth,
            "Id_Genero": gender,
            "Id_Etnia": "58",
            "Historia_Clinica": f"HC{seq:06d}",
            "Ficha_Familiar": f"FF{family_no:05d}",
            "Ubigeo_Nacimiento": HOSPITAL[1] if self.r.random() < 0.6 else ubigeo,
            "Ubigeo_Reniec": ubigeo,
            "Domicilio_Reniec": address,
            "Ubigeo_Declarado": ubigeo,
            "Domicilio_Declarado": address,
            "Referencia_Domicilio": self.r.choice(["Frente al parque", "Cerca al mercado", "Al costado de la iglesia",
                                                   "Altura del colegio", "Esquina con la avenida", None]),
            "Id_Pais": "PER",
            "Id_Establecimiento": facility_id,
            "Fecha_Alta": dt.datetime.combine(birth, dt.time(10, 0)),
            "Fecha_Modificacion": None,
            # Solo para el resumen (no van a la BD)
            "_profile": self.weighted([p[0] for p in PROFILES], [p[1] for p in PROFILES]),
            "_risk": self.weighted(["none", "premature", "low_weight", "premature_low_weight"], [90, 4, 4, 2]),
            "_born_in_hospital": self.r.random() < 0.6,
        }
        self.children.append(child)
        self.child_attentions(child)
        return child

    def growth(self, child, age_days: int):
        months = age_days / 30.4
        weight = 2.2 if child["_risk"] != "none" else self.r.uniform(2.9, 3.6)
        height = 45.0 if child["_risk"] != "none" else self.r.uniform(48.5, 51.5)
        # Ganancia mensual aproximada por tramo de edad (meses): kg/mes y cm/mes.
        for start, end, w_rate, h_rate in ((0, 3, 0.9, 3.5), (3, 6, 0.6, 2.0), (6, 12, 0.4, 1.3), (12, 24, 0.22, 0.9), (24, 200, 0.17, 0.6)):
            step = max(0.0, min(months, end) - start)
            weight += step * w_rate
            height += step * h_rate
        factor = 1.03 if child["Id_Genero"] == "M" else 1.0
        weight *= factor * self.r.uniform(0.93, 1.07)
        height *= factor * self.r.uniform(0.97, 1.03)
        return round(weight, 3), round(height, 2)

    def child_attentions(self, child) -> None:
        birth = child["Fecha_Nacimiento_Paciente"]
        age_now = (self.today - birth).days
        probability = {p[0]: p[2] for p in PROFILES}[child["_profile"]]
        events = []

        if child["_risk"] != "none":
            codes = {"premature": ["P073"], "low_weight": ["P0712"], "premature_low_weight": ["P073", "P0712"]}[child["_risk"]]
            events += [(0, code, None, None, "dx") for code in codes]
            events += [(30, "85018.01", None, None, "hb"), (32, "99199.17", None, None, "x")]

        for day, code, dose, lab, kind in SCHEDULE:
            if self.r.random() < probability:
                actual = day + (self.r.randint(0, 3) if day < 30 else self.r.randint(-5, 10))
            elif kind == "vac" and self.r.random() < 0.4:
                actual = day + self.r.randint(15, 45)  # vacuna puesta tarde
            else:
                continue
            actual = max(0, actual)
            if actual <= age_now:
                events.append((actual, code, dose, lab, kind))

        by_date: dict[int, list] = defaultdict(list)
        for event in events:
            by_date[event[0]].append(event)

        first_visit = True
        for day in sorted(by_date):
            date = birth + dt.timedelta(days=day)
            in_hospital = day <= 3 and child["_born_in_hospital"]
            facility = HOSPITAL[0] if in_hospital else child["Id_Establecimiento"]
            self.cita_seq += self.r.randint(1, 50)
            cita = str(self.cita_seq)
            page, record = self.r.randint(1, 600), self.r.randint(1, 25)
            staff = str(self.r.randint(1000000, 9999999))
            for correlative, (_, code, dose, lab, kind) in enumerate(by_date[day], start=1):
                weight = height = hb = head = None
                if kind == "cred":
                    weight, height = self.growth(child, day)
                    if day < 730:
                        head = round(34 + 12 * min(day, 730) / 730 + self.r.uniform(-1, 1), 2)
                if kind == "hb":
                    hb = round(self.r.uniform(9.4, 13.8), 2)
                age_y, rem = divmod(day, 365)
                age_m, age_d = divmod(rem, 30)
                if day < 30:
                    edad_reg, tipo_edad = day, "D"
                elif day < 365:
                    edad_reg, tipo_edad = day // 30, "M"
                else:
                    edad_reg, tipo_edad = age_y, "A"
                self.attentions.append({
                    "Id_Cita": cita, "Anio": str(date.year), "Mes": str(date.month), "Dia": str(date.day),
                    "Fecha_Atencion": date, "Lote": f"{self.r.randint(1, 99):03d}", "Num_Pag": page, "Num_Reg": record,
                    "Id_Ups": "301203" if kind == "cred" else "302303", "Id_Establecimiento": facility,
                    "Id_Paciente": child["Id_Paciente"], "Id_Personal": staff, "Id_Registrador": staff[:5],
                    "Id_Financiador": "2", "Id_Condicion_Establecimiento": "N" if first_visit else "C",
                    "Id_Condicion_Servicio": "N" if first_visit else "R", "Edad_Reg": edad_reg, "Tipo_Edad": tipo_edad,
                    "Anio_Actual_Paciente": age_y, "Mes_Actual_Paciente": age_m, "Dia_Actual_Paciente": age_d,
                    "Id_Turno": self.r.choice("MT"), "Codigo_Item": code, "Tipo_Diagnostico": "D", "Valor_Lab": lab,
                    "Id_Correlativo_Item": correlative, "Id_Correlativo_Lab": 1, "Peso": weight, "Talla": height,
                    "Hemoglobina": hb, "Perimetro_Cefalico": head, "Id_Dosis": dose,
                    "Fecha_Registro": dt.datetime.combine(date + dt.timedelta(days=self.r.randint(0, 3)),
                                                          dt.time(self.r.randint(8, 17), self.r.randint(0, 59))),
                    "Id_Pais": "PER", "renipress": str(facility), "Id_AplicacionOrigen": 1,
                })
            first_visit = False
        if by_date:
            child["Fecha_Modificacion"] = dt.datetime.combine(birth + dt.timedelta(days=max(by_date)), dt.time(18, 0))

    def run(self) -> None:
        family_no = 0
        while len(self.children) < TOTAL_CHILDREN:
            family_no += 1
            self.family(family_no, TOTAL_CHILDREN - len(self.children))


# ---------- SQL ----------
def sql_value(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dt.datetime):
        return f"'{value.strftime('%Y-%m-%dT%H:%M:%S')}'"
    if isinstance(value, dt.date):
        return f"'{value.isoformat()}'"
    return "N'" + str(value).replace("'", "''") + "'"


def inserts(table: str, rows: list[dict], batch: int = 500) -> list[str]:
    if not rows:
        return []
    columns = [c for c in rows[0] if not c.startswith("_")]
    out = []
    for start in range(0, len(rows), batch):
        values = ",\n".join("(" + ", ".join(sql_value(row[c]) for c in columns) + ")" for row in rows[start:start + batch])
        out.append(f"INSERT INTO dbo.{table} ({', '.join(columns)}) VALUES\n{values};")
    return out


def build_sql(gen: Generator, recreate: bool) -> str:
    parts = ["SET NOCOUNT ON;", "SET XACT_ABORT ON;", "USE master;"]
    if recreate:
        parts.append(f"IF DB_ID(N'{DB}') IS NOT NULL BEGIN ALTER DATABASE [{DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{DB}]; END;")
    else:
        parts.append(f"IF DB_ID(N'{DB}') IS NOT NULL BEGIN RAISERROR(N'{DB} ya existe. Usa --recrear para regenerarla.', 16, 1); SET NOEXEC ON; END;")
    parts += [
        f"IF DB_ID(N'{SOURCE_DB}') IS NULL BEGIN RAISERROR(N'Falta {SOURCE_DB}: de alli se copian los catalogos.', 16, 1); SET NOEXEC ON; END;",
        "GO",
        f"CREATE DATABASE [{DB}];",
        "GO",
        f"USE [{DB}];",
        "GO",
        "-- Catalogos copiados del HIS real",
        f"SELECT * INTO dbo.MAESTRO_HIS_CIE_CPMS FROM [{SOURCE_DB}].dbo.MAESTRO_HIS_CIE_CPMS;",
        f"SELECT * INTO dbo.MAESTRO_HIS_DOSIS FROM [{SOURCE_DB}].dbo.MAESTRO_HIS_DOSIS;",
        f"SELECT * INTO dbo.MAESTRO_HIS_ESTABLECIMIENTO FROM [{SOURCE_DB}].dbo.MAESTRO_HIS_ESTABLECIMIENTO;",
        "-- Misma estructura que el HIS real, vacias",
        f"SELECT TOP 0 * INTO dbo.MAESTRO_PACIENTE FROM [{SOURCE_DB}].dbo.MAESTRO_PACIENTE;",
        f"SELECT TOP 0 * INTO dbo.NOMINAL_TRAMA_NUEVO FROM [{SOURCE_DB}].dbo.NOMINAL_TRAMA_NUEVO;",
        "-- Tablas nuevas: padres, madres y apoderados (el HIS real no las tiene)",
        """CREATE TABLE dbo.MAESTRO_APODERADO (
    Id_Apoderado varchar(50) NOT NULL PRIMARY KEY,
    Id_Tipo_Documento int NOT NULL,
    Numero_Documento varchar(15) NOT NULL UNIQUE,
    Apellido_Paterno varchar(50) NOT NULL,
    Apellido_Materno varchar(50) NULL,
    Nombres varchar(150) NOT NULL,
    Fecha_Nacimiento date NULL,
    Id_Genero varchar(1) NULL,
    Telefono varchar(15) NULL,
    Correo varchar(100) NULL,
    Domicilio varchar(250) NULL,
    Ubigeo varchar(6) NULL,
    Fecha_Alta datetime NULL
);""",
        """CREATE TABLE dbo.PACIENTE_APODERADO (
    Id_Paciente varchar(50) NOT NULL,
    Id_Apoderado varchar(50) NOT NULL REFERENCES dbo.MAESTRO_APODERADO (Id_Apoderado),
    Parentesco varchar(20) NOT NULL,
    Es_Responsable bit NOT NULL DEFAULT 0,
    CONSTRAINT PK_PACIENTE_APODERADO PRIMARY KEY (Id_Paciente, Id_Apoderado)
);""",
        "GO",
    ]
    for table, rows in (("MAESTRO_APODERADO", gen.parents), ("MAESTRO_PACIENTE", gen.children),
                        ("PACIENTE_APODERADO", gen.links), ("NOMINAL_TRAMA_NUEVO", gen.attentions)):
        parts.append(f"-- {table}: {len(rows)} filas")
        for statement in inserts(table, rows):
            parts += [statement, "GO"]
    parts += [
        "-- Indices (los mismos que necesita el programa en el HIS real)",
        "CREATE INDEX IX_SICNA_NOMINAL_Paciente ON dbo.NOMINAL_TRAMA_NUEVO (Id_Paciente, Fecha_Atencion);",
        "CREATE INDEX IX_SICNA_PACIENTE_Documento ON dbo.MAESTRO_PACIENTE (Numero_Documento_Paciente);",
        "CREATE INDEX IX_SICNA_CIE_Codigo ON dbo.MAESTRO_HIS_CIE_CPMS (Codigo_Item);",
        "CREATE INDEX IX_SICNA_DOSIS_Id ON dbo.MAESTRO_HIS_DOSIS (id_dosis);",
        "CREATE INDEX IX_SICNA_EESS_Id ON dbo.MAESTRO_HIS_ESTABLECIMIENTO (Id_Establecimiento);",
        "CREATE INDEX IX_SICNA_APODERADO_Paciente ON dbo.PACIENTE_APODERADO (Id_Apoderado);",
        "GO",
        "-- Usuario de solo lectura del programa (si el login existe)",
        "IF SUSER_ID(N'sicna_his') IS NOT NULL BEGIN CREATE USER [sicna_his] FOR LOGIN [sicna_his]; ALTER ROLE [db_datareader] ADD MEMBER [sicna_his]; END;",
        "GO",
        "SELECT 'MAESTRO_APODERADO' AS tabla, COUNT(*) AS filas FROM dbo.MAESTRO_APODERADO UNION ALL "
        "SELECT 'MAESTRO_PACIENTE', COUNT(*) FROM dbo.MAESTRO_PACIENTE UNION ALL "
        "SELECT 'PACIENTE_APODERADO', COUNT(*) FROM dbo.PACIENTE_APODERADO UNION ALL "
        "SELECT 'NOMINAL_TRAMA_NUEVO', COUNT(*) FROM dbo.NOMINAL_TRAMA_NUEVO;",
        "GO",
    ]
    return "\n".join(parts) + "\n"


def summary(gen: Generator) -> str:
    children_per_parent = Counter(link["Id_Apoderado"] for link in gen.links)
    parents_per_child = Counter(link["Id_Paciente"] for link in gen.links)
    relationships = Counter(link["Parentesco"] for link in gen.links)
    ages = Counter(min((gen.today - c["Fecha_Nacimiento_Paciente"]).days // 365, 5) for c in gen.children)
    lines = [
        f"Ninos: {len(gen.children)} | Adultos: {len(gen.parents)} | Vinculos: {len(gen.links)} | Atenciones: {len(gen.attentions)}",
        f"Familias: {len({c['Ficha_Familiar'] for c in gen.children})}",
        "Parentescos: " + ", ".join(f"{k} {v}" for k, v in relationships.most_common()),
        "Hijos por adulto: " + ", ".join(f"{k} hijo(s): {v}" for k, v in sorted(Counter(children_per_parent.values()).items())),
        "Adultos por nino: " + ", ".join(f"{k}: {v}" for k, v in sorted(Counter(parents_per_child.values()).items())),
        "Edades: " + ", ".join(f"{'5+' if k == 5 else k} anos: {v}" for k, v in sorted(ages.items())),
        "Cumplimiento: " + ", ".join(f"{k} {v}" for k, v in Counter(c["_profile"] for c in gen.children).most_common()),
        "Condicion al nacer: " + ", ".join(f"{k} {v}" for k, v in Counter(c["_risk"] for c in gen.children).most_common()),
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--salida", default="bdhis_prueba.sql")
    parser.add_argument("--semilla", type=int, default=2026)
    parser.add_argument("--hoy", type=dt.date.fromisoformat, default=dt.date.today(), help="Fecha de referencia (AAAA-MM-DD)")
    parser.add_argument("--recrear", action="store_true", help="Borra BDHIS_PRUEBA si ya existe")
    args = parser.parse_args()

    gen = Generator(args.semilla, args.hoy)
    gen.run()
    with open(args.salida, "w", encoding="utf-8-sig") as f:
        f.write(build_sql(gen, args.recrear))
    print(summary(gen))
    print(f"SQL escrito en {args.salida}")


if __name__ == "__main__":
    main()

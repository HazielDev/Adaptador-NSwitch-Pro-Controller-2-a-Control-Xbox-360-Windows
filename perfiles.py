"""Perfiles de control: qué byte y qué bit de un reporte HID es cada botón y cada eje.

Un control USB manda "reportes": paquetes de bytes, varias veces por segundo. Cada
fabricante los organiza a su manera, así que para entender un control hay que saber
dónde guarda cada cosa. Eso es un perfil.

Hay perfiles integrados (los que ya vienen medidos) y perfiles del usuario, que crea
el asistente de configuración y se guardan en %APPDATA%.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Nombres de botón que entiende el traductor
BOTONES_CONOCIDOS = (
    "A", "B", "X", "Y", "L", "R", "ZL", "ZR", "MENOS", "MAS", "HOME", "CAPTURA", "C",
    "GL", "GR", "L3", "R3", "ARRIBA", "ABAJO", "IZQUIERDA", "DERECHA",
)
DIRECCIONES = ("ARRIBA", "ABAJO", "IZQUIERDA", "DERECHA")
EJES = ("LX", "LY", "RX", "RY")

# Formas de guardar un eje analógico dentro del reporte.
# nombre -> (bytes que ocupa, valor máximo, función que lo lee)
TIPOS_EJE: dict[str, tuple[int, int]] = {
    "u8": (1, 255),           # un byte entero
    "u12_lo": (2, 4095),      # 12 bits: byte + nibble bajo del siguiente
    "u12_hi": (2, 4095),      # 12 bits: nibble alto + byte siguiente
    "u16le": (2, 65535),      # 16 bits, little endian
}


def _leer_crudo(tipo: str, datos, o: int) -> int:
    if tipo == "u8":
        return datos[o]
    if tipo == "u12_lo":
        return datos[o] | ((datos[o + 1] & 0x0F) << 8)
    if tipo == "u12_hi":
        return (datos[o] >> 4) | (datos[o + 1] << 4)
    if tipo == "u16le":
        return datos[o] | (datos[o + 1] << 8)
    raise ValueError(f"tipo de eje desconocido: {tipo}")


@dataclass(frozen=True)
class Eje:
    """Un eje analógico (un stick o un gatillo) dentro del reporte."""

    tipo: str
    byte: int
    invertir: bool = False

    @property
    def maximo(self) -> int:
        return TIPOS_EJE[self.tipo][1]

    @property
    def fin(self) -> int:
        """Primer byte del reporte que ya no hace falta."""
        return self.byte + TIPOS_EJE[self.tipo][0]

    def leer(self, datos) -> float:
        """Devuelve 0..1. Con invertir=True, 0 y 1 se intercambian."""
        v = _leer_crudo(self.tipo, datos, self.byte) / self.maximo
        return 1.0 - v if self.invertir else v


@dataclass(frozen=True)
class Cruceta:
    """Cruceta codificada como un número (0..7 en el sentido del reloj desde ARRIBA).

    Muchos controles no dan un bit por dirección, sino un solo número.
    `valores` guarda el número que se vio en cada una de las 4 direcciones puras.
    """

    byte: int
    nibble: str  # "bajo", "alto" o "todo"
    valores: dict[str, int] = field(default_factory=dict)
    neutro: int = 15

    def _valor(self, datos) -> int:
        v = datos[self.byte]
        if self.nibble == "bajo":
            return v & 0x0F
        if self.nibble == "alto":
            return v >> 4
        return v

    def pulsadas(self, datos) -> frozenset[str]:
        v = self._valor(datos)
        if v == self.neutro or not self.valores:
            return frozenset()
        puras = [d for d in DIRECCIONES if d in self.valores]
        if not puras:
            return frozenset()
        # Una dirección pura coincide exacto; una diagonal cae justo entre dos.
        exactas = [d for d in puras if self.valores[d] == v]
        if exactas:
            return frozenset(exactas)
        vecinas = [d for d in puras if (self.valores[d] - v) % 8 == 1 or (v - self.valores[d]) % 8 == 1]
        return frozenset(vecinas) if len(vecinas) == 2 else frozenset()

    @property
    def fin(self) -> int:
        return self.byte + 1


@dataclass(frozen=True)
class Perfil:
    """Todo lo que hace falta para entender un control."""

    nombre: str
    vid: int
    pid: int
    report_id: int | None                      # None = el reporte no lleva byte de ID
    botones: dict[str, tuple[int, int]]        # nombre -> (byte, máscara)
    ejes: dict[str, Eje]                       # "LX", "LY", "RX", "RY"
    gatillos: dict[str, Eje] = field(default_factory=dict)   # "ZL", "ZR" analógicos
    cruceta: Cruceta | None = None
    arranque_nintendo: bool = False            # mandar la secuencia USB de Nintendo
    integrado: bool = False                    # viene con el programa, no se puede borrar

    @property
    def minimo(self) -> int:
        """Longitud mínima que debe tener un reporte para poder leerlo entero."""
        fines = [b + 1 for b, _ in self.botones.values()]
        fines += [e.fin for e in self.ejes.values()]
        fines += [e.fin for e in self.gatillos.values()]
        if self.cruceta is not None:
            fines.append(self.cruceta.fin)
        return max(fines, default=1)

    @property
    def clave(self) -> str:
        return f"{self.vid:04X}:{self.pid:04X}:{self.nombre}"

    def a_dict(self) -> dict:
        d = asdict(self)
        d.pop("integrado", None)
        d["ejes"] = {k: asdict(v) for k, v in self.ejes.items()}
        d["gatillos"] = {k: asdict(v) for k, v in self.gatillos.items()}
        d["cruceta"] = asdict(self.cruceta) if self.cruceta else None
        d["botones"] = {k: list(v) for k, v in self.botones.items()}
        return d

    @staticmethod
    def de_dict(d: dict, integrado: bool = False) -> "Perfil":
        return Perfil(
            nombre=d["nombre"],
            vid=d["vid"],
            pid=d["pid"],
            report_id=d.get("report_id"),
            botones={k: (v[0], v[1]) for k, v in d.get("botones", {}).items()},
            ejes={k: Eje(**v) for k, v in d.get("ejes", {}).items()},
            gatillos={k: Eje(**v) for k, v in d.get("gatillos", {}).items()},
            cruceta=Cruceta(**d["cruceta"]) if d.get("cruceta") else None,
            arranque_nintendo=d.get("arranque_nintendo", False),
            integrado=integrado,
        )


# ---------------------------------------------------------------- integrados

# Nintendo Switch 2 Pro Controller por USB. Medido sobre el control real:
# manda reportes con ID 0x09 sin necesidad de inicializarlo.
SWITCH2_PRO = Perfil(
    nombre="Nintendo Switch 2 Pro Controller (USB)",
    vid=0x057E,
    pid=0x2069,
    report_id=0x09,
    botones={
        # byte 3: botones de la derecha
        "B": (3, 0x01), "A": (3, 0x02), "Y": (3, 0x04), "X": (3, 0x08),
        "R": (3, 0x10), "ZR": (3, 0x20), "MAS": (3, 0x40), "R3": (3, 0x80),
        # byte 4: cruceta y botones de la izquierda
        "ABAJO": (4, 0x01), "DERECHA": (4, 0x02), "IZQUIERDA": (4, 0x04), "ARRIBA": (4, 0x08),
        "L": (4, 0x10), "ZL": (4, 0x20), "MENOS": (4, 0x40), "L3": (4, 0x80),
        # byte 5: sistema y paletas traseras
        "HOME": (5, 0x01), "CAPTURA": (5, 0x02), "GR": (5, 0x04), "GL": (5, 0x08), "C": (5, 0x10),
    },
    ejes={
        "LX": Eje("u12_lo", 6),
        "LY": Eje("u12_hi", 7),
        "RX": Eje("u12_lo", 9),
        "RY": Eje("u12_hi", 10),
    },
    arranque_nintendo=True,
    integrado=True,
)

INTEGRADOS: tuple[Perfil, ...] = (SWITCH2_PRO,)


# ------------------------------------------------------------ guardar/cargar

def carpeta_datos() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "AdaptadorProController2"


def archivo_perfiles() -> Path:
    return carpeta_datos() / "perfiles.json"


def cargar_usuario() -> list[Perfil]:
    """Perfiles creados con el asistente. Nunca lanza: si el archivo está roto, lista vacía."""
    ruta = archivo_perfiles()
    try:
        with ruta.open(encoding="utf-8") as f:
            crudo = json.load(f)
    except (OSError, ValueError):
        return []
    perfiles = []
    for d in crudo if isinstance(crudo, list) else []:
        try:
            perfiles.append(Perfil.de_dict(d))
        except (KeyError, TypeError, ValueError):
            continue  # perfil corrupto: lo ignoramos en vez de romper el programa
    return perfiles


def guardar_usuario(perfiles: list[Perfil]) -> None:
    carpeta_datos().mkdir(parents=True, exist_ok=True)
    tmp = archivo_perfiles().with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump([p.a_dict() for p in perfiles if not p.integrado], f, indent=1, ensure_ascii=False)
    tmp.replace(archivo_perfiles())  # reemplazo atómico: nunca queda a medias


def anadir(perfil: Perfil) -> list[Perfil]:
    """Guarda un perfil nuevo, sustituyendo otro del usuario con el mismo nombre y control."""
    perfiles = [p for p in cargar_usuario() if p.clave != perfil.clave]
    perfiles.append(perfil)
    guardar_usuario(perfiles)
    return perfiles


def borrar(perfil: Perfil) -> list[Perfil]:
    perfiles = [p for p in cargar_usuario() if p.clave != perfil.clave]
    guardar_usuario(perfiles)
    return perfiles


def todos() -> list[Perfil]:
    """Integrados primero, luego los del usuario."""
    return list(INTEGRADOS) + cargar_usuario()

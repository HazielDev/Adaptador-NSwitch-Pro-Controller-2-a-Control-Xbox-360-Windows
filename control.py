"""Lectura de un control USB cualquiera por HID, interpretado con un perfil.

Este módulo no sabe nada de ningún control en concreto: todo lo que distingue a
un mando de otro vive en su `Perfil` (ver perfiles.py).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import hid

from perfiles import Perfil

LONGITUD_REPORTE = 64

# El Switch 2 Pro necesita que alguien lo despierte si nadie lo ha hecho ya.
VID_NINTENDO = 0x057E
SECUENCIA_INICIO_NINTENDO = (
    # Activa el envío de reportes de entrada por USB
    bytes([0x03, 0x91, 0x00, 0x0D, 0x00, 0x08, 0x00, 0x00, 0x01, 0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF]),
    # Pide el formato de reporte
    bytes([0x03, 0x91, 0x00, 0x0A, 0x00, 0x04, 0x00, 0x00, 0x05, 0x00, 0x00, 0x00]),
    # LED de jugador 1
    bytes([0x09, 0x91, 0x00, 0x07, 0x00, 0x08, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00]),
)


class ControlError(Exception):
    pass


@dataclass(frozen=True)
class Estado:
    """Una foto del control. Ejes en 0..1 crudo; mayor = arriba o derecha."""

    botones: frozenset[str]
    lx: float
    ly: float
    rx: float
    ry: float
    zl: float  # gatillos en 0..1
    zr: float


# Un aparato HID dice para qué sirve. Estos dos son "mando" y "palanca".
USAGE_PAGE_GENERICA = 0x01
USAGES_MANDO = (0x04, 0x05)  # 0x04 = joystick, 0x05 = gamepad


@dataclass(frozen=True)
class Dispositivo:
    """Un aparato HID enchufado, tal como lo ve Windows."""

    vid: int
    pid: int
    nombre: str
    rutas: tuple[bytes, ...]  # una por interfaz HID
    es_mando: bool = False    # se presenta a Windows como mando o palanca

    @property
    def etiqueta(self) -> str:
        marca = "🎮 " if self.es_mando else ""
        return f"{marca}{self.nombre}  ({self.vid:04X}:{self.pid:04X})"


def listar() -> list[Dispositivo]:
    """Aparatos HID enchufados, agrupando las interfaces de un mismo aparato.

    Los que se anuncian como mando van primero: Windows no distingue un mando de
    un teclado hasta que se mira su descriptor, y la lista sin ordenar es un lío.
    """
    por_aparato: dict[tuple[int, int], dict] = {}
    for d in hid.enumerate():
        clave = (d["vendor_id"], d["product_id"])
        entrada = por_aparato.setdefault(clave, {"nombres": [], "rutas": [], "mando": False})
        entrada["rutas"].append(d["path"])
        nombre = (d.get("product_string") or "").strip()
        if nombre and nombre not in entrada["nombres"]:
            entrada["nombres"].append(nombre)
        if d.get("usage_page") == USAGE_PAGE_GENERICA and d.get("usage") in USAGES_MANDO:
            entrada["mando"] = True
    salida = []
    for (vid, pid), e in por_aparato.items():
        nombre = " / ".join(e["nombres"]) or "Sin nombre"
        salida.append(Dispositivo(vid, pid, nombre, tuple(e["rutas"]), e["mando"]))
    salida.sort(key=lambda d: (not d.es_mando, d.nombre.lower()))
    return salida


def rutas_de(vid: int, pid: int) -> list[bytes]:
    return [d["path"] for d in hid.enumerate(vid, pid)]


def despertar_nintendo() -> str | None:
    """Manda la secuencia de arranque por la interfaz bulk (MI_01).

    Devuelve None si salió bien, o un texto con el error.
    """
    try:
        import libusb_package
        import usb.core
        import usb.util
    except ImportError as e:
        return f"pyusb/libusb no disponible: {e}"

    backend = libusb_package.get_libusb1_backend()
    dev = usb.core.find(idVendor=VID_NINTENDO, backend=backend)
    if dev is None:
        return "el control no aparece por USB"
    try:
        intf = dev.get_active_configuration()[(1, 0)]
        es_salida = lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT  # noqa: E731
        ep_out = usb.util.find_descriptor(intf, custom_match=es_salida)
        ep_in = usb.util.find_descriptor(intf, custom_match=lambda e: not es_salida(e))
        usb.util.claim_interface(dev, 1)
        try:
            for cmd in SECUENCIA_INICIO_NINTENDO:
                ep_out.write(cmd, timeout=500)
                try:
                    ep_in.read(64, timeout=200)
                except usb.core.USBError:
                    pass
        finally:
            usb.util.release_interface(dev, 1)
    except usb.core.USBError as e:
        return str(e)
    finally:
        usb.util.dispose_resources(dev)
    return None


class Lector:
    """Abre un control y va leyendo reportes en crudo, sin interpretarlos."""

    def __init__(self, vid: int, pid: int) -> None:
        self.vid = vid
        self.pid = pid
        self._dev: hid.device | None = None

    def abrir_ruta(self, ruta: bytes) -> None:
        self.cerrar()
        dev = hid.device()
        dev.open_path(ruta)
        self._dev = dev

    def crudo(self, timeout_ms: int = 100) -> list[int] | None:
        """Un reporte tal cual. Lanza OSError si el control se desconecta."""
        if self._dev is None:
            raise OSError("control cerrado")
        datos = self._dev.read(LONGITUD_REPORTE, timeout_ms)
        return datos or None

    def cerrar(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            finally:
                self._dev = None


def buscar_interfaz(vid: int, pid: int, report_id: int | None, segundos: float = 0.6) -> bytes | None:
    """Prueba cada interfaz HID del control y devuelve la que manda el reporte esperado."""
    for ruta in rutas_de(vid, pid):
        lector = Lector(vid, pid)
        try:
            lector.abrir_ruta(ruta)
        except OSError:
            continue
        try:
            limite = time.monotonic() + segundos
            while time.monotonic() < limite:
                datos = lector.crudo(50)
                if not datos:
                    continue
                if report_id is None or datos[0] == report_id:
                    return ruta
        except OSError:
            continue
        finally:
            lector.cerrar()
    return None


class Control:
    """Un control abierto e interpretado con su perfil."""

    def __init__(self, perfil: Perfil) -> None:
        self.perfil = perfil
        self._lector = Lector(perfil.vid, perfil.pid)
        self._ids_vistos: set[int] = set()

    def abrir(self) -> Estado:
        """Abre el control y devuelve el primer estado leído."""
        p = self.perfil
        if not rutas_de(p.vid, p.pid):
            raise ControlError(f"No se encontró «{p.nombre}» (¿está conectado por USB?)")

        ruta = buscar_interfaz(p.vid, p.pid, p.report_id)
        error_arranque = None
        if ruta is None and p.arranque_nintendo:
            error_arranque = despertar_nintendo()
            ruta = buscar_interfaz(p.vid, p.pid, p.report_id, 1.5)
        if ruta is None:
            # Última oportunidad: abrir la primera interfaz y mirar qué llega
            rutas = rutas_de(p.vid, p.pid)
            if rutas:
                self._lector.abrir_ruta(rutas[0])
                estado = self._esperar(0.5)
                if estado:
                    return estado
                self.cerrar()
            self._fallo(error_arranque)

        self._lector.abrir_ruta(ruta)
        estado = self._esperar(1.0)
        if estado:
            return estado
        self.cerrar()
        self._fallo(error_arranque)

    def _fallo(self, error_arranque: str | None) -> None:
        if self._ids_vistos:
            ids = ", ".join(f"0x{i:02X}" for i in sorted(self._ids_vistos))
            raise ControlError(
                f"El control manda reportes que este perfil no entiende ({ids}). "
                "Usa «Configurar control» para medirlo."
            )
        if error_arranque:
            raise ControlError(
                f"No se pudo inicializar el control ({error_arranque}). "
                "Desconéctalo y vuelve a conectarlo, o abre Steam."
            )
        raise ControlError("El control no responde. Desconéctalo y vuelve a conectarlo.")

    def _esperar(self, segundos: float) -> Estado | None:
        limite = time.monotonic() + segundos
        while time.monotonic() < limite:
            estado = self.leer(50)
            if estado:
                return estado
        return None

    def leer(self, timeout_ms: int = 100) -> Estado | None:
        """Lee un reporte y lo interpreta. Lanza OSError si el control se desconecta."""
        datos = self._lector.crudo(timeout_ms)
        if datos is None:
            return None
        p = self.perfil
        if p.report_id is not None and datos[0] != p.report_id:
            self._ids_vistos.add(datos[0])
            return None
        if len(datos) < p.minimo:
            self._ids_vistos.add(datos[0])
            return None
        return interpretar(datos, p)

    def cerrar(self) -> None:
        self._lector.cerrar()


def interpretar(datos, perfil: Perfil) -> Estado:
    """Convierte un reporte en crudo en un Estado, según el perfil."""
    botones = {n for n, (b, m) in perfil.botones.items() if datos[b] & m}
    if perfil.cruceta is not None:
        botones |= perfil.cruceta.pulsadas(datos)

    def eje(nombre: str) -> float:
        e = perfil.ejes.get(nombre)
        return e.leer(datos) if e else 0.5

    def gatillo(nombre: str) -> float:
        e = perfil.gatillos.get(nombre)
        if e is not None:
            return e.leer(datos)
        return 1.0 if nombre in botones else 0.0

    return Estado(
        botones=frozenset(botones),
        lx=eje("LX"), ly=eje("LY"), rx=eje("RX"), ry=eje("RY"),
        zl=gatillo("ZL"), zr=gatillo("ZR"),
    )

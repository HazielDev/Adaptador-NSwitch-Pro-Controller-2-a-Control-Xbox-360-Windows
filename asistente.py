"""Asistente para configurar un control nuevo: lo mide y guarda su perfil.

Va pidiendo que mantengas pulsado cada botón y que muevas cada stick a los
topes, graba los reportes en crudo y se los pasa a medir.py, que deduce dónde
vive cada cosa. Tras cada botón comprueba al momento si lo ha pillado; si no,
lo pide otra vez, que es la única forma fiable de no acabar con un perfil a
medias (un botón rozado medio segundo no se distingue del ruido de un sensor).
"""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Callable

import medir
import perfiles
from control import Lector, despertar_nintendo, listar
from perfiles import BOTONES_CONOCIDOS, Perfil

FONDO = "#1e1f24"
PANEL = "#2a2c33"
TEXTO = "#e8e8ec"
SUAVE = "#9a9cab"
VERDE = "#22a559"
AMARILLO = "#e0b341"
ROJO = "#d64545"
AZUL = "#3b6fd4"
MORADO = "#7a4ec0"

SEG_REPOSO = 6.0
SEG_PREP = 1.2
SEG_MANTEN = 2.2

NOMBRE_BOTON = {
    "A": "A", "B": "B", "X": "X", "Y": "Y",
    "L": "L  (gatillo superior izquierdo)",
    "R": "R  (gatillo superior derecho)",
    "ZL": "ZL  (gatillo inferior izquierdo)",
    "ZR": "ZR  (gatillo inferior derecho)",
    "MENOS": "−  (menos / select)",
    "MAS": "+  (más / start)",
    "HOME": "Home  (botón central)",
    "CAPTURA": "Captura",
    "C": "C",
    "GL": "GL  (paleta trasera izquierda)",
    "GR": "GR  (paleta trasera derecha)",
    "L3": "Clic del stick IZQUIERDO",
    "R3": "Clic del stick DERECHO",
    "ARRIBA": "Cruceta  ARRIBA",
    "ABAJO": "Cruceta  ABAJO",
    "IZQUIERDA": "Cruceta  IZQUIERDA",
    "DERECHA": "Cruceta  DERECHA",
}

FASES_STICK = (
    ("LY+", "Stick IZQUIERDO: ARRIBA del todo"),
    ("LY-", "Stick IZQUIERDO: ABAJO del todo"),
    ("LX-", "Stick IZQUIERDO: IZQUIERDA del todo"),
    ("LX+", "Stick IZQUIERDO: DERECHA del todo"),
    ("RY+", "Stick DERECHO: ARRIBA del todo"),
    ("RY-", "Stick DERECHO: ABAJO del todo"),
    ("RX-", "Stick DERECHO: IZQUIERDA del todo"),
    ("RX+", "Stick DERECHO: DERECHA del todo"),
)


class Asistente(tk.Toplevel):
    def __init__(self, padre: tk.Misc, al_guardar: Callable[[Perfil], None]) -> None:
        super().__init__(padre)
        self.al_guardar = al_guardar
        self.title("Configurar un control")
        self.configure(bg=FONDO)
        self.geometry("660x470")
        self.minsize(600, 440)
        self.transient(padre)
        self.grab_set()

        self._lock = threading.Lock()
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None
        self._fase: str | None = None
        self._datos: dict[str, list[list[int]]] = {}
        self._error: str | None = None
        self._n = 0

        self.dispositivos: list = []
        self.elegido = None
        self.tareas: list[tuple[str, str]] = []
        self.i_tarea = 0
        self.etapa = "dispositivo"
        self.fin_etapa = 0.0
        self.reintentos = 0
        self.saltados: set[str] = set()

        self._construir()
        self._mostrar_dispositivos()
        self.protocol("WM_DELETE_WINDOW", self.cancelar)
        self._tic()

    # ------------------------------------------------------------- interfaz
    def _construir(self) -> None:
        self.titulo = tk.Label(self, text="", font=("Segoe UI", 12), bg=FONDO, fg=SUAVE)
        self.titulo.pack(pady=(16, 2))
        self.grande = tk.Label(self, text="", font=("Segoe UI", 22, "bold"), bg=FONDO, fg=TEXTO,
                               wraplength=600, justify="center")
        self.grande.pack(pady=(6, 2))
        self.ayuda = tk.Label(self, text="", font=("Segoe UI", 10), bg=FONDO, fg=SUAVE,
                              wraplength=600, justify="center")
        self.ayuda.pack()

        self.barra = tk.Canvas(self, height=18, bg=PANEL, highlightthickness=0)
        self.barra.pack(fill="x", padx=60, pady=12)

        self.zona = tk.Frame(self, bg=FONDO)
        self.zona.pack(fill="both", expand=True, padx=30)

        self.lista = tk.Listbox(self.zona, bg=PANEL, fg=TEXTO, selectbackground=AZUL,
                                font=("Segoe UI", 10), relief="flat", highlightthickness=0,
                                activestyle="none")
        self.resumen = tk.Text(self.zona, bg=PANEL, fg=TEXTO, font=("Consolas", 9), relief="flat",
                               highlightthickness=0, wrap="word", height=8)
        self.fila_nombre = tk.Frame(self.zona, bg=FONDO)
        tk.Label(self.fila_nombre, text="Nombre:", font=("Segoe UI", 10), bg=FONDO, fg=SUAVE).pack(side="left")
        self.entrada = tk.Entry(self.fila_nombre, font=("Segoe UI", 10), bg=PANEL, fg=TEXTO,
                                insertbackground=TEXTO, relief="flat")
        self.entrada.pack(side="left", fill="x", expand=True, padx=8)

        self.pie = tk.Frame(self, bg=FONDO)
        self.pie.pack(fill="x", pady=14)
        self._pie_actual: tuple[str, ...] = ()
        self.botones: dict[str, tk.Button] = {}
        for clave, texto, color in (
            ("principal", "Continuar", VERDE),
            ("repetir", "Repetir", AZUL),
            ("saltar", "Saltar", MORADO),
            ("cancelar", "Cancelar", ROJO),
        ):
            b = tk.Button(self.pie, text=texto, font=("Segoe UI", 10, "bold"), fg="white", bg=color,
                          activeforeground="white", relief="flat", bd=0, cursor="hand2",
                          padx=16, pady=8, command=lambda c=clave: self._pulsar(c))
            self.botones[clave] = b

    def _pie(self, *claves: str) -> None:
        # El reloj llama a esto 25 veces por segundo: si no ha cambiado, no tocar
        # nada, o la botonera parpadea.
        if claves == self._pie_actual:
            return
        self._pie_actual = claves
        for b in self.botones.values():
            b.pack_forget()
        for c in claves:
            self.botones[c].pack(side="left", padx=6)

    def _pintar(self, frac: float, color: str) -> None:
        self.barra.delete("all")
        w = self.barra.winfo_width() or 520
        self.barra.create_rectangle(0, 0, w * max(0.0, min(1.0, frac)), 18, fill=color, outline="")

    def _pulsar(self, clave: str) -> None:
        if clave == "cancelar":
            self.cancelar()
        elif clave == "principal":
            self._principal()
        elif clave == "repetir":
            self._repetir()
        elif clave == "saltar":
            self._saltar()

    # ------------------------------------------------------------- etapas
    def _mostrar_dispositivos(self) -> None:
        self.etapa = "dispositivo"
        self.resumen.pack_forget()
        self.fila_nombre.pack_forget()
        self.lista.pack(fill="both", expand=True)
        self.dispositivos = [d for d in listar()]
        self.lista.delete(0, "end")
        for d in self.dispositivos:
            self.lista.insert("end", "   " + d.etiqueta)
        if self.dispositivos:
            self.lista.selection_set(0)
        self.botones["principal"].configure(text="Continuar")
        self.botones["repetir"].configure(text="Refrescar lista")
        self._pie("principal", "repetir", "cancelar")

    def _principal(self) -> None:
        if self.etapa == "dispositivo":
            sel = self.lista.curselection()
            if not sel:
                messagebox.showinfo("Elige un control", "Selecciona tu control de la lista.", parent=self)
                return
            self.elegido = self.dispositivos[sel[0]]
            self._empezar_medicion()
        elif self.etapa == "resumen":
            self._guardar()

    def _empezar_medicion(self) -> None:
        self.lista.pack_forget()
        self.tareas = [("__reposo__", "")] + list(FASES_STICK) + [
            (b, NOMBRE_BOTON.get(b, b)) for b in BOTONES_CONOCIDOS
        ]
        self.i_tarea = 0
        self.saltados = set()
        self._datos = {}
        self._arrancar_hilo()
        self.etapa = "reposo"
        self.fin_etapa = time.monotonic() + SEG_REPOSO
        with self._lock:
            self._fase = "__reposo__"
        self.botones["repetir"].configure(text="Repetir")
        self._pie("cancelar")

    def _arrancar_hilo(self) -> None:
        d = self.elegido
        self._parar.clear()
        self._error = None

        def trabajo() -> None:
            lector = Lector(d.vid, d.pid)
            abierto = False
            for ruta in d.rutas:
                try:
                    lector.abrir_ruta(ruta)
                except OSError:
                    continue
                # Nos quedamos con la interfaz que realmente manda datos
                limite = time.monotonic() + 0.7
                while time.monotonic() < limite:
                    try:
                        if lector.crudo(50):
                            abierto = True
                            break
                    except OSError:
                        break
                if abierto:
                    break
                lector.cerrar()
            if not abierto and d.vid == 0x057E:
                despertar_nintendo()
                for ruta in d.rutas:
                    try:
                        lector.abrir_ruta(ruta)
                    except OSError:
                        continue
                    limite = time.monotonic() + 1.0
                    while time.monotonic() < limite:
                        try:
                            if lector.crudo(50):
                                abierto = True
                                break
                        except OSError:
                            break
                    if abierto:
                        break
                    lector.cerrar()
            if not abierto:
                with self._lock:
                    self._error = ("Ese control no manda datos por HID. Prueba a reconectarlo, "
                                   "o elige otro de la lista.")
                return
            try:
                while not self._parar.is_set():
                    datos = lector.crudo(50)
                    if not datos:
                        continue
                    with self._lock:
                        self._n += 1
                        f = self._fase
                        if f:
                            self._datos.setdefault(f, []).append(list(datos))
            except OSError:
                with self._lock:
                    self._error = "Se perdió la conexión con el control."
            finally:
                lector.cerrar()

        self._hilo = threading.Thread(target=trabajo, name="asistente", daemon=True)
        self._hilo.start()

    def _tarea(self) -> tuple[str, str]:
        return self.tareas[self.i_tarea]

    def _siguiente(self) -> None:
        self.i_tarea += 1
        self.reintentos = 0
        if self.i_tarea >= len(self.tareas):
            self._terminar()
            return
        self.etapa = "prep"
        self.fin_etapa = time.monotonic() + SEG_PREP
        with self._lock:
            self._fase = None

    def _repetir(self) -> None:
        if self.etapa in ("dispositivo", "dispositivo_error"):
            # Tras un error de lectura hay que soltar el control antes de volver
            self._parar.set()
            if self._hilo is not None:
                self._hilo.join(timeout=2)
            self._hilo = None
            with self._lock:
                self._error = None
                self._fase = None
                self._datos = {}
            self._mostrar_dispositivos()
            return
        if self.etapa in ("prep", "midiendo", "fallo"):
            clave, _ = self._tarea()
            with self._lock:
                self._datos.pop(clave, None)
                self._fase = None
            self.etapa = "prep"
            self.fin_etapa = time.monotonic() + SEG_PREP
        elif self.etapa == "resumen":
            self._rehacer_fallidos()

    def _saltar(self) -> None:
        if self.etapa in ("prep", "midiendo", "fallo"):
            clave, _ = self._tarea()
            with self._lock:
                self._datos.pop(clave, None)
                self._fase = None
            self.saltados.add(clave)
            self._siguiente()

    def _rehacer_fallidos(self) -> None:
        """Vuelve a medir solo lo que no se detectó."""
        fallidos = [c for c in self.no_detectados if c in NOMBRE_BOTON or c in dict(FASES_STICK)]
        if not fallidos:
            return
        self.tareas = [(c, NOMBRE_BOTON.get(c, dict(FASES_STICK).get(c, c))) for c in fallidos]
        self.i_tarea = -1
        self.resumen.pack_forget()
        self.fila_nombre.pack_forget()
        self._pie("cancelar")
        self._siguiente()

    def _terminar(self) -> None:
        self.etapa = "resumen"
        with self._lock:
            self._fase = None
            datos = {k: list(v) for k, v in self._datos.items()}
        reposo = datos.pop("__reposo__", [])
        try:
            perfil, avisos = medir.analizar(
                self.entrada.get().strip() or self.elegido.nombre,
                self.elegido.vid, self.elegido.pid, reposo, datos,
            )
        except ValueError as e:
            self.grande.configure(text="No se pudo medir", fg=ROJO)
            self.ayuda.configure(text=str(e))
            self._pie("repetir", "cancelar")
            return
        self.perfil = perfil
        self.no_detectados = self._fallidos(perfil, datos)

        self.resumen.pack(fill="both", expand=True)
        self.fila_nombre.pack(fill="x", pady=(8, 0))
        if not self.entrada.get().strip():
            self.entrada.insert(0, self.elegido.nombre)
        self.resumen.configure(state="normal")
        self.resumen.delete("1.0", "end")
        self.resumen.insert("end", self._texto_resumen(perfil, avisos))
        self.resumen.configure(state="disabled")
        self.botones["principal"].configure(text="Guardar perfil")
        self.botones["repetir"].configure(text="Repetir lo que falta")
        if self.no_detectados:
            self._pie("principal", "repetir", "cancelar")
        else:
            self._pie("principal", "cancelar")

    def _fallidos(self, perfil: Perfil, datos: dict) -> list[str]:
        falta = []
        for nombre in BOTONES_CONOCIDOS:
            if nombre in self.saltados or nombre not in datos:
                continue
            if nombre in perfil.botones or nombre in perfil.gatillos:
                continue
            if perfil.cruceta is not None and nombre in perfil.cruceta.valores:
                continue
            falta.append(nombre)
        for eje in ("LX", "LY", "RX", "RY"):
            if eje in perfil.ejes:
                continue
            if f"{eje}+" in datos and f"{eje}-" in datos:
                falta += [f for f in (f"{eje}+", f"{eje}-") if f in datos]
        return falta

    def _texto_resumen(self, perfil: Perfil, avisos: list[str]) -> str:
        lineas = [f"Control: {self.elegido.etiqueta}"]
        lineas.append(f"Formato de reporte: "
                      + (f"0x{perfil.report_id:02X}" if perfil.report_id is not None else "sin ID"))
        lineas.append("")
        detectados = sorted(perfil.botones)
        if perfil.cruceta is not None:
            detectados += sorted(perfil.cruceta.valores)
        lineas.append(f"Botones detectados ({len(detectados)}): " + ", ".join(detectados))
        if perfil.gatillos:
            lineas.append("Gatillos analógicos: " + ", ".join(sorted(perfil.gatillos)))
        if perfil.cruceta is not None:
            lineas.append(f"Cruceta: byte {perfil.cruceta.byte} (como número, no como bits)")
        lineas.append("Sticks: " + (", ".join(
            f"{k} = byte {v.byte} {v.tipo}{' invertido' if v.invertir else ''}"
            for k, v in sorted(perfil.ejes.items())) or "ninguno"))
        if self.saltados:
            lineas.append("")
            lineas.append("Saltados a propósito: " + ", ".join(sorted(self.saltados)))
        if avisos:
            lineas.append("")
            lineas += ["AVISO: " + a for a in avisos]
        return "\n".join(lineas)

    def _guardar(self) -> None:
        nombre = self.entrada.get().strip() or self.elegido.nombre
        perfil = Perfil(
            nombre=nombre,
            vid=self.perfil.vid,
            pid=self.perfil.pid,
            report_id=self.perfil.report_id,
            botones=self.perfil.botones,
            ejes=self.perfil.ejes,
            gatillos=self.perfil.gatillos,
            cruceta=self.perfil.cruceta,
            arranque_nintendo=self.perfil.arranque_nintendo,
        )
        try:
            perfiles.anadir(perfil)
        except OSError as e:
            messagebox.showerror("No se pudo guardar", str(e), parent=self)
            return
        self.al_guardar(perfil)
        self.cancelar()

    def cancelar(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=2)
        self.grab_release()
        self.destroy()

    # --------------------------------------------------------- comprobación
    def _pillado(self, clave: str) -> bool:
        """¿Se ve algo claro en esta fase? Comprobación rápida, justo tras medir."""
        with self._lock:
            reposo = list(self._datos.get("__reposo__", []))
            muestras = list(self._datos.get(clave, []))
        if not reposo or not muestras:
            return False
        rid = medir.detectar_report_id(reposo)
        if rid is not None:
            reposo = [d for d in reposo if d and d[0] == rid]
            muestras = [d for d in muestras if d and d[0] == rid]
        if not reposo or not muestras:
            return False
        nbytes = min(len(reposo[0]), len(muestras[0]))

        if clave in dict(FASES_STICK):
            # Un stick: basta con que algún campo centrado se haya ido a un tope
            for tipo, o in medir._candidatos_eje(nbytes):
                r = medir._media(reposo, tipo, o)
                if abs(r - 0.5) > medir.MAX_DESVIO_CENTRO:
                    continue
                if abs(medir._media(muestras, tipo, o) - r) > medir.MIN_SEPARACION / 2:
                    return True
            return False

        # Un botón: un bit que se enciende, o un byte que cambia de valor (cruceta
        # por número), o un campo analógico que se mueve (gatillo)
        permitidos = medir.bytes_constantes(reposo, nbytes)
        f_rep = medir._frecuencia_bits(reposo, nbytes)
        f_fase = medir._frecuencia_bits(muestras, nbytes)
        for k, fr in f_fase.items():
            if k[0] in permitidos and fr >= medir.MIN_PULSADO and f_rep.get(k, 0.0) <= medir.MAX_SUELTO:
                return True
        for i in permitidos:
            base = reposo[0][i]
            iguales = sum(1 for d in muestras if d[i] != base)
            if iguales / len(muestras) >= medir.MIN_PULSADO:
                return True
        return False

    # ------------------------------------------------------------- reloj
    def _tic(self) -> None:
        try:
            self._paso()
        finally:
            if self.winfo_exists():
                self.after(40, self._tic)

    def _paso(self) -> None:
        with self._lock:
            error, n = self._error, self._n
        if error:
            self.titulo.configure(text="")
            self.grande.configure(text="No se pudo leer el control", fg=ROJO)
            self.ayuda.configure(text=error)
            self._pintar(0, PANEL)
            self._pie("repetir", "cancelar")
            self.botones["repetir"].configure(text="Elegir otro control")
            self.etapa = "dispositivo_error"
            return

        if self.etapa == "dispositivo":
            self.titulo.configure(text="Paso 1 de 4")
            self.grande.configure(text="¿Cuál es tu control?", fg=TEXTO)
            self.ayuda.configure(text="Conéctalo por USB y elígelo de la lista. Si no aparece, "
                                     "pulsa «Refrescar lista».")
            self._pintar(0.05, AZUL)
            return
        if self.etapa == "dispositivo_error":
            return

        ahora = time.monotonic()

        if self.etapa == "reposo":
            queda = self.fin_etapa - ahora
            self.titulo.configure(text="Paso 2 de 4")
            self.grande.configure(text="NO toques nada", fg=AMARILLO)
            self.ayuda.configure(text="Deja el control quieto y apoyado: así aprendo cómo es su "
                                      "reposo y qué bytes son sensores.")
            self._pintar(1 - queda / SEG_REPOSO, AMARILLO)
            if queda <= 0:
                self._siguiente()
            return

        clave, etiqueta = self._tarea()
        es_stick = clave in dict(FASES_STICK)
        paso = "Paso 3 de 4" if es_stick else "Paso 4 de 4"
        hechos = self.i_tarea
        total = len(self.tareas) - (1 if self.tareas and self.tareas[0][0] == "__reposo__" else 0)
        if self.tareas and self.tareas[0][0] == "__reposo__":
            pass  # la medición de reposo no cuenta como tarea visible

        if self.etapa == "prep":
            self.titulo.configure(text=f"{paso}   ·   {hechos} de {total}")
            self.grande.configure(text=etiqueta, fg=SUAVE)
            self.ayuda.configure(text="prepárate..." if es_stick else
                                      "Si tu control no tiene este botón, pulsa «Saltar».")
            self._pintar(0, PANEL)
            self._pie("saltar", "cancelar")
            if ahora >= self.fin_etapa:
                self.etapa = "midiendo"
                self.fin_etapa = ahora + SEG_MANTEN
                with self._lock:
                    self._fase = clave
            return

        if self.etapa == "midiendo":
            self.titulo.configure(text=f"{paso}   ·   {hechos} de {total}")
            self.grande.configure(text=etiqueta, fg=VERDE)
            self.ayuda.configure(text="MANTENLO hasta que se llene la barra"
                                      if not es_stick else "MANTÉN el stick en el tope")
            self._pintar(1 - (self.fin_etapa - ahora) / SEG_MANTEN, VERDE)
            self._pie("saltar", "cancelar")
            if ahora >= self.fin_etapa:
                with self._lock:
                    self._fase = None
                if self._pillado(clave):
                    self._siguiente()
                else:
                    self.reintentos += 1
                    self.etapa = "fallo"
            return

        if self.etapa == "fallo":
            self.titulo.configure(text=f"{paso}   ·   {hechos} de {total}")
            self.grande.configure(text="No lo he pillado", fg=ROJO)
            self.ayuda.configure(
                text=f"«{etiqueta}»: mantenlo pulsado del todo mientras se llena la barra. "
                     "Si tu control no lo tiene, pulsa «Saltar»."
                if not es_stick else
                f"«{etiqueta}»: llévalo al tope y mantenlo ahí mientras se llena la barra.")
            self._pintar(1, ROJO)
            self._pie("repetir", "saltar", "cancelar")
            self.botones["repetir"].configure(text="Volver a intentarlo")
            if self.reintentos == 1:
                self._repetir()  # el primer fallo se reintenta solo
            return

        if self.etapa == "resumen":
            self.titulo.configure(text="Listo")
            if self.no_detectados:
                self.grande.configure(text="Medido, con algunos huecos", fg=AMARILLO)
                self.ayuda.configure(text="Puedes guardarlo así o repetir solo lo que falta.")
                self._pintar(1, AMARILLO)
            else:
                self.grande.configure(text="Control medido", fg=VERDE)
                self.ayuda.configure(text="Revisa el resumen, ponle nombre y guárdalo.")
                self._pintar(1, VERDE)
            return

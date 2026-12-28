"""Deduce el perfil de un control a partir de reportes grabados.

La idea: se graban los reportes mientras el usuario mantiene pulsado un botón
concreto (o mueve un stick a un extremo), y luego se busca qué bit o qué byte se
comporta justo como ese botón: encendido mientras se pulsa y apagado el resto
del tiempo, en reposo y mientras se pulsan los demás.

Separado de la ventana (asistente.py) para poder comprobarlo con grabaciones
guardadas, sin tocar un control.
"""
from __future__ import annotations

from perfiles import BOTONES_CONOCIDOS, DIRECCIONES, TIPOS_EJE, Cruceta, Eje, Perfil, _leer_crudo

# Fases de los sticks: nombre de fase -> (eje, signo)
FASES_EJE = {
    "LX+": ("LX", +1), "LX-": ("LX", -1), "LY+": ("LY", +1), "LY-": ("LY", -1),
    "RX+": ("RX", +1), "RX-": ("RX", -1), "RY+": ("RY", +1), "RY-": ("RY", -1),
}

# Umbrales de decisión
MIN_PULSADO = 0.40      # el bit debe estar encendido al menos este rato mientras se pulsa
MAX_SUELTO = 0.03       # ...y casi nunca el resto del tiempo
MAX_RUIDO = 5           # cambios de un bit en reposo por encima de esto = ruido (giroscopio)
MIN_SEPARACION = 0.40   # recorrido mínimo de un eje entre sus dos extremos
MAX_DESVIO_CENTRO = 0.20  # cuánto puede alejarse del centro un stick en reposo
MIN_GATILLO = 0.50      # recorrido mínimo de un gatillo analógico
EMPATE = 0.02           # diferencia de puntos por debajo de la cual dos opciones empatan


def _frecuencia_bits(muestras: list[list[int]], nbytes: int) -> dict[tuple[int, int], float]:
    """Para cada (byte, máscara): qué fracción de las muestras lo tiene encendido."""
    n = len(muestras) or 1
    cuenta: dict[tuple[int, int], int] = {}
    for d in muestras:
        for i in range(min(nbytes, len(d))):
            v = d[i]
            while v:
                m = v & -v
                cuenta[(i, m)] = cuenta.get((i, m), 0) + 1
                v ^= m
    return {k: c / n for k, c in cuenta.items()}


def bytes_constantes(reposo: list[list[int]], nbytes: int) -> set[int]:
    """Bytes que en reposo valen siempre exactamente lo mismo.

    Un byte de botones está quieto cuando no tocas nada; uno de stick, de
    giroscopio o de batería no. Es el filtro que evita confundir el temblor de
    un sensor con un botón.
    """
    if not reposo:
        return set()
    primero = reposo[0]
    return {
        i for i in range(nbytes)
        if all(len(d) > i and d[i] == primero[i] for d in reposo)
    }


def _ruido_bits(reposo: list[list[int]], nbytes: int) -> set[tuple[int, int]]:
    """Bits que cambian de valor muchas veces en reposo: datos, no botones."""
    if len(reposo) < 2:
        return set()
    cambios: dict[tuple[int, int], int] = {}
    previo = reposo[0]
    for d in reposo[1:]:
        for i in range(min(nbytes, len(d), len(previo))):
            dif = d[i] ^ previo[i]
            while dif:
                m = dif & -dif
                cambios[(i, m)] = cambios.get((i, m), 0) + 1
                dif ^= m
        previo = d
    return {k for k, c in cambios.items() if c > MAX_RUIDO}


def detectar_botones(
    reposo: list[list[int]],
    fases: dict[str, list[list[int]]],
    nbytes: int,
    permitidos: set[int] | None = None,
) -> tuple[dict[str, tuple[int, int]], list[str]]:
    """Qué (byte, máscara) corresponde a cada botón. Devuelve también los no detectados.

    `permitidos` limita la búsqueda a esos bytes (los que no son sticks ni sensores).
    """
    f_reposo = _frecuencia_bits(reposo, nbytes)
    ruido = _ruido_bits(reposo, nbytes)
    if permitidos is not None:
        ruido |= {k for k in list(f_reposo) if k[0] not in permitidos}
    f_fase = {b: _frecuencia_bits(m, nbytes) for b, m in fases.items() if b in BOTONES_CONOCIDOS and m}

    candidatos: dict[str, list[tuple[float, tuple[int, int]]]] = {}
    for boton, frecs in f_fase.items():
        opciones = []
        for clave, fr in frecs.items():
            if fr < MIN_PULSADO or clave in ruido:
                continue
            if permitidos is not None and clave[0] not in permitidos:
                continue
            if f_reposo.get(clave, 0.0) > MAX_SUELTO:
                continue
            otros = max((f_fase[o].get(clave, 0.0) for o in f_fase if o != boton), default=0.0)
            if otros > MAX_SUELTO:
                continue
            opciones.append((fr - otros, clave))
        opciones.sort(reverse=True)
        candidatos[boton] = opciones

    # Reparto: cada bit se asigna a un solo botón, el que mejor encaje
    botones: dict[str, tuple[int, int]] = {}
    tomados: set[tuple[int, int]] = set()
    pendientes = sorted(candidatos, key=lambda b: -(candidatos[b][0][0] if candidatos[b] else 0.0))
    for boton in pendientes:
        for _, clave in candidatos[boton]:
            if clave not in tomados:
                botones[boton] = clave
                tomados.add(clave)
                break
    sin_detectar = [b for b in f_fase if b not in botones]
    return botones, sin_detectar


def _candidatos_eje(nbytes: int) -> list[tuple[str, int]]:
    salida = []
    for tipo, (largo, _) in TIPOS_EJE.items():
        for o in range(nbytes - largo + 1):
            salida.append((tipo, o))
    return salida


def _media(muestras: list[list[int]], tipo: str, o: int) -> float:
    maximo = TIPOS_EJE[tipo][1]
    return sum(_leer_crudo(tipo, d, o) for d in muestras) / (len(muestras) * maximo)


def detectar_ejes(
    reposo: list[list[int]], fases: dict[str, list[list[int]]], nbytes: int
) -> tuple[dict[str, Eje], list[str], set[int]]:
    """Qué byte y qué codificación es cada stick.

    Devuelve (ejes, no detectados, bytes ocupados).

    Los cuatro ejes se reparten a la vez, no uno por uno: dos ejes vecinos de 8
    bits se pueden leer también como un falso campo de 16 bits que los mezcla, y
    si un eje se quedase con ese campo dejaría al de al lado sin byte. Probando
    todos los repartos posibles y quedándonos con el de mejor puntuación total,
    cada eje acaba en su sitio.
    """
    disponibles = {f: m for f, m in fases.items() if f in FASES_EJE and m}
    medibles = [n for n in ("LX", "LY", "RX", "RY")
                if disponibles.get(f"{n}+") and disponibles.get(f"{n}-")]
    opciones: dict[str, list[tuple[float, Eje]]] = {}

    for nombre in medibles:
        mas, menos = disponibles[f"{nombre}+"], disponibles[f"{nombre}-"]
        # Fases de los OTROS ejes: este campo no debería moverse ahí
        ajenas = [m for f, m in disponibles.items() if FASES_EJE[f][0] != nombre]
        mejor_por_byte: dict[int, tuple[float, Eje]] = {}
        for tipo, o in _candidatos_eje(nbytes):
            r = _media(reposo, tipo, o)
            if abs(r - 0.5) > MAX_DESVIO_CENTRO:
                continue
            p_, n_ = _media(mas, tipo, o), _media(menos, tipo, o)
            separacion = abs(p_ - n_)
            if separacion < MIN_SEPARACION:
                continue
            cruce = max((abs(_media(m, tipo, o) - r) for m in ajenas), default=0.0)
            # El extra por resolución solo desempata entre campos casi iguales
            puntos = separacion - 1.5 * abs(r - 0.5) - cruce + (0.01 if TIPOS_EJE[tipo][1] > 255 else 0.0)
            previo = mejor_por_byte.get(o)
            if previo is None or puntos > previo[0]:
                mejor_por_byte[o] = (puntos, Eje(tipo, o, invertir=p_ < n_))
        lista = sorted(mejor_por_byte.values(), key=lambda x: -x[0])[:6]
        opciones[nombre] = lista + [(-1.0, None)]  # None = dejar este eje sin asignar

    ejes: dict[str, Eje] = {}
    if medibles:
        mejor_reparto = None
        for combo in _repartos([opciones[n] for n in medibles]):
            usados = [e.byte for _, e in combo if e is not None]
            if len(usados) != len(set(usados)):
                continue  # dos ejes no pueden empezar en el mismo byte
            total = sum(pts for pts, _ in combo)
            if mejor_reparto is None or total > mejor_reparto[0]:
                mejor_reparto = (total, combo)
        if mejor_reparto is not None:
            for nombre, (_, eje) in zip(medibles, mejor_reparto[1]):
                if eje is not None:
                    ejes[nombre] = eje

    sin_detectar = [n for n in medibles if n not in ejes]
    usados = {b for e in ejes.values() for b in range(e.byte, e.fin)}
    return ejes, sin_detectar, usados


def _repartos(listas):
    """Todas las combinaciones posibles, una opción por eje."""
    if not listas:
        yield []
        return
    for resto in _repartos(listas[1:]):
        for opcion in listas[0]:
            yield [opcion] + resto


def detectar_gatillos(
    reposo: list[list[int]],
    fases: dict[str, list[list[int]]],
    nbytes: int,
    ocupados: set[int] | None = None,
) -> tuple[dict[str, Eje], set[int]]:
    """Gatillos analógicos: en reposo pegados a un extremo, al fondo en el otro."""
    ocupados = set(ocupados or ())
    gatillos: dict[str, Eje] = {}
    for nombre in ("ZL", "ZR"):
        muestras = fases.get(nombre)
        if not muestras:
            continue
        ajenas = [m for f, m in fases.items() if f != nombre and f in BOTONES_CONOCIDOS and m]
        lista = []
        for tipo, o in _candidatos_eje(nbytes):
            if o in ocupados:
                continue
            r = _media(reposo, tipo, o)
            if min(r, 1 - r) > 0.12:       # en reposo debe estar en un extremo
                continue
            p_ = _media(muestras, tipo, o)
            if abs(p_ - r) < MIN_GATILLO:
                continue
            cruce = max((abs(_media(m, tipo, o) - r) for m in ajenas), default=0.0)
            if cruce > 0.12:
                continue
            lista.append((abs(p_ - r) - cruce, Eje(tipo, o, invertir=p_ < r)))
        if not lista:
            continue
        lista.sort(key=lambda x: -x[0])
        tope = lista[0][0]
        empatados = [e for pts, e in lista if tope - pts <= EMPATE]
        # Un gatillo con 8 bits ya es suficiente: ante la duda, el campo más corto
        elegido = min(empatados, key=lambda e: (e.fin - e.byte, -e.maximo))
        gatillos[nombre] = elegido
        ocupados.add(elegido.byte)
    usados = {b for e in gatillos.values() for b in range(e.byte, e.fin)}
    return gatillos, usados


def detectar_cruceta(
    reposo: list[list[int]], fases: dict[str, list[list[int]]], nbytes: int
) -> Cruceta | None:
    """Cruceta codificada como número (0..7) en vez de un bit por dirección."""
    presentes = [d for d in DIRECCIONES if fases.get(d)]
    if len(presentes) < 4:
        return None

    def valor(d: list[int], i: int, nibble: str) -> int:
        v = d[i]
        return v & 0x0F if nibble == "bajo" else (v >> 4 if nibble == "alto" else v)

    def dominante(muestras: list[list[int]], i: int, nibble: str) -> tuple[int, float]:
        cuenta: dict[int, int] = {}
        for d in muestras:
            v = valor(d, i, nibble)
            cuenta[v] = cuenta.get(v, 0) + 1
        v, c = max(cuenta.items(), key=lambda kv: kv[1])
        return v, c / len(muestras)

    for i in range(nbytes):
        for nibble in ("bajo", "alto", "todo"):
            neutro, fr = dominante(reposo, i, nibble)
            if fr < 0.95:
                continue
            valores: dict[str, int] = {}
            for d in presentes:
                v, f = dominante(fases[d], i, nibble)
                if f < MIN_PULSADO or v == neutro:
                    break
                valores[d] = v
            else:
                if len(set(valores.values())) == 4:
                    return Cruceta(byte=i, nibble=nibble, valores=valores, neutro=neutro)
    return None


def detectar_report_id(reposo: list[list[int]]) -> int | None:
    """Si el primer byte es siempre el mismo, es el ID del reporte."""
    primeros = {d[0] for d in reposo if d}
    return primeros.pop() if len(primeros) == 1 else None


def analizar(
    nombre: str,
    vid: int,
    pid: int,
    reposo: list[list[int]],
    fases: dict[str, list[list[int]]],
) -> tuple[Perfil, list[str]]:
    """Construye el perfil a partir de las grabaciones. Devuelve (perfil, avisos)."""
    if not reposo:
        raise ValueError("falta la medición de reposo")

    report_id = detectar_report_id(reposo)
    if report_id is not None:
        reposo = [d for d in reposo if d and d[0] == report_id]
        fases = {f: [d for d in m if d and d[0] == report_id] for f, m in fases.items()}
        fases = {f: m for f, m in fases.items() if m}
    if not reposo:
        raise ValueError("no llegó ningún reporte utilizable")

    nbytes = min(len(d) for d in [reposo[0]] + [m[0] for m in fases.values() if m])

    # Orden importante: primero los campos analógicos, para poder descartar sus
    # bytes al buscar botones (si no, el byte alto de un stick desviado parece
    # un botón perfectamente pulsado).
    ejes, sin_eje, bytes_ejes = detectar_ejes(reposo, fases, nbytes)
    gatillos, bytes_gatillos = detectar_gatillos(reposo, fases, nbytes, bytes_ejes)

    permitidos = bytes_constantes(reposo, nbytes) - bytes_ejes - bytes_gatillos
    botones, sin_boton = detectar_botones(reposo, fases, nbytes, permitidos)

    cruceta = None
    if any(d in sin_boton for d in DIRECCIONES):
        cruceta = detectar_cruceta(reposo, fases, nbytes)
        if cruceta is not None:
            sin_boton = [b for b in sin_boton if b not in cruceta.valores]
            for d in cruceta.valores:
                botones.pop(d, None)

    # Un gatillo analógico no tiene por qué tener además un bit: no es un fallo
    sin_boton = [b for b in sin_boton if b not in gatillos]

    avisos = []
    if sin_boton:
        avisos.append("Botones no detectados: " + ", ".join(sorted(sin_boton)))
    if sin_eje:
        avisos.append("Ejes no detectados: " + ", ".join(sin_eje))
    if not ejes:
        avisos.append("No se detectó ningún stick; el control solo funcionará con botones.")

    perfil = Perfil(
        nombre=nombre,
        vid=vid,
        pid=pid,
        report_id=report_id,
        botones=botones,
        ejes=ejes,
        gatillos=gatillos,
        cruceta=cruceta,
        arranque_nintendo=(vid == 0x057E),
    )
    return perfil, avisos

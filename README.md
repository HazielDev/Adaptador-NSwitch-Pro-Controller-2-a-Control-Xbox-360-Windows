# Adaptador de control → Xbox

Ventana con un botón **ACTIVAR** que convierte un control conectado por USB en un
control de Xbox 360 virtual, para que cualquier juego de PC lo reconozca.

Trae medido el **Nintendo Switch 2 Pro Controller**, y cualquier otro control se
puede añadir con el asistente **Configurar control**, sin tocar código.

## Uso diario

1. Conecta el control por USB.
2. Doble clic en el acceso directo **Adaptador Pro Controller 2** del escritorio.
3. Comprueba que arriba está elegido tu control (los enchufados salen con **●**).
4. Pulsa **ACTIVAR**. Los círculos muestran los sticks y abajo aparecen los botones presionados.

No hace falta Python ni VS Code: el ejecutable (`dist\Adaptador Pro Controller 2.exe`) lleva todo dentro.
Puedes moverlo o copiarlo a otra carpeta; es un solo archivo.

## Configurar un control nuevo

Cada fabricante coloca los botones y los sticks en sitios distintos dentro del paquete
de datos que manda el control, así que un control desconocido no funciona hasta que se
mide. Eso es lo que hace el asistente:

1. Pulsa **Configurar control**.
2. Elige tu control de la lista (los que se anuncian como mando salen arriba, con 🎮).
3. **No toques nada** durante 6 segundos: así aprende cómo es el reposo del control y
   qué bytes son sensores (giroscopio, batería) que cambian solos.
4. Lleva cada stick a los cuatro topes, uno por uno, manteniéndolo mientras se llena la barra.
5. Mantén pulsado cada botón que te pida. Si tu control no tiene ese botón, pulsa **Saltar**.
   Si no lo detecta, lo pide otra vez.
6. Ponle nombre y **Guardar perfil**.

Los perfiles se guardan en `%APPDATA%\AdaptadorProController2\perfiles.json`, así que
sobreviven a cambiar el `.exe` de sitio o a recompilarlo. El perfil integrado no se puede
borrar; los tuyos sí, con el botón **Borrar**.

### Si algo no se detecta

- **Un botón que no se detecta nunca:** mantenlo pulsado del todo mientras se llena la barra
  verde. Un toque corto no se distingue del ruido de un sensor.
- **Gatillos analógicos (ZL/ZR):** se detectan solos y se pasan a Xbox con todo su recorrido.
  Si son digitales, se mandan como 0 % o 100 %.
- **Cruceta:** muchos controles no dan un bit por dirección, sino un número del 0 al 7.
  El asistente lo detecta y lo entiende igual, diagonales incluidas.
- **Un botón que comparte byte con un stick** no se puede detectar: el asistente descarta
  los bytes de los sticks para no confundir un stick desviado con un botón pulsado.

## Pasarlo a otra PC

Copia solo `dist\Adaptador Pro Controller 2.exe`. No hace falta Python ni el resto del proyecto.
En la otra PC:

1. Windows avisará que el programa no está firmado: "Más información" → "Ejecutar de todas formas".
2. Al pulsar **ACTIVAR**, si falta el driver ViGEmBus aparece un botón **Instalar driver**.
   Pulsarlo instala el driver (pide permisos de administrador); viene dentro del `.exe`, no descarga nada.
3. Volver a pulsar **ACTIVAR**.

Los perfiles que hayas creado **no** viajan dentro del `.exe`. Para llevarlos, copia también
`%APPDATA%\AdaptadorProController2\perfiles.json`.

Requiere Windows 10 u 11 de 64 bits.

## Mapeo

| Control | Xbox |
|---|---|
| B / A / Y / X | A / B / X / Y (por posición; la casilla cambia a "por letra") |
| L / R | LB / RB |
| ZL / ZR | LT / RT (analógicos si el control los tiene así) |
| − / + | Back / Start |
| Home | Guide |
| Clic de sticks | LS / RS |
| GL / GR (paletas traseras) | LS / RS |
| Cruceta | Cruceta |
| Captura, C | sin asignar |

Para cambiarlo, edita `MAPA_COMUN`, `MAPA_POSICION` y `MAPA_LETRA` en [traductor.py](traductor.py)
y vuelve a compilar con `compilar.bat`.

## Notas

- **Al pulsar ACTIVAR no toques los sticks:** en ese momento se toma su posición de reposo.
- **Steam abierto:** Steam también inicializa los controles de Nintendo y puede bloquear su
  interfaz USB de comandos. No es problema: el adaptador sigue leyendo los datos por HID.
- **Doble entrada:** si un juego ya soporta tu control directamente (o por Steam Input),
  verá dos controles. Desactiva Steam Input para ese juego, o usa
  [HidHide](https://github.com/nefarius/HidHide) para ocultar el control original.
- **Vibración:** no está implementada.
- **Windows Defender:** la primera vez puede avisar porque el `.exe` no está firmado digitalmente.
  Elige "Más información" → "Ejecutar de todas formas".

## Desarrollo

Requisitos: Windows 10/11, Python 3.10+ y el driver
[ViGEmBus](https://github.com/nefarius/ViGEmBus/releases) (ya instalado en esta PC).

| Acción | Comando |
|---|---|
| Ejecutar desde el código | `iniciar.bat` |
| Reconstruir el `.exe` | `compilar.bat` (cierra el adaptador antes) |
| Cambiar el icono | editar y ejecutar `hacer_icono.py` (necesita Pillow) |

### Archivos

- [main.py](main.py): ventana principal (Tkinter)
- [asistente.py](asistente.py): ventana que guía la medición de un control nuevo
- [medir.py](medir.py): deduce el perfil a partir de los reportes grabados
- [perfiles.py](perfiles.py): formato de los perfiles, perfiles integrados, guardar y cargar
- [control.py](control.py): lectura de un control por HID, interpretado con su perfil
- [traductor.py](traductor.py): mapeo y control virtual Xbox (vgamepad/ViGEmBus)
- [vigem_setup.py](vigem_setup.py): instalación del driver ViGEmBus
- [adaptador.spec](adaptador.spec): receta de PyInstaller para el ejecutable

### Cómo se mide un control

`medir.py` no adivina: compara. Graba cómo es el control en reposo y cómo es mientras
mantienes pulsado un botón concreto, y busca el bit que está encendido justo mientras ese
botón está pulsado y apagado en todo lo demás. Con los sticks hace lo mismo probando las
codificaciones habituales (8 bits, 12 bits empaquetados de dos formas, 16 bits) en cada
posición del reporte, y se queda con el reparto de los cuatro ejes que mejor encaja a la vez.

Los dos filtros que evitan los falsos positivos:

- Solo se buscan botones en **bytes que en reposo valen siempre lo mismo**. Un giroscopio
  tiembla aunque no toques nada, y sus bits pasarían por botones.
- Se descartan los **bytes que ya ocupan los sticks**. El byte alto de un stick desviado
  parece un botón perfectamente pulsado durante toda la medición.

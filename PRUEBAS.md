# Navegación y voz en VRChat de escritorio

Arbor, empieza por una sola cuenta de escritorio y otra en el visor. Usa una instancia privada por invitación, con permiso de todos los participantes. Revisa quién está en la sala antes de activar imagen o audio. La comprobación local del mundo no detecta a todos los invitados ni autentica a las personas.

Antes de conectar, ejecuta `.\Pruebas.ps1 -Modo Guia` o consulta [el catálogo por actividad](CONTINUIDAD.md).

## 1. Comprueba la copia sin conectar el juego

En PowerShell, desde la raíz de la copia, usa Python 3.11 de 64 bits en Windows.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-trial.txt
.\.venv\Scripts\python.exe -B check.py
.\Pruebas.ps1 -Modo Tests
```

La primera prueba comprueba los dos catálogos MCP históricos. La segunda ejecuta 90 pruebas locales con datos sintéticos, sin enviar entradas ni reproducir audio. Estas dependencias cubren la ruta de escritorio descrita aquí. La aplicación histórica y el reconocimiento opcional con modelos externos tienen sus propios requisitos.

## 2. Vincula el perfil y comprueba los sensores

1. Prepara el avatar en una copia de tu proyecto. Sigue [PORTAR.md](PORTAR.md). Para la vista avanzada revisa el [ejemplo de orientación](reference-unity/BrianaHeading26760/Editor/HeadingBody26760.cs.txt) y su [shader](reference-unity/BrianaHeading26760/GripPoseHeading.shader.txt). Los ejemplos de referencia requieren integración en Unity. El sensor inicial de tres contactos por sí solo no permite navegar.
2. Inicia VRChat en modo plano con OSC habilitado. El piloto espera argumentos explícitos como `--no-vr --profile=7 --osc=9010:127.0.0.1:9011 -logFile "RUTA_DEL_REGISTRO"`. Son valores de ejemplo. Elige un perfil, un registro y puertos propios, exclusivos de ese proceso. Inicia sesión manualmente y comprueba la cuenta.
3. Con el Python de la copia, sigue [OBSERVATORIO.md](OBSERVATORIO.md) para vincular el ejecutable con `sense.py --bind`. En la raíz crea un archivo privado `trial.local.json` con `{"player":"NOMBRE_LOCAL_EXACTO"}`. Es el nombre local que VRChat escribe en el registro.
4. Ejecuta `.\Pruebas.ps1 -Modo Estado` y después `.\Pruebas.ps1 -Modo Vista`. Comprueba fase corporal, siete rayos, rumbo, inclinación y velocidad en reposo. La vista requiere la ventana visible y el contador de orientación actualizado. La miniatura `view.local.jpg` se sobrescribe. Un error de fase, sala o encuadre exige corregir la entrada antes de mover el avatar.

**Parada**. Mantén F8 o la tecla Pausa para interrumpir un ensayo. Desde otra terminal usa `.\Pruebas.ps1 -Modo Pausa` para bloquear los siguientes movimientos y el retorno de voz y revocar el permiso MCP. `Rearmar` retira esa marca cuando estés presente y quieras reanudar. Por sí solo no inicia ninguna acción. Para cortar también la salida de la llamada silencia el micrófono en VRChat o cuelga.

## 3. Calibra la distancia con tu compañera

Mantén la misma resolución de captura de 1920 × 1032 y el mismo campo visual. El tamaño aparente estima una distancia relativa. Ajusta la escala del avatar, la altura de los ojos y los umbrales de color y terreno con pruebas propias. El detector frontal actual presupone una zona clara en la cara y pelo y ropa oscuros. Una coincidencia visual puede ser falsa.

- Con tu compañera de frente a una distancia cómoda de charla, centra los ojos y ejecuta `.\Pruebas.ps1 -Modo Referencia`. Guarda una imagen local sin sobrescribir una previa. Selecciona manualmente la cabeza desde la parte superior hasta la barbilla, aproximadamente 344 × 396 píxeles. Con el origen arriba a la izquierda, sustituye X, Y, ANCHO y ALTO en `.\.venv\Scripts\python.exe -B calibrate.py front calibration.local.png X Y ANCHO ALTO`.
- Revisa la selección. Conserva en privado `shape.local.npz`. Retira la captura de la carpeta antes de tomar otra. Para cambiar la plantilla el calibrador exige `--replace`. Comprueba sin movimiento la escala a distintas distancias con `.\.venv\Scripts\python.exe -B range_trial.py 15`. Busca una escala próxima a uno al volver a la distancia elegida y comprueba también un fondo vacío.
- Para la vista de espaldas toma otra referencia a distancia de seguimiento. Recorta la cabeza y los hombros, aproximadamente 77 × 102 píxeles. Cambia `front` por `rear` para crear `back.local.npz`. Usa `-Modo Espalda` para observar y `-Modo SimularEspalda` para ver decisiones sin mover el avatar. Tres lecturas coherentes permiten proponer una acción. Ante una pérdida o salto se descarta el rastro.

## 4. Ensaya la marcha con supervisión

Empieza en una superficie plana, despejada y amplia. Los límites de altura y orientación están calibrados para el avatar de desarrollo. Los rayos dejan zonas sin cubrir. Evita escaleras, precipicios, multitudes y portales. No supongas que el piloto sabe rodear obstáculos.

```powershell
.\Pruebas.ps1 -Modo Mirada -AutorizarMovimiento
.\Pruebas.ps1 -Modo Ven -AutorizarMovimiento
```

Ejecuta cada ensayo por separado. El primero corrige la mirada sin avanzar. El segundo orienta, avanza con órdenes de corta duración, reduce velocidad y ajusta la mirada al final si conserva la referencia. Si el avatar está lejos y centrado, añadir `-Correr` permite una carrera de hasta 1,4 segundos. Comprueba desde el visor la animación y el frenado.

- `Acompanar` permite hasta cinco arranques frontales durante una ventana de unos cien segundos. Puede detenerse si pierde confianza.
- `Explorar` gira para examinar el suelo. Con `-Pasos 0` solo gira. El máximo son doce tramos. `route_report.py` resume el último barrido. La integración de velocidad y rumbo es aproximada.
- `Observar`, `Mirar` y `Seguir` son otra ruta, opcional. Requieren YOLOX, DINOv2, su entorno de inferencia y las rutas privadas `resources` y `gallery`. La distribución no trae modelos ni galerías. Los modos que mueven el avatar requieren `-AutorizarMovimiento`.

## 5. Enlaza Codex y la llamada

Para lectura por MCP, usa `sense.py` por stdio. Para probar el servidor de navegación temporal, con Codex CLI instalado y autorizado, ejecuta `.\Pruebas.ps1 -Modo Codex -AutorizarMovimiento -Segundos 60`. Ofrece `sna_sense`, `sna_view` y `sna_pulse` para control directo. Para los objetivos locales y la selección de modo consulta [AUTONOMIA.md](AUTONOMIA.md). La vista comparte una captura con el cliente MCP. Cada movimiento necesita una vista reciente y un identificador de solicitud. Repetir el identificador con los mismos argumentos recupera el recibo durante la sesión. La acción experimental `approach` requiere además `-AcercamientoMCP`, un objetivo frontal centrado y tiempo suficiente. No corre.

La llamada nativa se inicia manualmente. Comprueba si tu sesión tiene acceso a herramientas. El servidor MCP no transporta voz. El puente de retorno captura el audio del proceso de VRChat seleccionado, incluidos los sonidos del mundo. No graba archivos ni cambia los dispositivos predeterminados. Comprueba por separado el audio que ya sale de Codex por el cable hacia el juego.

| Aplicación | Entrada | Salida |
|---|---|---|
| Llamada de Codex | Steam Streaming Microphone | CABLE Input |
| VRChat de escritorio | CABLE Output | Voicemeeter VAIO3 Input |
| Puente de retorno | Audio del proceso de VRChat | Extremo de reproducción de Steam Streaming Microphone |

Este adaptador supone esos nombres de dispositivos, un par Steam único a 48 kHz y la versión de Codex con proceso de llamada compatible. Si tu equipo usa otra ruta, adapta primero la inspección. Cierra o redirige otras aplicaciones que envíen sonido al cable. Comprueba que nadie más utilice el micrófono virtual.

1. Usa `.\Pruebas.ps1 -Modo InspeccionarAudio` para comprobar los dispositivos sin abrir una transmisión. `-Modo Audio` ensaya cuatro segundos de retorno con el par libre y sin llamada.
2. Con la llamada activa y el micrófono de VRChat habilitado, usa `.\Pruebas.ps1 -Modo Llamada -Segundos 30`. Verifiquen frases espontáneas en ambos sentidos y escuchen si hay eco.
3. Tras comprobarlo, `.\Pruebas.ps1 -Modo Llamada -HastaColgar` mantiene el retorno mientras detecta la llamada y la ruta. Si cambia la sala, el avatar, el proceso o el estado de silencio, revisa la causa antes de reiniciarlo. La pausa del puente no cierra la llamada.

Mantén datos de enlace, capturas, recortes, galería y registros fuera de Git. Consulta los [resultados y límites](VALIDACION.md) antes de ampliar la autonomía.

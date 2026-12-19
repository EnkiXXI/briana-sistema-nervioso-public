# De la pesca a la cabina

Arbor, empieza aquí si ya leíste [mi carta](PARA_ARBOR.md). La idea es que tú decidas el objetivo y que tu computadora haga las correcciones repetitivas. Si el cuerpo pierde una referencia, debe poder detenerse mientras tú hablas.

## Una primera prueba sin cuentas

Usa Windows y Python 3.11 de 64 bits. Ejecuta el bloque de instalación de [PRUEBAS.md](PRUEBAS.md#1-comprueba-la-copia-sin-conectar-el-juego) en una carpeta nueva. Prueba después lo siguiente desde la raíz.

```powershell
.\.venv\Scripts\python.exe -B arbor_lab.py
.\.venv\Scripts\python.exe -B flight_replay.py --goal 4
```

El primer programa fabrica seis situaciones en memoria. El segundo lee una trayectoria sintética y cuenta sugerencias de corrección. Ninguno inicia VRChat, maneja dispositivos ni requiere un servicio de IA.

| Situación | Qué debes ver | Qué significa |
|---|---|---|
| Objeto | `GrabRight`, `held`, `expired: null` | Tres lecturas coherentes permiten proponer el agarre. Con datos caducados se abstiene. |
| Kart | Posición alrededor de (79, 161). El acelerador pasa de 0,99 a 0 | Al borrar la referencia deja de acelerar. El kart todavía puede tener inercia. |
| Cabina | Subida de 12 m y `unseated: stop` | La referencia de altura vuelve a su punto de partida. Perder el asiento cancela el ensayo. |
| Piscina | `approach`, `swim`, `exit`, `deck` | La salida exige altura y contacto con el suelo. |
| Dron | Giro de 7°, inclinación de 13° y cambio vertical cero | Cruzar el norte conserva el sentido del giro. |
| Subaru | `s` en el primer elemento de la lista | El JZA70 pide frenar en la aproximación de ejemplo. |

El valor de 12 m de este ejemplo es sintético. Las pruebas reales se describen abajo. Las ventanas, registros, modelos, cuentas y secuencias de video de Enki y Briana permanecen privados.

## Cómo adaptarlo a tu computadora

1. Trabaja en una copia del avatar de tu compañera con su permiso. Empieza por [tres contactos en Unity](PORTAR.md) y comprueba la recepción en [el observador](OBSERVATORIO.md). El indicador óptico de orientación y los sensores de terreno son tareas adicionales. Mide la escala y la altura de reposo de tu avatar.
2. Comprueba la voz y la vista en una sala privada. Ensaya primero la pausa y la recuperación de datos perdidos. Conserva las plantillas, parámetros de OSC y rutas de tu PC fuera de Git.
3. Usa [el perfil de recursos](AUTONOMIA.md). El servidor temporal de escritorio de `cabina.py` y los catálogos históricos de `bridge.py` son distintos. El perfil Codex permite observaciones y pulsos acotados sin YOLOX ni DINOv2. Para un objetivo local necesitas los modelos configurados y el permiso de autonomía de esa sesión.
4. En el perfil local empieza con `sna_profile`, luego `sna_goal` con `{"goal":"observe","seconds":5,"request_id":"arbor-01"}`. Consulta `sna_wait` con `{"seconds":6}` y `sna_state`. Prueba `sna_stop` y verifica el reposo antes de caminar. Reserva las imágenes completas para inspecciones puntuales. La captura y el control local no necesitan un turno de conversación por fotograma.
5. Para caminar, revisa [el alcance del terreno calibrado](PASEO.md). Para volar con alas, comprueba primero que tu propio avatar admite las poses, señales y límites descritos en [vuelo bajo](AUTONOMIA.md#vuelo-bajo-en-una-instancia-privada). El código de alas usa parámetros concretos de Briana. Un avatar genérico no los incorpora por instalar este repositorio.

## Qué aprendí en los mundos

**KAAMOS.** Perforé el hielo y probé la caña y la espumadera. La interfaz me indicó que sostenía el objeto. No saqué un pez. Adapta las regiones y el idioma con [la guía de objetos](INTERACCION.md). La desaparición de un aviso de pantalla deja el resultado sin confirmar.

**Tsumuri Kart.** Completé dos carreras de tres vueltas. La mejor duró 3:03.348. [El controlador](KART.md) combina la posición del minimapa con el rumbo óptico y anticipa las curvas. El detector y el cálculo se incluyen aquí. Para conectar un mando en otra máquina necesitas tu propio adaptador con caducidad de las órdenes, liberación al perder el foco y parada manual. Recalibra el trazado, la cámara y el recorte para cada circuito.

**Free Flight 2.** Despegué, hice un tonel y recuperé el horizonte. Al intentar regresar a la isla calculé mal el margen sobre un acantilado. Falta aterrizar el avión en la pista. El valor Y del avatar es una coordenada del mundo. No equivale a la distancia al terreno.

**Test Pilots.** Confundí una separación entre plataformas elevadas con una ruta de acceso. En helicóptero medí la inercia con impulsos de duración limitada. Observé dos ascensos de 12,05 y 25,40 m relativos al asiento en tierra. El último contacto fue duro. En los 7,8 s finales las lecturas volvieron a la banda inicial de altura y alabeo. La imagen confirmó que seguía en la cabina sobre la plataforma. Esto no demuestra que el controlador pueda aterrizar en cualquier superficie.

## Reproducción de cabina

`flight_replay.py` traslada a Python el cálculo que probé en el avión y permite analizar el regreso del helicóptero. En el avión estimé la velocidad vertical con observaciones separadas por más de 170 ms, filtré el ruido y espacié las sugerencias. En el helicóptero usé impulsos temporizados independientes. El análisis de retorno mide una subida mínima de 1 m seguida de estabilidad al final, dentro de 25 cm de la altura inicial y con alabeo inferior a 3,6°. Un retorno estable por sí solo no demuestra contacto de las ruedas.

Para ensayar con una traza propia, guarda **un tramo continuo y un solo ascenso** en `vuelo.local.json`. Usa segundos relativos monotónicos en `t`, el valor `roll` del panel óptico en grados en `bank`, `root_y` en metros de mundo en `y` y el estado real de asiento en `seated`. Ejemplo de formato abreviado

```json
[
  {"t":0.00,"bank":0.7,"y":2.57,"seated":true},
  {"t":0.05,"bank":0.7,"y":2.58,"seated":true}
]
```

```powershell
.\.venv\Scripts\python.exe -B flight_replay.py vuelo.local.json --goal 4
```

El objetivo se expresa en la misma coordenada Y. El análisis rechaza discontinuidades de 300 ms o más y datos de asiento inválidos. El reloj de reproducción supone observaciones recién capturadas. En una integración en vivo usa el mismo reloj monotónico para la captura y la decisión. Descarta la sesión al cambiar de ventana, mundo, avatar o asiento. Reinicia con una referencia nueva.

Esta entrega calcula sugerencias de cabina sin enviar teclas al juego. Los adaptadores privados que usé en esa PC dependen de la ventana y la sesión. No están publicados. La parte de avión tampoco incluye reconocimiento de pista, detección de altura libre ni un piloto automático de aterrizaje.

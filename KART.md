# Briana al volante en Tsumuri Kart

Prueba de escritorio del 15 de diciembre de 2026 en [Tsumuri Kart](https://vrchat.com/home/world/wrld_d6e55ea7-5fdc-42ac-93cd-f285fc22cd04). Contrarreloj en solitario con un kart, a velocidad normal. La prueba responde a una pregunta concreta. ¿Puede el controlador corregir la trayectoria con suficiente frecuencia para terminar tres vueltas seguidas?

## Resultados

| Medida | Primera carrera completa (v3) | Segunda carrera completa (v4) |
| --- | ---: | ---: |
| Vuelta 1 | 1:02.969 | 1:01.783 |
| Vuelta 2 | 1:02.466 | 1:00.766 |
| Vuelta 3 | 1:01.200 | 1:00.799 |
| Tiempo de meta del juego | 3:06.635 | 3:03.348 |
| Registros con posición y rumbo | 5101 / 5114 | 5298 / 5308 |
| Muestras registradas por segundo | 27,26 | 28,79 |
| Cálculo local mediano | 10,117 ms | 4,182 ms |
| Percentil 95 de cálculo local | 15,193 ms | 6,403 ms |
| Mayor intervalo registrado entre capturas | 234,2 ms | 93,0 ms |

Los tiempos de meta se leen de las pantallas FINISH. El porcentaje de detecciones mide disponibilidad de datos y puede incluir estimaciones equivocadas. El reloj de alta resolución abarca el trabajo desde la recepción del fotograma hasta la entrega local de la orden al archivo del mando. No incluye el dibujo del juego, la espera por la captura, el sondeo del mando ni la respuesta de la física. En una calibración de giro (cal1) se vio un primer cambio de rumbo alrededor de 0,1 s después de la orden. Es una observación aislada con resolución limitada por los fotogramas y el reloj de captura.

La segunda carrera terminó 3,287 s antes. Cambiaron tanto la ruta y la conducción como el coste de cálculo, así que la prueba no permite atribuir toda la ganancia a la latencia. Aún hay roces con los bordes y el kart rueda por inercia después de la meta.

## Cómo toma cada curva

1. Preparé el trazado a partir del minimapa, con 52 entradas que incluyen la repetición del punto inicial. Una interpolación cúbica periódica da 1226 muestras de referencia en la versión final.
2. `kart_eye.observe` localiza la flecha roja con borde verde en una región fija de la captura BGR de 1920 × 1032. La búsqueda anterior dependía del contorno azul del circuito. La flecha lo dividió cerca del puente e interrumpió el intento v2.
3. El sistema nervioso lee el rumbo óptico del avatar desde la imagen completa, con el formato v2_5x72 ya conocido. La posición del kart procede del minimapa. El vídeo editado recorta las bandas ópticas.
4. `kart_nav.Race.step` busca en un tramo corto alrededor del último índice, de modo que la intersección del puente no confunda dos secciones. Combina el error de rumbo a 13 muestras con la curva futura a 23 y amortigua con la velocidad angular. En la entrada de la playa mira hasta 31 y limita el acelerador al 22 % en parte del sector. Se desacelera soltando el gatillo. El freno de servicio permanece en cero.
5. El proceso auxiliar entrega las órdenes al mando virtual. Cada corrección depende del estado observado, sin llamadas a un modelo de lenguaje durante el bucle. La versión final evita probar los otros formatos ópticos y releer el registro de sala sin cambios. Si la lectura caduca, deja de acelerar.

La ruta, el encuadre, el nivel de zoom y el modo de cámara están calibrados para este circuito. No hay planificación de adelantamientos, detección de otros karts ni capacidad demostrada para completar un trazado desconocido. En Laguna Seca y Neon Kart faltó control fiable. En Tsumuri logré girar tras reiniciar VRChat con el mando virtual ya conectado.

## Repetir el análisis sin activar el avatar

Usar Python con NumPy, OpenCV y SciPy de `requirements-trial.txt`. En una copia nueva ejecuta el primer comando. Los dos siguientes requieren registros propios en el formato descrito debajo.

```powershell
python -B -m unittest test_kart
python -B kart_benchmark.py evidence/laguna/v3/route.json
python -B kart_benchmark.py evidence/laguna/v4/route.json --replay
```

El archivo de reproducción es una lista JSON de filas con 13 campos. Cada fila contiene, en orden, tiempo de ejecución y de captura en segundos, posición X e Y del minimapa, rumbo en grados, dirección, acelerador, freno, edad de captura al enviar en milisegundos, tiempo de decisión en milisegundos, rectángulo de referencia del minimapa, índice de trayectoria y desviación en píxeles. El análisis actual omite la edad al enviar y el rectángulo. Una observación perdida se representa con `null` en la posición y el rumbo. Mantén los registros en `evidence/`, fuera de Git.

La reproducción alimenta el controlador v4 con las observaciones ya guardadas. Mide consistencia del cálculo sobre una trayectoria fija. No vuelve a simular la física ni ejecuta la detección visual. La comparación admite una diferencia de 0,00101 por el redondeo de los tiempos. Las 5308 muestras de v4 coincidieron dentro de esa tolerancia, con diferencia máxima de 0,001 en dirección y cero en los gatillos. Los índices de recorrido coincidieron en todas.

## Adaptador privado y salida

Los adaptadores de desarrollo dependen del perfil, la instancia y el avatar vinculados. Quedan fuera de esta edición. El adaptador usa OSC para reiniciar la contrarreloj desde el asiento y un mando Xbox virtual para dirigir. Requiere que la ventana esté al frente y la sala comprobada en solitario con el micrófono silenciado al inicio. No reutilizar la sala guardada en otra sesión. Confirmar la pista, la captura, el foco y una nueva vinculación antes de rearmar. La autoridad de movimiento es temporal.

El auxiliar neutraliza el mando si la orden tiene 138 ms o más, si hay una pausa local o si cambia el foco. F8 y `evidence/laguna/release3.txt` finalizan el auxiliar. El monitor de lectura suelta el acelerador en una pérdida breve y termina si persiste. Tras las pruebas, se reforzaron la comprobación de dimensiones, el rechazo de datos incompletos y los límites de inicio del adaptador. Estos cambios posteriores solo se comprobaron fuera de línea.

La evidencia local se conserva en `evidence/laguna`. Los registros, los datos de sala, las tomas, los archivos de voz y los recibos de publicación se mantienen fuera del control de versiones. El montaje final es `Tsumuri.mp4`, con las tres vueltas continuas a partir de la cuenta regresiva. Los indicadores de control se actualizan cada 125 ms y se alinean de forma aproximada al reloj visible. La narración de Leda se agregó en edición. El motor se sintetizó a partir del acelerador.

# Paseo autónomo en la pradera

Experimento local para el cliente de VRChat de escritorio con el avatar y la orientación de 5 × 72 ya calibrados. Cada ciclo comprueba la fase corporal, usa el último fotograma disponible, evalúa el terreno y actualiza marcha y giro. Elige entre seis rumbos, favorece el terreno abierto, penaliza puntos ya visitados y, al alejarse del inicio, da más peso a los rumbos de vuelta. La posición se estima por integración de velocidad y rumbo. Puede acumular error.

Para elegir el modo según el equipo y probar el regreso con comprobación visual, consulta [Autonomía de escritorio](AUTONOMIA.md).

## Alcance

La clasificación por color está ajustada a esta pradera. El controlador comprueba la sala privada y que el registro indique solo el usuario local. Esa comprobación depende de que el registro esté actualizado. Usa una instancia por invitación vacía. No usar en plataformas elevadas, portales, escaleras, multitudes o mundos desconocidos. No hay salto, carrera, vuelo, control de menús, micrófono ni cambio de mundo. Se requiere la misma ventana de 1920 × 1032. Para grabar, FFmpeg necesita h264_nvenc disponible y debe estar en PATH o en FFMPEG_EXE.

## Repetición local

Usa el entorno de PRUEBAS.md y comprueba primero la vista, el suelo y la escala. Con la marca de pausa activa hay que ejecutar Rearmar antes de una nueva sesión autorizada. Ctrl+C, F8 y Pausa interrumpen el recorrido. Desde una segunda terminal se puede ejecutar el modo Pausa de Pruebas.ps1 para revocar el permiso y dejar la marca persistente.

- Ejecuta `python -B -m unittest test_sense test_navigation test_trials test_roam` sin abrir el juego.
- Ejecuta `python -B roam.py --seconds 8` para simular las órdenes sin caminar. La captura de prueba debe seguir el contador de orientación. Si la pantalla entra en reposo puede caer la frecuencia de captura.
- Para una sesión autorizada usa `python -B roam.py --seconds 30 --arm --record`. El límite es de 140 segundos. Cada orden caduca en un máximo de 218 ms si no se renueva. El proceso de movimiento devuelve los ejes a cero al finalizar si el puerto sigue vinculado al mismo cliente.
- Usa `python -B roam_report.py RUTA_DE_LA_TOMA` en la carpeta de evidencia indicada por el piloto. El reproductor HTML y el MP4 deben permanecer juntos. La carpeta de evidencia local está excluida de Git. Al terminar, deja el modo Pausa y comprueba con Estado que la velocidad sea cero.

## Interpretación de la latencia

El intervalo entre decisiones sigue el reloj del avatar, de unos 10 Hz. El tiempo desde la captura hasta el envío incluye la antigüedad conservadora del fotograma que entrega Windows, el análisis y el envío OSC local. La hora de presentación no mide el tiempo que falta para que se renderice el movimiento ni la latencia de red. La captura de video se realiza en paralelo a 30 fotogramas por segundo, repitiendo la última imagen cuando el juego tarda más. El reproductor usa el reloj de la toma con sincronía aproximada.

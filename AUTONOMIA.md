# Autonomía de escritorio

Briana puede ejecutar un objetivo local acotado mientras Codex conversa o espera. El controlador no llama a un modelo de lenguaje. La conversación, las consultas a Codex y las imágenes solicitadas al servidor MCP sí pueden consumir tokens.

## Elegir el modo

```powershell
.\Pruebas.ps1 -Modo Perfil
.\Pruebas.ps1 -Modo Perfil -Perfil codex
.\Pruebas.ps1 -Modo Tests
```

- **auto** comprueba la memoria disponible y el rendimiento de YOLOX y DINOv2 en la GPU. Si la prueba falla, la sesión ofrece control por Codex.
- **local** exige que pase la prueba. Si no hay recursos suficientes, queda en espera.
- **codex** omite las redes de visión locales. Codex puede consultar la vista, leer el cuerpo y ordenar acciones cortas. Se necesita el puente de Windows con captura, OpenCV, OSC y las comprobaciones de movimiento. No se inicia una llamada a una API de pago.

El selector usa como límites iniciales 2 GiB libres de RAM, 3 GiB de VRAM libre en la primera GPU NVIDIA y 75 ms de latencia en el percentil 95 de una prueba sintética de detección y comparación. Son parámetros de esta implementación. El perfil se calcula una vez por sesión. Si durante la marcha el monitor pierde datos recientes o excede el presupuesto repetidamente, el avatar frena. La sesión automática pasa al control por Codex cuando detecta sobrecarga de visión. Para volver a evaluar el equipo inicia otra sesión. Una lectura inválida del terreno puede parar la misión en cualquier modo.

## Usar la instalación

Primero revisa [la configuración del cliente y del avatar](PRUEBAS.md). La ruta local de esta versión requiere el entorno de ONNX Runtime con CUDA, el modelo YOLOX en la carpeta de recursos y una galería DINOv2 calibrada. Las rutas de recursos y galería se leen de las claves privadas `resources` y `gallery` en `trial.local.json`. Los pesos y las referencias del avatar se mantienen fuera del repositorio.

Con la instancia privada verificada y la pausa retirada intencionalmente, estos ejemplos se ejecutan por separado.

```powershell
.\Pruebas.ps1 -Modo Mision -Objetivo observe -Segundos 10
.\Pruebas.ps1 -Modo Mision -Objetivo excursion -Segundos 48 -AutorizarMovimiento
.\Pruebas.ps1 -Modo Codex -Perfil auto -Autonomia -AutorizarMovimiento -Segundos 180
```

La primera orden observa sin activar el motor. La segunda ejecuta la ida y vuelta con un permiso que solo existe dentro de ese proceso. Si se elige el perfil Codex, una misión autónoma devuelve el modo elegido y queda detenida. La tercera abre una sesión temporal de Codex CLI con el servidor de control. Se usa el tiempo indicado como vigencia del permiso, incluyendo el inicio de Codex. No se modifica el registro global de herramientas.

Para interrumpir, usa F8 o la tecla Pausa. Para revocar el permiso y bloquear el siguiente movimiento, ejecuta `.\Pruebas.ps1 -Modo Pausa`. Cuando corresponda, `-Modo Rearmar` retira esa marca sin iniciar el motor.

## Objetivos y herramientas

| Objetivo | Ocupantes según el registro de la sala | Comportamiento |
|---|---|---|
| observe | Uno o dos | Observa la escena y evalúa la referencia local sin caminar. |
| explore | Solo el avatar local | Explora, elige rumbos y evita zonas ya recorridas. |
| excursion | Solo el avatar local | Conserva puntos de la ruta, vuelve por ellos, restaura el rumbo inicial y compara la vista con la de salida. Requiere al menos 36 segundos. |
| look | Dos | Orienta la cámara hacia una apariencia confirmada. |
| follow | Dos | Sigue la referencia aprobada con confirmaciones repetidas. Si se pierde o se detectan varias candidatas plausibles, interrumpe la marcha. |

Los objetivos duran de 3 a 120 segundos. La detección de ocupantes depende del registro del cliente. Un cambio de ocupación, sala, ventana, avatar o permiso interrumpe el ensayo. El parecido visual no autentica a nadie. No se registra audio ni se guardan videos o imágenes al ejecutar estos objetivos.

El servidor de esta sesión mantiene `sna_sense`, `sna_view` y `sna_pulse` para lectura y control directo. Para autonomía se usan las siguientes herramientas.

| Herramienta | Función |
|---|---|
| sna_profile | Selecciona o consulta el perfil de la sesión. |
| sna_goal | Inicia un objetivo con goal, seconds y request_id. Repetir exactamente el identificador y la solicitud evita duplicar el movimiento en la misma sesión. |
| sna_state | Devuelve un resumen, las últimas transiciones y el resultado. |
| sna_wait | Espera hasta 20 segundos al resultado. Evita consultas por fotograma. |
| sna_stop | Solicita cancelar el objetivo activo. Comprueba active y stationary_verified al terminar. |

Una respuesta de inicio solo confirma la recepción del objetivo. Para dar por finalizada una misión comprueba el estado, la causa de salida y la velocidad final. Los eventos y las referencias de la ruta son temporales. Cuando está activo el controlador, el motor impide que se intercalen órdenes manuales de marcha.

## Qué se comprobó en la pradera

- Con el servidor MCP de prueba, una exploración de 23 segundos produjo 230 decisiones y 30,9 m estimados. La mediana desde la imagen usada para navegar hasta el envío OSC fue 31,8 ms. El detector de figuras se ejecuta en paralelo y la mediana de antigüedad de sus resultados fue 94 ms. La frecuencia de decisión fue de unos 10 Hz.
- Una orden de cancelación durante la marcha devolvió el avatar al reposo. Una orden de ida y vuelta por MCP completó 18,46 m estimados con una separación final estimada de 0,52 m y una diferencia de rumbo de 0,53°. Se encontraron 353 coincidencias visuales consistentes.
- La misión autónoma independiente completó 24,42 m estimados en 34,59 segundos con 345 decisiones. La separación estimada fue de 0,55 m y la diferencia de rumbo de 0,37°. Se encontraron 347 coincidencias visuales. La velocidad final fue cero.
- Se probó el perfil Codex sin cargar redes y se verificó la recepción de una vista. En un entorno sin ONNX Runtime, auto pasó a Codex. Las pruebas de escritorio se ejecutaron con y sin el entorno de inferencia.

**Límites.** La distancia se integra a partir de velocidad y rumbo. Las coincidencias ORB aportan una comprobación visual, pero no miden coordenadas absolutas. La clasificación de terreno y las zonas de frenado están ajustadas a esta cámara y este paisaje. No se probó la evasión general en otros mundos. Para evaluar frente, espalda, perfil y pérdida de referencia se usaron composiciones de prueba en memoria con renders de la propia galería y un fondo previamente grabado. No miden la precisión con avatares nuevos ni sustituyen una prueba con otro jugador. El seguimiento nuevo continúa en fase experimental.


## Vuelo bajo en una instancia privada

El modo Vuelo usa el avatar de escritorio vinculado con OSCQuery, el panel de pose visible en la ventana y los sensores corporales y espaciales. Necesita una habitación privada sin otros jugadores, terreno plano, alas guardadas (modo 0), pose neutra y techo libre. La prueba se ejecuta por separado de las misiones de marcha. No cambia el avatar instalado, el audio ni los permisos de Codex.

```powershell
.\Pruebas.ps1 -Modo Rearmar
try {
    .\Pruebas.ps1 -Modo Vuelo -AutorizarMovimiento -Altura 1.35 -Segundos 7 -Planear
} finally {
    .\Pruebas.ps1 -Modo Pausa
}
```

- Sin `-Planear` mantiene altura en el sitio. `-Altura` admite 0,6 a 1,5 unidades Unity sobre la raíz inicial. `-Segundos` admite de 2 a 10 y mide la etapa de sustentación, incluyendo el planeo. El ascenso, la bajada y los cinco segundos de comprobación de apoyo llevan tiempo adicional. Los valores por defecto son 1,15 y 6.
- `-Planear` requiere altura de al menos 1 y duración de al menos 5. Autoriza un único avance de unos 1,2 segundos con la vista nivelada, velocidad regulada y señales de suelo y frente coherentes. La relación de 1,42 entre el cambio del rayo diagonal y la elevación se midió sobre terreno plano con este avatar. Se interrumpe el avance al perder el corredor despejado. Todavía no rodea obstáculos ni planifica rutas aéreas.
- `-GrabarVuelo` añade captura local sin sonido en `evidence/wings-<id>/Recorrido.mp4`. Requiere el equipo y la configuración de FFmpeg de [Paseo](PASEO.md). La traza privada `wings-<id>.local.json` registra mediciones y órdenes. El promedio de altura usa las muestras del tramo de sustentación. El recorrido se estima integrando la velocidad en torno al planeo. Se trata de una estimación sin coordenadas horizontales absolutas.

El controlador espera el eco corporal de la extensión y del aleteo y comprueba la preparación de las alas y del agarre al activar la pose 123. Cada impulso de Jump vence a los 120 ms. A partir de 400 ms comprueba la ganancia medida y actualiza el umbral para la siguiente corrección. Admite hasta 12 impulsos por ejecución y lleva un recuento local de hasta 40 por minuto entre ejecuciones de este modo. El cálculo ocurre en la PC sin consultas al modelo.

Para bajar se dejan vencer las órdenes. El plegado requiere altura y escala coherentes, velocidad casi nula y apoyo estable bajo el cuerpo y hacia delante durante cinco segundos. Grounded por sí solo puede seguir activo en pleno ascenso. F8, Pausa o la pérdida de la sesión interrumpen el control. Si se pierde la lectura o no se confirma el apoyo, la pose y las alas pueden quedar activas. Comprueba el aterrizaje antes de cambiar la pose.


## Recorrido aéreo grabado

`sky.py` enlaza el motor de avance y giro de `roam_motor.py` con el aleteo y la inclinación de `motor.py`. Se conserva el mando exclusivo de una sola sesión de escritorio en una instancia privada sin invitados. Requiere el mismo perfil, sensores y captura que el vuelo bajo, y FFmpeg con NVENC disponible en `FFMPEG_EXE` o en el PATH. La grabación es obligatoria en este modo.

Las dos pasadas en la pradera usaron estas configuraciones. Elige una por ejecución después de verificar la vista, despejar la zona y retirar la pausa. La segunda presupone un espacio abierto mucho mayor.

```powershell
python -B sky.py --arm --height 10.5 --seconds 122
python -B sky.py --arm --height 22 --seconds 134
```

La altura de consigna mide la subida deseada respecto a la raíz inicial. La altura libre se estima con el rayo inferior, restando su lectura en tierra. La consigna puede quedar por encima de lo alcanzado según la duración, el planeo y el presupuesto de impulsos. La distancia horizontal se estima integrando la velocidad sin la componente vertical. Los resultados de esta pradera dependen del avatar y de su escala.

Los virajes siguen curvas programadas. Las consignas superiores a 14 usan arcos más amplios y orientan la vista hacia arriba durante la subida. El control renueva avance y giro solo con una observación reciente. La falta de espacio al frente corta el avance y activa un giro. El rayo frontal es de corto alcance. Esta prueba no demuestra evasión general en un bosque cerrado, interiores, zonas con portales o mundos concurridos.

Al cesar el avance se permite el descenso natural hasta verificar cinco segundos de apoyo en el lugar de llegada. F8 o Pausa interrumpen el mando. Si se pierde la sesión, revisa la pose y el apoyo antes de reanudar. La carpeta privada `evidence/sky-<id>/` conserva `Recorrido.mp4` sin audio y `track.json` con las muestras del vuelo. El piloto no publica archivos.

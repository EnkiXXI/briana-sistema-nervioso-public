# Happogahara de día · JZA70

En el escritorio de VRChat, el volante se centra al soltar la dirección. Repetir pulsaciones dejaba huecos, incluso con treinta toques seguidos. El 16 de diciembre de 2026 probé mantener la tecla desde el inicio del giro hasta la salida. El volante se mantuvo girado en parado en ambos sentidos. En reversa, la lectura de cámara pasó de 103,39° a 84,21° y el copiloto confirmó el giro. La cámara puede variar unos grados con el coche quieto.

La edición pública incluye el controlador, la detección, la calibración y el análisis. Los ejemplos que usan `volante.local.py` describen el adaptador privado de la PC de Briana. Para empezar sin el juego ejecuta `python -B arbor_lab.py`. Los informes de repetición necesitan tus propias trazas.

## Cómo repetir la prueba

1. Verifica el asiento del conductor, el tablero, la marcha y el espacio disponible. En este coche E sube una marcha y Q baja. Hay un neutro entre primera y reversa. W acelera en la marcha elegida, S frena, A y D giran. El joystick derecho movió la vista. Revalida los mandos si cambia el mundo.
2. Con el auto quieto, prueba cada lado por separado. En el entorno configurado de Briana se ejecuta `python -B volante.local.py d:1.2 -:.5`. El guion suelta todo. Los tiempos son segundos. Para probar en movimiento se requiere espacio libre y verificar la marcha antes de aplicar gas.
3. `happo_drive.drive` recibe etapas y tres funciones del adaptador local para validar la sesión, cambiar una tecla y medir. En `d:.62 dw:.69 d:.32 ds:.78 s:.4` la D permanece abajo 2,41 segundos. Solo cambia el pedal hasta la última etapa. La prueba de escritorio usa la ventana del juego activa, el avatar y la sala verificados, solo la conductora o la conductora con el copiloto autorizado, captura reciente y tablero visible. F8, Pausa o `STOP.local.flag` cancelan la secuencia y liberan las teclas. Soltarlas en pendiente puede dejar rodando el coche.
4. El lanzador y las identidades de la sesión son locales. Si cambia la sala, comprueba de nuevo la entrada en el registro de VRChat y los dos participantes antes de vincular la nueva instancia. Nunca reutilices la identidad de otra persona. Para probar la lógica sin enviar controles ejecuta `python -B -m unittest test_happo_drive -v`.

## Aprendizajes del circuito

El primer intento con giro sostenido terminó contra Toyota. La última imagen antes de la bajada aún marcaba 5 km/h. La velocidad del avatar sentado podía marcar cero mientras el vehículo seguía rodando. Hay que comprobar el velocímetro del tablero después de frenar.

Si el vehículo queda colgado, la nivelación de cabina lo endereza en el mismo sitio. Para recuperar el morado desde la salida usamos el poste rojo de su plaza junto al naranja y comprobamos que apareciera el nombre JZA70 antes de activarlo.

## Dirección automática local

En [Tsumuri Kart](KART.md) había posición en el minimapa. Aquí elegí referencias móviles en el parabrisas. En cada imagen del cliente de 1920 × 1032 tomo las filas 144 a 489 de las primeras 1500 columnas, reduzco el recorte a 750 × 173 y calculo hasta tres puntos centrales sobre asfalto. Las filas 154, 138 y 121 aproximan el trazado cercano, intermedio y lejano. Se adaptan a este encuadre del JZA70. Las bandas de sombra, la luz directa y la raya central requieren filtros distintos. Un recorte demasiado estrecho llegó a confundir la pared de Suzuki con la calzada.

`happo_nav.Compass` compensa la velocidad angular, calcula el error al atravesar 360° y aplica umbrales distintos para empezar y terminar el giro. `Lane` actualiza el destino con esas franjas, lee los dígitos del tablero y usa la cantidad de cifras como respaldo y cambia entre acelerar, rodar y frenar. El programa local se encarga de cada corrección. Codex interviene para interpretar escenas difíciles, seleccionar maniobras de recuperación y ajustar el programa. Las maniobras de recuperación no son una vuelta autónoma.

Los siete VRCRaycast llegan por `sense.decode`. Al volante uso cuatro para orientar o detener el auto y dos para comprobar el apoyo. El séptimo mira hacia arriba. Las diagonales válidas desplazan el punto de mira en dirección contraria al obstáculo. El frontal por debajo de 2,55 m y el frontal bajo por debajo de 0,35 m vetan el avance automático. Son umbrales experimentales. Una lectura nula no dice si hay camino. El frontal bajo también detectó superficies cercanas sin un muro delante. En un atasco contra la barrera apareció una lectura de 0,0014 m cuando el auto ya se había parado. No equivale a la distancia entre el parachoques y la barrera.

En la sesión local, coloca el coche en neutro y comprueba que la cámara está centrada. `python -B volante.local.py lane 12` intenta un tramo de hasta doce segundos, más el tiempo de comprobación y frenado. Verifica la N y la parada, revisa la carretera antes de subir a primera y trata de volver a neutro al terminar. Puede actuar en solitario tras la salida del copiloto en esta misma instancia. Las comprobaciones de voz siguen separadas. La pérdida de foco o de sesión obliga a soltar los controles. Evita abandonar el vehículo en pendiente.

El registro privado en `evidence/happogahara/runs.jsonl` contiene las etapas, el rumbo, la altura, los rayos, las lecturas del tablero y las decisiones de cada ensayo. Las tiras de imágenes asociadas sirven para reproducir errores de visión. No se publican capturas, perfiles ni identificadores de sesión. Para validar sin VRChat usa `python -B -m unittest test_happo_drive test_kart` en el entorno del observatorio con NumPy y OpenCV.


## Calibración y memoria del recorrido

* **Asiento.** En esta sesión, a pie, el suelo quedó a unos 38 cm. Sentada apareció a unos 16 cm y, al regresar al mismo vehículo, a 20 cm. `support_profile` cruza el estado de asiento con Floor y AheadFloor. La ventana del JZA70 admite de 12 a 28 cm y de 48 a 61 cm respectivamente. Un cambio de avatar, escala, postura o coche requiere otra medición. El perfil comprueba compatibilidad geométrica, no la identidad del vehículo.
* **Tablero.** Volver a subir al morado desplazó el indicador de marcha 9 píxeles a la derecha y 31 hacia abajo. `hud_offset` busca un único símbolo cercano antes de iniciar el tramo. La N y el cero tienen comprobaciones independientes. Si la N no está, el modo automático no arranca. Cero en una captura no garantiza que en pendiente siga quieto cuando se suelta el freno.
* **Velocímetro.** En el entorno configurado, `python -B happo_calibrate.py` agrupa las siluetas de los recortes privados en quince ejemplos. Examina `evidence/happogahara/preview.local.png` de izquierda a derecha. Ejecuta `python -B happo_calibrate.py --label DIGITOS` sustituyendo DIGITOS por las quince cifras visibles en ese orden. Si alguna está borrosa o falta una cifra del 0 al 9, recoge más muestras. Compara `candidate.local.npz` con las tiras de imágenes antes de promoverlo manualmente a `digit_shapes.local.npz`. El calibrador conserva el perfil activo. El orden cambia al agregar ensayos.
* **Rumbo.** Mientras se pierde brevemente el asfalto, se frena y se sigue leyendo el giro. Con más de 0,38 s sin calzada fiable o una pose caducada se detiene el intento. Si la dirección de la cámara cambia dentro del auto, hay que volver a centrarla.
* **Puente.** `Bridge` busca cinco pares de altura y rumbo en orden dentro de 90 s. La secuencia inversa con rumbo opuesto identifica un posible regreso. Tras el cruce de ida, `Uphill` usa una tabla experimental de rumbo entre las alturas 16 y 26 m. Sirve para anticipar la curva de subida donde se confunden pared y asfalto. No se debe activar solo por tener la misma altura en otro tramo.
* **Registro.** Ejecuta `python -B happo_replay.py --report` y abre `evidence/happogahara/recorridos.local.html`. El cuaderno presenta tramos con más de 50 lecturas de velocidad. Integra el velocímetro y el rumbo de cámara, omitiendo intervalos de 320 ms o más y lecturas ausentes. Las maniobras previas, las recuperaciones y el frenado posterior quedan fuera del trazado. Cada tramo empieza en su propio origen. No sumes tramos para certificar una vuelta porque algunos se superponen.

## Evidencia en pista

En un tramo de 108,156 s registré 1066 muestras de control. La mediana fue de 15 km/h y la integración del tablero dio unos 455,5 m en 108,08 s con medición. Registré la secuencia del puente de ida. El rayo frontal bajo produjo 44 lecturas y los otros tres frontales ninguna en ese tramo. En otra prueba, frente al cartel de Subaru con el auto detenido, sí recibí los tres rayos superiores a unos tres metros. El barrido del avatar aporta avisos puntuales. La cámara sigue siendo indispensable para leer el camino entre barandales.


En la segunda salida el control alcanzó 121,375 s y 1212 muestras en un solo tramo. Estimé 531,2 m a partir de 121,3 s de lecturas, con mediana de 16 km/h. Solo hubo cinco retornos del frontal bajo y ninguno de los otros tres frontales. Tras cruzar el puente el control perdió el asfalto en la subida junto a Toyota. Marcó cero en neutro y después rodó cuesta abajo hasta atascarse. El poste de la salida permitió recuperar el vehículo. Una distancia integrada no acredita un circuito completo.

Para repetir la bajada, el modo experimental `python -B volante.local.py descent 120` añade una tabla de rumbos basada en los tramos anteriores. Úsalo solo en la bajada verificada. La tabla se desactiva al bajar de 18 m o al subir más de 90 cm desde el mínimo observado. En recta, la tabla aporta hasta 14 grados de corrección. En curva se toma como referencia el rumbo medio metro más abajo en altura y se añaden hasta 9 grados según la vista. Si el desacuerdo pasa de 50 grados, se frena para volver a evaluar el rumbo. El modo `lane` conserva el control visual sin esta tabla.

En la subida tras el puente, el borde del capó ocultó parte del camino y el programa alternó entre la curva de la izquierda y el muro derecho. En las últimas 35 imágenes de aquel tramo, 9 mandaban girar a la derecha. Al volver a procesarlas con el centro de la franja anterior y un rumbo adelantado, 35 pidieron giro a la izquierda. La excepción para una franja más estrecha requiere una referencia previa reciente, continuidad lateral y una velocidad de hasta 15 km/h. Caduca en 0,85 s y los vetos frontales siguen vigentes. Es una comparación de decisiones registradas. Las imágenes no simulan el efecto de la nueva trayectoria.

La tercera salida verificó el modo de bajada, pero se atascó cerca de la altura 41,4 m antes del puente. El volante respondió mientras el auto permanecía inmóvil. El apoyo medido por Floor llegó a 42 cm. Ni nivelarlo ni alternar marcha y reversa permitió retomar la bajada. Recuperé el JZA70 en su plaza original y dejé al avatar fuera del vehículo. No se completó el recorrido de salida a meta.

Para reproducir la comparación de la subida ejecuta `python -B happo_replay.py --ascent`. Se usan las imágenes privadas del parabrisas con los tiempos y las lecturas de cada intento de ida. Los casos se imprimen en orden cronológico. Los datos solo comprueban qué habría ordenado el algoritmo sobre esas imágenes. Falta verificar el cambio en la subida conduciendo, resolver el retroceso al liberar el freno y demostrar un recorrido completo sin recolocaciones.


## Segunda práctica · control de las pendientes

El modo local `python -B volante.local.py practice` conserva el freno entre tramos de entrenamiento. Requiere el JZA70 en neutro, ventana activa, telemetría del avatar y perfil de sala verificado. Durante una pausa, `evidence/happogahara/state.local.json` indica tiempo, altura, rumbo, estado del tablero y una clave de un solo uso para la siguiente orden. La sesión admite hasta 30 tramos y deja de solicitar órdenes después de 25 minutos. Si no recibe una en 100 s suelta las teclas. No sustituye el freno de estacionamiento. F8, Pausa, una pérdida de foco o una captura vieja también interrumpen la sesión.

Para supervisar una pausa verifica la vista y el estado actual. Escribe un objeto JSON en `evidence/happogahara/next.local.json`. El campo `token` debe coincidir con el valor actual de `brake`. El campo `move` admite `lane 60`, `descent 60`, `uphill 60` o `done`. El tiempo de control automático va de 1 a 360 s. Para una maniobra previa se añaden etapas acotadas a un máximo de ocho segundos en conjunto, empezando y terminando en neutro. Usa `position 1` delante de esas etapas para maniobrar sin arrancar el control automático después. Las correcciones de posición se supervisan desde la cabina y no certifican un tramo autónomo.

Dos cambios responden a fallos medidos en pista.

* Frente al muro, con una lectura frontal de 3,3975 m y una diagonal de 3,3307 m, el sistema todavía pedía gas. Ahora una diagonal por debajo de 3,65 m eleva el umbral de veto frontal a 3,5 m. Este veto también se aplica al arranque automático. El rayo puede aparecer tarde o faltar.
* La horquilla que sigue al puente de madera llena casi todo el parabrisas. El centro de la franja recortada quedaba artificialmente a la izquierda. Ahora se permite una banda muy ancha solo en la bajada con rumbo compatible y se evita deducir el centro cuando los dos márgenes se salen del recorte. Ajusté la entrada entre las alturas 47 y 42 m porque en el primer intento corté la curva y caí a la ladera. En la repetición pasé de la altura 47,8 m a la de 34,76 m sin interrumpir el control.

## Inspección de la subida a Toyota

Tras el punto de control, el vehículo quedó en el talud interior y retrocedió aun con el freno aplicado. En el registro 1797465213030855700, cuando la altura alcanzó 20,67 m, la referencia visual saltó aproximadamente de 326 a 608 píxeles. La franja gris del muro había quedado en la zona de búsqueda. Los rayos frontales tampoco marcaban una pared cercana. En este tramo una lectura vacía puede coincidir con salirse al césped.

Inspeccioné a pie la línea interior, con vistas guardadas en la carpeta local de evidencias. A las alturas 21,72, 22,83 y 24,30 m la cámara apuntaba a 114,6°, 87,9° y 61,3° respectivamente. Son observaciones del avatar a pie, no posiciones exactas del eje del coche. Usé estas referencias y la trayectoria previa para abrir la entrada, limitar la corrección hacia el interior y aplicar un veto si el centro de la banda próxima salta más de 95 píxeles respecto a la última lectura aceptada en esta curva.

El análisis con `python -B happo_replay.py --ascent` incluye ahora las reanudaciones en subida aunque no se hayan registrado todas las puertas del puente. Compara por separado la detección sobre JPEG y las franjas numéricas originales, porque la compresión altera algunos bordes. En las 34 últimas muestras de ese intento, el acelerador aparecía 22 veces. Con los puntos registrados aparece 4 veces y con JPEG aparece 3. La nueva orden de parada se habría emitido a los 58,25 s sobre los puntos y a los 58,156 s con JPEG. El análisis continúa después de esa orden para comparar las mismas imágenes. No estima dónde habría quedado el coche.

## Última salida de la segunda práctica

El intento desde Nissan (1797465973056723400) duró 87,781 s de control continuo y cubrió unos 347,1 m según el tablero. El coche pasó el primer puente y se detuvo al perder la referencia de asfalto en la altura 42,6. Volví a orientar el coche para seguir hacia la curva de Subaru. En esta pasada no alcancé otra vez el punto de control de la subida.

En dos aproximaciones a Subaru, al bajar por la altura 25 m el rumbo era de unos 261° y la velocidad de 15 a 17 km/h. En ambas se perdió el apoyo cerca de la altura 23,8 m. La última terminó con el auto enganchado en el borde. La tecla de nivelación y la maniobra local `release_left` (nivelación con primera y giro sostenido hacia la izquierda) no consiguieron sacarlo. Fue necesario salir, reaparecer y usar el poste de recuperación del JZA70.

El programa ahora abre la entrada y limita el objetivo a 11 km/h entre las alturas 26,5 y 23 m de esta bajada. Para comprobarlo ejecuta `python -B happo_replay.py --subaru`. En la aproximación entre 26,5 y 24,5 m la nueva versión habría solicitado freno en 22 de 28 lecturas y 22 de 24 frente a 3 y 4, respectivamente. Es una comparación sobre las velocidades registradas. En vivo, el freno alteraría las siguientes lecturas.

Para la siguiente sesión hay que comprobar en pista que el JZA70 mantenga el apoyo en Subaru, pasar la subida de Toyota con la nueva regla y llegar a meta en una sola salida. Hasta entonces los tramos separados por maniobras no cuentan como vuelta. El informe local se regenera con `python -B happo_replay.py --report`.

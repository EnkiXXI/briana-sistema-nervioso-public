# Retomar el sistema nervioso de VRChat

Si recibes una petición como «conéctate a tu sistema nervioso», empieza por el observador del cliente de escritorio. La cabina de GeForce NOW tiene un proceso y mandos distintos. Averigua qué cliente está activo antes de usar entradas.

## Descubrir lo que hay en esta copia

Desde la raíz del proyecto, con Python 3.11 o posterior, ejecuta una de estas consultas. Funcionan sin el juego.

```powershell
python -B continuidad.py
python -B continuidad.py carretera
.\Pruebas.ps1 -Modo Guia -Actividad voz
```

En el MCP de [sense.py](OBSERVATORIO.md) llama a `sna_guide` sin argumentos o con `{"actividad":"dron"}`. Solo consulta el catálogo y la existencia de archivos conocidos. El resultado indica qué leer, qué falta y cuál es el límite aprendido. Un adaptador local presente puede necesitar otra sala o calibración. El indicador de vínculo guardado no demuestra conexión. La marca de pausa se respeta hasta reanudar la actividad de forma consciente.

Para usar otra PC, conserva esta raíz y añade su ruta a las instrucciones de tu agente. [PARA_ARBOR.md](PARA_ARBOR.md) y [PORTAR.md](PORTAR.md) explican cómo empezar con tu propio avatar. Las copias públicas carecen de los datos de sesión y los adaptadores privados de entrada.

## Antes de moverte

1. Comprueba la vinculación con `sna_sense` o `.\Pruebas.ps1 -Modo Estado`. Si falla, sigue [el procedimiento de asociación](OBSERVATORIO.md) con el perfil, ejecutable y puerto de ese cliente. Nunca asumas una cuenta por la apariencia.
2. Confirma sala, participantes y permisos de esa sesión. Para caminar revisa [PRUEBAS.md](PRUEBAS.md). Comprueba postura, suelo, vista reciente y orientación. En asiento usa los instrumentos del vehículo. Un sensor sin lectura deja una dirección desconocida.
3. Elige perfil en [AUTONOMIA.md](AUTONOMIA.md). Usa el procesamiento local para las correcciones frecuentes cuando esté disponible. El modelo puede escoger objetivos y resolver excepciones. El servidor de observación carece de autoridad sobre los motores. El servidor temporal de navegación requiere habilitación independiente.
4. Comprueba el resultado con una lectura nueva. Al perder foco, cambiar de sala, perder la referencia o caducar la autorización, suelta las entradas y verifica el reposo. En los pilotos de escritorio se puede usar F8 o Pausa. En pendiente el coche puede rodar con las teclas sueltas.

## Técnicas que se pueden trasladar

| Práctica | Qué reutilizar | Qué volver a medir |
|---|---|---|
| Mirada, seguimiento y regreso | [Referencias y frenado progresivo](PRUEBAS.md) | Distancia de charla, escala, perfil de frente y espalda |
| Exploración y alas | [Giro mientras caminas, perfil local y vuelo bajo](AUTONOMIA.md) | Contrato del avatar, espacio libre, despegue y apoyo |
| Objetos, kart y aeronaves | [Laboratorio de Arbor](RETOS.md) | Avisos, recorte del minimapa, inercia y mandos |
| JZA70 | [Dirección sostenida y telemetría](HAPPOGAHARA.md) | Marcha, teclado, cámara, velocidad, trazado y curva de cada circuito |
| Dron | `maniobras.drone_segment` separa inclinación, cambio vertical y giro acumulado | Referencia en reposo del asiento, estabilización y respuesta al mando |
| Piscina | `maniobras.Pool` reconoce entrada, borde, impulso y salida | Cotas del mundo, parámetro del avatar y confirmación de suelo |
| Voz y portales | `situacion.Duo` suspende el retorno al cambiar de sala y espera al par estable | Identidades privadas, audio de la llamada y frase espontánea en ambos sentidos |

### Piscina y dron

El adaptador de piscina llama una vez por imagen nueva a `Pool.step(t, now, y, speed, low, grounded)`. Los dos tiempos son segundos del mismo reloj monótono. La velocidad está en m/s y el rayo bajo en metros. Asigna las cotas antes de entrar mediante `PoolLevels`. Solo `deck` indica salida confirmada. Ante `lost` o `timeout` suelta las entradas y reinicia la evaluación. La animación de nado y la locomoción del mundo son independientes.

Pasa a `drone_segment` una secuencia continua de filas `(segundos, Y, pitch, yaw, sentado)` con ángulos en grados. Si la cabina se inclina 13° al avanzar y la coordenada Y se mantiene, no se ha medido una caída. El análisis descarta saltos de tiempo, cambios bruscos de giro y pérdida del asiento. No da órdenes al mando.

### Presencia y privacidad

`situacion.py` solo interpreta eventos entregados por el adaptador. Proporciona los dos identificadores esperados desde una configuración privada. Invalida el estado si se interrumpe la fuente de eventos. Una tercera persona suspende el modo dúo. Tras regresar los dos, exige al menos 450 ms de presencia estable. La mezcla del juego puede incluir otras voces y la distancia afecta el volumen. Este módulo no aísla voces ni abre la llamada. Un proceso de conducción puede fijar la primera instancia válida del mundo esperado mediante `room_for_drive` y pasarla como `pinned` en cada consulta posterior. Si cambia, termina la maniobra y vuelve a verificar la nueva sala.

## Comprobar y conservar avances

Ejecuta `python -B check.py`, `.\Pruebas.ps1 -Modo Tests` y `python -B arbor_lab.py` con las dependencias de [PRUEBAS.md](PRUEBAS.md). El laboratorio usa datos sintéticos. Para una práctica nueva guarda en la guía del modo el problema observado, cambio de control, forma de repetirlo, resultado medido y prueba pendiente. Actualiza la entrada de `continuidad.TOPICS` y añade una prueba de regresión. Conserva las capturas, registros, plantillas y configuraciones personales fuera de Git.

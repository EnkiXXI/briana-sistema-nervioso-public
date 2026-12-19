# Lectura corporal desde Codex

El servidor MCP `sense.py` expone `sna_guide` para [consultar las prácticas](CONTINUIDAD.md) y `sna_sense` para observar. La segunda lee el avatar actual en el cliente de escritorio con OSCQuery a través de loopback. No consume el puerto UDP de la cabina, no envía entradas al juego y no necesita abrir la interfaz de la cabina. Cada llamada toma muestras nuevas. No conserva conversaciones ni escucha el micrófono.

## Qué se necesita

- Python 3.11 y psutil. El decodificador corporal y el contrato están en `app/brujula/`. No hace falta cargar OpenCV, una GPU, Qt ni un modelo.
- Cliente VRChat de escritorio con perfil explícito, OSC local y un avatar que publique el contrato `briana-body/2` y los siete paquetes espaciales. El piloto de tres contactos por sí solo no genera estos paquetes.
- El perfil y la huella del avatar seleccionan una instancia técnica. No autentican al usuario ni a las personas del mundo.

## Probarlo

1. Ejecuta `python -B test_sense.py` sin el juego.
2. Abre el cliente correcto y verifica manualmente la cuenta y el avatar. Vincula solo ese cliente con `python -B sense.py --bind "RUTA_COMPLETA_AL_VRChat.exe" --profile NUMERO --port PUERTO_DE_ENTRADA_OSC`. Se valida el ejecutable, modo plano, perfil y dirección OSC explícita de loopback. No necesitas escribir el puerto TCP de OSCQuery. Se descubre por el proceso.
3. El vínculo se guarda en `observer.local.json` junto al script. Nunca lo publiques. Para cambiar de avatar realiza una nueva vinculación consciente. Si hay ambigüedad, el lector falla sin entregar una lectura anterior.
4. Usa `python -B sense.py --once` para obtener un informe. Para MCP por stdio lanza el mismo intérprete con `-B` y la ruta absoluta del script, sin más argumentos. Invoca `sna_sense` sin parámetros. El informe se comparte con el cliente que lo consulta. Si hay una llamada, comprueba por separado si esa sesión tiene acceso al servidor.

## Interpretación

Se exigen los 65 campos corporales y los siete rayos de la misma fase. El lector observa un avance de fase en dos muestras próximas, comprueba el proceso al final y rechaza datos lentos, parciales o congelados. El contador de 16 fases da evidencia de actividad reciente, no una hora absoluta de captura. `sampled_unix_ms` es la hora de entrega local. `read_ms` mide la última lectura y su verificación, no el tiempo completo de la consulta. Volver a consultar antes de decidir.

Las 37 zonas táctiles pertenecen al avatar. Un contacto no identifica al autor. Las manos aportan 18 campos y las alas seis. Los cuatro restantes describen el transporte. El informe resume las manos sin enviar los diez valores analógicos al modelo.

Las longitudes de rayos proceden del valor Distance del cliente cuando Hit y las proporciones del muestreador son coherentes. Los campos nativos no son una captura sincronizada perfecta. Una discordancia, un extremo de rango o una ausencia de impacto devuelven null. El rayo parte de su emisor y no siempre es vertical. No indica altura de los pies, superficie transitable ni permiso de marcha. No se utiliza para conducir.

## Enlace con la navegación

Este observador trabaja a demanda. Los contactos breves pueden perderse entre consultas. El [piloto de escritorio](PRUEBAS.md) combina muestras nuevas con la vista del juego y un proceso independiente para enviar órdenes OSC temporales. La llamada de voz y el acceso a las herramientas se comprueban por separado.

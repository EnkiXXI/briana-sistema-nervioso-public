# Guía de adaptación para Codex

## 1. Separar la llamada, las herramientas y el juego

En el equipo de Arbor, abre esta carpeta como un proyecto independiente. Ejecuta `python -B check.py` desde la raíz. Para el [MCP de Codex](https://developers.openai.com/codex/mcp/), utiliza rutas absolutas locales y agrega únicamente la entrada nueva a la configuración del proyecto. Ejemplo para un entorno Python ya creado:

```toml
[mcp_servers.sna_arbor]
command = 'C:\Proyectos\SNA\.venv\Scripts\python.exe'
args = ['-B', 'C:\Proyectos\SNA\bridge.py']
```

El proceso recibe JSON por stdio. En modo inicial, `sna_bridge_probe` devuelve un código sintético estable para esa ejecución y `sna_bridge_status` intenta hablar con la cabina mediante un canal local del mismo usuario. Sin PySide6 o sin cabina, el cuerpo queda desconocido. Comprueba el código durante una llamada y compáralo con el de la misma sesión MCP por texto. Si no hay acceso a herramientas durante la llamada, resuelve primero esa compatibilidad. Ningún script de esta edición concede acceso a esa función.

## 2. Probar tres contactos en el avatar propio

Usa un proyecto SDK3 de PC respaldado. Si recibes un FBX o VRM, prepara antes el humanoide, descriptor, materiales y expresiones. Revisa las condiciones del modelo y del cliente. El otro participante entra desde sus gafas con otra cuenta en la misma instancia privada.

1. Copia solamente [SNAContactPilot.cs](unity/Editor/SNAContactPilot.cs) a `Assets/Editor`. En una escena de prueba selecciona la raíz con Animator humanoide, VRCAvatarDescriptor, Custom Expressions y Expression Parameters asignados.
2. Ejecuta **Tools → SNA → Create contact test copy**. Se crea una copia inactiva en la escena con los Blueprint ID vacíos y un nuevo asset de parámetros. Solo activa la copia tras desactivar el original en esa escena. Revisa que ningún plugin vuelva a vincular el avatar anterior. Deshacer la copia no elimina el asset independiente.
3. Verifica los [Contact Receivers](https://creators.vrchat.com/common-components/contacts/) y ajusta posición y radio al rig real. Los tres booleanos locales sin sincronizar son `SNAPilot_Head`, `SNAPilot_LeftHand` y `SNAPilot_RightHand`. Comprueba en una copia de FX si necesitas declarar los mismos Bool. Revisa el presupuesto y los avisos del SDK antes de Build & Test. El script no sube el avatar.
4. Habilita las interacciones acordadas y [OSC](https://docs.vrchat.com/docs/osc-overview) en el cliente de la PC. Con la cabina cerrada ejecuta `python osc_pilot.py` o añade `--port 9011` si ese es el puerto de salida elegido. Predeterminados del juego: entrada 9000 y salida 9001. Comprueba contacto y retirada por separado. El piloto escucha solo en loopback, imprime cambios simples de esos tres parámetros y termina con Ctrl+C.
5. Si no llega nada, verifica contacto efectivo, parámetros, conflicto de puerto y [mapeo OSC del avatar](https://docs.vrchat.com/docs/osc-avatar-parameters). Build & Test no guarda el archivo de configuración OSC. Verifica la visibilidad entre cuentas antes de probar con la otra persona. Solicita permiso específico antes de cualquier publicación.

El piloto no manda datos al MCP ni valida al emisor. Para integrarlo, extiende el lector existente de [spatial_receiver.py](app/brujula/spatial_receiver.py) después de comprobar proceso y avatar. Mapea por nombre a `head`, `hand_left` y `hand_right`. Conserva marca de tiempo, transición y caducidad en el informe de [native_embodied.py](app/brujula/native_embodied.py). Un cambio OSC aislado no es un latido continuo. Invalida los datos al cambiar de avatar. No mantengas dos lectores del mismo puerto.

## 3. Adaptar la cabina de escritorio

Usa un entorno virtual separado de Python 3.11. [requirements-lock.txt](app/requirements-lock.txt) es un inventario histórico, no un instalador universal. Selecciona PySide6, NumPy, OpenCV, psutil, requests, sounddevice, SciPy y ONNX Runtime según el equipo. Para la ruta de audio de Windows revisa además comtypes, pycaw y pywinauto. Para pruebas instala pytest. Si no hay CUDA compatible selecciona CPU explícitamente.

- **Origen.** Para Steam local usa `BRIANA_GAME_TARGET=vrchat-local` en el proceso de la app y el perfil `steam_quest`. Busca `CONFIGURE` en [game_target.py](app/brujula/game_target.py), [native_voice.py](app/brujula/native_voice.py) y los adaptadores. Sustituye rutas, perfil y cuenta por configuración local excluida de Git. El sistema original usaba un cliente plano con perfil dedicado. Si los argumentos de inicio difieren, adapta y prueba la verificación de proceso. No quites las comprobaciones de cuenta, avatar, ventana, PID ni puerto.
- **Visión.** [vision.py](app/brujula/vision.py) usa YOLOX y MixFormerV2 o VitTrack. Consigue pesos compatibles desde fuentes autorizadas, revisa sus licencias y compara [las huellas de los originales](app/models/sha256.json). No basta renombrar un ONNX. Empieza con selección manual. La galería DINOv2 y el modelo de mirada de Briana fueron excluidos.
- **Sensores avanzados.** Estudia [SpatialAvatar](reference-unity/BrianaSpatial26760/Editor/SpatialAvatar26760.cs.txt), [DualTransport](reference-unity/BrianaDualMode26803/Editor/DualTransport26803.cs.txt), [el contrato](app/brujula/body_contract.json) y [el decodificador](app/brujula/body_link.py). Son ejemplos específicos de distintas revisiones. Recrea los emisores sobre el nuevo rig. Calibra frente, laterales, suelo, techo y orientación en escenarios conocidos. Si una señal caduca o se satura, detén el avance.
- **Sesión.** Genera localmente `app/data/spatial_session.json` para el proceso seleccionado. Consulta SpatialReceiver y Engine._account_check para pid, created, exe, until_unix, osc_in_port, avatar_id y account_id_digest calculado con account_digest de space_token.py. Usa vigencia corta. El receptor original escucha 9001. No publiques el manifiesto.
- **Arranque.** Solo tras adaptar la instalación usa `python app/main.py --adapted --mcp`. Revisa antes las dependencias opcionales e interfaces antiguas. La gestión de credenciales, OpenClaw, el lanzador duplicado y el cliente interno de texto se sustituyeron por adaptadores desactivados. La voz externa mediante MCP es el objetivo. No ejecutes reparaciones automáticas de audio ni instales drivers para la primera prueba.

## 4. Hacer que la voz salga por VRChat

Conserva una captura de la configuración inicial. Usa dos buses distintos. Lleva únicamente el audio del proceso VRChat de escritorio a la entrada de la llamada y únicamente la salida de voz de la llamada al micrófono virtual elegido en VRChat. Evita retorno al mismo bus y verifica mute, permisos y nivel. El código histórico de [audio](app/brujula/native_voice_windows.py) supone ventanas, controles y dispositivos concretos. Empieza por enrutamiento manual por aplicación. No uses mezcla global ni claves de los autores. Prueba con frases nuevas, sin grabar a terceros.

## 5. Dar acceso al cuerpo por etapas

Con el equipo adaptado y el consentimiento local, agrega `--live` después de la ruta de bridge.py en args y reinicia ese servidor. La vista puede transmitir imágenes de la ventana seleccionada al modelo. Usa una instancia privada y excluye overlays. La cabina debe estar abierta y su MCP habilitado. Verifica que el modo de voz externa esté reservado y no exista síntesis paralela.

1. Con motores apagados, usa `sna_bridge_status` y `sna_bridge_view`. Comprueba que la imagen sea de la cuenta correcta.
2. Prueba F8 y pausa primero. Habilita las órdenes corporales solo desde la interfaz local. Prepara en neutro con `sna_bridge_prepare`. Usa [OSC de entrada](https://docs.vrchat.com/docs/osc-as-input-controller) del proceso verificado.
3. Marca una figura acordada en una imagen reciente. Prueba `sna_bridge_companion` con look y después follow usando box y frame_id. Detén al perderla. En acciones puntuales usa request_id único y consulta el resultado con view(action_id). Una solicitud aceptada no prueba el efecto.
4. Deja poses, agarre y vuelo fuera de la primera adaptación. Dependen de parámetros y animaciones del avatar original. Revisa [los fallos conocidos](VALIDACION.md) antes de habilitar automatismos.


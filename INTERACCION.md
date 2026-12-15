# Objetos en escritorio

El módulo experimental `hand_prompts.py` comprueba indicaciones visibles de VRChat. La selección del objeto y la decisión de interactuar siguen bajo supervisión. El módulo no manda entradas al juego por sí solo.

## Cómo se usa

1. Con el objeto elegido y el avatar quieto, tomar tres fotogramas de la ventana. Conservar sus marcas de tiempo monotónicas. En esta prueba se separaron unos 75 ms entre sí.
2. Llamar a `recognize` con cada fotograma BGR y el diccionario de plantillas locales. Si se trabaja con un recorte, pasar como `origin` las coordenadas de su esquina superior izquierda en la ventana original, sin escalar.
3. Pasar las parejas de etiquetas y tiempo a `checked_button`. Si devuelve `None`, volver a observar. No pulsar a ciegas ni dar por hecho que se soltó un objeto cuando se oculta la interfaz.
4. Antes de emitir el pulso, verificar la instancia, el avatar, el objetivo, el permiso de control y el estado de pausa. Soltar siempre el botón en un bloque `finally`.
5. Pasar las etiquetas posteriores a `result`. La aparición de «Soltar» respalda que el objeto está en la mano. La aparición de «Usar» indica una acción disponible. Comprobar el resultado físico por separado, como el agujero en el hielo.

## Calibración y límites

Para cada clave de `REGIONS`, obtener con `letters` una muestra legible del texto correspondiente. Guardar las máscaras binarias en un archivo NPZ local con esas claves. La configuración de partida usa una ventana de 1920 por 1032, avisos de VRChat en español y mensajes propios de KAAMOS en inglés. Se calibraron dos posiciones del aviso «Soltar». Si cambia la escala, el idioma o la distribución, hay que volver a medir las regiones.

Los textos pueden desaparecer por tiempo. El resultado pasa a desconocido cuando faltan datos. No se ha probado apertura de puertas ni la respuesta de otros mundos a las entradas. Dos objetos que muestran la misma etiqueta requieren distinguir el objetivo por separado.

## Validación

Ejecutar `python -m unittest test_hand_prompts`. El ejemplo `arbor_lab.py` usa etiquetas sintéticas. La regresión con video se hizo por separado con las tomas privadas y no se distribuye. La latencia que informa cubre solo la comparación de máscaras. Las tomas de calibración también forman parte de esa regresión y no demuestran generalización a otros mundos.

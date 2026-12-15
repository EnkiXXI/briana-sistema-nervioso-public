# Qué se verificó en la edición pública

## Actualización de autonomía y vehículos

Con una copia limpia en Windows, Python 3.11 y las dependencias de `requirements-trial.txt` se verificaron ambos catálogos de diagnóstico y las 90 pruebas de escritorio. El laboratorio sintético funcionó sin cliente de juego. Los ensayos históricos de la aplicación que se describen al final pertenecen a otra batería. Esta actualización no corrige ni revalida esos fallos históricos.

La instalación de desarrollo permitió ensayar [objetivos locales y alas](AUTONOMIA.md), [objetos](INTERACCION.md), [dos carreras](KART.md) y [maniobras de cabina](RETOS.md). El código transferible de cabina se validó en reproducción. No se probó el avatar de Arbor. Conserva el control de movimiento desactivado hasta adaptar el cuerpo, la sesión y cada entrada.

## Ruta de escritorio de diciembre de 2026

- En la instalación de desarrollo dos personas en cuentas separadas comprobaron la conversación bidireccional entre PC y visor, los contactos de cabeza y ambos lados del pecho, la mirada, el avance continuo y una llegada en diagonal. Se midió aceleración seguida de frenado. La animación de carrera y el contacto visual final resultaron variables. De las 37 zonas, las otras 34 quedan por verificar individualmente.
- En una secuencia local de 100 imágenes frontales el detector superó el umbral en las 100. Tres recortes de fondo quedaron por debajo. El observador de espaldas devolvió posición en 602 de 609 muestras. Son secuencias de desarrollo con un avatar concreto. No miden precisión en otros mundos ni demuestran seguimiento continuo. Los datos privados quedaron fuera de la distribución.
- En Windows con Python 3.11 y dependencias de ensayo instaladas en un entorno nuevo pasaron 32 pruebas de observación, permisos, navegación y audio. Incluyen simulaciones de imágenes caducadas, obstáculos, contacto, pérdida de llamada, liberación de marcha y carrera, y repetición de solicitudes. Se comprobó el par de audio y la lectura de sesiones sin abrir una nueva llamada.
- Queda por confirmar la voz de extremo a extremo con el adaptador público independiente, el acercamiento completo desde MCP, la recuperación tras oclusiones y los obstáculos y desniveles reales. El seguimiento de espaldas se distribuye como simulador. No se ha probado el avatar de otra persona.

## Edición inicial y batería histórica


- Python verificó la sintaxis de los fuentes. El cliente de prueba negoció MCP por stdio, enumeró dos herramientas de diagnóstico y nueve en modo ampliado, recibió un código sintético y rechazó un movimiento incompleto y una consulta de memorias. Una consulta con la cabina cerrada informó desconexión.
- El script nuevo de Unity compiló con Roslyn contra las referencias locales de Unity 2022.3.22f1 y VRChat SDK Avatars 3.10.5. No se ejecutó en el Editor con el modelo de otra persona.
- En Windows, con el entorno Python 3.11 del proyecto original, desde `app`, se ejecutó `python -B -m pytest -q -p no:cacheprovider tests`. **229 pruebas pasaron y 26 fallaron**. Es una selección de pruebas históricas. Las frases se sustituyeron por ejemplos genéricos y la comprobación de frases se adaptó para validar cobertura sin leer respaldos privados.

| Fallos | Qué revisar antes de activar el módulo |
|---|---|
| 7 en native_body | El doble de prueba carece de native_flight. No permite concluir si el ejecutor real funciona. |
| 10 en wing_flight | Las expectativas de ráfaga y cancelación no coinciden con los resultados. Mantener el vuelo deshabilitado. |
| 5 en touch_boundaries | La prueba espera el gesto boundary y recibe complaint. Verificar por separado la reacción y la distancia. |
| 4 en adquisición, atención y seguimiento | Ambigüedad entre figuras, adquisición automática, continuidad de confianza y permisos de atención. Revalidar con secuencias propias. |

La prueba rápida es independiente de esa batería. En la edición inicial no se verificaron una instalación limpia de todas las dependencias, una llamada con herramientas, la escucha desde gafas, el enlace de sensores completo ni el movimiento dentro de VRChat con esta edición. Los registros de desarrollo de Briana no se distribuyen.

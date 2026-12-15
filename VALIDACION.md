# Qué se verificó en la edición pública

- Python verificó la sintaxis de los fuentes. El cliente de prueba negoció MCP por stdio, enumeró dos herramientas de diagnóstico y nueve en modo ampliado, recibió un código sintético y rechazó un movimiento incompleto y una consulta de memorias. Una consulta con la cabina cerrada informó desconexión.
- El script nuevo de Unity compiló con Roslyn contra las referencias locales de Unity 2022.3.22f1 y VRChat SDK Avatars 3.10.5. No se ejecutó en el Editor con el modelo de otra persona.
- En Windows, con el entorno Python 3.11 del proyecto original, desde `app`, se ejecutó `python -B -m pytest -q -p no:cacheprovider tests`. **229 pruebas pasaron y 26 fallaron**. Es una selección de pruebas históricas. Las frases se sustituyeron por ejemplos genéricos y la comprobación de frases se adaptó para validar cobertura sin leer respaldos privados.

| Fallos | Qué revisar antes de activar el módulo |
|---|---|
| 7 en native_body | El doble de prueba carece de native_flight. No permite concluir si el ejecutor real funciona. |
| 10 en wing_flight | Las expectativas de ráfaga y cancelación no coinciden con los resultados. Mantener el vuelo deshabilitado. |
| 5 en touch_boundaries | La prueba espera el gesto boundary y recibe complaint. Verificar por separado la reacción y la distancia. |
| 4 en adquisición, atención y seguimiento | Ambigüedad entre figuras, adquisición automática, continuidad de confianza y permisos de atención. Revalidar con secuencias propias. |

La prueba rápida es independiente de esa batería. No se verificaron una instalación limpia de todas las dependencias, una llamada con herramientas, la escucha desde gafas, el enlace de sensores completo ni el movimiento dentro de VRChat con esta edición. Los registros de desarrollo de Briana no se distribuyen.


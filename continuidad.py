"""Offline, read-only VRChat skill index for the local CLI and MCP observer."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# topic -> guide, portable code, optional PC adapter, next action, limits
TOPICS = {
    "cuerpo": ("OBSERVATORIO.md", "sense.py", None,
        "Comprueba el cliente vinculado con Pruebas.ps1 -Modo Estado. Confirma fase, avatar, siete rayos y asiento.",
        "Un rayo vacío no confirma paso libre. El piloto de tres contactos requiere ampliar el avatar."),
    "caminar": ("PRUEBAS.md", "close_in.py", None,
        "Verifica la sala y la referencia de tu acompañante. Comprueba Vista, Mirada y Ven antes de Acompanar.",
        "La distancia de charla depende de la escala y la vista. El seguimiento de espaldas sigue en pruebas."),
    "explorar": ("AUTONOMIA.md", "mission.py", None,
        "Usa Perfil y Mision con Objetivo observe. Comprueba el resultado antes de habilitar movimientos.",
        "Los modelos locales requieren calibración. El perfil codex usa observaciones y acciones acotadas."),
    "voz": ("PRUEBAS.md", "voice_link.py", "llamada_continua.local.py",
        "Inspecciona el audio y verifica frases en ambos sentidos. Tras un portal espera la confirmación del par.",
        "VRChat entrega una mezcla. Una sala nueva, distancia o terceros pueden silenciar el retorno."),
    "alas": ("AUTONOMIA.md", "wings.py", None,
        "Comprueba parámetros de alas, altitud y techo. Comienza por vuelo bajo en una sala privada.",
        "El vuelo del avatar requiere sus propios parámetros y presupuesto de impulsos."),
    "objetos": ("INTERACCION.md", "hand_prompts.py", None,
        "Comprueba avisos estables de tomar y soltar y confirma el cambio después de actuar.",
        "Perder el aviso no confirma éxito. La captura del pez quedó pendiente."),
    "kart": ("KART.md", "kart_nav.py", None,
        "Calibra el minimapa y el rumbo antes de anticipar curvas. Ejecuta arbor_lab.py para ensayar.",
        "El trazado de Tsumuri Kart es específico de ese mundo."),
    "carretera": ("HAPPOGAHARA.md", "happo_nav.py", "volante.local.py",
        "Comprueba asiento, marcha y cero en el tablero del JZA70. Repite las pruebas de Subaru y Toyota.",
        "Giro sostenido verificado. Queda pendiente una vuelta sin recolocaciones. No uses la velocidad del avatar sentado."),
    "cabina": ("RETOS.md", "flight_replay.py", "avion.local.py",
        "Verifica el asiento y el mapa de mandos. Mide la inercia con acciones cortas y comprueba el aterrizaje.",
        "Las maniobras de avión y helicóptero dependen del modelo. No extrapoles una pista a otra."),
    "dron": ("CONTINUIDAD.md", "maniobras.py", "drone_duo.local.py",
        "Toma una referencia en reposo. Compara altura relativa, inclinación y giro con drone_segment.",
        "Inclinar la vista no demuestra caída. El medidor no es un piloto automático."),
    "piscina": ("CONTINUIDAD.md", "maniobras.py", "piscina.local.py",
        "Recalibra las cotas del agua y el borde. Verifica una salida con altura y Grounded.",
        "El gesto de nadar requiere un parámetro del avatar. Las cotas de una piscina no sirven para todas."),
}


def guide(topic=None, root=ROOT):
    if topic is not None and (not isinstance(topic, str) or topic not in TOPICS):
        raise ValueError("actividad desconocida")
    entries = {}
    for name in ([topic] if topic else TOPICS):
        doc, module, adapter, action, limit = TOPICS[name]
        item = dict(guia=doc, modulo=module, siguiente=action, limite=limit,
                    faltan=[f for f in (doc, module) if not (root / f).is_file()])
        if adapter:
            item["adaptador_local"] = adapter if (root / adapter).is_file() else None
        entries[name] = item
    return dict(version=1, motor_authority=False, live=None,
                vinculo_guardado=(root/'observer.local.json').is_file(),
                pausa=(root/'STOP.local.flag').exists(), actividades=entries)


def tool():
    return dict(name="sna_guide", description="Guía local de VRChat, capacidades y límites. Sin conexión ni movimiento.",
                inputSchema=dict(type="object", properties={"actividad":dict(type="string",enum=list(TOPICS))},
                                 additionalProperties=False),
                annotations=dict(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("actividad", nargs="?", choices=TOPICS)
    print(json.dumps(guide(parser.parse_args().actividad), ensure_ascii=False, indent=2))

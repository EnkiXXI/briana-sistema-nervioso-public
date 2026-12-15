"""Standalone report of a local sweep. Contains no screenshot or world identifier."""

from pathlib import Path
import json, math

root = Path(__file__).resolve().parent


def report(data):
    views = data["scans"][0]
    steps = data["steps"]
    actions = data["actions"]

    def polar(yaw, r):
        a = math.radians(yaw)
        return 245 + r * math.sin(a), 245 - r * math.cos(a)

    lines = []
    for yaw in (0, 90, 180, 270):
        x, y = polar(yaw, 220)
        lines.append(f'<text x="{x}" y="{y + 5}" text-anchor="middle" fill="#acc3cc">{yaw}°</text>')
    for v in views:
        yaw = v["yaw"]
        x, y = polar(yaw, 196)
        c = "#ff9980" if v["blocked"] else "#6edcc5"
        lines.append(
            f'<g><title>{yaw:.1f}° · similitud {v["score"]:.2f}</title><line stroke="#335161" x1="245" y1="245" x2="{x}" y2="{y}"/><circle cx="{x}" cy="{y}" r="8" fill="{c}"/></g>'
        )
    r = 196 / max(2.0, data["travel_estimate_m"])
    start = "245,245"
    path = [start]
    for step in steps:
        x, z = step["offset"]
        path.append(f"{245 + x * r:.2f},{245 - z * r:.2f}")
    lines.append(f'<polyline points="{" ".join(path)}" stroke="#f6d076" stroke-width="4" fill="none"/>')
    for pos in path:
        x, y = pos.split(",")
        lines.append(f'<circle cx="{x}" cy="{y}" r="5" fill="#f6d076"/>')
    rows = "".join(
        f"<tr><td>{k}</td><td>{v['yaw']:.1f}°</td><td>{v['travel']:.2f} m</td><td>{v['rays']['AheadFloor']:.2f} m</td></tr>"
        for k, v in enumerate(steps, 1)
    )
    return f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Briana · Prueba de navegación</title><style>
body{{background:#0a1822;color:#e1f1f7;margin:5vw auto;padding:0 4vw;max-width:980px;font:17px/1.5 Segoe UI, sans-serif}}h1{{font-size:clamp(30px,4vw,52px);margin:5px 0 18px;line-height:1.15}} header,em{{color:#6edcc5;font-style:normal}}header{{letter-spacing:.16em;font-size:14px}}main{{display:grid;grid-template-columns:1fr 1fr;gap:3vw;align-items:center}}svg{{width:100%;display:block}}table{{width:100%;text-align:right;border-collapse:collapse;font-variant-numeric:tabular-nums}}td,th{{padding:9px 3px;border-bottom:1px solid #25404d}}th{{color:#a1bac5;font-weight:400}}b{{color:#f6d076}}p{{color:#b1c6d0}}@media(max-width:700px){{main{{display:block}}}}</style>
<header>BRIANA · VRCHAT · ENSAYO LOCAL</header><h1>Un giro completo y {len(steps)} avances</h1>
<main><div><svg viewBox="0 0 490 490" aria-label="Orientaciones observadas y recorrido relativo estimado">
<circle cx="245" cy="245" r="196" fill="#102732" stroke="#385465"/><circle cx="245" cy="245" r="98" stroke="#385465" fill="none"/>{"".join(lines)}</svg>
<p><em>● Orientación evaluada</em>　<span style="color:#ff9980">● Descartada</span>　<b>● Recorrido</b></p></div>
<div><h2>{data["travel_estimate_m"]:.2f} m estimados</h2>
<p>Observé {len(views)} direcciones desde un mismo punto. Descarté {sum(bool(v["blocked"]) for v in views)} por la evaluación del terreno. El rumbo se mide en el sistema del avatar.</p>
<table><thead><tr><th>Tramo</th><th>Rumbo</th><th>Avance</th><th>Rayo diagonal</th></tr></thead><tbody>{rows}</tbody></table>
<p>Velocidad final inferior a 0,05 m/s en {sum(a["speed_after"] < 0.05 for a in actions)} de {len(actions)} maniobras.</p></div></main>
<p>El recorrido se estima integrando la velocidad de VRChat y el rumbo del avatar. Los puntos del círculo representan direcciones de muestreo, sin medir el límite del espacio libre. El rayo diagonal mide la distancia al suelo desde su emisor.</p></html>"""


if __name__ == "__main__":
    data = json.loads((root / "route.local.json").read_text())
    (root / "Recorrido.local.html").write_text(report(data), encoding="utf8")

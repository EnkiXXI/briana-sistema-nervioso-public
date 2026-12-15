"""Offline local replay with approximate dead reckoning. No third-party libraries or requests."""

from pathlib import Path
import json, sys

PAGE = """<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Briana · Paseo entre pinos</title>
<style>
*{box-sizing:border-box}body{background:#101716;color:#f3ecdf;margin:0;font:16px system-ui,sans-serif}
main{max-width:1600px;margin:auto;padding:3vw}header,footer,.row{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
h1{font:normal clamp(32px,4vw,60px) Georgia,serif;letter-spacing:-.035em;margin:.18em 0 .52em}
small,.tag{font-size:12px;color:#aac2b9;letter-spacing:.12em;text-transform:uppercase}
.tag{border:1px solid #637b70;padding:9px 16px;border-radius:24px;color:#afe6cd}
article{display:grid;grid-template-columns:2.45fr 1fr;gap:1.4vw;align-items:stretch}
video,aside{border-radius:14px;overflow:hidden;background:#192523;width:100%;display:block}
video{aspect-ratio:16/9;align-self:center;background:#000}
aside{display:flex;flex-direction:column;justify-content:space-between;padding:20px}
canvas{width:100%;display:block}#map{flex:1;min-height:150px;height:calc(27vw - 100px);max-height:440px}
#chart{height:90px;cursor:crosshair}section{margin:26px 0 12px}
b{font-weight:500;font-variant-numeric:tabular-nums}#state{color:#ffc682}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:2vw;margin-top:28px}
.metrics div{border-top:1px solid #435b53;padding-top:14px}
.metrics b{display:block;font-size:clamp(20px,2.2vw,34px);margin:6px 0 0}
footer,p{color:#acc1b9;font-size:14px;line-height:1.55}a{color:#ffc682}
@media(max-width:860px){article{grid-template-columns:1fr}#map{height:260px}.metrics{grid-template-columns:1fr 1fr}small{font-size:10px}}
</style><main>
<header><div><small>Briana &nbsp; / &nbsp; VRChat &nbsp; / &nbsp; Exploración autónoma</small><h1>Paseo entre pinos</h1></div><span class="tag">Primera persona</span></header>
<article><video id="film" src="Recorrido.mp4" controls playsinline preload="auto"></video>
<aside><div class="row"><small>Trayectoria estimada</small><b id="state">Inicio</b></div><canvas id="map"></canvas><div class="row"><b id="travel"></b><small id="compass"></small></div></aside></article>
<section><div class="row"><small>Velocidad · pulsa para saltar a un punto del viaje</small><b id="vel"></b></div><canvas id="chart"></canvas></section>
<div class="metrics"><div><small>Distancia estimada</small><b id="dist"></b></div><div><small>Imagen → envío OSC</small><b id="delay"></b></div><div><small>Entre decisiones</small><b id="cycle"></b></div><div><small>Decisiones locales</small><b id="dec"></b></div></div>
<p>La línea clara muestra el camino recorrido. La posición se estima con el rumbo y la velocidad del avatar y puede acumular error. El triángulo indica hacia dónde mira la cámara. Los tiempos son medianas de esta toma hasta el envío local, sin incluir la respuesta de la red ni la del visor.</p>
<footer><span>Grabación local sin audio · Reproducción en tiempo real</span><a href="Recorrido.mp4">Abrir video sin panel</a></footer></main>
<script>
const rows=REPLAY_DATA, $=id=>document.getElementById(id), video=$('film'), end=rows.at(-1).s;
const fmt=(n,p=1)=>n.toFixed(p).replace('.',',');
const median=k=>{let x=rows.map(v=>v[k]).sort((a,b)=>a-b);return (x[Math.floor((x.length-1)/2)]+x[Math.floor(x.length/2)])/2};
$('dist').textContent=fmt(rows.at(-1).distance)+' m';$('delay').textContent=fmt(median('capture_ms'))+' ms';$('cycle').textContent=fmt(median('dt'))+' ms';$('dec').textContent=rows.length;
const x=rows.map(r=>r.x),z=rows.map(r=>r.z),lx=Math.min(...x),hx=Math.max(...x),lz=Math.min(...z),hz=Math.max(...z);
function surface(id){
 const c=$(id),w=c.clientWidth,h=c.clientHeight,d=window.devicePixelRatio||1;
 if(c.width!==Math.round(w*d)||c.height!==Math.round(h*d)){c.width=Math.round(w*d);c.height=Math.round(h*d)}
 const ctx=c.getContext('2d');ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);return[ctx,w,h]
}
const labels={walk:'Avance',curve:'Curva',surface:'Terreno',verify_floor:'Suelo',finish:'Frenado',uncertain:'Comprobación',ledge_or_slope:'Relieve',obstacle:'Obstáculo',reorient:'Orientación'};
function draw(){
 const t=video.currentTime;let i=rows.findIndex(a=>a.s>t);i=i<0?rows.length-1:Math.max(i-1,0);
 const r=rows[i];$('travel').textContent=fmt(r.distance)+' m';$('vel').textContent=fmt(r.speed,2)+' m/s';
 $('compass').textContent='Rumbo '+fmt((r.yaw+360)%360,0)+'°';$('state').textContent=t===0?'Inicio':t>=end?'Fin':labels[r.state]||'Pausa';
 let [c,w,h]=surface('map'),scale=Math.min((w-40)/Math.max(hx-lx,1),(h-40)/Math.max(hz-lz,1));
 const pt=j=>[w/2+(x[j]-(lx+hx)/2)*scale,h/2-(z[j]-(hz+lz)/2)*scale];
 c.strokeStyle='#253633';c.lineWidth=1;c.beginPath();for(let a=10;a<w;a+=32){c.moveTo(a,0);c.lineTo(a,h)}for(let a=12;a<h;a+=32){c.moveTo(0,a);c.lineTo(w,a)}c.stroke();
 for(let [to,color] of [[rows.length-1,'#476158'],[i,'#9cf2cb']]){c.beginPath();c.strokeStyle=color;c.lineWidth=2.4;c.moveTo(...pt(0));for(let j=1;j<=to;j++)c.lineTo(...pt(j));c.stroke()}
 c.beginPath();c.arc(...pt(0),4,0,7);c.fillStyle='#eee9dc';c.fill();c.save();c.translate(...pt(i));c.rotate(r.yaw*Math.PI/180);c.beginPath();c.moveTo(0,-11);c.lineTo(8,8);c.lineTo(0,4);c.lineTo(-8,8);c.closePath();c.fillStyle='#ffc682';c.fill();c.restore();
 [c,w,h]=surface('chart');c.beginPath();c.moveTo(0,h-4);for(const v of rows)c.lineTo(v.s/end*w,h-4-v.speed*(h-14)/1.7);c.strokeStyle='#8bd3b2';c.lineWidth=1.8;c.stroke();c.lineTo(w,h-4);c.closePath();c.fillStyle='#243d35';c.fill();
 c.fillStyle='#ffc682';c.fillRect(Math.min(w-2,t/end*w),0,2,h)
}
$('chart').onclick=e=>{video.currentTime=end*e.offsetX/$('chart').clientWidth};
video.onseeked=video.ontimeupdate=window.onresize=draw;draw();
</script></html>"""


def generate(folder):
    data = json.loads((folder / "ruta.json").read_text())
    if not data["rows"] or not data["armed"] or not (folder / "Recorrido.mp4").exists():
        raise ValueError("No recorded run")
    fields = "s x z speed yaw state distance capture_ms dt".split()
    rows = [{k: r[k] for k in fields} for r in data["rows"]]
    encoded = json.dumps(rows, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    (folder / "Paseo.html").write_text(PAGE.replace("REPLAY_DATA", encoded), encoding="utf-8")


if __name__ == "__main__":
    generate(Path(sys.argv[1]))

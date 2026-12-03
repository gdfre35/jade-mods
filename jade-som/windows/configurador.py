#!/usr/bin/env python3
"""Painel de configuracao do mod de som (browser local, sem dependencias).

Abre http://127.0.0.1:49778 com:
    python3 configurador.py

Edita skill-sounds.json e jade-settings.json. O daemon recarrega o JSON
automaticamente; os ajustes do detector valem no proximo inicio do jogo.
"""

import argparse
import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.environ.get("JADE_SOUND_BASE", os.path.dirname(os.path.abspath(__file__)))
SOUND_CONFIG = os.environ.get("JADE_SOUND_CONFIG", os.path.join(BASE, "skill-sounds.json"))
DETECTOR_CONFIG = os.environ.get("JADE_SOUND_SETTINGS", os.path.join(BASE, "jade-settings.json"))
SONS_DIR = os.path.join(BASE, "sons")

SETTINGS_SCHEMA = [
    ("poll_ms", "Intervalo de leitura (ms)", "number", 5, 500),
    ("debounce_ms", "Debounce global (ms)", "number", 0, 5000),
    ("slot_cooldown_ms", "Cooldown por skill (ms)", "number", 0, 30000),
    ("mouse_rate_divisor", "Som a cada N repeticoes", "number", 1, 20),
    ("start_delay", "Espera ao iniciar (s)", "number", 0, 300),
    ("enable_mouse_rate", "Som continuo ao segurar", "checkbox", None, None),
    ("require_rising", "So quando o contador sobe", "checkbox", None, None),
    ("enable_auto_attack", "Som do auto ataque", "checkbox", None, None),
    ("enable_deaths", "Sons de morte", "checkbox", None, None),
    ("auto_attack_cooldown_ms", "Cooldown auto ataque (ms)", "number", 0, 10000),
    ("death_cooldown_ms", "Cooldown mortes (ms)", "number", 0, 60000),
    ("mob_scan_ms", "Intervalo busca de mobs (ms)", "number", 100, 5000),
    ("debug", "Log de diagnostico", "checkbox", None, None),
]

HTML = r"""<!doctype html>
<html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mod de som — Project Jade</title>
<style>
:root{--bg:#141821;--card:#1d2230;--line:#323b50;--fg:#e8edf7;--mut:#9aa6bd;--ac:#6ee7b7}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;padding:24px}
main{max-width:980px;margin:0 auto}h1{margin:0 0 4px;font-size:22px}
h2{font-size:16px;margin:26px 0 10px;color:var(--ac)}
.hint{color:var(--mut);margin:0 0 8px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:10px}
.row{display:grid;grid-template-columns:1.3fr 1.5fr 110px 110px 70px 70px;gap:10px;align-items:center}
.row.head{color:var(--mut);font-size:12px;padding:0 14px 6px 0}
input,select{width:100%;background:#10141d;color:var(--fg);border:1px solid var(--line);
border-radius:6px;padding:7px 8px;font:inherit}
input[type=range]{padding:0;accent-color:var(--ac)}
button{background:#2b3448;color:var(--fg);border:1px solid var(--line);border-radius:6px;
padding:8px 12px;font:inherit;cursor:pointer}button:hover{border-color:var(--ac)}
button.small{padding:6px 8px}button.test{background:#33503f}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
.field label{display:block;color:var(--mut);font-size:12px;margin-bottom:4px}
.check{display:flex;align-items:center;gap:8px;padding-top:18px}
.check input{width:auto}.bar{position:sticky;bottom:0;background:var(--bg);
padding:14px 0;display:flex;gap:10px;align-items:center;border-top:1px solid var(--line)}
#status{color:var(--ac);margin-left:auto}code{background:#10141d;padding:2px 5px;border-radius:4px}
@media(max-width:760px){.row{grid-template-columns:1fr 1fr}.row.head{display:none}}
</style></head><body><main>
<h1>Mod de som — Project Jade</h1>
<p class="hint">Sons e volumes sao aplicados sem reiniciar. Ajustes do detector valem no proximo inicio.
Logs: <code>jade_sound.log</code> e <code>jade_sound_daemon.log</code>.</p>

<h2>Sons por skill</h2>
<div class="row head"><span>Skill / ID</span><span>Arquivo</span><span>Volume</span>
<span>Cooldown ms</span><span>Testar</span><span>Remover</span></div>
<div id="skills"></div>
<p><button id="add">+ Adicionar skill</button></p>

<h2>Ajustes do detector</h2>
<div class="grid" id="settings"></div>

<div class="bar"><button id="save">Salvar</button><button id="saveClose">Salvar e fechar</button>
<span id="status"></span></div>
</main>
<script>
const SCHEMA = __SCHEMA__;
let cfg = {sounds:{}, settings:{}, files:[]};

function el(tag, attrs={}, ...kids){
  const n=document.createElement(tag);
  for(const [k,v] of Object.entries(attrs)){
    if(k==='class')n.className=v;
    else if(k==='text')n.textContent=v;
    else if(k.startsWith('on') && typeof v==='function')n[k]=v;
    else n.setAttribute(k,v);
  }
  kids.forEach(k=>n.appendChild(typeof k==='string'?document.createTextNode(k):k));
  return n;
}

function renderSkills(){
  const box=document.getElementById('skills'); box.innerHTML='';
  for(const [key,entry] of Object.entries(cfg.sounds)){
    const e = (typeof entry==='string')?{file:entry}:Object.assign({},entry);
    const keyInput=el('input',{value:key,'data-key':'1'});
    const sel=el('select',{'data-file':'1'});
    const options=[...new Set([...(cfg.files||[]), e.file].filter(Boolean))].sort();
    for(const f of options){
      const o=el('option',{value:f,text:f});
      if(f===e.file)o.selected=true;
      sel.appendChild(o);
    }
    const vol=el('input',{type:'range',min:'0',max:'1',step:'0.05',value:e.volume??0.7,'data-vol':'1'});
    const cd=el('input',{type:'number',min:'0',max:'30000',value:e.cooldown_ms??150,'data-cd':'1'});
    const test=el('button',{class:'small test',text:'▶'});
    test.onclick=()=>post('/api/testar',{skill:keyInput.value||key});
    const del=el('button',{class:'small',text:'X'});
    del.onclick=()=>{box.removeChild(row);};
    const row=el('div',{class:'row'},keyInput,sel,vol,cd,test,del);
    box.appendChild(row);
  }
}

function renderSettings(){
  const box=document.getElementById('settings'); box.innerHTML='';
  for(const [key,label,type,min,max,opts] of SCHEMA){
    const f=el('div',{class: type==='checkbox'?'check':'field'});
    let input;
    if(type==='checkbox'){
      input=el('input',{type:'checkbox','data-set':key});
      input.checked=!!cfg.settings[key];
      f.appendChild(input); f.appendChild(el('span',{text:label}));
    } else if(type==='select'){
      input=el('select',{'data-set':key});
      for(const o of (opts||[])){
        const op=el('option',{value:o,text:o});
        if(cfg.settings[key]===o)op.selected=true;
        input.appendChild(op);
      }
      f.appendChild(el('label',{text:label})); f.appendChild(input);
    } else {
      input=el('input',{type:type,'data-set':key,value:cfg.settings[key]??min,min:min,max:max});
      f.appendChild(el('label',{text:label})); f.appendChild(input);
    }
    box.appendChild(f);
  }
}

async function get(url){const r=await fetch(url);return r.json();}
async function post(url,body){
  const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)});
  return r.json();
}
function collect(){
  const sounds={};
  document.querySelectorAll('#skills .row').forEach(row=>{
    const key=row.querySelector('[data-key]').value.trim();
    if(!key)return;
    const e={file:row.querySelector('[data-file]').value,
      volume:parseFloat(row.querySelector('[data-vol]').value),
      cooldown_ms:parseInt(row.querySelector('[data-cd]').value||'0',10)};
    sounds[key]=e;
  });
  const settings={};
  document.querySelectorAll('[data-set]').forEach(i=>{
    settings[i.dataset.set]=i.type==='checkbox'?i.checked:
      (i.tagName==='SELECT'?i.value:Number(i.value));
  });
  return {sounds,settings};
}
async function save(close){
  const status=document.getElementById('status'); status.textContent='Salvando...';
  const r=await post('/api/config',collect());
  status.textContent=r.ok?'Salvo!':'ERRO: '+(r.error||'');
  if(close && r.ok) setTimeout(()=>window.close(),600);
}
document.getElementById('add').onclick=()=>{
  const box=document.getElementById('skills');
  const key=el('input',{value:'warden.nova_skill','data-key':'1'});
  const sel=el('select',{'data-file':'1'});
  (cfg.files||[]).forEach(f=>sel.appendChild(el('option',{value:f,text:f})));
  const row=el('div',{class:'row'},key,sel,
    el('input',{type:'range',min:'0',max:'1',step:'0.05',value:'0.7','data-vol':'1'}),
    el('input',{type:'number',value:'150','data-cd':'1'}),
    el('button',{class:'small test',text:'▶'}),
    el('button',{class:'small',text:'X',onclick:()=>box.removeChild(row)}));
  row.querySelector('.test').onclick=()=>post('/api/testar',{skill:key.value});
  box.appendChild(row);
};
document.getElementById('save').onclick=()=>save(false);
document.getElementById('saveClose').onclick=()=>save(true);
get('/api/config').then(c=>{cfg=c;renderSkills();renderSettings();});
</script></body></html>"""

SCHEMA_JS = json.dumps(SETTINGS_SCHEMA)


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return dict(default)


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def sound_files():
    if not os.path.isdir(SONS_DIR):
        return []
    exts = (".wav", ".wave", ".mp3", ".ogg", ".oga", ".flac",
            ".m4a", ".aac", ".wma", ".opus")
    return sorted(
        os.path.join("sons", f) for f in os.listdir(SONS_DIR)
        if f.lower().endswith(exts)
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_json(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/":
            raw = HTML.replace("__SCHEMA__", SCHEMA_JS).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path == "/api/config":
            sounds = read_json(SOUND_CONFIG, {}).get("sounds", {})
            settings = read_json(DETECTOR_CONFIG, {})
            self.send_json({"sounds": sounds, "settings": settings,
                            "files": sound_files()})
            return
        self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
            return
        if self.path == "/api/config":
            sounds = body.get("sounds", {})
            settings = body.get("settings", {})
            cfg = read_json(SOUND_CONFIG, {})
            cfg["sounds"] = sounds
            write_json(SOUND_CONFIG, cfg)
            write_json(DETECTOR_CONFIG, settings)
            self.send_json({"ok": True})
            return
        if self.path == "/api/testar":
            try:
                import skill_sound_daemon as daemon
                daemon.load_config()
                key, entry = daemon.resolve_sound({"skill": body.get("skill", "")})
                if not key:
                    self.send_json({"error": "skill sem som"}, 404)
                    return
                threading.Thread(
                    target=daemon.play,
                    args=(entry["file"], float(entry.get("volume", 0.7))),
                    daemon=True,
                ).start()
                self.send_json({"ok": True, "key": key, "file": entry["file"]})
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
            return
        self.send_json({"error": "not found"}, 404)


def main():
    parser = argparse.ArgumentParser(description="Painel de configuracao do mod de som")
    parser.add_argument("--port", type=int, default=49778)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Painel: {url}")
    if not args.no_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

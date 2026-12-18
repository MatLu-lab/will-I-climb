"""Scarica le osservazioni orarie AEMET (ultime 24 h, tutte le stazioni),
le accumula in data/es-hist.json (finestra 96 h) e scrive data/es.json
con i totali di pioggia per stazione. Stato e errori in data/es-status.json."""
import json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

KEY = os.environ.get("AEMET_API_KEY", "").strip()
URL = "https://opendata.aemet.es/opendata/api/observacion/convencional/todas"
HIST, OUT, STATUS = "data/es-hist.json", "data/es.json", "data/es-status.json"
now = datetime.now(timezone.utc)
status = {"updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "ok": False}

def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise
            err = e
        except Exception as e:
            err = e
        time.sleep(5 * (i + 1))
    raise err

def save(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))

try:
    if not KEY:
        raise RuntimeError("secret AEMET_API_KEY mancante o vuoto")
    meta = json.loads(get(URL + "?api_key=" + KEY).decode("latin-1"))
    if meta.get("estado") != 200 or "datos" not in meta:
        raise RuntimeError("risposta AEMET: %s %s" % (meta.get("estado"), meta.get("descripcion")))
    rows = json.loads(get(meta["datos"]).decode("latin-1"))
    try:
        md = json.loads(get(meta["metadatos"]).decode("latin-1"))
        status["prec_def"] = next((c for c in md.get("campos", []) if c.get("id") == "prec"), None)
    except Exception as e:
        status["prec_def"] = "metadati non letti: %s" % e

    try:
        hist = json.load(open(HIST, encoding="utf-8"))
    except Exception:
        hist = {"st": {}, "obs": {}}
    for r in rows:
        sid, fint, prec = r.get("idema"), r.get("fint"), r.get("prec")
        if not sid or not fint or r.get("lat") is None:
            continue
        hist["st"][sid] = [round(r["lat"], 5), round(r["lon"], 5), r.get("alt"), r.get("ubi", "")]
        if prec is None:
            continue
        t = datetime.strptime(fint[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        if t.minute != 0:  # solo osservazioni orarie
            continue
        hist["obs"].setdefault(sid, {})[t.strftime("%Y-%m-%dT%H")] = round(float(prec), 1)
    cutoff = (now - timedelta(hours=96)).strftime("%Y-%m-%dT%H")
    for sid in list(hist["obs"]):
        hist["obs"][sid] = {k: v for k, v in hist["obs"][sid].items() if k >= cutoff}
        if not hist["obs"][sid]:
            del hist["obs"][sid]
    save(HIST, hist)

    out = []
    for sid, (lat, lon, alt, name) in hist["st"].items():
        o = hist["obs"].get(sid, {})
        hrs = []
        for k, v in o.items():
            t = datetime.strptime(k, "%Y-%m-%dT%H").replace(tzinfo=timezone.utc)
            hrs.append(((now - t).total_seconds() / 3600, v))
        if not hrs:
            continue
        s = lambda h: round(sum(v for a, v in hrs if 0 <= a < h), 1)
        wet = [a for a, v in hrs if v >= 0.2 and a >= 0]
        out.append({"id": sid, "n": name, "lat": lat, "lon": lon, "alt": alt,
                    "r24": s(24), "r48": s(48), "r72": s(72),
                    "since": round(min(wet), 1) if wet else None,
                    "age": round(min(a for a, _ in hrs), 1),
                    "n72": sum(1 for a, _ in hrs if 0 <= a < 72),
                    "n24": sum(1 for a, _ in hrs if 0 <= a < 24)})
    save(OUT, {"updated": status["updated"], "source": "AEMET OpenData", "stations": out})
    status.update(ok=True, rows=len(rows), stations=len(out))
except Exception as e:
    status["error"] = "%s: %s" % (type(e).__name__, str(e).replace(KEY, "***") if KEY else e)
save(STATUS, status)
print(json.dumps(status, ensure_ascii=False))
sys.exit(0 if status["ok"] else 1)

"""Scarica le osservazioni orarie AEMET (ultime 24 h, tutte le stazioni),
le accumula in data/es-hist.json (finestra 96 h) e scrive data/es.json
con i totali di pioggia per stazione. Stato e errori in data/es-status.json."""
import json, os, sys
from datetime import datetime, timezone, timedelta
from common import allarme, get, load, save, iso, parse, summarise, es_intervals

KEY = os.environ.get("AEMET_API_KEY", "").strip()
URL = "https://opendata.aemet.es/opendata/api/observacion/convencional/todas"
HIST, OUT, STATUS = "data/es-hist.json", "data/es.json", "data/es-status.json"
now = datetime.now(timezone.utc)
status = {"updated": iso(now), "ok": False}
fail = False

try:
    if not KEY:
        raise RuntimeError("secret AEMET_API_KEY mancante o vuoto")
    meta = json.loads(get(URL + "?api_key=" + KEY).decode("latin-1"))
    if meta.get("estado") != 200 or "datos" not in meta:
        raise RuntimeError("risposta AEMET: %s %s" % (meta.get("estado"), meta.get("descripcion")))
    rows = json.loads(get(meta["datos"]).decode("latin-1"))  # i dati sono in ISO-8859
    try:
        md = json.loads(get(meta["metadatos"]).decode("utf-8", "replace"))  # i metadati sono in UTF-8
        status["prec_def"] = next((c for c in md.get("campos", []) if c.get("id") == "prec"), None)
    except Exception as e:
        status["prec_def"] = "metadati non letti: %s" % e

    hist = load(HIST, {"st": {}, "obs": {}})
    for r in rows:
        sid, fint, prec = r.get("idema"), r.get("fint"), r.get("prec")
        if not sid or not fint or r.get("lat") is None:
            continue
        hist["st"][sid] = [round(r["lat"], 5), round(r["lon"], 5), r.get("alt"), r.get("ubi", "")]
        if prec is None:
            continue
        t = parse(fint)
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
        s = summarise(es_intervals(hist["obs"].get(sid, {})), now)
        if s:
            out.append({"id": sid, "n": name, "lat": lat, "lon": lon, "alt": alt, **s})
    save(OUT, {"updated": status["updated"], "source": "AEMET OpenData", "stations": out})
    status.update(ok=True, rows=len(rows), stations=len(out))
except Exception as e:
    status["error"] = "%s: %s" % (type(e).__name__, str(e).replace(KEY, "***") if KEY else e)
    fail = allarme("es", status, e, now)
save(STATUS, status)
print(json.dumps(status, ensure_ascii=False))
sys.exit(1 if fail else 0)

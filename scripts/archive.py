"""Archivio giornaliero della pioggia misurata dalle stazioni reali.
Per ogni giorno UTC già concluso (gli ultimi 3) calcola il totale di ogni stazione,
solo se le misure coprono almeno 20 ore. Scrive:
  data/archive/<paese>/<AAAA-MM>.json        (es, au, ar)
  data/archive/it/<rete>/<AAAA-MM>.json      (Italia, una cartella per rete)
Formato: {"ids": [...], "days": {"AAAA-MM-GG": [mm o null, nell'ordine di ids]}}
Esito in data/archive-status.json."""
import json, os, sys, urllib.parse
from datetime import datetime, timezone, timedelta
from common import get, load, save, iso, au_intervals, ar_intervals, es_intervals

now = datetime.now(timezone.utc)
today = now.replace(hour=0, minute=0, second=0, microsecond=0)
DAYS = [today - timedelta(days=k) for k in (3, 2, 1)]
status = {"updated": iso(now), "days": [d.strftime("%Y-%m-%d") for d in DAYS]}


def put(path, day, values):
    """values: {id: mm}. Aggiunge/aggiorna il giorno nel file mensile."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    a = load(path, {"ids": [], "days": {}})
    pos = {k: i for i, k in enumerate(a["ids"])}
    for k in values:
        if k not in pos:
            pos[k] = len(a["ids"])
            a["ids"].append(k)
    for d in a["days"].values():  # allinea le righe alla nuova lunghezza
        d.extend([None] * (len(a["ids"]) - len(d)))
    row = a["days"].get(day) or [None] * len(a["ids"])
    for k, v in values.items():
        row[pos[k]] = v
    a["days"][day] = row
    a["days"] = dict(sorted(a["days"].items()))
    save(path, a)


def daily(intervals, day):
    end = day + timedelta(days=1)
    sel = [(d, mm) for e, d, mm in intervals if day < e <= end]
    cover = sum(d for d, _ in sel)
    return round(sum(mm for _, mm in sel), 1) if cover >= 20 else None


def from_hist(country, path, to_iv):
    hist = load(path, None)
    if not hist:
        status[country] = "storico mancante"
        return
    obs = hist["obs"] if country == "es" else hist if country == "ar" else hist
    ids = list(hist["st"]) if country == "au" else list(obs)
    n = 0
    for day in DAYS:
        vals = {}
        for sid in ids:
            iv = to_iv(hist, sid)
            if iv:
                v = daily(iv, day)
                if v is not None:
                    vals[sid] = v
        if vals:
            put("data/archive/%s/%s.json" % (country, day.strftime("%Y-%m")), day.strftime("%Y-%m-%d"), vals)
            n += len(vals)
    status[country] = n


for c, path, f in (("es", "data/es-hist.json", lambda h, s: es_intervals(h["obs"].get(s, {}))),
                   ("au", "data/au-hist.json", au_intervals),
                   ("ar", "data/ar-hist.json", lambda h, s: ar_intervals(h.get(s, {})))):
    try:
        from_hist(c, path, f)
    except Exception as e:
        status[c] = "%s: %s" % (type(e).__name__, e)

# Italia: MeteoHub, un giorno alla volta (tutte le reti in una richiesta)
it_n = 0
for day in DAYS:
    try:
        d0 = day.strftime("%Y-%m-%d")
        q = "reftime: >=%s 00:00,<=%s 23:59;product:B13011;timerange:1,0,3600;level:1,0,0,0;license:CCBY_COMPLIANT" % (d0, d0)
        data = json.loads(get("https://meteohub.agenziaitaliameteo.it/api/observations?" + urllib.parse.urlencode({"q": q}), timeout=180))
        bynet = {}
        for s in data.get("data", []):
            st = s["stat"]
            p = next((x for x in s.get("prod", []) if x["var"] == "B13011"), None)
            if not p:
                continue
            vals = [v["val"] for v in p["val"] if v.get("val") is not None and v.get("rel", 1) != 0]
            if len(vals) >= 20:
                bynet.setdefault(st["net"], {})["%.4f,%.4f" % (st["lat"], st["lon"])] = round(sum(vals), 1)
        for net, vals in bynet.items():
            put("data/archive/it/%s/%s.json" % (net, day.strftime("%Y-%m")), d0, vals)
            it_n += len(vals)
    except Exception as e:
        status["it_" + day.strftime("%m%d")] = "%s: %s" % (type(e).__name__, e)
status["it"] = it_n
save("data/archive-status.json", status)
print(status)

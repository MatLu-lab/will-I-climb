"""Archivio giornaliero della pioggia misurata dalle stazioni reali.
Per ogni giorno UTC già concluso (gli ultimi 3) calcola il totale di ogni stazione,
solo se le misure coprono almeno 20 ore. Scrive:
  data/archive/<paese>/<AAAA-MM>.json        (es, au, ar)
  data/archive/it/<rete>/<AAAA-MM>.json      (Italia, una cartella per rete)
  data/archive/uk/<AAAA-MM>.json             (Regno Unito: id ea<n> / sepa<ts_id>)
  data/archive/de/<AAAA-MM>.json             (Germania, DWD)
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

# Regno Unito: Environment Agency (Inghilterra, 15 min) e SEPA (Scozia, totali orari). Id come nel sito: ea<notation>, sepa<ts_id>
uk_n = 0
def put_uk(day, vals):
    global uk_n
    if vals:
        put("data/archive/uk/%s.json" % day.strftime("%Y-%m"), day.strftime("%Y-%m-%d"), vals)
        uk_n += len(vals)
for day in DAYS:
    try:
        d0 = day.strftime("%Y-%m-%d")
        items, off = [], 0
        while off < 300000:  # il servizio restituisce al massimo 10 000 righe per richiesta
            page = json.loads(get("https://environment.data.gov.uk/flood-monitoring/data/readings?" + urllib.parse.urlencode({"parameter": "rainfall", "date": d0, "_limit": 10000, "_offset": off}), timeout=180)).get("items", [])
            items += page
            if len(page) < 10000:
                break
            off += 10000
        acc = {}
        for r in items:
            v = r.get("value")
            if not isinstance(v, (int, float)) or v < 0 or v > 200:
                continue
            sid = r["measure"].rsplit("/", 1)[-1].split("-rainfall")[0]
            t = r["dateTime"]
            if not t.startswith(d0):
                continue
            a = acc.setdefault(sid, [0.0, set()])
            a[0] += v
            a[1].add(t[11:13])
        put_uk(day, {"ea" + k: round(a[0], 1) for k, a in acc.items() if len(a[1]) >= 20})
    except Exception as e:
        status["uk_ea_" + day.strftime("%m%d")] = "%s: %s" % (type(e).__name__, e)
try:
    K = "https://timeseries.sepa.org.uk/KiWIS/KiWIS?service=kisters&type=queryServices&datasource=0&format=json&"
    lst = json.loads(get(K + "request=getTimeseriesList&parametertype_name=Precip&ts_name=Hour.Total&returnfields=ts_id", timeout=120))
    ids = [r[0] for r in lst[1:]]
    byday = {}
    for i in range(0, len(ids), 60):
        res = json.loads(get(K + "request=getTimeseriesValues&period=P4D&returnfields=Timestamp,Value&ts_id=" + ",".join(ids[i:i + 60]), timeout=180))
        for t in res:
            for ts, v in t.get("data") or []:
                if not isinstance(v, (int, float)) or v < 0:
                    continue
                e = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                day = (e - timedelta(seconds=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                a = byday.setdefault(day, {}).setdefault("sepa" + t["ts_id"], [0.0, 0])
                a[0] += v
                a[1] += 1
    for day in DAYS:
        put_uk(day, {k: round(a[0], 1) for k, a in byday.get(day, {}).items() if a[1] >= 20})
except Exception as e:
    status["uk_sepa"] = "%s: %s" % (type(e).__name__, e)
status["uk"] = uk_n

# Germania: dallo storico orario di dwd.py (decimi di mm per ora UTC), giorni con almeno 20 ore
try:
    dh = load("data/de-hist.json", {"h": {}})["h"]
    de_n = 0
    for day in DAYS:
        h0 = int(day.timestamp() // 3600)
        vals = {}
        for sid, hh in dh.items():
            v = [hh[str(h)] for h in range(h0, h0 + 24) if str(h) in hh]
            if len(v) >= 20:
                vals[sid] = round(sum(v) / 10, 1)
        if vals:
            put("data/archive/de/%s.json" % day.strftime("%Y-%m"), day.strftime("%Y-%m-%d"), vals)
            de_n += len(vals)
    status["de"] = de_n
except Exception as e:
    status["de"] = "%s: %s" % (type(e).__name__, e)

# Altri paesi (scripts/europe.py): ore concluse dallo storico, oppure riscaricate per le fonti senza storico
try:
    import europe
    for cc in europe.SOURCES:
        try:
            if cc in europe.NOHIST:
                _, obs = europe.SOURCES[cc][1]({"o": {}})
                hours = {}
                for sid, rows in obs.items():
                    hh = hours.setdefault(sid, {})
                    for end, dur, mm in rows:
                        h = str(-(-int(end.timestamp()) // 3600))
                        a = hh.setdefault(h, [0.0, 0])
                        a[0] += mm
                        a[1] = min(60, a[1] + dur)
            else:
                hours = load("data/%s-hist.json" % cc, {"o": {}})["o"]
            n = 0
            for day in DAYS:
                h0 = int(day.timestamp() // 3600)
                vals = {}
                for sid, hh in hours.items():
                    v = [hh[str(h)] for h in range(h0 + 1, h0 + 25) if str(h) in hh and hh[str(h)][1] >= 50]
                    if len(v) >= 20:
                        vals[sid] = round(sum(x[0] for x in v), 1)
                if vals:
                    put("data/archive/%s/%s.json" % (cc, day.strftime("%Y-%m")), day.strftime("%Y-%m-%d"), vals)
                    n += len(vals)
            status[cc] = n
        except Exception as e:
            status[cc] = "%s: %s" % (type(e).__name__, e)
except Exception as e:
    status["europe"] = "%s: %s" % (type(e).__name__, e)
save("data/archive-status.json", status)
print(status)

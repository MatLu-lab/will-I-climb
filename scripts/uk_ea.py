"""Inghilterra: pluviometri dell'Environment Agency (flood-monitoring API, OGL, senza chiave).
Il servizio è lento per singola stazione, quindi qui si scaricano in blocco le letture a 15 min
di oggi e ieri (pagine da 10 000), si riprendono i due giorni precedenti dallo storico e si calcolano i totali 24/48/72 h per stazione.
Scrive data/uk.json (formato di stationsFile nel sito) e data/uk-status.json."""
import json, sys, urllib.parse
from datetime import datetime, timezone, timedelta
from common import get, load, save, iso, parse, summarise

B = "https://environment.data.gov.uk/flood-monitoring"
now = datetime.now(timezone.utc)
status = {"updated": iso(now), "days": {}}

st = {}
for x in json.loads(get(B + "/id/stations?parameter=rainfall&_limit=5000", timeout=120)).get("items", []):
    if x.get("lat") is None or x.get("long") is None:
        continue
    lat, lon = x["lat"], x["long"]
    if isinstance(lat, list):  # alcune stazioni hanno più coordinate
        lat, lon = lat[0], lon[0]
    st[x["notation"]] = (round(lat, 5), round(lon, 5), x.get("gridReference") or "")



def fetch(day):
    """Letture di un giorno UTC: {stazione: [96 valori a 15 min in mm, o None]} e numero di letture valide."""
    d0 = day.strftime("%Y-%m-%d")
    obs, n, off = {}, 0, 0
    while off < 300000:
        page = json.loads(get(B + "/data/readings?" + urllib.parse.urlencode({"parameter": "rainfall", "date": d0, "_limit": 10000, "_offset": off}), timeout=180)).get("items", [])
        for r in page:
            v = r.get("value")
            if not isinstance(v, (int, float)) or v < 0 or v > 200 or r["dateTime"][:10] != d0:
                continue
            sid = r["measure"].rsplit("/", 1)[-1].split("-rainfall")[0]
            t = parse(r["dateTime"])
            slot = (t.hour * 60 + t.minute) // 15
            row = obs.setdefault(sid, [None] * 96)
            if row[slot] is None:
                row[slot] = v
            n += 1
        if len(page) < 10000:
            break
        off += 10000
    return obs, n


# Oggi e ieri si riscaricano sempre (i dati arrivano anche in ritardo); i due giorni prima
# non cambiano più: si scaricano una volta sola e restano in data/uk-hist.json.
hist = load("data/uk-hist.json", {})
today = now.replace(hour=0, minute=0, second=0, microsecond=0)
days, keep = {}, {}
for k in range(3, -1, -1):
    day = today - timedelta(days=k)
    d0 = day.strftime("%Y-%m-%d")
    try:
        if k >= 2 and d0 in hist:
            days[day], status["days"][d0] = hist[d0], "storico"
        else:
            days[day], status["days"][d0] = fetch(day)
        if k >= 2 and len(days[day]) > 100:  # un giorno vuoto o quasi non va conservato: si riprova al giro dopo
            keep[d0] = days[day]
    except Exception as e:
        status["days"][d0] = "%s: %s" % (type(e).__name__, e)
save("data/uk-hist.json", keep)

obs = {}  # notation -> [(ora, mm)]
for day, rows in days.items():
    for sid, vals in rows.items():
        obs.setdefault(sid, []).extend((day + timedelta(minutes=15 * i), v) for i, v in enumerate(vals) if v is not None)

out = []
for sid, rows in obs.items():
    if sid not in st:
        continue
    iv = [(t, 0.25, v) for t, v in rows]
    s = summarise(iv, now)
    if s:
        lat, lon, grid = st[sid]
        out.append({"id": "ea" + sid, "n": "EA " + sid + (" (" + grid + ")" if grid else ""), "lat": lat, "lon": lon, **s})
save("data/uk.json", {"updated": iso(now), "source": "Environment Agency", "maxage": 3, "stations": out})
status["stations"] = len(out)
status["ok"] = len(out) > 100
save("data/uk-status.json", status)
print(status)
sys.exit(0 if status["ok"] else 1)

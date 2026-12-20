"""Inghilterra: pluviometri dell'Environment Agency (flood-monitoring API, OGL, senza chiave).
Il servizio è lento per singola stazione, quindi qui si scaricano in blocco le letture a 15 min
degli ultimi 4 giorni UTC (pagine da 10 000) e si calcolano i totali 24/48/72 h per stazione.
Scrive data/uk.json (formato di stationsFile nel sito) e data/uk-status.json."""
import json, sys, urllib.parse
from datetime import datetime, timezone, timedelta
from common import get, save, iso, parse, summarise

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

obs = {}  # notation -> {dateTime: mm}
for k in range(3, -1, -1):
    d0 = (now - timedelta(days=k)).strftime("%Y-%m-%d")
    n, off = 0, 0
    try:
        while off < 300000:
            page = json.loads(get(B + "/data/readings?" + urllib.parse.urlencode({"parameter": "rainfall", "date": d0, "_limit": 10000, "_offset": off}), timeout=180)).get("items", [])
            for r in page:
                v = r.get("value")
                if not isinstance(v, (int, float)) or v < 0 or v > 200:
                    continue
                sid = r["measure"].rsplit("/", 1)[-1].split("-rainfall")[0]
                obs.setdefault(sid, {}).setdefault(r["dateTime"][:19] + "Z", v)
                n += 1
            if len(page) < 10000:
                break
            off += 10000
        status["days"][d0] = n
    except Exception as e:
        status["days"][d0] = "%s: %s" % (type(e).__name__, e)

out = []
for sid, rows in obs.items():
    if sid not in st:
        continue
    iv = [(parse(t), 0.25, v) for t, v in rows.items()]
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

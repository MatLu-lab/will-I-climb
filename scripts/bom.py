"""Australia: scarica le osservazioni di tutte le stazioni del Bureau of Meteorology
(un file XML per stato), ricostruisce la pioggia ora per ora dal cumulato "dalle 9"
e scrive data/au.json. Storico in data/au-hist.json, esito in data/au-status.json."""
import sys, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from common import get, load, save, iso, parse, summarise

STATES = "NVQSWTD"  # NSW/ACT, VIC, QLD, SA, WA, TAS, NT
URL = "https://reg.bom.gov.au/fwo/ID{}60920.xml"
HIST, OUT, STATUS = "data/au-hist.json", "data/au.json", "data/au-status.json"
now = datetime.now(timezone.utc)
status = {"updated": iso(now), "ok": False, "states": {}}
hist = load(HIST, {"st": {}, "snap": {}, "day": {}})

for s in STATES:
    try:
        root = ET.fromstring(get(URL.format(s)))
        n = 0
        for st in root.iter("station"):
            sid = st.get("bom-id")
            if not sid or not st.get("lat"):
                continue
            per = st.find("period")
            if per is None:
                continue
            hist["st"][sid] = [float(st.get("lat")), float(st.get("lon")),
                               float(st.get("stn-height") or 0), st.get("description") or st.get("stn-name", "")]
            for e in per.iter("element"):
                typ = e.get("type")
                try:
                    v = float(e.text)
                except (TypeError, ValueError):
                    continue
                if typ == "rainfall":
                    hist["snap"].setdefault(sid, {})[per.get("time-utc")[:19] + "Z"] = [e.get("start-time-utc")[:19] + "Z", v]
                elif typ == "rainfall_24hr":
                    hist["day"].setdefault(sid, {})[e.get("end-time-utc")[:19] + "Z"] = v
            n += 1
        status["states"][s] = n
    except Exception as e:
        status["states"][s] = "%s: %s" % (type(e).__name__, e)

cut = iso(now - timedelta(hours=100))
for k in ("snap", "day"):
    for sid in list(hist[k]):
        hist[k][sid] = {t: v for t, v in hist[k][sid].items() if t >= cut}
        if not hist[k][sid]:
            del hist[k][sid]
save(HIST, hist)

out = []
for sid, (lat, lon, alt, name) in hist["st"].items():
    snaps = sorted(hist["snap"].get(sid, {}).items())
    days = hist["day"].get(sid, {})
    iv = []
    for (ta, (sa, va)), (tb, (sb, vb)) in zip(snaps, snaps[1:]):
        a, b = parse(ta), parse(tb)
        if sa == sb:
            inc = vb - va
        elif sb in days:  # la finestra delle 9 si è chiusa: completa con il totale 24 h
            inc = max(0.0, days[sb] - va) + vb
        else:
            continue
        if inc < 0:
            continue
        iv.append((b, (b - a).total_seconds() / 3600, round(inc, 1)))
    s = summarise(iv, now)
    if s:
        out.append({"id": sid, "n": name, "lat": lat, "lon": lon, "alt": alt, **s})
save(OUT, {"updated": iso(now), "source": "Bureau of Meteorology", "maxage": 3, "stations": out})
status["ok"] = any(isinstance(v, int) and v > 0 for v in status["states"].values())
status["stations"] = len(out)
save(STATUS, status)
print(status)
sys.exit(0 if status["ok"] else 1)

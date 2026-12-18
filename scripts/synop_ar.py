"""Argentina: scarica i messaggi SYNOP delle stazioni ufficiali (blocco WMO 87) da Ogimet,
estrae la pioggia (gruppi 6RRRt) e scrive data/ar.json.
Storico in data/ar-hist.json, esito in data/ar-status.json."""
import json, os, re, sys
from datetime import datetime, timezone, timedelta
from common import get, load, save, iso, summarise

HERE = os.path.dirname(os.path.abspath(__file__))
HIST, OUT, STATUS = "data/ar-hist.json", "data/ar.json", "data/ar-status.json"
TR = {"1": 6, "2": 12, "3": 18, "4": 24, "5": 1, "6": 2, "7": 3, "8": 9, "9": 15}
now = datetime.now(timezone.utc)
status = {"updated": iso(now), "ok": False}
st = json.load(open(os.path.join(HERE, "stazioni-ar.json"), encoding="utf-8"))
hist = load(HIST, {})


def rrr(g):
    v = int(g[1:4])
    if v >= 990:
        return 0.0 if v == 990 else (v - 990) / 10
    return float(v)


try:
    begin = (now - timedelta(hours=30)).strftime("%Y%m%d%H00")
    txt = get("https://www.ogimet.com/cgi-bin/getsynop?block=87&begin=" + begin).decode("latin-1")
    n = 0
    for line in txt.splitlines():
        p = line.strip().split(",", 6)
        if len(p) < 7 or p[0] not in st or "NIL" in p[6]:
            continue
        t = datetime(int(p[1]), int(p[2]), int(p[3]), int(p[4]), int(p[5]), tzinfo=timezone.utc)
        g = p[6].replace("=", "").split()
        if len(g) < 5 or not re.fullmatch(r"[0-4/]\d{4}|[0-4/][\d/]{4}", g[3]):
            continue
        iR = g[3][0]
        sec, found = 1, []
        for x in g[5:]:
            if x in ("333", "222", "444", "555"):
                sec = int(x[0])
                continue
            if sec in (1, 3) and re.fullmatch(r"6\d{3}[1-9]", x):
                found.append((TR[x[4]], rrr(x)))
        key = iso(t)
        if found:
            dur, mm = min(found)  # periodo più breve riportato
            hist.setdefault(p[0], {})[key] = [dur, mm]
        elif iR == "3" and t.hour % 6 == 0:  # pioggia omessa perché nulla (ore sinottiche principali)
            hist.setdefault(p[0], {})[key] = [6, 0.0]
        n += 1
    status["reports"] = n
    cut = iso(now - timedelta(hours=100))
    for sid in list(hist):
        hist[sid] = {k: v for k, v in hist[sid].items() if k >= cut}
        if not hist[sid]:
            del hist[sid]
    save(HIST, hist)

    out = []
    for sid, obs in hist.items():
        lat, lon, alt, name = st[sid]
        acc, taken = [], []
        # periodi non sovrapposti, preferendo i più brevi
        cand = sorted(((datetime.strptime(k, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc), d, mm) for k, (d, mm) in obs.items()), key=lambda x: x[1])
        for end, d, mm in cand:
            start = end - timedelta(hours=d)
            if all(end <= s0 or start >= e0 for s0, e0 in taken):
                taken.append((start, end))
                acc.append((end, d, mm))
        s = summarise(acc, now)
        if s:
            out.append({"id": sid, "n": name, "lat": lat, "lon": lon, "alt": alt, **s})
    save(OUT, {"updated": iso(now), "source": "SYNOP SMN via Ogimet", "maxage": 13, "stations": out})
    status.update(ok=True, stations=len(out))
except Exception as e:
    status["error"] = "%s: %s" % (type(e).__name__, e)
save(STATUS, status)
print(status)
sys.exit(0 if status["ok"] else 1)

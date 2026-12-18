"""Germania: pluviometri del Deutscher Wetterdienst (open data CDC, senza chiave, licenza CC BY 4.0).
Ogni stazione ha un file "now" con i valori ogni 10 minuti del giorno UTC in corso (RWS_10, mm).
Le ore dei giorni precedenti vengono conservate in data/de-hist.json (somme orarie in decimi di mm),
così dopo 3 giorni si hanno 72 h complete. Scrive data/de.json e data/de-status.json."""
import io, re, sys, zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from common import get, load, save, iso, summarise

B = "https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/10_minutes/precipitation/now/"
now = datetime.now(timezone.utc)
today = now.replace(hour=0, minute=0, second=0, microsecond=0)
H0 = int(today.timestamp() // 3600)  # ora (epoch) di inizio del giorno UTC
status = {"updated": iso(now)}
hist = load("data/de-hist.json", {"st": {}, "h": {}})

# elenco stazioni (larghezza fissa, latin-1)
txt = get(B + "zehn_now_rr_Beschreibung_Stationen.txt", timeout=60)
txt = txt.decode("latin-1")
for line in txt.splitlines()[2:]:
    m = re.match(r"\s*(\d+)\s+(\d{8})\s+(\d{8})\s+(-?\d+)\s+([\d.]+)\s+([\d.]+)\s+(.+?)\s{2,}", line)
    if m:
        hist["st"][m.group(1).zfill(5)] = [float(m.group(5)), float(m.group(6)), int(m.group(4)), m.group(7).strip()]

ids = sorted(set(re.findall(r"10minutenwerte_nieder_(\d{5})_now\.zip", get(B, timeout=60).decode())))


def fetch(sid):
    try:
        raw = get(B + "10minutenwerte_nieder_%s_now.zip" % sid, timeout=60)
        z = zipfile.ZipFile(io.BytesIO(raw))
        rows = z.read(z.namelist()[0]).decode("latin-1").splitlines()[1:]
        hours = {}
        for r in rows:
            f = [x.strip() for x in r.split(";")]
            if len(f) < 5:
                continue
            v = float(f[4])
            if v < 0 or v > 100:
                continue
            t = datetime.strptime(f[1], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
            h = int((t - timedelta(minutes=1)).timestamp() // 3600)  # il valore chiude l'intervallo: 00:10..01:00 -> ora 00
            a = hours.setdefault(h, [0.0, 0])
            a[0] += v
            a[1] += 1
        return sid, hours
    except Exception:
        return sid, None


ok = 0
with ThreadPoolExecutor(16) as ex:
    res = list(ex.map(fetch, ids))
live = {}
for sid, hours in res:
    if hours is None:
        continue
    ok += 1
    live[sid] = hours
    hh = hist["h"].setdefault(sid, {})
    for h, (mm, n) in hours.items():
        if h < H0 and n >= 5:  # ore complete dei giorni passati (il file "now" a volte include la mezzanotte)
            hh[str(h)] = round(mm * 10)
cut = H0 - 100
for sid in list(hist["h"]):
    hist["h"][sid] = {k: v for k, v in hist["h"][sid].items() if int(k) >= cut}
    if not hist["h"][sid]:
        del hist["h"][sid]
save("data/de-hist.json", hist)

out = []
for sid, (lat, lon, alt, name) in hist["st"].items():
    iv = []
    for k, v in hist["h"].get(sid, {}).items():
        h = int(k)
        if h < H0:
            iv.append((datetime.fromtimestamp((h + 1) * 3600, timezone.utc), 1.0, v / 10))
    for h, (mm, n) in live.get(sid, {}).items():
        if h >= H0:
            iv.append((datetime.fromtimestamp((h + 1) * 3600, timezone.utc) if n >= 6 else datetime.fromtimestamp(h * 3600 + n * 600, timezone.utc), n / 6, round(mm, 2)))
    s = summarise(iv, now) if iv else None
    if s:
        out.append({"id": sid, "n": name, "lat": lat, "lon": lon, "alt": alt, **s})
save("data/de.json", {"updated": iso(now), "source": "Deutscher Wetterdienst", "maxage": 3, "stations": out})
status.update({"files": len(ids), "read": ok, "stations": len(out), "ok": ok > 100})
save("data/de-status.json", status)
print(status)
sys.exit(0 if status["ok"] else 1)

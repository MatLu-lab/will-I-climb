"""Stazioni pluviometriche europee con dati aperti: senza chiave, tranne la Francia (secret METEOFRANCE_API_KEY).
Uso: python3 scripts/europe.py ch at se fi dk be cz pt ie fr   (un codice paese per fonte)
Per ogni paese scrive data/<cc>.json (formato letto da stationsFile nel sito), data/<cc>-status.json
e uno storico orario data/<cc>-hist.json, così le fonti che pubblicano solo le ultime ore
arrivano comunque a 72 h complete dopo qualche giorno."""
import csv, io, json, os, re, sys, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from common import allarme, get, load, save, iso, summarise

now = datetime.now(timezone.utc)
UTC = timezone.utc


def ts(t):  # epoch secondi
    return int(t.timestamp())


def J(url, timeout=120):
    return json.loads(get(url, timeout=timeout))


def par(fn, items, n=16):
    with ThreadPoolExecutor(n) as ex:
        return list(ex.map(fn, items))


# ----------------------------------------------------------------------------------------------
# Ogni fonte restituisce (stazioni, osservazioni):
#   stazioni:     {id: (lat, lon, nome)}
#   osservazioni: {id: [(fine_intervallo_datetime, durata_minuti, mm), ...]}
# ----------------------------------------------------------------------------------------------

def src_ch(hist):
    """MeteoSvizzera OGD: rete SwissMetNet + rete pluviometrica automatica, file orari *_h_now.csv (giorno UTC in corso);
    per stazioni nuove nello storico si legge una volta *_h_recent.csv (dal 1° gennaio)."""
    st, obs = {}, {}
    jobs = []
    for coll in ("ogd-smn", "ogd-smn-precip"):
        meta = get("https://data.geo.admin.ch/ch.meteoschweiz.%s/%s_meta_stations.csv" % (coll, coll)).decode("latin-1")
        for r in csv.DictReader(io.StringIO(meta), delimiter=";"):
            a = r["station_abbr"]
            sid = a
            st[sid] = (float(r["station_coordinates_wgs84_lat"]), float(r["station_coordinates_wgs84_lon"]), r["station_name"])
            per = "h_now" if sid in hist.get("o", {}) else "h_recent"
            jobs.append((sid, "https://data.geo.admin.ch/ch.meteoschweiz.%s/%s/%s_%s_%s.csv" % (coll, a.lower(), coll, a.lower(), per), per))
            if per == "h_recent":  # il file "recent" può non contenere le ultime ore
                jobs.append((sid, "https://data.geo.admin.ch/ch.meteoschweiz.%s/%s/%s_%s_h_now.csv" % (coll, a.lower(), coll, a.lower()), "h_now"))

    def one(j):
        sid, url, per = j
        try:
            txt = get(url, timeout=120).decode("latin-1")
        except Exception:
            return sid, []
        out = []
        cut = now - timedelta(hours=100)
        for r in csv.DictReader(io.StringIO(txt), delimiter=";"):
            v = r.get("rre150h0")
            if v in (None, ""):
                continue
            t = datetime.strptime(r["reference_timestamp"], "%d.%m.%Y %H:%M").replace(tzinfo=UTC)  # UTC, fine dell'intervallo (documentazione MeteoSvizzera)
            if t < cut:
                continue
            out.append((t, 60, float(v)))
        return sid, out

    for sid, o in par(one, jobs):
        obs.setdefault(sid, []).extend(o)
    return st, obs


def src_at(hist):
    """GeoSphere Austria, rete TAWES, precipitazione ogni 10 minuti (RR), ultime 72 h."""
    meta = J("https://dataset.api.hub.geosphere.at/v1/station/historical/tawes-v1-10min/metadata")
    st = {s["id"]: (s["lat"], s["lon"], s["name"].title()) for s in meta["stations"] if s.get("is_active")}
    ids = sorted(st)
    start = (now - timedelta(hours=74)).strftime("%Y-%m-%dT%H:%M")
    end = now.strftime("%Y-%m-%dT%H:%M")
    obs = {}

    def one(chunk):
        return J("https://dataset.api.hub.geosphere.at/v1/station/historical/tawes-v1-10min?" + urllib.parse.urlencode(
            {"parameters": "RR", "station_ids": ",".join(chunk), "start": start, "end": end}), timeout=180)

    for d in par(one, [ids[i:i + 40] for i in range(0, len(ids), 40)], 4):
        times = [datetime.fromisoformat(t) for t in d["timestamps"]]
        for f in d["features"]:
            sid = str(f["properties"]["station"])
            vals = f["properties"]["parameters"]["RR"]["data"]
            obs[sid] = [(t, 10, v) for t, v in zip(times, vals) if v is not None and v >= 0]
    return st, obs


def src_se(hist):
    """SMHI, parametro 7 (precipitazione oraria), ultime 24 h per stazione (periodo latest-day)."""
    meta = J("https://opendata-download-metobs.smhi.se/api/version/1.0/parameter/7.json")
    st = {str(s["key"]): (s["latitude"], s["longitude"], s["name"]) for s in meta["station"] if s.get("active")}

    def one(sid):
        try:
            d = J("https://opendata-download-metobs.smhi.se/api/version/1.0/parameter/7/station/%s/period/latest-day/data.json" % sid, 60)
        except Exception:
            return sid, []
        return sid, [(datetime.fromtimestamp(v["date"] / 1000, UTC), 60, float(v["value"])) for v in d.get("value") or [] if v.get("value") not in (None, "")]

    return st, dict(par(one, sorted(st)))


def src_fi(hist):
    """Ilmatieteen laitos (FMI), WFS, precipitazione oraria r_1h, ultime 72 h su tutta la Finlandia."""
    st, obs = {}, {}
    start = (now - timedelta(hours=73)).replace(minute=0, second=0, microsecond=0)
    for k in range(3):  # finestre da 24 h per non superare i limiti del servizio
        a = start + timedelta(hours=24 * k)
        b = min(a + timedelta(hours=24), now)
        x = get("https://opendata.fmi.fi/wfs?" + urllib.parse.urlencode({
            "service": "WFS", "version": "2.0.0", "request": "getFeature",
            "storedquery_id": "fmi::observations::weather::multipointcoverage", "bbox": "19,59,32,71",
            "parameters": "r_1h", "starttime": iso(a), "endtime": iso(b), "timestep": 60}), timeout=180).decode()
        names = re.findall(r"<gml:name[^>]*>([^<]+)</gml:name>", x)
        locs = re.findall(r"<target:Location gml:id=\"[^\"]*\">.*?<gml:identifier[^>]*>(\d+)</gml:identifier>.*?<gml:name codeSpace=\"http://xml.fmi.fi/namespace/locationcode/name\">([^<]+)</gml:name>.*?</target:Location>", x, re.S)
        pts = re.findall(r"<gml:pos>([\d.]+) ([\d.]+)\s*</gml:pos>", x)
        pos = re.search(r"<gmlcov:positions>(.*?)</gmlcov:positions>", x, re.S)
        dat = re.search(r"<gml:doubleOrNilReasonTupleList>(.*?)</gml:doubleOrNilReasonTupleList>", x, re.S)
        if not pos or not dat:
            continue
        P = pos.group(1).split()
        V = dat.group(1).split()
        bypos = {}
        for (sid, name), (la, lo) in zip(locs, pts):
            st[sid] = (float(la), float(lo), name)
            bypos[(la, lo)] = sid
        for i in range(len(V)):
            la, lo, t = P[3 * i], P[3 * i + 1], P[3 * i + 2]
            sid = bypos.get((la, lo))
            v = V[i]
            if not sid or v == "NaN":
                continue
            obs.setdefault(sid, []).append((datetime.fromtimestamp(int(t), UTC), 60, max(0.0, float(v))))
    return st, obs


def src_dk(hist):
    """DMI metObs, precip_past1h, ultime 72 h (una sola richiesta)."""
    st = {}
    for f in J("https://opendataapi.dmi.dk/v2/metObs/collections/station/items?limit=10000")["features"]:
        p = f["properties"]
        if p.get("status") == "Active" and f.get("geometry"):
            lo, la = f["geometry"]["coordinates"][:2]
            st[p["stationId"]] = (la, lo, p.get("name") or p["stationId"])
    d = J("https://opendataapi.dmi.dk/v2/metObs/collections/observation/items?" + urllib.parse.urlencode(
        {"parameterId": "precip_past1h", "datetime": iso(now - timedelta(hours=73)) + "/..", "limit": 300000}), 300)
    obs = {}
    for f in d["features"]:
        p = f["properties"]
        if p["value"] is None or p["value"] < 0:
            continue
        obs.setdefault(p["stationId"], []).append((datetime.fromisoformat(p["observed"].replace("Z", "+00:00")), 60, p["value"]))
        if p["stationId"] not in st and f.get("geometry"):
            lo, la = f["geometry"]["coordinates"][:2]
            st[p["stationId"]] = (la, lo, p["stationId"])
    return st, obs


def src_be(hist):
    """IRM/KMI, stazioni automatiche AWS, totali orari (aws_1hour), ultime 72 h."""
    names = {}
    try:
        for f in J("https://opendata.meteo.be/service/aws/wfs?service=WFS&version=2.0.0&request=GetFeature&typenames=aws:aws_station&outputFormat=json")["features"]:
            names[str(f["properties"]["code"])] = f["properties"].get("name") or str(f["properties"]["code"])
    except Exception:
        pass
    d = J("https://opendata.meteo.be/service/aws/wfs?" + urllib.parse.urlencode({
        "service": "WFS", "version": "2.0.0", "request": "GetFeature", "typenames": "aws:aws_1hour", "outputFormat": "json",
        "cql_filter": "timestamp >= '%s'" % iso(now - timedelta(hours=73))}), 180)
    st, obs = {}, {}
    for f in d["features"]:
        p = f["properties"]
        sid = str(p["code"])
        lo, la = f["geometry"]["coordinates"][:2]
        st[sid] = (la, lo, names.get(sid, sid).title())
        if p.get("precip_quantity") is None:
            continue
        obs.setdefault(sid, []).append((datetime.fromisoformat(p["timestamp"].replace("Z", "+00:00")), 60, p["precip_quantity"]))
    return st, obs


def src_cz(hist):
    """ČHMÚ open data, file giornalieri per stazione con valori ogni 10 minuti (SRA10M)."""
    base = "https://opendata.chmi.cz/meteorology/climate/now/"
    st = {}
    try:
        idx = get(base + "metadata/").decode()
        m = sorted(set(re.findall(r'href="(meta1-\d{8}\.json)"', idx)))[-1]
        md = J(base + "metadata/" + m)
        hdr = md["data"]["data"]["header"].split(",")
        for row in md["data"]["data"]["values"]:
            r = dict(zip(hdr, row))
            wsi = r.get("WSI")
            if wsi and r.get("GEOGR1") is not None:
                st[wsi] = (float(r["GEOGR2"]), float(r["GEOGR1"]), (r.get("FULL_NAME") or wsi).title())
    except Exception as e:
        print("metadati CZ:", e)
    idx = get(base + "data/").decode()
    days = [(now - timedelta(days=k)).strftime("%Y%m%d") for k in (0, 1, 2, 3)]
    want = {days[0]} | ({days[1]} if now.hour < 2 else set())
    files = re.findall(r'href="(10m-([\d-]+)-(\d{8})\.json)"', idx)
    jobs = [f for f, sid, d in files if d in want or (d in days and sid not in hist.get("o", {}))]

    def one(f):
        try:
            d = J(base + "data/" + f, 120)
        except Exception:
            return []
        out = []
        for r in d["data"]["data"]["values"]:
            if r[1] != "SRA10M":
                continue
            try:
                v = float(r[3])
            except (TypeError, ValueError):
                continue
            if v >= 0:
                out.append((r[0], datetime.fromisoformat(r[2].replace("Z", "+00:00")), v))
        return out

    obs = {}
    for rows in par(one, jobs):
        for sid, t, v in rows:
            obs.setdefault(sid, []).append((t, 10, v))
    return st, obs


def src_pt(hist):
    """IPMA, osservazioni orarie delle ultime 24 h di tutte le stazioni (precAcumulada)."""
    st = {}
    for f in J("https://api.ipma.pt/open-data/observation/meteorology/stations/stations.json"):
        lo, la = f["geometry"]["coordinates"][:2]
        st[str(f["properties"]["idEstacao"])] = (la, lo, f["properties"]["localEstacao"])
    d = J("https://api.ipma.pt/open-data/observation/meteorology/stations/observations.json")
    obs = {}
    for t, rows in d.items():
        end = datetime.strptime(t, "%Y-%m-%dT%H:%M").replace(tzinfo=UTC)
        for sid, r in (rows or {}).items():
            v = (r or {}).get("precAcumulada")
            if v is None or v < 0:
                continue
            obs.setdefault(sid, []).append((end, 60, v))
    return st, obs


def src_ie(hist):
    """Met Éireann, stazioni sinottiche: osservazioni orarie di oggi e di ieri (pioggia in mm)."""
    names = ["athenry", "ballyhaise", "belmullet", "carlow-oakpark", "claremorris", "cork-airport", "dublin", "dunsany", "fermoy-moorepark",
             "finner", "gurteen", "johnstown-castle", "knock-airport", "mace-head", "malin-head", "markree", "mount-dillon", "mullingar",
             "newport-furnace", "phoenix-park", "roches-point", "sherkin-island", "shannon-airport", "valentia-observatory"]
    coords = {"athenry": (53.289, -8.786), "ballyhaise": (54.051, -7.310), "belmullet": (54.228, -10.007), "carlow-oakpark": (52.861, -6.915),
              "claremorris": (53.711, -8.993), "cork-airport": (51.847, -8.486), "dublin": (53.428, -6.241), "dunsany": (53.516, -6.660),
              "fermoy-moorepark": (52.164, -8.264), "finner": (54.494, -8.243), "gurteen": (53.054, -8.009), "johnstown-castle": (52.298, -6.497),
              "knock-airport": (53.906, -8.817), "mace-head": (53.326, -9.901), "malin-head": (55.372, -7.339), "markree": (54.175, -8.456),
              "mount-dillon": (53.727, -7.981), "mullingar": (53.537, -7.362), "newport-furnace": (53.923, -9.574), "phoenix-park": (53.364, -6.350),
              "roches-point": (51.793, -8.244), "sherkin-island": (51.476, -9.428), "shannon-airport": (52.690, -8.918), "valentia-observatory": (51.938, -10.241)}
    st = {n: (coords[n][0], coords[n][1], n.replace("-", " ").title()) for n in names}
    obs = {}

    def one(n):
        out = []
        for day, d in (("today", now), ("yesterday", now - timedelta(days=1))):
            try:
                rows = J("https://prodapi.metweb.ie/observations/%s/%s" % (n, day), 60)
            except Exception:
                continue
            for r in rows:
                try:
                    v = float(r.get("rainfall"))
                    hh = int(str(r["reportTime"])[:2])
                    dd = datetime.strptime(r["date"], "%d-%m-%Y").replace(tzinfo=UTC) if r.get("date") else d.replace(hour=0, minute=0, second=0, microsecond=0)
                except Exception:
                    continue
                # Ora locale irlandese = UTC in inverno, UTC+1 d'estate
                off = 1 if 4 <= dd.month <= 9 else 0
                out.append((dd.replace(hour=hh) - timedelta(hours=off), 60, v))
        return n, out

    for n, o in par(one, names, 8):
        obs[n] = o
    return st, obs


def src_si(hist):
    """ARSO (Slovenia): solo l'ultimo valore a 10 minuti di ogni stazione automatica (rr_val). Va campionato spesso."""
    x = get("https://meteo.arso.gov.si/uploads/probase/www/observ/surface/text/sl/observationAms_si_latest.xml", 60).decode("utf-8")
    st, obs = {}, {}
    for m in re.findall(r"<metData>(.*?)</metData>", x, re.S):
        d = dict(re.findall(r"<(\w+)>([^<]*)</\1>", m))
        sid = d.get("domain_meteosiId", "").strip("_") or d.get("domain_title")
        try:
            st[sid] = (float(d["domain_lat"]), float(d["domain_lon"]), d.get("domain_longTitle") or sid)
            a = datetime.strptime(d["validStart"], "%d.%m.%Y %H:%M UTC").replace(tzinfo=UTC)
            b = datetime.strptime(d["validEnd"], "%d.%m.%Y %H:%M UTC").replace(tzinfo=UTC)
            v = float(d["rr_val"])
        except (KeyError, ValueError):
            continue
        if v >= 0:
            obs[sid] = [(b, int((b - a).total_seconds() // 60), v)]
    return st, obs


def src_pl(hist):
    """IMGW-PIB (Polonia), rete meteo automatica: solo l'ultimo valore a 10 minuti (opad_10min). Va campionato spesso.
    Orario dei dati trattato come UTC (da verificare)."""
    st, obs = {}, {}
    for r in J("https://danepubliczne.imgw.pl/api/data/meteo"):
        sid = r["kod_stacji"]
        try:
            st[sid] = (float(r["lat"]), float(r["lon"]), r["nazwa_stacji"].title())
            v = float(r["opad_10min"])
            t = datetime.strptime(r["opad_10min_data"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        except (TypeError, ValueError, KeyError):
            continue
        if v >= 0:
            obs[sid] = [(t, 10, v)]
    return st, obs


US_STATES = "AK AL AR AZ CA CO CT DE FL GA HI IA ID IL IN KS KY LA MA MD ME MI MN MO MS MT NC ND NE NH NJ NM NV NY OH OK OR PA RI SC SD TN TX UT VA VT WA WI WV WY".split()


def src_us(hist):
    """USA: stazioni ASOS degli aeroporti tramite Iowa Environmental Mesonet (METAR orari, p01m = mm nell'ultima ora)."""
    st, obs = {}, {}
    a = (now - timedelta(hours=73)).strftime("%Y-%m-%dT%H:%MZ")
    b = now.strftime("%Y-%m-%dT%H:%MZ")

    def one(sta):
        net = sta + "_ASOS"
        names = {}
        try:
            for f in J("https://mesonet.agron.iastate.edu/geojson/network/%s.geojson" % net, 60)["features"]:
                names[f["properties"]["sid"]] = f["properties"].get("sname") or f["properties"]["sid"]
        except Exception:
            pass
        txt = None
        for k in range(3):  # IEM a volte risponde 503 sotto carico: riprova
            try:
                txt = get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?" + urllib.parse.urlencode({
                    "network": net, "data": "p01m", "sts": a, "ets": b, "tz": "Etc/UTC", "format": "onlycomma", "latlon": "yes",
                    "missing": "empty", "trace": "0.0001", "report_type": "3"}), timeout=180).decode()
                break
            except Exception as e:
                print("US", sta, "tentativo", k + 1, e)
                time.sleep(10 * (k + 1))
        if txt is None:
            return {}, {}
        s2, o2 = {}, {}
        for r in csv.DictReader(io.StringIO(txt)):
            if r.get("p01m") in (None, ""):
                continue
            sid = r["station"]
            s2[sid] = (float(r["lat"]), float(r["lon"]), (names.get(sid) or sid).title() + " (" + sid + ")")
            t = datetime.strptime(r["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
            o2.setdefault(sid, []).append((t, 60, max(0.0, float(r["p01m"]))))
        return s2, o2

    for s2, o2 in par(one, US_STATES, 4):
        st.update(s2)
        obs.update(o2)
    return st, obs


def src_fr(hist):
    """Météo-France, API "Données Publiques Paquet Observation" (chiave in METEOFRANCE_API_KEY, scade il 29/12/2027).
    Un file per ora con tutte le stazioni; rr1 = mm nell'ora che finisce a validity_time (UTC). Il servizio tiene
    solo 24 h: a ogni giro si rileggono le ultime 6 ore (dati in ritardo) e quelle non ancora lette ("done")."""
    key = os.environ.get("METEOFRANCE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("secret METEOFRANCE_API_KEY mancante o vuoto")
    base = "https://public-api.meteofrance.fr/public/DPPaquetObs/v1"

    def table(path):
        txt = get(base + path, timeout=90, headers={"apikey": key}).decode("utf-8", "replace")
        return list(csv.DictReader(io.StringIO(txt), delimiter=";"))

    names = {r["Id_station"].zfill(8): re.sub(r"_sapc$", "", r["Nom_usuel"], flags=re.I).title() for r in table("/liste-stations")}
    h0 = ts(now) // 3600
    done = {h for h in hist.get("done", []) if h > h0 - 30}
    hours = [h for h in range(h0 - 23, h0 + 1) if h > h0 - 6 or h not in done]

    def one(h):
        try:
            return h, table("/paquet/stations/horaire?format=csv&date=" + iso(datetime.fromtimestamp(h * 3600, UTC)))
        except Exception as e:  # un'ora persa si rilegge al giro successivo
            print("fr", h, type(e).__name__)
            return h, None

    st, obs = {}, {}
    for h, rows in par(one, hours, 4):
        if not rows:
            continue
        done.add(h)
        for r in rows:
            if r.get("rr1") in (None, ""):
                continue
            v = float(r["rr1"])
            t = datetime.strptime(r["validity_time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            if not 0 <= v <= 200 or t.minute:
                continue
            sid = r["geo_id_insee"].zfill(8)
            st[sid] = (float(r["lat"]), float(r["lon"]), names.get(sid, sid))
            obs.setdefault(sid, []).append((t, 60, v))
    if not obs:
        raise RuntimeError("nessuna osservazione oraria letta")
    hist["done"] = sorted(done)
    return st, obs


SOURCES = {"ch": ("MeteoSvizzera", src_ch), "at": ("GeoSphere Austria", src_at), "se": ("SMHI", src_se), "fi": ("FMI", src_fi),
           "dk": ("DMI", src_dk), "be": ("IRM/KMI", src_be), "cz": ("ČHMÚ", src_cz), "pt": ("IPMA", src_pt), "ie": ("Met Éireann", src_ie),
           "si": ("ARSO", src_si), "pl": ("IMGW-PIB", src_pl), "us": ("NOAA ASOS via Iowa Environmental Mesonet", src_us),
           "fr": ("Météo-France", src_fr)}
FINE = {"si", "pl"}  # fonti con solo l'ultimo valore: campioni a 10 minuti nello storico
NOHIST = {"at", "dk", "fi", "be", "us"}  # danno già 72 h a ogni giro: niente file di storico

SUSPENDED = {"si", "pl"}  # sospese il 23/12/2026 (vedi .github/workflows/campionamento.yml)


def run(cc):
    name, fn = SOURCES[cc]
    status = {"updated": iso(now)}
    hist = {"st": {}, "o": {}} if cc in NOHIST else load("data/%s-hist.json" % cc, {"st": {}, "o": {}})
    try:
        st, obs = fn(hist)
    except Exception as e:
        status.update({"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
        fail = allarme(cc, status, e, now) if cc == "fr" else True  # la Francia gira da sola (aemet.yml)
        save("data/%s-status.json" % cc, status)
        print(cc, status)
        return not fail
    for sid, v in st.items():
        hist["st"][sid] = [round(v[0], 5), round(v[1], 5), v[2]]
    recent = {}
    if cc in FINE:  # campioni a 10 minuti in "f"; le ore concluse vengono riassunte in "o" (mm, minuti coperti)
        for sid, rows in obs.items():
            ff = hist.setdefault("f", {}).setdefault(sid, {})
            for end, dur, mm in rows:
                ff[str(ts(end))] = [dur, mm]
        done = ts(now) - 4500  # ore finite da più di 75 minuti
        for sid in list(hist.get("f", {})):
            hh = {}
            for k, (dur, mm) in hist["f"][sid].items():
                h = -(-int(k) // 3600)
                a2 = hh.setdefault(h, [0.0, 0, []])
                a2[0] += mm
                a2[1] += dur
                a2[2].append(k)
            for h, (mm, mins, ks) in hh.items():
                if h * 3600 <= done:
                    hist["o"].setdefault(sid, {})[str(h)] = [round(mm, 2), min(60, mins)]
                    for k in ks:
                        del hist["f"][sid][k]
                else:
                    recent.setdefault(sid, {})[str(h)] = [round(mm, 2), min(60, mins)]
            if not hist["f"][sid]:
                del hist["f"][sid]
        obs = {}
    # storico orario: chiave = ora (epoch/3600) di fine intervallo, valore = [mm, minuti coperti]
    for sid, rows in obs.items():
        acc = {}
        for end, dur, mm in rows:
            h = -(-ts(end) // 3600)  # arrotonda per eccesso all'ora
            a = acc.setdefault(h, {})
            a[ts(end)] = (dur, mm)
        hh = hist["o"].setdefault(sid, {})
        for h, parts in acc.items():
            mins = sum(d for d, _ in parts.values())
            mm = sum(m for _, m in parts.values())
            old = hh.get(str(h))
            if not old or mins >= old[1]:
                hh[str(h)] = [round(mm, 2), min(60, mins)]
    cut = -(-ts(now) // 3600) - 100
    for sid in list(hist["o"]):
        hist["o"][sid] = {k: v for k, v in hist["o"][sid].items() if int(k) > cut}
        if not hist["o"][sid]:
            del hist["o"][sid]
    if cc not in NOHIST:
        save("data/%s-hist.json" % cc, hist)
    out = []
    for sid in set(hist["o"]) | set(recent):
        hh = {**hist["o"].get(sid, {}), **recent.get(sid, {})}
        if sid not in hist["st"]:
            continue
        iv = [(datetime.fromtimestamp(int(h) * 3600, UTC), mins / 60, mm) for h, (mm, mins) in hh.items()]
        # l'ora in corso può essere incompleta: la sua "fine" è l'ultimo dato, non l'ora piena
        s = summarise([(min(e, now), d, mm) for e, d, mm in iv], now)
        if s:
            la, lo, nm = hist["st"][sid]
            out.append({"id": sid, "n": nm, "lat": la, "lon": lo, **s})
    save("data/%s.json" % cc, {"updated": iso(now), "source": name, "maxage": 3, "stations": out})
    status.update({"ok": len(out) > 0, "stations": len(out), "complete72": sum(1 for x in out if x["n72"] >= 60)})
    save("data/%s-status.json" % cc, status)
    print(cc, status)
    return status["ok"]


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--loop":  # campionamento: ripete per N minuti, ogni 5 minuti
        minutes = int(args[1])
        stop = time.time() + minutes * 60
        while True:
            now = datetime.now(timezone.utc)
            for c in args[2:]:
                run(c)
            if time.time() + 300 > stop:
                break
            time.sleep(300)
        sys.exit(0)
    ok = [run(c) for c in (args or [c for c in SOURCES if c not in SUSPENDED])]
    sys.exit(0 if any(ok) else 1)

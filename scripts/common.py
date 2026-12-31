"""Funzioni comuni agli script che scaricano le stazioni."""
import json, os, time, urllib.request, urllib.error
from datetime import datetime, timezone

UA = "Mozilla/5.0 (compatible; will-i-climb/1.0; +https://williclimb.com/)"


def get(url, tries=4, timeout=60, headers=None):
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise
            err = e
        except Exception as e:
            err = e
        time.sleep(5 * (i + 1))
    raise err


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def archive_put(path, day, values):
    """Archivio giornaliero: values = {id: mm}. Aggiunge/aggiorna il giorno nel file mensile
    {"ids": [...], "days": {"AAAA-MM-GG": [mm o null, nell'ordine di ids]}}."""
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


def allarme(cc, status, err, now, ore=6, ogni=24):
    """Dice se un errore deve far fallire il giro (e quindi mandare la mail di GitHub).
    Sì subito se il problema è la chiave o l'indirizzo (401, 403, 404, secret mancante); altrimenti solo se
    l'ultimo data/<cc>.json buono ha almeno `ore` ore, e poi al massimo una volta ogni `ogni` ore.
    Da chiamare prima di salvare lo stato: vi annota l'ora dell'ultimo avviso ("alert")."""
    last = load("data/%s.json" % cc, {}).get("updated")
    prev = load("data/%s-status.json" % cc, {}).get("alert")
    age = lambda s: (now - parse(s)).total_seconds() / 3600 if s else 1e9
    urgent = getattr(err, "code", None) in (401, 403, 404) or any(x in str(err) for x in ("secret", "AEMET: 401", "AEMET: 403"))
    fail = (urgent or age(last) >= ore) and age(prev) >= ogni
    if fail or prev:
        status["alert"] = iso(now) if fail else prev
    print("%s: %s, ultimo dato buono %s%s" % (cc, "avviso" if fail else "errore senza avviso", last, " (problema di accesso)" if urgent else ""))
    return fail


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def summarise(intervals, now):
    """intervals: lista di (fine, durata_ore, mm), non sovrapposti.
    Restituisce i totali 24/48/72 h, ore dall'ultima pioggia, età dell'ultimo dato e ore coperte nelle 72 h."""
    rows = [((now - end).total_seconds() / 3600, dur, mm) for end, dur, mm in intervals]
    rows = [r for r in rows if r[0] >= -0.5]
    if not rows:
        return None
    s = lambda h: round(sum(mm for a, d, mm in rows if a < h), 1)
    wet = [a for a, d, mm in rows if mm >= 0.2]
    return {"r24": s(24), "r48": s(48), "r72": s(72),
            "since": round(max(0, min(wet)), 1) if wet else None,
            "age": round(max(0, min(a for a, d, mm in rows)), 1),
            "n24": round(sum(min(d, max(0, 24 - a)) for a, d, mm in rows if a < 24)),
            "n72": round(sum(min(d, max(0, 72 - a)) for a, d, mm in rows if a < 72))}


def au_intervals(hist, sid):
    """Australia: intervalli (fine, ore, mm) ricostruiti dalle istantanee del cumulato 'dalle 9'."""
    snaps = sorted(hist["snap"].get(sid, {}).items())
    days = hist["day"].get(sid, {})
    iv = []
    for (ta, (sa, va)), (tb, (sb, vb)) in zip(snaps, snaps[1:]):
        a, b = parse(ta), parse(tb)
        if sa == sb:
            inc = vb - va
        elif sb in days:
            inc = max(0.0, days[sb] - va) + vb
        else:
            continue
        if inc >= 0:
            iv.append((b, (b - a).total_seconds() / 3600, round(inc, 1)))
    return iv


def ar_intervals(obs):
    """Argentina: periodi SYNOP non sovrapposti, preferendo i più brevi."""
    from datetime import timedelta
    acc, taken = [], []
    for end, d, mm in sorted(((parse(k), d, mm) for k, (d, mm) in obs.items()), key=lambda x: x[1]):
        start = end - timedelta(hours=d)
        if all(end <= s0 or start >= e0 for s0, e0 in taken):
            taken.append((start, end))
            acc.append((end, d, mm))
    return acc


def es_intervals(obs):
    """Spagna: valori orari, chiave = ora di fine (YYYY-MM-DDTHH)."""
    return [(parse(k + ":00:00"), 1.0, v) for k, v in obs.items()]

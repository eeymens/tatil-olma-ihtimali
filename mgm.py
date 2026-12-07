"""MGM MeteoUYARI uyarıları.

MGM'nin web sitesi uyarı haritasını servis.mgm.gov.tr üzerindeki JSON uç
noktalarından çiziyor. Bu JSON'un şeması resmi olarak belgelenmemiş, bu yüzden
parser şemaya bağlı değil: JSON ağacını gezip Kocaeli'yi işaret eden değerleri
(il/ilçe kodları 941xx ya da "Kocaeli" metni) arar, bunların altında durduğu
renk anahtarından (yellow/orange/red ya da sarı/turuncu/kırmızı) seviyeyi,
aynı uyarı öğesindeki metinlerden de hadise türünü çıkarır.

Test modu (python watcher.py --test) ham yanıtın bir özetini raporlar; şema
farklı çıkarsa oradan görülür.
"""
import json
import re

from common import http_get, log, normalize

LEVELS = {"yellow": 1, "sari": 1, "orange": 2, "turuncu": 2, "red": 3, "kirmizi": 3}
LEVEL_NAMES = {1: "🟡 Sarı", 2: "🟠 Turuncu", 3: "🔴 Kırmızı"}
HAZARDS = {
    "kar": ["kar", "snow"],
    "buzlanma": ["buz", "buzlanma", "don", "ice", "frost", "icing"],
    "soğuk": ["soguk", "cold", "low temperature"],
    "rüzgar": ["ruzgar", "firtina", "wind", "storm"],
    "yağış": ["yagmur", "saganak", "yagis", "rain", "thunder", "gokgurultu"],
    "çığ": ["cig", "avalanche"],
    "sis": ["sis", "fog"],
}
WINTER_HAZARDS = {"kar", "buzlanma", "soğuk", "çığ"}
TIME_KEYS = ("begin", "end", "start", "baslangic", "bitis", "onset", "expires",
             "validfrom", "validto")


def _walk(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, path + (str(k),))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, path + (str(i),))
    else:
        yield path, obj


def _is_target(value, codes: range, il_adi: str) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value in codes
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            return int(s) in codes
        return il_adi in normalize(s)
    return False


def _hazards_in(text: str) -> set[str]:
    """Kelime bazlı: "kar" sadece tam kelime ("Sakarya", "Karabük" eşleşmez);
    4+ harfli kelimeler önek olarak da eşleşir ("rüzgarlı", "yağmurlu")."""
    toks = re.findall(r"[a-z]+", normalize(text))
    def hit(w: str) -> bool:
        parts = w.split()
        if len(parts) > 1:
            return w in " ".join(toks)
        return any(t == w or (len(w) >= 4 and t.startswith(w)) for t in toks)
    return {name for name, words in HAZARDS.items() if any(hit(w) for w in words)}


def _items(data):
    """Üst seviyedeki uyarı öğeleri: liste ise elemanları, dict ise değerleri."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("alerts", "data", "items", "uyarilar", "result"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data]
    return []


def parse_alerts(data, il_kodu: int, il_adi: str) -> list[dict]:
    codes = range(il_kodu * 100 + 90000, il_kodu * 100 + 90100)  # 41 -> 94100..94199
    il_norm = normalize(il_adi)
    out = []
    for idx, item in enumerate(_items(data)):
        leaves = list(_walk(item))
        level, hazards = 0, set()
        for path, val in leaves:
            if not _is_target(val, codes, il_norm):
                continue
            lv = max((LEVELS.get(normalize(p), 0) for p in path), default=0)
            if not lv:
                continue
            level = max(level, lv)
            color_keys = {normalize(p) for p in path if normalize(p) in LEVELS}
            # aynı renk anahtarı altındaki metinler -> hadise (ör. weather.orange = ["kar"])
            for p2, v2 in leaves:
                if isinstance(v2, str) and color_keys & {normalize(x) for x in p2}:
                    hazards |= _hazards_in(v2)
        if not level:
            continue
        if not hazards:
            hazards = set().union(*(_hazards_in(v) for _, v in leaves if isinstance(v, str)))
        times = {p[-1].lower(): v for p, v in leaves
                 if p and p[-1].lower() in TIME_KEYS and isinstance(v, str)}
        out.append({
            "level": level,
            "hazards": sorted(hazards) or ["bilinmiyor"],
            "begin": times.get("begin") or times.get("start") or times.get("baslangic")
                     or times.get("onset") or times.get("validfrom"),
            "end": times.get("end") or times.get("bitis") or times.get("expires")
                   or times.get("validto"),
            "index": idx,
        })
    return out


def fetch_day(which: str, cfg: dict) -> tuple[list[dict], str]:
    """which: 'bugun' | 'yarin'. (uyarılar, ham yanıt özeti) döner. Hata fırlatabilir."""
    m = cfg["mgm"]
    url = m["url_" + which]
    r = http_get(url, timeout=20, retries=1,
                 headers={"Origin": m["origin"], "Referer": m["origin"] + "/"})
    data = r.json()
    alerts = parse_alerts(data, m["il_kodu"], m["il_adi"])
    summary = json.dumps(data, ensure_ascii=False)[:400]
    return alerts, summary


def summarize(alerts: list[dict]) -> dict:
    """Bir günün uyarılarından skor için özet: en yüksek seviye ve kış hadisesi var mı."""
    if not alerts:
        return {"level": 0, "winter": False, "hazards": []}
    level = max(a["level"] for a in alerts)
    hazards = sorted({h for a in alerts for h in a["hazards"]})
    return {"level": level, "winter": bool(WINTER_HAZARDS & set(hazards)),
            "hazards": hazards}


def tomorrow_summary(cfg: dict, which: str = "yarin") -> dict | None:
    """Akşam tahmini için hedef günün uyarı özeti. Erişilemezse None (skor bu bileşensiz hesaplanır)."""
    try:
        alerts, _ = fetch_day(which, cfg)
        return summarize(alerts)
    except Exception as e:  # noqa: BLE001
        log.warning("MGM uyarıları alınamadı: %s", e)
        return None


def should_notify(alert: dict, cfg: dict) -> bool:
    m = cfg["mgm"]
    if WINTER_HAZARDS & set(alert["hazards"]):
        return alert["level"] >= m["kis_hadisesi_min_seviye"]
    return alert["level"] >= m["diger_hadise_min_seviye"]


def alert_key(day: str, alert: dict) -> str:
    return f"{day}|{alert['level']}|{','.join(alert['hazards'])}"


def format_alert(alert: dict, day_label: str) -> str:
    hz = ", ".join(alert["hazards"])
    zaman = ""
    if alert.get("begin") and alert.get("end"):
        zaman = f"\n🕒 {alert['begin'][:16].replace('T', ' ')} → {alert['end'][:16].replace('T', ' ')}"
    return (f"⚠️ <b>MGM {LEVEL_NAMES[alert['level']]} uyarı</b> · Kocaeli · {day_label}\n"
            f"Hadise: {hz}{zaman}")

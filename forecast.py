"""Akşam tahmini: Open-Meteo + MGM uyarısı -> tatil ihtimali, veri kaydı ve oyun anketi.

Kullanım:
    python forecast.py          # normal: mesaj + history.csv kaydı + grup anketi
    python forecast.py --test   # TEST etiketli mesaj + örnek anket, hiçbir şey kaydetmez
"""
import argparse
import sys
from datetime import timedelta

import game
import history
import komsu
import mgm
import model
from common import (http_get, is_school_day, load_config, log, now_tr, send_telegram,
                    tarih_str)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


HOURLY = "temperature_2m,precipitation,snowfall,wind_speed_10m,wind_gusts_10m"
DAILY = "snowfall_sum,precipitation_sum,temperature_2m_min,temperature_2m_max"


def points(cfg: dict) -> list[dict]:
    k = cfg["konum"]
    return k.get("noktalar") or [{"ad": k["ad"], "enlem": k["enlem"], "boylam": k["boylam"]}]


def fetch_weather(cfg: dict, url: str = OPEN_METEO_URL, **extra) -> list[dict]:
    """Tüm noktalar için tek istekte veri çeker; nokta başına bir yanıt listesi döner."""
    pts = points(cfg)
    params = {
        "latitude": ",".join(str(p["enlem"]) for p in pts),
        "longitude": ",".join(str(p["boylam"]) for p in pts),
        "timezone": cfg["konum"]["saat_dilimi"],
        "daily": DAILY, "hourly": HOURLY, "wind_speed_unit": "kmh",
        **({"forecast_days": 3} if not extra else extra),
    }
    # 429 gelirse ~10+20+40+60 sn daha dener (iş zaman aşımı 6 dk, sığıyor).
    data = http_get(url, params=params, timeout=30, retries=4, backoff=10, max_wait=60).json()
    return data if isinstance(data, list) else [data]


def worst_case(per_point: list[dict], names: list[str]) -> dict:
    """Valilik il geneli için karar veriyor: her özellikte en kötü ilçeyi al."""
    agg = dict(per_point[0])
    for k in ("snow_cm", "precip_mm", "tmax", "night_precip_mm", "night_icy_mm",
              "night_snow_cm", "night_wind_max", "night_gust_max"):
        agg[k] = max(w[k] for w in per_point)
    for k in ("tmin", "night_tmin"):
        agg[k] = min(w[k] for w in per_point)
    i = max(range(len(per_point)), key=lambda j: per_point[j]["snow_cm"])
    agg["kar_nokta"] = names[i]
    agg["izmit_snow_cm"] = per_point[0]["snow_cm"]
    # Sıcaklıklar da en soğuk ilçeden geliyor; mesajda hangi ilçe olduğu ve İzmit'in
    # kendi değeri görünsün. Yoksa "gece -1°" İzmit'in tahmini sanılıyor (Aralık 2026).
    j = min(range(len(per_point)), key=lambda k: per_point[k]["night_tmin"])
    agg["soguk_nokta"] = names[j]
    agg["izmit_night_tmin"] = per_point[0]["night_tmin"]
    j = min(range(len(per_point)), key=lambda k: per_point[k]["tmin"])
    agg["tmin_nokta"] = names[j]
    agg["izmit_tmin"] = per_point[0]["tmin"]
    agg["nokta_gece_min"] = {n: w["night_tmin"] for n, w in zip(names, per_point)}
    return agg


def deg(x: float) -> str:
    """Sıcaklık metni, bir ondalık: -0.6 "-1" diye yuvarlanmasın, "-0.0" da çıkmasın."""
    t = f"{x:.1f}"
    return "0.0" if t == "-0.0" else t


def _yer(w: dict, nokta_key: str, izmit_key: str) -> str:
    """'(Kandıra; İzmit 2.4°)' gibi ek; en soğuk yer İzmit'se ya da bilgi yoksa boş."""
    n = w.get(nokta_key)
    if not n or n == "İzmit" or w.get(izmit_key) is None:
        return ""
    return f" ({n}; İzmit {deg(w[izmit_key])}°)"


def _num(x, default=0.0) -> float:
    return default if x is None else float(x)


def extract_day(data: dict, day: str, night_start: int, night_end: int,
                icy_temp: float = 0.5) -> dict:
    """Belirli bir gün (YYYY-MM-DD) için günlük + gece (saat aralığı) özelliklerini çıkarır."""
    d = data["daily"]
    try:
        i = d["time"].index(day)
    except ValueError:
        raise RuntimeError(f"Open-Meteo yanıtında {day} yok: {d.get('time')}")

    h = data["hourly"]
    night = [j for j, ts in enumerate(h["time"])
             if ts[:10] == day and night_start <= int(ts[11:13]) < night_end]
    if not night:
        raise RuntimeError(f"{day} için gece saatleri bulunamadı")

    temps = [_num(h["temperature_2m"][j], 99) for j in night]
    precs = [_num(h["precipitation"][j]) for j in night]
    return {
        "date": day,
        "snow_cm": _num(d["snowfall_sum"][i]),
        "precip_mm": _num(d["precipitation_sum"][i]),
        "tmin": _num(d["temperature_2m_min"][i]),
        "tmax": _num(d["temperature_2m_max"][i]),
        "night_tmin": min(temps),
        "night_precip_mm": sum(precs),
        "night_icy_mm": sum(p for t, p in zip(temps, precs) if t <= icy_temp),
        "night_snow_cm": sum(_num(h["snowfall"][j]) for j in night),
        "night_wind_max": max(_num(h["wind_speed_10m"][j]) for j in night),
        "night_gust_max": max(_num(h["wind_gusts_10m"][j]) for j in night),
    }


def ramp(value: float, start: float, full: float) -> float:
    """start'ta 0, full'de 1 olan doğrusal rampa (ters yönlü de çalışır)."""
    if full == start:
        return 1.0 if value >= full else 0.0
    return max(0.0, min(1.0, (value - start) / (full - start)))


def score(w: dict, cfg: dict) -> tuple[int, dict]:
    e = cfg["tahmin"]["esikler"]
    a = dict(cfg["tahmin"]["agirliklar"])
    lv = w.get("uyari_seviye")
    comps = {
        "kar": ramp(w["snow_cm"], e["kar_cm_baslangic"], e["kar_cm_tam"]),
        "buzlanma": ramp(w["night_icy_mm"], e["buzlanma_mm_baslangic"], e["buzlanma_mm_tam"]),
        "don": ramp(w["night_tmin"], e["don_c_baslangic"], e["don_c_tam"]),
        "ruzgar": ramp(w["night_gust_max"], e["ruzgar_hamle_kmh_baslangic"],
                       e["ruzgar_hamle_kmh_tam"]),
        "yagis": ramp(w["precip_mm"], e["yagis_mm_baslangic"], e["yagis_mm_tam"]),
    }
    if "soguk_yagis" in a:
        # Kocaeli'de tatillerin çoğu "kar" değil, gündüz bile soğuk + yağışlı günler:
        # tmax düştükçe ve yağış arttıkça puan artar, ikisi birlikte olmalı (çarpım).
        comps["soguk_yagis"] = (
            ramp(w["tmax"], e["soguk_yagis_tmax_baslangic"], e["soguk_yagis_tmax_tam"])
            * ramp(w["precip_mm"], e["soguk_yagis_mm_baslangic"], e["soguk_yagis_mm_tam"]))
    if lv is None:
        a.pop("uyari", None)  # MGM'ye ulaşılamadıysa bu bileşeni hesaptan çıkar
    else:
        comps["uyari"] = e["uyari_puanlari"][str(lv)] * (1.0 if w.get("uyari_kis") else 0.6)
    total_w = sum(a[k] for k in comps) or 1.0
    contrib = {k: a[k] * comps[k] / total_w for k in comps}
    pct = round(sum(contrib.values()) * 100)
    # MGM kış uyarısı (kar/buzlanma/soğuk) verdiyse ihtimal bunun altına inmesin:
    # 7 Aralık 2026'da model %8 derken valilik MGM'nin kar uyarısıyla tatil etti.
    # Kış dışı uyarı (sağanak/fırtına) için daha düşük bir taban: 15-16 Ekim 2026'da
    # turuncu sağanak uyarısıyla il geneli tatil oldu.
    if lv:
        key = "kis_uyarisi_taban_pct" if w.get("uyari_kis") else "diger_uyari_taban_pct"
        floor = cfg["tahmin"].get(key, {}).get(str(lv), 0)
        if floor > pct:
            contrib["uyari"] += (floor - pct) / 100
            pct = floor
    return pct, contrib


def reason(w: dict, pct: int, contrib: dict) -> str:
    top = [k for k, v in sorted(contrib.items(), key=lambda kv: -kv[1]) if v > 0.01][:2]
    if not top:
        return "Kar, don, buzlanma ya da fırtına riski görünmüyor; normal bir okul günü bekleniyor."
    if top == ["don"] and pct < 10:
        # Don rampası +2°C'de başlıyor, Aralık'ta hemen her gece birazcık puan veriyor.
        # Tek sebep buysa "gece -1°C'ye düşüyor" diye tatil sebebi gibi yazma.
        yer = w.get("soguk_nokta") or "en soğuk ilçe"
        return (f"Kar ya da yağış yok; sadece gece {yer} civarında hafif soğuk "
                f"({deg(w['night_tmin'])}°C). Normal bir okul günü bekleniyor.")
    parca = {
        "soguk_yagis": (f"gündüz en sıcak ilçe bile {w['tmax']:.0f}°C'de kalıyor ve "
                        f"{w['precip_mm']:.0f} mm yağış var"),
        "kar": f"{w['snow_cm']:.1f} cm kar bekleniyor",
        "buzlanma": f"gece sıfırın altında {w['night_icy_mm']:.1f} mm yağış buzlanma riski yaratıyor",
        "don": (f"gece sıcaklık {w.get('soguk_nokta') or 'en soğuk ilçede'} civarında "
                f"{deg(w['night_tmin'])}°C'ye düşüyor"),
        "ruzgar": f"rüzgar hamleleri {w['night_gust_max']:.0f} km/s'e çıkıyor",
        "yagis": f"toplam {w['precip_mm']:.0f} mm yoğun yağış var",
        "uyari": f"MGM {mgm.LEVEL_NAMES.get(w.get('uyari_seviye'), '').split(' ')[-1].lower()} uyarı verdi",
    }
    metin = " ve ".join(parca[k] for k in top)
    son = ("valilik kararı için ciddi bir aday." if pct >= 60 else
           "sınırda, akşam duyuruları takipte." if pct >= 30 else
           "yine de tatil için zayıf.")
    return f"{metin[0].upper()}{metin[1:]}; {son}"


def target_date(now):
    """Normalde yarın. GitHub zamanlaması gecikip iş gece yarısından sonra çalışırsa
    (6 Aralık'ta 20:00 işi 02:09'da çalıştı) hedef yine aynı okul günü, yani bugün olsun."""
    return now.date() if now.hour < 12 else (now + timedelta(days=1)).date()


def compute(cfg: dict) -> dict:
    """Yarın için tüm hesap. Hata fırlatabilir (hava verisi yoksa)."""
    tomorrow = target_date(now_tr())
    t = cfg["tahmin"]
    per = [extract_day(d, tomorrow.isoformat(), t["gece_baslangic_saat"], t["gece_bitis_saat"],
                       t["esikler"]["buzlanma_sicaklik_c"]) for d in fetch_weather(cfg)]
    w = worst_case(per, [p["ad"] for p in points(cfg)])
    log.info("Gece 00-08 en düşük, ilçe bazında: %s", w["nokta_gece_min"])
    ms = mgm.tomorrow_summary(cfg, "bugun" if tomorrow == now_tr().date() else "yarin")
    w["uyari_seviye"] = None if ms is None else ms["level"]
    w["uyari_kis"] = None if ms is None else bool(ms["winter"])
    w["uyari_hadise"] = ", ".join(ms["hazards"]) if ms else ""
    pct, contrib = score(w, cfg)
    m = model.predict(w)
    return {"date": tomorrow, "w": w, "pct": pct, "contrib": contrib,
            "model": m, "school_day": is_school_day(tomorrow, cfg)}


def is_quiet(res: dict, cfg: dict) -> bool:
    """Ekim/Nisan gibi kış dışı aylarda ihtimal düşükse grubu her akşam rahatsız etme.
    Önceden ilan edilmiş çok günlü tatil varsa sessiz kalınmaz (anket yok mesajı gitsin)."""
    t = cfg["tahmin"]
    if res["date"].month not in t.get("sessiz_aylar", []):
        return False
    tb = game.load().get("tatil_bitis")
    if tb and res["date"].isoformat() <= tb:
        return False
    p, _ = bot_vote(res)
    return max(p, res["pct"]) < t.get("sessiz_esik_pct", 0)


def bot_vote(res: dict) -> tuple[int, int]:
    """Botun oyundaki tahmini: model kurallardan iyi ve yeterli tatil görmüşse model,
    değilse kural yüzdesi."""
    m = res["model"]
    p = m["pct"] if m and m.get("oynar") else res["pct"]
    # Akşamdan sonra komşu il il geneli tatil ettiyse güncellenmiş ihtimal geçerli (komsu.py)
    g = komsu.current_pct(res["date"]) if res.get("date") else None
    if g is not None:
        p = g
    return p, int(p >= 50)


def build_message(res: dict, cfg: dict, test: bool) -> str:
    w, pct, d = res["w"], res["pct"], res["date"]
    tarih = tarih_str(d) + ("" if res["school_day"] else " (okul yok)")
    gun = "Bugün" if d == now_tr().date() else "Yarın"
    emoji = "❄️" if w["snow_cm"] > 0 else ("🧊" if w["night_tmin"] <= 0 else "🌥️")
    bar = "█" * (pct // 10) + "░" * (10 - pct // 10)
    lines = ["🧪 <b>TEST</b> (gerçek veri)"] if test else []
    lines += [
        f"{emoji} <b>{gun}: {tarih}</b> · Kocaeli ({len(points(cfg))} ilçe, en kötü değerler)",
        (f"Kar: {w['snow_cm']:.1f} cm" + (f" (en çok {w['kar_nokta']}; İzmit {w['izmit_snow_cm']:.1f})"
          if w.get("kar_nokta") and w["snow_cm"] > 0 and w["kar_nokta"] != "İzmit" else "")
         + f" · Yağış: {w['precip_mm']:.1f} mm"),
        f"Sıcaklık: {deg(w['tmin'])}°{_yer(w, 'tmin_nokta', 'izmit_tmin')} / {w['tmax']:.0f}°",
        f"Gece 00–08: min {deg(w['night_tmin'])}°{_yer(w, 'soguk_nokta', 'izmit_night_tmin')}, "
        f"rüzgar {w['night_wind_max']:.0f} km/s (hamle {w['night_gust_max']:.0f})",
    ]
    if w["uyari_seviye"]:
        lines.append(f"MGM: {mgm.LEVEL_NAMES[w['uyari_seviye']]} uyarı ({w['uyari_hadise']})")
    elif w["uyari_seviye"] is None:
        lines.append("MGM: uyarılara ulaşılamadı")
    lines += ["", f"🎲 <b>Tatil ihtimali: %{pct}</b>  {bar}", reason(w, pct, res["contrib"])]
    g = komsu.current_pct(d)
    if g is not None:
        lines.append(f"📢 Komşu il kararıyla güncel ihtimal: <b>%{g}</b>")
    m = res["model"]
    if m:
        lines.append(f"🤖 Öğrenen model: %{m['pct']} ({m['n']} günlük veriyle"
                     f"{', kurallardan daha isabetli' if m.get('daha_iyi') else ''})")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()
    cfg = load_config()

    # GitHub'ın kendi zamanlayıcısı ve cron-job.org aynı akşam ikisi de tetikleyebilir:
    # aynı hedef gün için ikinci kez mesaj atma. Hava verisinden önce bakılıyor ki ikinci iş
    # Open-Meteo'nun günlük sınırına takılıp boşuna hata vermesin (22 Aralık 2026, 02:15).
    hedef = target_date(now_tr()).isoformat()
    if not args.test and game.load().get("son_tahmin") == hedef:
        log.info("%s için akşam tahmini zaten gönderilmiş, atlanıyor.", hedef)
        return 0

    try:
        res = compute(cfg)
    except Exception as e:  # noqa: BLE001
        log.exception("Hava verisi alınamadı")
        send_telegram(f"⚠️ Akşam tahmini alınamadı: {type(e).__name__}: {e}")
        return 1

    log.info("Yarın %s -> %%%d %s", res["date"], res["pct"], res["contrib"])
    msg = build_message(res, cfg, args.test)
    print(msg)
    quiet = is_quiet(res, cfg) and not args.test
    if quiet:
        log.info("Sessiz ay ve ihtimal düşük (%%%d): mesaj/anket yok, sadece kayıt.", res["pct"])
    else:
        send_telegram(msg)

    if args.test:
        game.send_test_poll(res, cfg)
        return 0

    if res["school_day"]:
        history.upsert(res)
        if not quiet:
            game.on_forecast(res, cfg)
    st = game.load()
    st["son_tahmin"] = res["date"].isoformat()
    game.save(st)
    return 0


if __name__ == "__main__":
    sys.exit(main())

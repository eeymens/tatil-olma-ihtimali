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
import mgm
import model
from common import (http_get, is_school_day, load_config, log, now_tr, send_telegram,
                    tarih_str)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


def fetch_weather(cfg: dict) -> dict:
    k = cfg["konum"]
    params = {
        "latitude": k["enlem"], "longitude": k["boylam"], "timezone": k["saat_dilimi"],
        "forecast_days": 3,
        "daily": "snowfall_sum,precipitation_sum,temperature_2m_min,temperature_2m_max",
        "hourly": "temperature_2m,precipitation,snowfall,wind_speed_10m,wind_gusts_10m",
        "wind_speed_unit": "kmh",
    }
    return http_get(OPEN_METEO_URL, params=params, timeout=30).json()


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
    if lv is None:
        a.pop("uyari", None)  # MGM'ye ulaşılamadıysa bu bileşeni hesaptan çıkar
    else:
        comps["uyari"] = e["uyari_puanlari"][str(lv)] * (1.0 if w.get("uyari_kis") else 0.6)
    total_w = sum(a[k] for k in comps) or 1.0
    contrib = {k: a[k] * comps[k] / total_w for k in comps}
    return round(sum(contrib.values()) * 100), contrib


def reason(w: dict, pct: int, contrib: dict) -> str:
    top = [k for k, v in sorted(contrib.items(), key=lambda kv: -kv[1]) if v > 0.01][:2]
    if not top:
        return "Kar, don veya buzlanma riski görünmüyor; normal bir okul günü bekleniyor."
    parca = {
        "kar": f"{w['snow_cm']:.1f} cm kar bekleniyor",
        "buzlanma": f"gece sıfırın altında {w['night_icy_mm']:.1f} mm yağış buzlanma riski yaratıyor",
        "don": f"gece sıcaklık {w['night_tmin']:.0f}°C'ye düşüyor",
        "ruzgar": f"rüzgar hamleleri {w['night_gust_max']:.0f} km/s'e çıkıyor",
        "yagis": f"toplam {w['precip_mm']:.0f} mm yoğun yağış var",
        "uyari": f"MGM {mgm.LEVEL_NAMES.get(w.get('uyari_seviye'), '').split(' ')[-1].lower()} uyarı verdi",
    }
    metin = " ve ".join(parca[k] for k in top)
    son = ("valilik kararı için ciddi bir aday." if pct >= 60 else
           "sınırda, akşam duyuruları takipte." if pct >= 30 else
           "yine de tatil için zayıf.")
    return f"{metin[0].upper()}{metin[1:]}; {son}"


def compute(cfg: dict) -> dict:
    """Yarın için tüm hesap. Hata fırlatabilir (hava verisi yoksa)."""
    tomorrow = (now_tr() + timedelta(days=1)).date()
    t = cfg["tahmin"]
    w = extract_day(fetch_weather(cfg), tomorrow.isoformat(), t["gece_baslangic_saat"],
                    t["gece_bitis_saat"], t["esikler"]["buzlanma_sicaklik_c"])
    ms = mgm.tomorrow_summary(cfg)
    w["uyari_seviye"] = None if ms is None else ms["level"]
    w["uyari_kis"] = bool(ms and ms["winter"])
    w["uyari_hadise"] = ", ".join(ms["hazards"]) if ms else ""
    pct, contrib = score(w, cfg)
    m = model.predict(w)
    return {"date": tomorrow, "w": w, "pct": pct, "contrib": contrib,
            "model": m, "school_day": is_school_day(tomorrow, cfg)}


def bot_vote(res: dict) -> tuple[int, int]:
    """Botun oyundaki tahmini: model kurallardan iyiyse model, değilse kural yüzdesi."""
    m = res["model"]
    p = m["pct"] if m and m.get("daha_iyi") else res["pct"]
    return p, int(p >= 50)


def build_message(res: dict, cfg: dict, test: bool) -> str:
    w, pct, d = res["w"], res["pct"], res["date"]
    tarih = tarih_str(d) + ("" if res["school_day"] else " (okul yok)")
    emoji = "❄️" if w["snow_cm"] > 0 else ("🧊" if w["night_tmin"] <= 0 else "🌥️")
    bar = "█" * (pct // 10) + "░" * (10 - pct // 10)
    lines = ["🧪 <b>TEST</b> (gerçek veri)"] if test else []
    lines += [
        f"{emoji} <b>Yarın: {tarih}</b> · {cfg['konum']['ad']}",
        f"Kar: {w['snow_cm']:.1f} cm · Yağış: {w['precip_mm']:.1f} mm",
        f"Sıcaklık: {w['tmin']:.0f}° / {w['tmax']:.0f}°",
        f"Gece 00–08: min {w['night_tmin']:.0f}°, rüzgar {w['night_wind_max']:.0f} km/s "
        f"(hamle {w['night_gust_max']:.0f})",
    ]
    if w["uyari_seviye"]:
        lines.append(f"MGM: {mgm.LEVEL_NAMES[w['uyari_seviye']]} uyarı ({w['uyari_hadise']})")
    elif w["uyari_seviye"] is None:
        lines.append("MGM: uyarılara ulaşılamadı")
    lines += ["", f"🎲 <b>Tatil ihtimali: %{pct}</b>  {bar}", reason(w, pct, res["contrib"])]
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

    try:
        res = compute(cfg)
    except Exception as e:  # noqa: BLE001
        log.exception("Hava verisi alınamadı")
        send_telegram(f"⚠️ Akşam tahmini alınamadı: {type(e).__name__}: {e}")
        return 1

    log.info("Yarın %s -> %%%d %s", res["date"], res["pct"], res["contrib"])
    msg = build_message(res, cfg, args.test)
    print(msg)
    send_telegram(msg)

    if args.test:
        game.send_test_poll(res, cfg)
        return 0

    if res["school_day"]:
        history.upsert(res)
        game.on_forecast(res, cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())

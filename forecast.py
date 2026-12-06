"""Akşam tahmini: Open-Meteo'dan yarının verisini çekip tatil ihtimali hesaplar.

Kullanım:
    python forecast.py          # normal çalışma
    python forecast.py --test   # mesajın başına TEST etiketi ekler
"""
import argparse
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from common import http_get, load_config, log, send_telegram

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
         "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def fetch_weather(cfg: dict) -> dict:
    k = cfg["konum"]
    params = {
        "latitude": k["enlem"],
        "longitude": k["boylam"],
        "timezone": k["saat_dilimi"],
        "forecast_days": 3,
        "daily": "snowfall_sum,precipitation_sum,temperature_2m_min,temperature_2m_max",
        "hourly": "temperature_2m,precipitation,snowfall,wind_speed_10m,wind_gusts_10m",
        "wind_speed_unit": "kmh",
    }
    return http_get(OPEN_METEO_URL, params=params, timeout=30).json()


def _num(x, default=0.0) -> float:
    return default if x is None else float(x)


def extract_day(data: dict, day: str, night_start: int, night_end: int) -> dict:
    """Belirli bir gün (YYYY-MM-DD) için günlük + gece (saat aralığı) özetini çıkarır."""
    d = data["daily"]
    try:
        i = d["time"].index(day)
    except ValueError:
        raise RuntimeError(f"Open-Meteo yanıtında {day} yok: {d.get('time')}")

    h = data["hourly"]
    night = []
    for j, ts in enumerate(h["time"]):  # "2026-12-07T03:00"
        if ts[:10] == day and night_start <= int(ts[11:13]) < night_end:
            night.append(j)
    if not night:
        raise RuntimeError(f"{day} için gece saatleri bulunamadı")

    temps = [_num(h["temperature_2m"][j], 99) for j in night]
    return {
        "date": day,
        "snow_cm": _num(d["snowfall_sum"][i]),
        "precip_mm": _num(d["precipitation_sum"][i]),
        "tmin": _num(d["temperature_2m_min"][i]),
        "tmax": _num(d["temperature_2m_max"][i]),
        "night_tmin": min(temps),
        "night_tmax": max(temps),
        "night_precip_mm": sum(_num(h["precipitation"][j]) for j in night),
        "night_snow_cm": sum(_num(h["snowfall"][j]) for j in night),
        "night_wind_max": max(_num(h["wind_speed_10m"][j]) for j in night),
        "night_gust_max": max(_num(h["wind_gusts_10m"][j]) for j in night),
        # sıcaklık eşiğinin altındaki saatlerde düşen yağış -> buzlanma göstergesi
        "_night_hours": [
            (_num(h["temperature_2m"][j], 99), _num(h["precipitation"][j])) for j in night
        ],
    }


def ramp(value: float, start: float, full: float) -> float:
    """start'ta 0, full'de 1 olan doğrusal rampa (ters yönlü de çalışır)."""
    if full == start:
        return 1.0 if value >= full else 0.0
    t = (value - start) / (full - start)
    return max(0.0, min(1.0, t))


def score(w: dict, cfg: dict) -> tuple[int, dict]:
    e = cfg["tahmin"]["esikler"]
    a = cfg["tahmin"]["agirliklar"]

    icy_mm = sum(p for t, p in w["_night_hours"] if t <= e["buzlanma_sicaklik_c"])
    w["night_icy_mm"] = icy_mm

    comps = {
        "kar": ramp(w["snow_cm"], e["kar_cm_baslangic"], e["kar_cm_tam"]),
        "buzlanma": ramp(icy_mm, e["buzlanma_mm_baslangic"], e["buzlanma_mm_tam"]),
        "don": ramp(w["night_tmin"], e["don_c_baslangic"], e["don_c_tam"]),
        "ruzgar": ramp(w["night_gust_max"], e["ruzgar_hamle_kmh_baslangic"],
                       e["ruzgar_hamle_kmh_tam"]),
        "yagis": ramp(w["precip_mm"], e["yagis_mm_baslangic"], e["yagis_mm_tam"]),
    }
    total_w = sum(a.values()) or 1.0
    raw = sum(a[k] * comps[k] for k in comps) / total_w
    contrib = {k: a[k] * comps[k] / total_w for k in comps}
    return round(raw * 100), contrib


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
    }
    metin = " ve ".join(parca[k] for k in top)
    if pct >= 60:
        son = "valilik kararı için ciddi bir aday."
    elif pct >= 30:
        son = "sınırda, akşam duyuruları takipte."
    else:
        son = "yine de tatil için zayıf."
    return f"{metin[0].upper()}{metin[1:]}; {son}"


def build_message(w: dict, pct: int, contrib: dict, cfg: dict, test: bool) -> str:
    d = datetime.strptime(w["date"], "%Y-%m-%d")
    tarih = f"{d.day} {AYLAR[d.month - 1]} {GUNLER[d.weekday()]}"
    if d.weekday() >= 5:
        tarih += " (hafta sonu)"
    emoji = "❄️" if w["snow_cm"] > 0 else ("🧊" if w["night_tmin"] <= 0 else "🌥️")
    bar = "█" * (pct // 10) + "░" * (10 - pct // 10)
    lines = []
    if test:
        lines.append("🧪 <b>TEST</b> (gerçek veri)")
    lines += [
        f"{emoji} <b>Yarın: {tarih}</b> · {cfg['konum']['ad']}",
        f"Kar: {w['snow_cm']:.1f} cm · Yağış: {w['precip_mm']:.1f} mm",
        f"Sıcaklık: {w['tmin']:.0f}° / {w['tmax']:.0f}°",
        f"Gece 00–08: min {w['night_tmin']:.0f}°, rüzgar {w['night_wind_max']:.0f} km/s "
        f"(hamle {w['night_gust_max']:.0f})",
        "",
        f"🎲 <b>Tatil ihtimali: %{pct}</b>  {bar}",
        reason(w, pct, contrib),
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    tz = ZoneInfo(cfg["konum"]["saat_dilimi"])
    tomorrow = (datetime.now(tz) + timedelta(days=1)).strftime("%Y-%m-%d")

    try:
        data = fetch_weather(cfg)
        w = extract_day(data, tomorrow, cfg["tahmin"]["gece_baslangic_saat"],
                        cfg["tahmin"]["gece_bitis_saat"])
    except Exception as e:  # noqa: BLE001
        log.exception("Hava verisi alınamadı")
        send_telegram(f"⚠️ Akşam tahmini alınamadı: {type(e).__name__}: {e}")
        return 1

    pct, contrib = score(w, cfg)
    log.info("Yarın %s -> %%%d %s", tomorrow, pct, contrib)
    msg = build_message(w, pct, contrib, cfg, args.test)
    print(msg)
    return 0 if send_telegram(msg) else 1


if __name__ == "__main__":
    sys.exit(main())

"""Geçmiş bir günü history.csv'ye etiketiyle ekler (model eğitimi için).

Open-Meteo'nun "historical forecast" arşivinden o günün tahmin verisini çeker,
akşam tahminiyle aynı özellikleri hesaplar ve verdiğin etiketle kaydeder.
MGM uyarısının geçmişi arşivlenmediği için onu elle verirsin.

    python backfill.py 2026-12-07 --etiket 1 --uyari 1 --kis
    python backfill.py 2026-10-15 2026-10-16 --etiket 1
"""
import argparse
import sys
from datetime import date

import forecast
import history
from common import admin_id, load_config, log, send_message, send_telegram, tarih_str

ARCHIVE_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"


def backfill_day(cfg: dict, d: date, etiket: int, uyari: int, kis: bool) -> dict:
    t = cfg["tahmin"]
    data = forecast.fetch_weather(cfg, url=ARCHIVE_URL,
                                  start_date=d.isoformat(), end_date=d.isoformat())
    per = [forecast.extract_day(x, d.isoformat(), t["gece_baslangic_saat"],
                                t["gece_bitis_saat"], t["esikler"]["buzlanma_sicaklik_c"])
           for x in data]
    w = forecast.worst_case(per, [p["ad"] for p in forecast.points(cfg)])
    w.update({"uyari_seviye": uyari, "uyari_kis": kis})
    pct, _ = forecast.score(w, cfg)
    res = {"date": d, "w": w, "pct": pct, "model": None}
    history.upsert(res)
    history.set_label(d.isoformat(), etiket)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tarihler", nargs="+", help="YYYY-AA-GG")
    ap.add_argument("--etiket", type=int, choices=[0, 1], required=True)
    ap.add_argument("--uyari", type=int, choices=[0, 1, 2, 3], default=0,
                    help="O gün için MGM uyarı seviyesi (0 yok, 1 sarı, 2 turuncu, 3 kırmızı)")
    ap.add_argument("--kis", action="store_true", help="Uyarı kar/buzlanma/soğuk içindi")
    args = ap.parse_args()
    cfg = load_config()

    lines = ["📚 <b>Geçmiş veri eklendi</b>"]
    for s in args.tarihler:
        d = date.fromisoformat(s.strip())
        try:
            r = backfill_day(cfg, d, args.etiket, args.uyari, args.kis)
        except Exception as e:  # noqa: BLE001
            log.exception("%s eklenemedi", s)
            lines.append(f"⚠️ {s}: {type(e).__name__}: {e}"[:200])
            continue
        w = r["w"]
        lines.append(f"• {tarih_str(d)} → {'tatil' if args.etiket else 'okul var'} · "
                     f"kar {w['snow_cm']:.1f} cm ({w['kar_nokta']}), gece min "
                     f"{w['night_tmin']:.0f}°, kural skoru %{r['pct']}")
    msg = "\n".join(lines)
    print(msg)
    adm = admin_id()
    send_message(adm, msg) if adm else send_telegram(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Geçmiş günleri history.csv'ye etiketiyle ekler (model eğitimi için).

Open-Meteo'nun "historical forecast" arşivinden o günün tahmin verisini çeker,
akşam tahminiyle aynı özellikleri hesaplar ve verdiğin etiketle kaydeder.

MGM uyarısının geçmişi arşivlenmediği için onu elle verirsin. Vermezsen
"bilinmiyor" olarak boş bırakılır. "Uyarı yoktu" (0) sayılmaz, çünkü öyle olsaydı
model "uyarı yokken bile tatil oldu" diye yanlış bir şey öğrenirdi.

    python backfill.py 2026-12-07 --etiket 1 --uyari 1 --kis
    python backfill.py 2026-10-15 2026-10-16 --etiket 1
    python backfill.py --dosya data/gecmis_etiketler.csv

Dosya modu (data/gecmis_etiketler.csv) sütunları:
    tarih, etiket, uyari (boş = bilinmiyor), kis (boş/0/1), tur, not, kaynak
tur:
    tatil / zor_negatif  haberle doğrulanmış gün (kaynak=gecmis)
    normal_aday          sıradan kış günü, etiket 0 varsayılıyor (kaynak=varsayim).
                         Hava verisi kar, buzlanma ya da don gösterirse "varsayım
                         artık güvenli değil" diye ATLANIR.
"""
import argparse
import csv
import sys
import time
from datetime import date

import forecast
import history
from common import admin_id, load_config, log, send_message, send_telegram, tarih_str

ARCHIVE_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
# Geçmiş tahmin arşivi 2021-2022'den başlıyor (GFS 2021-03-23). Daha eski günler için
# ERA5 reanalizi (gerçekleşen hava, 0.25°) kullanılır. Reanaliz "o akşamki tahmin" değil
# "gerçekte ne oldu" olduğundan bu günler modele biraz fazla isabetli girdi verir.
ERA5_URL = "https://archive-api.open-meteo.com/v1/archive"
ERA5_ONCESI = date(2021, 6, 1)


def archive_url(d: date) -> str:
    return ERA5_URL if d < ERA5_ONCESI else ARCHIVE_URL


def fetch_day(cfg: dict, d: date) -> dict:
    t = cfg["tahmin"]
    for deneme in range(3):  # arşiv API'si arada zaman aşımına düşüyor
        try:
            data = forecast.fetch_weather(cfg, url=archive_url(d),
                                          start_date=d.isoformat(), end_date=d.isoformat())
            break
        except Exception:  # noqa: BLE001
            if deneme == 2:
                raise
            time.sleep(10 * (deneme + 1))
    per = [forecast.extract_day(x, d.isoformat(), t["gece_baslangic_saat"],
                                t["gece_bitis_saat"], t["esikler"]["buzlanma_sicaklik_c"])
           for x in data]
    return forecast.worst_case(per, [p["ad"] for p in forecast.points(cfg)])


def is_clearly_normal(w: dict) -> bool:
    """Varsayılan 'okul açık' etiketinin güvenli olduğu hava: kar/buzlanma/don yok."""
    return (w["snow_cm"] < 0.1 and w["night_snow_cm"] < 0.1 and w["night_icy_mm"] < 0.1
            and w["night_tmin"] > 1.0)


def backfill_day(cfg: dict, d: date, etiket: int, uyari: int | None, kis: bool | None,
                 kaynak: str = "gecmis", w: dict | None = None) -> dict:
    w = dict(w or fetch_day(cfg, d))
    w.update({"uyari_seviye": uyari, "uyari_kis": kis if uyari is not None else None})
    pct, _ = forecast.score(w, cfg)  # uyarı bilinmiyorsa skor onu hesaba katmaz
    res = {"date": d, "w": w, "pct": pct, "model": None, "kaynak": kaynak}
    history.upsert(res)
    history.set_label(d.isoformat(), etiket)
    return res


def _opt_int(s: str | None) -> int | None:
    s = (s or "").strip()
    return int(s) if s else None


def load_label_file(path: str) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        out = []
        for r in csv.DictReader(f):
            if not (r.get("tarih") or "").strip() or r["tarih"].startswith("#"):
                continue
            uy = _opt_int(r.get("uyari"))
            kis = _opt_int(r.get("kis"))
            out.append({"date": date.fromisoformat(r["tarih"].strip()),
                        "etiket": int(r["etiket"]), "uyari": uy,
                        "kis": None if kis is None else bool(kis),
                        "tur": (r.get("tur") or "").strip()})
        return out


def _line(d: date, etiket: int, r: dict) -> str:
    w = r["w"]
    era5 = " [ERA5]" if d < ERA5_ONCESI else ""
    return (f"• {tarih_str(d)}{era5} → {'tatil' if etiket else 'okul var'} · "
            f"kar {w['snow_cm']:.1f} cm ({w['kar_nokta']}), gece min "
            f"{w['night_tmin']:.0f}°, kural skoru %{r['pct']}")


def run_file(cfg: dict, path: str) -> list[str]:
    existing = {r["tarih"]: r for r in history.rows()}
    lines, eklendi, atlandi = [], 0, []
    for item in load_label_file(path):
        d, s = item["date"], item["date"].isoformat()
        # Canlı (akşam tahmini) satırları ezme: onların gerçek MGM uyarısı var.
        if s in existing and (existing[s].get("kaynak") or "canli") == "canli":
            atlandi.append(f"{s} (canlı kayıt var)")
            continue
        try:
            w = fetch_day(cfg, d)
        except Exception as e:  # noqa: BLE001
            log.exception("%s çekilemedi", s)
            lines.append(f"⚠️ {s}: {type(e).__name__}: {e}"[:200])
            continue
        if item["tur"] == "normal_aday":
            if not is_clearly_normal(w):
                atlandi.append(f"{s} (kış havası var, varsayım güvenli değil)")
                continue
            r = backfill_day(cfg, d, 0, None, None, kaynak="varsayim", w=w)
        else:
            r = backfill_day(cfg, d, item["etiket"], item["uyari"], item["kis"],
                             kaynak="gecmis", w=w)
        eklendi += 1
        if item["tur"] != "normal_aday":
            lines.append(_line(d, item["etiket"], r))
    head = [f"📚 <b>Geçmiş veri eklendi</b> · {eklendi} gün"]
    if atlandi:
        lines.append("Atlananlar: " + ", ".join(atlandi))
    return head + lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tarihler", nargs="*", help="YYYY-AA-GG")
    ap.add_argument("--dosya", help="Etiket dosyası (ör. data/gecmis_etiketler.csv)")
    ap.add_argument("--etiket", type=int, choices=[0, 1])
    ap.add_argument("--uyari", type=int, choices=[0, 1, 2, 3], default=None,
                    help="O gün için MGM uyarı seviyesi (0 yok, 1 sarı, 2 turuncu, 3 kırmızı). "
                         "Vermezsen 'bilinmiyor' kaydedilir.")
    ap.add_argument("--kis", action="store_true", help="Uyarı kar/buzlanma/soğuk içindi")
    args = ap.parse_args()
    cfg = load_config()

    if args.dosya:
        lines = run_file(cfg, args.dosya)
    else:
        if not args.tarihler or args.etiket is None:
            ap.error("tarih(ler) ve --etiket gerekli (ya da --dosya kullan)")
        lines = ["📚 <b>Geçmiş veri eklendi</b>"]
        for s in args.tarihler:
            d = date.fromisoformat(s.strip())
            try:
                r = backfill_day(cfg, d, args.etiket, args.uyari,
                                 args.kis if args.uyari is not None else None)
            except Exception as e:  # noqa: BLE001
                log.exception("%s eklenemedi", s)
                lines.append(f"⚠️ {s}: {type(e).__name__}: {e}"[:200])
                continue
            lines.append(_line(d, args.etiket, r))
    msg = "\n".join(lines)
    print(msg)
    adm = admin_id()
    send_message(adm, msg) if adm else send_telegram(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())

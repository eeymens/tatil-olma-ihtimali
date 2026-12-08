"""history.csv'deki kural_pct sütununu güncel score() formülüyle yeniden hesaplar.

Kural formülü değişince eski satırlar eski formülün skorunu taşır; model-kural
karşılaştırması (model.py) bu sütunu kullandığı için adil olmaz. Hava verisi zaten
CSV'de olduğu için ağ gerekmez.

    python scripts/kural_yeniden_hesapla.py           # yaz ve değişenleri listele
    python scripts/kural_yeniden_hesapla.py --kuru    # sadece göster, yazma
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import forecast  # noqa: E402
import history  # noqa: E402
from common import load_config  # noqa: E402

WEATHER = ["snow_cm", "precip_mm", "tmin", "tmax", "night_tmin", "night_icy_mm",
           "night_snow_cm", "night_gust_max"]


def row_weather(r: dict) -> dict | None:
    try:
        w = {k: float(r[k]) for k in WEATHER}
    except (KeyError, TypeError, ValueError):
        return None
    uy = (r.get("uyari_seviye") or "").strip()
    kis = (r.get("uyari_kis") or "").strip()
    # Bilinmeyen uyarı boş kalır: score() o bileşeni hesaptan çıkarır.
    w["uyari_seviye"] = int(float(uy)) if uy else None
    w["uyari_kis"] = bool(int(float(kis))) if (uy and kis) else None
    return w


def recompute(cfg: dict, rows: list[dict]) -> list[tuple[str, str, int]]:
    """Satırları yerinde günceller, (tarih, eski, yeni) değişiklik listesi döner."""
    changes = []
    for r in rows:
        w = row_weather(r)
        if w is None:
            continue
        new, _ = forecast.score(w, cfg)
        old = r.get("kural_pct", "")
        if str(new) != str(old):
            changes.append((r["tarih"], old, new))
        r["kural_pct"] = str(new)
    return changes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kuru", action="store_true", help="Yazma, sadece göster")
    args = ap.parse_args()
    rows = history.rows()
    changes = recompute(load_config(), rows)
    for d, old, new in changes:
        print(f"{d}: %{old or '?'} -> %{new}")
    print(f"{len(changes)} satır değişti ({len(rows)} satırdan)")
    if changes and not args.kuru:
        history._write(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())

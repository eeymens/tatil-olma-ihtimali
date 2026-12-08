"""data/history.csv: her okul günü için akşam tahmini özellikleri + gerçekleşen sonuç.

etiket: 1 = valilik eğitime ara verdi, 0 = okul vardı, boş = henüz belli değil.
kaynak: canli (akşam tahmini), gecmis (haberle doğrulanmış geçmiş gün),
        varsayim (sıradan kış günü, etiketi varsayıldı). Boş = canli.
Boş özellik = bilinmiyor (ör. geçmiş günlerin MGM uyarısı). Model boşları 0 saymaz.
komsu_tatil: o gün için komşu bir il (İstanbul, Sakarya, Yalova, Bursa) il geneli tatil
        ilan etti mi (1/0, boş = bilinmiyor). Model özelliği DEĞİL: geçmiş satırlarda bu
        bilgi yok, yeterli canlı veri birikince FEATURES'a eklenebilir.
Bu dosya model eğitiminin ham verisi; elle düzeltebilirsin.
"""
import csv

from common import DATA

PATH = DATA / "history.csv"
FEATURES = ["snow_cm", "precip_mm", "tmin", "tmax", "night_tmin", "night_icy_mm",
            "night_snow_cm", "night_gust_max", "uyari_seviye", "uyari_kis"]
# FEATURES dışındaki kayıt sütunları modele girmez.
COLUMNS = ["tarih", *FEATURES, "kural_pct", "model_pct", "etiket", "kaynak", "komsu_tatil"]


def rows() -> list[dict]:
    try:
        with open(PATH, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        return []


def _write(rs: list[dict]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    rs = sorted(rs, key=lambda r: r["tarih"])
    with open(PATH, "w", encoding="utf-8", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        wr.writeheader()
        wr.writerows(rs)


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def upsert(res: dict) -> None:
    """Akşam tahminini kaydeder; aynı gün tekrar çalışırsa üzerine yazar, etiketi korur."""
    d = res["date"].isoformat()
    w = res["w"]
    row = {"tarih": d, **{k: _fmt(w.get(k)) for k in FEATURES},
           "kural_pct": res["pct"], "model_pct": _fmt(res["model"]["pct"]) if res["model"] else "",
           "etiket": "", "kaynak": res.get("kaynak", ""),
           # canlı tahminde komşu kararı henüz yok = 0; geçmiş/varsayım günlerinde bilinmiyor
           "komsu_tatil": "" if res.get("kaynak") in ("gecmis", "varsayim") else "0"}
    rs = rows()
    for r in rs:
        if r["tarih"] == d:
            row["etiket"] = r.get("etiket", "")
            if r.get("komsu_tatil") not in ("", None):
                row["komsu_tatil"] = r["komsu_tatil"]
            row["kaynak"] = row["kaynak"] or r.get("kaynak", "")
            r.update(row)
            break
    else:
        rs.append(row)
    _write(rs)


def set_label(day: str, label: int) -> bool:
    """Bir günün sonucunu yazar. Satır yoksa (tahmin o gün çalışmadıysa) False."""
    rs = rows()
    for r in rs:
        if r["tarih"] == day:
            r["etiket"] = str(label)
            _write(rs)
            return True
    return False


def set_field(day: str, field: str, value: str) -> bool:
    """Bir günün kayıt sütununu (ör. komsu_tatil) yazar. Satır yoksa False."""
    rs = rows()
    for r in rs:
        if r["tarih"] == day:
            r[field] = value
            _write(rs)
            return True
    return False

"""Komşu il kararıyla Kocaeli tatil ihtimalini güncelleme.

Kocaeli'nin kararı çoğu zaman İstanbul'dan sonra geliyor (Mart 2022, Şubat 2025,
Ocak 2026, Ekim 2026). Akşam tahmini yapılmışken ve Kocaeli henüz karar vermemişken bir
komşu il hedef gün için İL GENELİ tatil ilan ederse:

  * gruba bir kez "📢 X tatil etti, Kocaeli için ihtimal güncellendi: %A → %B" gider
    (her il için günde en fazla bir mesaj),
  * history.csv'de o günün komsu_tatil sütunu 1 olur (modelin özelliği DEĞİL, sadece kayıt),
  * game.json'da o günün güncel ihtimali saklanır; bot_vote ve /ihtimal onu kullanır.

Oyun anketi değişmez. Formül config.json -> komsu altında.
"""
import re
from datetime import date, datetime

import history
from common import (find_keywords, html_escape, is_school_day, load_config, log, normalize,
                    parse_date, send_telegram)

_AY = {"ocak": 1, "subat": 2, "mart": 3, "nisan": 4, "mayis": 5, "haziran": 6,
       "temmuz": 7, "agustos": 8, "eylul": 9, "ekim": 10, "kasim": 11, "aralik": 12}
_DATE_RE = re.compile(r"\b(\d{1,2})\s*(?:\.|/)?\s*(" + "|".join(_AY) + r"|\d{1,2})\b")


def mentioned_dates(text: str) -> set[tuple[int, int]]:
    """Metindeki (gün, ay) çiftleri: "8 Aralık", "08.12.2026" gibi."""
    out = set()
    for g, a in _DATE_RE.findall(normalize(text)):
        ay = _AY.get(a) or int(a)
        if 1 <= int(g) <= 31 and 1 <= ay <= 12:
            out.add((int(g), ay))
    return out


def updated_pct(old: int, il: str, cfg: dict) -> int:
    """Formül: yeni = max(eski + ekle, en_az), üst sınır tavan."""
    k = cfg["komsu"]
    r = k["iller"].get(il)
    if not r:
        return old
    return min(k["tavan_pct"], max(old + r["ekle"], r["en_az"]))


def target_day(st: dict, now: datetime, cfg: dict) -> date | None:
    """Komşu duyurusunun ilgili olduğu gün: akşam tahmini yapılmış, Kocaeli karar vermemiş,
    sonuç saati geçmemiş okul günü. Yoksa None."""
    s = st.get("son_tahmin")
    if not s:
        return None
    d = parse_date(s)
    if d < now.date() or (d == now.date() and now.hour >= cfg["oyun"]["sonuc_saati"]):
        return None
    if not is_school_day(d, cfg):
        return None
    if st.get("tatil_bitis") and s <= st["tatil_bitis"]:
        return None  # Kocaeli zaten tatil etti
    if st.get("days", {}).get(s, {}).get("sonuc") is not None:
        return None
    return d


def is_province_wide(text: str, vcfg: dict) -> bool:
    """Komşu duyurusu il geneli tatil mi? (taşımalı/ilçe kararları sayılmaz)"""
    if not find_keywords(text, vcfg["tatil_sinyali_ifadeleri"]):
        return False
    if find_keywords(text, vcfg.get("kismi_tatil_ifadeleri", [])) and \
            not find_keywords(text, vcfg.get("il_geneli_ifadeleri", [])):
        return False
    return True


def _base_pct(day: dict, d: str) -> int:
    if "guncel_pct" in day:
        return int(day["guncel_pct"])
    if "bot_pct" in day:
        return int(day["bot_pct"])
    for r in history.rows():  # sessiz gün: anket yok, kural skoru kayıtlı
        if r["tarih"] == d and r.get("kural_pct") not in ("", None):
            return int(float(r["kural_pct"]))
    return 0


def on_neighbor_announcement(il: str, text: str, now: datetime, cfg: dict | None = None) -> bool:
    """Komşu il duyurusu geldi. İhtimal güncellendiyse True."""
    import game  # döngüsel import olmasın
    cfg = cfg or load_config()
    k = cfg.get("komsu", {})
    if not k.get("aktif") or il not in k.get("iller", {}):
        return False
    if not is_province_wide(text, cfg["valilik"]):
        return False
    st = game.load()
    d = target_day(st, now, cfg)
    if d is None:
        return False
    dates = mentioned_dates(text)
    if dates and (d.day, d.month) not in dates:
        log.info("[%s] duyurudaki tarih(ler) %s hedef gün %s değil, atlanıyor", il, dates, d)
        return False
    s = d.isoformat()
    day = st["days"].setdefault(s, {"sonuc": None})
    komsular = day.setdefault("komsu", {})
    if il in komsular:
        return False  # her il için günde bir mesaj
    old = _base_pct(day, s)
    new = updated_pct(old, il, cfg)
    komsular[il] = {"once": old, "sonra": new, "zaman": now.isoformat(timespec="seconds")}
    day["guncel_pct"] = new
    # Bot o andan sonra güncel ihtimalle oynar (oyuncular da oylarını değiştirebiliyor).
    if "bot_tahmin" in day:
        day.setdefault("bot_ilk", {"pct": day.get("bot_pct"), "tahmin": day["bot_tahmin"]})
        day["bot_pct"], day["bot_tahmin"] = new, int(new >= 50)
    game.save(st)
    history.set_field(s, "komsu_tatil", "1")
    send_telegram(f"📢 <b>{html_escape(il)} tatil etti</b>, Kocaeli için ihtimal güncellendi: "
                  f"%{old} → %{new}")
    log.info("[%s] komşu tatili: %s %%%d -> %%%d", il, s, old, new)
    return True


def current_pct(d: date) -> int | None:
    """Komşu kararıyla güncellenmiş ihtimal (varsa)."""
    import game
    day = game.load().get("days", {}).get(d.isoformat(), {})
    return day.get("guncel_pct")

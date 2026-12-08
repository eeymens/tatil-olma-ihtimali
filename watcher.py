"""15 dakikalık takip: valilik duyuruları (Kocaeli + komşu iller), MGM uyarıları,
Telegram komutları/anket cevapları ve oyun sonuçları.

Parser bilerek tek bir CSS sınıfına bağlı DEĞİL: header/nav/footer atılıp
kalan içerikteki, aynı alan adına giden ve başlık uzunluğunda metni olan
linkler duyuru sayılır. Tüm valilik siteleri aynı altyapıyı kullandığı için
komşu illerde de aynı parser çalışır.

Kullanım:
    python watcher.py           # normal
    python watcher.py --test    # durumu değiştirmeden ne bulduğunu Telegram'a raporlar
"""
import argparse
import sys
from datetime import timedelta
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

import game
import komsu
import mgm
from common import (DATA, admin_id, ca_bundle, find_keywords, html_escape, http_get, load_config,
                    load_json, log, now_tr, parse_day_count, save_json, send_message,
                    send_telegram, tarih_str, tg)

STATE_PATH = DATA / "seen.json"
MAX_SEEN = 3000
NOISE_TAGS = ["header", "nav", "footer", "script", "style", "noscript", "form", "aside"]
SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".zip")


# --- durum ----------------------------------------------------------------
def load_state() -> dict:
    s = load_json(STATE_PATH, {})
    s.setdefault("seen", {})
    s.setdefault("kaynaklar", {})
    s.setdefault("mgm_seen", {})
    s.setdefault("mgm", {"consecutive_failures": 0, "failure_alert_sent": False})
    # eski (tek kaynaklı) biçimden geçiş
    if "initialized" in s:
        s["kaynaklar"]["Kocaeli"] = {
            "initialized": s.pop("initialized"),
            "consecutive_failures": s.pop("consecutive_failures", 0),
            "failure_alert_sent": s.pop("failure_alert_sent", False),
        }
    return s


def src_state(s: dict, name: str) -> dict:
    return s["kaynaklar"].setdefault(
        name, {"initialized": False, "consecutive_failures": 0, "failure_alert_sent": False})


def save_state(s: dict) -> None:
    if len(s["seen"]) > MAX_SEEN:
        items = sorted(s["seen"].items(), key=lambda kv: kv[1].get("first_seen", ""))
        s["seen"] = dict(items[-MAX_SEEN:])
    cutoff = (now_tr() - timedelta(days=10)).date().isoformat()
    s["mgm_seen"] = {k: v for k, v in s["mgm_seen"].items() if k[:10] >= cutoff}
    save_json(STATE_PATH, s)


def notify_admin(text: str) -> bool:
    adm = admin_id()
    return bool(send_message(adm, text)) if adm else send_telegram(text)


# --- parse ----------------------------------------------------------------
def canonical(url: str) -> str:
    p = urlsplit(url)
    path = p.path.rstrip("/") or "/"
    return urlunsplit(("https", p.netloc.lower().removeprefix("www."), path, "", ""))


def _clean_soup(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(NOISE_TAGS):
        tag.decompose()
    for tag in soup.select('[class*="menu"], [id*="menu"], [class*="breadcrumb"]'):
        tag.decompose()
    return soup


def parse_list(html: str, base_url: str, vcfg: dict) -> list[dict]:
    """Liste sayfasından {url, title} öğelerini çıkarır (sadece sayfanın kendi alan adı)."""
    domain = urlsplit(base_url).netloc.lower().removeprefix("www.")
    excluded = {p.rstrip("/") or "/" for p in vcfg["haric_yollar"]}
    min_len = vcfg["min_baslik_uzunlugu"]

    soup = _clean_soup(html)
    found: dict[str, dict] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        abs_url = urljoin(base_url, href)
        p = urlsplit(abs_url)
        if not p.netloc.lower().endswith(domain):
            continue
        path = p.path.rstrip("/") or "/"
        if path in excluded or path.lower().endswith(SKIP_EXT):
            continue
        if "page=" in p.query or "sayfa=" in p.query:
            continue
        title = " ".join((a.get_text(" ", strip=True) or a.get("title", "")).split())
        if len(title) < min_len:
            continue
        key = canonical(abs_url)
        if key not in found or len(title) > len(found[key]["title"]):
            found[key] = {"url": abs_url, "title": title}
    return list(found.values())


def page_text(html: str) -> str:
    soup = _clean_soup(html)
    main = soup.find("main") or soup.find("article") or soup.body or soup
    return " ".join(main.get_text(" ", strip=True).split())


def fetch_body(url: str, vcfg: dict, verify=True) -> str:
    try:
        r = http_get(url, timeout=vcfg["zaman_asimi_sn"], retries=1, verify=verify)
        r.encoding = r.apparent_encoding or r.encoding
        return page_text(r.text)
    except Exception as e:  # noqa: BLE001
        log.warning("Detay sayfası okunamadı %s: %s", url, e)
        return ""


def fetch_source(src: dict, vcfg: dict) -> tuple[list[dict], list[str]]:
    items, errors = {}, []
    for url in src["sayfalar"]:
        try:
            r = http_get(url, timeout=vcfg["zaman_asimi_sn"],
                         verify=ca_bundle(src.get("ek_sertifikalar")))
            r.encoding = r.apparent_encoding or r.encoding
            parsed = parse_list(r.text, r.url, vcfg)
            log.info("[%s] %s -> %d öğe", src["ad"], url, len(parsed))
            if not parsed:
                errors.append(f"{url}: sayfa geldi ama hiç duyuru linki çıkmadı")
            for it in parsed:
                items.setdefault(canonical(it["url"]), {**it, "sayfa": url})
        except Exception as e:  # noqa: BLE001 - çökmesin, logla geç
            log.warning("[%s] %s çekilemedi: %s", src["ad"], url, e)
            errors.append(f"{url}: {type(e).__name__}: {e}")
    return list(items.values()), errors


# --- valilik --------------------------------------------------------------
def is_partial(text: str, vcfg: dict) -> bool:
    """Duyuru sadece taşımalı eğitim ya da bazı ilçeler için mi?

    8 Aralık 2026: "il genelinde taşımalı eğitime ara" -> kısmi (il geneli tatil değil).
    12 Ocak 2026: "taşımalı eğitime ara verilmişti ancak ... ilimiz genelinde resmi, özel
    tüm ..." -> il geneli. İl geneli ifadesi varsa kısmi sayılmaz.
    """
    if not find_keywords(text, vcfg.get("kismi_tatil_ifadeleri", [])):
        return False
    return not find_keywords(text, vcfg.get("il_geneli_ifadeleri", []))


def check_source(s: dict, src: dict, vcfg: dict, cfg: dict, budget: list[int]) -> None:
    ss = src_state(s, src["ad"])
    items, errors = fetch_source(src, vcfg)
    now = now_tr()
    stamp = now.isoformat(timespec="seconds")

    if not items:
        if ss["failure_alert_sent"]:
            log.warning("[%s] hâlâ başarısız: %s", src["ad"], errors)
            return
        ss["consecutive_failures"] += 1
        n = ss["consecutive_failures"]
        log.warning("[%s] başarısız (%d ardışık). %s", src["ad"], n, errors)
        if n >= vcfg["uyari_icin_ardisik_hata"]:
            if notify_admin(f"⚠️ <b>{src['ad']} Valiliği takibi {n} kez üst üste başarısız.</b>\n"
                            "Site erişilemiyor ya da sayfa yapısı değişmiş olabilir.\n"
                            f"Son hata: {html_escape('; '.join(errors))[:600]}"):
                ss["failure_alert_sent"] = True
        return

    if ss["failure_alert_sent"]:
        notify_admin(f"✅ {src['ad']} Valiliği takibi tekrar çalışıyor.")
    ss["consecutive_failures"] = 0
    ss["failure_alert_sent"] = False

    # Kaynağın ya da kaynağa sonradan eklenen bir sayfanın ilk turu: oradaki mevcut
    # duyuruları bildirmeden kaydet (yoksa eski bir "kar tatili" duyurusu yeni sanılır).
    ready = set(ss.get("hazir_sayfalar", []))
    fresh_pages = {it["sayfa"] for it in items} - ready if ss["initialized"] else None
    seeded = 0
    for it in items:
        key = canonical(it["url"])
        if key in s["seen"]:
            continue
        if fresh_pages is None or it["sayfa"] in fresh_pages:
            s["seen"][key] = {"title": it["title"], "first_seen": stamp, "kaynak": src["ad"]}
            seeded += 1
    ss["hazir_sayfalar"] = sorted(ready | {it["sayfa"] for it in items})
    if seeded:
        log.info("[%s] yeni sayfa(lar)ın %d mevcut öğesi sessizce kaydedildi.", src["ad"], seeded)
    if not ss["initialized"]:
        ss["initialized"] = True
        return

    verify = ca_bundle(src.get("ek_sertifikalar"))
    strong = vcfg["guclu_ifadeler"]
    all_kw = strong + vcfg["sadece_baslik_ifadeleri"]
    primary = src.get("birincil", False)
    for it in [i for i in items if canonical(i["url"]) not in s["seen"]]:
        title_hits = find_keywords(it["title"], all_kw)
        body = ""
        if title_hits:
            # Kocaeli: kaç gün olduğunu okumak için; komşu: il geneli mi, hangi gün için
            body = fetch_body(it["url"], vcfg, verify)
        elif not title_hits:
            if budget[0] <= 0:
                continue  # metni bu tur okunamadı; görülmedi say, sonraki tur bakılsın
            budget[0] -= 1
            body = fetch_body(it["url"], vcfg, verify)
        hits = title_hits or find_keywords(body, strong)

        if hits:
            full = f"{it['title']} {body}"
            kismi = primary and is_partial(full, vcfg)
            if primary:
                text = ("🚨 <b>Kocaeli Valiliğinden yeni duyuru!</b>\n"
                        f"{html_escape(it['title'])}\n{html_escape(it['url'])}")
                if kismi:
                    text += ("\n⚠️ Sadece taşımalı eğitim ya da bazı ilçeler için görünüyor: "
                             "il geneli tatil sayılmadı.")
            else:
                text = (f"📡 <b>Komşu il: {html_escape(src['ad'])} Valiliği</b>\n"
                        f"{html_escape(it['title'])}\n{html_escape(it['url'])}\n"
                        "Komşu iller genelde peş peşe karar verir, Kocaeli takipte 👀")
            if not send_telegram(text):
                log.error("Bildirim gönderilemedi, tekrar denenecek: %s", it["url"])
                continue
            log.info("[%s] bildirildi: %s %s", src["ad"], it["title"], hits)
            # oyun/etiket: sadece Kocaeli'nin "ara verildi" anlamlı duyuruları sonuç sayılır
            if not primary:
                try:
                    komsu.on_neighbor_announcement(src["ad"], full, now, cfg)
                except Exception:  # noqa: BLE001
                    log.exception("[%s] komşu güncellemesi yapılamadı", src["ad"])
            # Sadece taşımalı/ilçe tatili il geneli tatil değildir (etiket kuralı).
            if primary and not kismi and find_keywords(full, vcfg["tatil_sinyali_ifadeleri"]):
                game.on_holiday_signal(cfg, parse_day_count(full), now, it["title"])
        s["seen"][canonical(it["url"])] = {"title": it["title"], "first_seen": stamp,
                                           "kaynak": src["ad"], "notified": bool(hits)}


# --- MGM ------------------------------------------------------------------
def check_mgm(s: dict, cfg: dict) -> None:
    ms = s["mgm"]
    now = now_tr()
    any_ok = False
    for which, d in (("bugun", now.date()), ("yarin", now.date() + timedelta(days=1))):
        try:
            alerts, _ = mgm.fetch_day(which, cfg)
            any_ok = True
        except Exception as e:  # noqa: BLE001
            log.warning("MGM %s alınamadı: %s", which, e)
            continue
        for a in alerts:
            key = mgm.alert_key(d.isoformat(), a)
            if key in s["mgm_seen"] or not mgm.should_notify(a, cfg):
                continue
            label = ("Bugün" if which == "bugun" else "Yarın") + f" ({tarih_str(d)})"
            if send_telegram(mgm.format_alert(a, label)):
                s["mgm_seen"][key] = now.isoformat(timespec="seconds")

    if any_ok:
        if ms["failure_alert_sent"]:
            notify_admin("✅ MGM uyarı takibi tekrar çalışıyor.")
        s["mgm"] = {"consecutive_failures": 0, "failure_alert_sent": False}
    elif not ms["failure_alert_sent"]:
        ms["consecutive_failures"] += 1
        if ms["consecutive_failures"] >= cfg["mgm"]["uyari_icin_ardisik_hata"]:
            if notify_admin(f"⚠️ MGM uyarı servisine {ms['consecutive_failures']} kez üst üste "
                            "ulaşılamadı. Akşam tahmini bu bileşen olmadan hesaplanıyor."):
                ms["failure_alert_sent"] = True


# --- test raporu ----------------------------------------------------------
def run_test(cfg: dict) -> int:
    vcfg = cfg["valilik"]
    lines = ["🧪 <b>TEST</b> · Takip raporu (gerçek veri)"]
    kw = vcfg["guclu_ifadeler"] + vcfg["sadece_baslik_ifadeleri"]
    for src in vcfg["kaynaklar"]:
        items, errors = fetch_source(src, vcfg)
        lines.append(f"\n<b>{html_escape(src['ad'])}</b>: {len(items)} öğe")
        for it in items[:2]:
            lines.append(f"• {html_escape(it['title'][:70])}")
        matches = [it for it in items if find_keywords(it["title"], kw)]
        for it in matches[:3]:
            lines.append(f"🔔 {html_escape(it['title'][:70])}")
        if errors:
            lines.append("⚠️ " + html_escape("; ".join(errors))[:200])

    lines.append("\n<b>MGM</b>")
    for which in ("bugun", "yarin"):
        try:
            alerts, raw = mgm.fetch_day(which, cfg)
            lines.append(f"{which}: Kocaeli için {len(alerts)} uyarı "
                         f"{[(a['level'], a['hazards']) for a in alerts]}")
            lines.append(f"<code>{html_escape(raw[:250])}</code>")
        except Exception as e:  # noqa: BLE001
            lines.append(f"{which}: ⚠️ {html_escape(type(e).__name__)}: {html_escape(e)}"[:250])

    ups = tg("getUpdates", {"offset": game.load()["offset"], "timeout": 0}) or []
    lines.append(f"\n<b>Telegram</b>: bekleyen {len(ups)} güncelleme · oyun chat'i: "
                 f"{html_escape(game.game_chat_id() or 'yok')}")
    msg = "\n".join(lines)[:3900]
    print(msg)
    send_telegram(msg)
    return 0


# --- ana akış -------------------------------------------------------------
def _forecast_text() -> str:
    import forecast
    cfg = load_config()
    return forecast.build_message(forecast.compute(cfg), cfg, test=False)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    if args.test:
        return run_test(cfg)

    # 1) önce anket cevapları ve komutlar (duyurudan önce verilen oylar sayılsın)
    try:
        game.handle_updates(cfg, _forecast_text)
    except Exception:  # noqa: BLE001
        log.exception("Telegram güncellemeleri işlenemedi")

    # 2) valilikler
    s = load_state()
    budget = [cfg["valilik"]["her_calismada_max_detay_sayfasi"]]
    for src in cfg["valilik"]["kaynaklar"]:
        try:
            check_source(s, src, cfg["valilik"], cfg, budget)
        except Exception:  # noqa: BLE001
            log.exception("[%s] beklenmeyen hata", src["ad"])
        save_state(s)

    # 3) MGM
    if cfg["mgm"]["aktif"]:
        try:
            check_mgm(s, cfg)
        except Exception:  # noqa: BLE001
            log.exception("MGM kontrolü hata verdi")
        save_state(s)

    # 4) sonuç saati geçen günler
    try:
        game.check_deadlines(cfg, now_tr())
    except Exception:  # noqa: BLE001
        log.exception("Oyun sonuçları kontrol edilemedi")
    return 0


if __name__ == "__main__":
    sys.exit(main())

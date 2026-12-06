"""Valilik duyuru takibi.

kocaeli.gov.tr duyuru/haber listelerini çeker, eğitimle ilgili YENİ bir duyuru
görürse Telegram'a başlık + link yollar. Görülenler data/seen.json'da tutulur.

Parser bilerek tek bir CSS sınıfına bağlı DEĞİL: header/nav/footer atılıp
kalan içerikteki, aynı alan adına giden ve başlık uzunluğunda metni olan
linkler duyuru sayılır. Böylece site teması değişse de büyük ihtimalle çalışır.

Kullanım:
    python watcher.py           # normal
    python watcher.py --test    # durumu değiştirmeden ne bulduğunu Telegram'a raporlar
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from common import (ROOT, find_keywords, html_escape, http_get, load_config, log,
                    send_telegram)

STATE_PATH = ROOT / "data" / "seen.json"
MAX_SEEN = 2000
NOISE_TAGS = ["header", "nav", "footer", "script", "style", "noscript", "form", "aside"]
SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".zip")


# --- durum ----------------------------------------------------------------
def load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            s = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        s = {}
    s.setdefault("initialized", False)
    s.setdefault("seen", {})
    s.setdefault("consecutive_failures", 0)
    s.setdefault("failure_alert_sent", False)
    return s


def save_state(s: dict) -> None:
    # en eski kayıtları budayarak dosyayı küçük tut
    if len(s["seen"]) > MAX_SEEN:
        items = sorted(s["seen"].items(), key=lambda kv: kv[1].get("first_seen", ""))
        s["seen"] = dict(items[-MAX_SEEN:])
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")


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
    """Liste sayfasından {url, title} öğelerini çıkarır."""
    domain = vcfg["izinli_alan_adi"]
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
        # aynı link birden fazla yerde (görsel + başlık) olabilir: en uzun metni al
        if key not in found or len(title) > len(found[key]["title"]):
            found[key] = {"url": abs_url, "title": title}
    return list(found.values())


def page_text(html: str) -> str:
    soup = _clean_soup(html)
    main = soup.find("main") or soup.find("article") or soup.body or soup
    return " ".join(main.get_text(" ", strip=True).split())


# --- ana akış -------------------------------------------------------------
def fetch_all(vcfg: dict) -> tuple[list[dict], list[str]]:
    items, errors = {}, []
    for url in vcfg["sayfalar"]:
        try:
            r = http_get(url, timeout=vcfg["zaman_asimi_sn"])
            r.encoding = r.apparent_encoding or r.encoding
            parsed = parse_list(r.text, r.url, vcfg)
            log.info("%s -> %d öğe", url, len(parsed))
            if not parsed:
                errors.append(f"{url}: sayfa geldi ama hiç duyuru linki çıkmadı")
            for it in parsed:
                items.setdefault(canonical(it["url"]), it)
        except Exception as e:  # noqa: BLE001 - çökmesin, logla geç
            log.warning("%s çekilemedi: %s", url, e)
            errors.append(f"{url}: {type(e).__name__}: {e}")
    return list(items.values()), errors


def match_item(item: dict, vcfg: dict, fetch_body: bool) -> list[str]:
    hits = find_keywords(item["title"], vcfg["guclu_ifadeler"] + vcfg["sadece_baslik_ifadeleri"])
    if hits or not fetch_body:
        return hits
    try:
        r = http_get(item["url"], timeout=vcfg["zaman_asimi_sn"], retries=1)
        r.encoding = r.apparent_encoding or r.encoding
        return find_keywords(page_text(r.text), vcfg["guclu_ifadeler"])
    except Exception as e:  # noqa: BLE001
        log.warning("Detay sayfası okunamadı %s: %s", item["url"], e)
        return []


def run_test(vcfg: dict) -> int:
    items, errors = fetch_all(vcfg)
    lines = ["🧪 <b>TEST</b> · Valilik takibi (gerçek veri)",
             f"Bulunan öğe: {len(items)}"]
    for it in items[:5]:
        lines.append(f"• <a href=\"{html_escape(it['url'])}\">{html_escape(it['title'][:90])}</a>")
    matches = [(it, h) for it in items if (h := match_item(it, vcfg, fetch_body=False))]
    lines.append(f"\nBaşlıkta eşleşen: {len(matches)}")
    for it, h in matches[:5]:
        lines.append(f"🔔 {html_escape(it['title'][:90])} [{', '.join(h)}]")
    if errors:
        lines.append("\n⚠️ Hatalar:\n" + html_escape("\n".join(errors))[:800])
    msg = "\n".join(lines)
    print(msg)
    send_telegram(msg)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()

    vcfg = load_config()["valilik"]
    if args.test:
        return run_test(vcfg)

    state = load_state()
    items, errors = fetch_all(vcfg)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # --- hata sayacı ---
    if not items:
        if state["failure_alert_sent"]:
            # uyarı zaten gitti; uzun kesintide her 15 dk'da commit üretmemek için dokunma
            log.warning("Hâlâ başarısız: %s", errors)
            return 0
        state["consecutive_failures"] += 1
        n = state["consecutive_failures"]
        log.warning("Çalışma başarısız (%d ardışık). %s", n, errors)
        if n >= vcfg["uyari_icin_ardisik_hata"] and not state["failure_alert_sent"]:
            if send_telegram(
                f"⚠️ <b>Valilik takibi {n} kez üst üste başarısız.</b>\n"
                "Site erişilemiyor ya da sayfa yapısı değişmiş olabilir.\n"
                f"Son hata: {html_escape('; '.join(errors))[:600]}"
            ):
                state["failure_alert_sent"] = True
        save_state(state)
        return 0  # Actions'ı kırmızıya boyama; durum dosyası commit'lensin

    if state["failure_alert_sent"]:
        send_telegram("✅ Valilik takibi tekrar çalışıyor.")
    state["consecutive_failures"] = 0
    state["failure_alert_sent"] = False

    # --- ilk çalışma: mevcutları sessizce işaretle ---
    if not state["initialized"]:
        for it in items:
            state["seen"][canonical(it["url"])] = {"title": it["title"], "first_seen": now}
        state["initialized"] = True
        save_state(state)
        log.info("İlk çalışma: %d mevcut öğe sessizce kaydedildi.", len(items))
        return 0

    # --- yeni öğeler ---
    new_items = [it for it in items if canonical(it["url"]) not in state["seen"]]
    log.info("%d yeni öğe", len(new_items))
    body_budget = vcfg["her_calismada_max_detay_sayfasi"]
    all_kw = vcfg["guclu_ifadeler"] + vcfg["sadece_baslik_ifadeleri"]
    for it in new_items:
        title_hit = bool(find_keywords(it["title"], all_kw))
        if not title_hit and body_budget <= 0:
            continue  # metni bu tur okunamadı; görülmedi say, sonraki tur bakılsın
        if not title_hit:
            body_budget -= 1
        hits = match_item(it, vcfg, fetch_body=True)
        key = canonical(it["url"])
        if hits:
            ok = send_telegram(
                "🚨 <b>Valilikten yeni duyuru!</b>\n"
                f"{html_escape(it['title'])}\n{html_escape(it['url'])}"
            )
            if not ok:
                # gönderilemediyse kaydetme; bir sonraki çalışmada tekrar denensin
                log.error("Bildirim gönderilemedi, tekrar denenecek: %s", it["url"])
                continue
            log.info("Bildirildi: %s %s", it["title"], hits)
        state["seen"][key] = {"title": it["title"], "first_seen": now,
                              "notified": bool(hits)}

    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())

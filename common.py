"""Ortak yardımcılar: config, Telegram, Türkçe metin normalizasyonu."""
import json
import logging
import os
import re
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("kar-tatili")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 kar-tatili-bot"
)


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


# --- Türkçe normalizasyon -------------------------------------------------
_TR_LOWER = str.maketrans({"I": "ı", "İ": "i"})
_ASCII_FOLD = str.maketrans("ığüşöçâîû", "igusocaiu")


def normalize(text: str) -> str:
    """Türkçe-duyarlı küçük harf + aksan katlama + boşluk/tire sadeleştirme.

    "EĞİTİM-ÖĞRETİME ARA" ve "egitim ogretime ara" aynı sonucu verir.
    """
    t = text.translate(_TR_LOWER).lower()
    t = t.replace("i̇", "i")  # combining dot artığı
    t = t.translate(_ASCII_FOLD)
    t = t.replace("-", " ").replace(" ", " ")
    return " ".join(t.split())


_WORD_RE = re.compile(r"[a-z0-9]+")
MAX_GAP = 4  # ifade kelimeleri arasına en fazla kaç kelime girebilir


def _tokens(text: str) -> list[str]:
    return _WORD_RE.findall(normalize(text))


def _phrase_in(words: list[str], phrase: list[str]) -> bool:
    """phrase kelimeleri sırayla, aralarında en fazla MAX_GAP kelime ile geçiyor mu?

    "eğitime ara" -> "Eğitime 1 (Bir) Gün Ara Verilmiştir" ile eşleşir.
    """
    if not phrase:
        return False
    for start, w in enumerate(words):
        if w != phrase[0]:
            continue
        pos, ok = start, True
        for p in phrase[1:]:
            window = words[pos + 1: pos + 2 + MAX_GAP]
            if p not in window:
                ok = False
                break
            pos = pos + 1 + window.index(p)
        if ok:
            return True
    return False


def find_keywords(text: str, keywords: list[str]) -> list[str]:
    words = _tokens(text)
    return [k for k in keywords if _phrase_in(words, _tokens(k))]


# --- HTTP -----------------------------------------------------------------
def http_get(url: str, timeout: float = 20, retries: int = 2, **kw) -> requests.Response:
    last_exc = None
    for attempt in range(retries + 1):
        try:
            r = requests.get(
                url, timeout=timeout, headers={"User-Agent": USER_AGENT}, **kw
            )
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last_exc = e
            log.warning("GET %s başarısız (deneme %d): %s", url, attempt + 1, e)
            time.sleep(2 * (attempt + 1))
    raise last_exc


# --- Telegram -------------------------------------------------------------
def html_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        log.error("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID tanımlı değil. Mesaj:\n%s", text)
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=20,
        )
        if not r.ok:
            log.error("Telegram hatası %s: %s", r.status_code, r.text[:300])
            return False
        return True
    except requests.RequestException as e:
        log.error("Telegram'a ulaşılamadı: %s", e)
        return False

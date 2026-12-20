"""Ortak yardımcılar: config, zaman, HTTP, Telegram, durum dosyaları, Türkçe eşleştirme."""
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CONFIG_PATH = ROOT / "config.json"
TZ = ZoneInfo("Europe/Istanbul")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("kar-tatili")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 kar-tatili-bot"
)

GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
         "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


# --- zaman / takvim -------------------------------------------------------
def now_tr() -> datetime:
    return datetime.now(TZ)


def parse_date(s: str) -> date:
    return date.fromisoformat(s)


def tarih_str(d: date) -> str:
    return f"{d.day} {AYLAR[d.month - 1]} {GUNLER[d.weekday()]}"


def is_school_day(d: date, cfg: dict) -> bool:
    """Hafta içi, sezon ayında ve config'teki okul-yok aralıklarının dışında mı?"""
    t = cfg["takvim"]
    if d.weekday() >= 5 or d.month not in t["sezon_aylari"]:
        return False
    for bas, bit in t["okul_yok_araliklari"]:
        if parse_date(bas) <= d <= parse_date(bit):
            return False
    return True


def next_school_day(d: date, cfg: dict, include: bool = False) -> date:
    cur = d if include else d + timedelta(days=1)
    for _ in range(60):
        if is_school_day(cur, cfg):
            return cur
        cur += timedelta(days=1)
    return cur


# --- JSON durum dosyaları -------------------------------------------------
def load_json(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")


# --- Türkçe normalizasyon ve ifade eşleştirme ------------------------------
_TR_LOWER = str.maketrans({"I": "ı", "İ": "i"})
_ASCII_FOLD = str.maketrans("ığüşöçâîû", "igusocaiu")
_WORD_RE = re.compile(r"[a-z0-9]+")
MAX_GAP = 4  # ifade kelimeleri arasına en fazla kaç kelime girebilir


def normalize(text: str) -> str:
    """Türkçe-duyarlı küçük harf + aksan katlama. "EĞİTİM-ÖĞRETİME" -> "egitim ogretime"."""
    t = text.translate(_TR_LOWER).lower().replace("i̇", "i")
    t = t.translate(_ASCII_FOLD).replace("-", " ").replace(" ", " ")
    return " ".join(t.split())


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


_GUN_RE = re.compile(r"\(?\s*(\d{1,2})\s*\)?\s*(?:\(?\s*[a-z]+\s*\)?\s*)?gun\b")


def parse_day_count(text: str) -> int:
    """"Eğitime 2 (İki) Gün Ara" -> 2. Bulamazsa 1."""
    m = _GUN_RE.search(normalize(text))
    if not m:
        return 1
    return max(1, min(7, int(m.group(1))))


# --- HTTP -----------------------------------------------------------------
_BUNDLES: dict[tuple, str] = {}


def ca_bundle(extra: list[str] | None) -> str | bool:
    """Bazı siteler (ör. istanbul.gov.tr) ara sertifikayı göndermiyor; tarayıcılar onu
    kendisi indirip zinciri tamamlıyor, Python tamamlamıyor. Bu fonksiyon certifi'nin
    kök sertifikalarına repodaki ara sertifikaları EKLEYEN bir paket dosyası üretir.
    Doğrulama kapanmaz: zincir yine güvenilen bir köke kadar kontrol edilir."""
    if not extra:
        return True
    key = tuple(sorted(extra))
    if key not in _BUNDLES:
        import tempfile

        import certifi
        parts = [Path(certifi.where()).read_text()]
        parts += [(ROOT / e).read_text() for e in key]
        f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False)
        f.write("\n".join(parts))
        f.close()
        _BUNDLES[key] = f.name
    return _BUNDLES[key]


_TEKRAR_KODLARI = {429, 500, 502, 503, 504}


def _bekleme(resp, attempt: int, base: float, cap: float) -> float:
    """Kaç saniye beklenecek. 429/5xx'te sunucu Retry-After veriyorsa ona uy; vermiyorsa
    katlanarak artan bekleme (base, 2*base, 4*base...). Hepsi cap ile sınırlı."""
    if resp is not None and resp.status_code in _TEKRAR_KODLARI:
        ra = resp.headers.get("Retry-After", "")
        if ra.strip().isdigit():
            return min(cap, max(1.0, float(ra)))
        return min(cap, base * (2 ** attempt))
    return 2 * (attempt + 1)


def http_get(url: str, timeout: float = 20, retries: int = 2, headers=None,
             backoff: float = 2, max_wait: float = 60, **kw):
    """Hata olursa tekrar dener. 429 (çok fazla istek) ve 5xx'te daha uzun bekler:
    GitHub Actions makineleri ortak IP kullandığı için Open-Meteo bazen 429 dönüyor
    (20 Aralık 2026 akşam tahmini 2+4 sn bekleyip pes etti)."""
    last_exc = None
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries + 1):
        resp = None
        try:
            resp = requests.get(url, timeout=timeout, headers=h, **kw)
            resp.raise_for_status()
            return resp
        except requests.RequestException as e:
            last_exc = e
            if resp is None:  # bağlantı hatası vb.; HTTP yanıtı olmayabilir
                resp = getattr(e, "response", None)
            detay = ""
            if resp is not None and resp.status_code in _TEKRAR_KODLARI:
                detay = " | " + (resp.text or "")[:200].replace("\n", " ")
            log.warning("GET %s başarısız (deneme %d): %s%s", url, attempt + 1, e, detay)
            if attempt < retries:
                time.sleep(_bekleme(resp, attempt, backoff, max_wait))
    raise last_exc


# --- Telegram -------------------------------------------------------------
def html_escape(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def chat_ids() -> list[str]:
    raw = os.environ.get("TELEGRAM_CHAT_ID", "")
    return [c.strip() for c in raw.split(",") if c.strip()]


_CHAT_TYPES: dict[str, str | None] = {}


def chat_type(chat_id: str) -> str | None:
    """'private' | 'group' | 'supergroup' | 'channel' (Telegram getChat), bilinmiyorsa None."""
    if chat_id not in _CHAT_TYPES:
        info = tg("getChat", {"chat_id": chat_id})
        _CHAT_TYPES[chat_id] = info.get("type") if info else None
    return _CHAT_TYPES[chat_id]


def game_chat_id() -> str | None:
    """Oyun anketinin gideceği chat.

    TELEGRAM_OYUN_CHAT_ID verilmişse o. Yoksa TELEGRAM_CHAT_ID listesindeki ilk grup.
    Kanallar atlanır: kanalda anketler anonim olmak zorunda, kimin ne dediği görülemez.
    Grup yoksa ilk kişisel sohbet (tek kişilik oyun).
    """
    env = os.environ.get("TELEGRAM_OYUN_CHAT_ID", "").strip()
    if env:
        return env
    ids = chat_ids()
    for c in ids:
        if c.startswith("-") or c.startswith("@"):
            if chat_type(c) in ("group", "supergroup"):
                return c
    privates = [c for c in ids if c.isdigit()]
    return privates[0] if privates else None


def admin_id() -> str | None:
    env = os.environ.get("TELEGRAM_ADMIN_ID", "").strip()
    if env:
        return env
    privates = [c for c in chat_ids() if c.lstrip().isdigit()]
    return privates[0] if privates else None


def tg(method: str, payload: dict, timeout: float = 30) -> dict | None:
    """Telegram Bot API çağrısı. Hata olursa loglar ve None döner (çökmez)."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        log.error("TELEGRAM_BOT_TOKEN yok. %s: %s", method, str(payload)[:500])
        return None
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}",
                          json=payload, timeout=timeout)
        data = r.json()
        if not data.get("ok"):
            log.error("Telegram %s hatası: %s", method, str(data)[:300])
            return None
        return data.get("result")
    except (requests.RequestException, ValueError) as e:
        log.error("Telegram %s ulaşılamadı: %s", method, e)
        return None


def send_message(chat_id, text: str, reply_to: int | None = None) -> dict | None:
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to,
                                       "allow_sending_without_reply": True}
    return tg("sendMessage", payload)


def send_telegram(text: str) -> bool:
    """Tüm chat'lere gönderir. En az biri başarılıysa True."""
    ids = chat_ids()
    if not ids:
        log.error("TELEGRAM_CHAT_ID tanımlı değil. Mesaj:\n%s", text)
        return False
    results = [send_message(c, text) is not None for c in ids]
    return any(results)

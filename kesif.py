"""Bakım aracı: bir sayfadaki linkleri listeler (yeni liste sayfası ararken).

    python kesif.py https://www.kocaeli.gov.tr/ [aranacak kelime ...]

Varsayılan olarak "basin", "duyuru", "tatil", "aciklama" geçen linkleri ve
metinleri yazar. GitHub'da "Sayfa keşfi" workflow'uyla çalıştırılır.
"""
import sys

from bs4 import BeautifulSoup

from common import http_get, normalize


def main() -> int:
    url = sys.argv[1]
    words = [normalize(w) for w in (sys.argv[2:] or ["basin", "duyuru", "tatil", "aciklama"])]
    r = http_get(url, timeout=25, retries=1)
    r.encoding = r.apparent_encoding or r.encoding
    html = r.text
    print(f"URL: {r.url}  durum: {r.status_code}  boyut: {len(html)}")
    soup = BeautifulSoup(html, "html.parser")
    seen = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = " ".join(a.get_text(" ", strip=True).split()) or a.get("title", "")
        blob = normalize(f"{href} {text}")
        if any(w in blob for w in words) and (href, text) not in seen:
            seen.add((href, text))
            print(f"LINK {href} | {text[:90]}")
    # metin içinde geçen ama link olmayan yerler (slider, popup vb.)
    for w in words:
        i = normalize(html).find(w)
        if i >= 0:
            print(f"HAM '{w}' ilk geçiş: ...{normalize(html)[max(0, i - 120):i + 120]}...")
    return 0


if __name__ == "__main__":
    sys.exit(main())

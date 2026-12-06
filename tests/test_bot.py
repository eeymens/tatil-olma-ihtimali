"""Ağ gerektirmeyen birim testleri:  python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import find_keywords, load_config, normalize  # noqa: E402
from forecast import build_message, extract_day, score  # noqa: E402
from watcher import parse_list  # noqa: E402

CFG = load_config()


def fake_weather(day="2026-12-07", snow=0.0, precip=0.0, tmin=5.0, tmax=10.0,
                 night_temp=4.0, night_precip=0.0, gust=20.0):
    hours, temp, pr, sn, ws, wg = [], [], [], [], [], []
    for d in ("2026-12-06", day):
        for h in range(24):
            hours.append(f"{d}T{h:02d}:00")
            night = d == day and h < 8
            temp.append(night_temp if night else tmax)
            pr.append(night_precip / 8 if night else 0.0)
            sn.append(0.0)
            ws.append(gust / 2)
            wg.append(gust)
    return {
        "daily": {"time": ["2026-12-06", day], "snowfall_sum": [0, snow],
                  "precipitation_sum": [0, precip], "temperature_2m_min": [0, tmin],
                  "temperature_2m_max": [0, tmax]},
        "hourly": {"time": hours, "temperature_2m": temp, "precipitation": pr,
                   "snowfall": sn, "wind_speed_10m": ws, "wind_gusts_10m": wg},
    }


class TestNormalize(unittest.TestCase):
    def test_turkish(self):
        self.assertEqual(normalize("EĞİTİM-ÖĞRETİME ARA"), "egitim ogretime ara")
        self.assertEqual(normalize("Okullar TATİL"), "okullar tatil")

    def test_keywords(self):
        t = "Kar Yağışı Nedeniyle Eğitim-Öğretime 1 (Bir) Gün Ara Verilmiştir"
        self.assertEqual(find_keywords(t, ["öğretime ara", "eğitim öğretime ara"]),
                         ["öğretime ara", "eğitim öğretime ara"])
        t2 = "İLİMİZDE EĞİTİME 2 (İKİ) GÜN ARA VERİLDİ"
        self.assertTrue(find_keywords(t2, ["eğitime ara"]))
        self.assertTrue(find_keywords("Okullar tatil edildi", ["okullar tatil"]))
        # "eğitim" tek başına sadece tam kelime: "eğitime" ile eşleşmez
        self.assertFalse(find_keywords("Eğitime ara", ["eğitim"]))
        # alakasız: araç
        self.assertFalse(find_keywords("Eğitim aracı teslim edildi", ["eğitime ara"]))


class TestForecast(unittest.TestCase):
    def run_case(self, **kw):
        w = extract_day(fake_weather(**kw), "2026-12-07", 0, 8)
        pct, contrib = score(w, CFG)
        return pct, w, contrib

    def test_clear_day_low(self):
        pct, *_ = self.run_case()
        self.assertEqual(pct, 0)

    def test_heavy_snow_high(self):
        pct, w, c = self.run_case(snow=12, precip=12, tmin=-4, tmax=0,
                                  night_temp=-4, night_precip=6, gust=50)
        self.assertGreaterEqual(pct, 80)
        msg = build_message(w, pct, c, CFG, test=True)
        self.assertIn("TEST", msg)
        self.assertIn(f"%{pct}", msg)

    def test_freezing_rain_mid(self):
        pct, *_ = self.run_case(precip=4, tmin=-1, tmax=3, night_temp=-1, night_precip=3)
        self.assertTrue(25 <= pct <= 60, pct)


class TestParser(unittest.TestCase):
    HTML = """
    <html><body>
      <header><a href="/duyurular">Duyurular sayfası bağlantısı</a></header>
      <nav><a href="/vali-hakkinda-uzun-baslik">Valimiz hakkında uzun başlık</a></nav>
      <main>
        <div class="list">
          <a href="/egitime-ara-verilmistir"><img src="x.jpg"></a>
          <a href="/egitime-ara-verilmistir">Kar Yağışı Nedeniyle Eğitime Ara Verilmiştir</a>
          <a href="https://www.kocaeli.gov.tr/trafik-tedbirleri/">Trafik Tedbirleri Hakkında Duyuru</a>
          <a href="https://baska-site.gov.tr/x">Başka sitedeki uzun bir başlık</a>
          <a href="/duyurular?page=2">Sonraki sayfa uzun metin</a>
          <a href="/dosya.jpg">Görsel dosyasına giden uzun başlık</a>
        </div>
      </main>
      <footer><a href="/kvkk-aydinlatma-metni">KVKK aydınlatma metni linki</a></footer>
    </body></html>"""

    def test_parse(self):
        items = parse_list(self.HTML, "https://www.kocaeli.gov.tr/duyurular", CFG["valilik"])
        titles = sorted(i["title"] for i in items)
        self.assertEqual(titles, ["Kar Yağışı Nedeniyle Eğitime Ara Verilmiştir",
                                  "Trafik Tedbirleri Hakkında Duyuru"])


if __name__ == "__main__":
    unittest.main()

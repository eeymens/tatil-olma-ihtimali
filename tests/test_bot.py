"""Ağ gerektirmeyen testler:  python -m unittest discover tests"""
import os
import random
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import common  # noqa: E402
import forecast  # noqa: E402
import game  # noqa: E402
import history  # noqa: E402
import mgm  # noqa: E402
import model  # noqa: E402
import watcher  # noqa: E402
from common import TZ, find_keywords, load_config, normalize, parse_day_count  # noqa: E402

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


class TempData(unittest.TestCase):
    """Her test kendi geçici data/ klasöründe çalışsın."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.patches = [
            mock.patch.object(history, "PATH", d / "history.csv"),
            mock.patch.object(game, "STATE", d / "game.json"),
            mock.patch.object(model, "MODEL_PATH", d / "model.json"),
            mock.patch.object(watcher, "STATE_PATH", d / "seen.json"),
            mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "x",
                                         "TELEGRAM_CHAT_ID": "111,-100222"}),
        ]
        for p in self.patches:
            p.start()
        self.sent = []

        def fake_tg(method, payload, timeout=30):
            self.sent.append((method, payload))
            if method == "sendPoll":
                return {"poll": {"id": "P1"}, "chat": {"id": -100222}, "message_id": 55}
            if method == "getUpdates":
                return self.updates
            return {"message_id": 1}
        self.updates = []
        for mod in (common, game, watcher):
            p = mock.patch.object(mod, "tg", side_effect=fake_tg)
            p.start()
            self.patches.append(p)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def texts(self):
        return [p.get("text", p.get("question", "")) for _, p in self.sent]


class TestText(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize("EĞİTİM-ÖĞRETİME ARA"), "egitim ogretime ara")

    def test_keywords(self):
        t = "Kar Yağışı Nedeniyle Eğitim-Öğretime 1 (Bir) Gün Ara Verilmiştir"
        self.assertEqual(find_keywords(t, ["öğretime ara", "eğitim öğretime ara"]),
                         ["öğretime ara", "eğitim öğretime ara"])
        self.assertTrue(find_keywords("İLİMİZDE EĞİTİME 2 (İKİ) GÜN ARA VERİLDİ", ["eğitime ara"]))
        self.assertFalse(find_keywords("Eğitim aracı teslim edildi", ["eğitime ara"]))
        kw = CFG["valilik"]["guclu_ifadeler"] + CFG["valilik"]["sadece_baslik_ifadeleri"]
        for t in ["İstanbul Kent Üniversitesi Eğitim Duyurusu",
                  "04.12.2026 İzmit Halk Eğitim Müdürü Sadık İskender ve Beraberindeki Konuklar"]:
            self.assertFalse(find_keywords(t, kw), t)

    def test_day_count(self):
        self.assertEqual(parse_day_count("Eğitime 2 (İki) Gün Ara Verilmiştir"), 2)
        self.assertEqual(parse_day_count("eğitime 1 gün ara"), 1)
        self.assertEqual(parse_day_count("Okullar tatil edildi"), 1)


class TestForecast(unittest.TestCase):
    def run_case(self, uyari=0, kis=False, **kw):
        w = forecast.extract_day(fake_weather(**kw), "2026-12-07", 0, 8)
        w["uyari_seviye"], w["uyari_kis"] = uyari, kis
        return forecast.score(w, CFG)[0]

    def test_scores(self):
        self.assertEqual(self.run_case(), 0)
        heavy = self.run_case(snow=12, precip=12, tmin=-4, tmax=0, night_temp=-4,
                              night_precip=6, gust=50, uyari=2, kis=True)
        self.assertGreaterEqual(heavy, 85)
        mid = self.run_case(precip=4, tmin=-1, tmax=3, night_temp=-1, night_precip=3)
        self.assertTrue(10 <= mid <= 55, mid)
        self.assertGreater(self.run_case(uyari=2, kis=True), 10)

    def test_mgm_missing_renormalizes(self):
        w = forecast.extract_day(fake_weather(snow=12), "2026-12-07", 0, 8)
        w["uyari_seviye"] = None
        a = CFG["tahmin"]["agirliklar"]
        # sadece kar tam puan (tmax 10°C: soğuk+yağış yok); uyarı ağırlığı paydadan çıkar
        self.assertEqual(forecast.score(w, CFG)[0], round(100 * a["kar"] / (1 - a["uyari"])))


class TestForecastV2(unittest.TestCase):
    def test_worst_case(self):
        a = forecast.extract_day(fake_weather(snow=0, night_temp=3), "2026-12-07", 0, 8)
        b = forecast.extract_day(fake_weather(snow=7, night_temp=-3, night_precip=2),
                                 "2026-12-07", 0, 8)
        w = forecast.worst_case([a, b], ["İzmit", "Kandıra"])
        self.assertEqual((w["snow_cm"], w["kar_nokta"], w["izmit_snow_cm"]), (7, "Kandıra", 0))
        self.assertEqual(w["night_tmin"], -3)

    def test_coldest_district_is_named(self):
        # Aralık 2026: mesaj "gece -1°" diyordu ama bu en soğuk ilçenin değeriydi, İzmit değil
        izmit = forecast.extract_day(fake_weather(night_temp=2.4, tmin=2.4), "2026-12-07", 0, 8)
        kandira = forecast.extract_day(fake_weather(night_temp=-0.6, tmin=-0.6), "2026-12-07", 0, 8)
        w = forecast.worst_case([izmit, kandira], ["İzmit", "Kandıra"])
        self.assertEqual((w["soguk_nokta"], w["night_tmin"], w["izmit_night_tmin"]),
                         ("Kandıra", -0.6, 2.4))
        self.assertEqual(w["nokta_gece_min"], {"İzmit": 2.4, "Kandıra": -0.6})
        w.update({"uyari_seviye": 0, "uyari_kis": False, "uyari_hadise": ""})
        pct, contrib = forecast.score(w, CFG)
        res = {"date": datetime(2026, 12, 7).date(), "w": w, "pct": pct, "contrib": contrib,
               "model": None, "school_day": True}
        with mock.patch.object(forecast.komsu, "current_pct", return_value=None):
            msg = forecast.build_message(res, CFG, test=False)
        self.assertIn("min -0.6° (Kandıra; İzmit 2.4°)", msg)
        self.assertIn("-0.6° (Kandıra; İzmit 2.4°) / 10°", msg)
        # tek sebep hafif don ve ihtimal düşükse tatil sebebi gibi yazılmasın
        r = forecast.reason(w, pct, contrib)
        self.assertIn("Normal bir okul günü", r)
        self.assertIn("Kandıra", r)
        self.assertNotIn("düşüyor", r)

    def test_izmit_coldest_no_suffix(self):
        a = forecast.extract_day(fake_weather(night_temp=-0.04), "2026-12-07", 0, 8)
        b = forecast.extract_day(fake_weather(night_temp=3), "2026-12-07", 0, 8)
        w = forecast.worst_case([a, b], ["İzmit", "Kandıra"])
        self.assertEqual(forecast._yer(w, "soguk_nokta", "izmit_night_tmin"), "")
        self.assertEqual(forecast.deg(w["night_tmin"]), "0.0")  # "-0.0" değil

    def test_don_still_named_when_it_matters(self):
        w = forecast.extract_day(fake_weather(night_temp=-4, tmin=-4, tmax=3, precip=4,
                                              night_precip=3), "2026-12-07", 0, 8)
        w = forecast.worst_case([w], ["İzmit"])
        w["uyari_seviye"], w["uyari_kis"] = 0, False
        pct, contrib = forecast.score(w, CFG)
        self.assertGreaterEqual(pct, 10)
        self.assertNotIn("Normal bir okul günü", forecast.reason(w, pct, contrib))

    def test_winter_warning_floor(self):
        # 7 Aralık 2026 senaryosu: İzmit'te kar yok gibi ama MGM sarı kar uyarısı var
        w = forecast.extract_day(fake_weather(precip=7, tmin=2, tmax=4, night_temp=3),
                                 "2026-12-07", 0, 8)
        w.update({"uyari_seviye": 1, "uyari_kis": True})
        self.assertEqual(forecast.score(w, CFG)[0], 50)
        w.update({"uyari_seviye": 2})
        self.assertEqual(forecast.score(w, CFG)[0], 75)
        w.update({"uyari_seviye": 2, "uyari_kis": False})  # rüzgar uyarısı: taban yok
        self.assertLess(forecast.score(w, CFG)[0], 50)

    def test_cold_wet_component(self):
        # 6 Şubat 2025 tipi: kar yok, gündüz 5°C, 15 mm yağış -> eskiden %4'tü
        def pct(**kw):
            w = forecast.extract_day(fake_weather(**kw), "2026-12-07", 0, 8)
            w.update({"uyari_seviye": None, "uyari_kis": None})
            return forecast.score(w, CFG)
        p, contrib = pct(precip=15, tmin=0.5, tmax=5.1, night_temp=0.7)
        self.assertGreaterEqual(p, 35)
        self.assertEqual(max(contrib, key=contrib.get), "soguk_yagis")
        # ikisi birlikte olmalı: soğuk ama kuru, ya da yağışlı ama ılık gün puan almaz
        self.assertEqual(pct(precip=0, tmin=-1, tmax=3, night_temp=3)[1]["soguk_yagis"], 0)
        self.assertEqual(pct(precip=20, tmin=6, tmax=12, night_temp=7)[1]["soguk_yagis"], 0)
        # sıradan kış günü (12°C, hafif yağmur) düşük kalmalı
        self.assertLess(pct(precip=5, tmin=7, tmax=12, night_temp=8)[0], 10)

    def test_other_warning_floor(self):
        # 15 Ekim 2026: turuncu sağanak uyarısı, sıcak hava -> kış tabanı değil, diğer taban
        w = forecast.extract_day(fake_weather(precip=60, tmin=15, tmax=17, night_temp=16),
                                 "2026-12-07", 0, 8)
        w.update({"uyari_seviye": 2, "uyari_kis": False})
        self.assertEqual(forecast.score(w, CFG)[0], CFG["tahmin"]["diger_uyari_taban_pct"]["2"])
        w["uyari_seviye"] = 1  # sarı yağmur uyarısının tabanı yok
        self.assertLess(forecast.score(w, CFG)[0], 20)

    def test_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(CFG["tahmin"]["agirliklar"].values()), 1.0, places=6)

    def test_recompute_script(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import kural_yeniden_hesapla as k
        rows = [{"tarih": "2025-02-06", "snow_cm": "0", "precip_mm": "14.9", "tmin": "0.5",
                 "tmax": "5.1", "night_tmin": "0.7", "night_icy_mm": "0",
                 "night_snow_cm": "0", "night_gust_max": "38.5", "uyari_seviye": "",
                 "uyari_kis": "", "kural_pct": "4"},
                {"tarih": "2026-12-07", "snow_cm": "0", "precip_mm": "7", "tmin": "2",
                 "tmax": "4", "night_tmin": "3", "night_icy_mm": "0", "night_snow_cm": "0",
                 "night_gust_max": "20", "uyari_seviye": "1", "uyari_kis": "1",
                 "kural_pct": "50"}]
        ch = k.recompute(CFG, rows)
        self.assertEqual(ch[0][0], "2025-02-06")
        self.assertGreater(int(rows[0]["kural_pct"]), 30)
        self.assertGreaterEqual(int(rows[1]["kural_pct"]), 50)  # kış tabanı korunur

    def test_quiet_months(self):
        from datetime import date
        res = {"date": date(2026, 10, 20), "pct": 5, "model": None}
        with mock.patch.object(game, "load", return_value={"tatil_bitis": None}):
            self.assertTrue(forecast.is_quiet(res, CFG))
            self.assertFalse(forecast.is_quiet({**res, "pct": 45}, CFG))
            self.assertFalse(forecast.is_quiet({**res, "date": date(2026, 12, 8)}, CFG))
        self.assertTrue(common.is_school_day(date(2026, 10, 20), CFG))
        self.assertFalse(common.is_school_day(date(2027, 4, 23), CFG))

    def test_target_date(self):
        self.assertEqual(forecast.target_date(datetime(2026, 12, 6, 19, 43, tzinfo=TZ)).day, 7)
        self.assertEqual(forecast.target_date(datetime(2026, 12, 7, 2, 9, tzinfo=TZ)).day, 7)


class TestMGM(unittest.TestCase):
    def test_parse_generic(self):
        data = [
            {"weather": {"yellow": ["kar"], "orange": ["ruzgar"]},
             "towns": {"yellow": [94101, 94105], "orange": [93401]},
             "begin": "2026-12-07T00:00:00", "end": "2026-12-07T23:59:00"},
            {"weather": {"red": ["yagmur"]}, "towns": {"red": [90601]}},
        ]
        a = mgm.parse_alerts(data, 41, "Kocaeli")
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["level"], 1)
        self.assertEqual(a[0]["hazards"], ["kar"])
        s = mgm.summarize(a)
        self.assertTrue(s["winter"])
        self.assertTrue(mgm.should_notify(a[0], CFG))

    def test_parse_text_names(self):
        data = {"alerts": [{"seviye": {"turuncu": {"iller": ["Kocaeli", "Sakarya"]}},
                            "hadise": "Kuvvetli Rüzgar ve Fırtına"}]}
        a = mgm.parse_alerts(data, 41, "Kocaeli")
        self.assertEqual((a[0]["level"], a[0]["hazards"]), (2, ["rüzgar"]))


class TestParser(unittest.TestCase):
    HTML = """<html><body>
      <header><a href="/duyurular">Duyurular sayfası bağlantısı</a></header>
      <nav><a href="/vali-hakkinda-uzun-baslik">Valimiz hakkında uzun başlık</a></nav>
      <main>
        <a href="/egitime-ara-verilmistir"><img src="x.jpg"></a>
        <a href="/egitime-ara-verilmistir">Kar Yağışı Nedeniyle Eğitime Ara Verilmiştir</a>
        <a href="https://www.kocaeli.gov.tr/trafik-tedbirleri/">Trafik Tedbirleri Hakkında Duyuru</a>
        <a href="https://baska-site.gov.tr/x">Başka sitedeki uzun bir başlık</a>
        <a href="/duyurular?page=2">Sonraki sayfa uzun metin</a>
      </main>
      <footer><a href="/kvkk-aydinlatma-metni">KVKK aydınlatma metni linki</a></footer>
    </body></html>"""

    def test_parse(self):
        items = watcher.parse_list(self.HTML, "https://www.kocaeli.gov.tr/duyurular",
                                   CFG["valilik"])
        self.assertEqual(sorted(i["title"] for i in items),
                         ["Kar Yağışı Nedeniyle Eğitime Ara Verilmiştir",
                          "Trafik Tedbirleri Hakkında Duyuru"])


def make_res(day="2026-12-07", pct=70):
    w = forecast.extract_day(fake_weather(day=day, snow=8), day, 0, 8)
    w.update({"uyari_seviye": 1, "uyari_kis": True, "uyari_hadise": "kar"})
    return {"date": datetime.fromisoformat(day).date(), "w": w, "pct": pct, "contrib": {},
            "model": None, "school_day": True}


class TestGameFlow(TempData):
    def test_full_evening(self):
        res = make_res()
        history.upsert(res)
        game.on_forecast(res, CFG)
        self.assertIn("sendPoll", [m for m, _ in self.sent])
        self.assertIn("🤖 Bot: Evet (%70)", self.texts()[-1])

        # iki arkadaş oy veriyor + /skor komutu
        self.updates = [
            {"update_id": 10, "poll_answer": {"poll_id": "P1", "option_ids": [0],
                                              "user": {"id": 1, "first_name": "Ali"}}},
            {"update_id": 11, "poll_answer": {"poll_id": "P1", "option_ids": [1],
                                              "user": {"id": 2, "first_name": "Ece"}}},
            {"update_id": 12, "message": {"message_id": 9, "text": "/id@kar_bot",
                                          "chat": {"id": -100222}, "from": {"id": 1}}},
        ]
        game.handle_updates(CFG, lambda: "x")
        st = game.load()
        self.assertEqual(st["offset"], 13)
        self.assertEqual(st["days"]["2026-12-07"]["answers"], {"1": 1, "2": 0})
        self.assertIn("-100222", self.texts()[-1])

        # 21:30'da valilik 2 günlük ara verdi
        now = datetime(2026, 12, 6, 21, 30, tzinfo=TZ)
        game.on_holiday_signal(CFG, 2, now, "Eğitime 2 Gün Ara")
        st = game.load()
        self.assertEqual(st["days"]["2026-12-07"]["sonuc"], 1)
        self.assertEqual(st["tatil_bitis"], "2026-12-08")
        self.assertIn("stopPoll", [m for m, _ in self.sent])
        sonuc = self.texts()[-1]
        self.assertIn("Ali", sonuc)
        self.assertIn("🤖 Bot", sonuc)
        self.assertNotIn("Ece", sonuc.split("Bilenler:")[1].split("\n")[0])
        self.assertEqual(history.rows()[0]["etiket"], "1")

        # ertesi akşam: 8 Aralık zaten tatil -> anket yok, etiket 1
        self.sent.clear()
        res2 = make_res("2026-12-08")
        history.upsert(res2)
        game.on_forecast(res2, CFG)
        self.assertNotIn("sendPoll", [m for m, _ in self.sent])
        self.assertEqual({r["tarih"]: r["etiket"] for r in history.rows()}["2026-12-08"], "1")

        # puan tablosu
        board = game.scoreboard(game.load())
        self.assertIn("Ali — 1/1", board)
        self.assertIn("Ece — 0/1", board)

    def test_deadline_no_holiday(self):
        res = make_res("2026-12-09", pct=20)
        history.upsert(res)
        game.on_forecast(res, CFG)
        game.check_deadlines(CFG, datetime(2026, 12, 9, 9, 0, tzinfo=TZ))
        self.assertIsNone(game.load()["days"]["2026-12-09"]["sonuc"])
        game.check_deadlines(CFG, datetime(2026, 12, 9, 10, 5, tzinfo=TZ))
        self.assertEqual(game.load()["days"]["2026-12-09"]["sonuc"], 0)
        self.assertEqual(history.rows()[0]["etiket"], "0")

    def test_admin_override(self):
        res = make_res("2026-12-09", pct=20)
        history.upsert(res)
        game.on_forecast(res, CFG)
        self.updates = [{"update_id": 1, "message": {"message_id": 3, "text": "/sonuc evet",
                                                     "chat": {"id": 111}, "from": {"id": 999}}},
                        {"update_id": 2, "message": {"message_id": 4, "text": "/sonuc evet",
                                                     "chat": {"id": 111}, "from": {"id": 111}}}]
        game.handle_updates(CFG, lambda: "x")
        self.assertEqual(game.load()["days"]["2026-12-09"]["sonuc"], 1)
        self.assertTrue(any("sadece admin" in t for t in self.texts()))


class TestChannelSkip(TempData):
    def test_channel_not_game_chat(self):
        common._CHAT_TYPES.clear()
        types = {"@kanal": "channel", "-100222": "supergroup"}
        with mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "111,@kanal,-100222"}), \
             mock.patch.object(common, "tg", side_effect=lambda m, p, timeout=30:
                               {"type": types.get(p["chat_id"])}):
            self.assertEqual(common.game_chat_id(), "-100222")
        common._CHAT_TYPES.clear()
        with mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "111,@kanal"}), \
             mock.patch.object(common, "tg", side_effect=lambda m, p, timeout=30:
                               {"type": types.get(p["chat_id"])}):
            self.assertEqual(common.game_chat_id(), "111")
        common._CHAT_TYPES.clear()


class TestModel(TempData):
    def test_train_and_predict(self):
        random.seed(1)
        for i in range(40):
            snow = random.uniform(0, 15)
            res = make_res(f"2026-12-{(i % 28) + 1:02d}" if i < 28 else f"2027-02-{i - 20:02d}")
            res["w"]["snow_cm"] = snow
            res["pct"] = int(min(100, snow * 6))
            history.upsert(res)
            history.set_label(res["date"].isoformat(), int(snow > 7))
        rep = model.train(CFG)
        self.assertEqual(rep["durum"], "tamam")
        self.assertGreater(rep["isabet_model"], 0.8)
        common.save_json(model.MODEL_PATH, rep)
        w = dict(make_res()["w"], snow_cm=14)
        self.assertGreater(model.predict(w)["pct"], 70)
        self.assertIn("Model eğitildi", model.report(rep, False))

    def test_not_enough(self):
        self.assertEqual(model.train(CFG)["durum"], "yetersiz_veri")

    def test_unknown_warning_is_not_zero(self):
        # Geçmiş günlerin MGM uyarısı bilinmiyor: boş kalmalı, 0 ("uyarı yok") sayılmamalı.
        # Bilinmeyen değer o özelliğin ağırlığını hiç etkilememeli.
        X = [[1.0, None], [2.0, None], [3.0, 1.0], [4.0, 1.0], [0.0, 0.0]]
        y = [0, 1, 1, 1, 0]
        p = model.fit(X, y, 0.05, iters=200)
        self.assertEqual(p["bilinen"], [5, 3])
        self.assertAlmostEqual(p["mean"][1], 2 / 3)
        # bilinmeyen uyarıyla tahmin = uyarı ortalamadaymış gibi
        self.assertAlmostEqual(model.prob(p, [2.0, None]), model.prob(p, [2.0, 2 / 3]))

        res = make_res("2025-02-20")
        res["w"].update({"uyari_seviye": None, "uyari_kis": None})
        res["kaynak"] = "gecmis"
        history.upsert(res)
        r = history.rows()[0]
        self.assertEqual((r["uyari_seviye"], r["uyari_kis"], r["kaynak"]), ("", "", "gecmis"))
        self.assertIsNone(model._x(r)[history.FEATURES.index("uyari_seviye")])


class TestModelGuards(TempData):
    def test_sign_constraint(self):
        # Veride kar arttıkça tatil azalıyor gibi görünse bile '+' kısıtlı ağırlık eksiye düşmez.
        X = [[10.0, 5.0], [8.0, 6.0], [0.0, -2.0], [0.5, -3.0], [0.0, 8.0], [1.0, -1.0]]
        y = [0, 0, 1, 1, 0, 1]
        free = model.fit(X, y, 0.01, iters=500)
        tied = model.fit(X, y, 0.01, iters=500, signs=["+", ""])
        self.assertLess(free["w"][0], 0)
        self.assertGreaterEqual(tied["w"][0], 0)

    def test_game_needs_enough_holidays(self):
        rep = {"durum": "tamam", "params": {"w": [0.0] * len(history.FEATURES)}, "n": 30,
               "pozitif": 9, "kaynaklar": {}, "zor_gun": 10, "isabet_model": 0.7,
               "isabet_kural": 0.5, "brier_model": 0.2, "brier_kural": 0.3,
               "daha_iyi": True, "oynar": False, "oyun_min_tatil": 15}
        self.assertIn("oyunda kurallar oynuyor", model.report(rep, False))
        res = make_res(pct=20)
        res["model"] = {"pct": 90, "n": 30, "daha_iyi": True, "oynar": False}
        self.assertEqual(forecast.bot_vote(res), (20, 0))
        res["model"]["oynar"] = True
        self.assertEqual(forecast.bot_vote(res), (90, 1))


class TestBackfillFile(TempData):
    def test_file_mode(self):
        import backfill
        d = Path(self.tmp.name)
        f = d / "etiket.csv"
        f.write_text("tarih,etiket,uyari,kis,tur,not,kaynak\n"
                     "2025-02-20,1,,,tatil,x,\n"
                     "2024-12-10,0,,,normal_aday,x,\n"
                     "2024-12-11,0,,,normal_aday,x,\n"
                     "2026-12-07,1,,,tatil,x,\n", encoding="utf-8")
        canli = make_res("2026-12-07")
        history.upsert(canli)
        history.set_label("2026-12-07", 1)
        snowy = forecast.extract_day(fake_weather(day="2025-02-20", snow=8, night_temp=-2,
                                                  night_precip=4), "2025-02-20", 0, 8)
        clear = forecast.extract_day(fake_weather(day="2024-12-10"), "2024-12-10", 0, 8)
        clear.update(kar_nokta="İzmit")
        snowy.update(kar_nokta="Kartepe")
        weather = {"2025-02-20": snowy, "2024-12-10": clear,
                   "2024-12-11": dict(snowy, date="2024-12-11")}
        with mock.patch.object(backfill, "fetch_day", side_effect=lambda c, dd: weather[dd.isoformat()]):
            lines = backfill.run_file(CFG, str(f))
        rows = {r["tarih"]: r for r in history.rows()}
        self.assertEqual(rows["2025-02-20"]["etiket"], "1")
        self.assertEqual(rows["2025-02-20"]["kaynak"], "gecmis")
        self.assertEqual(rows["2025-02-20"]["uyari_seviye"], "")
        self.assertEqual(rows["2024-12-10"]["kaynak"], "varsayim")
        self.assertNotIn("2024-12-11", rows)           # karlı "normal" gün atlandı
        self.assertEqual(rows["2026-12-07"]["uyari_seviye"], "1")  # canlı kayıt ezilmedi
        self.assertIn("Atlananlar", "\n".join(lines))


class TestWatcherFlow(TempData):
    def test_sources(self):
        pages = {"Kocaeli": [{"url": "https://www.kocaeli.gov.tr/eski", "title": "Eski duyuru başlığı uzun"}],
                 "İstanbul": [{"url": "https://www.istanbul.gov.tr/eski", "title": "İstanbul eski duyuru"}]}
        cfg = dict(CFG, valilik=dict(CFG["valilik"], kaynaklar=[
            {"ad": "Kocaeli", "birincil": True, "sayfalar": ["k"]},
            {"ad": "İstanbul", "sayfalar": ["i"]}]), mgm=dict(CFG["mgm"], aktif=False))
        with mock.patch.object(watcher, "fetch_source",
                               side_effect=lambda src, v: ([{"sayfa": "liste", **i} for i in pages[src["ad"]]], [])), \
             mock.patch.object(watcher, "fetch_body",
                               return_value="Yarın eğitime 1 (bir) gün ara verilmiştir"), \
             mock.patch.object(watcher, "load_config", return_value=cfg), \
             mock.patch.object(sys, "argv", ["w"]):
            watcher.main()
            self.assertEqual([m for m, _ in self.sent if m == "sendMessage"], [])
            pages["İstanbul"].append({"url": "https://www.istanbul.gov.tr/yeni",
                                      "title": "Kar Yağışı Nedeniyle Eğitime Ara Verilmiştir"})
            pages["Kocaeli"].append({"url": "https://www.kocaeli.gov.tr/basin-12",
                                     "title": "Basın Açıklaması (Kar Yağışı Hk.)"})
            watcher.main()
            msgs = self.texts()
            self.assertTrue(any("Komşu il: İstanbul" in t for t in msgs))
            self.assertTrue(any("Kocaeli Valiliğinden" in t for t in msgs))
            n = len(self.sent)
            watcher.main()
            self.assertEqual(len([s for s in self.sent[n:] if s[0] == "sendMessage"]), 0)

            # kaynağa sonradan yeni bir liste sayfası eklendi: eski duyuruları bildirmemeli
            pages["Kocaeli"].append({"url": "https://www.kocaeli.gov.tr/kar-tatili-eski",
                                     "title": "Kar Tatili Basın Duyurusu",
                                     "sayfa": "basin-aciklamalari"})
            n = len(self.sent)
            watcher.main()
            self.assertEqual(len([s for s in self.sent[n:] if s[0] == "sendMessage"]), 0)
            # aynı sayfada sonradan çıkan duyuru ise bildirilmeli
            pages["Kocaeli"].append({"url": "https://www.kocaeli.gov.tr/kar-tatili-yeni",
                                     "title": "Kar Tatili Basın Duyurusu (yeni)",
                                     "sayfa": "basin-aciklamalari"})
            watcher.main()
            self.assertTrue(any("Kar Tatili Basın Duyurusu (yeni)" in t for t in self.texts()))


class TestPartialHoliday(TempData):
    V = CFG["valilik"]
    ARALIK_8 = ("Kar Tatili Basın Duyurusu Yapılan son meteorolojik değerlendirmeler doğrultusunda "
                "yüksek kesimlerde beklenen buzlanma ve don riski nedeniyle 8 Aralık 2026 Salı günü "
                "il genelinde taşımalı eğitime 1 (bir) gün süreyle ara verilmiştir.")
    OCAK_12 = ("Bir önceki açıklamamızda taşımalı eğitime 1 (bir) gün ara verilmişti ancak son "
               "meteorolojik verilere göre kar yağışının etkisini artacağının değerlendirilmesi "
               "üzerine, 12 Ocak 2026 Pazartesi günü, ilimiz genelinde resmi, özel tüm örgün ve "
               "yaygın eğitim kurumlarında eğitime 1 (bir) gün ara verilmiştir.")
    ARALIK_7 = ("07 Aralık 2026 Pazartesi günü, ilimiz genelinde resmi, özel tüm örgün ve yaygın "
                "eğitim kurumlarında eğitim faaliyetlerine bir gün ara verilmiştir.")
    KANDIRA = "Kandıra ilçesinde 2 Ocak 2026 Cuma günü eğitime 1 gün ara verilmiştir."

    def test_is_partial(self):
        self.assertTrue(watcher.is_partial(self.ARALIK_8, self.V))
        self.assertTrue(watcher.is_partial(self.KANDIRA, self.V))
        self.assertFalse(watcher.is_partial(self.OCAK_12, self.V))
        self.assertFalse(watcher.is_partial(self.ARALIK_7, self.V))

    def test_partial_does_not_mark_holiday(self):
        cfg = dict(CFG, valilik=dict(CFG["valilik"], kaynaklar=[
            {"ad": "Kocaeli", "birincil": True, "sayfalar": ["k"]}]), mgm=dict(CFG["mgm"], aktif=False))
        pages = [{"url": "https://www.kocaeli.gov.tr/eski", "title": "Eski duyuru başlığı uzun",
                  "sayfa": "liste"}]
        body = {"v": self.ARALIK_8}
        with mock.patch.object(watcher, "fetch_source", side_effect=lambda s, v: (list(pages), [])), \
             mock.patch.object(watcher, "fetch_body", side_effect=lambda *a, **k: body["v"]), \
             mock.patch.object(watcher, "load_config", return_value=cfg), \
             mock.patch.object(game, "on_holiday_signal") as sig, \
             mock.patch.object(sys, "argv", ["w"]):
            watcher.main()  # ilk tur: sessiz kayıt
            pages.append({"url": "https://www.kocaeli.gov.tr/kar-8", "title": "Kar Tatili Basın Duyurusu",
                          "sayfa": "liste"})
            watcher.main()
            sig.assert_not_called()
            self.assertTrue(any("il geneli tatil sayılmadı" in t for t in self.texts()))
            body["v"] = self.OCAK_12
            pages.append({"url": "https://www.kocaeli.gov.tr/kar-12", "title": "Kar Tatili Basın Duyurusu 2",
                          "sayfa": "liste"})
            watcher.main()
            sig.assert_called_once()


class TestKomsu(TempData):
    IST = ("İstanbul genelinde 15.10.2026 Perşembe günü meteorolojik verilere göre beklenen "
           "olumsuz hava şartları nedeniyle; ilimiz genelinde resmi, özel tüm okullarda "
           "eğitim öğretime 1 (bir) gün ara verilmiştir.")
    SAK_TASIMALI = ("Sakarya'da 15 Ekim 2026 Perşembe günü il genelinde taşımalı eğitime "
                    "1 gün ara verilmiştir.")
    AKSAM = datetime(2026, 10, 14, 21, 30, tzinfo=TZ)

    def setUp(self):
        super().setUp()
        import komsu
        self.k = komsu
        res = make_res("2026-10-15", pct=30)
        history.upsert(res)
        game.on_forecast(res, CFG)
        st = game.load()
        st["son_tahmin"] = "2026-10-15"
        game.save(st)

    def test_formula(self):
        self.assertEqual(self.k.updated_pct(30, "İstanbul", CFG), 70)   # en_az
        self.assertEqual(self.k.updated_pct(60, "İstanbul", CFG), 90)   # +30
        self.assertEqual(self.k.updated_pct(90, "İstanbul", CFG), 95)   # tavan
        self.assertEqual(self.k.updated_pct(30, "Düzce", CFG), 30)      # listede yok

    def test_dates(self):
        self.assertIn((15, 10), self.k.mentioned_dates(self.IST))
        self.assertIn((8, 12), self.k.mentioned_dates("8 Aralık 2026 Salı günü"))
        self.assertEqual(self.k.mentioned_dates("saat 08.00'e kadar"), set())

    def test_istanbul_updates_once(self):
        self.assertTrue(self.k.on_neighbor_announcement("İstanbul", self.IST, self.AKSAM, CFG))
        self.assertTrue(any("İstanbul tatil etti" in t and "%30 → %70" in t for t in self.texts()))
        day = game.load()["days"]["2026-10-15"]
        self.assertEqual((day["guncel_pct"], day["bot_tahmin"]), (70, 1))
        self.assertEqual(day["bot_ilk"]["pct"], 30)
        self.assertEqual({r["tarih"]: r for r in history.rows()}["2026-10-15"]["komsu_tatil"], "1")
        # aynı il ikinci duyuru: mesaj yok
        n = len(self.sent)
        self.assertFalse(self.k.on_neighbor_announcement("İstanbul", self.IST, self.AKSAM, CFG))
        self.assertEqual(len(self.sent), n)
        # ikinci komşu güncel ihtimalden devam eder
        yal = self.IST.replace("İstanbul", "Yalova")
        self.assertTrue(self.k.on_neighbor_announcement("Yalova", yal, self.AKSAM, CFG))
        self.assertTrue(any("%70 → %85" in t for t in self.texts()))
        # bot_vote o andan sonra güncel ihtimali kullanır, anket değişmez
        self.assertEqual(forecast.bot_vote(make_res("2026-10-15", pct=30)), (85, 1))
        self.assertEqual([m for m, _ in self.sent].count("sendPoll"), 1)

    def test_ignored_cases(self):
        # taşımalı kararı
        self.assertFalse(self.k.on_neighbor_announcement("Sakarya", self.SAK_TASIMALI, self.AKSAM, CFG))
        # başka bir günün duyurusu
        self.assertFalse(self.k.on_neighbor_announcement(
            "İstanbul", self.IST.replace("15.10.2026", "22.10.2026"), self.AKSAM, CFG))
        # sonuç saati geçti
        self.assertFalse(self.k.on_neighbor_announcement(
            "İstanbul", self.IST, datetime(2026, 10, 15, 11, 0, tzinfo=TZ), CFG))
        # Kocaeli zaten tatil etti
        st = game.load()
        st["tatil_bitis"] = "2026-10-15"
        game.save(st)
        self.assertFalse(self.k.on_neighbor_announcement("İstanbul", self.IST, self.AKSAM, CFG))
        self.assertNotIn("guncel_pct", game.load()["days"]["2026-10-15"])
        self.assertEqual({r["tarih"]: r for r in history.rows()}["2026-10-15"]["komsu_tatil"], "0")

    def test_not_a_model_feature(self):
        self.assertNotIn("komsu_tatil", history.FEATURES)
        self.assertIn("komsu_tatil", history.COLUMNS)

    def test_watcher_calls_komsu(self):
        cfg = dict(CFG, valilik=dict(CFG["valilik"], kaynaklar=[
            {"ad": "İstanbul", "sayfalar": ["i"]}]), mgm=dict(CFG["mgm"], aktif=False))
        pages = [{"url": "https://www.istanbul.gov.tr/eski", "title": "İstanbul eski duyuru",
                  "sayfa": "liste"}]
        with mock.patch.object(watcher, "fetch_source", side_effect=lambda s, v: (list(pages), [])), \
             mock.patch.object(watcher, "fetch_body", return_value=self.IST), \
             mock.patch.object(watcher, "load_config", return_value=cfg), \
             mock.patch.object(watcher, "now_tr", return_value=self.AKSAM), \
             mock.patch.object(game, "check_deadlines"), \
             mock.patch.object(sys, "argv", ["w"]):
            watcher.main()
            pages.append({"url": "https://www.istanbul.gov.tr/kar", "sayfa": "liste",
                          "title": "Olumsuz Hava Koşulları Nedeniyle Eğitime Ara Verilmiştir"})
            watcher.main()
        self.assertTrue(any("Komşu il: İstanbul" in t for t in self.texts()))
        self.assertTrue(any("İstanbul tatil etti" in t for t in self.texts()))


class TestYinelenenTahmin(TempData):
    """22 Aralık 2026 02:15: tahmin 19:45'te zaten gönderilmişti, geciken ikinci iş yine de
    Open-Meteo'ya gidip günlük sınırda (429) düştü. Gönderilmişse ağa hiç çıkmamalı."""

    def _calistir(self, son_tahmin, argv=("forecast.py",)):
        st = game.load()
        st["son_tahmin"] = son_tahmin
        game.save(st)
        now = datetime(2026, 12, 22, 2, 15, tzinfo=TZ)
        with mock.patch.object(sys, "argv", list(argv)), \
                mock.patch.object(forecast, "now_tr", return_value=now), \
                mock.patch.object(forecast, "send_telegram") as mesaj, \
                mock.patch.object(forecast, "fetch_weather", side_effect=RuntimeError("429")) as hava:
            return forecast.main(), hava.call_count, mesaj.call_count

    def test_gonderilmisse_hava_verisi_istenmez(self):
        self.assertEqual(self._calistir("2026-12-22"), (0, 0, 0))

    def test_gonderilmemisse_hata_bildirilir(self):
        self.assertEqual(self._calistir("2026-12-21"), (1, 1, 1))

    def test_test_modu_yine_calisir(self):
        self.assertEqual(self._calistir("2026-12-22", ("forecast.py", "--test")), (1, 1, 1))


class HttpTekrarTest(unittest.TestCase):
    """Open-Meteo 429 verince hemen pes etmemeli (20 Aralık 2026 hatası)."""

    @staticmethod
    def _yanit(kod, retry_after=None):
        import requests
        r = requests.Response()
        r.status_code = kod
        r.url = "https://ornek.test/"
        r._content = b'{"error": true, "reason": "limit"}' if kod != 200 else b"{}"
        if retry_after is not None:
            r.headers["Retry-After"] = str(retry_after)
        return r

    def test_429_sonra_basari(self):
        seq = [self._yanit(429), self._yanit(429, 7), self._yanit(200)]
        with mock.patch.object(common.requests, "get", side_effect=seq) as g, \
                mock.patch.object(common.time, "sleep") as uyku:
            r = common.http_get("https://ornek.test/", retries=4, backoff=10, max_wait=60)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(g.call_count, 3)
        # ilki katlanarak (10 sn), ikincisi sunucunun Retry-After'ı (7 sn)
        self.assertEqual([c.args[0] for c in uyku.call_args_list], [10, 7])

    def test_bekleme_ust_sinir(self):
        self.assertEqual(common._bekleme(self._yanit(429), 5, 10, 60), 60)
        self.assertEqual(common._bekleme(self._yanit(503, 999), 0, 10, 60), 60)
        self.assertEqual(common._bekleme(self._yanit(404), 1, 10, 60), 4)

    def test_hep_429_ise_hata_firlatir(self):
        import requests
        with mock.patch.object(common.requests, "get",
                               side_effect=[self._yanit(429)] * 3), \
                mock.patch.object(common.time, "sleep"):
            with self.assertRaises(requests.HTTPError):
                common.http_get("https://ornek.test/", retries=2)


if __name__ == "__main__":
    unittest.main()

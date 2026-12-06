"""Grupta tahmin oyunu + gün sonuçlarının (etiketlerin) yönetimi.

Akış:
  20:00  forecast.py -> on_forecast(): gruba "Yarın tatil mi?" anketi (botun tahmini de soruda)
  15 dk  watcher.py  -> handle_updates(): anket cevaplarını ve /komutları okur
                      -> on_holiday_signal(): Kocaeli Valiliği "eğitime ara" dediyse günü 1 yapar
                      -> check_deadlines(): okul günü saat 10:00'u duyurusuz geçtiyse günü 0 yapar
  Sonuç belli olunca anket kapanır, kimin bildiği ve puan tablosu gruba gider.

Durum: data/game.json  (puanlar ayrıca saklanmaz, günlerden yeniden hesaplanır)
"""
from datetime import date, datetime

import history
from common import (DATA, admin_id, game_chat_id, html_escape, is_school_day, load_json,
                    log, next_school_day, parse_date, save_json, send_message, tarih_str, tg)

STATE = DATA / "game.json"
EVET, HAYIR = 1, 0
OPTIONS = [{"text": "Evet, tatil 🎉"}, {"text": "Hayır, okul var 📚"}]  # index 0 = tatil
HELP = ("❄️ <b>Kar tatili botu</b>\n"
        "/ihtimal – yarının tatil ihtimali (en geç 15 dk içinde cevap)\n"
        "/skor – tahmin oyunu puan tablosu\n"
        "/id – bu sohbetin chat ID'si\n"
        "/sonuc evet|hayir [YYYY-AA-GG] – sonucu elle düzelt (sadece admin)")


def load() -> dict:
    st = load_json(STATE, {})
    st.setdefault("offset", 0)
    st.setdefault("players", {})
    st.setdefault("days", {})
    st.setdefault("tatil_bitis", None)
    return st


def save(st: dict) -> None:
    save_json(STATE, st)


# --- anket ----------------------------------------------------------------
def _poll_question(res: dict, test: bool) -> str:
    from forecast import bot_vote  # döngüsel import olmasın
    p, v = bot_vote(res)
    pre = "🧪 TEST · " if test else ""
    return (f"{pre}🎲 Yarın ({tarih_str(res['date'])}) okullar tatil mi? "
            f"🤖 Bot: {'Evet' if v else 'Hayır'} (%{p})")


def _send_poll(chat_id, question: str) -> dict | None:
    return tg("sendPoll", {"chat_id": chat_id, "question": question[:300],
                           "options": OPTIONS, "is_anonymous": False})


def send_test_poll(res: dict, cfg: dict) -> None:
    chat = game_chat_id()
    if chat and cfg["oyun"]["aktif"]:
        _send_poll(chat, _poll_question(res, test=True))


def on_forecast(res: dict, cfg: dict) -> None:
    """Akşam tahmininden sonra: ya anket aç ya da zaten tatilse günü kapat."""
    st = load()
    d = res["date"].isoformat()
    day = st["days"].setdefault(d, {"sonuc": None})
    if day.get("poll_id"):
        log.info("%s için anket zaten açık", d)
        save(st)
        return
    if st["tatil_bitis"] and d <= st["tatil_bitis"]:
        _finalize(st, d, EVET, cfg, silent=True)
        chat = game_chat_id()
        if chat:
            send_message(chat, f"🎉 Yarın ({tarih_str(res['date'])}) zaten tatil, valilik "
                               "duyurusu önceden geldi. Bu akşam anket yok.")
        save(st)
        return

    from forecast import bot_vote
    p, v = bot_vote(res)
    day.update({"bot_pct": p, "bot_tahmin": v, "answers": {}})
    chat = game_chat_id()
    if chat and cfg["oyun"]["aktif"]:
        msg = _send_poll(chat, _poll_question(res, test=False))
        if msg and msg.get("poll"):
            day.update({"poll_id": msg["poll"]["id"], "chat_id": msg["chat"]["id"],
                        "message_id": msg["message_id"], "kapandi": False})
    save(st)


# --- sonuçlar -------------------------------------------------------------
def _scores(st: dict) -> list[tuple[str, int, int]]:
    tally: dict[str, list[int]] = {}
    for day in st["days"].values():
        if day.get("sonuc") is None or not day.get("poll_id"):
            continue
        for uid, ans in day.get("answers", {}).items():
            t = tally.setdefault(uid, [0, 0])
            t[0] += int(ans == day["sonuc"])
            t[1] += 1
        if "bot_tahmin" in day:
            t = tally.setdefault("bot", [0, 0])
            t[0] += int(day["bot_tahmin"] == day["sonuc"])
            t[1] += 1
    out = [(("🤖 Bot" if uid == "bot" else st["players"].get(uid, uid)), a, b)
           for uid, (a, b) in tally.items()]
    return sorted(out, key=lambda r: (-r[1], -(r[1] / r[2] if r[2] else 0), r[0]))


def scoreboard(st: dict) -> str:
    rows = _scores(st)
    if not rows:
        return "🏆 Henüz sonuçlanmış anket yok."
    medal = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Puan tablosu</b>"]
    for i, (name, ok, tot) in enumerate(rows):
        lines.append(f"{medal[i] if i < 3 else f'{i + 1}.'} {html_escape(name)} — {ok}/{tot}")
    return "\n".join(lines)


def _finalize(st: dict, d: str, sonuc: int, cfg: dict, silent: bool = False,
              note: str = "") -> None:
    day = st["days"].setdefault(d, {"sonuc": None})
    if day.get("sonuc") == sonuc:
        return
    duzeltme = day.get("sonuc") is not None
    day["sonuc"] = sonuc
    history.set_label(d, sonuc)
    log.info("%s sonucu: %s", d, sonuc)

    if not day.get("poll_id"):
        return
    if not day.get("kapandi"):
        tg("stopPoll", {"chat_id": day["chat_id"], "message_id": day["message_id"]})
        day["kapandi"] = True
    if silent:
        return
    bilenler = [st["players"].get(uid, uid) for uid, a in day.get("answers", {}).items()
                if a == sonuc]
    if day.get("bot_tahmin") == sonuc:
        bilenler.append("🤖 Bot")
    baslik = "✏️ <b>Düzeltme</b> · " if duzeltme else "📣 "
    sonuc_txt = "Tatil 🎉" if sonuc == EVET else "Okul var 📚"
    msg = (f"{baslik}<b>{tarih_str(parse_date(d))}: {sonuc_txt}</b>"
           + (f"\n{html_escape(note)}" if note else "")
           + f"\nBilenler: {html_escape(', '.join(bilenler)) if bilenler else 'kimse 😅'}"
           + f"\n\n{scoreboard(st)}")
    send_message(day["chat_id"], msg, reply_to=day["message_id"])


def _pending(st: dict) -> list[str]:
    days = {d for d, v in st["days"].items() if v.get("sonuc") is None}
    days |= {r["tarih"] for r in history.rows() if r.get("etiket") in ("", None)}
    return sorted(days)


def on_holiday_signal(cfg: dict, n_days: int, now: datetime, title: str) -> None:
    """Kocaeli Valiliği eğitime ara verdi: ilgili okul günlerini 1 yap."""
    st = load()
    today = now.date()
    if is_school_day(today, cfg) and now.hour < cfg["oyun"]["sonuc_saati"]:
        start = today
    else:
        start = next_school_day(today, cfg)
    end = start
    for _ in range(n_days - 1):
        end = next_school_day(end, cfg)
    if not st["tatil_bitis"] or end.isoformat() > st["tatil_bitis"]:
        st["tatil_bitis"] = end.isoformat()
    for d in _pending(st):
        if start.isoformat() <= d <= end.isoformat():
            _finalize(st, d, EVET, cfg, note=f"Valilik: {title}")
    save(st)


def check_deadlines(cfg: dict, now: datetime) -> None:
    """Sonuç saati geçmiş ve duyuru gelmemiş günleri 'okul var' olarak kapat."""
    st = load()
    cutoff_hour = cfg["oyun"]["sonuc_saati"]
    for d in _pending(st):
        dd = date.fromisoformat(d)
        if dd < now.date() or (dd == now.date() and now.hour >= cutoff_hour):
            tatil = bool(st["tatil_bitis"] and d <= st["tatil_bitis"])
            _finalize(st, d, EVET if tatil else HAYIR, cfg)
    save(st)


# --- Telegram güncellemeleri (anket cevapları + komutlar) -------------------
def handle_updates(cfg: dict, forecast_text) -> int:
    """getUpdates'ten gelenleri işler. forecast_text: /ihtimal için metin üreten fonksiyon."""
    st = load()
    ups = tg("getUpdates", {"offset": st["offset"], "timeout": 0,
                            "allowed_updates": ["message", "poll_answer"]})
    if not ups:
        return 0
    by_poll = {v["poll_id"]: d for d, v in st["days"].items() if v.get("poll_id")}
    for u in ups:
        st["offset"] = u["update_id"] + 1
        if "poll_answer" in u:
            pa = u["poll_answer"]
            d = by_poll.get(pa.get("poll_id"))
            user = pa.get("user") or {}
            if not d or not user or st["days"][d].get("sonuc") is not None:
                continue
            uid = str(user["id"])
            st["players"][uid] = user.get("first_name") or user.get("username") or uid
            ans = st["days"][d].setdefault("answers", {})
            if pa.get("option_ids"):
                ans[uid] = EVET if pa["option_ids"][0] == 0 else HAYIR
            else:
                ans.pop(uid, None)  # oyunu geri çekti
        elif "message" in u:
            _command(st, u["message"], cfg, forecast_text)
    save(st)
    return len(ups)


def _command(st: dict, msg: dict, cfg: dict, forecast_text) -> None:
    text = (msg.get("text") or "").strip()
    if not text.startswith("/"):
        return
    parts = text.split()
    cmd = parts[0].split("@")[0].lower()
    chat = msg["chat"]["id"]
    mid = msg.get("message_id")
    uid = str((msg.get("from") or {}).get("id", ""))

    if cmd in ("/start", "/yardim", "/help"):
        send_message(chat, HELP, reply_to=mid)
    elif cmd == "/id":
        send_message(chat, f"Chat ID: <code>{chat}</code>\nSenin ID'n: <code>{uid}</code>",
                     reply_to=mid)
    elif cmd == "/skor":
        send_message(chat, scoreboard(st), reply_to=mid)
    elif cmd == "/ihtimal":
        try:
            send_message(chat, forecast_text(), reply_to=mid)
        except Exception as e:  # noqa: BLE001
            send_message(chat, f"Tahmin şu an hesaplanamadı: {html_escape(e)}", reply_to=mid)
    elif cmd == "/sonuc":
        if uid != admin_id():
            send_message(chat, "Bu komutu sadece admin kullanabilir.", reply_to=mid)
            return
        if len(parts) < 2 or parts[1].lower() not in ("evet", "hayir", "hayır"):
            send_message(chat, "Kullanım: /sonuc evet|hayir [YYYY-AA-GG]", reply_to=mid)
            return
        sonuc = EVET if parts[1].lower() == "evet" else HAYIR
        if len(parts) >= 3:
            d = parts[2]
        else:
            pend = _pending(st)
            dated = sorted(st["days"])
            d = pend[0] if pend else (dated[-1] if dated else None)
        if not d:
            send_message(chat, "Sonuçlandırılacak gün yok.", reply_to=mid)
            return
        try:
            parse_date(d)
        except ValueError:
            send_message(chat, "Tarih YYYY-AA-GG biçiminde olmalı.", reply_to=mid)
            return
        _finalize(st, d, sonuc, cfg, note="Admin tarafından girildi.")
        send_message(chat, f"Tamam: {d} → {'tatil' if sonuc else 'okul var'}", reply_to=mid)

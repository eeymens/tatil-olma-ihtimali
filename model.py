"""Öğrenen model: history.csv'deki etiketli günlerden lojistik regresyon.

Bağımlılık yok (numpy bile değil): veri küçük, düz Python yeter.

    python model.py            # eğit, data/model.json yaz, Telegram'a rapor at
    python model.py --test     # eğit ama kaydetme, raporu TEST etiketiyle at
"""
import argparse
import math
import sys
from datetime import datetime

import history
from common import (DATA, admin_id, load_config, load_json, log, save_json, send_message,
                    send_telegram)

MODEL_PATH = DATA / "model.json"


def _val(v) -> float | None:
    """Boş/None = bilinmiyor. Bilinmeyen değer 0 sayılmaz (ör. geçmiş günlerin MGM uyarısı)."""
    if v in ("", None):
        return None
    return float(v)


def _x(row: dict) -> list[float | None] | None:
    try:
        return [_val(row.get(k)) for k in history.FEATURES]
    except (TypeError, ValueError):
        return None


def _sigmoid(z: float) -> float:
    if z < -35:
        return 0.0
    if z > 35:
        return 1.0
    return 1.0 / (1.0 + math.exp(-z))


def _z(x: list[float | None], mean: list[float], std: list[float]) -> list[float]:
    # Bilinmeyen özellik standartlaştırılmış uzayda 0 = "ortalama" olur: o satır
    # bu özelliğin ağırlığını ne yukarı ne aşağı iter, tahmine de katkı vermez.
    return [0.0 if v is None else (v - m) / s for v, m, s in zip(x, mean, std)]


def _signs(cfg_model: dict) -> list[str]:
    isaret = cfg_model.get("isaretler", {})
    return [isaret.get(k, "") for k in history.FEATURES]


def _project(w: list[float], signs: list[str] | None) -> list[float]:
    """İşaret kısıtı: '+' olan ağırlık eksiye, '-' olan artıya geçemez."""
    if not signs:
        return w
    return [max(0.0, v) if s == "+" else min(0.0, v) if s == "-" else v
            for v, s in zip(w, signs)]


def fit(X: list[list[float | None]], y: list[int], l2: float, iters: int = 3000,
        lr: float = 0.1, signs: list[str] | None = None):
    n, d = len(X), len(X[0])
    mean, std, known = [], [], []
    for j in range(d):
        col = [r[j] for r in X if r[j] is not None]
        m = sum(col) / len(col) if col else 0.0
        sd = math.sqrt(sum((v - m) ** 2 for v in col) / len(col)) if col else 0.0
        mean.append(m)
        std.append(sd or 1.0)
        known.append(len(col))
    Z = [_z(r, mean, std) for r in X]
    w, b = [0.0] * d, 0.0
    for _ in range(iters):
        gw, gb = [0.0] * d, 0.0
        for zi, yi in zip(Z, y):
            err = _sigmoid(sum(a * c for a, c in zip(w, zi)) + b) - yi
            gb += err
            for j in range(d):
                gw[j] += err * zi[j]
        b -= lr * gb / n
        w = _project([w[j] - lr * (gw[j] / n + l2 * w[j]) for j in range(d)], signs)
    return {"mean": mean, "std": std, "w": w, "b": b, "bilinen": known}


def prob(params: dict, x: list[float | None]) -> float:
    z = sum(wj * zj for wj, zj in zip(params["w"], _z(x, params["mean"], params["std"])))
    return _sigmoid(z + params["b"])


def _brier_isabet(pairs: list[tuple[float, int]]) -> tuple[float | None, float | None]:
    if not pairs:
        return None, None
    n = len(pairs)
    return (round(sum((p - t) ** 2 for p, t in pairs) / n, 4),
            round(sum((p >= 0.5) == t for p, t in pairs) / n, 3))


def train(cfg: dict) -> dict:
    mc = cfg["model"]
    data = []
    for r in history.rows():
        if r.get("etiket") not in ("0", "1") or (x := _x(r)) is None:
            continue
        kural = float(r["kural_pct"]) / 100 if r.get("kural_pct") not in ("", None) else None
        data.append((x, int(r["etiket"]), kural, r.get("kaynak") or "canli"))
    n = len(data)
    pos = sum(y for _, y, _, _ in data)
    rep = {"n": n, "pozitif": pos,
           "kaynaklar": {k: sum(1 for d in data if d[3] == k)
                         for k in sorted({d[3] for d in data})}}
    if n < mc["min_gun"] or pos < mc["min_tatil"] or n - pos < mc["min_tatil"]:
        rep["durum"] = "yetersiz_veri"
        return rep

    X = [d[0] for d in data]
    y = [d[1] for d in data]
    signs = _signs(mc)
    # leave-one-out: her günü dışarıda bırakıp kalanla eğit, o günü tahmin et
    loo = []
    for i in range(n):
        p = fit(X[:i] + X[i + 1:], y[:i] + y[i + 1:], mc["l2"], iters=800, signs=signs)
        loo.append(prob(p, X[i]))

    # Karşılaştırma sadece "zor" günlerde (varsayılan sıradan kış günleri hariç):
    # o günler herkes için kolay, model ile kuralları ayırt etmez, isabeti şişirir.
    zor = [i for i, d in enumerate(data) if d[3] != "varsayim" and d[2] is not None]
    if not zor:
        zor = [i for i, d in enumerate(data) if d[2] is not None] or list(range(n))
    brier_model, acc_model = _brier_isabet([(loo[i], y[i]) for i in zor])
    brier_kural, acc_kural = _brier_isabet([(data[i][2] or 0.0, y[i]) for i in zor])
    brier_tum, acc_tum = _brier_isabet(list(zip(loo, y)))

    params = fit(X, y, mc["l2"], signs=signs)
    daha_iyi = brier_model is not None and brier_model < brier_kural
    # Az tatil günüyle "kurallardan iyi" çıkması şans olabilir: oyunda kuralların yerine
    # geçmesi için yeterli tatil günü de birikmiş olmalı.
    oyun_min = mc.get("oyun_min_tatil", 0)
    rep.update({
        "durum": "tamam",
        "params": params,
        "ozellikler": history.FEATURES,
        "zor_gun": len(zor),
        "brier_model": brier_model, "brier_kural": brier_kural,
        "isabet_model": acc_model, "isabet_kural": acc_kural,
        "brier_model_tum": brier_tum, "isabet_model_tum": acc_tum,
        "daha_iyi": daha_iyi,
        "oynar": daha_iyi and pos >= oyun_min,
        "oyun_min_tatil": oyun_min,
        "egitim_zamani": datetime.now().isoformat(timespec="seconds"),
    })
    return rep


def predict(w: dict) -> dict | None:
    """Kayıtlı model varsa yarın için yüzde döner, yoksa None."""
    m = load_json(MODEL_PATH, None)
    if not m or m.get("durum") != "tamam" or m.get("ozellikler") != history.FEATURES:
        return None
    x = [None if w.get(k) is None else float(w[k]) for k in history.FEATURES]
    return {"pct": round(prob(m["params"], x) * 100), "n": m["n"],
            "daha_iyi": m.get("daha_iyi", False), "oynar": m.get("oynar", False)}


def report(rep: dict, test: bool) -> str:
    head = "🧪 <b>TEST</b> · " if test else ""
    if rep["durum"] != "tamam":
        return (f"{head}🤖 <b>Model eğitimi</b>: henüz yeterli veri yok "
                f"({rep['n']} etiketli gün, {rep['pozitif']} tatil). "
                "Veri toplanmaya devam ediyor.")
    if rep.get("oynar"):
        kazanan = "Model kurallardan daha isabetli, oyunda artık model oynuyor."
    elif rep["daha_iyi"]:
        kazanan = (f"Model kurallardan daha isabetli ama {rep['oyun_min_tatil']} tatil günü "
                   f"birikene kadar ({rep['pozitif']} var) oyunda kurallar oynuyor.")
    else:
        kazanan = "Kurallar hâlâ daha iyi, oyunda kurallar oynamaya devam ediyor."
    ws = sorted(zip(history.FEATURES, rep["params"]["w"]), key=lambda kv: -abs(kv[1]))[:3]
    onemli = ", ".join(f"{k} ({v:+.2f})" for k, v in ws)
    kay = ", ".join(f"{k} {v}" for k, v in rep.get("kaynaklar", {}).items())
    return (f"{head}🤖 <b>Model eğitildi</b> · {rep['n']} gün ({kay}), {rep['pozitif']} tatil\n"
            f"Zor günlerde ({rep['zor_gun']}) isabet (LOO): model "
            f"%{rep['isabet_model'] * 100:.0f} · kurallar %{rep['isabet_kural'] * 100:.0f}\n"
            f"Brier (düşük iyi): model {rep['brier_model']:.3f} · kurallar "
            f"{rep['brier_kural']:.3f}\n"
            f"En etkili özellikler: {onemli}\n{kazanan}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()
    rep = train(load_config())
    log.info("Model: %s", {k: v for k, v in rep.items() if k != "params"})
    if rep["durum"] == "tamam" and not args.test:
        save_json(MODEL_PATH, rep)
    # rapor sadece admin'e (grubu her hafta "veri yetersiz" mesajıyla doldurmamak için)
    adm = admin_id()
    if adm:
        send_message(adm, report(rep, args.test))
    else:
        send_telegram(report(rep, args.test))
    return 0


if __name__ == "__main__":
    sys.exit(main())

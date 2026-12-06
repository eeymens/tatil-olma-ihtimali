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


def _x(row: dict) -> list[float] | None:
    try:
        return [float(row[k]) if row.get(k) not in ("", None) else 0.0
                for k in history.FEATURES]
    except (TypeError, ValueError):
        return None


def _sigmoid(z: float) -> float:
    if z < -35:
        return 0.0
    if z > 35:
        return 1.0
    return 1.0 / (1.0 + math.exp(-z))


def fit(X: list[list[float]], y: list[int], l2: float, iters: int = 3000, lr: float = 0.1):
    n, d = len(X), len(X[0])
    mean = [sum(r[j] for r in X) / n for j in range(d)]
    std = [math.sqrt(sum((r[j] - mean[j]) ** 2 for r in X) / n) or 1.0 for j in range(d)]
    Z = [[(r[j] - mean[j]) / std[j] for j in range(d)] for r in X]
    w, b = [0.0] * d, 0.0
    for _ in range(iters):
        gw, gb = [0.0] * d, 0.0
        for zi, yi in zip(Z, y):
            err = _sigmoid(sum(a * c for a, c in zip(w, zi)) + b) - yi
            gb += err
            for j in range(d):
                gw[j] += err * zi[j]
        b -= lr * gb / n
        w = [w[j] - lr * (gw[j] / n + l2 * w[j]) for j in range(d)]
    return {"mean": mean, "std": std, "w": w, "b": b}


def prob(params: dict, x: list[float]) -> float:
    z = sum(wj * (xj - m) / s for wj, xj, m, s in
            zip(params["w"], x, params["mean"], params["std"])) + params["b"]
    return _sigmoid(z)


def train(cfg: dict) -> dict:
    mc = cfg["model"]
    data = [(x, int(r["etiket"]), float(r["kural_pct"] or 0) / 100)
            for r in history.rows()
            if r.get("etiket") in ("0", "1") and (x := _x(r)) is not None]
    n = len(data)
    pos = sum(y for _, y, _ in data)
    rep = {"n": n, "pozitif": pos}
    if n < mc["min_gun"] or pos < mc["min_tatil"] or n - pos < mc["min_tatil"]:
        rep["durum"] = "yetersiz_veri"
        return rep

    X = [x for x, _, _ in data]
    y = [yy for _, yy, _ in data]
    # leave-one-out: her günü dışarıda bırakıp kalanla eğit, o günü tahmin et
    loo = []
    for i in range(n):
        p = fit(X[:i] + X[i + 1:], y[:i] + y[i + 1:], mc["l2"], iters=800)
        loo.append(prob(p, X[i]))
    brier_model = sum((p - t) ** 2 for p, t in zip(loo, y)) / n
    brier_kural = sum((k - t) ** 2 for (_, t, k) in data) / n
    acc_model = sum((p >= 0.5) == t for p, t in zip(loo, y)) / n
    acc_kural = sum((k >= 0.5) == t for (_, t, k) in data) / n

    params = fit(X, y, mc["l2"])
    rep.update({
        "durum": "tamam",
        "params": params,
        "ozellikler": history.FEATURES,
        "brier_model": round(brier_model, 4), "brier_kural": round(brier_kural, 4),
        "isabet_model": round(acc_model, 3), "isabet_kural": round(acc_kural, 3),
        "daha_iyi": brier_model < brier_kural,
        "egitim_zamani": datetime.now().isoformat(timespec="seconds"),
    })
    return rep


def predict(w: dict) -> dict | None:
    """Kayıtlı model varsa yarın için yüzde döner, yoksa None."""
    m = load_json(MODEL_PATH, None)
    if not m or m.get("durum") != "tamam" or m.get("ozellikler") != history.FEATURES:
        return None
    x = [float(w.get(k) or 0) for k in history.FEATURES]
    return {"pct": round(prob(m["params"], x) * 100), "n": m["n"],
            "daha_iyi": m.get("daha_iyi", False)}


def report(rep: dict, test: bool) -> str:
    head = "🧪 <b>TEST</b> · " if test else ""
    if rep["durum"] != "tamam":
        return (f"{head}🤖 <b>Model eğitimi</b>: henüz yeterli veri yok "
                f"({rep['n']} etiketli gün, {rep['pozitif']} tatil). "
                "Veri toplanmaya devam ediyor.")
    kazanan = "Model kurallardan daha isabetli, oyunda artık model oynuyor." if rep["daha_iyi"] \
        else "Kurallar hâlâ daha iyi, oyunda kurallar oynamaya devam ediyor."
    ws = sorted(zip(history.FEATURES, rep["params"]["w"]), key=lambda kv: -abs(kv[1]))[:3]
    onemli = ", ".join(f"{k} ({v:+.2f})" for k, v in ws)
    return (f"{head}🤖 <b>Model eğitildi</b> · {rep['n']} gün, {rep['pozitif']} tatil\n"
            f"Isabet (LOO): model %{rep['isabet_model'] * 100:.0f} · kurallar "
            f"%{rep['isabet_kural'] * 100:.0f}\n"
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

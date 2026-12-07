"""cron-job.org üzerinde botun zamanlayıcılarını kurar ya da günceller (tekrar çalıştırmak güvenli).

GitHub'ın kendi zamanlayıcısı saatlerce gecikebildiği için workflow'lar cron-job.org'dan
GitHub API'si ile (workflow_dispatch) tetiklenir.

Gerekli ortam değişkenleri:
  CRONJOB_API_KEY     cron-job.org → Settings → API key
  GH_DISPATCH_TOKEN   GitHub fine-grained token (sadece bu repo, Actions: Read and write)
  GITHUB_REPOSITORY   owner/repo (Actions'ta otomatik gelir)
"""
import json
import os
import sys
import time

import requests

API = "https://api.cron-job.org"
TZ = "Europe/Istanbul"
PREFIX = "kar-tatili"

JOBS = [
    {"title": f"{PREFIX}: valilik takibi", "workflow": "valilik-takibi.yml",
     "hours": [-1], "minutes": [7, 22, 37, 52]},
    {"title": f"{PREFIX}: akşam tahmini", "workflow": "aksam-tahmini.yml",
     "hours": [19], "minutes": [45]},
    {"title": f"{PREFIX}: model eğitimi", "workflow": "model-egitimi.yml",
     "hours": [9], "minutes": [17], "wdays": [0]},
]


def fail(msg: str) -> None:
    print(f"HATA: {msg}")
    sys.exit(1)


def main() -> int:
    key = os.environ.get("CRONJOB_API_KEY", "").strip()
    tok = os.environ.get("GH_DISPATCH_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not key:
        fail("CRONJOB_API_KEY secret'ı yok.")
    if not tok:
        fail("GH_DISPATCH_TOKEN secret'ı yok.")
    if not repo:
        fail("GITHUB_REPOSITORY yok.")

    gh_headers = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                  "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "kar-tatili-bot"}

    # 1) GitHub token'ı bu repoda workflow tetikleyebiliyor mu?
    r = requests.get(f"https://api.github.com/repos/{repo}/actions/workflows",
                     headers=gh_headers, timeout=20)
    if r.status_code != 200:
        fail(f"GH_DISPATCH_TOKEN bu repoya erişemiyor (HTTP {r.status_code}). Token'da "
             "'Only select repositories' altında bu repo ve 'Actions: Read and write' seçili olmalı.")
    names = {w["path"].split("/")[-1] for w in r.json().get("workflows", [])}
    for j in JOBS:
        if j["workflow"] not in names:
            fail(f"{j['workflow']} repoda bulunamadı.")

    cj = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    r = requests.get(f"{API}/jobs", headers=cj, timeout=20)
    if r.status_code != 200:
        fail(f"cron-job.org API anahtarı reddedildi (HTTP {r.status_code}). Anahtarda IP "
             "kısıtlaması varsa kaldır; GitHub sunucularının IP'si sabit değil.")
    existing = {j["title"]: j["jobId"] for j in r.json().get("jobs", []) if j.get("title")}

    for j in JOBS:
        job = {
            "title": j["title"],
            "url": f"https://api.github.com/repos/{repo}/actions/workflows/{j['workflow']}/dispatches",
            "enabled": True,
            "saveResponses": True,
            "requestMethod": 1,  # POST
            "requestTimeout": 30,
            "schedule": {"timezone": TZ, "expiresAt": 0, "hours": j["hours"],
                         "minutes": j["minutes"], "mdays": [-1], "months": [-1],
                         "wdays": j.get("wdays", [-1])},
            "extendedData": {
                "headers": {**gh_headers, "Content-Type": "application/json"},
                "body": json.dumps({"ref": "main", "inputs": {"test": "false"}}),
            },
            "notification": {"onFailure": True, "onFailureCount": 3, "onSuccess": False,
                             "onDisable": True},
        }
        if j["title"] in existing:
            r = requests.patch(f"{API}/jobs/{existing[j['title']]}", headers=cj,
                               json={"job": job}, timeout=20)
            what = "güncellendi"
        else:
            r = requests.put(f"{API}/jobs", headers=cj, json={"job": job}, timeout=20)
            what = "oluşturuldu"
        if r.status_code != 200:
            fail(f"{j['title']}: HTTP {r.status_code} {r.text[:200]}")
        print(f"✓ {j['title']} {what}")
        time.sleep(13)  # oluşturma limiti: dakikada 5

    # 3) bir tetikleme denemesi: takip workflow'unu test modunda çalıştır
    r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/valilik-takibi.yml/dispatches",
                      headers={**gh_headers, "Content-Type": "application/json"},
                      json={"ref": "main", "inputs": {"test": "true"}}, timeout=20)
    print("✓ Tetikleme denemesi başarılı (Telegram'a test raporu gelecek)" if r.status_code == 204
          else f"⚠️ Tetikleme denemesi HTTP {r.status_code}: {r.text[:200]}")
    return 0 if r.status_code == 204 else 1


if __name__ == "__main__":
    sys.exit(main())

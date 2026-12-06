#!/usr/bin/env bash
# data/ altındaki durum dosyalarını commit'leyip push eder. Değişiklik yoksa sessizce çıkar.
set -euo pipefail
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data/
if git diff --cached --quiet; then
  echo "Değişiklik yok."
  exit 0
fi
git commit -m "${1:-chore: durum güncellendi} [skip ci]"
for i in 1 2 3; do
  if git pull --rebase --quiet && git push; then exit 0; fi
  sleep 5
done
echo "Push başarısız"; exit 1

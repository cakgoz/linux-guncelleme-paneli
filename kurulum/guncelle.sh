#!/bin/bash
# Paneli depodaki son sürüme yükseltir. Şifre (.env) ve veriler (veri/) olduğu gibi kalır.
# Depo klasöründe çalıştırın: bash kurulum/guncelle.sh
set -e
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "DUR: .env yok, önce bash kurulum/kur.sh ile kurun."; exit 1; }
ONCE=$(git rev-parse --short HEAD)
git pull --ff-only
SONRA=$(git rev-parse --short HEAD)
[ "$ONCE" = "$SONRA" ] && echo "Zaten son sürüm ($SONRA), yine de yeniden başlatılıyor."
sudo docker compose up -d --build && sudo docker image prune -f >/dev/null
for i in $(seq 1 30); do
  KOD=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/ || true)
  [ "$KOD" = "401" ] && break; sleep 2
done
if [ "$KOD" = "401" ]; then
  echo "TAMAM: Panel $SONRA sürümüyle çalışıyor."
  [ "$ONCE" != "$SONRA" ] && echo "Geri almak için: git checkout $ONCE && sudo docker compose up -d --build"
else
  echo "Panel cevap vermedi (kod: $KOD). Son kayıtlar:"; sudo docker compose logs --tail 30
fi

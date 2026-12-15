#!/bin/bash
# Paneli bu makineye kurar. Depoyu klonladığınız klasörde, sudo yetkili bir kullanıcıyla çalıştırın:
#   bash kurulum/kur.sh
# Ubuntu/Debian içindir. Docker'ı dağıtımın kendi deposundan kurar.
set -e
cd "$(dirname "$0")/.."
H=$(pwd)
[ -f compose.yaml ] && [ -f panel.py ] || { echo "DUR: depo klasöründe değilsiniz."; exit 1; }
[ -f .env ] && { echo "DUR: $H/.env zaten var, panel kurulu görünüyor. Güncellemek için: bash kurulum/guncelle.sh"; exit 1; }
read -p "Panel kullanıcı adı [admin]: " K; K=${K:-admin}
read -s -p "Panel web giriş şifresi (yeni belirleyin, ' işareti olmasın): " P; echo
read -s -p "Aynı şifre tekrar: " P2; echo
[ "$P" = "$P2" ] || { echo "DUR: iki şifre aynı değil."; exit 1; }
unset P2; export P
case "$P" in ""|*"'"*) echo "DUR: şifre boş olamaz ve ' işareti içeremez."; exit 1;; esac
IPADR=$(hostname -I | awk '{print $1}')
read -p "Panelin IP adresi (sunucular yalnız bu adresten bağlantı kabul edecek) [$IPADR]: " GIRIS; IPADR=${GIRIS:-$IPADR}
sudo -v
if ! command -v docker >/dev/null || ! sudo docker compose version >/dev/null 2>&1; then
  echo "== Docker kuruluyor"
  sudo cloud-init status --wait >/dev/null 2>&1 || true
  sudo apt-get update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io docker-compose-v2
  sudo systemctl enable --now docker
fi
sudo install -d -o 1000 -g 1000 -m 700 "$H/veri"
printf "PANEL_KULLANICI='%s'\nPANEL_SIFRE='%s'\nPANEL_IP='%s'\nTZ='%s'\n" "$K" "$P" "$IPADR" \
  "$(timedatectl show -p Timezone --value 2>/dev/null || echo Europe/Istanbul)" | sudo install -m 600 /dev/stdin "$H/.env"
unset P
echo "== Panel derleniyor ve başlatılıyor (ilk seferde birkaç dakika sürer)"
sudo docker compose up -d --build
for i in $(seq 1 30); do
  KOD=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/ || true)
  [ "$KOD" = "401" ] && break; sleep 2
done
if [ "$KOD" = "401" ]; then
  echo "TAMAM: Panel çalışıyor. Tarayıcıda açın: http://$IPADR:8080  (kullanıcı: $K)"
else
  echo "Panel cevap vermedi (kod: $KOD). Son kayıtlar:"; sudo docker compose logs --tail 30
fi

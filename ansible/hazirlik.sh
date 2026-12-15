#!/bin/bash
# Hedef sunucuda root olarak çalışır. Linux Güncelleme Paneli için "guncelleme" kullanıcısını açar.
# Panel bu kullanıcıyla bekleyen güncellemeleri okur. Panelde Güncelle ya da Yeniden Başlat
# onaylanınca da yalnız /usr/local/sbin/panel-guncelle aracını sudo ile çalıştırabilir.
# Gereken değişkenler: KAYNAK (panelin IP'si), ANAHTAR (açık anahtar satırı), ARAC (aracın base64 hâli)
set -euo pipefail
: "${KAYNAK:?}" "${ANAHTAR:?}" "${ARAC:?}"
id guncelleme >/dev/null 2>&1 || useradd -m -s /bin/bash -c "Linux Guncelleme Paneli" guncelleme
usermod -p '*' guncelleme   # şifresiz (şifreyle giriş yok), yalnız anahtar
ev=$(getent passwd guncelleme | cut -d: -f6)
install -d -m 700 -o guncelleme -g guncelleme "$ev/.ssh"
printf 'from="%s",restrict %s\n' "$KAYNAK" "$ANAHTAR" > "$ev/.ssh/authorized_keys"
chown guncelleme:guncelleme "$ev/.ssh/authorized_keys"; chmod 600 "$ev/.ssh/authorized_keys"

gecici=$(mktemp)
printf '%s' "$ARAC" | base64 -d > "$gecici"
bash -n "$gecici" || { rm -f "$gecici"; echo "panel-guncelle bozuk indi, durdum"; exit 1; }
install -m 0755 -o root -g root "$gecici" /usr/local/sbin/panel-guncelle
rm -f "$gecici"

{
  if [ -x /usr/bin/apt-get ]; then echo 'guncelleme ALL=(root) NOPASSWD: /usr/bin/apt-get update -qq'; fi
  echo 'guncelleme ALL=(root) NOPASSWD: /usr/local/sbin/panel-guncelle'
} > /etc/sudoers.d/guncelleme.yeni
chmod 440 /etc/sudoers.d/guncelleme.yeni
if visudo -cf /etc/sudoers.d/guncelleme.yeni >/dev/null; then
  mv -f /etc/sudoers.d/guncelleme.yeni /etc/sudoers.d/guncelleme
else
  rm -f /etc/sudoers.d/guncelleme.yeni; echo "sudoers HATALI, eski hali birakildi"; exit 1
fi
echo "TAMAM: $(hostname) guncelleme kullanicisi ve panel-guncelle araci hazir"
# Geri alma: userdel -r guncelleme; rm -f /etc/sudoers.d/guncelleme /usr/local/sbin/panel-guncelle

#!/bin/bash
# Panelin web giriş şifresini değiştirir. Depo klasöründe çalıştırın: bash kurulum/sifre-yenile.sh
set -e
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "DUR: .env yok."; exit 1; }
read -s -p "Yeni panel şifresi: " P; echo
read -s -p "Aynı şifre tekrar: " P2; echo
[ "$P" = "$P2" ] || { echo "DUR: iki şifre aynı değil."; exit 1; }
case "$P" in ""|*"'"*) echo "DUR: şifre boş olamaz ve ' içeremez."; exit 1;; esac
unset P2; export P
sudo -v
printf '%s' "$P" | sudo python3 -c '
import sys
s = sys.stdin.read()
satirlar = [l for l in open(".env").read().splitlines() if not l.startswith("PANEL_SIFRE=")]
satirlar.insert(1, "PANEL_SIFRE=\x27" + s + "\x27")
open(".env", "w").write("\n".join(satirlar) + "\n")'
unset P
sudo docker compose up -d
echo "TAMAM: Şifre değişti. Tarayıcıda yeni şifreyle girin."

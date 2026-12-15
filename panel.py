#!/usr/bin/env python3
"""Linux Güncelleme Paneli.

Sunuculara "guncelleme" kullanıcısıyla bağlanır, bekleyen güncellemeleri okur.
Kendiliğinden hiçbir şey kurmaz. Panelde biri onaylayınca, sunucudaki sınırlı
panel-guncelle aracıyla yalnız onaylanan paketleri yükseltir ya da sunucuyu
yeniden başlatır; her işi Geçmiş'e kimin yaptığıyla birlikte yazar.
Bağımlılık: Python standart kitaplığı + ansible-core + ssh istemcisi.
"""
import base64
import datetime as dt
import gzip
import hmac
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlencode, urlparse

UYG = os.path.dirname(os.path.abspath(__file__))
VERI = os.environ.get("VERI", "/veri")
PLAYBOOK = os.path.join(UYG, "ansible", "guncelleme-kontrol.yml")
ANSIBLE_CFG = os.path.join(UYG, "ansible", "ansible.cfg")
HAZIRLIK = os.path.join(UYG, "ansible", "hazirlik.sh")
ARAC = os.path.join(UYG, "ansible", "panel-guncelle")
ARAC_YOLU = "/usr/local/sbin/panel-guncelle"
KULLANICI = os.environ.get("PANEL_KULLANICI", "admin")
SIFRE = os.environ.get("PANEL_SIFRE", "")
PANEL_IP = os.environ.get("PANEL_IP", "")
PORT = int(os.environ.get("PANEL_PORT", "8080"))
GECMIS_SINIRI = 90
CALISMA_SURESI = 30 * 60
GUNCELLEME_SURESI = 60 * 60
VARSAYILAN_HARIC = "wazuh-*"
MODLAR = {"guvenlik": "Yalnız güvenlik", "tumu": "Tümü"}

SSH_DIZIN = os.path.join(VERI, "ssh")
ANAHTAR = os.path.join(SSH_DIZIN, "id_ed25519")
GECMIS = os.path.join(VERI, "gecmis")
SUNUCULAR = os.path.join(VERI, "sunucular.json")
AYARLAR = os.path.join(VERI, "ayarlar.json")
SON = os.path.join(VERI, "son.json")
SON_ZAMANLI = os.path.join(VERI, "son_zamanli.txt")
TELEGRAM = os.path.join(VERI, "telegram.json")

AD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
ADRES_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$")
SAAT_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ID_RE = re.compile(r"^\d{8}-\d{6}$")
DESEN_RE = re.compile(r"^[a-z0-9][a-z0-9.+*-]{0,80}$")
PAKET_RE = re.compile(r"^[a-z0-9][a-z0-9._+-]{0,120}(:[a-z0-9]+)?$")
TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,50}$")
SOHBET_RE = re.compile(r"^(-?\d{1,20}|@[A-Za-z0-9_]{5,32})$")
TG_KIPLER = ("kapali", "bekleyen", "her")

kilit = threading.Lock()
tg_kilit = threading.Lock()
tg_son = {"zaman": None, "hata": None}
son_kilit = threading.Lock()
BOS_DURUM = {"calisiyor": False, "id": None, "baslangic": None, "tur": None, "sunucu": None}
durum = dict(BOS_DURUM)


def oku(yol, varsayilan):
    try:
        with open(yol, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return varsayilan


def yaz(yol, veri):
    gecici = yol + ".gecici"
    with open(gecici, "w", encoding="utf-8") as f:
        json.dump(veri, f, ensure_ascii=False, indent=2)
    os.replace(gecici, yol)


def hazirla():
    os.makedirs(SSH_DIZIN, mode=0o700, exist_ok=True)
    os.makedirs(GECMIS, exist_ok=True)
    if not os.path.exists(ANAHTAR):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                        "guncelleme-paneli", "-f", ANAHTAR], check=True)
    if not os.path.exists(SUNUCULAR):
        yaz(SUNUCULAR, [])
    if not os.path.exists(AYARLAR):
        yaz(AYARLAR, {"otomatik": True, "saat": "07:00", "haric": VARSAYILAN_HARIC})


def acik_anahtar():
    with open(ANAHTAR + ".pub", encoding="utf-8") as f:
        return f.read().strip()


def envanter_yaz(yol, sunucular):
    satirlar = ["[linux]"]
    for s in sunucular:
        satirlar.append(f"{s['ad']} ansible_host={s['adres']}")
    satirlar += ["", "[linux:vars]", "ansible_user=guncelleme",
                 f"ansible_ssh_private_key_file={ANAHTAR}", ""]
    with open(yol, "w", encoding="utf-8") as f:
        f.write("\n".join(satirlar))


def ozetle(sonuc):
    s = sonuc.get("sunucular", [])
    ok = [x for x in s if x.get("durum") == "ok"]
    return {
        "toplam": len(s),
        "ulasilan": len(ok),
        "ulasilamayan": len([x for x in s if x.get("durum") == "ulasilamadi"]),
        "guncelleme_bekleyen": len([x for x in ok if int(x.get("toplam") or 0) > 0]),
        "guvenlik_bekleyen": len([x for x in ok if int(x.get("guvenlik") or 0) > 0]),
        "yeniden_baslatma": len([x for x in ok if x.get("yeniden_baslat") == "evet"]),
        "paket": sum(int(x.get("toplam") or 0) for x in ok),
    }


# ---------- Telegram bildirimi ----------
# Jeton yalnız veri/telegram.json'da durur; panel onu tarayıcıya hiç geri göndermez.

def telegram_ayar():
    t = oku(TELEGRAM, {})
    kip = t.get("kip") if t.get("kip") in TG_KIPLER else "kapali"
    with tg_kilit:
        son = dict(tg_son)
    return {"sohbet": t.get("sohbet", ""), "kip": kip, "token_var": bool(t.get("token")),
            "son_gonderim": son["zaman"], "son_hata": son["hata"]}


def telegram_gonder(metin):
    """Mesajı gönderir. Başarılıysa None, değilse Türkçe hata metni döner (jeton içermez)."""
    t = oku(TELEGRAM, {})
    token, sohbet = t.get("token", ""), t.get("sohbet", "")
    if not token or not sohbet:
        return "Telegram jetonu ya da sohbet numarası kayıtlı değil."
    govde = urlencode({"chat_id": sohbet, "text": metin[:4000],
                       "disable_web_page_preview": "true"}).encode()
    istek = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=govde)
    hata = None
    try:
        with urllib.request.urlopen(istek, timeout=15) as cevap:
            veri = json.loads(cevap.read() or b"{}")
        if not veri.get("ok"):
            hata = "Telegram kabul etmedi: " + str(veri.get("description") or "bilinmeyen hata")
    except urllib.error.HTTPError as h:
        try:
            aciklama = str(json.loads(h.read() or b"{}").get("description") or h.reason)
        except ValueError:
            aciklama = str(h.reason)
        if h.code == 401:
            hata = "Jeton geçersiz. BotFather'dan aldığınız jetonu yeniden girin."
        elif "chat not found" in aciklama.lower():
            hata = ("Sohbet bulunamadı. Bota Telegram'da önce bir mesaj yazın "
                    "ya da botu gruba ekleyin, sohbet numarasını da kontrol edin.")
        elif h.code == 403:
            hata = "Bot bu sohbete yazamıyor (engellenmiş ya da gruptan çıkarılmış olabilir)."
        else:
            hata = f"Telegram hatası {h.code}: {aciklama}"
    except (urllib.error.URLError, OSError, ValueError) as h:
        hata = ("Telegram'a ulaşılamadı (" + str(getattr(h, "reason", h)) + "). "
                "Panelin api.telegram.org adresine 443 portundan çıkışı açık mı?")
    if hata:
        hata = hata.replace(token, "***")
    with tg_kilit:
        tg_son.update(zaman=dt.datetime.now().isoformat(timespec="seconds"), hata=hata)
    return hata


def telegram_arkada(metin):
    """Panel işini bekletmeden gönderir; hata olursa günlüğe ve Ayarlar'a düşer."""
    def gonder():
        hata = telegram_gonder(metin)
        if hata:
            print("Telegram: " + hata, flush=True)
    threading.Thread(target=gonder, daemon=True).start()


def telegram_kip():
    kip = oku(TELEGRAM, {}).get("kip")
    return kip if kip in TG_KIPLER else "kapali"


def panel_baglantisi():
    return f"\nPanel: http://{PANEL_IP}:{PORT}" if PANEL_IP else ""


def sunucu_satiri(x):
    if x.get("durum") != "ok":
        return f"- {x.get('ad')}: ulaşılamadı"
    parca = []
    toplam, guv = int(x.get("toplam") or 0), int(x.get("guvenlik") or 0)
    if toplam:
        parca.append(f"{toplam} güncelleme" + (f" ({guv} güvenlik)" if guv else ""))
    if x.get("yeniden_baslat") == "evet":
        parca.append("yeniden başlatma gerekiyor")
    return f"- {x.get('ad')}: " + ", ".join(parca)


def kontrol_mesaji(sonuc):
    o = sonuc.get("ozet") or ozetle(sonuc)
    dikkat = [x for x in sonuc.get("sunucular", [])
              if x.get("durum") != "ok" or int(x.get("toplam") or 0) > 0
              or x.get("yeniden_baslat") == "evet"]
    if not o["toplam"]:
        return "Linux güncelleme kontrolü: listede sunucu yok." + panel_baglantisi(), True
    if dikkat:
        baslik = f"🟠 Linux güncelleme kontrolü: {len(dikkat)} sunucu ilgi bekliyor"
    else:
        baslik = f"🟢 Linux güncelleme kontrolü: {o['toplam']} sunucunun hepsi güncel"
    ozet = f"{o['toplam']} sunucu, {o['ulasilan']} ulaşıldı, {o['paket']} paket bekliyor"
    if o["guvenlik_bekleyen"]:
        ozet += f", {o['guvenlik_bekleyen']} sunucuda güvenlik güncellemesi var"
    satirlar = [baslik, ozet + "."]
    if dikkat:
        satirlar.append("")
        satirlar += [sunucu_satiri(x) for x in dikkat[:40]]
        if len(dikkat) > 40:
            satirlar.append(f"... ve {len(dikkat) - 40} sunucu daha")
    return "\n".join(satirlar) + panel_baglantisi(), bool(dikkat)


def gecmisi_buda():
    kayitlar = sorted(os.listdir(GECMIS))
    for eski in kayitlar[:-GECMIS_SINIRI]:
        shutil.rmtree(os.path.join(GECMIS, eski), ignore_errors=True)


def is_ac(tur, **ek):
    """Aynı anda tek iş çalışır. Kayıt dizinini açar, (kimlik, dizin) döner; meşgulse None."""
    with kilit:
        if durum["calisiyor"]:
            return None
        kimlik = time.strftime("%Y%m%d-%H%M%S")
        while os.path.exists(os.path.join(GECMIS, kimlik)):
            time.sleep(1)
            kimlik = time.strftime("%Y%m%d-%H%M%S")
        dizin = os.path.join(GECMIS, kimlik)
        os.makedirs(dizin)
        durum.update(BOS_DURUM, calisiyor=True, id=kimlik, baslangic=time.time(), tur=tur, **ek)
    return kimlik, dizin


def is_kapat():
    with kilit:
        durum.update(BOS_DURUM)


def ansible_kontrol(dizin, sunucular, log, sinir=CALISMA_SURESI):
    """Kontrol oyun kitabını çalıştırır; sonuç dizin/sonuc.json'a yazılır. rc döner."""
    envanter = os.path.join(dizin, "envanter.ini")
    envanter_yaz(envanter, sunucular)
    ortam = dict(os.environ, ANSIBLE_CONFIG=ANSIBLE_CFG, ANSIBLE_NOCOLOR="1",
                 ANSIBLE_FORCE_COLOR="0", PYTHONUNBUFFERED="1")
    log.flush()
    p = subprocess.Popen(
        ["ansible-playbook", "-i", envanter, PLAYBOOK,
         "-e", json.dumps({"rapor_dizini": dizin, "haric": " ".join(haric_desenleri())})],
        stdout=log, stderr=subprocess.STDOUT, env=ortam, cwd=dizin)
    try:
        return p.wait(timeout=sinir)
    except subprocess.TimeoutExpired:
        p.kill()
        log.write("\nSÜRE AŞIMI: kontrol bitmedi, durduruldu.\n")
        return -1


def calistir(tetik):
    acik = is_ac("kontrol")
    if acik is None:
        return None
    kimlik, dizin = acik
    threading.Thread(target=_calistir, args=(kimlik, dizin, tetik), daemon=True).start()
    return kimlik


def _calistir(kimlik, dizin, tetik):
    bas = time.time()
    rc = -1
    try:
        sunucular = oku(SUNUCULAR, [])
        with open(os.path.join(dizin, "log.txt"), "w", encoding="utf-8") as log:
            if not sunucular:
                log.write("Listede sunucu yok. Sunucular sekmesinden ekleyin.\n")
            else:
                rc = ansible_kontrol(dizin, sunucular, log)
        sonuc = oku(os.path.join(dizin, "sonuc.json"), {"sunucular": []})
        sonuc.update(id=kimlik, tur="kontrol", tetik=tetik, rc=rc, sure=round(time.time() - bas),
                     zaman=sonuc.get("zaman") or dt.datetime.now().isoformat(timespec="seconds"))
        sonuc["ozet"] = ozetle(sonuc)
        yaz(os.path.join(dizin, "sonuc.json"), sonuc)
        if sonuc["sunucular"]:
            with son_kilit:
                yaz(SON, sonuc)
        gecmisi_buda()
        kip = telegram_kip()
        if tetik == "zamanli" and kip != "kapali":
            if sonuc["sunucular"]:
                metin, dikkat = kontrol_mesaji(sonuc)
            else:
                metin, dikkat = ("🔴 Linux güncelleme kontrolü sonuç vermedi, Geçmiş'teki kayda bakın."
                                 + panel_baglantisi()), True
            if kip == "her" or dikkat:
                telegram_arkada(metin)
    finally:
        is_kapat()


def son_satiri_guncelle(ad, yeni=None, **isaret):
    """Son kontrol sonucundaki bir sunucunun satırını tazeler ya da ona işaret ekler."""
    with son_kilit:
        son = oku(SON, None)
        if not son:
            return
        for i, s in enumerate(son.get("sunucular", [])):
            if s.get("ad") == ad:
                satir = dict(yeni) if yeni else dict(s)
                if yeni:
                    satir.pop("yeniden_baslatma_istendi", None)
                satir.update(isaret)
                son["sunucular"][i] = satir
                break
        else:
            return
        son["ozet"] = ozetle(son)
        yaz(SON, son)


def sunucu_bul(ad):
    for s in oku(SUNUCULAR, []):
        if s.get("ad") == ad:
            return s
    return None


def haric_desenleri():
    ham = str(oku(AYARLAR, {}).get("haric", VARSAYILAN_HARIC))
    return [d for d in ham.replace(",", " ").split() if DESEN_RE.match(d)]


def ssh_komutu(adres, *arglar):
    uzak = "sudo -n " + ARAC_YOLU + " " + " ".join(shlex.quote(a) for a in arglar)
    return ["ssh", "-i", ANAHTAR, "-l", "guncelleme",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={os.path.join(SSH_DIZIN, 'known_hosts')}",
            "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=6",
            adres, uzak]


IZIN_YOK = ("Bu sunucuda güncelleme izni yok. Sunucular sekmesindeki Hazırlık Komutu'nu "
            "bu sunucuda bir kez daha çalıştırın; araç ve izin onunla gelir.")


def ssh_hatasi(metin):
    m = metin or ""
    if "sudo:" in m or "command not found" in m or "No such file" in m:
        return IZIN_YOK
    if "Permission denied" in m:
        return "Panel bu sunucuya giremedi (anahtar kabul edilmedi). Hazırlık komutunu yeniden çalıştırın."
    if "timed out" in m or "No route" in m or "Connection refused" in m or "Could not resolve" in m:
        return "Sunucuya SSH ile bağlanılamadı (kapalı ya da 22. kapı kapalı)."
    son = [x for x in m.strip().splitlines() if x.strip()]
    return (son[-1] if son else "bilinmeyen hata")[:300]


def onizle(s, mod):
    desen = ",".join(haric_desenleri()) or "-"
    try:
        p = subprocess.run(ssh_komutu(s["adres"], "onizle", mod, desen),
                           capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired:
        return {"hata": "Sunucu 4 dakikada cevap vermedi."}
    if p.returncode != 0:
        return {"hata": ssh_hatasi(p.stderr or p.stdout)}
    try:
        veri = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"hata": "Sunucunun cevabı okunamadı."}
    veri["desenler"] = haric_desenleri()
    return veri


def guncelle(ad, mod, paketler):
    s = sunucu_bul(ad)
    if not s:
        return None, "sunucu listede yok"
    acik = is_ac("guncelleme", sunucu=ad)
    if acik is None:
        return None, "başka bir iş sürüyor, bitince yeniden deneyin"
    kimlik, dizin = acik
    threading.Thread(target=_guncelle, args=(kimlik, dizin, s, mod, paketler), daemon=True).start()
    return kimlik, None


def _guncelle(kimlik, dizin, s, mod, paketler):
    bas = time.time()
    rc = -1
    satir = None
    zaman = dt.datetime.now().isoformat(timespec="seconds")
    try:
        desen = ",".join(haric_desenleri()) or "-"
        logyol = os.path.join(dizin, "log.txt")
        with open(logyol, "w", encoding="utf-8") as log:
            log.write(f"{s['ad']} güncellemesi ({MODLAR.get(mod, mod)}), başlatan: {KULLANICI}\n")
            log.write(f"Onaylanan {len(paketler)} paket: {', '.join(paketler)}\n")
            log.write(f"Dışarıda bırakılanlar: {desen if desen != '-' else 'yok'}\n\n")
            log.flush()
            p = subprocess.Popen(ssh_komutu(s["adres"], "kur", desen, *paketler),
                                 stdout=log, stderr=subprocess.STDOUT)
            try:
                rc = p.wait(timeout=GUNCELLEME_SURESI)
            except subprocess.TimeoutExpired:
                p.kill()
                log.write("\nSÜRE AŞIMI: güncelleme 60 dakikada bitmedi, panel beklemeyi bıraktı. "
                          "Sunucuda işlem sürüyor olabilir.\n")
            log.flush()
        if rc != 0:
            with open(logyol, encoding="utf-8", errors="replace") as f:
                icerik = f.read()
            if "PANEL-SONUC" not in icerik:
                with open(logyol, "a", encoding="utf-8") as log:
                    log.write("\nPANEL: " + ssh_hatasi(icerik.split("\n\n", 1)[-1]) + "\n")
        with open(logyol, "a", encoding="utf-8") as log:
            log.write("\n=== Sunucu yeniden okunuyor ===\n")
            kdizin = os.path.join(dizin, "kontrol")
            os.makedirs(kdizin, exist_ok=True)
            ansible_kontrol(kdizin, [s], log, sinir=10 * 60)
        k = oku(os.path.join(dizin, "kontrol", "sonuc.json"), {"sunucular": []})
        satir = next((x for x in k.get("sunucular", []) if x.get("ad") == s["ad"]), None)
        if satir and satir.get("durum") == "ok":
            son_satiri_guncelle(s["ad"], satir, guncellendi=zaman)
    finally:
        yaz(os.path.join(dizin, "sonuc.json"), {
            "id": kimlik, "tur": "guncelleme", "zaman": zaman, "sunucu": s["ad"], "mod": mod,
            "kim": KULLANICI, "rc": rc, "sure": round(time.time() - bas),
            "paket_sayisi": len(paketler), "paketler": paketler, "sonra": satir})
        gecmisi_buda()
        is_kapat()
        if telegram_kip() != "kapali":
            if rc == 0:
                metin = (f"✅ {s['ad']}: {len(paketler)} paket güncellendi "
                         f"({MODLAR.get(mod, mod)}), başlatan {KULLANICI}.")
                if satir and satir.get("durum") == "ok":
                    kalan = int(satir.get("toplam") or 0)
                    metin += f" Şimdi {kalan} güncelleme bekliyor." if kalan else " Şimdi güncel."
                    if satir.get("yeniden_baslat") == "evet":
                        metin += " Yeniden başlatma gerekiyor."
            else:
                metin = (f"❌ {s['ad']} güncellemesi başarısız oldu, başlatan {KULLANICI}. "
                         "Geçmiş'teki kayda bakın.")
            telegram_arkada(metin + panel_baglantisi())


def yeniden_baslat(ad):
    s = sunucu_bul(ad)
    if not s:
        return False, "sunucu listede yok"
    acik = is_ac("yeniden_baslatma", sunucu=ad)
    if acik is None:
        return False, "başka bir iş sürüyor, bitince yeniden deneyin"
    kimlik, dizin = acik
    bas = time.time()
    zaman = dt.datetime.now().isoformat(timespec="seconds")
    rc, hata = -1, None
    try:
        try:
            p = subprocess.run(ssh_komutu(s["adres"], "yeniden-baslat"),
                               capture_output=True, text=True, timeout=90)
            rc, cikti = p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            cikti = "Sunucu 90 saniyede cevap vermedi."
        with open(os.path.join(dizin, "log.txt"), "w", encoding="utf-8") as log:
            log.write(f"{ad} yeniden başlatma, başlatan: {KULLANICI}\n\n{cikti}\n")
            if rc != 0:
                hata = ssh_hatasi(cikti)
                log.write("\nPANEL: " + hata + "\n")
        if rc == 0:
            son_satiri_guncelle(ad, yeniden_baslatma_istendi=zaman)
        if telegram_kip() != "kapali":
            telegram_arkada((f"🔄 {ad} yeniden başlatılıyor, başlatan {KULLANICI}." if rc == 0 else
                             f"❌ {ad} yeniden başlatılamadı: {hata}") + panel_baglantisi())
        yaz(os.path.join(dizin, "sonuc.json"), {
            "id": kimlik, "tur": "yeniden_baslatma", "zaman": zaman, "sunucu": ad,
            "kim": KULLANICI, "rc": rc, "sure": round(time.time() - bas)})
        gecmisi_buda()
    finally:
        is_kapat()
    return rc == 0, hata


def zamanlayici():
    while True:
        try:
            ayar = oku(AYARLAR, {})
            simdi = dt.datetime.now()
            bugun = simdi.strftime("%Y-%m-%d")
            if ayar.get("otomatik") and SAAT_RE.match(str(ayar.get("saat", ""))):
                hedef = dt.datetime.strptime(bugun + " " + ayar["saat"], "%Y-%m-%d %H:%M")
                try:
                    with open(SON_ZAMANLI, encoding="utf-8") as f:
                        son_gun = f.read().strip()
                except OSError:
                    son_gun = ""
                # saatinde başka iş sürüyorsa bir saat boyunca yeniden dener
                if son_gun != bugun and 0 <= (simdi - hedef).total_seconds() < 3600:
                    if calistir("zamanli"):
                        with open(SON_ZAMANLI, "w", encoding="utf-8") as f:
                            f.write(bugun)
        except Exception as hata:  # zamanlayıcı hiç durmasın
            print("zamanlayici hatasi:", hata, flush=True)
        time.sleep(20)


def gecmis_listesi():
    liste = []
    for kimlik in sorted(os.listdir(GECMIS), reverse=True):
        s = oku(os.path.join(GECMIS, kimlik, "sonuc.json"), None)
        if s and ("ozet" in s or s.get("tur") in ("guncelleme", "yeniden_baslatma")):
            liste.append({k: s.get(k) for k in ("id", "zaman", "tur", "tetik", "rc", "sure", "ozet",
                                                 "sunucu", "mod", "kim", "paket_sayisi")})
    return liste


def hazirlik_komutlari():
    with open(HAZIRLIK, encoding="utf-8") as f:
        betik = f.read()
    with open(ARAC, "rb") as f:
        arac = base64.b64encode(f.read()).decode()
    ust = f"KAYNAK='{PANEL_IP}'\nANAHTAR='{acik_anahtar()}'\nARAC='{arac}'\n"
    b64 = base64.b64encode(gzip.compress((ust + betik).encode(), mtime=0)).decode()
    return {
        "sudo": f"echo {b64} | base64 -d | gunzip | sudo bash",
        "root": f"echo {b64} | base64 -d | gunzip | bash",
        "geri_al": "sudo userdel -r guncelleme; sudo rm -f /etc/sudoers.d/guncelleme " + ARAC_YOLU,
    }


def log_kuyrugu(kimlik, satir=400):
    yol = os.path.join(GECMIS, kimlik, "log.txt")
    try:
        with open(yol, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-satir:])
    except OSError:
        return ""


class Isleyici(BaseHTTPRequestHandler):
    server_version = "GuncellemePaneli/1.1"

    def log_message(self, fmt, *args):
        pass

    def yetkili(self):
        if not SIFRE:
            return True
        baslik = self.headers.get("Authorization", "")
        if baslik.startswith("Basic "):
            try:
                k, _, s = base64.b64decode(baslik[6:]).partition(b":")
            except ValueError:
                return False
            adaylar = [SIFRE.encode()]
            try:
                adaylar.append(SIFRE.encode("latin-1"))
            except UnicodeEncodeError:
                pass
            return hmac.compare_digest(k, KULLANICI.encode()) and any(hmac.compare_digest(s, a) for a in adaylar)
        return False

    def gonder(self, kod, govde, tur="application/json; charset=utf-8", ek=None):
        if isinstance(govde, (dict, list)):
            govde = json.dumps(govde, ensure_ascii=False)
        if isinstance(govde, str):
            govde = govde.encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", tur)
        self.send_header("Content-Length", str(len(govde)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (ek or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(govde)

    def girisi_iste(self):
        self.gonder(401, {"hata": "giriş gerekli"},
                    ek={"WWW-Authenticate": 'Basic realm="Guncelleme Paneli", charset="UTF-8"'})

    def do_GET(self):
        if not self.yetkili():
            return self.girisi_iste()
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            with open(os.path.join(UYG, "static", "index.html"), "rb") as f:
                return self.gonder(200, f.read(), "text/html; charset=utf-8")
        if u.path == "/api/durum":
            with kilit:
                d = dict(durum)
            return self.gonder(200, {
                "son": oku(SON, None), "calisma": d, "ayarlar": oku(AYARLAR, {}),
                "sunucular": oku(SUNUCULAR, []), "gecmis": gecmis_listesi(),
                "panel_ip": PANEL_IP, "acik_anahtar": acik_anahtar(),
                "telegram": telegram_ayar()})
        if u.path == "/api/log":
            kimlik = (q.get("id") or [""])[0]
            if not ID_RE.match(kimlik):
                return self.gonder(400, {"hata": "geçersiz kayıt"})
            return self.gonder(200, log_kuyrugu(kimlik), "text/plain; charset=utf-8")
        if u.path == "/api/sonuc":
            kimlik = (q.get("id") or [""])[0]
            if not ID_RE.match(kimlik):
                return self.gonder(400, {"hata": "geçersiz kayıt"})
            return self.gonder(200, oku(os.path.join(GECMIS, kimlik, "sonuc.json"), {}))
        if u.path == "/api/hazirlik":
            return self.gonder(200, hazirlik_komutlari())
        if u.path == "/rapor.csv":
            kimlik = (q.get("id") or [""])[0]
            yol = os.path.join(GECMIS, kimlik, "rapor.csv")
            if ID_RE.match(kimlik) and os.path.exists(yol):
                with open(yol, "rb") as f:
                    return self.gonder(200, f.read(), "text/csv; charset=utf-8", ek={
                        "Content-Disposition": f'attachment; filename="guncelleme-{kimlik}.csv"'})
            return self.gonder(404, {"hata": "rapor yok"})
        return self.gonder(404, {"hata": "bulunamadı"})

    def json_govde(self):
        uzunluk = int(self.headers.get("Content-Length") or 0)
        if uzunluk > 200_000:
            raise ValueError("çok büyük")
        return json.loads(self.rfile.read(uzunluk) or b"{}")

    def do_POST(self):
        if not self.yetkili():
            return self.girisi_iste()
        # Başka sitelerden gönderilen formları engeller (CSRF)
        if self.headers.get("X-Panel") != "1":
            return self.gonder(403, {"hata": "izin yok"})
        u = urlparse(self.path)
        try:
            govde = self.json_govde()
        except ValueError:
            return self.gonder(400, {"hata": "geçersiz istek"})
        if u.path == "/api/calistir":
            kimlik = calistir("elle")
            if kimlik is None:
                return self.gonder(409, {"hata": "zaten çalışıyor"})
            return self.gonder(200, {"id": kimlik})
        if u.path == "/api/sunucular":
            liste = govde.get("sunucular")
            if not isinstance(liste, list) or len(liste) > 500:
                return self.gonder(400, {"hata": "liste geçersiz"})
            temiz, adlar = [], set()
            for s in liste:
                ad = str(s.get("ad", "")).strip()
                adres = str(s.get("adres", "")).strip()
                aciklama = str(s.get("aciklama", "")).strip()[:120]
                if not AD_RE.match(ad) or not ADRES_RE.match(adres):
                    return self.gonder(400, {"hata": f"geçersiz ad veya adres: {ad or '(boş)'}"})
                if ad.lower() in adlar:
                    return self.gonder(400, {"hata": f"aynı ad iki kez: {ad}"})
                adlar.add(ad.lower())
                temiz.append({"ad": ad, "adres": adres, "aciklama": aciklama})
            yaz(SUNUCULAR, temiz)
            return self.gonder(200, {"tamam": True})
        if u.path == "/api/ayarlar":
            ayar = oku(AYARLAR, {})
            if "saat" in govde:
                saat = str(govde.get("saat", ""))
                if not SAAT_RE.match(saat):
                    return self.gonder(400, {"hata": "saat SS:DD biçiminde olmalı"})
                ayar["saat"] = saat
                ayar["otomatik"] = bool(govde.get("otomatik"))
            if "haric" in govde:
                desenler = str(govde.get("haric", "")).replace(",", " ").split()
                for d in desenler:
                    if not DESEN_RE.match(d):
                        return self.gonder(400, {"hata": f"geçersiz paket deseni: {d[:40]} "
                                                         "(küçük harf, rakam, nokta, tire ve * olabilir)"})
                ayar["haric"] = " ".join(desenler[:50])
            yaz(AYARLAR, ayar)
            return self.gonder(200, {"tamam": True})
        if u.path == "/api/telegram":
            if govde.get("sil"):
                try:
                    os.remove(TELEGRAM)
                except OSError:
                    pass
                return self.gonder(200, {"tamam": True})
            t = oku(TELEGRAM, {})
            token = str(govde.get("token") or "").strip()
            sohbet = str(govde.get("sohbet") or "").strip()
            kip = str(govde.get("kip") or "kapali")
            if token:
                if not TOKEN_RE.match(token):
                    return self.gonder(400, {"hata": "Jeton 123456789:ABC... biçiminde olmalı "
                                                     "(BotFather'ın verdiği)."})
                t["token"] = token
            if not t.get("token"):
                return self.gonder(400, {"hata": "Bot jetonunu girin."})
            if not SOHBET_RE.match(sohbet):
                return self.gonder(400, {"hata": "Sohbet numarası rakamlardan oluşmalı (grupta başında "
                                                 "- olur) ya da @kanaladi olmalı."})
            if kip not in TG_KIPLER:
                return self.gonder(400, {"hata": "geçersiz seçim"})
            t.update(sohbet=sohbet, kip=kip)
            yaz(TELEGRAM, t)
            try:
                os.chmod(TELEGRAM, 0o600)
            except OSError:
                pass
            return self.gonder(200, {"tamam": True})
        if u.path == "/api/telegram-dene":
            son = oku(SON, None)
            metin = "Linux Güncelleme Paneli deneme mesajı. Bildirimler bu sohbete gelecek."
            if son and son.get("sunucular"):
                metin += "\n\nSon kontrolün özeti:\n" + kontrol_mesaji(son)[0]
            else:
                metin += panel_baglantisi()
            hata = telegram_gonder(metin)
            return self.gonder(502 if hata else 200, {"hata": hata} if hata else {"tamam": True})
        if u.path in ("/api/onizle", "/api/guncelle", "/api/yeniden-baslat"):
            ad = str(govde.get("ad", ""))
            s = sunucu_bul(ad) if AD_RE.match(ad) else None
            if not s:
                return self.gonder(400, {"hata": "sunucu listede yok"})
            if u.path == "/api/yeniden-baslat":
                tamam, hata = yeniden_baslat(ad)
                return self.gonder(200 if tamam else 409 if hata and "sürüyor" in hata else 502,
                                   {"tamam": True} if tamam else {"hata": hata or "yeniden başlatılamadı"})
            mod = str(govde.get("mod", ""))
            if mod not in MODLAR:
                return self.gonder(400, {"hata": "geçersiz seçim"})
            if u.path == "/api/onizle":
                return self.gonder(200, onizle(s, mod))
            paketler = govde.get("paketler")
            if (not isinstance(paketler, list) or not 0 < len(paketler) <= 3000
                    or not all(isinstance(x, str) and PAKET_RE.match(x) for x in paketler)):
                return self.gonder(400, {"hata": "paket listesi geçersiz"})
            # Çok mimarili sunucularda (amd64 + i386) aynı paket adı iki kez gelir; birini tut.
            paketler = list(dict.fromkeys(paketler))
            kimlik, hata = guncelle(ad, mod, paketler)
            if kimlik is None:
                return self.gonder(409, {"hata": hata})
            return self.gonder(200, {"id": kimlik})
        return self.gonder(404, {"hata": "bulunamadı"})


def main():
    hazirla()
    if not SIFRE:
        print("UYARI: PANEL_SIFRE boş, panel şifresiz açık!", flush=True)
    threading.Thread(target=zamanlayici, daemon=True).start()
    sunucu = ThreadingHTTPServer(("0.0.0.0", PORT), Isleyici)
    print(f"Panel {PORT} portunda çalışıyor", flush=True)
    sunucu.serve_forever()


if __name__ == "__main__":
    main()

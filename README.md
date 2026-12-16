# Linux Güncelleme Paneli

Linux sunucularınızda bekleyen güncellemeleri tek ekranda gösteren, siz onaylayınca da yükselten küçük bir web paneli. Arkada Ansible çalışır, panelin kendisi Python standart kitaplığıyla yazılmıştır ve tek bir Docker konteynerinde durur.

## Ne yapar

- Her sunucuda kaç güncelleme beklediğini, bunların kaçının güvenlik güncellemesi olduğunu, yeniden başlatma gerekip gerekmediğini ve sabitlenmiş (hold) paketleri gösterir.
- Kontrolü elle ya da her gün belirlediğiniz saatte çalıştırır. Sonuçları CSV olarak indirebilirsiniz.
- Bir sunucuda **Güncelle**'ye basınca önce neyin kurulacağını gösterir, onaylarsanız yalnız o paketleri yükseltir. "Yalnız güvenlik" ya da "Tümü" seçilebilir.
- Ayarlar'da listelediğiniz paketlere (ör. `wazuh-*`) hiç dokunmaz.
- Yeniden başlatma ayrı bir düğmedir, kendiliğinden olmaz.
- Her işi kimin başlattığıyla birlikte Geçmiş'e yazar, çıktısını saklar.
- İsterseniz günlük kontrolün özetini, her güncellemeyi ve yeniden başlatmayı Telegram'a yazar.

## Güvenlik modeli

- Panel sunuculara `guncelleme` adlı ayrı bir kullanıcıyla, yalnız SSH anahtarıyla bağlanır. Bu kullanıcının şifresi yoktur.
- Anahtar sunucuya `from="PANEL_IP",restrict` ile eklenir: yalnız panelin adresinden kabul edilir, port yönlendirme ve terminal açamaz.
- `guncelleme` kullanıcısı sudo ile yalnız iki şey çalıştırabilir: `apt-get update -qq` ve `/usr/local/sbin/panel-guncelle`.
- `panel-guncelle` dar bir araçtır: kurulacakları listeler, yalnız adı verilen ve güncellemesi bekleyen paketleri yükseltir ya da sunucuyu 1 dakika sonra yeniden başlatır. Paket kaldırmaz, depo eklemez, yerel ayar dosyalarının üzerine yazmaz. Her işi `/var/log/panel-guncelle.log` dosyasına yazar.
- Kontrol salt okumadır. Panel kendiliğinden hiçbir paket kurmaz; her kurulum bir insanın onayıyla başlar.
- Web girişi HTTP Basic ile korunur. Paneli yalnız yönetim ağınızdan erişilebilir tutun; internete açmayın ya da önüne HTTPS veren bir ters vekil koyun.
- Telegram bot jetonu yalnız `veri/telegram.json` içinde durur ve tarayıcıya hiç geri gönderilmez.

## Gereksinimler

- Panel için Docker çalıştırabilen küçük bir Linux makine (2 çekirdek, 2-4 GB bellek yeter). `kurulum/kur.sh` Ubuntu ve Debian içindir.
- Panelden sunuculara SSH (22) erişimi.
- Telegram kullanacaksanız panelden `api.telegram.org` adresine HTTPS (443) çıkışı.

Hedef sunucular: Debian, Ubuntu ve Proxmox VE ile denendi. RHEL ailesi (Rocky, Alma, dnf) için kontrol desteği vardır ama daha az denenmiştir.

## Kurulum

Proxmox kullanıyorsanız `kurulum/proxmox-vm.sh` panel için hazır bir Ubuntu 24.04 VM açar. Betiğin başındaki köprü, VLAN ve depolama değişkenlerini kendi ortamınıza göre düzeltip Proxmox sunucusunda root olarak çalıştırın.

Panel makinesinde:

```bash
sudo apt-get install -y git
sudo git clone https://github.com/cakgoz/linux-guncelleme-paneli.git /opt/guncelleme-paneli
sudo chown -R "$USER" /opt/guncelleme-paneli
cd /opt/guncelleme-paneli
bash kurulum/kur.sh
```

Betik panel kullanıcı adını, şifresini ve panelin IP adresini sorar, Docker'ı kurar ve paneli başlatır. Sonunda tarayıcıda açacağınız adresi yazar (`http://PANEL_IP:8080`).

## Sunucu ekleme

1. Panelde **Sunucular** sekmesinde sunucunun adını ve adresini ekleyin.
2. Panel size o sunucu için bir hazırlık komutu gösterir. Sunucuya SSH ile bağlanıp bu komutu yapıştırın. Komut `guncelleme` kullanıcısını açar, panelin anahtarını ekler ve `panel-guncelle` aracını kurar. Paket kurmaz; aynı sunucuda yeniden çalıştırmak güvenlidir.
3. **Şimdi Kontrol Et**'e basın.

### Toplu ekleme

Çok sayıda sunucu için **Sunucular** sekmesindeki **Toplu Ekle** düğmesini kullanın. Her satıra bir sunucu yazın ya da Excel'den yapıştırın:

```
web01, 192.0.2.10, Web sunucusu
db01;192.0.2.11;Veritabanı
yedek.ornek.local
```

- Alanlar virgül, noktalı virgül, sekme ya da boşlukla ayrılabilir; açıklama isteğe bağlıdır.
- Yalnız adres yazılırsa ad adresten çıkarılır (DNS adında ilk parça, IP'de adresin kendisi).
- `#` ile başlayan satırlar ve `ad,adres` başlığı atlanır. CSV dosyası da seçilebilir.
- Eklemeden önce önizleme gösterilir: listede zaten olanlar atlanır, geçersiz satırlar ve tekrar eden adlar işaretlenir ve eklenmez.

Hazırlık komutu bütün sunucular için aynıdır; eklenen her sunucuda bir kez çalıştırmanız yeterlidir.

## Telegram bildirimi

1. Telegram'da BotFather ile bir bot açın ve verdiği jetonu alın.
2. Bota bir mesaj yazın ya da botu bildirimlerin gideceği gruba ekleyin.
3. Sohbet numarasını öğrenin: tarayıcıda `https://api.telegram.org/bot<JETON>/getUpdates` adresini açın, `"chat":{"id": ...}` değerini alın. Gruplarda bu sayı eksiyle başlar.
4. Panelde **Ayarlar > Telegram Bildirimi** kutusuna jetonu ve sohbet numarasını girin, ne zaman yazacağını seçip kaydedin, sonra **Deneme Mesajı Gönder**'e basın.

Seçenekler: günlük kontrolde yalnız bekleyen güncelleme, yeniden başlatma ya da ulaşılamayan sunucu varsa yaz; her günlük kontrolde yaz; kapalı. Güncelleme ve yeniden başlatma mesajları bildirim açıkken her zaman gider.

## Paneli güncelleme

```bash
cd /opt/guncelleme-paneli
bash kurulum/guncelle.sh
```

Şifreniz (`.env`) ve verileriniz (`veri/`: sunucu listesi, geçmiş, panelin SSH anahtarı, Telegram ayarı) olduğu gibi kalır. Web şifresini değiştirmek için `bash kurulum/sifre-yenile.sh`.

## Dosyalar

| Yol | Ne işe yarar |
| --- | --- |
| `panel.py` | Web sunucusu, iş sırası, zamanlayıcı, Telegram |
| `static/index.html` | Arayüz |
| `ansible/guncelleme-kontrol.yml` | Bekleyen güncellemeleri okuyan salt okuma oyun kitabı |
| `ansible/hazirlik.sh` | Hedef sunucuya `guncelleme` kullanıcısını ve aracı kuran betik |
| `ansible/panel-guncelle` | Hedef sunucudaki sınırlı güncelleme aracı |
| `kurulum/` | Kurulum, güncelleme, şifre ve Proxmox VM betikleri |

## Lisans

MIT. Ayrıntılar `LICENSE` dosyasında.

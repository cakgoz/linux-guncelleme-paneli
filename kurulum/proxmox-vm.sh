#!/bin/bash
# İsteğe bağlı: Proxmox'ta panel için küçük bir Ubuntu 24.04 VM açar.
# Proxmox sunucusunda root olarak çalıştırın: bash proxmox-vm.sh
# Önce aşağıdaki değişkenleri kendi ortamınıza göre düzeltin.
set -e
KOPRU=vmbr0            # VM'in bağlanacağı köprü
VLAN=                  # VLAN etiketi (yoksa boş bırakın)
DEPOLAMA=local-lvm     # Disk ve cloud-init diskinin duracağı depolama
KULLANICI=panel        # VM'de açılacak yönetici kullanıcı
VM_ADI=guncelleme-paneli
DISK=40G
IMAJ_DIZINI=/var/lib/vz/template/cloud

read -p "VM'e girerken kullanacağınız SSH açık anahtarı (ör. cat ~/.ssh/id_ed25519.pub çıktısı): " ANAHTAR
read -s -p "VM'deki $KULLANICI kullanıcısı için şifre: " P; echo; export P
case "$ANAHTAR" in ssh-*|ecdsa-*) ;; *) echo "DUR: açık anahtar ssh- ile başlamalı."; exit 1;; esac

mkdir -p "$IMAJ_DIZINI" && cd "$IMAJ_DIZINI"
wget -q -N https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
wget -q -O SHA256SUMS https://cloud-images.ubuntu.com/noble/current/SHA256SUMS
grep ' \*noble-server-cloudimg-amd64.img$' SHA256SUMS | sha256sum -c -

ANAHTAR_DOSYASI=$(mktemp)
echo "$ANAHTAR" > "$ANAHTAR_DOSYASI"
AG="virtio,bridge=$KOPRU"; [ -n "$VLAN" ] && AG="$AG,tag=$VLAN"
VMID=$(pvesh get /cluster/nextid)
qm create "$VMID" --name "$VM_ADI" --description "Linux güncelleme paneli" \
  --ostype l26 --cpu host --cores 2 --memory 4096 --scsihw virtio-scsi-single \
  --net0 "$AG" --agent enabled=1 --serial0 socket --vga serial0 --onboot 1
qm set "$VMID" --scsi0 "$DEPOLAMA:0,import-from=$IMAJ_DIZINI/noble-server-cloudimg-amd64.img,discard=on,iothread=1,ssd=1"
qm resize "$VMID" scsi0 "$DISK"
qm set "$VMID" --ide2 "$DEPOLAMA:cloudinit" --boot order=scsi0 --ciuser "$KULLANICI" --cipassword "$P" \
  --sshkeys "$ANAHTAR_DOSYASI" --ipconfig0 ip=dhcp --ciupgrade 1
rm -f "$ANAHTAR_DOSYASI"
unset P
if pvesm status --content snippets 2>/dev/null | grep -q '^local '; then
  D=$(pvesm path "local:snippets/$VM_ADI-vendor.yaml")
  printf '#cloud-config\npackages: [qemu-guest-agent, git]\nruncmd:\n  - systemctl enable --now qemu-guest-agent\n' > "$D"
  qm set "$VMID" --cicustom "vendor=local:snippets/$VM_ADI-vendor.yaml"
  AJAN=1
fi
qm start "$VMID"
MAC=$(qm config "$VMID" | grep -o 'virtio=[0-9A-Fa-f:]*' | cut -d= -f2)
echo "VM $VMID açıldı. MAC: $MAC  Ad: $VM_ADI"
if [ -n "$AJAN" ]; then
  echo "DHCP'den aldığı IP bekleniyor (ilk açılış güncellemesiyle birkaç dakika sürer)..."
  for i in $(seq 1 100); do
    IP=$(qm guest cmd "$VMID" network-get-interfaces 2>/dev/null | grep -oE '"ip-address" *: *"[0-9.]+"' | grep -oE '[0-9.]+"$' | tr -d '"' | grep -v '^127\.' | head -1)
    [ -n "$IP" ] && break; sleep 5
  done
fi
[ -n "$IP" ] && echo "TAMAM: VM $VMID ağda: $IP" || echo "IP'yi DHCP kira listesinde bu MAC ya da $VM_ADI adıyla bulun: $MAC"

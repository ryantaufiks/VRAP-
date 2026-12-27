# VRAP: Verified Recovery Automation Platform

[English](README.md) | Bahasa Indonesia

*Backups, proven to restore.*

Backup terenkripsi yang tidak bisa dihapus agent, diuji pulih otomatis, dengan laporan bukti.

**Status 0.16.0: prototipe.** Klien Linux dan Windows: folder, dengan atau tanpa database (PostgreSQL di Linux, SQL Server di Windows).
Agent Windows pernah diuji di satu mesin Windows Server 2022 (Server Core) dengan SQL Server 2022 Express, pada versi sebelumnya. Backup folder
di Windows 11 belum dicoba di mesin sungguhan. Jangan dipakai untuk data klien sungguhan.

## Pasang server (Ubuntu 24.04 atau Debian 13)

Sudah diuji: server utama di Ubuntu 24.04, server kedua di Debian 13, dan klien di keduanya, lewat jaringan antar dua VM.

    sudo apt install ./vrap-server_0.16.0_amd64.deb
    sudo vrap-server init --host backup.contoh.com
    sudo systemctl restart vrap-server
    sudo vrap-server add-client toko-a --tables customers,orders --out toko-a.enroll

Buka port TCP 8443 dari mesin klien. `toko-a.enroll` berisi kunci rahasia: kirim lewat jalur aman.

## Klien dengan folder saja (Linux atau Windows)

Tambahkan klien di dashboard, atau di server dengan `sudo vrap-server add-client laptop --out laptop.enroll`. Untuk laptop yang sering
dimatikan, tambahkan `--max-age-hours 72`, supaya tidak dilaporkan terlambat tiap malam. Lalu di klien:

    sudo vrap-agent setup --enroll laptop.enroll --files /home/saya/Documents --files /srv/data    # Linux
    .\vrap-agent-0.16.0.exe setup --enroll laptop.enroll --files "C:\Users\saya\Documents"        # Windows, PowerShell sebagai Administrator

- Ulangi `--files` untuk tiap folder. Ubah kemudian dengan `vrap-agent folders --add FOLDER`, `--remove`, `--exclude NAMA`, `--include NAMA`.
  Cakupan backup hanya bisa diubah di klien, tidak pernah dari server.
- Cache dan sampah tidak ikut: `.cache`, `node_modules`, `__pycache__`, recycle bin, dan sejenisnya. `setup` menampilkan daftarnya.
  Pakai `--no-default-excludes` untuk mencadangkan semuanya.
- File yang tidak terbaca tidak ikut di-backup, dihitung, dan ditampilkan di halaman klien serta laporan. Pada OneDrive, file yang hanya ada
  di cloud termasuk di antaranya.
- Agent butuh ruang kosong sebesar foldernya, karena membuat salinan sementara dulu. Server VRAP butuh ruang yang sama untuk ujinya.
- Uji pulih mengembalikan semua file dan mencocokkannya dengan catatan yang dibuat di klien. Tidak ada database yang dinyalakan, jadi ini
  tidak membuktikan bahwa sebuah program bisa memakai file itu.
- Folder pribadi wajar berisi beberapa file terenkripsi, jadi pendeteksi ransomware mencari perubahannya: 3 file atau lebih yang berubah menjadi
  data acak, 10 file acak baru atau lebih, file umpan yang tersentuh, atau lebih dari separuh file berubah (paling sedikit 10).
- **Baru merapikan banyak file?** Backup itu akan ditandai mencurigakan. Periksa isinya, lalu pilih "Perubahan ini memang disengaja?" di halaman
  klien, atau jalankan `sudo vrap-server accept-backup KLIEN ID --reason "..."`. Alasannya ikut tampil di laporan.

## Pasang agent untuk PostgreSQL (di mesin klien)

    sudo apt install ./vrap-agent_0.16.0_amd64.deb

Buat pengguna database yang hanya bisa membaca (ganti `SANDI`):

    sudo -u postgres psql -c "CREATE ROLE backup LOGIN PASSWORD 'SANDI'" -c "GRANT pg_read_all_data TO backup"
    echo '127.0.0.1:5432:toko:backup:SANDI' | sudo install -m 0600 /dev/stdin /etc/vrap-agent/pgpass

Hubungkan ke server:

    sudo vrap-agent setup --enroll toko-a.enroll --files /srv/toko \
      --dsn "host=127.0.0.1 user=backup dbname=toko"
    sudo vrap-agent backup
    rm toko-a.enroll

Agent membutuhkan ruang kosong sebesar data yang dicadangkan.

**Jadwal ditentukan di server**, bawaannya tiap jam. Untuk server kecil atau database besar, pakai jarak lebih longgar,
misalnya `add-client ... --every-hours 6`. Tiap backup baru ikut diuji pulih, jadi jarak ini juga menentukan beban server.

**Versi PostgreSQL di server VRAP harus sama atau lebih baru dari milik klien.** Ubuntu 24.04 membawa versi 16, sedangkan
Debian 13 membawa versi 17. Bila klien lebih baru, pasang versinya di server VRAP dari repositori resmi PostgreSQL:

    sudo apt install postgresql-common
    sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
    sudo apt install postgresql-17

VRAP otomatis memakai versi terbaru yang terpasang.

## Klien Windows dengan SQL Server

**Di server VRAP, sekali saja.** Lab memulihkan backup ke SQL Server 2022 for Linux, yang perlu dipasang terpisah
dari [repositori Microsoft](https://learn.microsoft.com/sql/linux/sql-server-linux-setup). Layanannya tidak perlu
dinyalakan (`sudo systemctl disable --now mssql-server`). Server butuh RAM bebas minimal 2 GB dan disk bebas sebesar
data klien terbesar (dua kali: file `.bak` dan hasil pulihnya).

    sudo vrap-server mssql-setup --edition Developer --accept-eula
    sudo vrap-server add-client toko-b --engine mssql --tables dbo.Pelanggan,dbo.Pesanan --out toko-b.enroll

Edisi `Developer` hanya boleh untuk pengembangan dan uji. Untuk layanan berbayar pakai edisi yang lisensinya sesuai.

**Di Windows Server**, buka PowerShell sebagai Administrator dengan akun yang menjadi sysadmin SQL Server:

    .\vrap-agent-0.16.0.exe setup --enroll toko-b.enroll --files D:\Data --database Toko
    & "C:\Program Files\VRAP Agent\vrap-agent.exe" backup
    del toko-b.enroll

Untuk instance bernama, tambahkan `--instance SQLEXPRESS`. `setup` memasang program, memberi akun SYSTEM hak baca dan
backup hanya untuk database itu, menaruh file umpan, dan membuat jadwal di Task Scheduler sesuai `--every-hours`.

- Backup dibuat dengan `COPY_ONLY`, jadi tidak mengganggu rangkaian backup lain milik klien.
- Agent membutuhkan ruang kosong di drive C sebesar database ditambah file yang dicadangkan.
- Jumlah baris dihitung sebelum dan sesudah backup; hasil pulih harus berada di antaranya. Tabel yang banyak ditambah
  **dan** dihapus pada saat bersamaan bisa salah dinyatakan gagal; jangan jadikan tabel seperti itu `--tables`.
- Belum didukung: database dengan TDE, SQL Server lebih baru dari 2022, beberapa database sekaligus, Active Directory.
- SQL Server biasanya baru menyala sekitar dua menit setelah Windows boot; backup manual sebelum itu akan gagal.
- Belum diuji: Windows Server 2016/2019/2025, versi dengan desktop, SQL Server Standard, dan database besar.
- File exe belum ditandatangani, jadi SmartScreen atau antivirus bisa memperingatkan.

Status di `vrap-server status`: `PASSED` lulus, `SUSPECT` curiga ransomware, `FAILED` gagal pulih, `OVERDUE` backup terlambat,
`UNTESTED` menunggu uji, `NO BACKUP YET` belum ada backup.

## Memulihkan data klien

Hasil pemulihan selalu masuk ke folder dan database **baru**. Data yang sudah ada tidak pernah ditimpa, jadi perintah ini aman dicoba.

**1. Bersihkan mesinnya dulu.** Setelah serangan, pasang ulang sistem operasi atau pakai mesin baru. Memulihkan ke mesin yang
masih dikuasai penyerang tidak ada gunanya.

**2. Ambil ID titik pulih bersih** dari dashboard atau `sudo vrap-server status`. Jangan sekadar memilih yang terbaru.
Backup dari mesin yang sudah dibajak bisa membawa perintah database berbahaya, jadi pakai hanya titik yang berstatus `PASSED`.

**3. Mesin pengganti saja:** buat pendaftaran baru di server VRAP. Sandi agent lama langsung tidak berlaku.

    sudo vrap-server renew-client toko-a --out toko-a.enroll

**4. Pulihkan di klien.** Di Linux (untuk mesin pengganti, pasang `vrap-agent` dan PostgreSQL, buat pengguna databasenya, lalu
tambahkan `--enroll toko-a.enroll`):

    sudo vrap-agent restore                      # daftar backup
    sudo vrap-agent restore ID --to /srv/pulih --database toko_pulih --owner PENGGUNA_APLIKASI

Di Windows, dari PowerShell sebagai Administrator dengan akun sysadmin SQL Server (untuk mesin pengganti, jalankan
`.\vrap-agent-0.16.0.exe` dan tambahkan `--enroll toko-b.enroll`, serta `--instance SQLEXPRESS` bila perlu):

    & "C:\Program Files\VRAP Agent\vrap-agent.exe" restore ID --to D:\Pulih --database Toko_Pulih

Tiap file dicocokkan dengan catatan backup, dan jumlah baris tabel wajib dihitung ulang.

**5. Periksa hasilnya, lalu arahkan aplikasi** ke database baru dan salin isi folder `files` ke tempat aplikasi.

**6. Mesin pengganti saja:** jalankan `vrap-agent setup` dengan pendaftaran yang sama agar backup berjalan lagi, lalu buat ulang recovery kit.
Taruh datanya di folder dengan nama yang sama seperti dulu. Dengan nama lain, backup berikutnya tampak seperti perubahan massal dan perlu disetujui sekali.

- Folder hasil hanya bisa dibuka administrator. Di Windows, **salin** isinya, jangan dipindah, supaya izinnya mengikuti folder tujuan.
- Linux: pemilik dan izin file ikut kembali untuk backup yang dibuat agent 0.8.0 ke atas. Windows: izin file tidak ikut.
- Hak akses (GRANT) PostgreSQL tidak ikut; `--owner` menjadikan pengguna aplikasi pemilik semua tabel.
- SQL Server: login ada di luar database. Di mesin pengganti, buat ulang login aplikasi dan hubungkan dengan `ALTER USER ... WITH LOGIN = ...`.
- Butuh ruang kosong sekitar dua kali ukuran backup di Linux dan tiga kali di Windows bila database ikut dipulihkan.

## Salinan kedua (sangat disarankan)

Tanpa ini, siapa pun yang menguasai root di server VRAP bisa menghapus semua backup. Pilih salah satu tempat:

| Tempat | Tahan peretas yang menguasai server utama? | Cocok untuk |
|---|---|---|
| **Server kedua milik sendiri** | Ya, menolak hapus dan timpa | Tanpa cloud, data tetap di tempat Anda |
| **Cloud S3** (AWS, Wasabi, Backblaze B2, dan lain-lain) | Ya, terkunci selama masa simpan | Tidak punya lokasi kedua |
| **Disk, USB, atau NAS** | **Tidak**, hanya tahan disk rusak | Perlindungan dasar atau tambahan |

Setelah memilih, jalankan `sudo systemctl start vrap-offsite`, lalu `sudo vrap-server recovery-kit --out vrap-kit.json`.
Salinan berjalan otomatis tiap 30 menit.

**Lokal dan cloud sekaligus:** jalankan `offsite-setup` sekali untuk tiap jenis, paling banyak satu tempat per jenis. Disk
lokal mempercepat pemulihan, cloud atau server kedua melindungi bila kantornya hilang atau servernya dibajak. Masalah di
satu tempat tidak menghentikan yang lain. Untuk berhenti: `sudo vrap-server offsite-remove folder` (atau `s3`, `server`).

**Simpan `vrap-kit.json` di luar server.** Tanpa kit, salinan kedua tidak bisa dibuka. Buat ulang tiap ada klien baru.

### Server kedua milik sendiri

Pasang `vrap-server` di mesin lain, sebaiknya di lokasi lain. Di **server kedua**:

    sudo vrap-server init --host cadangan.contoh.com
    sudo systemctl restart vrap-server
    sudo vrap-server accept-copies utama --out salinan.enroll

Pindahkan `salinan.enroll` ke **server utama** lewat jalur aman, lalu di sana:

    sudo vrap-server offsite-setup --server salinan.enroll
    shred -u salinan.enroll

- **Gunakan sandi admin dan kunci SSH yang berbeda** di kedua server. Peretas yang bisa masuk ke keduanya bisa menghapus semuanya.
- Peretas di server utama masih bisa memenuhi disk server kedua. Batasi dengan `init --max-size-gb`.
- Belum ada penghapusan otomatis salinan lama di server kedua, dan batas per klien tidak berlaku untuk akun salinan.

### Disk, USB, atau NAS

Pasang (mount) disknya, misalnya di `/mnt/cadangan`, dan pastikan terpasang lagi setelah reboot (`/etc/fstab`). Lalu:

    sudo chown vrap: /mnt/cadangan
    sudo vrap-server offsite-setup --folder /mnt/cadangan

Folder di bawah `/home` tidak bisa dipakai. Jika disk terlepas, penyalinan berhenti dengan pesan, bukan menulis ke disk
utama. Bila NAS punya fitur snapshot, aktifkan di sana supaya salinan yang terhapus masih bisa dikembalikan.

### Cloud S3

1. Di **akun cloud terpisah**, buat bucket baru dengan **Object Lock aktif**, di negara yang sama dengan data klien
   (di AWS: Jakarta `ap-southeast-3`, Singapura `ap-southeast-1`). Penyedianya harus mendukung mode *compliance*.
2. Buat pengguna khusus dengan izin berikut saja, tanpa izin hapus:
   `s3:PutObject`, `s3:PutObjectRetention`, `s3:GetObject`, `s3:GetObjectVersion`, `s3:ListBucketVersions`,
   `s3:GetBucketObjectLockConfiguration`.
3. Simpan kuncinya di file `s3.txt` (dua baris: `access_key=...` dan `secret_key=...`), lalu:

       sudo vrap-server offsite-setup --endpoint https://s3.ap-southeast-3.amazonaws.com \
         --region ap-southeast-3 --bucket NAMA_BUCKET --credentials s3.txt --retain-days 30
       shred -u s3.txt

- **Masa kunci tidak bisa dibatalkan**, termasuk oleh Anda. Biaya penyimpanan dan permintaan hapus data pribadi
  (UU PDP/PDPA) harus diperhitungkan sebelum memilih `--retain-days`. Kunci diperpanjang selama server hidup.
- Setelah server mati, waktu untuk memulihkan minimal setengah dari `--retain-days`.

Untuk S3 dan server kedua, `offsite-setup` membuktikan perlindungannya: ia mengirim file uji dan memastikan file itu
tidak bisa dihapus. Penyimpanan yang gagal ujian ini ditolak.

### Membangun ulang server yang hilang

Pasang `vrap-server` di mesin baru, arahkan nama domain lama ke sana, lalu:

    sudo vrap-server offsite-restore --kit vrap-kit.json      # tambah --from folder untuk memakai disk lokal
    sudo systemctl restart vrap-server
    sudo systemctl start vrap-verify

Agent tersambung kembali tanpa didaftarkan ulang. Bila server lama dibobol, ganti kunci penyimpanan kedua dan daftarkan ulang klien.

## Batas penyimpanan dan lama simpan

Tiap klien punya batas 20 GB, diubah dengan `add-client --max-gb` atau `limit`. Klien yang melewatinya ditolak (paling
lambat satu menit kemudian) dan Anda diberi tahu, sehingga satu mesin yang dibajak tidak bisa menghentikan backup klien lain.
Selama ditolak, klien itu juga tidak bisa memulihkan; naikkan dulu batasnya.

    sudo vrap-server limit toko-a                              # lihat
    sudo vrap-server limit toko-a --max-gb 50 --keep 2,30,365  # ubah
    sudo vrap-server prune --dry-run                           # apa yang akan dibuang

Tiap hari sekitar 04.40 backup lama dibuang: semua disimpan 2 hari, lalu satu per hari sampai 30 hari, lalu satu per bulan
sampai 365 hari. Yang mewakili satu hari atau bulan selalu yang lulus uji. **Bila backup terbaru tidak lulus uji, tidak ada yang
dibuang.** Penghapusan hanya bisa dilakukan server; agent tetap tidak bisa. Salinan di disk ikut dirapikan, sedangkan salinan di
S3 dan server kedua tidak: di S3, pasang aturan lifecycle yang menghapus objek setelah masa kuncinya habis.

## Server kecil (laptop atau mini PC)

- Setelah listrik padam jamnya sering salah. Layanan menunggu jam tersinkron sebelum menerima backup.
- Uji pulih dan pembuangan berjalan dengan prioritas terendah. Untuk membatasinya lagi, misalnya ke satu inti:
  `sudo systemctl set-property vrap-verify.service CPUQuota=100% MemoryMax=2G`
- Pakai `--every-hours 6` dan jangan pasang lab SQL Server bila RAM di bawah 8 GB.

## Dashboard web

    sudo vrap-server user-add anda@contoh.com --name "Nama Anda" --role owner

Buka dashboard, pilih "Siapkan akun Anda", lalu masukkan kode penyiapan dari perintah itu. Anda membuat sandi sendiri dan
menghubungkan aplikasi autentikator di ponsel. Orang lain ditambahkan Pemilik dari halaman "Pengguna dan peran".

Dashboard hanya bisa dibuka dari server itu sendiri (`127.0.0.1:8470`). Dari laptop Anda, pakai terowongan SSH
lalu buka http://127.0.0.1:8470:

    ssh -L 8470:127.0.0.1:8470 pengguna@backup.contoh.com

Untuk akses lewat domain, pasang reverse proxy HTTPS (misalnya Caddy atau nginx) di server yang sama yang
meneruskan ke `127.0.0.1:8470` dan mengirim `X-Forwarded-Proto: https`. Jangan pernah membukanya lewat HTTP biasa.

- Bawaannya bahasa Inggris. Tautan di bawah menu mengganti ke bahasa Indonesia untuk browser itu saja.
- Klien, notifikasi, laporan, dan akun diatur di sini. Backup tidak bisa dibuka atau dihapus dari sini. Data klien diterbitkan tiap menit, dan halaman yang terbuka
  memperbarui dirinya sendiri tanpa dimuat ulang.
- Ringkasan menampilkan berapa klien yang bisa dipulihkan dari backup terbaru, apa yang perlu ditindak, satu tanda per klien per hari
  selama 30 hari, waktu pulih dibanding target, dan kapan disk server penuh. Bulat hitam: semua lulus. Kotak merah: curiga atau gagal.
  Cincin: tidak ada uji hari itu.
- Halaman tiap klien menampilkan jumlah file yang berubah per backup, jadi lonjakan mendadak terlihat walau belum cukup besar untuk
  ditandai curiga. Angka ini hanya ada untuk backup yang diuji oleh versi 0.14 atau lebih baru.
- Grafik "Aktivitas server sekarang" (data masuk, prosesor, memori) diperbarui tiap 2 detik dan menyimpan 5 menit terakhir.
  Angkanya untuk seluruh server, bukan per klien. "Data masuk" menghitung semua lalu lintas jaringan, tidak hanya backup.
- Perkiraan kapan disk penuh muncul setelah 4 hari, dihitung dari laju pemakaian 30 hari terakhir. Ukuran klien dihitung tiap jam.
- Halaman web berjalan sebagai pengguna `vrap-web`, yang tidak bisa membaca kunci, backup, akun, maupun ringkasan status. Ia bertanya ke
  layanan terpisah, `vrap-manager`, yang memeriksa hak akses dan tidak punya akses jaringan.
- Tiap halaman diperiksa terhadap WCAG 2.2 AA dengan axe-core dan keyboard, terang dan gelap, sampai lebar 320 piksel. Ini pemeriksaan
  kami sendiri, bukan sertifikasi pihak luar.

### Pengaturan di dashboard

- **Tambah klien:** membuat kunci, akun, dan tempat simpan. File pendaftarannya hanya bisa diunduh sekali, dalam 15 menit. Bila terlewat,
  buat pendaftaran baru dari pengaturan klien. Sesudah itu buat ulang recovery kit.
- **Notifikasi:** Telegram dan email. Tidak ada yang disimpan sebelum pesan tes terkirim. Saat tujuan diganti, tujuan lama diberi tahu. Token
  dan sandi yang tersimpan tidak pernah ditampilkan lagi. Layanan pemeriksa hak akses tidak punya akses jaringan; pesan tes dikirim
  layanan terpisah yang hanya berjalan sekali, `vrap-notify-try`.
- **Peringatan per orang:** nyalakan "Kirim peringatan lewat email" di halaman "Pengguna dan peran". Tiap orang hanya dikabari tentang kliennya.
- **Laporan:** unduh laporan bukti, dan atur nama perusahaan, kontak, serta zona waktu.

### Orang dan hak akses

| | Pemilik | Teknisi | Auditor | Pengguna klien |
|---|---|---|---|---|
| Status dan laporan | semua klien | yang ditugaskan | yang ditugaskan | perusahaannya |
| Catatan audit | semua | klien yang ditugaskan | klien yang ditugaskan | tidak |
| Mengubah batas dan lama simpan | semua | klien yang ditugaskan | tidak | tidak |
| Kondisi server, menambah klien, notifikasi, identitas laporan | ya | tidak | tidak | tidak |
| Mengatur orang | ya | tidak | tidak | tidak |
| Membuka file di backup, menghapus backup | tidak seorang pun | tidak seorang pun | tidak seorang pun | tidak seorang pun |

- Pemilik selalu tepat satu orang. Klien yang tidak ditugaskan kepada seseorang disembunyikan, termasuk namanya.
- Semua orang butuh sandi minimal 12 karakter dan kode 6 angka. Lima percobaan salah mengunci akun selama 15 menit.
- Tiap orang mendapat 8 kode pemulihan. Satu kode menggantikan ponsel, satu kali. Sesi berakhir setelah 12 jam.
- Sandi lupa atau ponsel hilang: Pemilik memakai "Atur ulang akun". Untuk Pemilik: `sudo vrap-server user-reset anda@contoh.com`.
- Catatan audit memuat tiap masuk, percobaan yang ditolak, perubahan dari dashboard dan terminal, serta backup yang mencurigakan atau gagal.
  `sudo vrap-server audit --verify` menemukan baris yang diubah atau dihapus di tengah. Yang tidak bisa dideteksi: penghapusan baris
  terbaru, atau penulisan ulang seluruhnya oleh orang yang punya akses root ke server.
- Perubahan yang mengurangi perlindungan (masa simpan lebih pendek, mematikan notifikasi) butuh alasan dan kode 6 angka, mengirim
  peringatan, dan baru berlaku setelah 24 jam. Sebelum itu bisa dibatalkan dari ringkasan. Perintah langsung di server tetap berlaku seketika.
- Akun tidak ikut recovery kit. Setelah membangun ulang server, jalankan `user-add` lagi.
- Memperbarui dari 0.12 atau lebih lama: sandi dashboard yang tunggal tidak berlaku lagi. Jalankan `user-add` sekali.

Demo dengan data contoh, tanpa memasang apa pun di server: `./demo.sh`, atau `vrap-server dashboard --demo`. Untuk demo yang
langsung berbahasa Indonesia: `./demo.sh --lang id`.

## Laporan bukti untuk klien

    sudo vrap-server branding --name "Nama Perusahaan" --contact "support@example.com" --timezone Asia/Singapore
    sudo vrap-server branding --client toko-a --client-name "PT Toko A"
    sudo vrap-server report toko-a --out laporan.html

Laporan dibuka dengan satu kalimat yang dipahami klien (sampai kapan datanya bisa dipulihkan), lalu bukti dan riwayat ujinya.
Bentuknya satu file tanpa skrip. Untuk PDF, buka di browser lalu cetak ke PDF. Tanpa `--timezone`, waktunya UTC. Pengaturan ini tidak
masuk recovery kit.

## Notifikasi email dan Telegram

Tulis pengaturan di sebuah file, misalnya `notif.txt` (isi salah satu atau keduanya):

    smtp_host=smtp.contoh.com
    smtp_port=587
    smtp_user=vrap@contoh.com
    smtp_password=SANDI_APLIKASI
    mail_from=vrap@contoh.com
    mail_to=anda@contoh.com, rekan@contoh.com
    telegram_token=TOKEN_DARI_BOTFATHER
    telegram_chat=ID_CHAT
    language=id

Tanpa baris `language=id`, pesannya berbahasa Inggris. Lalu pasang. Perintah ini mengirim pesan tes dan hanya menyimpan pengaturan bila semuanya terkirim:

    chmod 600 notif.txt
    sudo vrap-server notify-setup --config notif.txt
    rm notif.txt

- **Telegram:** buat bot lewat @BotFather, kirim pesan apa saja ke bot itu, lalu jalankan `notify-setup` tanpa baris
  `telegram_chat`. Perintahnya menampilkan ID chat yang harus diisi.
- **Email:** selalu terenkripsi (port 465, atau STARTTLS di port lain). Gmail dan Outlook memerlukan sandi aplikasi.
- Masalah diperiksa tiap 5 menit. Tanda ransomware baru diketahui setelah backup diuji pulih (paling lama sekitar
  satu jam setelah backup), bukan saat serangan terjadi.
- Tiap masalah dikirim sekali, diingatkan sekali sehari, lalu dikabari saat selesai.
- **Jika lebih dari seminggu tidak ada pesan sama sekali, periksa server.** VRAP mengirim kabar mingguan saat semuanya
  sehat; server yang mati total tidak bisa memberi tahu Anda.
- Pesan memuat nama klien dan kondisinya, tanpa nama file atau isi data. Telegram dan penyedia email bisa membacanya.
- Buat ulang recovery kit setelah mengubah pengaturan ini.

## Pemakaian sehari-hari

| Perintah | Fungsi |
|---|---|
| `sudo vrap-server doctor` | Periksa kesiapan mesin server |
| `sudo vrap-server status` | Status semua klien |
| `sudo systemctl start vrap-verify` | Uji pulih sekarang (otomatis tiap jam) |
| `sudo vrap-server report toko-a --out laporan.html` | Ekspor laporan bukti (tambahkan `--lang id` untuk bahasa Indonesia) |
| `sudo vrap-server renew-client toko-a --out FILE` | Pendaftaran baru untuk mesin pengganti atau sandi agent yang bocor |
| `sudo vrap-server users`, `user-add`, `user-reset`, `user-remove` | Orang yang bisa masuk ke dashboard |
| `sudo vrap-server audit [--verify]` | Menampilkan catatan audit, atau memeriksa apakah ada yang diubah |
| `sudo vrap-agent restore` | Daftar backup, dan pemulihan bila diberi ID |
| `sudo vrap-agent status` | Hasil backup terakhir |

Pemeriksaan bisnis (kueri SQL dan hasil yang diharapkan) ditambahkan di bagian `checks` pada
`/var/lib/vrap/clients/NAMA.json`:

    {"name": "tidak ada order yatim", "expect": 0, "sql": "SELECT count(*) FROM ..."}

## Batas yang diketahui

- Deteksi ransomware memeriksa file, bukan isi database. File besar hanya diintip di beberapa titik, jadi enkripsi yang
  sangat jarang bisa lolos, begitu juga enkripsi yang menyentuh satu-dua file teks sekaligus setelah 64 KB pertama.
- Pemulihan klien selalu mengembalikan seluruh backup, belum bisa memilih satu file atau satu tabel.
- Uji dua mesin memakai VM di satu komputer, belum lewat internet.
- Perintah di terminal hanya berbahasa Inggris. Dashboard, laporan, dan notifikasi tersedia dalam Inggris dan Indonesia.
- Root di server bisa membaca kunci dan isi backup klien. Salinan kedua mencegah penghapusan, bukan pencurian.
- Salinan kedua diuji dengan S3 tiruan dan pustaka resmi AWS, belum dengan penyedia S3 sungguhan.
- Notifikasi diuji dengan server email dan Telegram tiruan, belum dengan penyedia sungguhan.
- Lab memakai sandbox yang berbagi kernel dengan host, bukan VM.

## Pengembangan

    ./build.sh       # membuat dist/*.deb
    ./run_tests.sh   # semua tes, sekitar 3 menit

`go/` berisi agent Windows dan penguji pulih SQL Server. `.tools/` berisi Go 1.26, SQL Server 2022 (lisensi Developer), Restic 0.16.4 (paket Ubuntu) dan rest-server 0.15.0 (rilis GitHub).

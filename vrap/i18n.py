"""Bahasa tampilan. Teks Indonesia di kode adalah kuncinya; tests/test_dashboard.py memastikan semuanya punya terjemahan."""
import re
from contextvars import ContextVar

LANGS = {"id": "Bahasa Indonesia", "en": "English"}
lang = ContextVar("lang", default="en")

EN = {
    # kondisi
    "Gagal pulih": "Recovery failed",
    "Backup terbaru tidak pulih dengan benar. Buka rincian untuk melihat pemeriksaan yang gagal.": "The latest backup did not recover correctly. Open the details to see which check failed.",
    "Curiga ransomware": "Ransomware suspected",
    "Ada tanda ransomware di backup terbaru. Periksa server klien, dan pulihkan hanya dari titik bersih.": "The latest backup shows signs of ransomware. Check the client server, and recover only from the clean point.",
    "Terlambat": "Overdue",
    "Backup berhenti datang. Periksa agent dan koneksi di server klien.": "Backups have stopped arriving. Check the agent and the connection on the client server.",
    "Belum ada backup": "No backup yet",
    "Agent belum pernah mengirim backup. Selesaikan pemasangan di server klien.": "The agent has never sent a backup. Finish the installation on the client server.",
    "Menunggu uji": "Awaiting test",
    "Backup terbaru sudah diterima dan menunggu uji pulih berikutnya.": "The latest backup has arrived and is waiting for the next recovery test.",
    "Lulus uji pulih": "Passed recovery test",
    "Terlindungi": "Protected",
    "Tidak terkunci": "Not locked",
    "Tertinggal": "Behind",
    "Lokal": "Local", "Server kedua": "Second server", "Cloud": "Cloud",
    "<b>{name} mencapai batas {n} GB.</b> Backup baru ditolak. Periksa pertumbuhannya, lalu naikkan dengan <code>vrap-server limit</code>.":
        "<b>{name} reached its {n} GB limit.</b> New backups are refused. Check the growth, then raise it with <code>vrap-server limit</code>.",
    "Tidak ada": "None",
    # umum
    "belum pernah": "never",
    "baru saja": "just now",
    "{n} menit lalu": "{n} min ago",
    "{n} jam lalu": "{n} hr ago",
    "{n} hari lalu": "{n} days ago",
    "{n} detik": "{n} s",
    "belum ada uji": "no tests yet",
    "Keluar": "Sign out",
    "DATA CONTOH: semua klien dan angka di halaman ini fiktif": "SAMPLE DATA: every client and number on this page is fictional",
    "DATA CONTOH. ": "SAMPLE DATA. ",
    "Masuk": "Sign in",
    "Masuk ke VRAP": "Sign in to VRAP",
    "Sandi dashboard": "Dashboard password",
    "Sandi salah. Buat sandi baru dengan: sudo vrap-server dashboard-password": "Wrong password. Create a new one with: sudo vrap-server dashboard-password",
    "Belum siap": "Not ready",
    "<h1>Data belum tersedia</h1><p>Ringkasan belum diterbitkan. Tunggu satu menit, lalu periksa layanan <code>vrap-publish</code> di server.</p>":
        "<h1>No data yet</h1><p>The summary has not been published. Wait a minute, then check the <code>vrap-publish</code> service on the server.</p>",
    "Tidak ditemukan": "Not found",
    "<h1>Halaman tidak ditemukan</h1><p><a href='/'>Kembali ke semua klien</a></p>": "<h1>Page not found</h1><p><a href='/'>Back to all clients</a></p>",
    "<b>Data dashboard berhenti diperbarui {ago}.</b> Status di bawah mungkin sudah tidak benar. Periksa layanan <code>vrap-publish</code> di server.":
        "<b>This dashboard last received data {ago}.</b> The status below may be out of date. Check the <code>vrap-publish</code> service on the server.",
    # ringkasan
    "Ringkasan": "Overview",
    "Belum ada klien terdaftar": "No clients registered yet",
    "Semua {n} klien terbukti bisa dipulihkan": "{n} of {n} clients proven recoverable",
    "{ok} dari {n} klien terbukti bisa dipulihkan dari backup terbaru": "{ok} of {n} clients proven recoverable from their latest backup",
    "Diperbarui {ago}": "Updated {ago}",
    "Daftarkan klien pertama di server: <code>sudo vrap-server add-client NAMA --tables TABEL --out FILE</code>": "Register the first client on the server: <code>sudo vrap-server add-client NAME --tables TABLE --out FILE</code>",
    "<b>Salinan kedua belum disiapkan.</b> Siapa pun yang menguasai server ini bisa menghapus semua backup. Siapkan dengan <code>vrap-server offsite-setup</code>.":
        "<b>No second copy is set up.</b> Anyone who takes over this server can delete every backup. Set one up with <code>vrap-server offsite-setup</code>.",
    "<b>Salinan kedua tidak terkunci.</b> Aman dari disk rusak, tetapi peretas yang menguasai server ini bisa menghapusnya.":
        "<b>The second copy is not locked.</b> It protects against disk failure, but an attacker who takes over this server can delete it.",
    "<b>Salinan kedua tertinggal:</b> {names}. Periksa layanan <code>vrap-offsite</code>.": "<b>The second copy is behind:</b> {names}. Check the <code>vrap-offsite</code> service.",
    "<b>Recovery kit belum dibuat atau sudah usang.</b> Buat ulang dengan <code>vrap-server recovery-kit</code> dan simpan di luar server.":
        "<b>The recovery kit is missing or out of date.</b> Create it again with <code>vrap-server recovery-kit</code> and keep it off this server.",
    "<b>Notifikasi gagal terkirim.</b> Peringatan tidak sampai ke Anda. Periksa layanan <code>vrap-notify</code>.": "<b>Notifications are failing.</b> Alerts are not reaching you. Check the <code>vrap-notify</code> service.",
    "<b>Notifikasi belum disiapkan.</b> Peringatan hanya terlihat di halaman ini. Siapkan dengan <code>vrap-server notify-setup</code>.":
        "<b>Notifications are not set up.</b> Alerts appear only on this page. Set them up with <code>vrap-server notify-setup</code>.",
    "<b>Ruang server tersisa {pct}</b> ({gb} GB). Backup berhenti jika disk penuh.": "<b>{pct} of server storage left</b> ({gb} GB). Backups stop when the disk is full.",
    "Klien": "Clients",
    "<th>Klien<th>Kondisi<th>Riwayat uji, terbaru di kanan<th>Backup terakhir<th>Waktu pulih<th>Titik pulih bersih<th>Ukuran<th>Salinan kedua":
        "<th>Client<th>Status<th>Test history, latest on the right<th>Last backup<th>Recovery time<th>Clean recovery point<th>Size<th>Second copy",
    "tidak ada": "none",
    "Live": "Live",
    "Terputus": "Disconnected",
    "{n} menit": "{n} min",
    "Titik bersih terakhir: {id}, {ago}.": "Last clean point: {id}, {ago}.",
    "Perlu ditindak": "Needs action",
    "{n} hal": "{n} items",
    "Tidak ada yang perlu ditindak sekarang.": "Nothing needs action right now.",
    "Backup masuk 24 jam terakhir": "Backups in the last 24 hours",
    "{n} dari {total}": "{n} of {total}",
    "klien mengirim backup": "clients sent a backup",
    "Uji pulih 30 hari": "Recovery tests, 30 days",
    "{ok} dari {n} uji lulus": "{ok} of {n} tests passed",
    "Titik bersih paling lama": "Oldest clean point",
    "{name}, batas kehilangan data": "{name}, worst-case data loss",
    "Pemulihan paling dekat target": "Recovery closest to its target",
    "{name}, {pct} dari target": "{name}, {pct} of target",
    "{pct} dari target": "{pct} of target",
    "Hasil uji pulih per hari": "Recovery test results per day",
    "30 hari terakhir": "Last 30 days",
    "Uji pulih terbaru": "Latest recovery tests",
    "Penyimpanan server": "Server storage",
    "terpakai {pct}": "{pct} used",
    "{size} tersisa": "{size} free",
    "Perkiraan kapan disk penuh muncul setelah data terkumpul 4 hari.": "A forecast of when the disk fills up appears after 4 days of data.",
    "Penuh dalam sekitar {n} hari, bertambah {size} per hari.": "Full in about {n} days, growing {size} per day.",
    "Pemakaian stabil, belum terlihat akan penuh dalam 2 tahun.": "Usage is stable. No sign of filling up within 2 years.",
    "Ruang terpakai 30 hari terakhir": "Space used over the last 30 days",
    "Aktivitas server sekarang": "Server activity now",
    "5 menit terakhir, diperbarui tiap 2 detik": "Last 5 minutes, updated every 2 seconds",
    "Data masuk": "Incoming data",
    "Prosesor": "Processor",
    "Memori": "Memory",
    "-5 menit": "-5 min",
    "sekarang": "now",
    # rincian
    "{ago}, ID {id}, pulih dalam {n} saat diuji": "{ago}, ID {id}, recovered in {n} when tested",
    "Pulihkan di server klien:": "Recover on the client server:",
    "backup berikutnya paling lambat {n} jam lagi": "next backup due within {n} hr",
    "target {n}": "target {n}",
    "{n} sejak uji sebelumnya": "{n} since the previous test",
    "Jumlah baris tiap tabel": "Rows per table",
    "Waktu pulih tiap uji dalam detik": "Recovery time of each test in seconds",
    "Target {n} detik": "Target {n} s",
    "Semua klien": "All clients",
    " Hasil uji terakhirnya juga bermasalah: {label}.": " Its last test also found a problem: {label}.",
    "Titik pulih bersih yang disarankan": "Recommended clean recovery point",
    "Belum ada backup yang lulus uji.": "No backup has passed the test yet.",
    "Backup terakhir": "Last backup",
    "batas {n} jam": "limit {n} hr",
    "Waktu pulih terakhir": "Last recovery time",
    "Backup tersimpan": "Backups stored",
    "Salinan kedua": "Second copy",
    "Waktu pulih tiap uji (detik)": "Recovery time per test (seconds)",
    "Riwayat uji pulih": "Recovery test history",
    "Unduh laporan bukti": "Download evidence report",
    "<th>Backup diterima<th>Hasil<th>Waktu pulih<th>Pemeriksaan<th>Temuan": "<th>Backup received<th>Result<th>Recovery time<th>Checks<th>Findings",
    "{ok} dari {n} lolos": "{ok} of {n} passed",
    "Menampilkan paling banyak 90 uji terakhir. Lulus berarti data pulih dan tidak ada sinyal yang dikenal, bukan jaminan bebas malware.":
        "Shows up to the last 90 tests. A pass means the data was recovered and no known warning signs were found. It does not guarantee the data is free of malware.",
    # notifikasi
    "Titik pulih bersih: {id} ({time}).": "Clean recovery point: {id} ({time}).",
    "Belum ada titik pulih bersih.": "There is no clean recovery point yet.",
    ": backup terakhir menunjukkan tanda ransomware. Periksa server klien sekarang. ": ": the latest backup shows signs of ransomware. Check the client server now. ",
    ": backup terbaru tidak lagi mencurigakan.": ": the latest backup is no longer suspicious.",
    ": backup terakhir GAGAL dipulihkan saat diuji. ": ": the latest backup FAILED its recovery test. ",
    ": backup terbaru tidak lagi gagal diuji.": ": the latest backup no longer fails its test.",
    ": backup berhenti datang. Terakhir {time}. ": ": backups have stopped arriving. Last one {time}. ",
    ": backup datang lagi.": ": backups are arriving again.",
    ": sudah terdaftar tetapi belum pernah mengirim backup.": ": registered, but it has never sent a backup.",
    ": backup pertama sudah diterima.": ": the first backup has arrived.",
    ": backup terbaru belum juga diuji pulih. Periksa: vrap-server doctor": ": the latest backup still has not been tested. Check: vrap-server doctor",
    ": backup terbaru sudah diuji.": ": the latest backup has been tested.",
    ": batas penyimpanan {gb} GB tercapai, backup baru ditolak. Periksa apakah pertumbuhannya wajar, lalu naikkan dengan: vrap-server limit {name} --max-gb ANGKA":
        ": the {gb} GB storage limit is reached and new backups are refused. Check that the growth is expected, then raise it with: vrap-server limit {name} --max-gb NUMBER",
    ": penyimpanan kembali di bawah batas.": ": storage is back under the limit.",
    ": penyimpanan sudah lebih dari 80% dari batas {gb} GB.": ": storage has passed 80% of the {gb} GB limit.",
    ": penyimpanan kembali di bawah 80%.": ": storage is back under 80%.",
    ": salinan kedua tertinggal lebih dari 3 jam.": ": the second copy is more than 3 hours behind.",
    ": salinan kedua sudah lengkap.": ": the second copy is complete.",
    "Ruang server tersisa {pct}. Backup berhenti jika disk penuh.": "{pct} of server storage left. Backups stop when the disk is full.",
    "Ruang server sudah cukup lagi.": "The server has enough storage again.",
    "Recovery kit belum dibuat atau sudah usang.": "The recovery kit is missing or out of date.",
    "Recovery kit sudah diperbarui.": "The recovery kit is up to date.",
    "[VRAP] Tes notifikasi dari {host}": "[VRAP] Test notification from {host}",
    "Jika pesan ini sampai, notifikasi VRAP sudah bekerja.": "If you received this message, VRAP notifications are working.",
    "MASALAH BARU": "NEW PROBLEMS", "BELUM SELESAI": "STILL OPEN", "SUDAH SELESAI": "RESOLVED",
    "PENTING: ": "URGENT: ",
    "{n} masalah di {host}": "problems on {host}: {n}",
    "Sebagian masalah selesai di {host}": "Some problems resolved on {host}",
    "Semua masalah selesai di {host}": "All problems resolved on {host}",
    "[VRAP] Kabar mingguan dari {host}": "[VRAP] Weekly update from {host}",
    "VRAP masih bekerja. {n} klien terdaftar, tidak ada masalah.": "VRAP is still working. Registered clients: {n}. No problems.",
    "Rincian ada di dashboard VRAP.": "See the VRAP dashboard for details.",
    # laporan
    "laporan": "report",
    "Bukti pemulihan": "Recovery evidence",
    "Titik pulih yang disarankan:": "Recommended recovery point:",
    "LULUS": "PASSED",
    "CURIGA": "SUSPECT",
    "GAGAL": "FAILED",
    "Laporan bukti pemulihan backup": "Backup recovery evidence report",
    "Data {client} bisa dipulihkan ke {time}": "{client} data can be restored to {time}",
    "Belum ada backup {client} yang terbukti bisa dipulihkan": "No {client} backup has been proven recoverable yet",
    "Backup terbaru yang diuji berhasil dipulihkan penuh, dan tidak ada tanda ransomware yang ditemukan.": "The latest tested backup was fully restored, and no signs of ransomware were found.",
    "Ada tanda ransomware di backup terbaru yang diuji. Jangan pakai backup itu.": "The latest tested backup shows signs of ransomware. Do not use that backup.",
    "Backup terbaru yang diuji tidak bisa dipulihkan dengan benar.": "The latest tested backup could not be restored correctly.",
    "Titik pulih di bawah ini lebih lama, dan sudah lulus uji.": "The recovery point below is older and has passed its test.",
    "Yang ditemukan di backup {time}:": "Found in the backup of {time}:",
    "Perhatian: backup terbaru yang diuji sudah berumur {n} hari.": "Note: the latest tested backup is {n} days old.",
    "Waktu pulih saat diuji": "Recovery time when tested",
    "Uji pulih 30 hari terakhir": "Recovery tests, last 30 days",
    "{n} dari {total} lulus": "{n} of {total} passed",
    "setiap backup diuji otomatis": "every backup is tested automatically",
    "File": "Files", "Database": "Database",
    "{n} file dipulihkan, semuanya sama persis dengan catatan saat backup dibuat": "{n} files restored, all identical to the record made at backup time",
    "Semua file sama persis dengan catatan saat backup dibuat": "All files identical to the record made at backup time",
    "Dipulihkan dan dinyalakan di ruang uji terisolasi; {n} baris di {tables} tabel wajib cocok": "Restored and started in an isolated test environment; {n} rows match across {tables} required tables",
    "Dipulihkan dan dinyalakan di ruang uji terisolasi": "Restored and started in an isolated test environment",
    "Tanda ransomware": "Signs of ransomware",
    "Tidak ada yang ditemukan: file umpan utuh, tidak ada enkripsi atau perubahan massal": "None found: decoy file intact, no mass encryption or mass changes",
    "Waktu pulih": "Recovery time",
    "{n}, di bawah target {target}": "{n}, within the {target} target",
    "Yang sudah dibuktikan": "What was proven",
    "backup {backup}, diuji {tested}": "backed up {backup}, tested {tested}",
    "Bagian": "Area", "Bukti": "Evidence", "Hasil": "Result",
    "Isi database setelah dipulihkan": "Database contents after restore",
    "Tabel atau pemeriksaan": "Table or check", "Seharusnya": "Expected", "Setelah dipulihkan": "After restore",
    "Backup": "Backup", "Catatan": "Notes",
    "Tidak ada temuan": "Nothing found",
    "Lihat temuan di bagian atas": "See the findings at the top",
    "Backup terbaru yang diuji:": "Latest tested backup:",
    "{n} uji lain yang lebih lama tidak ditampilkan.": "Older tests not listed: {n}.",
    "Kontak: {contact}.": "Contact: {contact}.",
    "Disusun oleh {maker} pada {time}.": "Prepared by {maker} on {time}.",
    "Waktu pulih diukur di server backup. Memulihkan ke mesin Anda bisa lebih lama, tergantung jaringan dan mesinnya.":
        "Recovery time is measured on the backup server. Restoring to your own machine can take longer, depending on the network and the machine.",
    "Dibuat dengan VRAP, Verified Recovery Automation Platform.": "Made with VRAP, Verified Recovery Automation Platform.",
    "LULUS berarti data pulih dan tidak ada sinyal yang dikenal, bukan jaminan bebas malware.":
        "PASSED means the data was recovered and no known warning signs were found. It does not guarantee the data is free of malware.",
}

# Pesan hasil uji tersimpan dalam bahasa Indonesia. Bagian yang berasal dari data klien ({0}, {1}) tidak diterjemahkan.
MESSAGES = [(re.compile(p, re.S), en) for p, en in (
    (r"jumlah baris (.*)", "row count {0}"),
    (r"(\d+) sampai (\d+)", "{0} to {1}"),
    (r"file umpan hilang: (.*)", "decoy file missing: {0}"),
    (r"file umpan berubah: (.*)", "decoy file changed: {0}"),
    (r"([\d.]+) file tampak terenkripsi, contoh: (.*)", "{0} files look encrypted, for example: {1}"),
    (r"(\d+) file mendadak berisi data acak, contoh: (.*)", "{0} files suddenly contain random data, for example: {1}"),
    (r"(\d+) file berganti ekstensi, contoh: (.*)", "{0} files changed extension, for example: {1}"),
    (r"(\d+/\d+) file berubah atau hilang sejak titik bersih terakhir", "{0} files changed or missing since the last clean point"),
    (r"manifest tidak valid: (.*)", "invalid manifest: {0}"),
    (r"(\d+) file tidak cocok dengan manifest, contoh: (.*)", "{0} files do not match the manifest, for example: {1}"),
    (r"tabel wajib tidak ada di manifest: (.*)", "required table missing from the manifest: {0}"),
    (r"RTO terlampaui: ([\d.]+) > ([\d.]+) detik", "recovery time target missed: {0} > {1} s"),
    (r"melewati batas (\d+) detik", "exceeded the {0} s limit"),
    (r"restore repo gagal: (.*)", "restoring the backup failed: {0}"),
    (r"PostgreSQL klien lebih baru dari lab \(versi (.*)\); pasang versi yang sama atau lebih baru di server VRAP",
     "the client's PostgreSQL is newer than the lab's (version {0}); install the same or a newer version on the VRAP server"),
    (r"SQL Server tidak terpasang di (.*)", "SQL Server is not installed at {0}"),
    (r"SQL Server belum disiapkan; jalankan (.*)", "SQL Server is not set up; run {0}"),
    (r"sandbox gagal: (.*)", "sandbox failed: {0}"),
)]
FAILED = re.compile(r"pemeriksaan gagal: (.*) \(harap (.*), dapat (.*)\)", re.S)


STATES = {"LULUS": "PASSED", "CURIGA": "SUSPECT", "GAGAL": "FAILED", "TERLAMBAT": "OVERDUE", "BELUM DIUJI": "UNTESTED", "BELUM ADA BACKUP": "NO BACKUP YET",
          "TERTINGGAL": "BEHIND", "TANPA KUNCI": "UNLOCKED", "TIDAK ADA": "NONE", "OK": "OK"}


def state(code):
    """Kode kondisi di data internal menjadi kata yang dilihat operator di terminal (selalu Inggris)."""
    return STATES[code]


def _(text, **kw):
    if lang.get() == "en":
        text = EN.get(text, text)
    return text.format(**kw) if kw else text


def message(text):
    """Terjemahkan pesan hasil uji; pesan yang tidak dikenal (misalnya nama pemeriksaan buatan sendiri) dibiarkan."""
    text = str(text)
    if lang.get() != "en":
        return text
    if m := FAILED.fullmatch(text):
        return f"check failed: {message(m[1])} (expected {message(m[2])}, got {m[3]})"
    for pattern, en in MESSAGES:
        if m := pattern.fullmatch(text):
            return en.format(*m.groups())
    return text

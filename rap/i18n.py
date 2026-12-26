"""Bahasa tampilan. Teks Indonesia di kode adalah kuncinya; tests/test_dashboard.py memastikan semuanya punya terjemahan."""
import re
from contextvars import ContextVar

LANGS = {"id": "Bahasa Indonesia", "en": "English"}
lang = ContextVar("lang", default="id")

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
    "<b>{name} mencapai batas {n} GB.</b> Backup baru ditolak. Periksa pertumbuhannya, lalu naikkan dengan <code>rap-server limit</code>.":
        "<b>{name} reached its {n} GB limit.</b> New backups are refused. Check the growth, then raise it with <code>rap-server limit</code>.",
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
    "Masuk ke RAP": "Sign in to RAP",
    "Sandi dashboard": "Dashboard password",
    "Sandi salah. Buat sandi baru dengan: sudo rap-server dashboard-password": "Wrong password. Create a new one with: sudo rap-server dashboard-password",
    "Belum siap": "Not ready",
    "<h1>Data belum tersedia</h1><p>Ringkasan belum diterbitkan. Tunggu satu menit, lalu periksa layanan <code>rap-publish</code> di server.</p>":
        "<h1>No data yet</h1><p>The summary has not been published. Wait a minute, then check the <code>rap-publish</code> service on the server.</p>",
    "Tidak ditemukan": "Not found",
    "<h1>Halaman tidak ditemukan</h1><p><a href='/'>Kembali ke semua klien</a></p>": "<h1>Page not found</h1><p><a href='/'>Back to all clients</a></p>",
    "<b>Data dashboard berhenti diperbarui {ago}.</b> Status di bawah mungkin sudah tidak benar. Periksa layanan <code>rap-publish</code> di server.":
        "<b>This dashboard last received data {ago}.</b> The status below may be out of date. Check the <code>rap-publish</code> service on the server.",
    # ringkasan
    "Ringkasan": "Overview",
    "Belum ada klien terdaftar": "No clients registered yet",
    "Semua {n} klien terbukti bisa dipulihkan": "{n} of {n} clients proven recoverable",
    "{ok} dari {n} klien terbukti bisa dipulihkan dari backup terbaru": "{ok} of {n} clients proven recoverable from their latest backup",
    "Diperbarui {ago}": "Updated {ago}",
    "Daftarkan klien pertama di server: <code>sudo rap-server add-client NAMA --tables TABEL --out FILE</code>": "Register the first client on the server: <code>sudo rap-server add-client NAME --tables TABLE --out FILE</code>",
    "<b>Salinan kedua belum disiapkan.</b> Siapa pun yang menguasai server ini bisa menghapus semua backup. Siapkan dengan <code>rap-server offsite-setup</code>.":
        "<b>No second copy is set up.</b> Anyone who takes over this server can delete every backup. Set one up with <code>rap-server offsite-setup</code>.",
    "<b>Salinan kedua tidak terkunci.</b> Aman dari disk rusak, tetapi peretas yang menguasai server ini bisa menghapusnya.":
        "<b>The second copy is not locked.</b> It protects against disk failure, but an attacker who takes over this server can delete it.",
    "<b>Salinan kedua tertinggal:</b> {names}. Periksa layanan <code>rap-offsite</code>.": "<b>The second copy is behind:</b> {names}. Check the <code>rap-offsite</code> service.",
    "<b>Recovery kit belum dibuat atau sudah usang.</b> Buat ulang dengan <code>rap-server recovery-kit</code> dan simpan di luar server.":
        "<b>The recovery kit is missing or out of date.</b> Create it again with <code>rap-server recovery-kit</code> and keep it off this server.",
    "<b>Notifikasi gagal terkirim.</b> Peringatan tidak sampai ke Anda. Periksa layanan <code>rap-notify</code>.": "<b>Notifications are failing.</b> Alerts are not reaching you. Check the <code>rap-notify</code> service.",
    "<b>Notifikasi belum disiapkan.</b> Peringatan hanya terlihat di halaman ini. Siapkan dengan <code>rap-server notify-setup</code>.":
        "<b>Notifications are not set up.</b> Alerts appear only on this page. Set them up with <code>rap-server notify-setup</code>.",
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
    # laporan
    "laporan": "report",
    "Bukti pemulihan": "Recovery evidence",
    "Titik pulih yang disarankan:": "Recommended recovery point:",
    "LULUS": "PASSED",
    "CURIGA": "SUSPECT",
    "GAGAL": "FAILED",
    "Klien {client}. Backup {backup}, diuji {tested}. Waktu pulih {rto} detik (target {target}).": "Client {client}. Backup {backup}, tested {tested}. Recovery time {rto} s (target {target}).",
    "<th>Pemeriksaan<th>Harapan<th>Hasil": "<th>Check<th>Expected<th>Result",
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
    (r"PostgreSQL klien lebih baru dari lab \(versi (.*)\); pasang versi yang sama atau lebih baru di server RAP",
     "the client's PostgreSQL is newer than the lab's (version {0}); install the same or a newer version on the RAP server"),
    (r"SQL Server tidak terpasang di (.*)", "SQL Server is not installed at {0}"),
)]
FAILED = re.compile(r"pemeriksaan gagal: (.*) \(harap (.*), dapat (.*)\)", re.S)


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

#!/bin/bash
# Tiap tes memakai PostgreSQL dan server sementara sendiri, jadi aman dijalankan paralel (maks 3).
cd "$(dirname "$0")" || exit 1
[ -w /dev/shm ] && export TMPDIR=/dev/shm   # data tes kecil dan sementara
one() {
  local s=$SECONDS o r
  o=$(python3 -W error::ResourceWarning -m unittest "$1" 2>&1); r=$?
  if [ $r = 0 ]; then echo "LULUS $((SECONDS - s))s $1"; else echo "GAGAL $1"; echo "$o"; fi
  return $r
}
# Tes SQL Server memakai banyak memori, jadi yang satu paling awal dan yang lain paling akhir.
tests=$(echo tests.test_mssql.MssqlTest.test_full_flow
        echo tests.test_install.InstallTest.test_packages_end_to_end tests.test_install.InstallTest.test_recovery_reports_tampered_backup
        grep -o 'def test_[a-z_]*' tests/test_repo.py | sed 's/def /tests.test_repo.RepoTest./'
        grep -o 'def test_[a-z_]*' tests/test_offsite.py | sed 's/def /tests.test_offsite.OffsiteTest./'
        grep -o 'def test_[a-z_]*' tests/test_dashboard.py | sed 's/def /tests.test_dashboard.DashboardTest./'
        echo tests.test_accounts
        echo tests.test_settings
        echo tests.test_folders
        echo tests.test_notify
        echo tests.test_detect
        echo tests.test_limits
        echo tests.test_report
        grep -o 'def test_[a-z_]*' tests/test_lab.py | sed 's/def /tests.test_lab.LabTest./'
        echo tests.test_mssql.MssqlLabTest.test_corrupt_bak_fails)
# --hemat FILE: satu per satu di 2 inti, hasil dicatat ke FILE. Tes yang sudah LULUS di FILE dilewati, jadi bisa dilanjutkan.
if [ "$1" = --hemat ]; then
  log=${2:?file catatan}; unset TMPDIR; touch "$log"
  panas() { cat /sys/class/thermal/thermal_zone*/temp 2>/dev/null | sort -n | tail -1; }
  bebas() { awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
  for t in $tests; do
    grep -q "^LULUS .* $t\$" "$log" && continue
    for _ in $(seq 60); do [ "$(panas)" -lt 78000 ] && break; sleep 2; done
    export -f one; setsid nice -n 15 taskset -c 0,1 bash -c 'one "$1"' _ "$t" > "$log.kini" 2>&1 & pid=$!
    buruk=0 puncak=0 sisa=99999
    while kill -0 $pid 2>/dev/null; do
      c=$(panas) m=$(bebas); [ "$c" -gt $puncak ] && puncak=$c; [ "$m" -lt $sisa ] && sisa=$m
      if [ "$c" -gt 92000 ] || [ "$m" -lt 700 ]; then buruk=$((buruk + 1)); else buruk=0; fi
      if [ $buruk -ge 4 ]; then
        kill -TERM -$pid; wait $pid; echo "BERHENTI $t: suhu $((c / 1000))C, memori tersedia $m MB" | tee -a "$log"; sync "$log"; exit 2
      fi
      sleep 1
    done
    wait $pid || fail=1
    cat "$log.kini" | tee -a "$log"; echo "  suhu puncak $((puncak / 1000))C, memori tersedia terendah $sisa MB" | tee -a "$log"; sync "$log"
  done
  rm -f "$log.kini"; exit ${fail:-0}
fi
fail=0 n=0
for t in $tests; do
  [ $n -ge 3 ] && { wait -n || fail=1; n=$((n - 1)); }
  one "$t" & n=$((n + 1))
done
while [ $n -gt 0 ]; do wait -n || fail=1; n=$((n - 1)); done
exit $fail

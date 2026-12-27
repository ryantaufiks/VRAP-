#!/bin/bash
# Membuat dist/vrap-{server,agent}_VERSI_amd64.deb
set -euo pipefail
cd "$(dirname "$0")"
V=$(cat VERSION); B=$(mktemp -d); trap 'rm -rf "$B"' EXIT; mkdir -p dist; rm -f dist/vrap-*.deb dist/vrap-agent-*.exe
./go/build.sh
build() { # nama, deskripsi, dependensi, modul, biner
  local n=vrap-$1 r=$B/$1 p rec=; p=$r/usr/lib/$n
  if [ "$1" = agent ]; then rec=$'Recommends: postgresql-client\n'; fi  # hanya untuk klien yang punya database
  install -d "$r/DEBIAN" "$r/usr/bin" "$p/vrap" "$p/bin" "$r/usr/lib/systemd/system" "$r/usr/share/doc/$n"
  for m in $4; do install -m 0644 "vrap/$m.py" "$p/vrap/"; done
  for b in $5; do install -m 0755 ".tools/bin/$b" "$p/bin/"; done
  install -m 0644 packaging/$1/*.service packaging/$1/*.timer "$r/usr/lib/systemd/system/"
  if [ "$1" = server ]; then install -m 0644 packaging/server/*.socket packaging/server/*.path "$r/usr/lib/systemd/system/"; fi
  if [ -f "packaging/$1/apparmor" ]; then install -m 0644 "packaging/$1/apparmor" "$p/"; fi
  install -m 0644 .tools/x-restic/usr/share/doc/restic/copyright "$r/usr/share/doc/$n/restic-copyright"
  if [ "$1" = server ]; then
    install -m 0644 vrap/dashboard.css vrap/dashboard.js vrap/doto.woff2 "$p/vrap/"
    install -m 0644 packaging/server/doto-LICENSE "$r/usr/share/doc/$n/doto-font-LICENSE"
    install -d "$p/mssql-stub"; install -m 0644 .tools/mssql-stub/*.so.0 "$p/mssql-stub/"
    install -m 0644 go/cmd/vrap-agent/embed/licenses.txt "$r/usr/share/doc/$n/vrap-mssql-licenses"
  fi
  if [ "$1" = server ]; then install -m 0644 .tools/x-rest/*/LICENSE "$r/usr/share/doc/$n/rest-server-LICENSE"; fi
  cat > "$r/usr/bin/$n" <<P
#!/usr/bin/python3 -I
import sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib" / "$n"))
from vrap.$1_cli import main
main()
P
  chmod 0755 "$r/usr/bin/$n"
  install -m 0755 packaging/$1/{postinst,prerm,postrm} "$r/DEBIAN/"
  printf 'Package: %s\nVersion: %s\nArchitecture: amd64\nMaintainer: VRAP <root@localhost>\nSection: admin\nPriority: optional\nDepends: %s\n%sInstalled-Size: %s\nDescription: %s\n' \
    "$n" "$V" "$3" "$rec" "$(du -sk "$r/usr" | cut -f1)" "$2" > "$r/DEBIAN/control"
  dpkg-deb --root-owner-group -Zxz -b "$r" "dist/${n}_${V}_amd64.deb" >/dev/null
}
build server "VRAP: append-only backup server with automated recovery tests" \
  "python3 (>= 3.12), libc6 (>= 2.34), passwd, postgresql, bubblewrap, openssl, ca-certificates" \
  "__init__ util i18n folders agent repo lab lab_inner report s3 stores offsite retention notify qr settings pages panels accounts manager dashboard server_cli" "restic rest-server vrap-mssql" &
S=$!
build agent "VRAP: client backup agent" "python3 (>= 3.10), libc6 (>= 2.34)" \
  "__init__ util i18n folders agent repo report recover agent_cli" "restic"
wait $S
ls -l dist

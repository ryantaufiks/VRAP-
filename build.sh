#!/bin/bash
# Membuat dist/rap-{server,agent}_VERSI_amd64.deb
set -euo pipefail
cd "$(dirname "$0")"
V=$(cat VERSION); B=$(mktemp -d); trap 'rm -rf "$B"' EXIT; mkdir -p dist; rm -f dist/rap-*.deb dist/rap-agent-*.exe
./go/build.sh
build() { # nama, deskripsi, dependensi, modul, biner
  local n=rap-$1 r=$B/$1 p; p=$r/usr/lib/$n
  install -d "$r/DEBIAN" "$r/usr/bin" "$p/rap" "$p/bin" "$r/usr/lib/systemd/system" "$r/usr/share/doc/$n"
  for m in $4; do install -m 0644 "rap/$m.py" "$p/rap/"; done
  for b in $5; do install -m 0755 ".tools/bin/$b" "$p/bin/"; done
  install -m 0644 packaging/$1/*.service packaging/$1/*.timer "$r/usr/lib/systemd/system/"
  if [ -f "packaging/$1/apparmor" ]; then install -m 0644 "packaging/$1/apparmor" "$p/"; fi
  install -m 0644 .tools/x-restic/usr/share/doc/restic/copyright "$r/usr/share/doc/$n/restic-copyright"
  if [ "$1" = server ]; then
    install -m 0644 rap/dashboard.css rap/dashboard.js "$p/rap/"
    install -d "$p/mssql-stub"; install -m 0644 .tools/mssql-stub/*.so.0 "$p/mssql-stub/"
    install -m 0644 go/cmd/rap-agent/embed/licenses.txt "$r/usr/share/doc/$n/rap-mssql-licenses"
  fi
  if [ "$1" = server ]; then install -m 0644 .tools/x-rest/*/LICENSE "$r/usr/share/doc/$n/rest-server-LICENSE"; fi
  cat > "$r/usr/bin/$n" <<P
#!/usr/bin/python3 -I
import sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib" / "$n"))
from rap.$1_cli import main
main()
P
  chmod 0755 "$r/usr/bin/$n"
  install -m 0755 packaging/$1/{postinst,prerm,postrm} "$r/DEBIAN/"
  printf 'Package: %s\nVersion: %s\nArchitecture: amd64\nMaintainer: RAP <root@localhost>\nSection: admin\nPriority: optional\nDepends: %s\nInstalled-Size: %s\nDescription: %s\n' \
    "$n" "$V" "$3" "$(du -sk "$r/usr" | cut -f1)" "$2" > "$r/DEBIAN/control"
  dpkg-deb --root-owner-group -Zxz -b "$r" "dist/${n}_${V}_amd64.deb" >/dev/null
}
build server "RAP: server backup append-only dan uji pemulihan" \
  "python3 (>= 3.10), libc6 (>= 2.34), passwd, postgresql, bubblewrap, openssl, ca-certificates" \
  "__init__ util i18n agent repo lab lab_inner report s3 stores offsite retention notify dashboard server_cli" "restic rest-server rap-mssql" &
S=$!
build agent "RAP: agent backup klien" "python3 (>= 3.10), libc6 (>= 2.34), postgresql-client" \
  "__init__ util i18n agent repo report recover agent_cli" "restic"
wait $S
ls -l dist

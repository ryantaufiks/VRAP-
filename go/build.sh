#!/bin/bash
# Membuat .tools/bin/vrap-mssql, .tools/bin/vrap-agent-test (Linux, hanya untuk tes), dan dist/vrap-agent-VERSI.exe
set -euo pipefail
cd "$(dirname "$0")"; . ./env.sh
V=$(cat ../VERSION); E=cmd/vrap-agent/embed; mkdir -p $E ../dist
{ echo "Restic 0.16.4 (BSD 2-Clause)"; cat "$T/x-restic/usr/share/doc/restic/copyright"
  echo; echo "Go"; cat "$T/go/LICENSE"
  for l in "$T"/gopath/pkg/mod/github.com/*/*/LICENSE* "$T"/gopath/pkg/mod/golang.org/x/*/LICENSE; do
    echo; echo "== $(basename "$(dirname "$l")")"; cat "$l"; done; } > $E/licenses.txt
F=(-trimpath -ldflags "-s -w -X main.version=$V")
go build "${F[@]}" -o "$T/bin/vrap-mssql" ./cmd/vrap-mssql
go build "${F[@]}" -o "$T/bin/vrap-sql-test" ./cmd/vrap-sql-test
cp "$T/bin/restic" $E/restic; go build "${F[@]}" -o "$T/bin/vrap-agent-test" ./cmd/vrap-agent
cp "$T"/x-resticwin/restic_*.exe $E/restic; GOOS=windows GOARCH=amd64 go build "${F[@]}" -o "../dist/vrap-agent-$V.exe" ./cmd/vrap-agent
rm $E/restic

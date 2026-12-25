#!/bin/bash
# Membuat .tools/bin/rap-mssql, .tools/bin/rap-agent-test (Linux, hanya untuk tes), dan dist/rap-agent-VERSI.exe
set -euo pipefail
cd "$(dirname "$0")"; . ./env.sh
V=$(cat ../VERSION); E=cmd/rap-agent/embed; mkdir -p $E ../dist
{ echo "Restic 0.16.4 (BSD 2-Clause)"; cat "$T/x-restic/usr/share/doc/restic/copyright"
  echo; echo "Go"; cat "$T/go/LICENSE"
  for l in "$T"/gopath/pkg/mod/github.com/*/*/LICENSE* "$T"/gopath/pkg/mod/golang.org/x/*/LICENSE; do
    echo; echo "== $(basename "$(dirname "$l")")"; cat "$l"; done; } > $E/licenses.txt
F=(-trimpath -ldflags "-s -w -X main.version=$V")
go build "${F[@]}" -o "$T/bin/rap-mssql" ./cmd/rap-mssql
go build "${F[@]}" -o "$T/bin/rap-sql-test" ./cmd/rap-sql-test
cp "$T/bin/restic" $E/restic; go build "${F[@]}" -o "$T/bin/rap-agent-test" ./cmd/rap-agent
cp "$T"/x-resticwin/restic_*.exe $E/restic; GOOS=windows GOARCH=amd64 go build "${F[@]}" -o "../dist/rap-agent-$V.exe" ./cmd/rap-agent
rm $E/restic

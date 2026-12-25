# Dipakai oleh build.sh dan tes: Go lokal di .tools, tanpa mengambil apa pun dari jaringan.
T=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.tools" && pwd)
export GOROOT=$T/go GOPATH=$T/gopath GOCACHE=$T/gocache GOTOOLCHAIN=local GOTELEMETRY=off GOPROXY=off GOFLAGS=-mod=mod CGO_ENABLED=0 PATH=$T/go/bin:$PATH

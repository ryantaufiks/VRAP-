// vrap-sql-test menjalankan SQL di SQL Server uji. Hanya untuk tes, tidak ikut rilis.
// Pakai: vrap-sql-test HOST:PORT SANDI_SA DETIK_TUNGGU BATCH...
package main

import (
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"os"
	"strconv"
	"time"

	_ "github.com/microsoft/go-mssqldb"
)

func main() {
	u := url.URL{Scheme: "sqlserver", User: url.UserPassword("sa", os.Args[2]), Host: os.Args[1], RawQuery: "encrypt=disable&dial+timeout=2"}
	db, err := sql.Open("sqlserver", u.String())
	if err != nil {
		panic(err)
	}
	wait, _ := strconv.Atoi(os.Args[3])
	for end := time.Now().Add(time.Duration(wait) * time.Second); wait > 0; time.Sleep(300 * time.Millisecond) {
		var pending int
		if err = db.QueryRow("SELECT COUNT(*) FROM sys.databases WHERE state <> 0").Scan(&pending); err == nil && pending == 0 {
			break
		}
		if time.Now().After(end) {
			fmt.Fprintln(os.Stderr, "SQL Server is not ready:", err)
			os.Exit(1)
		}
	}
	conn, err := db.Conn(context.Background()) // satu koneksi, supaya USE tetap berlaku
	if err != nil {
		panic(err)
	}
	for _, q := range os.Args[4:] {
		if _, err := conn.ExecContext(context.Background(), q); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
	}
}

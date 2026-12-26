// Package mssql berisi hal yang dipakai bersama oleh agent dan lab.
package mssql

import (
	"context"
	"database/sql"
	"errors"
	"strings"
)

// Quote mengutip nama tabel seperti dbo.orders agar aman dimasukkan ke SQL.
func Quote(name string) string {
	parts := strings.Split(name, ".")
	for i, p := range parts {
		parts[i] = Quote1(p)
	}
	return strings.Join(parts, ".")
}

// Quote1 mengutip satu nama utuh; titik dianggap bagian dari nama (misalnya nama database).
func Quote1(name string) string { return "[" + strings.ReplaceAll(name, "]", "]]") + "]" }

// Literal membuat literal teks T-SQL.
func Literal(s string) string { return "N'" + strings.ReplaceAll(s, "'", "''") + "'" }

func Count(ctx context.Context, db *sql.DB, table string) (n int64, err error) {
	err = db.QueryRowContext(ctx, "SELECT COUNT_BIG(*) FROM "+Quote(table)).Scan(&n)
	return
}

// Restore memulihkan .bak menjadi database baru. place menentukan lokasi tiap file (n urut, kind: D data, L log).
// Tanpa REPLACE, SQL Server menolak bila database atau filenya sudah ada.
func Restore(ctx context.Context, db *sql.DB, name, bak string, place func(n int, kind string) string) error {
	rows, err := db.QueryContext(ctx, "RESTORE FILELISTONLY FROM DISK = "+Literal(bak))
	if err != nil {
		return err
	}
	defer rows.Close()
	cols, err := rows.Columns()
	if err != nil {
		return err
	}
	q := "RESTORE DATABASE " + Quote1(name) + " FROM DISK = " + Literal(bak) + " WITH CHECKSUM"
	for n := 0; rows.Next(); n++ {
		vals, ptrs := make([]any, len(cols)), make([]any, len(cols))
		for i := range vals {
			ptrs[i] = &vals[i]
		}
		if err := rows.Scan(ptrs...); err != nil {
			return err
		}
		logical, ok := vals[0].(string)
		kind, ok2 := vals[2].(string)
		if !ok || !ok2 {
			return errors.New("cannot read the file list in the backup")
		}
		q += ", MOVE " + Literal(logical) + " TO " + Literal(place(n, strings.TrimSpace(kind)))
	}
	if err := rows.Err(); err != nil {
		return err
	}
	rows.Close()
	_, err = db.ExecContext(ctx, q)
	return err
}

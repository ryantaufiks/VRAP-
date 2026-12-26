package main

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net/url"
	"strings"
	"time"

	_ "github.com/microsoft/go-mssqldb"

	"vrap/mssql"
)

const labVersion = 16 // SQL Server 2022 di lab; backup dari versi lebih baru tidak bisa dipulihkan di sana

// Koneksi selalu ke mesin yang sama, jadi sertifikat bawaan SQL Server yang ditandatangani sendiri diterima.
func connect(c config, database string) (*sql.DB, error) {
	q := url.Values{"database": {database}, "app name": {"vrap-agent"}, "encrypt": {"false"}, "TrustServerCertificate": {"true"}, "connection timeout": {"0"}, "dial timeout": {"15"}}
	u := url.URL{Scheme: "sqlserver", Host: sqlHost(c.Instance, q)}
	if c.SQLUser != "" {
		u.User = url.UserPassword(c.SQLUser, c.SQLPass)
	}
	u.RawQuery = q.Encode()
	if strings.HasPrefix(c.Instance, "127.0.0.1:") {
		u.Path = ""
	} else if c.Instance != "" {
		u.Path = c.Instance
	}
	return sql.Open("sqlserver", u.String())
}

// checkDatabase memastikan database bisa dicadangkan dan dipulihkan di lab, lalu memberi agent hak minimum.
// Mengembalikan nama layanan SQL Server, yang perlu izin menulis file .bak.
func checkDatabase(c config) (service string, err error) {
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	db, err := connect(c, "master")
	if err != nil {
		return "", err
	}
	defer db.Close()
	if service, err = sqlService(ctx, db); err != nil {
		return "", err
	}
	var encrypted bool
	var state string
	err = db.QueryRowContext(ctx, "SELECT is_encrypted, state_desc FROM sys.databases WHERE name = @p1", c.Database).Scan(&encrypted, &state)
	if errors.Is(err, sql.ErrNoRows) {
		return "", fmt.Errorf("database does not exist: %s", c.Database)
	}
	if err != nil {
		return "", err
	}
	if state != "ONLINE" {
		return "", fmt.Errorf("database %s is %s", c.Database, state)
	}
	if encrypted {
		return "", errors.New("the database uses TDE; its backups cannot be tested without the certificate, which is not supported yet")
	}
	if err := grantAccess(ctx, c); err != nil {
		return "", fmt.Errorf("granting backup rights: %w", err)
	}
	data, err := connect(c, c.Database)
	if err != nil {
		return "", err
	}
	defer data.Close()
	for _, t := range c.Tables {
		if _, err := data.ExecContext(ctx, "SELECT TOP 0 * FROM "+mssql.Quote(t)); err != nil {
			return "", fmt.Errorf("cannot read required table %s: %w", t, err)
		}
	}
	return service, nil
}

// sqlService: nama layanan Windows untuk instance ini, yang perlu izin di folder staging.
func sqlService(ctx context.Context, db *sql.DB) (string, error) {
	var major int
	var instance sql.NullString
	err := db.QueryRowContext(ctx, "SELECT CAST(SERVERPROPERTY('ProductMajorVersion') AS int), CAST(SERVERPROPERTY('InstanceName') AS nvarchar(128))").Scan(&major, &instance)
	if err != nil {
		return "", fmt.Errorf("cannot sign in to SQL Server: %w", err)
	}
	if major > labVersion {
		return "", fmt.Errorf("SQL Server version %d is not supported yet (2022 at most)", major)
	}
	if instance.Valid && instance.String != "" {
		return "MSSQL$" + instance.String, nil
	}
	return "MSSQLSERVER", nil
}

// dumpDatabase membuat backup penuh. Baris dihitung sebelum dan sesudahnya, karena .bak memotret keadaan
// saat backup selesai; hasil pulih yang benar berada di antara kedua hitungan itu.
func dumpDatabase(c config, path string) (map[string][2]int64, error) {
	ctx := context.Background()
	db, err := connect(c, c.Database)
	if err != nil {
		return nil, err
	}
	defer db.Close()
	counts := map[string][2]int64{}
	for _, t := range c.Tables {
		n, err := mssql.Count(ctx, db, t)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", t, err)
		}
		counts[t] = [2]int64{n, n}
	}
	// COPY_ONLY: tidak mengganggu rangkaian backup lain yang sudah dipakai klien.
	if _, err := db.ExecContext(ctx, "BACKUP DATABASE "+mssql.Quote1(c.Database)+" TO DISK = "+mssql.Literal(path)+
		" WITH COPY_ONLY, CHECKSUM, FORMAT, INIT"); err != nil {
		return nil, err
	}
	for _, t := range c.Tables {
		n, err := mssql.Count(ctx, db, t)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", t, err)
		}
		counts[t] = [2]int64{min(counts[t][0], n), max(counts[t][1], n)}
	}
	return counts, nil
}

package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"unicode/utf16"
	"unsafe"

	_ "github.com/microsoft/go-mssqldb/sharedmemory"
	"golang.org/x/sys/windows"

	"vrap/mssql"
)

const (
	agentName  = "vrap-agent.exe"
	resticName = "restic.exe"
	taskName   = "VRAP Agent Backup"
	adminOnly  = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
)

// Semua di bawah Program Files: hanya administrator yang bisa membuat folder di sana, jadi pengguna biasa
// tidak bisa menyiapkan folder jebakan lebih dulu (yang mungkin terjadi di ProgramData).
func programDir() string {
	dir, err := windows.KnownFolderPath(windows.FOLDERID_ProgramFiles, 0)
	if err != nil {
		panic(err)
	}
	return filepath.Join(dir, "VRAP Agent")
}
func dataDir() string    { return filepath.Join(programDir(), "data") }
func stagingDir() string { return filepath.Join(programDir(), "staging") }

func requireAdmin() error {
	if !windows.GetCurrentProcessToken().IsElevated() {
		return errors.New("run this from Command Prompt or PowerShell as Administrator")
	}
	return nil
}

func baseEnv() []string {
	return []string{"SystemRoot=" + os.Getenv("SystemRoot"), "TEMP=" + dataDir(), "TMP=" + dataDir(), "USERPROFILE=" + dataDir()}
}

func systemTool(name string) string {
	dir, err := windows.GetSystemDirectory()
	if err != nil {
		panic(err)
	}
	return filepath.Join(dir, name)
}

// secureDirs: data (kunci) hanya untuk SYSTEM dan Administrators; staging juga bisa ditulis layanan SQL Server.
func secureDirs(sqlService string) error {
	staging := adminOnly
	if sqlService != "" {
		sid, _, _, err := windows.LookupSID("", `NT SERVICE\`+sqlService)
		if err != nil {
			return fmt.Errorf("SQL Server service %s not found: %w", sqlService, err)
		}
		staging += "(A;OICI;0x1301bf;;;" + sid.String() + ")"
	}
	for dir, sddl := range map[string]string{dataDir(): adminOnly, stagingDir(): staging} {
		if err := os.MkdirAll(dir, 0o700); err != nil {
			return err
		}
		if err := setACL(dir, sddl); err != nil {
			return err
		}
	}
	return nil
}

// secureTarget: hasil pemulihan berisi data klien, jadi hanya SYSTEM dan Administrators yang bisa membukanya.
func secureTarget(dir string) error { return setACL(dir, adminOnly) }

func setACL(dir, sddl string) error {
	sd, err := windows.SecurityDescriptorFromString(sddl)
	if err != nil {
		return err
	}
	acl, _, err := sd.DACL()
	if err != nil {
		return err
	}
	return windows.SetNamedSecurityInfo(dir, windows.SE_FILE_OBJECT,
		windows.DACL_SECURITY_INFORMATION|windows.PROTECTED_DACL_SECURITY_INFORMATION, nil, nil, acl, nil)
}

// sqlHost memakai shared memory: selalu aktif, tidak perlu TCP, dan pasti ke mesin ini.
func sqlHost(_ string, q url.Values) string {
	q.Set("protocol", "lpc")
	return "localhost"
}

// grantAccess memberi akun SYSTEM (yang menjalankan jadwal) hak baca dan backup untuk satu database ini saja.
func grantAccess(ctx context.Context, c config) error {
	if c.SQLUser != "" {
		return nil
	}
	db, err := connect(c, c.Database)
	if err != nil {
		return err
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	// Nama akun SYSTEM berbeda di Windows berbahasa lain, jadi dicari lewat SID-nya.
	var system string
	if err := db.QueryRowContext(ctx, "SELECT SUSER_SNAME(0x010100000000000512000000)").Scan(&system); err != nil {
		return err
	}
	allowed := func() (ok bool, err error) {
		err = db.QueryRowContext(ctx, "EXECUTE AS LOGIN = "+mssql.Literal(system)+
			"; DECLARE @ok int = CASE WHEN HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'BACKUP DATABASE') = 1"+
			" AND HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'SELECT') = 1 THEN 1 ELSE 0 END; REVERT; SELECT CAST(@ok AS bit)").Scan(&ok)
		return
	}
	if ok, err := allowed(); err == nil && ok {
		return nil
	}
	name := mssql.Quote1(system)
	if _, err := db.ExecContext(ctx, "IF SUSER_ID("+mssql.Literal(system)+") IS NULL CREATE LOGIN "+name+" FROM WINDOWS;\n"+
		"DECLARE @u sysname = (SELECT name FROM sys.database_principals WHERE sid = SUSER_SID("+mssql.Literal(system)+"));\n"+
		"IF @u IS NULL BEGIN CREATE USER vrap_backup FOR LOGIN "+name+"; SET @u = N'vrap_backup' END;\n"+
		"DECLARE @s nvarchar(max) = N'ALTER ROLE db_backupoperator ADD MEMBER ' + QUOTENAME(@u) + N'; ALTER ROLE db_datareader ADD MEMBER ' + QUOTENAME(@u);\n"+
		"EXEC(@s)"); err != nil {
		return fmt.Errorf("%w (run setup with a Windows account that is a SQL Server sysadmin)", err)
	}
	ok, err := allowed()
	if err == nil && !ok {
		err = errors.New("the SYSTEM account still has no backup rights")
	}
	return err
}

func powershell(script string, env ...string) (string, error) {
	cmd := exec.Command(systemTool(`WindowsPowerShell\v1.0\powershell.exe`), "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference='Stop';"+script)
	cmd.Env = append(os.Environ(), env...)
	var errs strings.Builder
	cmd.Stderr = &errs
	out, err := cmd.Output()
	if err != nil {
		return "", fmt.Errorf("%w: %.400s", err, strings.TrimSpace(errs.String()))
	}
	return strings.TrimSpace(string(out)), nil
}

func shadowFile() string { return filepath.Join(dataDir(), "shadow.json") }

func deleteShadow(id string) error {
	_, err := powershell(`Get-CimInstance Win32_ShadowCopy | Where-Object ID -eq $env:VRAP_ID | Remove-CimInstance`, "VRAP_ID="+id)
	if err != nil {
		return err
	}
	return os.Remove(shadowFile())
}

// snapshotDir membuat snapshot VSS agar file yang sedang dipakai aplikasi tetap bisa dibaca utuh.
// Hanya snapshot buatan agent sendiri yang pernah dihapus.
func snapshotDir(dir string) (string, func() error, error) {
	var old string
	if raw, err := os.ReadFile(shadowFile()); err == nil && json.Unmarshal(raw, &old) == nil {
		if err := deleteShadow(old); err != nil { // sisa proses yang terputus
			return "", nil, err
		}
	}
	mount := make([]uint16, windows.MAX_PATH)
	p, err := windows.UTF16PtrFromString(dir)
	if err != nil {
		return "", nil, err
	}
	if err := windows.GetVolumePathName(p, &mount[0], uint32(len(mount))); err != nil {
		return "", nil, err
	}
	volume := windows.UTF16ToString(mount)
	id, err := powershell(`$r=Invoke-CimMethod Win32_ShadowCopy -MethodName Create -Arguments @{Volume=$env:VRAP_VOLUME;Context='ClientAccessible'};`+
		`if($r.ReturnValue -ne 0){throw "code $($r.ReturnValue)"};$r.ShadowID`, "VRAP_VOLUME="+volume)
	if err != nil {
		return "", nil, err
	}
	if err := writeJSON(shadowFile(), id); err != nil {
		return "", nil, err
	}
	release := func() error { return deleteShadow(id) }
	device, err := powershell(`(Get-CimInstance Win32_ShadowCopy | Where-Object ID -eq $env:VRAP_ID).DeviceObject`, "VRAP_ID="+id)
	if err == nil && !strings.HasPrefix(device, `\\?\GLOBALROOT\`) {
		err = fmt.Errorf("unknown snapshot location: %q", device)
	}
	var rel string
	if err == nil {
		rel, err = filepath.Rel(volume, dir)
	}
	if err != nil {
		return "", nil, errors.Join(err, release())
	}
	if rel == "." {
		rel = ""
	}
	return device + `\` + rel, release, nil
}

func schtasks(args ...string) error {
	out, err := exec.Command(systemTool("schtasks.exe"), args...).CombinedOutput()
	if err != nil {
		return fmt.Errorf("schtasks: %w: %s", err, strings.TrimSpace(string(out)))
	}
	return nil
}

func schedule(every int) error {
	exe := filepath.Join(programDir(), agentName)
	trigger := `<CalendarTrigger><StartBoundary>2026-01-01T01:00:00</StartBoundary><RandomDelay>PT30M</RandomDelay>
<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>`
	if every < 24 {
		trigger = fmt.Sprintf(`<TimeTrigger><Repetition><Interval>PT%dH</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
<StartBoundary>2026-01-01T00:00:00</StartBoundary><Enabled>true</Enabled></TimeTrigger>`, every)
	}
	xml := `<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
<RegistrationInfo><Description>VRAP: scheduled backups to the VRAP server</Description></RegistrationInfo>
<Triggers>` + trigger + `</Triggers>
<Principals><Principal id="A"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>true</StartWhenAvailable>
<ExecutionTimeLimit>PT23H</ExecutionTimeLimit><Priority>7</Priority></Settings>
<Actions Context="A"><Exec><Command>"` + exe + `"</Command><Arguments>backup</Arguments></Exec></Actions></Task>`
	units := append([]uint16{0xFEFF}, utf16.Encode([]rune(xml))...)
	path := filepath.Join(dataDir(), "task.xml")
	if err := os.WriteFile(path, unsafe.Slice((*byte)(unsafe.Pointer(&units[0])), len(units)*2), 0o600); err != nil {
		return err
	}
	defer os.Remove(path)
	return schtasks("/Create", "/F", "/TN", taskName, "/XML", path)
}

func freeSpace(dir string) (int64, error) {
	p, err := windows.UTF16PtrFromString(dir)
	if err != nil {
		return 0, err
	}
	var free uint64
	err = windows.GetDiskFreeSpaceEx(p, &free, nil, nil)
	return int64(free), err
}

func unschedule() error { return schtasks("/Delete", "/F", "/TN", taskName) }

func lock(path string) (func(), error) {
	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	err = windows.LockFileEx(windows.Handle(f.Fd()), windows.LOCKFILE_EXCLUSIVE_LOCK|windows.LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &windows.Overlapped{})
	if err != nil {
		f.Close()
		return nil, err
	}
	return func() { f.Close() }, nil
}

# VRAP: Verified Recovery Automation Platform

English | [Bahasa Indonesia](README.id.md)

*Backups, proven to restore.*

Encrypted backups that the agent cannot delete, recovery-tested automatically, with an evidence report.

**Status 0.16.0: prototype.** Linux and Windows clients: folders, with or without a database (PostgreSQL on Linux, SQL Server on Windows).
The Windows agent was tested on one Windows Server 2022 (Server Core) machine with SQL Server 2022 Express, in an earlier version. Backing up
folders on Windows 11 has not been tried on a real machine yet. Do not use VRAP for real client data yet.

## Install the server (Ubuntu 24.04 or Debian 13)

Tested so far: main server on Ubuntu 24.04, second server on Debian 13, and clients on both, over a network between two VMs.

    sudo apt install ./vrap-server_0.16.0_amd64.deb
    sudo vrap-server init --host backup.example.com
    sudo systemctl restart vrap-server
    sudo vrap-server add-client shop-a --tables customers,orders --out shop-a.enroll

Open TCP port 8443 to the client machines. `shop-a.enroll` contains secret keys: send it over a secure channel.

## Clients with folders only (Linux or Windows)

Add the client in the dashboard, or on the server with `sudo vrap-server add-client laptop --out laptop.enroll`. For a laptop that is often
off, add `--max-age-hours 72`, so it is not reported as overdue every night. Then on the client:

    sudo vrap-agent setup --enroll laptop.enroll --files /home/me/Documents --files /srv/data      # Linux
    .\vrap-agent-0.16.0.exe setup --enroll laptop.enroll --files "C:\Users\me\Documents"          # Windows, PowerShell as Administrator

- Repeat `--files` for each folder. Change them later with `vrap-agent folders --add FOLDER`, `--remove`, `--exclude NAME`, `--include NAME`.
  What is backed up can only be changed on the client, never from the server.
- Caches and trash are left out: `.cache`, `node_modules`, `__pycache__`, recycle bins and similar. `setup` prints the list.
  Use `--no-default-excludes` to back up everything.
- Files that cannot be read are left out of the backup, counted, and shown on the client page and in the report. With OneDrive, files that
  only exist in the cloud are among them.
- The agent needs free space equal to the folders, because it first makes a temporary copy. The VRAP server also needs that much for the test.
- The recovery test restores every file and compares it with the record made on the client. There is no database to start, so it does not
  prove that a program can use the files.
- Personal folders often hold a few encrypted files, so the ransomware check looks for changes: 3 or more files that turn into random data,
  10 or more new random files, a touched decoy file, or more than half of the files changed (at least 10).
- **Tidied up a lot of files?** The backup is then marked suspect. Check it, then choose "Was this change intended?" on the client page, or
  run `sudo vrap-server accept-backup CLIENT ID --reason "..."`. The reason is shown in the report.

## Install the agent for PostgreSQL (on the client machine)

    sudo apt install ./vrap-agent_0.16.0_amd64.deb

Create a read-only database user (replace `PASSWORD`):

    sudo -u postgres psql -c "CREATE ROLE backup LOGIN PASSWORD 'PASSWORD'" -c "GRANT pg_read_all_data TO backup"
    echo '127.0.0.1:5432:shop:backup:PASSWORD' | sudo install -m 0600 /dev/stdin /etc/vrap-agent/pgpass

Connect it to the server:

    sudo vrap-agent setup --enroll shop-a.enroll --files /srv/shop \
      --dsn "host=127.0.0.1 user=backup dbname=shop"
    sudo vrap-agent backup
    rm shop-a.enroll

The agent needs free space equal to the data being backed up.

**The server sets the schedule**, hourly by default. For a small server or a large database, use a longer interval, for example
`add-client ... --every-hours 6`. Every new backup is recovery-tested, so the interval also decides the load on the server.

**PostgreSQL on the VRAP server must be the same version as the client's, or newer.** Ubuntu 24.04 ships version 16 and Debian 13
ships version 17. If a client is newer, install its version on the VRAP server from the official PostgreSQL repository:

    sudo apt install postgresql-common
    sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
    sudo apt install postgresql-17

VRAP uses the newest installed version automatically.

## Windows clients with SQL Server

**On the VRAP server, once.** The lab restores backups into SQL Server 2022 for Linux, installed separately from the
[Microsoft repository](https://learn.microsoft.com/sql/linux/sql-server-linux-setup). Its service does not need to run
(`sudo systemctl disable --now mssql-server`). The server needs at least 2 GB of free RAM and free disk space for the largest
client twice over: the `.bak` file and the restored database.

    sudo vrap-server mssql-setup --edition Developer --accept-eula
    sudo vrap-server add-client shop-b --engine mssql --tables dbo.Customers,dbo.Orders --out shop-b.enroll

The `Developer` edition is only for development and testing. For a paid service, use an edition with a suitable licence.

**On Windows Server**, open PowerShell as Administrator with an account that is a SQL Server sysadmin:

    .\vrap-agent-0.16.0.exe setup --enroll shop-b.enroll --files D:\Data --database Shop
    & "C:\Program Files\VRAP Agent\vrap-agent.exe" backup
    del shop-b.enroll

For a named instance, add `--instance SQLEXPRESS`. `setup` installs the program, gives the SYSTEM account read and backup rights
on that one database, places the decoy file, and creates a Task Scheduler entry that follows `--every-hours`.

- Backups use `COPY_ONLY`, so they do not disturb the client's other backup chain.
- The agent needs free space on drive C equal to the database plus the files being backed up.
- Rows are counted before and after the backup, and the restored count must fall between the two. A table with many inserts **and**
  deletes at the same moment can be reported as failed by mistake; do not list such tables in `--tables`.
- Not supported yet: databases with TDE, SQL Server newer than 2022, several databases at once, Active Directory.
- SQL Server usually starts about two minutes after Windows boots; a manual backup before that will fail.
- Not tested yet: Windows Server 2016/2019/2025, editions with a desktop, SQL Server Standard, and large databases.
- The exe is not signed yet, so SmartScreen or antivirus software may warn about it.

## Recover a client's data

Recovered data always goes to a **new** folder and a **new** database. Existing data is never overwritten, so these commands are safe to try.

**1. Clean the machine first.** After an attack, reinstall the operating system or use a new machine. There is no point in
restoring to a machine the attacker still controls.

**2. Get the clean recovery point ID** from the dashboard or `sudo vrap-server status`. Do not simply take the latest one.
A backup from a compromised machine can carry harmful database commands, so only use a point marked `PASSED`.

**3. Replacement machine only:** create a new enrollment on the VRAP server. The old agent password stops working immediately.

    sudo vrap-server renew-client shop-a --out shop-a.enroll

**4. Restore on the client.** On Linux (for a replacement machine, install `vrap-agent` and PostgreSQL, create the database user,
then add `--enroll shop-a.enroll`):

    sudo vrap-agent restore                      # list backups
    sudo vrap-agent restore ID --to /srv/restored --database shop_restored --owner APPLICATION_USER

On Windows, from PowerShell as Administrator with a SQL Server sysadmin account (for a replacement machine, run
`.\vrap-agent-0.16.0.exe` and add `--enroll shop-b.enroll`, plus `--instance SQLEXPRESS` if needed):

    & "C:\Program Files\VRAP Agent\vrap-agent.exe" restore ID --to D:\Restored --database Shop_Restored

Every file is checked against the backup record, and the rows of the required tables are counted again.

**5. Check the result, then point the application** to the new database and copy the contents of `files` to where the application expects them.

**6. Replacement machine only:** run `vrap-agent setup` with the same enrollment so that backups continue, then create the recovery kit again.
Put the data in folders with the same names as before. With other names the next backup looks like a mass change, and you have to accept it once.

- Only administrators can open the result folder. On Windows, **copy** its contents instead of moving them, so that they take the permissions of the target folder.
- Linux: file owners and permissions are restored. Windows: file permissions are not.
- PostgreSQL privileges (GRANT) are not restored; `--owner` makes the application's user the owner of every table.
- SQL Server: logins live outside the database. On a replacement machine, create the application's login again and link it with `ALTER USER ... WITH LOGIN = ...`.
- Restoring a database as well needs free space of about twice the backup size on Linux and three times on Windows.

## Second copy (strongly recommended)

Without one, anyone who takes over root on the VRAP server can delete every backup. Choose a location:

| Location | Survives an attacker who controls the main server? | Good for |
|---|---|---|
| **Your own second server** | Yes, it refuses deletes and overwrites | No cloud, data stays on your premises |
| **S3 cloud** (AWS, Wasabi, Backblaze B2 and others) | Yes, locked for the retention period | No second site |
| **Disk, USB drive or NAS** | **No**, only survives disk failure | Basic or extra protection |

After choosing, run `sudo systemctl start vrap-offsite`, then `sudo vrap-server recovery-kit --out vrap-kit.json`.
Copies run automatically every 30 minutes.

**Local and cloud together:** run `offsite-setup` once per kind, with at most one location of each kind. A local disk speeds up
recovery, while the cloud or a second server protects you if the office is lost or the server is compromised. A problem at one
location does not stop the others. To stop one: `sudo vrap-server offsite-remove folder` (or `s3`, `server`).

**Keep `vrap-kit.json` off the server.** Without the kit, the second copy cannot be opened. Create it again whenever you add a client.

### Your own second server

Install `vrap-server` on another machine, ideally at another site. On the **second server**:

    sudo vrap-server init --host standby.example.com
    sudo systemctl restart vrap-server
    sudo vrap-server accept-copies main --out copies.enroll

Move `copies.enroll` to the **main server** over a secure channel, then run there:

    sudo vrap-server offsite-setup --server copies.enroll
    shred -u copies.enroll

- **Use different admin passwords and SSH keys** on the two servers. An attacker who can enter both can delete everything.
- An attacker on the main server can still fill the second server's disk. Limit that with `init --max-size-gb`.
- Old copies on the second server are not removed automatically yet, and per-client limits do not apply to the copy account.

### Disk, USB drive or NAS

Mount the disk, for example at `/mnt/backup`, and make sure it is mounted again after a reboot (`/etc/fstab`). Then:

    sudo chown vrap: /mnt/backup
    sudo vrap-server offsite-setup --folder /mnt/backup

Folders under `/home` cannot be used. If the disk is disconnected, copying stops with a message instead of writing to the main
disk. If your NAS supports snapshots, turn them on there so that deleted copies can still be recovered.

### S3 cloud

1. In a **separate cloud account**, create a new bucket with **Object Lock enabled**, in the same country as the client's data
   (on AWS: Singapore `ap-southeast-1`, Jakarta `ap-southeast-3`). The provider must support *compliance* mode.
2. Create a dedicated user with only these permissions, and no delete permission:
   `s3:PutObject`, `s3:PutObjectRetention`, `s3:GetObject`, `s3:GetObjectVersion`, `s3:ListBucketVersions`,
   `s3:GetBucketObjectLockConfiguration`.
3. Save its keys in a file named `s3.txt` (two lines: `access_key=...` and `secret_key=...`), then:

       sudo vrap-server offsite-setup --endpoint https://s3.ap-southeast-1.amazonaws.com \
         --region ap-southeast-1 --bucket BUCKET_NAME --credentials s3.txt --retain-days 30
       shred -u s3.txt

- **The lock period cannot be undone**, not even by you. Consider storage costs and personal data deletion requests
  (Singapore PDPA, Indonesia UU PDP) before choosing `--retain-days`. Locks are extended for as long as the server is running.
- After the server is lost, you have at least half of `--retain-days` to recover.

For S3 and a second server, `offsite-setup` proves the protection: it sends a test file and confirms that the file cannot be
deleted. Storage that fails this test is rejected.

### Rebuild a lost server

Install `vrap-server` on a new machine, point the old domain name to it, then:

    sudo vrap-server offsite-restore --kit vrap-kit.json      # add --from folder to use the local disk
    sudo systemctl restart vrap-server
    sudo systemctl start vrap-verify

Agents reconnect without a new enrollment. If the old server was compromised, replace the second storage keys and enroll the clients again.

## Storage limits and retention

Each client has a 20 GB limit, changed with `add-client --max-gb` or `limit`. A client that passes it is refused within about a
minute and you are alerted, so one compromised machine cannot stop the other clients' backups. While refused, that client cannot
restore either; raise its limit first.

    sudo vrap-server limit shop-a                              # show
    sudo vrap-server limit shop-a --max-gb 50 --keep 2,30,365  # change
    sudo vrap-server prune --dry-run                           # what would be removed

Old backups are removed every day around 04:40: all are kept for 2 days, then one per day up to 30 days, then one per month up to
365 days. The one kept for a day or month is always one that passed its test. **If the latest backup has not passed, nothing is
removed.** Only the server can remove backups; agents still cannot. Copies on a disk are tidied as well, but copies on S3 and on a
second server are not: on S3, add a lifecycle rule that deletes objects after their lock expires.

## Small servers (a laptop or mini PC)

- After a power cut, the clock is often wrong. The service waits for the time to synchronise before accepting backups.
- Recovery tests and pruning run at the lowest priority. To limit them further, for example to one core:
  `sudo systemctl set-property vrap-verify.service CPUQuota=100% MemoryMax=2G`
- Use `--every-hours 6`, and do not install the SQL Server lab with less than 8 GB of RAM.

## Web dashboard

    sudo vrap-server user-add you@example.com --name "Your Name" --role owner

Open the dashboard, choose "Set up your account", and enter the setup code from that command. You then create your own password and
connect an authenticator app on your phone. The owner adds everyone else from the page "Users and roles".

The dashboard can only be opened from the server itself (`127.0.0.1:8470`). From your laptop, use an SSH tunnel and then open
http://127.0.0.1:8470:

    ssh -L 8470:127.0.0.1:8470 user@backup.example.com

For access through a domain, set up an HTTPS reverse proxy (such as Caddy or nginx) on the same server that forwards to
`127.0.0.1:8470` and sends `X-Forwarded-Proto: https`. Never expose it over plain HTTP.

- Available in English and Indonesian. The link at the bottom of the menu switches the language for that browser only.
- Clients, notifications, reports and accounts are managed here. Backups cannot be opened or deleted from here. Client data is published every minute, and an open page updates itself.
- The overview shows how many clients can be recovered from their latest backup, what needs action, one mark per client per day for
  30 days, recovery time against the target, and when the server disk fills up. Black circle: all passed. Red square: suspect or
  failed. Ring: no test that day.
- Each client page shows how many files changed per backup, so a sudden jump is visible even when it is too small to be marked suspect.
  Only backups tested by version 0.14 or later have this number.
- The "Server activity now" charts (incoming data, processor, memory) refresh every 2 seconds and keep the last 5 minutes.
  They cover the whole server, not each client. "Incoming data" counts all network traffic, not only backups.
- The forecast of when the disk fills up appears after 4 days, based on the last 30 days. Client sizes are measured hourly.
- The web page runs as the user `vrap-web`, which cannot read keys, backups, accounts or the status summary. It asks a separate service,
  `vrap-manager`, which checks the permissions and has no network access.
- Every page is checked against WCAG 2.2 AA with axe-core and by keyboard, in light and dark, down to 320 pixels wide. This is our own
  check, not an outside certification.

### Settings in the dashboard

- **Add client:** creates the key, login and storage area. The enrollment file can be downloaded once, within 15 minutes. If you miss it,
  create a new enrollment from the client's settings. Then create the recovery kit again.
- **Notifications:** Telegram and email. Nothing is saved until the test message has been sent. When a destination is replaced, the old one is
  told. Saved tokens and passwords are never shown again. The service that checks permissions has no network access; a separate one-off
  service, `vrap-notify-try`, sends the test message.
- **Alerts per person:** turn on "Send alerts by email" on the page "Users and roles". People only hear about their own clients.
- **Reports:** download evidence reports, and set your company name, contact and time zone.

### People and permissions

| | Owner | Engineer | Auditor | Client user |
|---|---|---|---|---|
| Status and reports | all clients | assigned | assigned | own company |
| Audit log | all | assigned clients | assigned clients | no |
| Change limits and retention | all | assigned clients | no | no |
| State of the server, add clients, notifications, report identity | yes | no | no | no |
| Manage people | yes | no | no | no |
| Open files in a backup, delete backups | nobody | nobody | nobody | nobody |

- There is exactly one owner. Clients that are not assigned to a person are hidden, including their names.
- Everyone needs a password of at least 12 characters and a 6-digit code. Five wrong attempts lock the account for 15 minutes.
- Each person gets 8 recovery codes. One replaces the phone, once. Sessions end after 12 hours.
- Lost password or phone: the owner uses "Reset account". For the owner: `sudo vrap-server user-reset you@example.com`.
- The audit log records sign-ins, refused attempts, changes from the dashboard and from the terminal, and suspect or failed backups.
  `sudo vrap-server audit --verify` finds entries that were changed or removed in the middle. It cannot detect removal of the newest
  entries, or a full rewrite by someone with root access to the server.
- Changes that reduce protection (shorter retention, turning notifications off) need a reason and a 6-digit code, send an alert, and take
  effect after 24 hours. Until then they can be cancelled from the overview. Commands on the server itself still work at once.
- Accounts are not part of the recovery kit. After rebuilding a server, run `user-add` again.
- Upgrading from 0.12 or older: the single dashboard password no longer works. Run `user-add` once.

Demo with sample data, without installing anything: `./demo.sh`, or `vrap-server dashboard --demo`.

## Evidence report for clients

    sudo vrap-server branding --name "Your Company" --contact "support@example.com" --timezone Asia/Singapore
    sudo vrap-server branding --client shop-a --client-name "Shop A Pte Ltd"
    sudo vrap-server report shop-a --out report.html

The report opens with one sentence the client can understand (the time their data can be restored to), followed by the proof and the
test history. It is a single file without scripts. To make a PDF, open it in a browser and print to PDF. Without `--timezone`,
times are in UTC. These settings are not part of the recovery kit.

## Email and Telegram alerts

Write the settings to a file, for example `alerts.txt` (fill in one or both):

    smtp_host=smtp.example.com
    smtp_port=587
    smtp_user=vrap@example.com
    smtp_password=APP_PASSWORD
    mail_from=vrap@example.com
    mail_to=you@example.com, colleague@example.com
    telegram_token=TOKEN_FROM_BOTFATHER
    telegram_chat=CHAT_ID

Then install it. This command sends a test message, and only saves the settings if everything was sent:

    chmod 600 alerts.txt
    sudo vrap-server notify-setup --config alerts.txt
    rm alerts.txt

- **Telegram:** create a bot with @BotFather, send the bot any message, then run `notify-setup` without the `telegram_chat`
  line. The command shows the chat ID to fill in.
- **Email:** always encrypted (port 465, or STARTTLS on other ports). Gmail and Outlook need an app password.
- Add `language=id` for alerts in Indonesian.
- Problems are checked every 5 minutes. Signs of ransomware are only known after a backup has been recovery-tested (within about an
  hour of the backup), not at the moment of the attack.
- Each problem is sent once, repeated once a day, and followed by a message when it is resolved.
- **If you receive nothing at all for more than a week, check the server.** VRAP sends a weekly update when all is well; a server
  that is completely down cannot tell you.
- Messages contain client names and their condition, but no file names or data. Telegram and your email provider can read them.
- Create the recovery kit again after changing these settings.

## Everyday use

| Command | Purpose |
|---|---|
| `sudo vrap-server doctor` | Check that the server machine is ready |
| `sudo vrap-server status` | Status of every client |
| `sudo systemctl start vrap-verify` | Run recovery tests now (runs hourly) |
| `sudo vrap-server report shop-a --out report.html` | Export the evidence report (add `--lang id` for Indonesian) |
| `sudo vrap-server renew-client shop-a --out FILE` | New enrollment for a replacement machine or a leaked agent password |
| `sudo vrap-server users`, `user-add`, `user-reset`, `user-remove` | People who can sign in to the dashboard |
| `sudo vrap-server audit [--verify]` | Show the audit log, or check it for changes |
| `sudo vrap-agent restore` | List backups, or restore one when given an ID |
| `sudo vrap-agent status` | Result of the last backup |

Business checks (an SQL query and its expected result) go in the `checks` section of `/var/lib/vrap/clients/NAME.json`:

    {"name": "no orphaned orders", "expect": 0, "sql": "SELECT count(*) FROM ..."}

## Known limits

- Ransomware detection looks at files, not at database contents. Large files are only sampled at several points, so very sparse
  encryption can be missed, and so can encryption that touches only one or two text files after their first 64 KB.
- A client restore always returns the whole backup; you cannot pick a single file or table yet.
- The two-machine test used VMs on one computer, not the internet.
- Root on the server can read the keys and the client backups. A second copy prevents deletion, not theft.
- The second copy was tested with a simulated S3 server and the official AWS library, not with a real S3 provider yet.
- Alerts were tested with simulated email and Telegram servers, not with real providers yet.
- The lab uses a sandbox that shares the host's kernel, not a VM.

## Development

    ./build.sh       # creates dist/*.deb
    ./run_tests.sh   # every test, about 3 minutes

`go/` contains the Windows agent and the SQL Server recovery tester. `.tools/` contains Go 1.26, SQL Server 2022 (Developer licence),
Restic 0.16.4 (Ubuntu package) and rest-server 0.15.0 (GitHub release). Code comments are in Indonesian.

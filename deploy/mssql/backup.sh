#!/bin/sh
# Backup of the Dockyard SQL Server database: backups/wms-YYYY-MM-DD-HHMM.bak next to docker-compose.yml.
# Checks the backup can be read back, then deletes backups older than KEEP_DAYS (default 14).
#   deploy/mssql/backup.sh                    run by hand
#   30 2 * * * /home/svt/automation/deploy/mssql/backup.sh >> /home/svt/automation/backups/backup.log 2>&1
# Restore a .bak with SSMS (Databases > Restore Database) on any SQL Server, see docs/SQL_SERVER.md.
set -eu
cd "$(dirname "$0")/../.."
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p backups
stamp=$(date +%F-%H%M)
echo "$(date '+%F %T') backup started"

# inside the container: sa's password is in its environment, so it never appears on this machine's command line
sqlcmd() {
  docker compose exec -T mssql sh -c "/opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P \"\$MSSQL_SA_PASSWORD\" -b -Q \"$1\""
}
docker compose exec -T mssql mkdir -p /var/opt/mssql/backup
sqlcmd "BACKUP DATABASE wms TO DISK = N'/var/opt/mssql/backup/wms.bak' WITH INIT, CHECKSUM"
sqlcmd "RESTORE VERIFYONLY FROM DISK = N'/var/opt/mssql/backup/wms.bak' WITH CHECKSUM"
docker compose cp mssql:/var/opt/mssql/backup/wms.bak "backups/wms-$stamp.bak"
chmod 600 "backups/wms-$stamp.bak"   # backups hold password hashes and API key hashes

find backups -name 'wms-*.bak' -mtime +"$KEEP_DAYS" -delete
echo "$(date '+%F %T') backup done: backups/wms-$stamp.bak ($(du -h "backups/wms-$stamp.bak" | cut -f1))"

# SQL Server

Dockyard runs on **Microsoft SQL Server 2022 Express** by default (PostgreSQL stays available). Support staff can
connect with **SQL Server Management Studio (SSMS)** and read the data directly, with a read-only login.

- `docker compose up -d --build` starts SQL Server Express in a container next to the WMS. It is free, with a 10 GB
  limit per database (far more than Dockyard needs), and needs about 2 GB of RAM. Its memory is capped at
  2 GB (`MSSQL_MEMORY_LIMIT_MB` in `.env` changes that); the machine should have 4 GB or more in total.
- On start, `mssql-init` creates the `wms` database (UTF-8, read-committed snapshot) and two logins:
  - `wms`: used by the WMS itself, owns the database.
  - `wms_support`: **read-only**, for SSMS. It can read every table and the `support` views, but not the tables
    holding password hashes and credentials (`users`, `api_keys`, `integration_endpoints`, `shopify_stores`).
- Passwords come from `.env` and never go into git.

## Settings (.env)

```ini
COMPOSE_PROFILES=mssql
MSSQL_SA_PASSWORD=<strong password>
MSSQL_WMS_PASSWORD=<strong password>
MSSQL_SUPPORT_PASSWORD=<strong password>
```

Passwords need at least 8 characters with upper case, lower case and digits. Use **letters and digits only**: they
go into a connection URL and a SQL script. `sa` is SQL Server's administrator: keep that password to yourself.
`MSSQL_SUPPORT_PASSWORD` is the one you give to support staff.

## Moving from PostgreSQL to SQL Server (existing installation)

The copy keeps everything: users and passwords, API keys (the SOFTBOT key keeps working), integration endpoints,
items, stock, orders and history, with the same ids. PostgreSQL is only read, and its data stays in the `pgdata`
volume, so you can switch back.

```bash
cd /home/svt/automation
docker compose exec -T db pg_dump -U wms -d wms | gzip > ~/wms-before-sqlserver-$(date +%F).sql.gz   # safety copy
# 1. add the .env lines above, with COMPOSE_PROFILES=mssql,postgres for now
# 2. stop the WMS so nothing changes during the copy, start SQL Server
docker compose stop wms
docker compose build wms
docker compose up -d mssql mssql-init db
docker compose logs mssql-init            # ends with "Dockyard SQL Server setup done"
# 3. copy (the target must be empty; it is a new database)
docker compose run --rm --no-deps -e WMS_DISPATCHER_ENABLED=false -e WMS_SHOPIFY_SYNC_ENABLED=false wms \
  sh -c 'python -m app.move_database --from postgresql+psycopg://wms:wms@db:5432/wms --to "$WMS_DATABASE_URL"'
# 4. start the WMS on SQL Server, set COMPOSE_PROFILES=mssql in .env, stop PostgreSQL
docker compose up -d wms
docker compose stop db
```

Each table is listed with its row count, ending in "Row counts checked". If anything fails, nothing is written and
the WMS can be started on PostgreSQL again (step "Switching back").

## Connecting with SSMS

1. Start SSMS 22 and choose **Connect → Database Engine**.
2. **Server name:** the VM and port with a comma, e.g. `10.1.0.34,1433` (on the Tailscale network the machine name
   works too). Never the public Funnel address: port 1433 must stay off the internet.
3. **Authentication:** SQL Server Authentication, login `wms_support`, the support password.
4. **Encryption:** Mandatory, and tick **Trust server certificate** (the container has its own certificate).
5. Connect. The login opens the `wms` database. Expand **Databases → wms → Views** for the `support.` views.

Support PCs need a network path to port 1433 on the VM, through the office network or Tailscale. If the VM has a
firewall (`ufw`), allow 1433 from those networks only.

## Support views

The tables use internal ids (`location_id = 17`). The `support` views show codes, SKUs and order numbers instead,
and are refreshed every time the WMS starts:

| View | One row per |
|---|---|
| `support.inventory` | stock position: warehouse, location, zone, SKU, lot, status, on hand / allocated / available |
| `support.items` | item, with total on hand and allocated |
| `support.locations` | location, with zone and type |
| `support.orders` | outbound order, with ship-to, wave, line and unit totals |
| `support.order_lines` | order line: ordered / allocated / picked / shipped / open |
| `support.allocations` | stock reserved for an order line: location, lot, status |
| `support.receipts` / `support.receipt_lines` | receipt (PO / ASN / return) and its lines |
| `support.tasks` | pick / put-away / move task, with locations, order or receipt, who did it |
| `support.shipments` | shipment: carrier, tracking number, packages |
| `support.transactions` | every stock movement (the audit trail) |
| `support.outbound_messages` | message sent to SOFTBOT / other systems: status, attempts, error, payload |

Example queries:

```sql
-- where is this SKU?
SELECT * FROM support.inventory WHERE sku = 'TS-BLK-M' ORDER BY location;

-- an order, its lines and its tasks
SELECT * FROM support.orders      WHERE order_number = 'ORD000027';
SELECT * FROM support.order_lines WHERE order_number = 'ORD000027';
SELECT * FROM support.tasks       WHERE order_number = 'ORD000027' ORDER BY task_id;

-- what happened to a location today
SELECT * FROM support.transactions
WHERE (from_location = 'A-01-01' OR to_location = 'A-01-01') AND created_at >= CAST(GETUTCDATE() AS date)
ORDER BY transaction_id;

-- messages to SOFTBOT that failed or are still retrying
SELECT message_id, endpoint, event, reference, status, attempts, response_code, last_error, created_at
FROM support.outbound_messages WHERE status <> 'SENT' ORDER BY message_id DESC;
```

Times are UTC.

## Backups

`deploy/mssql/backup.sh` backs up the `wms` database to `backups/wms-<date>-<time>.bak`. It checks that the backup
reads back (`RESTORE VERIFYONLY`) and deletes backups older than 14 days. Run it once by hand:

```bash
cd /home/svt/automation && deploy/mssql/backup.sh
```

Nightly at 02:30: as root, run `crontab -e` and add this line:

```
30 2 * * * /home/svt/automation/deploy/mssql/backup.sh >> /home/svt/automation/backups/backup.log 2>&1
```

`backups/backup.log` shows each night's result. A `.bak` file restores with SSMS (**Databases → Restore Database**)
on any SQL Server. Backups contain password hashes and API key hashes: they are readable only by root, are not in
git, and should only be copied to encrypted storage. For handing the data to another system in plain files, use
**Configuration → Export / Import Data** ([DATA_EXPORT.md](DATA_EXPORT.md)).

## Testing on SQL Server

```bash
docker compose run --rm wms-test
```

This runs the whole test suite against a separate `wms_test` database, emptied first; the live `wms` database is not
touched.

## Switching back to PostgreSQL

In `.env`: `COMPOSE_PROFILES=postgres` and
`DOCKYARD_DATABASE_URL=postgresql+psycopg://wms:wms@db:5432/wms`, then `docker compose up -d`. PostgreSQL has the data
as it was when you moved; to bring later changes back, run the move the other way round (`--from` SQL Server
`--to` an empty PostgreSQL database).

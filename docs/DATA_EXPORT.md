# Data export / import

**Configuration → Export / Import Data** (Supervisor and Admin) downloads the WMS data as plain files any other
system can read, and loads the same files back in. Use it to:

- hand the data to another WMS (switching systems, or a customer's own WMS),
- load a customer's item master, locations and stock from their current system for a demo or go-live,
- keep a readable copy of the data next to the database backups.

The files do not depend on the database Dockyard runs on (PostgreSQL, SQLite, SQL Server, MySQL).

## What is exported

| File | Contents | Matched on (import) |
|---|---|---|
| `warehouses.csv` | Sites | `code` |
| `zones.csv` | Areas within a warehouse | `warehouse` + `code` |
| `locations.csv` | Bins, shelves, docks, staging lanes, with zone, aisle / bay / level / position | `warehouse` + `code` |
| `suppliers.csv` | Vendors | `code` |
| `items.csv` | Item master: SKU, barcode, unit, cost / price, weight and dimensions, reorder point, lot tracking, supplier, home location | `sku` |
| `inventory.csv` | Stock on hand by location, lot and status, with allocated and available | `warehouse` + `location` + `sku` + `lot_number` + `status` |
| `receipts.csv` | Receipts / POs / ASNs, one row per line | `receipt_number` |
| `orders.csv` | Outbound orders, one row per line, with customer and ship-to | `order_number` |
| `transactions.csv` | Audit trail of every stock movement (export only) | - |

**Download everything (.zip)** gives all the CSV files, `data.json` (the same rows as JSON, plus a manifest with the
export time and row counts) and `README.txt` (every column with its type). Each dataset can also be downloaded on its
own as CSV or JSON. Orders and receipts are the open ones by default; choose "All orders & receipts" to include
shipped, received, closed and cancelled ones.

Format rules:

- Business codes, not internal ids: a location is `DC1` + `A-01-01`, an item is its SKU.
- UTF-8 CSV with a header row (with a byte-order mark, so Excel opens it correctly), comma-separated.
- Dates `YYYY-MM-DD`, date-times ISO 8601 in UTC (`2026-12-30T21:17:39Z`), `true` / `false`, empty = no value.
- Orders and receipts repeat the header fields on every line row, the usual layout for WMS imports.

Not exported: users and passwords, API keys, integration endpoints and their secrets, Shopify connection settings,
the outbound message log, tasks, waves and allocations (these belong to how Dockyard runs the floor, and a new
system creates its own).

## Importing

Upload a CSV named like the export (`items.csv`, `inventory.csv`, ...), or choose the dataset for a file with
another name, or upload a whole export zip. Columns can be in any order; unknown columns are ignored (and listed),
and only the columns marked required are needed. **Check only** is on by default: the file is checked and the result
shows what would be created, updated or skipped, without saving anything. Untick it to import.

What an import does:

- **Warehouses, zones, locations, suppliers, items:** created, or updated when the code / SKU exists. Empty cells
  leave the current value alone.
- **Inventory:** each row sets the on-hand quantity for that location, SKU, lot and status. The difference is posted
  as an ADJUST transaction with reason code `IMPORT`, so the transaction history shows it. Stock not in the file is
  left alone. Lot-tracked items need a lot number; stock cannot go below what is allocated.
- **Receipts:** created with the number from the file when it is new (quantities already received are carried over).
- **Orders:** created as NEW with the number from the file when it is new, to be allocated and released in Dockyard.
  Allocated / picked / shipped quantities from the file are not loaded.
- Existing orders and receipts, and ones that are shipped, received, closed or cancelled in the file, are skipped.
- Dockyard's own numbering continues after imported numbers (import `ORD000500` and the next new order is
  `ORD000501`).
- The zip is loaded in dependency order: warehouses, zones, locations, suppliers, items, inventory, receipts, orders.
- Rows with errors are listed with file and row number and are not loaded; the other rows are.

Re-importing a Dockyard export into the same Dockyard changes nothing.

## API

The page uses these endpoints (Supervisor role, login token or API key):

| Method | Path | |
|---|---|---|
| GET | `/api/data/datasets?scope=open\|all` | Datasets, columns and row counts |
| GET | `/api/data/export/all.zip?scope=open\|all` | Everything |
| GET | `/api/data/export/{dataset}.csv` / `.json` | One dataset |
| POST | `/api/data/import` | Form fields `file`, optional `dataset`, `dry_run` (`true` / `false`) |

```bash
curl -H "X-API-Key: $WMS_KEY" -o export.zip "https://<dockyard>/api/data/export/all.zip?scope=all"
curl -H "X-API-Key: $WMS_KEY" -F file=@items.csv -F dry_run=true https://<dockyard>/api/data/import
```

## Full database backup

The export is for moving data between systems. To back up or move Dockyard itself (everything, including users and
settings), use the database backup: [SQL_SERVER.md](SQL_SERVER.md#backups) (SQL Server) or [DEPLOY.md](DEPLOY.md#backups) (PostgreSQL).

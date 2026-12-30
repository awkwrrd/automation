import { useRef, useState } from "react";
import { api } from "../api";
import { Card, DataTable, PageHeader, Pill, Select, fmtNum, useAction, useLoad } from "../components/ui";

type Column = { name: string; type: string; required: boolean; export_only: boolean; values: string[] | null; description: string };
type Dataset = { name: string; title: string; description: string; file: string; rows: number; scoped: boolean; importable: boolean; key: string[]; columns: Column[] };
type Result = { dataset: string; rows: number; created: number; updated: number; unchanged: number; skipped: number; errors: string[]; notes: string[] };
type ImportReply = { dry_run: boolean; results: Result[]; errors: number };

export default function DataTransfer() {
  const [scope, setScope] = useState("open");
  const [dataset, setDataset] = useState("");
  const [dryRun, setDryRun] = useState(true);
  const [reply, setReply] = useState<ImportReply | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const { busy, run } = useAction();
  const { data, loading, reload } = useLoad(() => api.get<Dataset[]>("/data/datasets", { scope }), [scope]);

  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:]/g, "").replace("T", "-");
  const dl = (path: string, name: string) => run(() => api.download(`${path}?scope=${scope}`, name));

  const onImport = async (f: File) => {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("dry_run", String(dryRun));
    if (dataset) fd.append("dataset", dataset);
    const r = await run(() => api.post<ImportReply>("/data/import", fd));
    if (r) { setReply(r); if (!r.dry_run) reload(); }
    if (fileRef.current) fileRef.current.value = "";
  };

  return (
    <>
      <PageHeader title="Export / Import Data" subtitle="Plain CSV and JSON files keyed by codes and SKUs, so any other system can read them" />

      <Card title="Export" actions={<>
        <Select value={scope} onChange={(e) => setScope(e.target.value)} options={[
          { value: "open", label: "Open orders & receipts only" }, { value: "all", label: "All orders & receipts (incl. history)" }]} />
        <button className="btn btn-primary" disabled={busy} onClick={() => dl("/data/export/all.zip", `dockyard-export-${stamp}.zip`)}>Download everything (.zip)</button>
      </>}>
        <p className="muted" style={{ marginTop: 0 }}>
          The zip holds one CSV per dataset, <b>data.json</b> with the same rows, and <b>README.txt</b> describing every column.
          Orders and receipts have one row per line with the order details repeated. Users, API keys and integration settings are not exported.
        </p>
      </Card>

      <Card pad={false}>
        <DataTable rows={data} loading={loading} rowKey={(d) => d.name} onRowClick={(d) => setOpen(open === d.name ? null : d.name)} columns={[
          { key: "title", header: "Data", render: (d) => <><b>{d.title}</b><div className="muted">{d.description}</div>
            {open === d.name && <div style={{ marginTop: 8, fontSize: 12.5 }}>
              {d.columns.map((c) => <div key={c.name}><code>{c.name}</code>{c.required && " *"} <span className="muted">
                {c.type}{c.export_only ? ", export only" : ""}{c.description ? ` - ${c.description}` : ""}{c.values && !c.description ? ` - one of ${c.values.join(", ")}` : ""}</span></div>)}
              <div className="muted" style={{ marginTop: 4 }}>* required on import. Matched on: {d.key.join(" + ") || "-"}</div>
            </div>} </> },
          { key: "file", header: "File", render: (d) => <code>{d.file}</code> },
          { key: "rows", header: "Rows", render: (d) => fmtNum(d.rows) },
          { key: "imp", header: "Import", render: (d) => d.importable ? <Pill value="YES" tone="ok" raw /> : <Pill value="export only" tone="muted" raw /> },
          { key: "dl", header: "", render: (d) => <span onClick={(e) => e.stopPropagation()} style={{ display: "flex", gap: 6 }}>
            <button className="btn btn-sm" disabled={busy} onClick={() => dl(`/data/export/${d.name}.csv`, d.file)}>CSV</button>
            <button className="btn btn-sm" disabled={busy} onClick={() => dl(`/data/export/${d.name}.json`, `${d.name}.json`)}>JSON</button>
          </span> },
        ]} />
      </Card>

      <Card title="Import" actions={<>
        <Select value={dataset} onChange={(e) => setDataset(e.target.value)} placeholder="Dataset from the file name"
          options={(data ?? []).filter((d) => d.importable).map((d) => ({ value: d.name, label: d.title }))} />
        <label style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} /> Check only (save nothing)
        </label>
        <button className={`btn ${dryRun ? "" : "btn-primary"}`} disabled={busy} onClick={() => fileRef.current?.click()}>
          {dryRun ? "Check a file…" : "Import a file…"}</button>
        <input ref={fileRef} type="file" accept=".csv,.zip,text/csv,application/zip" hidden onChange={(e) => e.target.files?.[0] && onImport(e.target.files[0])} />
      </>}>
        <p className="muted" style={{ marginTop: 0 }}>
          Load a CSV in the export's format (named like the export, e.g. <code>items.csv</code>, or pick the dataset), or a whole export zip.
          Warehouses, zones, locations, suppliers and items are created or updated by their code / SKU (empty cells leave values unchanged).
          Inventory rows set the on-hand quantity, posted as adjustments with reason IMPORT. Orders and receipts are created when their number is new;
          existing and closed ones are skipped, and imported orders start as NEW. Run a check first: it shows what would happen without saving anything.
        </p>
        {reply && <ImportReport reply={reply} />}
      </Card>
    </>
  );
}

function ImportReport({ reply }: { reply: ImportReply }) {
  return (
    <div style={{ marginTop: 12 }}>
      <div style={{ marginBottom: 8 }}>
        {reply.dry_run ? <Pill value="CHECK ONLY - NOTHING SAVED" tone="info" raw /> : <Pill value="IMPORTED" tone="ok" raw />}{" "}
        {reply.errors > 0 ? <Pill value={`${reply.errors} row(s) with errors`} tone="bad" raw /> : <Pill value="no errors" tone="ok" raw />}
        {reply.errors > 0 && !reply.dry_run && <span className="muted"> Rows with errors were not loaded; the others were.</span>}
      </div>
      <table className="grid">
        <thead><tr><th>Data</th><th>Rows</th><th>Created</th><th>Updated</th><th>Unchanged</th><th>Skipped</th><th>Errors</th></tr></thead>
        <tbody>{reply.results.map((r) => <tr key={r.dataset}>
          <td><b>{r.dataset}</b></td><td>{r.rows}</td><td>{r.created}</td><td>{r.updated}</td><td>{r.unchanged}</td><td>{r.skipped}</td>
          <td>{r.errors.length || ""}</td></tr>)}</tbody>
      </table>
      {reply.results.flatMap((r) => r.errors).length > 0 && <div className="error-box" style={{ marginTop: 10 }}>
        {reply.results.flatMap((r) => r.errors).slice(0, 200).map((e, i) => <div key={i}>{e}</div>)}</div>}
      {reply.results.flatMap((r) => r.notes).length > 0 && <div className="muted" style={{ marginTop: 10, fontSize: 12.5 }}>
        {reply.results.flatMap((r) => r.notes).slice(0, 200).map((e, i) => <div key={i}>{e}</div>)}</div>}
    </div>
  );
}

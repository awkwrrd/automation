"""Export / import of WMS data in system-neutral CSV / JSON files (see services/data_transfer.py)."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require_role
from ..models import Role, User
from ..services import data_transfer as svc

router = APIRouter(prefix="/data", tags=["data export / import"])
supervisor = require_role(Role.SUPERVISOR)

Scope = Literal["open", "all"]


@router.get("/datasets")
def datasets(scope: Scope = "open", db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    """What can be exported / imported, with columns and current row counts."""
    n = svc.counts(db, scope)
    return [{"name": d.name, "title": d.title, "description": d.doc, "file": d.filename, "rows": n[d.name],
             "scoped": d.scoped, "importable": d.load is not None, "key": d.key,
             "columns": [{"name": c.name, "type": c.kind, "required": c.required, "export_only": c.export_only,
                          "values": list(c.enum) if c.enum else None, "description": c.doc} for c in d.columns]}
            for d in svc.DATASETS.values()]


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")


@router.get("/export/all.zip")
def export_all(scope: Scope = "open", db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    """Every dataset as CSV, plus data.json (same rows) and README.txt (column descriptions), in one zip."""
    return Response(svc.zip_bytes(db, scope), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename=dockyard-export-{_stamp()}.zip"})


@router.get("/export/{dataset}.csv")
def export_csv(dataset: str, scope: Scope = "open", db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    return Response(svc.csv_bytes(db, dataset, scope), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={dataset}.csv"})


@router.get("/export/{dataset}.json")
def export_json(dataset: str, scope: Scope = "open", db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    ds = svc.get_dataset(dataset)
    return [{c.name: svc.to_json(r.get(c.name)) for c in ds.columns} for r in ds.rows(db, scope)]


@router.post("/import")
async def import_data(file: UploadFile = File(...), dataset: str | None = Form(None), dry_run: bool = Form(False),
                      db: Session = Depends(get_db, scope="function"), user: User = Depends(supervisor)):
    """Load a CSV (named like the export, e.g. items.csv, or with `dataset` set) or a zip of them.

    Master data is created or updated by code / SKU; inventory rows set the on-hand quantity (ADJUST transactions,
    reason IMPORT); orders and receipts are created when their number is new. With `dry_run` nothing is saved:
    the result shows what would happen."""
    files = svc.files_from_upload(file.filename or "", await file.read(), dataset or None)
    results = svc.import_files(db, files, user.username)
    if dry_run:
        db.rollback()
    else:
        db.commit()  # commit before answering, so the caller sees the data straight away
    return {"dry_run": dry_run, "results": [r.__dict__ for r in results],
            "errors": sum(len(r.errors) for r in results)}

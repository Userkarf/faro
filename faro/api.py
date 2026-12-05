"""API HTTP + a interface web (pasta web/)."""
from __future__ import annotations

import statistics
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db
from .config import ROOT, settings
from .links import STORE_LABELS
from .pipeline import run_analysis
from .pricing import judge

WEB = ROOT / "web"

# As ofertas anteriores do mesmo produto, como o pricing.judge() enxerga: tudo
# que foi postado até esta oferta, sem contar ela mesma.
_PAST = ("SELECT {} FROM offers x WHERE x.product_id = o.product_id"
         " AND x.id <> o.id AND x.posted_at <= o.posted_at")
# "menor preço" decidido no banco, e não depois de paginar: filtrar em Python
# faria a página pular ofertas que o LIMIT já tinha deixado de fora.
LOWEST = (f" AND ({_PAST.format('COUNT(*)')}) >= ?"
          f" AND o.price <= ({_PAST.format('MIN(x.price)')}) * 1.005")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield


app = FastAPI(title="Faro", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)


def _offer_out(conn, o: dict) -> dict:
    past = conn.execute(
        "SELECT price, posted_at FROM offers WHERE product_id = ? AND id <> ? AND posted_at <= ? ORDER BY posted_at",
        (o["product_id"], o["id"], o["posted_at"])).fetchall()
    v = judge(o["price"], [(r["price"], r["posted_at"]) for r in past])
    o["verdict"] = v.dict()
    o["store_label"] = STORE_LABELS.get(o.get("store") or "", (o.get("store") or "").title() or None)
    return o


@app.get("/api/status")
def status() -> dict:
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
    return {"llm": settings.llm_enabled, "bot": settings.bot_enabled,
            "extract": settings.extract_backend,
            "channels": settings.channels, "offers": n}


@app.get("/api/feed")
def feed(filter: str = "all", q: str = "", before: str | None = None, limit: int = 40) -> dict:
    limit = max(1, min(limit, 100))
    sql = """SELECT o.*, p.name, p.brand, p.model, p.category,
                    EXISTS(SELECT 1 FROM offer_wishes w WHERE w.offer_id = o.id) AS wished
             FROM offers o JOIN products p ON p.id = o.product_id WHERE 1=1"""
    args: list = []
    if q:
        sql += " AND (p.name LIKE ? OR p.model LIKE ? OR p.category LIKE ?)"
        args += [f"%{q}%"] * 3
    if before:
        sql += " AND o.posted_at < ?"
        args.append(before)
    if filter == "wished":
        sql += " AND EXISTS(SELECT 1 FROM offer_wishes w WHERE w.offer_id = o.id)"
    if filter == "lows":
        sql += LOWEST
        args.append(settings.min_history)
    sql += " ORDER BY o.posted_at DESC, o.id DESC LIMIT ?"
    args.append(limit + 1)

    with db.session() as conn:
        items = [_offer_out(conn, o) for o in db.rows(conn.execute(sql, args).fetchall())]
    more = len(items) > limit
    items = items[:limit]
    return {"items": items, "next": items[-1]["posted_at"] if more and items else None}


@app.get("/api/products/{pid}")
def product(pid: int) -> dict:
    with db.session() as conn:
        p = db.row(conn.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone())
        if not p:
            raise HTTPException(404, "Produto não encontrado")
        offers = [_offer_out(conn, o) for o in db.rows(conn.execute(
            "SELECT * FROM offers WHERE product_id = ? ORDER BY posted_at DESC", (pid,)).fetchall())]
    latest_by_store: dict[str, dict] = {}
    for o in offers:
        latest_by_store.setdefault(o.get("store") or "?", o)
    prices = [o["price"] for o in offers]
    stats = None
    if prices:
        lo = min(offers, key=lambda o: (o["price"], o["posted_at"]))
        stats = {"min": lo["price"], "min_at": lo["posted_at"], "min_store": lo["store_label"],
                 "median": statistics.median(prices), "count": len(prices)}
    return {"product": p, "offers": offers,
            "stores": sorted(latest_by_store.values(), key=lambda o: o["price"]),
            "stats": stats}


@app.post("/api/products/{pid}/analyze")
async def analyze_product(pid: int) -> dict:
    if not settings.llm_enabled:
        raise HTTPException(400, "Adicione ANTHROPIC_API_KEY ao .env para gerar análises.")
    try:
        return await run_analysis(pid)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc


class WishIn(BaseModel):
    query: str = Field(min_length=2, max_length=200)
    max_price: float | None = Field(default=None, gt=0)


@app.get("/api/wishes")
def wishes() -> list[dict]:
    with db.session() as conn:
        return db.rows(conn.execute(
            """SELECT w.*, (SELECT COUNT(*) FROM offer_wishes ow WHERE ow.wish_id = w.id) AS matches
               FROM wishes w WHERE active = 1 ORDER BY created_at DESC""").fetchall())


@app.post("/api/wishes", status_code=201)
def add_wish(w: WishIn) -> dict:
    with db.session() as conn:
        wid = conn.execute("INSERT INTO wishes (query, max_price) VALUES (?, ?)",
                           (w.query.strip(), w.max_price)).lastrowid
        return db.row(conn.execute("SELECT *, 0 AS matches FROM wishes WHERE id = ?", (wid,)).fetchone())


@app.delete("/api/wishes/{wid}", status_code=204)
def delete_wish(wid: int) -> None:
    with db.session() as conn:
        conn.execute("UPDATE wishes SET active = 0 WHERE id = ?", (wid,))


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(WEB) / "index.html")

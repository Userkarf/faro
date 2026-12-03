"""O preço é bom? Compara a oferta com tudo que o grupo já postou do produto."""
from __future__ import annotations

import sqlite3
import statistics
from dataclasses import asdict, dataclass

from .config import settings


@dataclass
class Verdict:
    level: str            # menor | bom | normal | alto | novo
    label: str            # frase curta para a UI e o alerta
    min: float | None
    median: float | None
    count: int
    min_at: str | None

    def dict(self) -> dict:
        return asdict(self)


def brl(v: float | None) -> str:
    if v is None:
        return "—"
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"


def history(conn: sqlite3.Connection, product_id: int, before_offer: int | None = None):
    q = "SELECT price, posted_at FROM offers WHERE product_id = ?"
    args: list = [product_id]
    if before_offer is not None:
        q += " AND id <> ? AND posted_at <= (SELECT posted_at FROM offers WHERE id = ?)"
        args += [before_offer, before_offer]
    return conn.execute(q + " ORDER BY posted_at", args).fetchall()


def judge(price: float, past: list[tuple[float, str]]) -> Verdict:
    """past = ofertas ANTERIORES a esta (preço, data)."""
    if len(past) < settings.min_history:
        return Verdict("novo", "Pouco histórico ainda", None, None, len(past), None)
    prices = sorted(p for p, _ in past)
    lo = prices[0]
    lo_at = next(d for p, d in past if p == lo)
    med = statistics.median(prices)
    q1 = prices[max(0, int(len(prices) * 0.25) - 1)]
    if price < lo * 0.995:
        return Verdict("menor", f"Menor preço já visto, antes {brl(lo)}", lo, med, len(past), lo_at)
    if price <= lo * 1.005:
        return Verdict("menor", "Igual ao menor preço já visto", lo, med, len(past), lo_at)
    if price <= q1:
        return Verdict("bom", f"Abaixo da maioria, mínimo {brl(lo)}", lo, med, len(past), lo_at)
    if price <= med:
        return Verdict("normal", f"Preço comum, mínimo {brl(lo)}", lo, med, len(past), lo_at)
    return Verdict("alto", f"Acima do comum, mínimo {brl(lo)}", lo, med, len(past), lo_at)


def judge_offer(conn: sqlite3.Connection, offer_id: int) -> Verdict:
    o = conn.execute("SELECT product_id, price FROM offers WHERE id = ?", (offer_id,)).fetchone()
    past = [(r["price"], r["posted_at"]) for r in history(conn, o["product_id"], before_offer=offer_id)]
    return judge(o["price"], past)

"""SQLite: um produto tem várias ofertas (uma por loja, por mensagem).

Tabelas:
  messages       mensagem crua do grupo (permite reprocessar depois)
  products       o produto em si (marca + modelo)
  product_links  ids de loja que já apontaram para um produto (ASIN, MLB...)
  offers         cada vez que o produto apareceu com um preço
  wishes         a sua lista de desejos, em linguagem natural
  alerts         o que já foi avisado, para não repetir
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import settings

# Caminho do banco. O modo demo troca por outro arquivo para não misturar dados.
DB_PATH = settings.db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    chat_id     TEXT NOT NULL,
    message_id  INTEGER NOT NULL,
    posted_at   TEXT NOT NULL,
    text        TEXT NOT NULL,
    processed   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, message_id)
);

CREATE TABLE IF NOT EXISTS products (
    id           INTEGER PRIMARY KEY,
    key          TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    brand        TEXT,
    model        TEXT,
    category     TEXT,
    specs        TEXT NOT NULL DEFAULT '[]',
    insight      TEXT,
    insight_at   TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS product_links (
    store_key   TEXT PRIMARY KEY,
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS offers (
    id          INTEGER PRIMARY KEY,
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    chat_id     TEXT NOT NULL,
    message_id  INTEGER NOT NULL,
    store       TEXT,
    price       REAL NOT NULL,
    list_price  REAL,
    coupon      TEXT,
    url         TEXT,
    kind        TEXT NOT NULL DEFAULT 'normal',
    posted_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS offers_product ON offers(product_id, posted_at);
CREATE INDEX IF NOT EXISTS offers_posted ON offers(posted_at);
-- Uma mensagem costuma anunciar o mesmo produto em várias lojas, ou na mesma
-- loja com e sem cupom: o que não pode repetir é loja e preço iguais. COALESCE
-- porque, para o SQLite, dois NULL são valores diferentes.
CREATE UNIQUE INDEX IF NOT EXISTS offers_once
    ON offers(chat_id, message_id, product_id, COALESCE(store, ''), price);

CREATE TABLE IF NOT EXISTS wishes (
    id            INTEGER PRIMARY KEY,
    query         TEXT NOT NULL,
    max_price     REAL,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    -- Quando o histórico dos grupos já foi varrido com este termo. Nulo = o
    -- coletor ainda tem esse trabalho para fazer.
    caught_up_at  TEXT
);

CREATE TABLE IF NOT EXISTS offer_wishes (
    offer_id  INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
    wish_id   INTEGER NOT NULL REFERENCES wishes(id) ON DELETE CASCADE,
    PRIMARY KEY (offer_id, wish_id)
);

CREATE TABLE IF NOT EXISTS alerts (
    offer_id  INTEGER PRIMARY KEY REFERENCES offers(id) ON DELETE CASCADE,
    sent_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # coletor e API leem/escrevem juntos
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# Coluna que foi aparecendo depois: CREATE TABLE IF NOT EXISTS não mexe em
# tabela que já existe, então banco antigo precisa do ALTER.
MIGRACOES = [("wishes", "caught_up_at", "TEXT")]


def init(path: str | None = None) -> None:
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        for tabela, coluna, tipo in MIGRACOES:
            tem = any(r["name"] == coluna for r in conn.execute(f"PRAGMA table_info({tabela})"))
            if not tem:
                conn.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")
                print(f"[banco] coluna {tabela}.{coluna} criada")


@contextmanager
def session(path: str | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    for k in ("specs", "insight"):
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except json.JSONDecodeError:
                pass
    return d


def rows(rs: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [row(r) for r in rs]  # type: ignore[misc]

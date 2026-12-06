"""O caminho de uma mensagem: salvar, extrair, ligar ao produto, julgar, alertar."""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import unicodedata

import httpx

from . import db
from .analyze import analyze
from .config import settings
from .extract import Item, extract
from .links import expand, find_urls, store_key, store_of
from .notify import compose, send
from .pricing import Verdict, judge_offer


# asyncio so guarda uma referencia fraca para as tasks que estao rodando: sem
# segurar a nossa aqui, o coletor de lixo pode matar a analise no meio.
_analyses: set[asyncio.Task] = set()


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def product_key(item: Item) -> str:
    if item.model:
        model = re.sub(r"[^a-z0-9]", "", item.model.lower())
        return f"m:{slug(item.brand or '')}:{model}"
    return f"n:{slug(item.name)[:80]}"


def resolve_product(conn: sqlite3.Connection, item: Item, skey: str | None) -> int:
    if skey:
        hit = conn.execute("SELECT product_id FROM product_links WHERE store_key = ?", (skey,)).fetchone()
        if hit:
            return hit["product_id"]
    key = product_key(item)
    hit = conn.execute("SELECT id, specs FROM products WHERE key = ?", (key,)).fetchone()
    if hit:
        pid = hit["id"]
        # Junta especificações novas que outra mensagem trouxe.
        old = json.loads(hit["specs"] or "[]")
        merged = old + [s for s in item.specs if s not in old]
        if merged != old:
            conn.execute("UPDATE products SET specs = ? WHERE id = ?", (json.dumps(merged[:12], ensure_ascii=False), pid))
    else:
        pid = conn.execute(
            "INSERT INTO products (key, name, brand, model, category, specs) VALUES (?,?,?,?,?,?)",
            (key, item.name, item.brand, item.model, item.category,
             json.dumps(item.specs, ensure_ascii=False)),
        ).lastrowid
    if skey:
        conn.execute("INSERT OR IGNORE INTO product_links (store_key, product_id) VALUES (?,?)", (skey, pid))
    return pid


def should_alert(offer: dict, level: str, wishes: list[dict]) -> bool:
    if offer["kind"] == "bug" and settings.alert_on_bugs:
        return True
    if not wishes:
        return False
    # O preço máximo do desejo diz quanto você quer pagar, não o que vale saber:
    # o menor preço já visto do produto avisa mesmo acima do limite.
    if level == "menor":
        return True
    for w in wishes:
        if w.get("max_price"):
            if offer["price"] <= w["max_price"]:
                return True
        elif level in {"bom", "novo"}:
            return True
    return False


def should_analyze(offer: dict, verdict: Verdict, wishes: list[dict]) -> bool:
    """A análise é a parte cara: pesquisa na web e usa o modelo grande.

    Sozinha ela só se justifica para o que eu quero comprar. Fora da lista de
    desejos, o produto precisa ser uma oportunidade de verdade: bug de preço, ou
    um preço bem abaixo do menor que o grupo já postou. Para o resto existe o
    botão "Analisar produto" na interface, que eu aperto quando quiser.
    """
    if wishes:
        return True
    if offer["kind"] == "bug":
        return True
    if verdict.level == "menor" and verdict.min:
        return offer["price"] <= verdict.min * (1 - settings.analyze_drop)
    return False


async def process_message(chat_id: str, message_id: int, posted_at: str, text: str,
                          alert: bool = True, http: httpx.AsyncClient | None = None) -> list[int]:
    """Devolve os ids das ofertas criadas."""
    with db.session() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO messages (chat_id, message_id, posted_at, text) VALUES (?,?,?,?)",
            (chat_id, message_id, posted_at, text))
        done = conn.execute("SELECT processed FROM messages WHERE chat_id=? AND message_id=?",
                            (chat_id, message_id)).fetchone()["processed"]
        if done:
            return []
        wishes = db.rows(conn.execute("SELECT id, query, max_price FROM wishes WHERE active = 1").fetchall())

    items = await extract(text, wishes)
    urls = find_urls(text)
    created: list[tuple[int, int, Item]] = []

    with db.session() as conn:
        for i, item in enumerate(items):
            url = item.url or (urls[i] if i < len(urls) else (urls[0] if urls else None))
            if url:
                url = await expand(url, http)
            store = store_of(url) if url else None
            store = store or (slug(item.store) if item.store else None)
            pid = resolve_product(conn, item, store_key(url) if url else None)
            cur = conn.execute(
                """INSERT OR IGNORE INTO offers
                   (product_id, chat_id, message_id, store, price, list_price, coupon, url, kind, posted_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (pid, chat_id, message_id, store, item.price, item.list_price, item.coupon,
                 url, item.kind, posted_at))
            if cur.rowcount:
                oid = cur.lastrowid
                valid = {w["id"] for w in wishes}
                for wid in item.matched_wishes:
                    if wid in valid:
                        conn.execute("INSERT OR IGNORE INTO offer_wishes VALUES (?,?)", (oid, wid))
                created.append((oid, pid, item))
        conn.execute("UPDATE messages SET processed = 1 WHERE chat_id=? AND message_id=?", (chat_id, message_id))

    if alert:
        for oid, pid, item in created:
            await maybe_alert(oid, pid, item, wishes)
    return [oid for oid, _, _ in created]


async def maybe_alert(offer_id: int, product_id: int, item: Item, wishes: list[dict]) -> None:
    with db.session() as conn:
        offer = db.row(conn.execute("SELECT * FROM offers WHERE id = ?", (offer_id,)).fetchone())
        product = db.row(conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone())
        verdict = judge_offer(conn, offer_id)
        matched = [w for w in wishes if w["id"] in item.matched_wishes]
        if not should_alert(offer, verdict.level, matched):
            return
        if conn.execute("SELECT 1 FROM alerts WHERE offer_id = ?", (offer_id,)).fetchone():
            return
        conn.execute("INSERT INTO alerts (offer_id) VALUES (?)", (offer_id,))
    text, kb = compose(product, offer, verdict, matched)
    await send(text, kb)  # o alerta sai primeiro; a análise vem depois, sem atrasar
    if (settings.auto_analyze and settings.llm_enabled and not product.get("insight")
            and should_analyze(offer, verdict, matched)):
        task = asyncio.create_task(run_analysis(product_id))
        _analyses.add(task)
        task.add_done_callback(_analyses.discard)


async def reprocess(limit: int | None = None) -> int:
    """Lê de novo as mensagens que já estão no banco, com o extrator de hoje.

    É o par da decisão de guardar a mensagem crua: trocar de modelo ou melhorar
    o prompt não obriga a coletar tudo de novo no Telegram.

    As ofertas das mensagens relidas são apagadas antes, senão a extração nova
    conviveria com a antiga. Isso leva junto, por cascata, os vínculos com
    desejos e o registro de alerta já enviado. Os produtos ficam, porque é neles
    que mora a análise. E nada alerta: isto é releitura de histórico.
    """
    with db.session() as conn:
        rows = db.rows(conn.execute(
            "SELECT chat_id, message_id, posted_at, text FROM messages"
            " ORDER BY posted_at DESC, message_id DESC LIMIT ?",
            (limit if limit else -1,)).fetchall())  # LIMIT -1 no SQLite é "sem limite"
    # Do mais antigo para o mais novo: o veredito de cada oferta só pode enxergar
    # o que veio antes dela.
    msgs = list(reversed(rows))
    if not msgs:
        print("Nenhuma mensagem guardada para reprocessar.")
        return 0

    with db.session() as conn:
        for m in msgs:
            conn.execute("DELETE FROM offers WHERE chat_id = ? AND message_id = ?",
                         (m["chat_id"], m["message_id"]))
            conn.execute("UPDATE messages SET processed = 0 WHERE chat_id = ? AND message_id = ?",
                         (m["chat_id"], m["message_id"]))
        # Produto que ficou sem nenhuma oferta é lixo da extração antiga, e
        # apagá-lo agora é o que faz a releitura se curar: por cascata vai
        # embora o vínculo em product_links. Sem isso, um id de loja lido
        # errado continuaria atraindo os produtos novos para o produto errado.
        conn.execute("DELETE FROM products WHERE id NOT IN (SELECT product_id FROM offers)")

    http = httpx.AsyncClient(follow_redirects=True, timeout=6)
    total = 0
    try:
        for i, m in enumerate(msgs, 1):
            try:
                ids = await process_message(m["chat_id"], m["message_id"], m["posted_at"],
                                            m["text"], alert=False, http=http)
                total += len(ids)
            except Exception as exc:
                print(f"[erro] mensagem {m['message_id']}: {exc!r}")
            if i % 100 == 0:
                print(f"{i}/{len(msgs)} mensagens, {total} ofertas até agora")
    finally:
        await http.aclose()
    print(f"Pronto: {len(msgs)} mensagens relidas, {total} ofertas.")
    return total


async def run_analysis(product_id: int) -> dict:
    with db.session() as conn:
        product = db.row(conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone())
        offers = db.rows(conn.execute("SELECT * FROM offers WHERE product_id = ?", (product_id,)).fetchall())
    result = await analyze(product, offers)
    with db.session() as conn:
        conn.execute("UPDATE products SET insight = ?, insight_at = datetime('now') WHERE id = ?",
                     (json.dumps(result, ensure_ascii=False), product_id))
    return result

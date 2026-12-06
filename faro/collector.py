"""Leitura dos grupos com a sua conta do Telegram (Telethon).

live      escuta mensagens novas em tempo real e alerta
backfill  percorre o histórico do grupo para montar a base de preços (sem alertar)
"""
from __future__ import annotations

import asyncio
import datetime as dt

import httpx
from telethon import TelegramClient, events

from .config import settings
from .pipeline import process_message


def make_client() -> TelegramClient:
    if not settings.api_id or not settings.api_hash:
        raise SystemExit("Configure TELEGRAM_API_ID e TELEGRAM_API_HASH no .env (my.telegram.org).")
    if not settings.channels:
        raise SystemExit("Configure TELEGRAM_CHANNELS no .env (ex.: @grupo1,@grupo2).")
    return TelegramClient(settings.session, settings.api_id, settings.api_hash)


def _chat_key(chat_id: int) -> str:
    return str(chat_id)


async def live(client: TelegramClient) -> None:
    http = httpx.AsyncClient(follow_redirects=True, timeout=6)

    @client.on(events.NewMessage(chats=settings.channels))
    async def on_message(event):  # noqa: ANN001
        msg = event.message
        text = msg.message or ""
        if not text:
            return
        try:
            await process_message(_chat_key(event.chat_id), msg.id, msg.date.isoformat(), text, alert=True, http=http)
        except Exception as exc:  # uma mensagem ruim não pode derrubar o coletor
            print(f"[erro] mensagem {msg.id}: {exc!r}")

    print(f"Escutando {', '.join(settings.channels)}")
    await client.run_until_disconnected()


async def backfill(client: TelegramClient, limit: int | None, dias: int | None = None,
                   concurrency: int = 4) -> None:
    """Percorre o histórico dos grupos e extrai as ofertas, sem alertar.

    `dias` recorta uma janela a partir de hoje, e é o que torna isso viável: os
    grupos somam mais de 650 mil mensagens, e a extração local leva ~1,6 s em
    cada uma que parece oferta. Para saber o menor preço já visto de um produto,
    alguns meses bastam — preço de um ano atrás não é mais comparável.
    """
    desde = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=dias)) if dias else None
    http = httpx.AsyncClient(follow_redirects=True, timeout=6)
    sem = asyncio.Semaphore(concurrency)
    total = 0

    async def handle(chat_id: str, msg) -> None:  # noqa: ANN001
        nonlocal total
        async with sem:
            try:
                ids = await process_message(chat_id, msg.id, msg.date.isoformat(), msg.message, alert=False, http=http)
                total += len(ids)
            except Exception as exc:
                print(f"[erro] mensagem {msg.id}: {exc!r}")

    for ch in settings.channels:
        entity = await client.get_entity(ch)
        chat_id = _chat_key((await client.get_peer_id(entity)))
        tasks = []
        # reverse=True: do mais antigo para o mais novo, assim o veredito de cada
        # oferta só enxerga o que veio antes dela.
        # reverse: do mais antigo para o mais novo, e com `desde` o Telegram
        # já começa na data do corte em vez de nos trazer tudo.
        async for msg in client.iter_messages(entity, limit=limit, offset_date=desde,
                                              reverse=limit is None or desde is not None):
            if msg.message:
                tasks.append(asyncio.create_task(handle(chat_id, msg)))
            if len(tasks) >= 200:
                await asyncio.gather(*tasks)
                tasks.clear()
                print(f"{ch}: {total} ofertas até agora")
        await asyncio.gather(*tasks)
    await http.aclose()
    print(f"Pronto: {total} ofertas salvas.")

"""Linha de comando.

  python -m faro login            primeiro acesso ao Telegram (pede código no celular)
  python -m faro backfill [-d N]  importa o histórico dos grupos (-d: últimos N dias)
  python -m faro reprocess [-n N] relê o que já está no banco com o extrator de hoje
  python -m faro catchup [-d N]   busca no histórico os termos dos seus desejos
  python -m faro run              coletor ao vivo + interface web, num processo só
  python -m faro serve            só a interface web
  python -m faro demo             banco de exemplo para ver a interface sem Telegram
"""
from __future__ import annotations

import argparse
import asyncio
import sys

import uvicorn

from . import db
from .config import settings


async def _run_all() -> None:
    from .api import app
    from .collector import live, make_client

    from .collector import watch_wishes

    client = make_client()
    await client.start()
    server = uvicorn.Server(uvicorn.Config(app, host=settings.host, port=settings.port, log_level="warning"))
    print(f"Interface em http://{settings.host}:{settings.port}")
    # watch_wishes junto: desejo cadastrado na interface já sai procurando o
    # próprio histórico, sem o Sérgio ter que rodar nada na mão.
    await asyncio.gather(server.serve(), live(client), watch_wishes(client))


async def _login() -> None:
    from .collector import make_client

    client = make_client()
    await client.start()
    me = await client.get_me()
    print(f"Conectado como {me.first_name}. Sessão salva em {settings.session}.session")
    await client.disconnect()


async def _backfill(limit: int | None, dias: int | None) -> None:
    from .collector import backfill, make_client

    client = make_client()
    await client.start()
    await backfill(client, limit, dias)
    await client.disconnect()


async def _catchup(termo: str | None, dias: int | None) -> None:
    from .collector import catch_up, make_client, pendentes

    alvos = [{"id": 0, "query": termo}] if termo else pendentes()
    if not alvos:
        print("Nenhum desejo esperando histórico. Cadastre um na interface, ou passe o termo.")
        return
    client = make_client()
    await client.start()
    for w in alvos:
        await catch_up(client, w, dias)
    await client.disconnect()


async def _reprocess(limit: int | None) -> None:
    from .pipeline import reprocess

    await reprocess(limit)


def main() -> None:
    # Saída linha a linha: com o log redirecionado para arquivo o Python
    # acumula em bloco, e num trabalho de uma hora o arquivo fica vazio
    # enquanto tudo acontece. Aqui no topo vale para todo print do programa.
    sys.stdout.reconfigure(line_buffering=True)

    ap = argparse.ArgumentParser(prog="faro")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    b = sub.add_parser("backfill")
    b.add_argument("-n", "--limit", type=int, default=None, help="só as N mensagens mais recentes de cada grupo")
    b.add_argument("-d", "--dias", type=int, default=None, help="só as mensagens dos últimos N dias")
    r = sub.add_parser("reprocess", help="relê as mensagens guardadas: apaga as ofertas delas e extrai de novo")
    r.add_argument("-n", "--limit", type=int, default=None, help="só as N mensagens mais recentes")
    cu = sub.add_parser("catchup", help="varre o histórico dos grupos com os termos dos desejos")
    cu.add_argument("termo", nargs="?", default=None, help="busca este termo em vez dos desejos")
    cu.add_argument("-d", "--dias", type=int, default=None, help=f"janela em dias (padrão {settings.catchup_days})")
    sub.add_parser("run")
    sub.add_parser("serve")
    sub.add_parser("demo")
    args = ap.parse_args()

    db.init()
    if args.cmd == "login":
        asyncio.run(_login())
    elif args.cmd == "backfill":
        asyncio.run(_backfill(args.limit, args.dias))
    elif args.cmd == "reprocess":
        asyncio.run(_reprocess(args.limit))
    elif args.cmd == "catchup":
        asyncio.run(_catchup(args.termo, args.dias))
    elif args.cmd == "run":
        asyncio.run(_run_all())
    elif args.cmd == "serve":
        from .api import app
        print(f"Interface em http://{settings.host}:{settings.port}")
        uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")
    elif args.cmd == "demo":
        from .demo import seed
        asyncio.run(seed())


if __name__ == "__main__":
    main()

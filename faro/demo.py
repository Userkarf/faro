"""Banco de exemplo para ver a interface sem Telegram nem chave de API.

Os preços são inventados. Grava em data/demo.db e sobe a interface.
"""
from __future__ import annotations

import json
import os
import random
from datetime import datetime, timedelta, timezone

from . import db
from .config import ROOT, settings
from .extract import Item
from .pipeline import resolve_product

NOW = datetime.now(timezone.utc).replace(microsecond=0)

PRODUCTS = [
    dict(item=Item(name="Monitor LG UltraGear 27\" QHD IPS 165 Hz", brand="LG", model="27GR75Q-B",
                   category="monitor", specs=["27 polegadas", "2560x1440", "IPS", "165 Hz", "1 ms", "HDR10"], price=0),
         stores={"amazon": "B0C3W8Z7QK", "kabum": "461254", "mercadolivre": "MLB3456789012"},
         base=1450, spread=150, n=16, last=(1149.0, "amazon", "relampago", 0.4), wish=1),
    dict(item=Item(name="Microfone Fifine AmpliGame AM8 USB/XLR", brand="Fifine", model="AM8",
                   category="microfone", specs=["dinâmico", "USB e XLR", "cardioide", "RGB"], price=0),
         stores={"amazon": "B0BX4SZ2Q1", "mercadolivre": "MLB3011223344"},
         base=289, spread=30, n=12, last=(229.9, "amazon", "normal", 2.5), wish=2),
    dict(item=Item(name="SSD Kingston NV2 1 TB NVMe", brand="Kingston", model="SNV2S/1000G",
                   category="ssd", specs=["1 TB", "NVMe PCIe 4.0", "M.2 2280"], price=0),
         stores={"kabum": "380425", "amazon": "B0BBWH1R8H"},
         base=389, spread=35, n=14, last=(199.0, "kabum", "bug", 1.2), wish=None),
    dict(item=Item(name="Monitor AOC 24G2 24\" IPS 144 Hz", brand="AOC", model="24G2",
                   category="monitor", specs=["24 polegadas", "1920x1080", "IPS", "144 Hz"], price=0),
         stores={"kabum": "112948", "amazon": "B07XVQ9VSK"},
         base=869, spread=60, n=10, last=(879.0, "kabum", "normal", 5), wish=None),
    dict(item=Item(name="Microfone HyperX SoloCast USB", brand="HyperX", model="SoloCast",
                   category="microfone", specs=["condensador", "USB-C", "cardioide"], price=0),
         stores={"amazon": "B08QH6HRVL"},
         base=279, spread=25, n=8, last=(319.0, "amazon", "normal", 7), wish=2),
    dict(item=Item(name="Cadeira de escritório ergonômica com apoio lombar", brand=None, model=None,
                   category="cadeira", specs=["tela mesh", "apoio lombar"], price=0),
         stores={"mercadolivre": "MLB2223334445"},
         base=0, spread=0, n=0, last=(689.0, "mercadolivre", "normal", 9), wish=None),
    dict(item=Item(name="Fone Edifier W820NB Plus", brand="Edifier", model="W820NB Plus",
                   category="fone", specs=["Bluetooth 5.2", "ANC", "LDAC"], price=0),
         stores={"amazon": "B0B8NBVT7J", "aliexpress": "1005004851"},
         base=329, spread=30, n=9, last=(299.0, "aliexpress", "normal", 14), wish=None),
]

WISHES = [
    (1, "Monitor 27 polegadas, 1440p, IPS, 144 Hz ou mais", 1300.0),
    (2, "Microfone USB para chamadas e live", 300.0),
]

URL = {
    "amazon": "https://www.amazon.com.br/dp/{}",
    "kabum": "https://www.kabum.com.br/produto/{}",
    "mercadolivre": "https://produto.mercadolivre.com.br/{}",
    "aliexpress": "https://pt.aliexpress.com/item/{}.html",
}

INSIGHT = {
    "resumo": "Texto de exemplo do modo demo. Com a chave da Claude API, este espaço traz a análise real do modelo, com base em reviews pesquisados na hora.",
    "pros": [
        "IPS mantém as cores fiéis mesmo olhando de lado, bom para quem também edita foto ou vídeo",
        "1440p em 27 polegadas deixa texto nítido sem precisar de escala no Windows",
        "165 Hz deixa o movimento em jogos bem mais fluido que 60 Hz",
    ],
    "contras": [
        "Contraste típico de IPS: pretos parecem cinza escuro em quarto apagado",
        "HDR10 nesse brilho é só nominal, não espere efeito de HDR de verdade",
    ],
    "para_quem": "Quem joga e trabalha no mesmo monitor e quer nitidez maior que 1080p.",
    "evite_se": "Você joga principalmente no escuro ou quer HDR de verdade. Aí um painel VA ou OLED atende melhor.",
    "reputacao": "No modo demo não há pesquisa. Rode a análise com sua chave para ver o que compradores relatam.",
    "veredito": "vale",
    "fontes": [],
    "gerado_em": NOW.isoformat(),
}


async def seed() -> None:
    path = str(ROOT / "data" / "demo.db")
    if os.path.exists(path):
        os.remove(path)
    db.DB_PATH = path
    db.init()
    rnd = random.Random(7)
    with db.session() as conn:
        for wid, q, mx in WISHES:
            conn.execute("INSERT INTO wishes (id, query, max_price, created_at) VALUES (?,?,?,datetime('now','-30 days'))", (wid, q, mx))
        msg = 1000
        for spec in PRODUCTS:
            item: Item = spec["item"]
            stores = list(spec["stores"].items())
            pid = None
            for store, sid in stores:
                pid = resolve_product(conn, item, f"{store}:{sid}")
            # histórico: n ofertas espalhadas nos últimos ~8 meses
            for k in range(spec["n"]):
                days = 240 - k * (230 / max(spec["n"], 1)) + rnd.uniform(-4, 4)
                store, sid = rnd.choice(stores)
                price = round(spec["base"] + rnd.uniform(-1, 1) * spec["spread"], -1) - 0.1
                conn.execute(
                    "INSERT INTO offers (product_id, chat_id, message_id, store, price, list_price, url, kind, posted_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (pid, "demo", msg, store, price, round(price * 1.25, -1) - 0.1, URL[store].format(sid), "normal",
                     (NOW - timedelta(days=days)).isoformat()))
                msg += 1
            price, store, kind, hours_ago = spec["last"]
            oid = conn.execute(
                "INSERT INTO offers (product_id, chat_id, message_id, store, price, list_price, coupon, url, kind, posted_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (pid, "demo", msg, store, price, round(price * 1.4, -1) - 0.1,
                 "MONITOR10" if spec["wish"] == 1 else None,
                 URL[store].format(spec["stores"][store]), kind,
                 (NOW - timedelta(hours=hours_ago)).isoformat())).lastrowid
            msg += 1
            if spec["wish"]:
                conn.execute("INSERT INTO offer_wishes VALUES (?,?)", (oid, spec["wish"]))
            if spec["item"].model == "27GR75Q-B":
                conn.execute("UPDATE products SET insight = ?, insight_at = datetime('now') WHERE id = ?",
                             (json.dumps(INSIGHT, ensure_ascii=False), pid))
    print(f"Banco de exemplo em {path}")
    import uvicorn
    from .api import app
    print(f"Interface em http://{settings.host}:{settings.port}")
    config = uvicorn.Config(app, host=settings.host, port=settings.port, log_level="warning")
    await uvicorn.Server(config).serve()

import asyncio
import json
import types

import pytest

from faro import db, pipeline
from faro.config import pick_backend
from faro.extract import Item, _from_llm, extract_regex, looks_like_offer, parse_brl
from faro.links import store_key, store_of
from faro.pricing import Verdict, brl, judge


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db.DB_PATH = str(tmp_path / "t.db")
    db.init()
    sent = []

    async def fake_send(text, kb):
        sent.append((text, kb))
        return True

    monkeypatch.setattr(pipeline, "send", fake_send)
    monkeypatch.setattr(pipeline.settings.__class__, "llm_enabled", property(lambda s: False))
    return sent


# ---------- preço ----------

def test_brl():
    assert brl(1149) == "R$ 1.149,00"
    assert parse_brl("1.299,90") == 1299.9


def test_judge_levels():
    past = [(p, f"2026-01-{i+1:02d}") for i, p in enumerate([1400, 1450, 1500, 1350, 1600])]
    assert judge(1200, past).level == "menor"
    assert judge(1350, past).level == "menor"           # igual ao mínimo
    assert judge(1380, past).level in {"bom", "normal"}
    assert judge(1700, past).level == "alto"
    assert judge(1000, past[:2]).level == "novo"        # pouco histórico


# ---------- links ----------

@pytest.mark.parametrize("url,key", [
    ("https://www.amazon.com.br/Monitor-LG/dp/B0C3W8Z7QK?tag=x", "amazon:B0C3W8Z7QK"),
    ("https://produto.mercadolivre.com.br/MLB-3456789012-monitor", "mercadolivre:MLB3456789012"),
    ("https://www.kabum.com.br/produto/461254/monitor-gamer", "kabum:461254"),
    ("https://pt.aliexpress.com/item/1005004851.html", "aliexpress:1005004851"),
])
def test_store_key(url, key):
    assert store_key(url) == key


def test_store_of():
    assert store_of("https://amzn.to/3abc") == "amazon"
    assert store_of("https://example.com") is None


# ---------- extração ----------

MSG = """🔥 Monitor Gamer LG UltraGear 27" QHD IPS 165Hz
De R$ 1.899,00
Por R$ 1.149,00 à vista
Cupom: MONITOR10
https://www.amazon.com.br/dp/B0C3W8Z7QK"""


def test_regex_extract():
    [it] = extract_regex(MSG, [{"id": 1, "query": "monitor 27"}])
    assert it.price == 1149.0 and it.list_price == 1899.0
    assert it.coupon == "MONITOR10"
    assert it.matched_wishes == [1]
    assert "Monitor" in it.name


def test_filter_non_offers():
    assert not looks_like_offer("Bom dia, pessoal! Enquete abaixo")
    assert looks_like_offer(MSG)


def test_llm_payload_parsing():
    data = {"items": [
        {"name": "Mic", "brand": "Fifine", "model": "AM8", "category": "microfone", "specs": [],
         "price": 229.9, "list_price": None, "coupon": None, "store": "Amazon", "url": None,
         "kind": "BUG", "matched_wishes": [2]},
        {"name": "lixo", "price": 0, "brand": None, "model": None, "category": None, "specs": [],
         "list_price": None, "coupon": None, "store": None, "url": None, "kind": "normal", "matched_wishes": []},
    ]}
    items = _from_llm(data)
    assert len(items) == 1 and items[0].kind == "bug"


def test_pick_backend():
    """O local vem antes do pago, e o regex é o piso que sempre funciona."""
    assert pick_backend("qwen3:8b", "sk-ant-xxx") == "ollama"
    assert pick_backend("qwen3:8b", "") == "ollama"
    assert pick_backend("", "sk-ant-xxx") == "claude"
    assert pick_backend("", "") == "regex"


def test_extract_ollama_sends_schema_and_parses(monkeypatch):
    """O schema vai no campo format, que é o que garante JSON válido de volta."""
    from faro import extract as ex

    sent = {}
    answer = {"items": [{"name": "Monitor LG 27", "brand": "LG", "model": "27GR75Q-B",
                         "price": 1149.0, "coupon": "MONITOR10", "kind": "relampago"}]}

    class FakeResponse:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": json.dumps(answer)}}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json):
            sent.update(url=url, body=json)
            return FakeResponse()

    monkeypatch.setattr(ex, "httpx", types.SimpleNamespace(AsyncClient=FakeClient))
    items = asyncio.run(ex.extract_ollama(MSG, [{"id": 1, "query": "monitor 27"}]))

    assert sent["url"].endswith("/api/chat")
    assert sent["body"]["format"] == ex.SCHEMA
    assert sent["body"]["stream"] is False
    assert sent["body"]["think"] is False      # pensar aqui é só espera
    assert sent["body"]["keep_alive"]          # senão o modelo cai do disco a cada 5 min
    assert "monitor 27" in sent["body"]["messages"][1]["content"]
    [it] = items
    assert it.price == 1149.0 and it.model == "27GR75Q-B" and it.kind == "relampago"


# ---------- pipeline ----------

def run(coro):
    return asyncio.run(coro)


def make_llm(items_by_msg):
    async def fake_extract(text, wishes):
        return items_by_msg[text]
    return fake_extract


def test_same_product_three_stores_one_product(monkeypatch):
    """Um produto, três ofertas: liga pelo modelo, mesmo com nomes diferentes."""
    msgs = {
        "a R$ 1": [Item(name="Monitor LG 27 UltraGear", brand="LG", model="27GR75Q-B", price=1399, url="https://www.amazon.com.br/dp/B0C3W8Z7QK")],
        "b R$ 2": [Item(name="LG 27GR75Q 165Hz", brand="LG", model="27gr75q-b", price=1389, url="https://www.kabum.com.br/produto/461254")],
        "c R$ 3": [Item(name="Monitor UltraGear", brand="LG", model=None, price=1379, url="https://www.amazon.com.br/dp/B0C3W8Z7QK")],
    }
    monkeypatch.setattr(pipeline, "extract", make_llm(msgs))
    for i, t in enumerate(msgs):
        run(pipeline.process_message("g", i, f"2026-11-0{i+1}T10:00:00+00:00", t, alert=False))
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 3


def test_two_stores_in_one_message(monkeypatch):
    """Uma mensagem só, duas lojas: um produto e duas ofertas, nenhuma perdida."""
    msgs = {"duas R$": [
        Item(name="Monitor LG 27", brand="LG", model="27GR75Q-B", price=1149,
             url="https://www.amazon.com.br/dp/B0C3W8Z7QK"),
        Item(name="Monitor LG 27", brand="LG", model="27GR75Q-B", price=1199,
             url="https://www.kabum.com.br/produto/461254"),
    ]}
    monkeypatch.setattr(pipeline, "extract", make_llm(msgs))
    run(pipeline.process_message("g", 1, "2026-11-01T10:00:00+00:00", "duas R$", alert=False))
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1
        stores = [r[0] for r in c.execute("SELECT store FROM offers ORDER BY price").fetchall()]
    assert stores == ["amazon", "kabum"]


def test_reprocess_is_idempotent(monkeypatch):
    msgs = {"x R$ 1": [Item(name="SSD", price=300)]}
    monkeypatch.setattr(pipeline, "extract", make_llm(msgs))
    run(pipeline.process_message("g", 1, "2026-11-01T10:00:00+00:00", "x R$ 1"))
    assert run(pipeline.process_message("g", 1, "2026-11-01T10:00:00+00:00", "x R$ 1")) == []


def test_alert_on_wish_under_limit_and_bug(monkeypatch, tmp_db):
    with db.session() as c:
        c.execute("INSERT INTO wishes (id, query, max_price) VALUES (1, 'monitor 27', 1300)")
    msgs = {
        "caro R$": [Item(name="Monitor", brand="LG", model="X1", price=1500, matched_wishes=[1])],
        "barato R$": [Item(name="Monitor", brand="LG", model="X1", price=1200, matched_wishes=[1])],
        "bug R$": [Item(name="SSD 1TB", brand="K", model="NV2", price=99, kind="bug")],
        "nada R$": [Item(name="Cadeira", price=500)],
    }
    monkeypatch.setattr(pipeline, "extract", make_llm(msgs))
    for i, t in enumerate(msgs):
        run(pipeline.process_message("g", i, f"2026-11-0{i+1}T10:00:00+00:00", t))
    texts = [t for t, _ in tmp_db]
    assert len(texts) == 2
    assert "R$ 1.200,00" in texts[0] and "Dentro do seu limite" in texts[0]
    assert "Possível bug de preço" in texts[1]


def test_reprocess_replaces_offers(monkeypatch):
    """Extrator melhorou: a oferta antiga sai, a nova entra, sem duplicar."""
    monkeypatch.setattr(pipeline, "extract", make_llm({"x R$ 1": [Item(name="SSD", price=300)]}))
    run(pipeline.process_message("g", 1, "2026-11-01T10:00:00+00:00", "x R$ 1", alert=False))

    melhor = {"x R$ 1": [Item(name="SSD Kingston NV2 1 TB", brand="Kingston",
                              model="SNV2S/1000G", price=289.9)]}
    monkeypatch.setattr(pipeline, "extract", make_llm(melhor))
    assert run(pipeline.reprocess()) == 1

    with db.session() as c:
        offers = db.rows(c.execute("SELECT price FROM offers").fetchall())
        done = c.execute("SELECT processed FROM messages").fetchone()["processed"]
    assert [o["price"] for o in offers] == [289.9]
    assert done == 1


def test_alert_on_all_time_low_above_limit(monkeypatch, tmp_db):
    """Menor preço já visto avisa mesmo acima do limite, dizendo que está acima."""
    with db.session() as c:
        c.execute("INSERT INTO wishes (id, query, max_price) VALUES (1, 'monitor 27', 1300)")
    msgs = {f"m{i} R$": [Item(name="Monitor", brand="LG", model="X1", price=p, matched_wishes=[1])]
            for i, p in enumerate([1900, 1800, 1700, 1600])}
    monkeypatch.setattr(pipeline, "extract", make_llm(msgs))
    for i, t in enumerate(msgs):
        run(pipeline.process_message("g", i, f"2026-11-0{i+1}T10:00:00+00:00", t))
    texts = [t for t, _ in tmp_db]
    assert len(texts) == 1
    assert "Menor preço já visto" in texts[0]
    assert "Acima do seu limite de R$ 1.300,00" in texts[0]


def test_should_analyze_only_when_it_matters():
    """A análise é paga: fora da lista de desejos, só oportunidade de verdade."""
    menor = Verdict("menor", "", 1000.0, 1200.0, 5, "2026-11-01")
    bom = Verdict("bom", "", 1000.0, 1200.0, 5, "2026-11-01")
    desejo = [{"id": 1, "query": "monitor 27", "max_price": None}]

    assert pipeline.should_analyze({"kind": "normal", "price": 1500}, bom, desejo)
    assert pipeline.should_analyze({"kind": "bug", "price": 99}, bom, [])
    assert pipeline.should_analyze({"kind": "normal", "price": 840}, menor, [])
    assert not pipeline.should_analyze({"kind": "normal", "price": 995}, menor, [])
    assert not pipeline.should_analyze({"kind": "normal", "price": 1100}, bom, [])


def test_api_feed_and_product(monkeypatch):
    from fastapi.testclient import TestClient
    from faro.api import app

    msgs = {f"m{i} R$": [Item(name="Mic AM8", brand="Fifine", model="AM8", price=p, url="https://www.amazon.com.br/dp/B0BX4SZ2Q1")]
            for i, p in enumerate([300, 290, 310, 280, 250])}
    monkeypatch.setattr(pipeline, "extract", make_llm(msgs))
    for i, t in enumerate(msgs):
        run(pipeline.process_message("g", i, f"2026-11-0{i+1}T10:00:00+00:00", t, alert=False))
    cl = TestClient(app)
    feed = cl.get("/api/feed").json()["items"]
    assert feed[0]["price"] == 250 and feed[0]["verdict"]["level"] == "menor"
    assert cl.get("/api/feed?filter=lows").json()["items"][0]["price"] == 250
    prod = cl.get(f"/api/products/{feed[0]['product_id']}").json()
    assert prod["stats"]["count"] == 5 and prod["stats"]["min"] == 250
    assert len(prod["stores"]) == 1
    w = cl.post("/api/wishes", json={"query": "microfone usb", "max_price": 300}).json()
    assert cl.get("/api/wishes").json()[0]["id"] == w["id"]
    assert cl.delete(f"/api/wishes/{w['id']}").status_code == 204
    assert cl.post(f"/api/products/{feed[0]['product_id']}/analyze").status_code == 400


def test_api_feed_lows_paginates(monkeypatch):
    """O filtro 'menor preço' é do banco: paginar não pode esconder oferta."""
    from fastapi.testclient import TestClient
    from faro.api import app

    msgs = {}
    for i, (caindo, subindo) in enumerate(zip([1000, 990, 980, 970, 960, 950],
                                              [100, 110, 120, 130, 140, 150])):
        msgs[f"queda {i} R$"] = [Item(name="Monitor", brand="LG", model="X1", price=caindo)]
        msgs[f"alta {i} R$"] = [Item(name="Mic", brand="Fifine", model="AM8", price=subindo)]
    monkeypatch.setattr(pipeline, "extract", make_llm(msgs))
    for i, t in enumerate(msgs):
        run(pipeline.process_message("g", i, f"2026-11-{i // 2 + 1:02d}T10:00:00+00:00", t, alert=False))

    cl = TestClient(app)
    seen, cursor = [], None
    for _ in range(5):
        page = cl.get("/api/feed", params={"filter": "lows", "limit": 2, "before": cursor}).json()
        seen += [o["price"] for o in page["items"]]
        cursor = page["next"]
        if not cursor:
            break
    # Só as três últimas quedas têm histórico suficiente para ser "menor preço".
    assert seen == [950, 960, 970]


def test_link_de_live_do_meli_nao_vira_id_de_produto():
    """A URL de Live do Mercado Livre repete a mesma imagem de capa para todos
    os itens; o id que aparece lá não identifica o produto anunciado."""
    live = ("https://www.mercadolivre.com.br/scfeed/?type=live&short_id=NfTfpFe"
            "&og_image=https%3A%2F%2Fhttp2.mlstatic.com%2FD_NQ_NP_933745-"
            "MLA113412284913_062026-F.jpg&og_title=Exclusivos")
    assert store_key(live) is None
    real = "https://produto.mercadolivre.com.br/MLB-3011223344-microfone"
    assert store_key(real) == "mercadolivre:MLB3011223344"


def test_preco_de_zero_e_cupom_que_nao_e_codigo_viram_nulo():
    items = _from_llm({"items": [{
        "name": "Tenis", "price": 154, "list_price": 0,
        "coupon": "Resgate cupom da loja", "store": "", "url": "", "kind": "normal",
    }]})
    assert items[0].list_price is None
    assert items[0].coupon is None
    assert items[0].store is None
    ok = _from_llm({"items": [{"name": "X", "price": 10, "list_price": 20,
                                  "coupon": "MONITOR10", "kind": "normal"}]})
    assert ok[0].list_price == 20 and ok[0].coupon == "MONITOR10"


def test_desejo_novo_fica_pendente_de_historico():
    """O coletor descobre o que buscar pelo banco, não por aviso da API: se a
    máquina reiniciar no meio da varredura, o desejo continua pendente."""
    from faro.collector import pendentes
    with db.session() as conn:
        novo = conn.execute("INSERT INTO wishes (query) VALUES ('monitor')").lastrowid
        feito = conn.execute("INSERT INTO wishes (query, caught_up_at)"
                             " VALUES ('ssd', datetime('now'))").lastrowid
        desligado = conn.execute("INSERT INTO wishes (query, active) VALUES ('fone', 0)").lastrowid
    ids = [w["id"] for w in pendentes()]
    assert novo in ids
    assert feito not in ids and desligado not in ids


def test_migracao_cria_coluna_em_banco_antigo(tmp_path):
    """Banco que nasceu antes da coluna: CREATE TABLE IF NOT EXISTS não mexe
    em tabela existente, então o init precisa do ALTER."""
    import sqlite3
    antigo = str(tmp_path / "antigo.db")
    con = sqlite3.connect(antigo)
    con.execute("CREATE TABLE wishes (id INTEGER PRIMARY KEY, query TEXT NOT NULL,"
                " max_price REAL, active INTEGER NOT NULL DEFAULT 1,"
                " created_at TEXT NOT NULL DEFAULT (datetime('now')))")
    con.execute("INSERT INTO wishes (query) VALUES ('monitor')")
    con.commit(); con.close()
    db.init(antigo)
    con = sqlite3.connect(antigo)
    colunas = [r[1] for r in con.execute("PRAGMA table_info(wishes)")]
    assert "caught_up_at" in colunas
    assert con.execute("SELECT COUNT(*) FROM wishes").fetchone()[0] == 1  # nada se perdeu

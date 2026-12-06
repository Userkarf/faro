"""Transforma uma mensagem do grupo em ofertas estruturadas.

Três caminhos, nesta ordem de preferência:

  ollama  modelo rodando na sua máquina. Não custa nada por mensagem.
  claude  Haiku com saída garantida por JSON schema. Custa por mensagem.
  regex   piso que sempre funciona. Acerta o formato padrão e erra bastante
          em bug de preço e relâmpago, que são justamente os que fogem dele.

Os três devolvem a mesma lista de Item, então o resto do Faro não muda.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import httpx

from .config import settings

PRICE_RE = re.compile(r"R\$\s*([\d.]+(?:,\d{1,2})?)")
COUPON_RE = re.compile(r"cupom[:\s]+([A-Z0-9_-]{4,})", re.I)


@dataclass
class Item:
    name: str
    price: float
    brand: str | None = None
    model: str | None = None
    category: str | None = None
    specs: list[str] = field(default_factory=list)
    list_price: float | None = None
    coupon: str | None = None
    store: str | None = None
    url: str | None = None
    kind: str = "normal"  # normal | relampago | bug
    matched_wishes: list[int] = field(default_factory=list)


SYSTEM = """Você lê mensagens de grupos brasileiros de promoções e extrai as ofertas.

Regras:
- Uma mensagem pode ter zero, uma ou várias ofertas. Avisos, enquetes e conversa não são ofertas.
- Cupom não é produto. Post que só divulga cupom tem ZERO ofertas, mesmo citando valores ("R$ 40 OFF
  em R$ 199", "15% OFF, limite de R$ 50") e mesmo com tutorial de resgate. Esses valores são regra do
  cupom, não preço de nada.
- QUALQUER categoria de produto conta: eletrônico, ferramenta, roupa, tênis, cama e banho, utensílio
  de cozinha, brinquedo, decoração, mercado. Se a mensagem cita um produto e um preço, é uma oferta.
  Não existe produto "sem importância": a lista de desejos filtra depois, não você.
- Se a mensagem anuncia o mesmo produto em mais de uma loja, devolva UMA OFERTA POR LOJA, cada uma com seu preço, seu cupom e seu link. Elas não são a mesma oferta.
- price é o preço final que a pessoa paga, já com cupom ou desconto no Pix quando a mensagem informar. Número em reais, sem símbolo.
- list_price é o preço "de" riscado da MESMA loja. O preço de outra loja nunca é list_price.
- brand e model: fabricante e código do modelo. Copie o código só se ele estiver escrito na mensagem; se a mensagem só diz a linha comercial ou as especificações, model é null. Deduzir o código a partir das características é inventar, e faz o Faro juntar produtos diferentes.
- name: nome curto e limpo do produto, tirado DA MENSAGEM, sem emojis nem "OFERTA".
  Nunca use o texto de um desejo como nome. A lista de desejos existe só para preencher
  matched_wishes: se a mensagem diz "Cadeira Gamer TGT Heron TC3" e o desejo diz "cadeira
  gamer", o name é "Cadeira Gamer TGT Heron TC3".
- category: uma palavra em português no singular, da categoria que o produto tiver mesmo
  (monitor, ssd, fone, furadeira, toalha, mochila, tenis, aquecedor, panela...).
- specs: características citadas ou que fazem parte do modelo identificado (ex.: "27 polegadas",
  "IPS", "165 Hz", "151 peças", "100% algodão", "220V"). Lista vazia é resposta válida. Máximo 8.
- kind: "bug" se a mensagem indicar erro de preço OU se o preço for absurdo para aquele produto
  (cortador de grama a gasolina por R$ 4, televisão por R$ 30). Preço absurdo é o caso mais
  valioso do Faro: NUNCA descarte a oferta por achar o preço impossível. Extraia o preço como
  está escrito e marque "bug" — quem decide se vale a pena é a pessoa.
  "relampago" se indicar estoque ou tempo curto; senão "normal".
- url: o link da oferta, copiado exatamente da mensagem.
- matched_wishes: ids dos desejos da lista que esta oferta atende (produto compatível; ignore o preço máximo).
"""

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "name", "brand", "model", "category", "specs", "price",
                    "list_price", "coupon", "store", "url", "kind", "matched_wishes",
                ],
                "properties": {
                    "name": {"type": "string"},
                    "brand": {"type": ["string", "null"]},
                    "model": {"type": ["string", "null"]},
                    "category": {"type": ["string", "null"]},
                    "specs": {"type": "array", "items": {"type": "string"}},
                    "price": {"type": "number"},
                    "list_price": {"type": ["number", "null"]},
                    "coupon": {"type": ["string", "null"]},
                    "store": {"type": ["string", "null"]},
                    "url": {"type": ["string", "null"]},
                    "kind": {"type": "string", "enum": ["normal", "relampago", "bug"]},
                    "matched_wishes": {"type": "array", "items": {"type": "integer"}},
                },
            },
        }
    },
}


def looks_like_offer(text: str) -> bool:
    """Filtro barato antes de gastar uma chamada de LLM."""
    return bool(text) and ("R$" in text or re.search(r"\d+[.,]\d{2}", text) is not None)


def parse_brl(s: str) -> float:
    return float(s.replace(".", "").replace(",", "."))


def _positive(v: object) -> float | None:
    """Preço "de" só existe se for número maior que zero: o modelo devolve 0.0
    quando a mensagem não tem preço riscado, e 0 viraria desconto de 100%."""
    try:
        n = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _coupon(v: object) -> str | None:
    """Cupom é código para digitar. "Resgate cupom da loja" é instrução, não
    código: entra no alerta como se bastasse colar e não desconta nada."""
    c = (v or "").strip() if isinstance(v, str) else ""
    if not c or " " in c or len(c) > 24:
        return None
    return c


def _from_llm(data: dict) -> list[Item]:
    items = []
    for it in data.get("items", []):
        try:
            price = float(it["price"])
        except (TypeError, ValueError, KeyError):
            continue
        if price <= 0:
            continue
        items.append(Item(
            name=it["name"].strip(),
            price=price,
            brand=(it.get("brand") or "").strip() or None,
            model=(it.get("model") or "").strip() or None,
            category=(it.get("category") or None),
            specs=it.get("specs") or [],
            list_price=_positive(it.get("list_price")),
            coupon=_coupon(it.get("coupon")),
            store=(it.get("store") or "").strip() or None,
            url=(it.get("url") or "").strip() or None,
            kind=(it.get("kind") or "normal").lower(),
            matched_wishes=it.get("matched_wishes") or [],
        ))
    return items


def _prompt(text: str, wishes: list[dict]) -> str:
    wish_lines = "\n".join(f"{w['id']}: {w['query']}" for w in wishes) or "(vazia)"
    return f"Lista de desejos:\n{wish_lines}\n\nMensagem:\n<<<\n{text}\n>>>"


async def extract_ollama(text: str, wishes: list[dict]) -> list[Item]:
    """Modelo local. `format` recebe o schema, então a saída já vem JSON válido.

    Erro de rede sobe de propósito: a mensagem fica com processed = 0 e volta a
    ser processada no próximo backfill, em vez de virar uma oferta perdida.
    """
    payload = {
        "model": settings.ollama_model,
        "stream": False,
        "format": SCHEMA,
        "keep_alive": settings.ollama_keep_alive,
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": _prompt(text, wishes)},
        ],
    }
    url = f"{settings.ollama_url}/api/chat"
    async with httpx.AsyncClient(timeout=settings.ollama_timeout) as client:
        # Modelos de raciocínio pensam antes de responder. Aqui isso é só espera:
        # a resposta já está presa ao schema, e extrair preço não precisa disso.
        r = await client.post(url, json={**payload, "think": False})
        if r.status_code == 400 and "think" in r.text.lower():
            r = await client.post(url, json=payload)  # modelo sem modo de pensar
        r.raise_for_status()
        raw = r.json()["message"]["content"]
    return _from_llm(json.loads(raw))


async def extract_llm(text: str, wishes: list[dict]) -> list[Item]:
    from anthropic import AsyncAnthropic

    client = AsyncAnthropic(api_key=settings.anthropic_key)
    resp = await client.messages.create(
        model=settings.extract_model,
        max_tokens=2000,
        system=SYSTEM,
        messages=[{"role": "user", "content": _prompt(text, wishes)}],
        output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
    )
    if resp.stop_reason != "end_turn":
        return []
    raw = next((b.text for b in resp.content if b.type == "text"), "{}")
    return _from_llm(json.loads(raw))


def extract_regex(text: str, wishes: list[dict]) -> list[Item]:
    """Fallback: primeira linha com texto vira o nome, menor R$ vira o preço."""
    prices = [parse_brl(p) for p in PRICE_RE.findall(text)]
    if not prices:
        return []
    lines = [l.strip(" *_-•🔥⚡️🚨") for l in text.splitlines() if l.strip()]
    name = next((l for l in lines if not PRICE_RE.search(l) and "http" not in l and len(l) > 6), lines[0])
    low = text.lower()
    kind = "bug" if "bug" in low or "erro de pre" in low else (
        "relampago" if any(w in low for w in ("relâmpago", "relampago", "corre", "estoque baixo")) else "normal")
    coupon = COUPON_RE.search(text)
    urls = re.findall(r"https?://\S+", text)
    words = set(re.findall(r"\w+", name.lower()))
    matched = [w["id"] for w in wishes
               if words & set(re.findall(r"\w{3,}", w["query"].lower()))]
    return [Item(
        name=name[:120],
        price=min(prices),
        list_price=max(prices) if len(prices) > 1 else None,
        coupon=coupon.group(1) if coupon else None,
        url=urls[0] if urls else None,
        kind=kind,
        category=name.split()[0].lower() if name else None,
        matched_wishes=matched,
    )]


async def extract(text: str, wishes: list[dict]) -> list[Item]:
    if not looks_like_offer(text):
        return []
    backend = settings.extract_backend
    if backend == "ollama":
        return await extract_ollama(text, wishes)
    if backend == "claude":
        return await extract_llm(text, wishes)
    return extract_regex(text, wishes)

"""Links: expandir encurtadores e tirar deles a identidade do produto na loja.

O id da loja (ASIN, MLB...) é a pista mais confiável de que duas mensagens
falam do mesmo produto, mesmo quando o texto muda.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import httpx

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)

SHORTENERS = {
    "amzn.to", "a.co", "bit.ly", "tinyurl.com", "cutt.ly", "is.gd",
    "mercadolivre.com", "meli.la", "s.shopee.com.br", "shope.ee",
    "s.click.aliexpress.com", "magalu.lu", "divulgador.magalu.com",
    "tidd.ly", "t.co", "rebrand.ly", "abre.ai", "encurtador.com.br",
}

STORES = [
    ("amazon", re.compile(r"(^|\.)amazon\.com(\.br)?$|(^|\.)amzn\.to$|^a\.co$")),
    ("mercadolivre", re.compile(r"mercadoli[vb]re|meli\.la")),
    ("kabum", re.compile(r"kabum\.com\.br")),
    ("magalu", re.compile(r"magazineluiza|magalu")),
    ("shopee", re.compile(r"shopee|shope\.ee")),
    ("aliexpress", re.compile(r"aliexpress")),
    ("pichau", re.compile(r"pichau\.com\.br")),
    ("terabyte", re.compile(r"terabyteshop\.com\.br")),
    ("americanas", re.compile(r"americanas\.com\.br")),
    ("casasbahia", re.compile(r"casasbahia\.com\.br")),
]

STORE_LABELS = {
    "amazon": "Amazon", "mercadolivre": "Mercado Livre", "kabum": "KaBuM!",
    "magalu": "Magalu", "shopee": "Shopee", "aliexpress": "AliExpress",
    "pichau": "Pichau", "terabyte": "Terabyte", "americanas": "Americanas",
    "casasbahia": "Casas Bahia",
}


def find_urls(text: str) -> list[str]:
    return [u.rstrip(".,;") for u in URL_RE.findall(text or "")]


def store_of(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for name, pat in STORES:
        if pat.search(host):
            return name
    return None


def store_key(url: str) -> str | None:
    """Id estável do produto dentro da loja, ex. 'amazon:B0C1234567'."""
    u = urlparse(url)
    host, path = (u.hostname or "").lower(), u.path
    store = store_of(url)
    if store == "amazon":
        m = re.search(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", path, re.I)
        return f"amazon:{m.group(1).upper()}" if m else None
    if store == "mercadolivre":
        # Só no caminho, nunca na query: os links de Live do Meli carregam a
        # imagem de capa em og_image=...MLA113412284913..., igual para todos os
        # itens da transmissão. Lendo a URL inteira, produtos diferentes viravam
        # um só e o histórico de preço misturava tênis com babá eletrônica.
        m = re.search(r"(ML[A-Z])-?(\d{6,})", path, re.I)
        return f"mercadolivre:{m.group(1).upper()}{m.group(2)}" if m else None
    if store == "kabum":
        m = re.search(r"/produto/(\d+)", path)
        return f"kabum:{m.group(1)}" if m else None
    if store == "magalu":
        m = re.search(r"/p/([a-z0-9]{6,})/", path, re.I)
        return f"magalu:{m.group(1).lower()}" if m else None
    if store == "shopee":
        m = re.search(r"i\.(\d+)\.(\d+)", path) or re.search(r"/product/(\d+)/(\d+)", path)
        return f"shopee:{m.group(1)}.{m.group(2)}" if m else None
    if store == "aliexpress":
        m = re.search(r"/item/(\d+)", path)
        return f"aliexpress:{m.group(1)}" if m else None
    if store in {"pichau", "terabyte", "americanas", "casasbahia"}:
        slug = path.strip("/").split("/")[-1]
        return f"{store}:{slug.lower()}" if slug else None
    _ = host, parse_qs  # mantidos para quem quiser estender
    return None


def is_short(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in SHORTENERS or host.startswith("s.") or len(urlparse(url).path) < 12


async def expand(url: str, client: httpx.AsyncClient | None = None) -> str:
    """Segue redirecionamentos de encurtadores/afiliados. Falhou? Devolve o original."""
    if not is_short(url):
        return url
    own = client is None
    client = client or httpx.AsyncClient(follow_redirects=True, timeout=6)
    try:
        r = await client.head(url)
        if r.status_code >= 400 or str(r.url) == url:
            r = await client.get(url)
        return str(r.url)
    except httpx.HTTPError:
        return url
    finally:
        if own:
            await client.aclose()

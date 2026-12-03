"""Análise do produto: prós, contras, reputação e se vale a pena.

O Claude pesquisa na web (reviews, fóruns, Reclame Aqui) e termina chamando a
ferramenta `registrar_analise`, que tem schema estrito. Assim o resultado
chega sempre no mesmo formato, pronto para a UI.

A análise fica salva no produto. Ela é sobre o PRODUTO, não sobre o preço;
quem julga o preço é o histórico (pricing.py).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from .config import settings
from .pricing import brl

TOOL = {
    "name": "registrar_analise",
    "description": "Registra a análise final do produto. Chame uma única vez, no fim.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["resumo", "pros", "contras", "para_quem", "evite_se",
                     "reputacao", "veredito", "fontes"],
        "properties": {
            "resumo": {"type": "string", "description": "2 ou 3 frases diretas sobre o que o produto é e como se sai."},
            "pros": {"type": "array", "items": {"type": "string"}},
            "contras": {"type": "array", "items": {"type": "string"}},
            "para_quem": {"type": "string", "description": "Uso em que ele faz sentido."},
            "evite_se": {"type": "string", "description": "Quando outra escolha é melhor."},
            "reputacao": {"type": "string", "description": "O que reviews e compradores relatam, incluindo defeitos recorrentes."},
            "veredito": {"type": "string", "enum": ["vale", "depende", "evite"]},
            "fontes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["titulo", "url"],
                    "properties": {"titulo": {"type": "string"}, "url": {"type": "string"}},
                },
            },
        },
    },
}

SYSTEM = """Você ajuda uma pessoa no Brasil a decidir se um produto em promoção vale a compra.
Pesquise reviews confiáveis (sites especializados, RTINGS, canais conhecidos, Reclame Aqui, fóruns) sobre o modelo exato.
Explique cada característica técnica em linguagem simples: o que significa e por que importa (ex.: o que IPS muda em relação a VA).
Seja honesto: se o modelo tem defeitos conhecidos, diga. Se não achar informação do modelo exato, diga isso no resumo.
Escreva em português do Brasil, frases curtas, sem emojis, sem travessões.
Termine chamando registrar_analise uma única vez."""


async def analyze(product: dict, offers: list[dict]) -> dict:
    if not settings.llm_enabled:
        raise RuntimeError("Configure ANTHROPIC_API_KEY para gerar análises.")
    from anthropic import AsyncAnthropic

    client = AsyncAnthropic(api_key=settings.anthropic_key)
    best = min(offers, key=lambda o: o["price"]) if offers else None
    desc = {
        "nome": product["name"],
        "marca": product.get("brand"),
        "modelo": product.get("model"),
        "categoria": product.get("category"),
        "especificacoes": product.get("specs") or [],
        "preco_atual": brl(best["price"]) if best else None,
    }
    messages: list = [{
        "role": "user",
        "content": "Analise este produto:\n" + json.dumps(desc, ensure_ascii=False, indent=2),
    }]
    tools = [
        {"type": "web_search_20250305", "name": "web_search", "max_uses": 5,
         "user_location": {"type": "approximate", "country": "BR", "timezone": "America/Sao_Paulo"}},
        TOOL,
    ]
    for _ in range(4):  # pause_turn pode exigir continuar a mesma resposta
        resp = await client.messages.create(
            model=settings.analyze_model, max_tokens=4000, system=SYSTEM,
            messages=messages, tools=tools,
        )
        for block in resp.content:
            if block.type == "tool_use" and block.name == "registrar_analise":
                result = dict(block.input)
                result["gerado_em"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                return result
        if resp.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": resp.content})
            continue
        # Respondeu em texto sem chamar a ferramenta: pede de novo, uma vez.
        messages.append({"role": "assistant", "content": resp.content})
        messages.append({"role": "user", "content": "Agora registre a análise com registrar_analise."})
    raise RuntimeError("A análise não terminou. Tente de novo.")

"""Alertas pelo bot do Telegram (Bot API, um POST só)."""
from __future__ import annotations

import html

import httpx

from .config import settings
from .links import STORE_LABELS
from .pricing import Verdict, brl

HEADLINE = {
    "bug": "Possível bug de preço",
    "relampago": "Oferta relâmpago",
}


def compose(product: dict, offer: dict, verdict: Verdict, wishes: list[dict]) -> tuple[str, list]:
    e = html.escape
    store = STORE_LABELS.get(offer.get("store") or "", offer.get("store") or "")
    head = HEADLINE.get(offer["kind"])
    if verdict.level == "menor":
        head = head or "Menor preço já visto"
    lines = []
    if head:
        lines.append(f"<b>{e(head)}</b>")
    lines.append(f"<b>{e(product['name'])}</b>")
    price = f"{brl(offer['price'])}"
    if store:
        prep = "no" if offer.get("store") in {"mercadolivre", "aliexpress"} else "na"
        price += f" {prep} {e(store)}"
    lines.append(price)
    if offer.get("coupon"):
        lines.append(f"Cupom <code>{e(offer['coupon'])}</code>")
    if verdict.level != "novo":
        lines.append(f"{e(verdict.label)} · mediana {brl(verdict.median)} em {verdict.count} ofertas")
    else:
        lines.append("Primeira vez que esse produto aparece com preço")
    for w in wishes:
        if w.get("max_price") and offer["price"] <= w["max_price"]:
            lines.append(f"Dentro do seu limite de {brl(w['max_price'])}")
            break
    else:
        # Chegou aqui por ser o menor preço já visto. Diga que está acima do
        # limite, senão o alerta parece um engano.
        limits = [w["max_price"] for w in wishes if w.get("max_price")]
        if limits:
            lines.append(f"Acima do seu limite de {brl(min(limits))}")

    buttons = []
    if offer.get("url"):
        prep = "no" if offer.get("store") in {"mercadolivre", "aliexpress"} else "na"
        buttons.append({"text": f"Abrir {prep} {store}" if store else "Abrir oferta", "url": offer["url"]})
    if settings.public_url:
        buttons.append({"text": "Ver histórico", "url": f"{settings.public_url}/#/p/{product['id']}"})
    return "\n".join(lines), [buttons] if buttons else []


async def send(text: str, keyboard: list) -> bool:
    if not settings.bot_enabled:
        print("[alerta]\n" + text)
        return False
    payload = {
        "chat_id": settings.alert_chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(
            f"https://api.telegram.org/bot{settings.bot_token}/sendMessage", json=payload)
        return r.is_success

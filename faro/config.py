"""Configuração lida do .env. Tudo que muda entre você e seu amigo fica aqui."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _list(name: str) -> list[str]:
    raw = os.getenv(name, "")
    return [x.strip() for x in raw.split(",") if x.strip()]


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "sim", "yes", "on"}


def pick_backend(ollama_model: str, anthropic_key: str) -> str:
    """Quem transforma mensagem em oferta: modelo local, Claude ou regex.

    O local tem preferência porque não custa nada. O regex é o piso: funciona
    sem nada configurado, só erra mais nas mensagens fora do padrão.
    """
    if ollama_model:
        return "ollama"
    if anthropic_key:
        return "claude"
    return "regex"


@dataclass(frozen=True)
class Settings:
    # Telegram (conta pessoal, via Telethon) para LER os grupos
    api_id: int = int(os.getenv("TELEGRAM_API_ID", "0") or 0)
    api_hash: str = os.getenv("TELEGRAM_API_HASH", "")
    session: str = os.getenv("TELEGRAM_SESSION", str(ROOT / "data" / "faro"))
    channels: list[str] = field(default_factory=lambda: _list("TELEGRAM_CHANNELS"))

    # Bot do Telegram para ENVIAR os alertas
    bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    alert_chat_id: str = os.getenv("TELEGRAM_ALERT_CHAT_ID", "")

    # Claude API
    anthropic_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    extract_model: str = os.getenv("FARO_EXTRACT_MODEL", "claude-haiku-5-5")
    analyze_model: str = os.getenv("FARO_ANALYZE_MODEL", "claude-sonnet-5-5")

    # Modelo local via Ollama, para extrair sem pagar. Vazio = não usa.
    ollama_model: str = os.getenv("FARO_OLLAMA_MODEL", "")
    ollama_url: str = os.getenv("FARO_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    # Quanto tempo o Ollama segura o modelo na memória da placa. Recarregar do
    # disco custa dezenas de segundos, e o coletor fica horas sem mensagem.
    ollama_keep_alive: str = os.getenv("FARO_OLLAMA_KEEP_ALIVE", "30m")
    ollama_timeout: float = float(os.getenv("FARO_OLLAMA_TIMEOUT", "300"))

    # App
    db_path: str = os.getenv("FARO_DB", str(ROOT / "data" / "faro.db"))
    host: str = os.getenv("FARO_HOST", "127.0.0.1")
    port: int = int(os.getenv("FARO_PORT", "8000"))
    public_url: str = os.getenv("FARO_PUBLIC_URL", "").rstrip("/")
    alert_on_bugs: bool = _bool("FARO_ALERT_ON_BUGS", True)
    auto_analyze: bool = _bool("FARO_AUTO_ANALYZE", True)
    min_history: int = int(os.getenv("FARO_MIN_HISTORY", "3"))
    # Quanto abaixo do menor preço já visto uma oferta fora da lista de desejos
    # precisa estar para valer uma análise paga. 0.15 = 15% abaixo.
    analyze_drop: float = float(os.getenv("FARO_ANALYZE_DROP", "0.15"))
    # Quantos dias do histórico varrer quando um desejo novo aparece.
    catchup_days: int = int(os.getenv("FARO_CATCHUP_DAYS", "90"))

    @property
    def llm_enabled(self) -> bool:
        """Só a análise do produto exige o Claude: ela pesquisa na web."""
        return bool(self.anthropic_key)

    @property
    def extract_backend(self) -> str:
        return pick_backend(self.ollama_model, self.anthropic_key)

    @property
    def bot_enabled(self) -> bool:
        return bool(self.bot_token and self.alert_chat_id)


settings = Settings()

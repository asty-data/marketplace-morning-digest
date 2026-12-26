"""Загрузка конфигурации из .env и переменных окружения (без внешних зависимостей)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RulesConfig:
    drr_warn_pct: float = 15.0
    drr_crit_pct: float = 22.0
    stock_warn_days: float = 7.0
    stock_crit_days: float = 4.0
    drop_warn_pct: float = 25.0
    drop_crit_pct: float = 35.0
    growth_pct: float = 15.0
    growth_max_drr_pct: float = 8.0


@dataclass(frozen=True)
class AppConfig:
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_cli_cmd: str
    telegram_bot_token: str
    telegram_chat_id: str
    telegram_thread_id: str | None
    rules: RulesConfig


def _load_dotenv_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        # Переменные окружения имеют приоритет над .env
        if key and key not in os.environ:
            os.environ[key] = value


def _get_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return float(raw)


def load_config(env_path: Path | None = None) -> AppConfig:
    if env_path is None:
        env_path = Path(__file__).resolve().parent.parent / ".env"
    _load_dotenv_file(env_path)

    rules = RulesConfig(
        drr_warn_pct=_get_float("DRR_WARN_PCT", 15.0),
        drr_crit_pct=_get_float("DRR_CRIT_PCT", 22.0),
        stock_warn_days=_get_float("STOCK_WARN_DAYS", 7.0),
        stock_crit_days=_get_float("STOCK_CRIT_DAYS", 4.0),
        drop_warn_pct=_get_float("DROP_WARN_PCT", 25.0),
        drop_crit_pct=_get_float("DROP_CRIT_PCT", 35.0),
        growth_pct=_get_float("GROWTH_PCT", 15.0),
        growth_max_drr_pct=_get_float("GROWTH_MAX_DRR_PCT", 8.0),
    )

    thread_raw = os.environ.get("TELEGRAM_THREAD_ID", "").strip()
    return AppConfig(
        llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
        llm_base_url=os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/"),
        llm_model=os.environ.get("LLM_MODEL", "gpt-4o-mini").strip(),
        llm_cli_cmd=os.environ.get("LLM_CLI_CMD", "").strip(),
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        telegram_thread_id=thread_raw or None,
        rules=rules,
    )

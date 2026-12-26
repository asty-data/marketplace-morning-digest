"""Автоматическая проверка ответа LLM против детерминированного расчёта Python."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .config import RulesConfig

SKU_CODE_RE = re.compile(r"\b[A-Z]{2,15}-[0-9]{1,4}\b")
# Числа с процентами или днями (ключевые метрики, где LLM чаще всего ошибается)
PCT_RE = re.compile(r"(?<!\d)([+-]?\d+(?:[.,]\d+)?)\s*%")
DAYS_RE = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*(?:дн(?:я|ей|\.)?|сут)")


@dataclass
class VerificationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    checked_skus: int = 0
    checked_metrics: int = 0


def _to_float(raw: str) -> float:
    return float(raw.replace(",", ".").replace("+", ""))


def verify_digest(
    text: str,
    analysis: dict[str, Any],
    rules: RulesConfig | None = None,
) -> VerificationResult:
    errors: list[str] = []
    if rules is None:
        rules = RulesConfig()

    if len(text.strip()) < 100:
        errors.append("Сводка слишком короткая (< 100 символов)")
    if len(text) > 3800:
        errors.append(f"Сводка превышает безопасный лимит Telegram ({len(text)} > 3800 символов)")

    # Не должно оставаться сырой Markdown-разметки вместо Telegram HTML
    if "**" in text or "###" in text:
        errors.append("Обнаружена Markdown-разметка (** или ###) вместо Telegram HTML")

    items_by_sku = {item["sku"]: item for item in analysis["items"]}
    all_skus = set(items_by_sku.keys())

    # 1. Все critical и warning товары обязаны присутствовать в сводке
    required_skus = [
        item["sku"] for item in analysis["items"] if item["severity"] in ("critical", "warning")
    ]
    for sku in required_skus:
        if sku not in text:
            errors.append(f"В сводке пропущен проблемный товар {sku}")

    # 2. Не должно быть выдуманных артикулов
    mentioned_skus = set(SKU_CODE_RE.findall(text))
    hallucinated = sorted(mentioned_skus - all_skus)
    if hallucinated:
        errors.append(f"В сводке обнаружены выдуманные артикулы: {', '.join(hallucinated)}")

    # 3. Проверка процентов и дней запаса в строках, привязанных к конкретному SKU
    threshold_pcts = {
        rules.drr_warn_pct,
        rules.drr_crit_pct,
        rules.drop_warn_pct,
        rules.drop_crit_pct,
        rules.growth_pct,
        rules.growth_max_drr_pct,
    }
    threshold_days = {rules.stock_warn_days, rules.stock_crit_days}

    checked_metrics = 0
    checked_skus_set: set[str] = set()
    active_sku: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("<b>"):
            active_sku = None
            continue

        skus_in_line = SKU_CODE_RE.findall(line)
        if len(skus_in_line) == 1 and skus_in_line[0] in items_by_sku:
            active_sku = skus_in_line[0]
        elif len(skus_in_line) > 1:
            # Строка ссылается на несколько товаров сразу — не смешиваем их метрики
            active_sku = None
            continue

        if not active_sku:
            continue

        sku = active_sku
        item = items_by_sku[sku]
        checked_skus_set.add(sku)

        allowed_pcts = {
            abs(item["orders_change_pct"]),
            abs(item["revenue_change_pct"]),
            item["orders_change_pct"],
            item["revenue_change_pct"],
            *threshold_pcts,
        }
        if item["drr_pct"] is not None:
            allowed_pcts.add(item["drr_pct"])
        if item["drr_prev_pct"] is not None:
            allowed_pcts.add(item["drr_prev_pct"])

        for match in PCT_RE.finditer(line):
            val = abs(_to_float(match.group(1)))
            checked_metrics += 1
            if not any(abs(val - abs(ref)) <= 0.5 for ref in allowed_pcts):
                errors.append(
                    f"У {sku} указано {match.group(0)}, но в расчёте Python нет такого процента "
                    f"(ДРР={item['drr_pct']}%, заказы={item['orders_change_pct']}%)"
                )

        allowed_days = {item["days_left"], *threshold_days}
        for match in DAYS_RE.finditer(line):
            val = _to_float(match.group(1))
            checked_metrics += 1
            if not any(abs(val - ref) <= 0.5 for ref in allowed_days):
                errors.append(
                    f"У {sku} указан запас {match.group(0)}, но по расчёту Python days_left={item['days_left']}"
                )

    return VerificationResult(
        ok=len(errors) == 0,
        errors=errors,
        checked_skus=len(checked_skus_set),
        checked_metrics=checked_metrics,
    )

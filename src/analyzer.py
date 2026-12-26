"""Детерминированный расчёт метрик, бизнес-сигналов и fallback-сводки."""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import RulesConfig


@dataclass
class DailyRecord:
    date: datetime
    date_str: str
    sku: str
    name: str
    orders: int
    revenue: float
    ad_spend: float
    stock: int


@dataclass
class SkuAnalysis:
    sku: str
    name: str
    date: str
    orders_today: int
    orders_prev_avg: float
    orders_change_pct: float
    revenue_today: float
    revenue_prev_avg: float
    revenue_change_pct: float
    ad_spend_today: float
    drr_pct: float | None
    drr_prev_pct: float | None
    stock_today: int
    avg_daily_orders: float
    days_left: float
    severity: str  # critical | warning | opportunity | ok
    signals: list[str]
    signal_notes: list[str]
    suggested_action: str


def _parse_date(raw: str) -> datetime:
    raw = raw.strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y", "%d.%m"):
        try:
            dt = datetime.strptime(raw, fmt)
            if fmt == "%d.%m":
                dt = dt.replace(year=datetime.now().year)
            return dt
        except ValueError:
            continue
    raise ValueError(f"Неподдерживаемый формат даты: {raw!r}")


def _parse_number(raw: str) -> float:
    cleaned = raw.strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    return float(cleaned)


def load_csv(csv_path: Path) -> list[DailyRecord]:
    records: list[DailyRecord] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("CSV пустой или не содержит заголовков")

        # Поддерживаем и английские, и русские заголовки (как в примере из ТЗ)
        col_map = {c.strip().lower(): c for c in reader.fieldnames}

        def pick(row: dict[str, str], *aliases: str, default: str | None = None) -> str:
            for alias in aliases:
                if alias in col_map:
                    return (row.get(col_map[alias]) or "").strip()
            if default is not None:
                return default
            raise ValueError(f"В CSV не найдена колонка (ожидалась одна из {aliases})")

        for idx, row in enumerate(reader, start=2):
            if not any((v or "").strip() for v in row.values()):
                continue
            date_raw = pick(row, "date", "дата")
            sku = pick(row, "sku", "артикул").upper()
            name = pick(row, "name", "название", "товар", default=sku) or sku
            orders = int(round(_parse_number(pick(row, "orders", "заказы"))))
            revenue = _parse_number(pick(row, "revenue", "выручка"))
            ad_spend = _parse_number(pick(row, "ad_spend", "реклама"))
            stock = int(round(_parse_number(pick(row, "stock", "остаток"))))
            if orders < 0 or revenue < 0 or ad_spend < 0 or stock < 0:
                raise ValueError(f"Отрицательное значение в строке {idx} ({sku})")
            dt = _parse_date(date_raw)
            records.append(
                DailyRecord(
                    date=dt,
                    date_str=dt.strftime("%d.%m.%Y"),
                    sku=sku,
                    name=name,
                    orders=orders,
                    revenue=revenue,
                    ad_spend=ad_spend,
                    stock=stock,
                )
            )

    if not records:
        raise ValueError("В CSV нет строк с данными")
    return records


def analyze_records(records: list[DailyRecord], rules: RulesConfig) -> dict[str, Any]:
    by_sku: dict[str, list[DailyRecord]] = defaultdict(list)
    for rec in records:
        by_sku[rec.sku].append(rec)

    latest_date = max(r.date for r in records)
    report_date = latest_date.strftime("%d.%m.%Y")

    analyses: list[SkuAnalysis] = []
    total_orders = 0
    total_revenue = 0.0
    total_ad_spend = 0.0
    prev_total_orders = 0.0
    prev_total_revenue = 0.0

    for sku, rows in sorted(by_sku.items()):
        rows.sort(key=lambda r: r.date)
        latest = rows[-1]
        prev_rows = rows[:-1]

        total_orders += latest.orders
        total_revenue += latest.revenue
        total_ad_spend += latest.ad_spend

        avg_daily_orders = sum(r.orders for r in rows) / len(rows)
        if prev_rows:
            orders_prev_avg = sum(r.orders for r in prev_rows) / len(prev_rows)
            revenue_prev_avg = sum(r.revenue for r in prev_rows) / len(prev_rows)
            prev_rev_sum = sum(r.revenue for r in prev_rows)
            prev_ad_sum = sum(r.ad_spend for r in prev_rows)
            drr_prev_pct = round(prev_ad_sum / prev_rev_sum * 100, 1) if prev_rev_sum > 0 else None
        else:
            orders_prev_avg = float(latest.orders)
            revenue_prev_avg = latest.revenue
            drr_prev_pct = None

        prev_total_orders += orders_prev_avg
        prev_total_revenue += revenue_prev_avg

        orders_change_pct = (
            round((latest.orders - orders_prev_avg) / orders_prev_avg * 100, 1)
            if orders_prev_avg > 0
            else 0.0
        )
        revenue_change_pct = (
            round((latest.revenue - revenue_prev_avg) / revenue_prev_avg * 100, 1)
            if revenue_prev_avg > 0
            else 0.0
        )
        drr_pct = round(latest.ad_spend / latest.revenue * 100, 1) if latest.revenue > 0 else None
        days_left = round(latest.stock / avg_daily_orders, 1) if avg_daily_orders > 0 else 999.0

        signals: list[str] = []
        signal_notes: list[str] = []
        crit_flags = 0
        warn_flags = 0

        # 1. ДРР (доля рекламных расходов в выручке)
        if drr_pct is not None:
            if drr_pct >= rules.drr_crit_pct:
                signals.append("drr_critical")
                signal_notes.append(f"ДРР {drr_pct}% (критично выше порога {rules.drr_crit_pct}%)")
                crit_flags += 1
            elif drr_pct > rules.drr_warn_pct:
                signals.append("drr_warning")
                signal_notes.append(f"ДРР {drr_pct}% (выше порога {rules.drr_warn_pct}%)")
                warn_flags += 1

        # 2. Остаток в днях продаж
        if days_left < rules.stock_crit_days:
            signals.append("stock_critical")
            signal_notes.append(f"остаток {latest.stock} шт (~{days_left} дн. продаж)")
            crit_flags += 1
        elif days_left < rules.stock_warn_days:
            signals.append("stock_warning")
            signal_notes.append(f"остаток {latest.stock} шт (~{days_left} дн. продаж)")
            warn_flags += 1

        # 3. Просадка заказов к среднему за предыдущие дни
        if orders_change_pct <= -rules.drop_crit_pct:
            signals.append("drop_critical")
            signal_notes.append(
                f"заказы упали на {abs(orders_change_pct)}% ({latest.orders} против ср. {round(orders_prev_avg, 1)})"
            )
            crit_flags += 1
        elif orders_change_pct <= -rules.drop_warn_pct:
            signals.append("drop_warning")
            signal_notes.append(
                f"заказы просели на {abs(orders_change_pct)}% ({latest.orders} против ср. {round(orders_prev_avg, 1)})"
            )
            warn_flags += 1

        # Комбинированный бизнес-сигнал: высокий ДРР + низкий остаток
        has_high_drr = any(s.startswith("drr_") for s in signals)
        has_low_stock = any(s.startswith("stock_") for s in signals)
        has_drop = any(s.startswith("drop_") for s in signals)

        if has_high_drr and has_low_stock:
            signals.insert(0, "oos_and_ad_burn")
            crit_flags += 1

        # Итоговый приоритет
        if crit_flags > 0 or warn_flags >= 2:
            severity = "critical"
        elif warn_flags == 1:
            severity = "warning"
        elif (
            orders_change_pct >= rules.growth_pct
            and drr_pct is not None
            and drr_pct <= rules.growth_max_drr_pct
            and days_left >= 10.0
        ):
            severity = "opportunity"
            signals.append("growth_opportunity")
            signal_notes.append(
                f"рост заказов +{orders_change_pct}% при низком ДРР {drr_pct}% и запасе {days_left} дн"
            )
        else:
            severity = "ok"

        suggested_action = _suggest_action(has_high_drr, has_low_stock, has_drop, severity)

        analyses.append(
            SkuAnalysis(
                sku=sku,
                name=latest.name,
                date=latest.date_str,
                orders_today=latest.orders,
                orders_prev_avg=round(orders_prev_avg, 1),
                orders_change_pct=orders_change_pct,
                revenue_today=round(latest.revenue, 2),
                revenue_prev_avg=round(revenue_prev_avg, 2),
                revenue_change_pct=revenue_change_pct,
                ad_spend_today=round(latest.ad_spend, 2),
                drr_pct=drr_pct,
                drr_prev_pct=drr_prev_pct,
                stock_today=latest.stock,
                avg_daily_orders=round(avg_daily_orders, 1),
                days_left=days_left,
                severity=severity,
                signals=signals,
                signal_notes=signal_notes,
                suggested_action=suggested_action,
            )
        )

    severity_rank = {"critical": 0, "warning": 1, "opportunity": 2, "ok": 3}
    analyses.sort(key=lambda x: (severity_rank[x.severity], -len(x.signals), x.sku))

    total_drr = round(total_ad_spend / total_revenue * 100, 1) if total_revenue > 0 else 0.0
    total_rev_change = (
        round((total_revenue - prev_total_revenue) / prev_total_revenue * 100, 1)
        if prev_total_revenue > 0
        else 0.0
    )

    counts = {
        "critical": sum(1 for a in analyses if a.severity == "critical"),
        "warning": sum(1 for a in analyses if a.severity == "warning"),
        "opportunity": sum(1 for a in analyses if a.severity == "opportunity"),
        "ok": sum(1 for a in analyses if a.severity == "ok"),
        "total": len(analyses),
    }

    return {
        "report_date": report_date,
        "summary": {
            "total_skus": len(analyses),
            "orders_today": total_orders,
            "revenue_today": round(total_revenue, 2),
            "revenue_change_pct": total_rev_change,
            "ad_spend_today": round(total_ad_spend, 2),
            "total_drr_pct": total_drr,
            "counts": counts,
        },
        "items": [asdict(a) for a in analyses],
    }


def _suggest_action(has_high_drr: bool, has_low_stock: bool, has_drop: bool, severity: str) -> str:
    if has_high_drr and has_low_stock:
        return "Срочно поставить рекламу на паузу или снизить ставки, чтобы не сжечь бюджет перед обнулением остатка, и оформить поставку."
    if has_drop and has_high_drr:
        return "Проверить карточку (цена, отзывы, позиции) и остановить неэффективные рекламные ключи: трафик дорогой, а заказы упали."
    if has_high_drr:
        return "Почистить минус-слова и снизить ставки в рекламе — текущие расходы съедают маржу."
    if has_low_stock:
        return "Срочно спланировать поставку на склад, чтобы карточка не ушла в out-of-stock."
    if has_drop:
        return "Проверить карточку: не появились ли негативные отзывы, не демпингуют ли конкуренты и на месте ли ключевые позиции."
    if severity == "opportunity":
        return "Товар растёт при низком ДРР и большом запасе — можно аккуратно расширить рекламный бюджет."
    return "Оставить без изменений."


def render_fallback_digest(analysis: dict[str, Any]) -> str:
    """Детерминированная сводка без LLM — используется при --no-llm или сбое верификации."""
    s = analysis["summary"]
    items = analysis["items"]
    rev_fmt = f"{int(s['revenue_today']):,}".replace(",", " ")
    lines = [
        f"<b>Утренняя сводка · {analysis['report_date']}</b>",
        (
            f"Магазин: <b>{s['orders_today']}</b> заказов, выручка <b>{rev_fmt} ₽</b> "
            f"({s['revenue_change_pct']:+.1f}%), общий ДРР <b>{s['total_drr_pct']}%</b>."
        ),
        "",
    ]

    groups = [
        ("critical", "🔴 Срочно сегодня"),
        ("warning", "🟡 На контроле"),
        ("opportunity", "🚀 Точка роста"),
    ]
    for sev, title in groups:
        subset = [i for i in items if i["severity"] == sev]
        if not subset:
            continue
        lines.append(f"<b>{title}</b>")
        for item in subset:
            notes = "; ".join(item["signal_notes"])
            lines.append(
                f"• <code>{item['sku']}</code> {item['name']} — {notes}. "
                f"<i>Действие:</i> {item['suggested_action']}"
            )
        lines.append("")

    ok_count = s["counts"]["ok"]
    lines.append(f"<b>🟢 В норме:</b> {ok_count} из {s['total_skus']} товаров без отклонений.")
    return "\n".join(lines).strip()

#!/usr/bin/env python3
"""Точка входа: CSV -> расчёт метрик -> AI-сводка -> проверка чисел -> Telegram."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from src.analyzer import analyze_records, load_csv, render_fallback_digest
from src.config import load_config
from src.llm_client import generate_digest
from src.telegram_client import send_telegram_message
from src.verifier import verify_digest

ROOT = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Утренняя AI-сводка по магазину на маркетплейсе")
    parser.add_argument(
        "--csv",
        type=Path,
        default=ROOT / "data" / "sales_sample.csv",
        help="Путь к CSV-файлу с продажами, рекламой и остатками",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Выполнить расчёт, AI-разбор и проверку, но не отправлять в Telegram",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Собрать сводку без обращения к LLM (детерминированный шаблон Python)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config = load_config(ROOT / ".env")
    prompts_dir = ROOT / "prompts"
    output_dir = ROOT / "output"
    output_dir.mkdir(exist_ok=True)

    # 1. Читаем CSV и считаем метрики детерминированно в Python
    records = load_csv(args.csv)
    analysis = analyze_records(records, config.rules)
    (output_dir / "last_analysis.json").write_text(
        json.dumps(analysis, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    counts = analysis["summary"]["counts"]
    print(
        f"[1/4] Разбор CSV готов ({analysis['report_date']}): "
        f"всего {counts['total']} SKU | 🔴 {counts['critical']} | 🟡 {counts['warning']} | "
        f"🚀 {counts['opportunity']} | 🟢 {counts['ok']}"
    )

    # 2. Генерируем сводку через LLM и проверяем числа (до 2 попыток + безопасный fallback)
    used_mode = "fallback"
    model_used = "python-fallback"
    verification_ok = True
    verification_errors: list[str] = []

    if args.no_llm:
        digest_text = render_fallback_digest(analysis)
        print("[2/4] Режим --no-llm: собрана детерминированная сводка.")
    else:
        digest_text = ""
        retry_errors: list[str] | None = None
        for attempt in (1, 2):
            try:
                llm_resp = generate_digest(config, prompts_dir, analysis, retry_errors=retry_errors)
                model_used = llm_resp.model
                ver = verify_digest(llm_resp.text, analysis, config.rules)
                if ver.ok:
                    digest_text = llm_resp.text
                    used_mode = f"llm (attempt {attempt})"
                    verification_ok = True
                    verification_errors = []
                    print(
                        f"[2/4] AI-сводка готова ({model_used}, попытка {attempt}) | "
                        f"[3/4] Проверка пройдена (проверено SKU: {ver.checked_skus}, метрик: {ver.checked_metrics})."
                    )
                    break
                retry_errors = ver.errors
                verification_ok = False
                verification_errors = ver.errors
                print(
                    f"[!] Попытка {attempt}: верификатор нашёл расхождения ({len(ver.errors)}): "
                    + "; ".join(ver.errors),
                    file=sys.stderr,
                )
            except Exception as exc:
                verification_ok = False
                verification_errors = [str(exc)]
                print(f"[!] Ошибка LLM на попытке {attempt}: {exc}", file=sys.stderr)
                break

        if not digest_text:
            digest_text = render_fallback_digest(analysis)
            used_mode = "fallback-after-verify-error"
            print("[!] Включён детерминированный fallback, чтобы менеджер получил точные цифры.", file=sys.stderr)

    (output_dir / "last_digest.txt").write_text(digest_text, encoding="utf-8")

    # 3. Отправка в Telegram (или вывод в консоль при --dry-run)
    telegram_msg_id: int | None = None
    if args.dry_run:
        print("[4/4] Режим --dry-run: отправка в Telegram пропущена.\n")
        print("--- СВОДКА ---")
        print(digest_text)
        print("--- КОНЕЦ ---")
    else:
        res = send_telegram_message(
            bot_token=config.telegram_bot_token,
            chat_id=config.telegram_chat_id,
            text=digest_text,
            thread_id=config.telegram_thread_id,
        )
        telegram_msg_id = res.get("message_id")
        print(f"[4/4] Сводка отправлена в Telegram (message_id={telegram_msg_id}).")

    # 4. Лог запуска в JSONL для истории и аудита
    log_entry = {
        "ts_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "csv": str(args.csv),
        "report_date": analysis["report_date"],
        "mode": used_mode,
        "model": model_used,
        "verification_ok": verification_ok,
        "verification_errors": verification_errors,
        "telegram_message_id": telegram_msg_id,
        "counts": counts,
    }
    with (output_dir / "history.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

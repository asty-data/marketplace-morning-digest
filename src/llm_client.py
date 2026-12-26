"""Клиент LLM: OpenAI-совместимый HTTP API (urllib) + опциональный CLI-режим."""

from __future__ import annotations

import json
import shlex
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import AppConfig


@dataclass
class LlmResponse:
    text: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def render_prompts(prompts_dir: Path, analysis: dict[str, Any], retry_errors: list[str] | None = None) -> tuple[str, str]:
    system_prompt = (prompts_dir / "system.txt").read_text(encoding="utf-8").strip()
    user_template = (prompts_dir / "user.txt").read_text(encoding="utf-8").strip()

    actionable = [i for i in analysis["items"] if i["severity"] != "ok"]
    summary_json = json.dumps(analysis["summary"], ensure_ascii=False, indent=2)
    items_json = json.dumps(actionable, ensure_ascii=False, indent=2)

    user_prompt = (
        user_template.replace("{{report_date}}", str(analysis["report_date"]))
        .replace("{{summary_json}}", summary_json)
        .replace("{{items_json}}", items_json)
        .replace("{{ok_count}}", str(analysis["summary"]["counts"]["ok"]))
        .replace("{{total_count}}", str(analysis["summary"]["total_skus"]))
    )

    if retry_errors:
        err_block = "\n".join(f"- {e}" for e in retry_errors)
        user_prompt += (
            "\n\nВ предыдущем черновике автоматическая проверка нашла ошибки:\n"
            f"{err_block}\n"
            "Исправь их. Используй строго те числа и артикулы, которые есть в JSON выше."
        )

    return system_prompt, user_prompt


def generate_digest(
    config: AppConfig,
    prompts_dir: Path,
    analysis: dict[str, Any],
    retry_errors: list[str] | None = None,
) -> LlmResponse:
    system_prompt, user_prompt = render_prompts(prompts_dir, analysis, retry_errors=retry_errors)

    if config.llm_cli_cmd:
        return _call_cli(config.llm_cli_cmd, system_prompt, user_prompt)

    if not config.llm_api_key or config.llm_api_key == "your_api_key_here":
        raise RuntimeError(
            "Не задан LLM_API_KEY в .env (или запустите с флагом --no-llm для детерминированного режима)."
        )

    return _call_openai_compatible(config, system_prompt, user_prompt)


def _call_openai_compatible(config: AppConfig, system_prompt: str, user_prompt: str) -> LlmResponse:
    url = f"{config.llm_base_url}/chat/completions"
    payload = {
        "model": config.llm_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.llm_api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"LLM HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Ошибка сети при запросе к LLM: {exc.reason}") from exc

    text = body["choices"][0]["message"]["content"].strip()
    usage = body.get("usage") or {}
    return LlmResponse(
        text=_strip_code_fences(text),
        model=body.get("model") or config.llm_model,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
    )


def _call_cli(cli_cmd: str, system_prompt: str, user_prompt: str) -> LlmResponse:
    combined = f"{system_prompt}\n\n---\n\n{user_prompt}\n"
    cmd = shlex.split(cli_cmd)
    proc = subprocess.run(
        cmd,
        input=combined,
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"LLM CLI завершился с кодом {proc.returncode}: {proc.stderr.strip()[:300]}")
    text = proc.stdout.strip()
    if not text:
        raise RuntimeError("LLM CLI вернул пустой ответ")
    return LlmResponse(text=_strip_code_fences(text), model=f"cli:{cmd[0]}")


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            cleaned = "\n".join(lines[1:-1]).strip()
    return cleaned

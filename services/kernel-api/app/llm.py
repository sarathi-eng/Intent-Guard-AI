from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

import httpx


def _read_secret(name: str) -> str | None:
    v = os.getenv(name)
    if v:
        return v.strip()
    fp = os.getenv(f"{name}_FILE")
    if not fp:
        return None
    try:
        with open(fp, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return None


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    timeout_s: float = 25.0


def get_llm_config() -> tuple[LLMConfig | None, str | None]:
    """Returns config or an error string if partially configured."""

    base_url = (os.getenv("LLM_BASE_URL") or "").rstrip("/")
    model = (os.getenv("LLM_MODEL") or "").strip()
    api_key = _read_secret("LLM_API_KEY")

    if not base_url and not model and not api_key:
        return None, None

    missing: list[str] = []
    if not base_url:
        missing.append("LLM_BASE_URL")
    if not model:
        missing.append("LLM_MODEL")
    if not api_key:
        missing.append("LLM_API_KEY (or LLM_API_KEY_FILE)")

    if missing:
        return None, f"LLM is not configured (missing: {', '.join(missing)})"

    try:
        timeout_s = float(os.getenv("LLM_TIMEOUT_S", "25"))
    except Exception:
        timeout_s = 25.0

    return LLMConfig(base_url=base_url, api_key=str(api_key), model=model, timeout_s=timeout_s), None


def chat_completion_json(*, cfg: LLMConfig, system: str, user: str) -> dict[str, Any]:
    """Call an OpenAI-compatible chat completions endpoint and return parsed JSON.

    Expected response format is a JSON object in the assistant's message content.
    """

    url = f"{cfg.base_url}/v1/chat/completions"
    headers = {"authorization": f"Bearer {cfg.api_key}", "content-type": "application/json"}

    payload: dict[str, Any] = {
        "model": cfg.model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }

    with httpx.Client(timeout=cfg.timeout_s) as client:
        r = client.post(url, headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()

    try:
        content = data["choices"][0]["message"]["content"]
    except Exception as e:  # pragma: no cover
        raise RuntimeError(f"Unexpected LLM response shape: {e}")

    try:
        obj = json.loads(content)
    except Exception as e:
        raise RuntimeError(f"LLM did not return valid JSON: {e}")

    if not isinstance(obj, dict):
        raise RuntimeError("LLM JSON response must be an object")

    return obj

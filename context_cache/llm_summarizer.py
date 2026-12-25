"""
Optional LLM-powered summarization via local Ollama.

Enabled when config has:
  "summaryMode": "llm"
  "llmProvider": "ollama"
  "llmModel": "llama3.2"          (default)
  "llmBaseUrl": "http://localhost:11434"

When active, generate_summaries() delegates to this module for
the short/detailed text summaries while keeping symbols/risk
extraction local and deterministic.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any

from .config import Config

# Max characters of file content sent to LLM for summarization
_MAX_CONTEXT_CHARS = 8000


def _call_ollama(model: str, base_url: str, system: str, prompt: str) -> str | None:
    """Send a chat completion request to Ollama. Returns text or None on failure."""
    url = f"{base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "options": {"temperature": 0.3, "num_predict": 300},
    }
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("message", {}).get("content", "").strip() or None
    except Exception:
        return None


def llm_generate_summaries(
    file_path: str | Path, config: Config, content: str | None = None
) -> dict[str, Any] | None:
    """Generate summaries via local LLM. Returns None on failure (caller falls back to local)."""
    model = config.get("llmModel", "llama3.2")
    base_url = config.get("llmBaseUrl", "http://localhost:11434")

    path = Path(file_path)
    if content is None:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeDecodeError):
            return None

    ext = path.suffix.lower()
    snippet = content[:_MAX_CONTEXT_CHARS]

    system = (
        "You are a code summarizer. When given a file, produce a JSON object with exactly two keys:\n"
        '  "short_summary": a 3-5 line summary of what the file does, its role in the project,\n'
        '  "detailed_summary": a markdown summary with ## Structure, ## Dependencies sections.\n'
        "Keep short_summary under 300 chars. Keep detailed_summary under 800 chars.\n"
        "Return ONLY valid JSON, no backticks, no explanation."
    )

    prompt = (
        f"File: {path.name}\n"
        f"Extension: {ext}\n"
        f"Content:\n{snippet}"
    )

    result = _call_ollama(model, base_url, system, prompt)
    if not result:
        return None

    # Try to parse JSON, strip markdown fences if present
    text = result.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]

    try:
        parsed = json.loads(text)
        short = parsed.get("short_summary", "")
        detailed = parsed.get("detailed_summary", "")
        if short or detailed:
            return {
                "short_summary": short or f"LLM summary unavailable for {path.name}",
                "detailed_summary": detailed or f"LLM detailed summary unavailable for {path.name}",
            }
    except (json.JSONDecodeError, TypeError):
        pass

    return None


def is_llm_enabled(config: Config) -> bool:
    """Check if LLM summarization is configured and enabled."""
    return (
        config.get("summaryMode") == "llm"
        and config.get("llmProvider") == "ollama"
    )

"""OpenAI-compatible chat-completions adapter.

Only used when ``EVALGATE_LLM_API_KEY`` (or ``OPENAI_API_KEY``) is set *and* a
caller explicitly asks for a live completion. Nothing in the default offline
path touches it.
"""

from __future__ import annotations

import os

import httpx

from evalgate.adapters.base import AdapterNotConfigured, Completion


class OpenAICompatibleProvider:
    name = "openai-compatible"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.api_key = api_key or os.environ.get("EVALGATE_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
        self.base_url = (base_url or os.environ.get("EVALGATE_LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.model = model or os.environ.get("EVALGATE_LLM_MODEL") or "gpt-4o-mini"
        self._client = client
        self.timeout = timeout

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def complete(self, prompt: str) -> Completion:
        if not self.is_configured():
            raise AdapterNotConfigured("set EVALGATE_LLM_API_KEY or OPENAI_API_KEY to use the live LLM adapter")
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        url = f"{self.base_url}/chat/completions"
        if self._client is not None:
            response = self._client.post(url, json=payload, headers=headers)
        else:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()
        usage = data.get("usage", {})
        choice = data["choices"][0]["message"]["content"]
        return Completion(
            text=str(choice),
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=float(response.headers.get("x-response-time-ms", 0.0)),
            model=str(data.get("model", self.model)),
        )

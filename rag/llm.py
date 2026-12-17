"""Provedores de LLM. O resto do código só conhece LLMProvider.generate().

Hoje só existe o Ollama (local). Para produção, basta escrever outra classe com o
mesmo método (por exemplo uma API paga) e escolher pela variável LLM_PROVIDER.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Iterator, Protocol

Message = dict  # {"role": "system" | "user" | "assistant", "content": str}


class LLMProvider(Protocol):
    name: str

    def generate(self, messages: list[Message]) -> Iterator[str]:
        """Devolve a resposta em pedaços (streaming), na ordem em que chegam."""
        ...


class OllamaProvider:
    def __init__(self, model: str | None = None, url: str | None = None) -> None:
        self.model = model or os.environ.get("CHAT_MODEL", "qwen2.5:3b")
        self.url = (url or os.environ.get("OLLAMA_URL", "http://localhost:11434")) + "/api/chat"
        self.name = f"ollama:{self.model}"

    def generate(self, messages: list[Message]) -> Iterator[str]:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "options": {
                # O padrão do Ollama é uma janela pequena (2-4 mil tokens) e ele CORTA o início
                # do prompt em silêncio: os chunks sumiriam. 8192 cabe com folga.
                "num_ctx": 8192,
                "temperature": 0.2,   # baixo: queremos fidelidade às fontes, não criatividade
            },
        }
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=600) as resp:
            for line in resp:                      # o Ollama manda um JSON por linha
                if not line.strip():
                    continue
                data = json.loads(line)
                if "error" in data:
                    raise RuntimeError(f"Ollama: {data['error']}")
                piece = data.get("message", {}).get("content", "")
                if piece:
                    yield piece
                if data.get("done"):
                    break


def get_provider() -> LLMProvider:
    provider = os.environ.get("LLM_PROVIDER", "ollama")
    if provider == "ollama":
        return OllamaProvider()
    raise ValueError(f"LLM_PROVIDER desconhecido: {provider}")

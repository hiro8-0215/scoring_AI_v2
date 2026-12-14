"""Model adapters package."""
from __future__ import annotations

from grader.model_adapters.base import AdapterResponse, ModelAdapter
from grader.model_adapters.deterministic_adapter import DeterministicAdapter
from grader.model_adapters.ollama_adapter import OllamaAdapter
from grader.model_adapters.api_adapter import ApiAdapter

__all__ = [
    "AdapterResponse",
    "ModelAdapter",
    "DeterministicAdapter",
    "OllamaAdapter",
    "ApiAdapter",
]

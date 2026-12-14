"""Factory and client for loading model adapters from config/model_candidates.yaml."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml

from grader.model_adapters.api_adapter import ApiAdapter
from grader.model_adapters.base import ModelAdapter
from grader.model_adapters.deterministic_adapter import DeterministicAdapter
from grader.model_adapters.ollama_adapter import OllamaAdapter
from grader.model_router import TwoStageModelRouter


DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve_portable_llm_paths(entry: dict[str, Any]) -> tuple[Path | None, Path | None, Path | None]:
    """Resolve portable Ollama executable and models dir, preferring bundled `runtime/local-ai-lfm3` inside the repo."""
    bundled_dir = REPO_ROOT / "runtime" / "local-ai-lfm3"
    bundled_exe = bundled_dir / "ollama" / "ollama.exe"
    bundled_models = bundled_dir / "models"
    if bundled_exe.exists() and bundled_models.exists():
        return bundled_exe, bundled_models, bundled_dir

    raw_exe = entry.get("ollama_exe")
    raw_models = entry.get("models_dir")
    raw_rt = entry.get("runtime_dir")
    exe_p = Path(raw_exe) if raw_exe else None
    mod_p = Path(raw_models) if raw_models else None
    rt_p = Path(raw_rt) if raw_rt else None
    return exe_p, mod_p, rt_p


def load_system_prompt(prompt_path: str | Path | None = None) -> str:
    path = Path(prompt_path) if prompt_path else (DEFAULT_CONFIG_DIR / "llm_prompt_v1.txt")
    return path.read_text(encoding="utf-8").strip()


def load_model_candidates(config_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(config_path) if config_path else (DEFAULT_CONFIG_DIR / "model_candidates.yaml")
    if not path.exists():
        return {"default_model": "deterministic", "models": {}}
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def create_model_adapter(
    model_name: str | None = None,
    candidates_config_path: str | Path | None = None,
    allow_external_api: bool = False,
) -> ModelAdapter:
    """Instantiate a ModelAdapter by name from `model_candidates.yaml`."""
    cfg = load_model_candidates(candidates_config_path)
    models_map: dict[str, Any] = cfg.get("models", {})
    selected = model_name or cfg.get("default_model", "lfm3:1.7b-q4_K_M")

    if selected in ("deterministic", "none", "rule-only"):
        return DeterministicAdapter(model_name="deterministic")

    # Resolve alias if configured
    entry = models_map.get(selected, {})
    if "alias_of" in entry:
        selected = entry["alias_of"]
        entry = models_map.get(selected, {})

    adapter_kind = entry.get("adapter")
    if adapter_kind == "deterministic":
        return DeterministicAdapter(model_name=selected)

    if adapter_kind == "router":
        primary = create_model_adapter(entry["primary_model"], candidates_config_path, allow_external_api)
        fallback = create_model_adapter(entry["fallback_model"], candidates_config_path, allow_external_api)
        return TwoStageModelRouter(primary=primary, fallback=fallback)

    if adapter_kind == "api" or selected.startswith("api:"):
        clean_name = selected.split("api:", 1)[-1]
        return ApiAdapter(
            model_name=clean_name,
            api_base_url=entry.get("api_base_url"),
            api_key_env=entry.get("api_key_env", "OPENAI_API_KEY"),
            allow_external_api=allow_external_api,
        )

    if adapter_kind == "ollama" or entry:
        exe_p, mod_p, rt_p = _resolve_portable_llm_paths(entry)
        return OllamaAdapter(
            model_name=selected,
            ollama_model_name=entry.get("ollama_model_name", selected),
            host=entry.get("host", "127.0.0.1:11438"),
            ollama_exe=exe_p,
            models_dir=mod_p,
            runtime_dir=rt_p,
            options=entry.get("options"),
        )

    # Heuristic fallback for ad-hoc Ollama model tags
    default_lfm3_dir = Path.home() / "Documents" / "Codex" / "local-ai-lfm3"
    default_4b_dir = Path.home() / "Documents" / "Codex" / "local-ai-4b"
    if "qwen" in selected.lower():
        return OllamaAdapter(
            model_name=selected,
            ollama_model_name="qwen3.5:4b-q4_K_M" if "4b" in selected.lower() else selected,
            host="127.0.0.1:11435",
            ollama_exe=default_lfm3_dir / "ollama" / "ollama.exe",
            models_dir=default_4b_dir / "models",
            runtime_dir=default_4b_dir,
        )

    return OllamaAdapter(
        model_name=selected,
        ollama_model_name="lfm3-local:1.7b-q4_k_m" if "lfm3" in selected.lower() else selected,
        host="127.0.0.1:11438",
        ollama_exe=default_lfm3_dir / "ollama" / "ollama.exe",
        models_dir=default_lfm3_dir / "models",
        runtime_dir=default_lfm3_dir,
    )

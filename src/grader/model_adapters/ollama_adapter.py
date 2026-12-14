"""Ollama Local LLM Adapter supporting portable local-ai-lfm3 and local-ai-4b runtimes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any
import requests

from grader.model_adapters.base import AdapterResponse, ModelAdapter
from grader.schemas import LLM_INTERPRETATION_JSON_SCHEMA, TestEvidence, validate_llm_output
from grader.static_checks import StaticAnalysisResult


class OllamaAdapter(ModelAdapter):
    """Adapter for local Ollama models (LFM3-1.7B, Qwen3.5-4B, etc.).

    Can either connect to an already-running Ollama instance or automatically
    spawn the portable `ollama.exe` server with the model's `OLLAMA_MODELS` directory.
    """

    def __init__(
        self,
        model_name: str,
        ollama_model_name: str | None = None,
        host: str = "127.0.0.1:11438",
        ollama_exe: str | Path | None = None,
        models_dir: str | Path | None = None,
        runtime_dir: str | Path | None = None,
        options: dict[str, Any] | None = None,
        request_timeout: float = 300.0,
        auto_start_server: bool = True,
    ) -> None:
        self.model_name = model_name
        self.ollama_model_name = ollama_model_name or model_name
        self.adapter_type = "ollama"
        self.host = host
        self.base_url = host if host.startswith("http") else f"http://{host}"
        self.ollama_exe = Path(ollama_exe) if ollama_exe else None
        self.models_dir = Path(models_dir) if models_dir else None
        self.runtime_dir = Path(runtime_dir) if runtime_dir else None
        self.options = options or {
            "num_ctx": 4096,
            "num_predict": 1024,
            "temperature": 0.0,
            "top_k": 50,
            "repeat_penalty": 1.1,
            "seed": 42,
        }
        self.request_timeout = request_timeout
        self.auto_start_server = auto_start_server
        self._owned_process: subprocess.Popen[Any] | None = None
        self._server_version: str | None = None

    def _is_server_ready(self) -> bool:
        try:
            resp = requests.get(f"{self.base_url}/api/version", timeout=2.0)
            if resp.status_code == 200:
                self._server_version = resp.json().get("version")
                return True
        except Exception:
            pass
        return False

    def ensure_server(self) -> None:
        """Ensure the Ollama server for this model is running and ready."""
        if self._is_server_ready():
            return
        if not self.auto_start_server:
            raise RuntimeError(f"Ollama server is not reachable at {self.base_url}")
        if not self.ollama_exe or not self.ollama_exe.exists():
            raise RuntimeError(f"Portable ollama.exe not found at: {self.ollama_exe}")

        env = os.environ.copy()
        host_port = self.base_url.replace("http://", "").replace("https://", "")
        env["OLLAMA_HOST"] = host_port
        if self.models_dir:
            env["OLLAMA_MODELS"] = str(self.models_dir)
        env["OLLAMA_NO_CLOUD"] = "1"
        env["OLLAMA_NUM_PARALLEL"] = "1"
        env["OLLAMA_MAX_LOADED_MODELS"] = "1"
        env["OLLAMA_CONTEXT_LENGTH"] = str(self.options.get("num_ctx", 4096))
        env["OLLAMA_KEEP_ALIVE"] = "5m"

        log_dir = (self.runtime_dir / "logs") if self.runtime_dir else Path.cwd() / "reports"
        log_dir.mkdir(parents=True, exist_ok=True)
        stdout_f = open(log_dir / "grader_ollama.stdout.log", "a", encoding="utf-8")
        stderr_f = open(log_dir / "grader_ollama.stderr.log", "a", encoding="utf-8")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._owned_process = subprocess.Popen(
            [str(self.ollama_exe), "serve"],
            env=env,
            stdout=stdout_f,
            stderr=stderr_f,
            creationflags=creationflags,
        )

        for _ in range(60):
            if self._owned_process.poll() is not None:
                raise RuntimeError("Ollama server process exited unexpectedly on startup.")
            if self._is_server_ready():
                return
            time.sleep(0.5)

        self.close()
        raise RuntimeError(f"Timed out waiting for Ollama server at {self.base_url}")

    def build_user_prompt(
        self,
        assignment_id: str,
        student_code: str,
        criteria_defs: list[dict[str, Any]],
        rubric_rules: dict[str, Any],
        static_res: StaticAnalysisResult,
        evidences: list[TestEvidence],
    ) -> str:
        """Build a compact, structured user prompt within the 4K context window."""
        numbered_lines = [
            f"{idx + 1:3d}: {line}"
            for idx, line in enumerate(student_code.splitlines())
        ]
        numbered_code = "\n".join(numbered_lines[:150])

        criteria_summary = [
            {"id": c["id"], "description": c["description"]}
            for c in criteria_defs
        ]
        c_rules = rubric_rules.get("criteria_rules", {})
        rule_summary = {
            c["id"]: {
                "default_severity": c_rules.get(c["id"], {}).get("default_severity", "major"),
                "default_deduction": c_rules.get(c["id"], {}).get("default_deduction", 4),
                "sub_rules": c_rules.get(c["id"], {}).get("sub_rules", {}),
            }
            for c in criteria_defs
        }
        evidence_list = [
            {
                "case_id": ev.case_id,
                "criterion_id": ev.criterion_id,
                "outcome": ev.outcome,
                "expected": ev.expected,
                "observed": ev.observed,
                "sub_rule": ev.sub_rule,
                "root_cause_hint": ev.root_cause_hint,
            }
            for ev in evidences
        ]

        return (
            f"assignment_id: {assignment_id}\n"
            f"approved_criteria: {json.dumps(criteria_summary, ensure_ascii=False)}\n"
            f"rubric_rules: {json.dumps(rule_summary, ensure_ascii=False)}\n"
            f"static_analysis: {json.dumps(static_res.to_dict(), ensure_ascii=False)}\n"
            f"test_evidences: {json.dumps(evidence_list, ensure_ascii=False)}\n\n"
            f"<STUDENT_CODE>\n{numbered_code}\n</STUDENT_CODE>\n\n"
            "上記の test_evidences と static_analysis に基づき、各条件(criteria)の pass/fail/uncertain と、"
            "fail がある場合の減点項目(issues)を JSON で出力してください。"
            "test_evidences がすべて pass の場合は issues を空配列 [] にしてください。"
        )

    def evaluate(
        self,
        assignment_id: str,
        student_code: str,
        criteria_defs: list[dict[str, Any]],
        rubric_rules: dict[str, Any],
        static_res: StaticAnalysisResult,
        evidences: list[TestEvidence],
        system_prompt: str,
    ) -> AdapterResponse:
        self.ensure_server()
        user_prompt = self.build_user_prompt(
            assignment_id, student_code, criteria_defs, rubric_rules, static_res, evidences
        )
        body = {
            "model": self.ollama_model_name,
            "stream": False,
            "think": False,
            "keep_alive": "5m",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "format": LLM_INTERPRETATION_JSON_SCHEMA,
            "options": self.options,
        }

        started = time.monotonic()
        resp = requests.post(
            f"{self.base_url}/api/chat",
            json=body,
            timeout=self.request_timeout,
        )
        wall = time.monotonic() - started
        resp.raise_for_status()
        data = resp.json()

        raw_content = data.get("message", {}).get("content", "")
        truncated = data.get("done_reason") == "length"
        eval_count = data.get("eval_count") or 0
        eval_duration = data.get("eval_duration") or 0
        tps = (eval_count / (eval_duration / 1e9)) if eval_duration else None

        parsed: dict[str, Any] | None = None
        schema_valid = False
        schema_error: str | None = None
        try:
            parsed = json.loads(raw_content)
            schema_valid, schema_error = validate_llm_output(parsed)
        except Exception as exc:
            schema_error = f"JSON parse error: {exc}"

        return AdapterResponse(
            model_name=self.model_name,
            adapter_type=self.adapter_type,
            raw_text=raw_content,
            parsed_json=parsed,
            schema_valid=schema_valid and not truncated,
            schema_error="Output truncated due to max tokens" if truncated else schema_error,
            truncated=truncated,
            wall_seconds=wall,
            tokens_per_second=tps,
            prompt_tokens=data.get("prompt_eval_count"),
            completion_tokens=eval_count,
            metadata={
                "ollama_model_name": self.ollama_model_name,
                "ollama_version": self._server_version,
                "options": self.options,
                "done_reason": data.get("done_reason"),
            },
        )

    def close(self) -> None:
        if self._owned_process is not None and self._owned_process.poll() is None:
            try:
                requests.post(
                    f"{self.base_url}/api/generate",
                    json={"model": self.ollama_model_name, "stream": False, "keep_alive": 0},
                    timeout=5.0,
                )
            except Exception:
                pass
            self._owned_process.terminate()
            try:
                self._owned_process.wait(timeout=5.0)
            except Exception:
                self._owned_process.kill()
        self._owned_process = None

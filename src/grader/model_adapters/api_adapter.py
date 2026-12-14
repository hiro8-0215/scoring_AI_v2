"""External Cloud/API LLM Adapter with privacy guard."""
from __future__ import annotations

import json
import os
import time
from typing import Any
import requests

from grader.model_adapters.base import AdapterResponse, ModelAdapter
from grader.schemas import LLM_INTERPRETATION_JSON_SCHEMA, TestEvidence, validate_llm_output
from grader.static_checks import StaticAnalysisResult


class ApiAdapter(ModelAdapter):
    """OpenAI-compatible / External REST API Adapter.

    Enforces privacy guard: requires explicit `allow_external_api=True` or
    `GRADER_ALLOW_EXTERNAL_API=1` before sending any student code externally.
    """

    def __init__(
        self,
        model_name: str,
        api_base_url: str | None = None,
        api_key_env: str = "OPENAI_API_KEY",
        allow_external_api: bool = False,
        temperature: float = 0.0,
    ) -> None:
        self.model_name = model_name
        self.adapter_type = "api"
        self.api_base_url = (api_base_url or os.environ.get("GRADER_API_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key_env = api_key_env
        self.allow_external_api = allow_external_api or (os.environ.get("GRADER_ALLOW_EXTERNAL_API") == "1")
        self.temperature = temperature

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
        if not self.allow_external_api:
            raise PermissionError(
                "External API transmission is disabled by default for student code privacy. "
                "Set allow_external_api=True or GRADER_ALLOW_EXTERNAL_API=1 after verifying consent."
            )
        api_key = os.environ.get(self.api_key_env)
        if not api_key:
            raise RuntimeError(f"Missing API key in environment variable: {self.api_key_env}")

        evidence_list = [ev.to_dict() for ev in evidences]
        user_content = (
            f"assignment_id: {assignment_id}\n"
            f"criteria: {json.dumps(criteria_defs, ensure_ascii=False)}\n"
            f"static_analysis: {json.dumps(static_res.to_dict(), ensure_ascii=False)}\n"
            f"test_evidences: {json.dumps(evidence_list, ensure_ascii=False)}\n"
            f"<STUDENT_CODE>\n{student_code}\n</STUDENT_CODE>"
        )

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model_name,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "grading_result",
                    "strict": True,
                    "schema": LLM_INTERPRETATION_JSON_SCHEMA,
                },
            },
        }
        started = time.monotonic()
        resp = requests.post(
            f"{self.api_base_url}/chat/completions",
            headers=headers,
            json=payload,
            timeout=120.0,
        )
        wall = time.monotonic() - started
        resp.raise_for_status()
        data = resp.json()

        choice = data["choices"][0]
        raw_text = choice["message"]["content"]
        truncated = choice.get("finish_reason") == "length"

        parsed = None
        valid = False
        err = None
        try:
            parsed = json.loads(raw_text)
            valid, err = validate_llm_output(parsed)
        except Exception as exc:
            err = str(exc)

        usage = data.get("usage", {})
        return AdapterResponse(
            model_name=self.model_name,
            adapter_type=self.adapter_type,
            raw_text=raw_text,
            parsed_json=parsed,
            schema_valid=valid and not truncated,
            schema_error=err,
            truncated=truncated,
            wall_seconds=wall,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

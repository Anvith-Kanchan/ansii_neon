"""Pluggable, grounded LLM adapter with strict schema validation and deterministic fallback."""
from __future__ import annotations
import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from backend import config


class LLMAdapter:
    def __init__(
        self,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        self.provider = (provider if provider is not None else config.LLM_PROVIDER).lower()
        self.api_key = api_key if api_key is not None else config.LLM_API_KEY
        self.model = model or config.LLM_MODEL
        self.timeout = timeout or config.LLM_TIMEOUT_SECONDS

    def is_enabled(self) -> bool:
        return self.provider in ("openai", "gemini") and bool(self.api_key)

    def _call_openai(self, system_prompt: str, user_prompt: str) -> str:
        url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": self.model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]

    def _call_gemini(self, system_prompt: str, user_prompt: str) -> str:
        model = self.model if "gemini" in self.model else "gemini-2.0-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
        payload = {
            "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
            "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["candidates"][0]["content"]["parts"][0]["text"]

    def classify_ambiguous_bill_items(
        self,
        items: List[Dict[str, Any]],
        allowed_categories: List[str],
        source_text: str,
    ) -> Dict[str, Any]:
        """Attempt grounded semantic classification of uncategorized bill line items."""
        if not items:
            return {"ok": True, "mode": "not_needed", "mappings": {}, "warning": None}
        if not self.is_enabled():
            return {
                "ok": False,
                "mode": "fallback_deterministic",
                "mappings": {},
                "warning": "AI enrichment not configured; deterministic clinical lexicon applied.",
            }

        system_prompt = (
            "You are a medical billing terminology normalizer. "
            "Map each bill item id strictly to one of the allowed categories. "
            'Return JSON: {"mappings": {"<id>": {"category": "...", "rationale": "..."}}}. '
            "Never invent amounts or policy clauses."
        )
        user_prompt = json.dumps(
            {
                "allowed_categories": allowed_categories,
                "items": [{"id": i["id"], "description": i["description"]} for i in items],
            }
        )

        try:
            raw = (
                self._call_openai(system_prompt, user_prompt)
                if self.provider == "openai"
                else self._call_gemini(system_prompt, user_prompt)
            )
            parsed = json.loads(raw)
            mappings = parsed.get("mappings", {})
            if not isinstance(mappings, dict):
                raise ValueError("Invalid mappings format")

            validated: Dict[str, Dict[str, str]] = {}
            for item_id, entry in mappings.items():
                if not isinstance(entry, dict):
                    continue
                cat = entry.get("category")
                if cat in allowed_categories:
                    validated[item_id] = {
                        "category": cat,
                        "rationale": str(entry.get("rationale", ""))[:240],
                    }

            return {"ok": True, "mode": f"ai_{self.provider}", "mappings": validated, "warning": None}
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError, OSError) as exc:
            return {
                "ok": False,
                "mode": "fallback_deterministic",
                "mappings": {},
                "warning": f"AI service unavailable or returned invalid response ({type(exc).__name__}); safely fell back to deterministic rules.",
            }

    @staticmethod
    def verify_excerpt_grounding(excerpt: str, source_text: str) -> bool:
        if not excerpt or not source_text:
            return False
        norm_excerpt = " ".join(excerpt.lower().split())
        norm_source = " ".join(source_text.lower().split())
        return norm_excerpt in norm_source

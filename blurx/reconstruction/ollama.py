"""Optional local LLM reconstruction through Ollama.

No cloud API is required: the provider talks to a locally running Ollama
instance. Output is treated as untrusted: every candidate line must preserve
all non-placeholder characters exactly or it is rejected. Suggestions are
never applied automatically.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from ..config import AISettings
from ..errors import ProviderError
from ..fusion import FusedPage
from ..logging_setup import get_logger
from .base import (
    MARKER,
    ReconstructionOutcome,
    ReconstructionProvider,
    Suggestion,
    build_suggestion,
    extract_slots,
    line_spans,
    mask_line,
)

logger = get_logger("reconstruction.ollama")

_MAX_SPANS_PER_LINE = 6


def _request_json(url: str, payload: dict | None, timeout: float) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    method = "GET"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise ProviderError(
            f"Ollama returned HTTP {exc.code}.",
            hint="Check the Ollama server log for details.",
            details={"detail": detail},
        ) from exc
    except urllib.error.URLError as exc:
        raise ProviderError(
            "Could not reach the local Ollama server.",
            hint="Start Ollama and pull the configured model.",
            details={"reason": str(exc.reason)},
        ) from exc
    except TimeoutError as exc:
        raise ProviderError(
            "Ollama request timed out.",
            hint="Use a smaller model or raise BLURX_AI_OLLAMA_TIMEOUT.",
        ) from exc
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise ProviderError("Ollama returned a non-JSON response.") from exc


def _parse_model_json(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start:end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise ProviderError("The model response was not valid JSON.")


class OllamaProvider(ReconstructionProvider):
    name = "ollama"
    display_name = "Local LLM (Ollama)"
    description = (
        "Asks a locally hosted Ollama model to fill low-confidence tokens. "
        "Every response is structurally validated and shown as a guess only."
    )
    requires_network = True

    def __init__(self, settings: AISettings):
        self.settings = settings

    @property
    def model(self) -> str:
        return self.settings.ollama_model

    def available(self) -> tuple[bool, str]:
        base = self.settings.ollama_url.rstrip("/")
        try:
            payload = _request_json(f"{base}/api/tags", None, timeout=2.0)
        except ProviderError as exc:
            return False, exc.message
        models = {
            str(item.get("name", ""))
            for item in payload.get("models", [])
            if isinstance(item, dict)
        }
        if not models:
            return False, "Ollama is running but no models are installed."
        if self.model not in models and not any(
            name.split(":")[0] == self.model.split(":")[0] for name in models
        ):
            return (
                False,
                f"Model '{self.model}' is not installed. Run: ollama pull {self.model}",
            )
        return True, f"Ollama ready with {self.model}"

    def reconstruct(
        self, page: FusedPage, code, settings: AISettings
    ) -> ReconstructionOutcome:
        started = time.perf_counter()
        grouped = line_spans(code)
        lines = code.text.splitlines()
        if not grouped:
            return ReconstructionOutcome(
                provider=self.name,
                status="ok",
                message="No low-confidence tokens were found; nothing to reconstruct.",
                duration_ms=(time.perf_counter() - started) * 1000,
                model=self.model,
            )

        selected: list[tuple[int, str, list]] = []
        for line_index in sorted(grouped):
            if line_index >= len(lines):
                continue
            spans = grouped[line_index][:_MAX_SPANS_PER_LINE]
            if not spans:
                continue
            selected.append((line_index, mask_line(lines[line_index], spans), spans))
            if len(selected) >= settings.max_suggestions:
                break

        context: dict[str, str] = {}
        for line_index, _, _ in selected:
            for neighbour in range(
                max(0, line_index - 2), min(len(lines), line_index + 3)
            ):
                if neighbour != line_index:
                    context[f"{neighbour}"] = lines[neighbour]

        payload = {
            "language": code.language,
            "content": "source code" if code.is_code_like else "text",
            "marker": MARKER,
            "lines": [
                {"index": line_index, "masked": masked}
                for line_index, masked, _ in selected
            ],
            "context": context,
        }
        prompt = (
            "You are an OCR post-processing assistant. The OCR engine marked "
            f"low-confidence tokens with {MARKER}.\n"
            "Infer only those marked tokens from local context.\n"
            "Rules:\n"
            f"1. Replace every {MARKER} with the most likely token, or leave {MARKER} "
            "unchanged if you are unsure.\n"
            "2. Never add, remove, reorder or alter any character outside a marker.\n"
            "3. Preserve indentation and whitespace exactly.\n"
            "4. These are low-confidence OCR tokens, not redactions. Do not invent "
            "content that is not supported by context.\n"
            '5. Return JSON only, exactly: {"lines": {"<index>": "<full corrected line>"}}\n'
            "Input:\n"
            + json.dumps(payload, ensure_ascii=False)
        )

        base = self.settings.ollama_url.rstrip("/")
        response = _request_json(
            f"{base}/api/generate",
            {
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.1, "top_p": 0.9, "num_predict": 1024},
            },
            timeout=settings.ollama_timeout,
        )
        raw = response.get("response", "")
        if not isinstance(raw, str) or not raw.strip():
            raise ProviderError("Ollama returned an empty response.")
        parsed = _parse_model_json(raw)
        candidate_lines = parsed.get("lines", parsed)
        if isinstance(candidate_lines, list):
            mapping = {
                str(item.get("index")): item.get("text") or item.get("line")
                for item in candidate_lines
                if isinstance(item, dict)
            }
        elif isinstance(candidate_lines, dict):
            mapping = candidate_lines
        else:
            raise ProviderError("The model JSON did not contain a 'lines' mapping.")

        suggestions: list[Suggestion] = []
        rejected = 0
        unchanged = 0
        for line_index, masked, spans in selected:
            output = mapping.get(str(line_index))
            if not isinstance(output, str):
                rejected += 1
                continue
            output = output.rstrip("\r\n")
            values = extract_slots(masked, output)
            if values is None:
                rejected += 1
                continue
            if any(value == MARKER for value in values):
                unchanged += 1
                continue
            suggestion = build_suggestion(
                provider=f"{self.name}:{self.model}",
                confidence=0.35,
                rationale=(
                    f"Local model '{self.model}' proposed replacements for "
                    f"low-confidence tokens on line {line_index + 1}. "
                    "This is an AI guess, not recovered text."
                ),
                line_index=line_index,
                line=lines[line_index],
                spans=spans,
                values=values,
            )
            if suggestion is None:
                unchanged += 1
                continue
            suggestions.append(suggestion)

        message = (
            f"Model proposed {len(suggestions)} suggestion(s)."
            if suggestions
            else "The model did not produce a usable suggestion."
        )
        if rejected:
            message += f" {rejected} response(s) were rejected by the safety validator."
        if unchanged:
            message += f" {unchanged} line(s) were left unchanged."
        logger.info(
            "Ollama reconstruction: %d suggestions, %d rejected, %d unchanged",
            len(suggestions),
            rejected,
            unchanged,
        )
        return ReconstructionOutcome(
            provider=self.name,
            status="ok",
            message=message,
            suggestions=suggestions,
            rejected=rejected,
            duration_ms=(time.perf_counter() - started) * 1000,
            model=self.model,
        )

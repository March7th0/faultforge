"""Strict zero-fallback M Plan `mcode exec` runner and Python extractor for FaultForge."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "MANAGED_MODELS",
    "McodeExecRunner",
    "TurnResult",
    "extract_python_code",
]

MANAGED_MODELS: tuple[str, ...] = (
    "minimax/MiniMax-M4",
    "minimax/MiniMax-M3.1-Flash",
)

_PY_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


@dataclass
class TurnResult:
    raw_output: str
    session_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    total_tokens: int = 0
    duration_ms: float = 0.0
    provider_kind: str | None = None
    actual_model: str | None = None


def _extract_exec_result(stdout: str) -> Mapping[str, Any] | None:
    stripped = stdout.strip()
    if not stripped:
        return None
    for line in reversed(stripped.splitlines()):
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, Mapping) and (
            obj.get("type") == "exec.result" or "data" in obj or "usage" in obj
        ):
            return obj
    try:
        obj = json.loads(stripped)
        if isinstance(obj, Mapping):
            return obj
    except json.JSONDecodeError:
        return None
    return None


def _first_text(body: Mapping[str, Any]) -> str:
    for key in ("finalMessage", "lastMessage", "text", "output", "message", "content"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def extract_python_code(text: str) -> str:
    if not text:
        return ""
    blocks = [m.group(1).strip() for m in _PY_FENCE_RE.finditer(text)]
    if blocks:
        for blk in reversed(blocks):
            if "class " in blk or "def " in blk:
                return blk
        return blocks[-1]
    return text.strip()


class McodeExecRunner:
    """Drives `mcode exec` strictly with native zero-fallback M Plan models."""

    def __init__(self, mcode_path: str | None = None) -> None:
        self._mcode_path = mcode_path

    def resolve_executable(self) -> str:
        resolved = self._mcode_path or shutil.which("mcode")
        if not resolved:
            raise RuntimeError("could not resolve 'mcode' executable on PATH")
        return resolved

    @staticmethod
    def validate_model(model: str) -> None:
        if not isinstance(model, str) or model not in MANAGED_MODELS:
            raise ValueError(f"model must be one of {MANAGED_MODELS}, got {model!r}")
        if "custom_provider" in model:
            raise ValueError(f"custom_provider models are forbidden: {model!r}")

    @staticmethod
    def assert_no_model_fallback(
        payload: Mapping[str, Any], requested_model: str, actual_model: str | None
    ) -> None:
        data = payload.get("data")
        body: Mapping[str, Any] = data if isinstance(data, Mapping) else payload
        replacement = body.get("modelReplacement") or payload.get("modelReplacement")
        if replacement:
            raise RuntimeError(
                f"silent model fallback rejected: requested={requested_model}, "
                f"actual={actual_model}, replacement={replacement!r}"
            )
        if not actual_model or actual_model != requested_model:
            raise RuntimeError(
                f"silent/missing model fallback rejected: requested={requested_model}, actual={actual_model}"
            )

    def build_argv(
        self,
        executable: str,
        model: str,
        session_id: str | None,
        cwd: Path,
        timeout_s: int,
        effort: str | None = None,
    ) -> list[str]:
        self.validate_model(model)
        argv = [
            executable,
            "exec",
            "--input",
            "-",
            "--cwd",
            str(cwd),
            "--model",
            model,
            "--permission",
            "off",
            "--output-format",
            "json",
            "--timeout",
            f"{timeout_s}s",
        ]
        if effort and model == "minimax/MiniMax-M4":
            argv.extend(["--effort", effort])
        if session_id:
            argv.extend(["--session", session_id])
        else:
            argv.extend(["--mode", "lightweight"])
        return argv

    def run_turn(
        self,
        prompt: str,
        model: str,
        session_id: str | None,
        cwd: Path,
        timeout_s: int = 180,
        effort: str | None = None,
    ) -> TurnResult:
        self.validate_model(model)
        executable = self.resolve_executable()
        argv = self.build_argv(executable, model, session_id, cwd, timeout_s, effort=effort)
        last_error = "unknown failure"
        for _attempt in range(2):
            started = time.perf_counter()
            try:
                completed = subprocess.run(
                    argv,
                    input=prompt,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    capture_output=True,
                    timeout=timeout_s + 30,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                last_error = f"mcode exec timed out after {timeout_s + 30}s"
                continue
            duration_ms = (time.perf_counter() - started) * 1000.0
            stdout = completed.stdout or ""
            stderr = completed.stderr or ""
            if completed.returncode == 3 or "Sign in to MiniMax" in (stdout + stderr):
                raise RuntimeError(
                    f"mcode authentication required (exit={completed.returncode}): {stderr[:300]}"
                )
            payload = _extract_exec_result(stdout)
            if payload is None:
                last_error = (
                    "no exec.result JSON found in mcode stdout "
                    f"(exit={completed.returncode}, stderr={stderr[:300]!r})"
                )
                continue
            body_raw = payload.get("data")
            body: Mapping[str, Any] = body_raw if isinstance(body_raw, Mapping) else payload
            usage = body.get("usage") if isinstance(body.get("usage"), Mapping) else {}
            total_tok = int(
                usage.get("totalTokens")
                or usage.get("total_tokens")
                or (
                    int(usage.get("inputTokens") or usage.get("input_tokens") or 0)
                    + int(usage.get("outputTokens") or usage.get("output_tokens") or 0)
                    + int(usage.get("cacheReadTokens") or usage.get("cache_read_tokens") or 0)
                )
            )
            if (
                payload.get("ok") is False
                or body.get("isError") is True
                or (not _first_text(body) and total_tok == 0)
            ):
                last_error = (
                    f"mcode returned error/empty payload (exit={completed.returncode}): "
                    f"{str(body)[:300]!r}"
                )
                continue
            turn_res = self._to_turn_result(payload, duration_ms)
            self.assert_no_model_fallback(payload, model, turn_res.actual_model)
            return turn_res
        raise RuntimeError(f"mcode exec failed: {last_error}")

    @staticmethod
    def _to_turn_result(payload: Mapping[str, Any], duration_ms: float) -> TurnResult:
        data = payload.get("data")
        body: Mapping[str, Any] = data if isinstance(data, Mapping) else payload
        usage = body.get("usage") if isinstance(body.get("usage"), Mapping) else {}
        input_tokens = int(usage.get("inputTokens") or usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("outputTokens") or usage.get("output_tokens") or 0)
        cache_read = int(usage.get("cacheReadTokens") or usage.get("cache_read_tokens") or 0)
        total = int(
            usage.get("totalTokens")
            or usage.get("total_tokens")
            or (input_tokens + output_tokens + cache_read)
        )
        session_id = body.get("session_id") or body.get("sessionId") or payload.get("session_id")
        model_obj = body.get("model")
        if isinstance(model_obj, Mapping):
            provider_kind = (
                str(model_obj.get("providerKind") or body.get("provider_kind") or "") or None
            )
            pid = model_obj.get("providerId")
            mid = model_obj.get("modelId")
            actual_model = f"{pid}/{mid}" if (pid and mid) else None
        else:
            provider_kind = str(body.get("provider_kind") or payload.get("provider") or "") or None
            actual_model = str(model_obj or body.get("actual_model") or "") or None
        return TurnResult(
            raw_output=_first_text(body),
            session_id=str(session_id) if session_id else None,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read,
            total_tokens=total,
            duration_ms=round(duration_ms, 3),
            provider_kind=provider_kind,
            actual_model=actual_model,
        )

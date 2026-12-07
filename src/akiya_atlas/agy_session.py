"""Antigravity CLI (`agy`) のプロジェクト分離・常設会話再利用・使い捨て会話掃除ヘルパー。"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from akiya_atlas.env_config import get_setting

DEFAULT_AGY_PROJECT = "akiya-atlas"
DEFAULT_MAX_SESSION_TURNS = 8
DEFAULT_MAX_INPUT_TOKENS = 45_000
COMPACT_THRESHOLD_TOKENS = 28_000

_QUOTA_ERR_RE = re.compile(
    r"RESOURCE_EXHAUSTED|Individual quota reached|quota exceeded|\"error_code\":\s*429",
    re.I,
)


def resolve_agy_project(root: Path | None = None) -> str:
    """使用する Antigravity プロジェクト ID/名を返す（既定: `akiya-atlas`）。"""
    if root is None:
        return os.environ.get("AGY_PROJECT", "").strip() or DEFAULT_AGY_PROJECT
    return get_setting(root, "AGY_PROJECT", DEFAULT_AGY_PROJECT).strip() or DEFAULT_AGY_PROJECT


def extract_agy_envelope(stdout: str) -> dict[str, Any] | None:
    """`agy --output-format json` の標準出力から JSON エンベロープ辞書を取り出す。"""
    trimmed = stdout.strip()
    if not trimmed:
        return None
    try:
        parsed = json.loads(trimmed)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass

    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", trimmed, re.I)
    if fenced:
        try:
            parsed = json.loads(fenced.group(1))
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass

    brace = re.search(r"\{[\s\S]*\}", trimmed)
    if brace:
        try:
            parsed = json.loads(brace.group(0))
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return None


def cleanup_ephemeral_conversation(agy_bin: str, stdout: str) -> bool:
    """単発抽出などで作られた使い捨て会話を `agy conversations clean -y` で即時削除する。"""
    envelope = extract_agy_envelope(stdout)
    if not isinstance(envelope, dict):
        return False
    conv_id = envelope.get("conversation_id")
    if not isinstance(conv_id, str) or not conv_id.strip():
        return False
    try:
        proc = subprocess.run(
            [agy_bin, "conversations", "clean", "-y", conv_id.strip()],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _load_session_state(session_path: Path) -> dict[str, Any]:
    if not session_path.is_file():
        return {}
    try:
        data = json.loads(session_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_session_state(session_path: Path, state: dict[str, Any]) -> None:
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _resolve_max_turns(root: Path) -> int:
    raw = get_setting(root, "AGY_MAX_SESSION_TURNS", str(DEFAULT_MAX_SESSION_TURNS))
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_MAX_SESSION_TURNS


def compact_conversation(agy_bin: str, conv_id: str) -> bool:
    """肥大化した常設会話のコンテキストを圧縮する。"""
    cid = conv_id.strip()
    if not cid:
        return False
    try:
        proc = subprocess.run(
            [agy_bin, "conversations", "compact", "-y", "--delete-backups", cid],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run_persistent_agy_turn(
    root: Path,
    agy_bin: str,
    *,
    prompt: str,
    extra_args: list[str],
    timeout_seconds: int,
    max_input_tokens: int = DEFAULT_MAX_INPUT_TOKENS,
    model: str = "",
) -> subprocess.CompletedProcess[str]:
    """プロジェクト固有の常設会話を継続利用して `agy -p` を実行し、セッション状態を更新する。"""
    project_id = resolve_agy_project(root)
    session_path = root / "logs" / "agy_session.json"
    max_turns = _resolve_max_turns(root)
    state = _load_session_state(session_path)

    prev_turns = _safe_int(state.get("turnCount"), 0)
    prev_tokens = _safe_int(state.get("lastInputTokens"), 0)
    raw_saved_id = state.get("conversationId")
    saved_id = ""
    if (
        isinstance(raw_saved_id, str)
        and raw_saved_id.strip()
        and state.get("projectId") == project_id
        and prev_turns < max_turns
        and prev_tokens < max_input_tokens
    ):
        saved_id = raw_saved_id.strip()

    def _build_args(conv_id: str) -> list[str]:
        args = [agy_bin, "-p", prompt, "--project", project_id]
        eff_model = model.strip()
        if eff_model:
            args.extend(["--model", eff_model])
        if conv_id:
            args.extend(["--conversation", conv_id])
        args.extend(["--output-format", "json", *extra_args])
        return args

    run_cwd = str(root)
    proc = subprocess.run(
        _build_args(saved_id),
        cwd=run_cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
    )

    if saved_id and proc.returncode != 0:
        combined = f"{proc.stderr}\n{proc.stdout}"
        if not _QUOTA_ERR_RE.search(combined):
            prev_turns = 0
            proc = subprocess.run(
                _build_args(""),
                cwd=run_cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
            )

    if proc.returncode == 0:
        envelope = extract_agy_envelope(proc.stdout)
        conv_id = envelope.get("conversation_id") if isinstance(envelope, dict) else None
        if isinstance(conv_id, str) and conv_id.strip():
            cid = conv_id.strip()
            turns = _safe_int(envelope.get("num_turns"), prev_turns + 1)
            usage = envelope.get("usage")
            in_tokens = _safe_int(usage.get("input_tokens") if isinstance(usage, dict) else 0, 0)
            rotate = turns >= max_turns or in_tokens >= max_input_tokens
            if not rotate and in_tokens >= COMPACT_THRESHOLD_TOKENS:
                compact_conversation(agy_bin, cid)
            _save_session_state(
                session_path,
                {
                    "projectId": project_id,
                    "conversationId": "" if rotate else cid,
                    "turnCount": 0 if rotate else turns,
                    "lastInputTokens": 0 if rotate else in_tokens,
                    "updatedAt": datetime.now(UTC).replace(microsecond=0).isoformat(),
                },
            )

    return proc

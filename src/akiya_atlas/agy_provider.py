"""Antigravity CLI (`agy`) を使った API キー不要の構造化 JSON 抽出プロバイダ。

`sitemill.extract.llm.base.LLMProvider` プロトコルを実装し、外部の有料 LLM API
（`ANTHROPIC_API_KEY` 等）を一切使わずに自治体ページの物件・補助制度抽出を行う。

特徴:
- 隔離された一時ディレクトリを `cwd` にして実行するため、リポジトリ本体への副作用が無い。
- ページ本文が長い場合（6,000文字超）は一時ファイル経由で渡し、OS の引数長上限を回避する。
- クォータ上限（429 / `RESOURCE_EXHAUSTED`）を検知したらサーキットブレーカーを開き、
  無駄な連続呼び出しを止めて常駐エージェントに自動再開時刻を伝える。
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from sitemill.extract.llm.base import LLMError, LLMProvider, LLMResult
from sitemill.extract.llm.cache import CachingProvider
from sitemill.settings import Workspace

from akiya_atlas.agy_session import cleanup_ephemeral_conversation, resolve_agy_project
from akiya_atlas.ai_analyst import resolve_agy_binary
from akiya_atlas.env_config import get_setting

INLINE_PROMPT_MAX_CHARS = 6_000
DEFAULT_PRINT_TIMEOUT = "180s"
DEFAULT_SUBPROCESS_TIMEOUT = 210
DEFAULT_EXTRACT_MODEL = "gemini-4-hydrogen-low"

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\r[^\n]*\r|\r")
_WEEKLY_QUOTA_RE = re.compile(r"Gemini Models\s+Weekly Limit Remaining\s+(\d+)%", re.I)
_5H_QUOTA_RE = re.compile(r"Gemini Models\s+Five Hour Limit Remaining\s+(\d+)%", re.I)
_MODEL_EFFORT_SUFFIX_RE = re.compile(r"(?:-(?:low|medium|high|xhigh|max)$|orchestrator)", re.I)


def get_agy_gemini_quota_remaining(agy_bin: str) -> tuple[int | None, int | None]:
    """`agy usage` から `(週次残枠%, 5時間残枠%)` を取得する（失敗時は `(None, None)`）。"""
    if not agy_bin:
        return None, None
    try:
        proc = subprocess.run(
            [agy_bin, "usage"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        clean = _ANSI_RE.sub("", f"{proc.stdout}\n{proc.stderr}")
        wm = _WEEKLY_QUOTA_RE.search(clean)
        fm = _5H_QUOTA_RE.search(clean)
        return (int(wm.group(1)) if wm else None, int(fm.group(1)) if fm else None)
    except (OSError, subprocess.SubprocessError):
        return None, None


class AgyQuotaExhaustedError(LLMError):
    """Antigravity CLI の一時利用枠（クォータ）上限に達したことを表す例外。"""

    def __init__(self, message: str, reset_delay_seconds: int) -> None:
        super().__init__(message)
        self.reset_delay_seconds = reset_delay_seconds


class AgyDailyBudgetReachedError(LLMError):
    """キャッシュミスによる 1 日の実 AI 呼び出し回数上限に達したことを表す例外。"""


def parse_agy_quota_delay(raw_error: str) -> int | None:
    """`agy` のエラー文字列からクォータ回復までの待機秒数（+2分バッファ）を抽出する。"""
    if not re.search(
        r"RESOURCE_EXHAUSTED|Individual quota reached|quota exceeded|\"error_code\":\s*429",
        raw_error,
        re.I,
    ):
        return None

    m = re.search(r"Resets in\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?", raw_error, re.I)
    if m and (m.group(1) or m.group(2) or m.group(3)):
        total = (
            int(m.group(1) or 0) * 3600
            + int(m.group(2) or 0) * 60
            + int(m.group(3) or 0)
        )
        if total > 0:
            return min(6 * 3600, max(180, total + 120))
    return 3600


def _try_parse_json_dict(text: str) -> dict[str, Any] | None:
    trimmed = text.strip()
    if not trimmed:
        return None
    try:
        parsed = json.loads(trimmed)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass

    # コードブロック ```json ... ``` や前後の説明文が混ざった場合の抽出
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


def extract_structured_payload(stdout: str) -> dict[str, Any] | None:
    """`agy -p --output-format json` の標準出力から構造化 JSON 辞書を取り出す。"""
    envelope = _try_parse_json_dict(stdout)
    if envelope is None:
        return None

    structured = envelope.get("structured_output")
    if isinstance(structured, dict):
        return structured
    if isinstance(structured, str):
        parsed = _try_parse_json_dict(structured)
        if parsed is not None:
            return parsed

    resp = envelope.get("response")
    if isinstance(resp, dict):
        return resp
    if isinstance(resp, str):
        parsed = _try_parse_json_dict(resp)
        if parsed is not None:
            return parsed

    # envelope 自体が直接スキーマ出力（listings / subsidies 等）である場合
    if "response" not in envelope and "structured_output" not in envelope:
        return envelope
    return None


class AgyLLMProvider:
    """Antigravity CLI (`agy`) を使って構造化抽出を行う `LLMProvider` 実装。"""

    name = "agy"

    def __init__(
        self,
        agy_bin: str,
        *,
        work_base_dir: Path | None = None,
        agy_model: str = "",
        effort: str = "",
        agy_project: str = "",
        timeout_seconds: int = DEFAULT_SUBPROCESS_TIMEOUT,
        max_uncached_calls: int | None = None,
    ) -> None:
        self.agy_bin = agy_bin
        self.work_base_dir = work_base_dir
        self.agy_model = agy_model.strip()
        self.effort = effort.strip()
        self.agy_project = agy_project.strip()
        self.timeout_seconds = timeout_seconds
        self.max_uncached_calls = max_uncached_calls
        self.uncached_calls = 0
        self._lock = threading.Lock()
        self.quota_reset_seconds: int | None = None
        self.quota_error_message: str = ""

    @property
    def quota_exhausted(self) -> bool:
        return self.quota_reset_seconds is not None

    @property
    def budget_exhausted(self) -> bool:
        return (
            self.max_uncached_calls is not None
            and self.uncached_calls >= self.max_uncached_calls
        )

    def _trip_quota_breaker(self, delay: int, message: str) -> None:
        with self._lock:
            if self.quota_reset_seconds is None or delay > self.quota_reset_seconds:
                self.quota_reset_seconds = delay
                self.quota_error_message = message[:300]

    def _build_prompt(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        input_file_name: str | None,
        include_schema_in_text: bool,
    ) -> str:
        parts = [
            "あなたは自治体空き家バンク・補助制度の構造化データ抽出エンジンです。",
            "ファイルの編集やシェルコマンドの実行は一切行わず、"
            "与えられたページ本文から指定のJSONスキーマに厳密に従うJSONオブジェクトのみを返してください。",
            "",
            "【抽出ルール（System指示）】",
            system.strip(),
            "",
        ]
        if input_file_name:
            parts.extend(
                [
                    "【抽出対象ページ】",
                    f"カレントディレクトリ内の `{input_file_name}` に"
                    "ページURL・種別・本文が入っています。"
                    "必ずそのファイル全文を読み取って抽出してください。",
                ]
            )
        else:
            parts.extend(["【抽出対象ページ】", user.strip()])

        if include_schema_in_text:
            parts.extend(
                [
                    "",
                    "【出力JSONスキーマ（厳守・コードブロック不要）】",
                    json.dumps(schema, ensure_ascii=False),
                ]
            )
        return "\n".join(parts)

    def _invoke_agy(
        self,
        *,
        cwd: Path,
        prompt: str,
        schema_path: Path | None,
    ) -> subprocess.CompletedProcess[str]:
        print_timeout = f"{max(60, self.timeout_seconds - 20)}s"
        args = [
            self.agy_bin,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--print-timeout",
            print_timeout,
            "--disable-slash-commands",
        ]
        if schema_path is not None:
            args.extend(["--json-schema", str(schema_path)])
        if self.agy_project:
            args.extend(["--project", self.agy_project])
        if self.agy_model:
            args.extend(["--model", self.agy_model])
        if self.effort and not _MODEL_EFFORT_SUFFIX_RE.search(self.agy_model):
            args.extend(["--effort", self.effort])

        proc = subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.timeout_seconds,
        )
        cleanup_ephemeral_conversation(self.agy_bin, proc.stdout)
        return proc

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        model: str,
        max_tokens: int,
        temperature: float | None,
    ) -> LLMResult:
        del max_tokens, temperature  # agy CLI 側の制御に委ねる
        if self.quota_reset_seconds is not None:
            raise AgyQuotaExhaustedError(
                f"Antigravity 利用枠回復待ちのためスキップ: {self.quota_error_message}",
                self.quota_reset_seconds,
            )

        with self._lock:
            if (
                self.max_uncached_calls is not None
                and self.uncached_calls >= self.max_uncached_calls
            ):
                raise AgyDailyBudgetReachedError(
                    f"日次 agy 実呼び出し上限 ({self.max_uncached_calls}回) に"
                    "到達したため次回巡回へ繰り越します"
                )
            self.uncached_calls += 1

        base_dir = self.work_base_dir
        if base_dir is not None:
            base_dir.mkdir(parents=True, exist_ok=True)

        effective_model = self.agy_model or "agy-default"

        with tempfile.TemporaryDirectory(
            prefix="agy_ext_",
            dir=str(base_dir) if base_dir is not None else None,
        ) as tmp_str:
            tmp_dir = Path(tmp_str)
            schema_path = tmp_dir / "schema.json"
            schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")

            input_file_name: str | None = None
            if len(system) + len(user) > INLINE_PROMPT_MAX_CHARS:
                input_file_name = "page_input.txt"
                (tmp_dir / input_file_name).write_text(user, encoding="utf-8")

            prompt = self._build_prompt(
                system=system,
                user=user,
                schema=schema,
                input_file_name=input_file_name,
                include_schema_in_text=False,
            )
            try:
                proc = self._invoke_agy(cwd=tmp_dir, prompt=prompt, schema_path=schema_path)
            except subprocess.TimeoutExpired as exc:
                raise LLMError(f"agy CLI がタイムアウトしました ({self.timeout_seconds}s)") from exc
            except OSError as exc:
                raise LLMError(f"agy CLI の起動に失敗しました: {exc}") from exc

            combined_err = f"{proc.stderr}\n{proc.stdout}".strip()
            quota_delay = parse_agy_quota_delay(combined_err)
            if quota_delay is not None:
                self._trip_quota_breaker(quota_delay, combined_err)
                raise AgyQuotaExhaustedError(
                    f"Antigravity CLI クォータ上限に到達（約{round(quota_delay / 60)}分後に回復）",
                    quota_delay,
                )

            data = extract_structured_payload(proc.stdout) if proc.returncode == 0 else None

            # --json-schema の記法差異等で失敗した場合のみ、テキスト内スキーマ指定で1回再試行
            if data is None:
                fallback_prompt = self._build_prompt(
                    system=system,
                    user=user,
                    schema=schema,
                    input_file_name=input_file_name,
                    include_schema_in_text=True,
                )
                try:
                    proc2 = self._invoke_agy(
                        cwd=tmp_dir, prompt=fallback_prompt, schema_path=None
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    raise LLMError(f"agy CLI 再試行に失敗しました: {exc}") from exc

                combined_err2 = f"{proc2.stderr}\n{proc2.stdout}".strip()
                quota_delay2 = parse_agy_quota_delay(combined_err2)
                if quota_delay2 is not None:
                    self._trip_quota_breaker(quota_delay2, combined_err2)
                    raise AgyQuotaExhaustedError(
                        "Antigravity CLI クォータ上限に到達"
                        f"（約{round(quota_delay2 / 60)}分後に回復）",
                        quota_delay2,
                    )
                if proc2.returncode != 0:
                    raise LLMError(
                        f"agy CLI エラー (exit {proc2.returncode}): {combined_err2[:280]}"
                    )
                data = extract_structured_payload(proc2.stdout)

            if not isinstance(data, dict):
                raise LLMError(
                    f"agy CLI から有効な JSON を取得できませんでした: {combined_err[:240]}"
                )

            for req_key in schema.get("required") or []:
                if req_key not in data:
                    raise LLMError(f"agy CLI の応答に必須キー '{req_key}' がありません")

            return LLMResult(
                data=data,
                model=effective_model or model,
                provider=self.name,
                input_tokens=0,
                output_tokens=0,
                cached=False,
                raw_text=json.dumps(data, ensure_ascii=False),
            )


def make_agy_provider(
    ws: Workspace, *, max_uncached_calls: int | None = None
) -> tuple[LLMProvider, AgyLLMProvider]:
    """`CachingProvider` で包んだ `LLMProvider` と、状態参照用の生 `AgyLLMProvider` を返す。"""
    agy_bin = resolve_agy_binary(ws.root)
    if not agy_bin:
        raise LLMError(
            "ホスト上に Antigravity CLI (`agy`) が見つかりません。"
            "Antigravity CLI をインストールするか `.env` の `AGY_BIN` を設定してください。"
        )
    agy_model = get_setting(ws.root, "AGY_EXTRACT_MODEL", DEFAULT_EXTRACT_MODEL)
    agy_effort = get_setting(ws.root, "AGY_EXTRACT_EFFORT", "low")
    work_dir = ws.root / "logs" / "agy_tmp"
    raw_provider = AgyLLMProvider(
        agy_bin,
        work_base_dir=work_dir,
        agy_model=agy_model,
        effort=agy_effort,
        agy_project=resolve_agy_project(ws.root),
        max_uncached_calls=max_uncached_calls,
    )
    cached: LLMProvider = CachingProvider(raw_provider, ws.llm_cache_dir)
    return cached, raw_provider

"""日次パイプラインの Extract 実行結果を検査し、LLM 認証・残高エラー時のデータ劣化を防ぐ。

`ANTHROPIC_API_KEY` の失効（HTTP 401/403）や残高切れが発生した際、`sitemill extract` は
エラーを記録しつつ終了コード 0 で進むため、そのまま Heal や Commit を走らせると未抽出ページが
連鎖的に劣化しうる。本スクリプトは `latest-extract.json` と `extract` ステップの結果を検査し、
異常時は `healthy=false` を出力して既存データを保護したままサイトのビルド・公開を継続させる。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

_FATAL_LLM_RE = re.compile(
    r"HTTP\s*(?:401|402|403)\b"
    r"|authentication_error"
    r"|invalid\s+x-api-key"
    r"|credit\s+balance\s+is\s+too\s+low"
    r"|permission_error"
    r"|api_key.*(?:missing|invalid)",
    re.I,
)


def inspect_extract_run(
    latest_extract_path: Path, *, extract_outcome: str = "success"
) -> tuple[bool, str]:
    """`(healthy, reason)` を返す。正常時は `(True, "ok")`."""
    if extract_outcome == "failure":
        return (
            False,
            "Extract ステップが異常終了しました（ANTHROPIC_API_KEY 未設定または実行エラー）",
        )

    if not latest_extract_path.is_file():
        return True, "ok"

    try:
        data = json.loads(latest_extract_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"latest-extract.json の読み取りに失敗しました: {exc}"

    errors = [str(e) for e in (data.get("errors") or [])]
    counts = data.get("counts") or {}
    ext_counts = counts.get("extract") or {}
    llm_errors = int(ext_counts.get("llm_errors") or 0)
    extracted_pages = int(ext_counts.get("pages") or 0)

    for err in errors:
        if _FATAL_LLM_RE.search(err):
            sample = err[:180]
            return (
                False,
                f"LLM API の認証または残高エラーを検知しました（{llm_errors}件）: {sample}",
            )

    if llm_errors >= 5 and extracted_pages == 0:
        sample = errors[0][:180] if errors else "詳細不明"
        return (
            False,
            f"LLM 抽出が全件失敗しました（llm_errors={llm_errors}, pages=0）: {sample}",
        )

    return True, "ok"


def _write_github_output(healthy: bool, reason: str) -> None:
    out_path = os.environ.get("GITHUB_OUTPUT")
    if out_path:
        clean_reason = re.sub(r"[\r\n]+", " ", reason).strip()
        with open(out_path, "a", encoding="utf-8") as fh:
            fh.write(f"healthy={'true' if healthy else 'false'}\n")
            fh.write(f"reason={clean_reason}\n")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and not healthy:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(
                "### ⚠️ LLM 抽出スキップ（既存データを保護して公開を継続）\n\n"
                f"- 理由: {reason}\n"
                "- 対応: GitHub Secrets の `ANTHROPIC_API_KEY` を有効なキーに更新してください。"
                "更新されるまでの間も、既存の掲載データとサイト公開は停止せず維持されます。\n\n"
            )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--report",
        default="data/runs/latest-extract.json",
        type=Path,
        help="sitemill extract の最新実行レポート JSON",
    )
    ap.add_argument(
        "--extract-outcome",
        default="success",
        help="GitHub Actions の steps.extract.outcome",
    )
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    healthy, reason = inspect_extract_run(args.report, extract_outcome=args.extract_outcome)
    _write_github_output(healthy, reason)
    if healthy:
        print("Extract 健全性チェック OK")
    else:
        print(f"::warning::Extract 健全性チェックによりデータ更新を保護スキップします: {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

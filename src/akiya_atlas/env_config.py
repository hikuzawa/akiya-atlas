"""アクセス解析・メール配信・常駐AIエージェント用の設定読み込み。

sitemill の方針（CLAUDE.md）に従い、秘密情報・環境設定はリポジトリ直下の `.env` と
プロセス環境変数のみから読み込む（パスワードマネージャーや外部パスは探索しない）。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
_GA4_ID_RE = re.compile(r"^G-[A-Z0-9]{4,20}$", re.I)
_ADSENSE_ID_RE = re.compile(r"^ca-pub-\d{10,24}$", re.I)


def read_dotenv_dict(root: Path) -> dict[str, str]:
    """`root/.env` を辞書として読む。環境変数が既にあれば環境変数を優先する。"""
    values: dict[str, str] = {}
    env_path = root / ".env"
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            m = _ENV_LINE.match(line)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            elif " #" in val:
                val = val.split(" #", 1)[0].strip()
            values[key] = val
    return values


def get_setting(root: Path, key: str, default: str = "") -> str:
    """環境変数または `root/.env` から `key` の値を取得する（空文字は default 扱い）。"""
    if key in os.environ:
        val = os.environ[key].strip()
        return val if val else default
    dotenv = read_dotenv_dict(root)
    val = dotenv.get(key, "").strip()
    return val if val else default


def resolve_ga4_measurement_id(root: Path) -> str | None:
    """公開ページに埋め込む GA4 測定 ID（`G-XXXXXXXXXX`）を返す。未設定なら None。"""
    raw = get_setting(root, "GA4_MEASUREMENT_ID")
    if not raw:
        return None
    normalized = raw.upper()
    if not _GA4_ID_RE.match(normalized):
        raise ValueError(
            f"GA4_MEASUREMENT_ID の形式が不正です（期待: G-XXXXXXXXXX、指定値: {raw[:16]}）"
        )
    return normalized


def resolve_adsense_client_id(root: Path) -> str | None:
    """Google AdSense 向け Publisher ID（`ca-pub-...`）を返す。未設定なら None。"""
    raw = get_setting(root, "ADSENSE_CLIENT_ID")
    if not raw:
        return None
    normalized = raw.lower()
    if not _ADSENSE_ID_RE.match(normalized):
        raise ValueError(
            f"ADSENSE_CLIENT_ID の形式が不正です（期待: ca-pub-数字、指定値: {raw[:20]}）"
        )
    return normalized


@dataclass(frozen=True)
class MailerSettings:
    """SMTP / IMAP メール送受信設定。"""

    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_pass: str
    report_to: str
    from_name: str
    imap_host: str
    imap_port: int
    allowed_senders: tuple[str, ...]

    @property
    def configured(self) -> bool:
        return bool(self.smtp_user and self.smtp_pass and self.report_to)

    @classmethod
    def load(cls, root: Path) -> MailerSettings:
        user = get_setting(root, "SMTP_USER")
        # Google アプリパスワードの4文字区切りスペースを自動除去
        password = re.sub(r"\s+", "", get_setting(root, "SMTP_PASS"))
        host = get_setting(root, "SMTP_HOST", "smtp.gmail.com")
        port_raw = get_setting(root, "SMTP_PORT", "465")
        try:
            port = int(port_raw)
        except ValueError:
            port = 465
        to_addr = get_setting(root, "REPORT_TO_EMAIL", user)
        from_name = get_setting(root, "REPORT_FROM_NAME", "空き家アトラス Analytics")
        imap_host = get_setting(root, "IMAP_HOST", "imap.gmail.com")
        imap_port_raw = get_setting(root, "IMAP_PORT", "993")
        try:
            imap_port = int(imap_port_raw)
        except ValueError:
            imap_port = 993

        allowed: list[str] = []
        for candidate in (user, to_addr, *get_setting(root, "AI_REPLY_ALLOWED_SENDERS").split(",")):
            addr = candidate.strip().lower()
            if addr and addr not in allowed:
                allowed.append(addr)

        return cls(
            smtp_host=host,
            smtp_port=port if port > 0 else 465,
            smtp_user=user,
            smtp_pass=password,
            report_to=to_addr,
            from_name=from_name,
            imap_host=imap_host,
            imap_port=imap_port if imap_port > 0 else 993,
            allowed_senders=tuple(allowed),
        )

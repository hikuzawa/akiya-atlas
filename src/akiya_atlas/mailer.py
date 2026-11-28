"""Gmail / 標準 SMTP によるマルチパート HTML メール送信モジュール。

標準ライブラリ `smtplib` と `email.message` のみを使用し、外部依存を追加しない。
自身の自動送信メールには `X-Akiya-Atlas-Auto: true` ヘッダーを付与し、IMAP 返信ポーリング時の
無限ループを確実に防止する。
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from akiya_atlas.env_config import MailerSettings


def send_html_email(
    root: Path,
    *,
    subject: str,
    html: str,
    text: str,
    to_addr: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[str, str]:
    """HTML + テキストメールを送信し、`(message_id, recipient)` を返す。"""
    cfg = MailerSettings.load(root)
    recipient = (to_addr or cfg.report_to).strip()
    if not cfg.smtp_user or not cfg.smtp_pass or not recipient:
        raise RuntimeError(
            "メール送信設定が不足しています。.env に "
            "`SMTP_USER`, `SMTP_PASS`, `REPORT_TO_EMAIL` を設定してください"
        )

    domain = cfg.smtp_user.split("@", 1)[1] if "@" in cfg.smtp_user else "akiya-atlas.com"
    msg_id = make_msgid(domain=domain)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg.from_name, cfg.smtp_user))
    msg["To"] = recipient
    msg["Message-ID"] = msg_id
    msg["X-Akiya-Atlas-Auto"] = "true"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = references or in_reply_to
    for k, v in (extra_headers or {}).items():
        msg[k] = v

    msg.set_content(text)
    msg.add_alternative(html, subtype="html")

    context = ssl.create_default_context()
    if cfg.smtp_port == 465:
        with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, context=context, timeout=30) as server:
            server.login(cfg.smtp_user, cfg.smtp_pass)
            server.send_message(msg)
    else:
        with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=30) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(cfg.smtp_user, cfg.smtp_pass)
            server.send_message(msg)

    return msg_id, recipient

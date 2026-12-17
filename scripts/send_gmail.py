#!/usr/bin/env python3
"""Send daily summary emails via Gmail API using least-privilege OAuth 2.0 (gmail.send only)."""
from __future__ import annotations

import argparse
import base64
from email.message import EmailMessage
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SCOPES = ("https://www.googleapis.com/auth/gmail.send",)
DEFAULT_TO = "eggttball@muse.ai"
DEFAULT_TOKEN_FILE = ROOT / "data/gmail-oauth-token.json"


class GmailError(ValueError):
    """Actionable local or Gmail API error."""


def resolve_client_secrets(root: Path = ROOT, explicit: Path | None = None) -> Path:
    if explicit is not None:
        path = Path(explicit).expanduser()
        if path.is_symlink() or not path.is_file():
            raise GmailError(f"找不到 Gmail OAuth 用戶端憑證檔：{path}")
        return path
    for rel in ("data/gmail-client-secret.json", "data/youtube-client-secret.json"):
        candidate = Path(root) / rel
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    raise GmailError(
        "找不到 OAuth 用戶端憑證檔（請放置 data/gmail-client-secret.json 或 data/youtube-client-secret.json）"
    )


def save_token(credentials, token_path: Path) -> None:
    token_path = Path(token_path).expanduser()
    if token_path.is_symlink():
        raise GmailError("Gmail OAuth token 路徑不能是符號連結")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".gmail-token-", dir=str(token_path.parent))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(credentials.to_json())
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, token_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def create_gmail_client(
    client_secrets: Path,
    token_path: Path,
    *,
    interactive: bool = False,
    no_browser: bool = False,
):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as error:
        raise GmailError(
            "缺少 Google API 套件；請在 .venv 安裝 google-api-python-client 與 google-auth-oauthlib"
        ) from error

    client_secrets = Path(client_secrets).expanduser()
    token_path = Path(token_path).expanduser()
    if client_secrets.is_symlink() or not client_secrets.is_file():
        raise GmailError(f"找不到 Gmail OAuth 用戶端憑證檔：{client_secrets}")
    if token_path.is_symlink():
        raise GmailError("Gmail OAuth token 路徑不能是符號連結")

    credentials = None
    if token_path.is_file():
        try:
            credentials = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        except (OSError, ValueError) as error:
            raise GmailError("Gmail OAuth token 無法讀取；請移除該 token 檔後重新授權") from error

    if credentials and not credentials.has_scopes(SCOPES):
        credentials = None
    if credentials and credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
        except Exception as error:
            if not interactive:
                raise GmailError(
                    "Gmail OAuth token 已過期且無法自動續期，請重新執行 .venv/bin/python scripts/send_gmail.py auth"
                ) from error
            credentials = None

    if not credentials or not credentials.valid:
        if not interactive:
            raise GmailError(
                "尚未完成 Gmail OAuth 授權，請先執行 .venv/bin/python scripts/send_gmail.py auth"
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), SCOPES)
        credentials = flow.run_local_server(port=0, open_browser=not no_browser)

    save_token(credentials, token_path)
    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


def build_raw_message(to_addr: str, subject: str, body_text: str) -> str:
    if not isinstance(to_addr, str) or "@" not in to_addr.strip():
        raise GmailError(f"無效的收件者信箱：{to_addr}")
    msg = EmailMessage()
    msg["To"] = to_addr.strip()
    msg["Subject"] = subject.strip() or "SunnyEgg 每日自動任務摘要"
    msg.set_content(body_text or "", charset="utf-8")
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def send_email(
    to_addr: str,
    subject: str,
    body_text: str,
    *,
    root: Path = ROOT,
    client_secrets: Path | None = None,
    token_file: Path | None = None,
    interactive: bool = False,
    no_browser: bool = False,
    gmail_client=None,
) -> dict:
    """Send an email via Gmail API (gmail.send scope only) and return result metadata."""
    root = Path(root).resolve()
    token_path = Path(token_file).expanduser() if token_file is not None else (root / "data/gmail-oauth-token.json")
    raw = build_raw_message(to_addr, subject, body_text)

    if gmail_client is None:
        secrets_path = resolve_client_secrets(root, client_secrets)
        gmail_client = create_gmail_client(
            secrets_path,
            token_path,
            interactive=interactive,
            no_browser=no_browser,
        )

    try:
        response = gmail_client.users().messages().send(userId="me", body={"raw": raw}).execute()
    except Exception as error:
        raise GmailError(f"Gmail API 寄信失敗：{error}") from error

    return {
        "ok": True,
        "to": to_addr.strip(),
        "subject": subject.strip(),
        "messageId": response.get("id") if isinstance(response, dict) else None,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="使用 Gmail API (gmail.send 最小權限) 寄送 SunnyEgg 每日摘要")
    sub = parser.add_subparsers(dest="command", required=True)

    auth_p = sub.add_parser("auth", help="執行首次 Gmail OAuth 授權並儲存本機 token")
    auth_p.add_argument("--root", type=Path, default=ROOT)
    auth_p.add_argument("--client-secrets", type=Path)
    auth_p.add_argument("--token-file", type=Path)
    auth_p.add_argument("--no-browser", action="store_true", help="不自動開啟瀏覽器，改在終端機印出授權網址")

    send_p = sub.add_parser("send", help="寄送測試或摘要信件")
    send_p.add_argument("--root", type=Path, default=ROOT)
    send_p.add_argument("--to", default=DEFAULT_TO)
    send_p.add_argument("--subject", default="SunnyEgg 每日自動任務摘要")
    send_p.add_argument("--body", help="信件純文字內容")
    send_p.add_argument("--body-file", type=Path, help="從檔案讀取信件內容（例如 data/runs/auto-daily-latest.txt）")
    send_p.add_argument("--client-secrets", type=Path)
    send_p.add_argument("--token-file", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "auth":
            root = Path(args.root).resolve()
            secrets = resolve_client_secrets(root, args.client_secrets)
            token_path = args.token_file or (root / "data/gmail-oauth-token.json")
            create_gmail_client(secrets, token_path, interactive=True, no_browser=args.no_browser)
            print(f"Gmail OAuth 授權成功，已儲存至：{token_path}")
            return 0

        if args.command == "send":
            if args.body_file is not None:
                body_text = Path(args.body_file).read_text(encoding="utf-8")
            elif args.body is not None:
                body_text = args.body
            else:
                body_text = sys.stdin.read()
            result = send_email(
                args.to,
                args.subject,
                body_text,
                root=args.root,
                client_secrets=args.client_secrets,
                token_file=args.token_file,
                interactive=False,
            )
            print(f"寄信成功 -> {result['to']} (id={result.get('messageId')})")
            return 0
    except (GmailError, OSError) as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

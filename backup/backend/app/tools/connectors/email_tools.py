"""Vault-backed Email IMAP/SMTP tools using stdlib imaplib/smtplib and McpVaultService."""

import asyncio
import email
from email.message import EmailMessage
import imaplib
import smtplib
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend.app.mcp.vault import McpVaultKeyNotFoundError, McpVaultService
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool


def _get_vault_value(vault: McpVaultService, key: str, default: Optional[str] = None) -> str:
    try:
        val = vault.get_secret(key)
    except McpVaultKeyNotFoundError:
        val = ""
    if not val:
        if default is not None:
            return default
        raise PermissionError(
            f"Missing '{key}' in McpVaultService. Configure email credentials in the encrypted vault first."
        )
    return val


class EmailListInboxArgs(BaseModel):
    folder: str = Field(default="INBOX", description="IMAP mailbox folder name")
    unread_only: bool = Field(default=True, description="Filter to unread messages only")
    limit: int = Field(default=10, ge=1, le=50, description="Maximum number of messages to fetch")


class EmailListInboxTool(BaseTool):
    """Read recent message headers and previews from a vault-configured IMAP inbox."""

    name = "email_list_inbox"
    description = "List recent or unread emails from an IMAP inbox configured in McpVaultService."
    risk_level = RiskLevel.CONTROLLED
    args_schema = EmailListInboxArgs

    def __init__(self, vault: McpVaultService) -> None:
        self.vault = vault

    async def execute(
        self,
        folder: str = "INBOX",
        unread_only: bool = True,
        limit: int = 10,
        **kwargs: Any,
    ) -> dict[str, Any]:
        host = _get_vault_value(self.vault, "email_imap_host")
        user = _get_vault_value(self.vault, "email_user")
        password = _get_vault_value(self.vault, "email_password")
        port = int(_get_vault_value(self.vault, "email_imap_port", default="993"))

        def _fetch() -> list[dict[str, Any]]:
            criteria = "UNSEEN" if unread_only else "ALL"
            messages: list[dict[str, Any]] = []
            with imaplib.IMAP4_SSL(host, port) as client:
                client.login(user, password)
                client.select(folder, readonly=True)
                status, data = client.search(None, criteria)
                if status != "OK" or not data or not data[0]:
                    return []
                for mid in reversed(data[0].split()[-limit:]):
                    st, msg_data = client.fetch(mid, "(RFC822.HEADER)")
                    if st != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                        continue
                    parsed = email.message_from_bytes(msg_data[0][1])
                    messages.append({
                        "id": mid.decode("utf-8", errors="replace"),
                        "from": str(parsed.get("From", "")),
                        "subject": str(parsed.get("Subject", "")),
                        "date": str(parsed.get("Date", "")),
                    })
            return messages

        messages = await asyncio.to_thread(_fetch)
        return {"folder": folder, "count": len(messages), "messages": messages}


class EmailSendArgs(BaseModel):
    to: str = Field(..., min_length=3, description="Recipient email address")
    subject: str = Field(..., min_length=1, max_length=255, description="Email subject line")
    body: str = Field(..., min_length=1, description="Plain-text email body")


class EmailSendTool(BaseTool):
    """Send an email via vault-configured SMTP server (Requires Tier-2 approval)."""

    name = "email_send"
    description = "Send an email via SMTP using encrypted credentials in McpVaultService (Requires approval)."
    risk_level = RiskLevel.SENSITIVE
    args_schema = EmailSendArgs

    def __init__(self, vault: McpVaultService) -> None:
        self.vault = vault

    async def execute(self, to: str, subject: str, body: str, **kwargs: Any) -> dict[str, Any]:
        host = _get_vault_value(self.vault, "email_smtp_host")
        user = _get_vault_value(self.vault, "email_user")
        password = _get_vault_value(self.vault, "email_password")
        port = int(_get_vault_value(self.vault, "email_smtp_port", default="465"))

        msg = EmailMessage()
        msg["From"] = user
        msg["To"] = to.strip()
        msg["Subject"] = subject.strip()
        msg.set_content(body)

        def _send() -> None:
            if port == 465:
                with smtplib.SMTP_SSL(host, port, timeout=15) as server:
                    server.login(user, password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=15) as server:
                    server.starttls()
                    server.login(user, password)
                    server.send_message(msg)

        await asyncio.to_thread(_send)
        return {
            "status": "sent",
            "from": user,
            "to": to.strip(),
            "subject": subject.strip(),
        }

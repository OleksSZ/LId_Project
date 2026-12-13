"""SMS outreach layer. Demo only: Telnyx is shown as the provider, but nothing is ever sent.

The sender builds the exact request Telnyx's Messaging API expects, logs it, and returns it,
so wiring a real provider later is a matter of turning dry_run off and adding a key.
"""

import re
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel

# Ukrainian mobile operator codes (after +380). Landlines like 044 cannot receive SMS.
UA_MOBILE_CODES = {"39", "50", "63", "66", "67", "68", "73", "77", "91", "92", "93", "94", "95", "96", "97", "98", "99"}

GSM7_CHARS = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "ÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà^{}\\[~]|€"
)


def normalize_ua_phone(raw: str) -> tuple[str, Literal["mobile", "landline", "unknown", "none"]]:
    """Return (+380XXXXXXXXX, type). Type tells whether an SMS can reach the number at all."""
    if not raw:
        return "", "none"
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("380") and len(digits) == 12:
        national = digits[3:]
    elif digits.startswith("80") and len(digits) == 11:
        national = digits[2:]
    elif digits.startswith("0") and len(digits) == 10:
        national = digits[1:]
    elif len(digits) == 9:
        national = digits
    else:
        return raw.strip(), "unknown"
    phone_type = "mobile" if national[:2] in UA_MOBILE_CODES else "landline"
    return "+380" + national, phone_type


def sms_segments(text: str) -> tuple[int, str]:
    """Number of SMS parts and the encoding. Cyrillic forces UCS-2: 70 chars, or 67 per part when split."""
    if not text:
        return 0, "GSM-7"
    if all(ch in GSM7_CHARS for ch in text):
        single, multi, encoding = 160, 153, "GSM-7"
    else:
        single, multi, encoding = 70, 67, "UCS-2"
    if len(text) <= single:
        return 1, encoding
    return -(-len(text) // multi), encoding


class SmsResult(BaseModel):
    status: Literal["dry_run", "queued", "rejected"]
    provider: str
    to: str
    segments: int
    encoding: str
    payload: dict
    detail: str = ""


class SmsSender(Protocol):
    async def send(self, to: str, text: str) -> SmsResult: ...


class TelnyxSmsSender:
    API_URL = "https://api.telnyx.com/v2/messages"

    def __init__(self, from_number: str, api_key: str = "", dry_run: bool = True):
        self.from_number = from_number
        self.api_key = api_key
        # Without a key there is nothing to send with, whatever the flag says.
        self.dry_run = dry_run or not api_key

    async def send(self, to: str, text: str) -> SmsResult:
        e164, phone_type = normalize_ua_phone(to)
        segments, encoding = sms_segments(text)
        payload = {"from": self.from_number, "to": e164, "text": text}
        if phone_type != "mobile":
            return SmsResult(status="rejected", provider="telnyx", to=e164 or to, segments=segments,
                             encoding=encoding, payload=payload,
                             detail="Номер не мобільний: SMS не буде доставлено, краще дзвінок або email")
        if self.dry_run:
            return SmsResult(status="dry_run", provider="telnyx", to=e164, segments=segments, encoding=encoding,
                             payload=payload, detail="Демо-режим: запит сформовано, але не відправлено")
        async with httpx.AsyncClient(timeout=15) as client:  # pragma: no cover - never runs in the demo
            response = await client.post(self.API_URL, json=payload, headers={"Authorization": f"Bearer {self.api_key}"})
            response.raise_for_status()
        return SmsResult(status="queued", provider="telnyx", to=e164, segments=segments, encoding=encoding, payload=payload)

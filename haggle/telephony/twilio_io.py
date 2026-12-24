import asyncio
from xml.sax.saxutils import quoteattr

from twilio.request_validator import RequestValidator
from twilio.rest import Client

from haggle.settings import Settings


def stream_twiml(ws_url: str) -> str:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
        f"<Stream url={quoteattr(ws_url)} /></Connect></Response>"
    )


def media_url(base_url: str, call_id: str) -> str:
    ws = base_url.replace("https://", "wss://").replace("http://", "ws://")
    return f"{ws.rstrip('/')}/voice/media/{call_id}"


class Twilio:
    def __init__(self, settings: Settings) -> None:
        if not (
            settings.twilio_account_sid
            and settings.twilio_auth_token
            and settings.twilio_from_number
        ):
            raise RuntimeError("Twilio credentials are not configured")
        self.settings = settings
        token = settings.twilio_auth_token.get_secret_value()
        self.client = Client(settings.twilio_account_sid, token)
        self.validator = RequestValidator(token)

    def place(self, call_id: str, to: str) -> str:
        base = self.settings.public_base_url.rstrip("/")
        call = self.client.calls.create(
            to=to,
            from_=self.settings.twilio_from_number,
            url=f"{base}/voice/twiml/{call_id}",
            status_callback=f"{base}/voice/status/{call_id}",
            status_callback_event=["initiated", "ringing", "answered", "completed"],
        )
        return str(call.sid)

    async def hangup(self, call_sid: str) -> None:
        await asyncio.to_thread(self.client.calls(call_sid).update, status="completed")

    def valid(self, url: str, params: dict[str, str], signature: str | None) -> bool:
        return bool(signature) and self.validator.validate(url, params, signature or "")

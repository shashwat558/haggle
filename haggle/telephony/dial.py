import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

from haggle.domain.models import Brief, Vendor
from haggle.settings import get_settings
from haggle.telephony.twilio_io import Twilio
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall


async def dial(brief_path: Path, vendor: str, name: str) -> str:
    settings = get_settings()
    brief = Brief.model_validate(json.loads(brief_path.read_text()))
    target = Vendor(name=name or vendor, phone=vendor)
    async with httpx.AsyncClient(base_url=settings.tool_server_url, timeout=10) as http:
        tools = ToolClient(http, settings.webhook_secret.get_secret_value())
        call_id = await tools.create_call(
            CreateCall(
                brief=brief, vendor_id=target.id, vendor_name=target.name, vendor_phone=target.phone
            )
        )
        started = time.perf_counter()
        sid = Twilio(settings).place(call_id, target.phone)
        await tools.mark(call_id, "dial_ms", int((time.perf_counter() - started) * 1000))
    print(json.dumps({"call_id": call_id, "twilio_sid": sid}))
    return call_id


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="haggle-call")
    p.add_argument("--brief", type=Path, required=True)
    p.add_argument("--vendor", required=True, help="vendor phone number in E.164")
    p.add_argument("--name", default="")
    args = p.parse_args(argv)
    asyncio.run(dial(args.brief, args.vendor, args.name))
    return 0


if __name__ == "__main__":
    sys.exit(main())

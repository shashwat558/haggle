from collections.abc import AsyncIterator

import httpx
import pytest

from haggle.db.session import Database
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient

SECRET = "s"


@pytest.fixture
def db() -> Database:
    return Database("sqlite:///:memory:")


@pytest.fixture
async def tools(db: Database) -> AsyncIterator[ToolClient]:
    app = create_app(db=db, secret=SECRET)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as http:
        yield ToolClient(http, SECRET)

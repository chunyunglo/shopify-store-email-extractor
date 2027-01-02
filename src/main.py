"""Generic entry point. One core function, two exits:
- standard Actor run: input -> rows in the dataset, one paid event per row;
- Standby mode: an MCP server (Streamable HTTP at /mcp) exposing the same function as one tool.
Only src/core.py differs between tools."""
import asyncio
import json
import os
from pathlib import Path

from apify import Actor

from .core import run

TOOL = json.loads((Path(__file__).parent / 'tool.json').read_text())
EVENT = TOOL['pricing']['event']
# 'run': one charge per call that returns at least one usable row (the README price is per call/search/batch);
# 'row': one charge per usable row. Error and not-found rows are never charged.
PER = TOOL['pricing'].get('per', 'row')


def billable(rows: list) -> int:
    ok = sum(1 for r in rows if not isinstance(r, dict) or r.get('status', 'ok') == 'ok')
    return min(ok, 1) if PER == 'run' else ok


async def standard() -> None:
    data = await Actor.get_input() or {}
    try:
        rows = await asyncio.to_thread(run, data)
    except ValueError as e:  # bad input is the user's error: fail clearly, never crash
        await Actor.fail(status_message=f'Invalid input: {e}')
        return
    for row in rows:
        await Actor.push_data(row)
    n = billable(rows)
    if n:
        await Actor.charge(event_name=EVENT, count=n)
    await Actor.set_status_message(f'Done: {len(rows)} result(s).')


async def standby() -> None:
    import uvicorn
    from fastmcp import FastMCP

    server = FastMCP(name=TOOL['name'])

    async def tool(input: dict) -> list[dict]:  # noqa: A002 - MCP argument name shown to clients
        try:
            rows = await asyncio.to_thread(run, input)
        except ValueError as e:
            return [{'error': f'Invalid input: {e}'}]
        n = billable(rows)
        if n:
            await Actor.charge(event_name=EVENT, count=n)
        return rows

    tool.__doc__ = f"{TOOL['description']}\n\nInput JSON schema:\n{json.dumps(TOOL['input'])}"
    server.tool(name=TOOL['name'].replace('-', '_'))(tool)
    port = int(os.environ.get('ACTOR_WEB_SERVER_PORT') or os.environ.get('ACTOR_STANDBY_PORT') or 5001)
    config = uvicorn.Config(server.http_app(path='/mcp'), host='0.0.0.0', port=port, log_level='info')  # noqa: S104
    await uvicorn.Server(config).serve()


async def main() -> None:
    async with Actor:
        if os.environ.get('APIFY_META_ORIGIN') == 'STANDBY':
            await standby()
        else:
            await standard()

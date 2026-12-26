"""Run the server with ENFORCE_HOURS=0, then: python smoke.py"""
import asyncio, httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
B = "http://127.0.0.1:8000"

async def main():
    t = httpx.post(B+"/api/eval/token", json={"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}).json()["token"]
    async with streamablehttp_client(B+"/mcp", headers={"Authorization": "Bearer "+t}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            call = s.call_tool
            assert len((await s.list_tools()).tools) == 8
            assert (await call("place_order", {"confirmation_id": "fake"})).isError
            found = (await call("search_restaurants", {"max_price": 300})).structuredContent["result"]
            await call("add_to_cart", {"dish_id": found[0]["dishes"][0]["id"]})
            cid = (await call("preview_order", {})).structuredContent["confirmation_id"]
            assert not (await call("place_order", {"confirmation_id": cid})).isError
            assert (await call("place_order", {"confirmation_id": cid})).isError
            assert (await call("add_to_cart", {"dish_id": "D0002"})).isError  # chicken, veg user
    assert httpx.post(B+"/mcp", json={}).status_code == 401
    print("all checks passed")
asyncio.run(main())

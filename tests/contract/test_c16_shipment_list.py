"""The shipment list answers for a tenant that has shipments (C16 Phase B: it returned 500, the page could not load)."""
import pytest

from tests.contract.test_logistics_and_support_apis import get_logistics_api_env


@pytest.mark.asyncio
async def test_shipment_list_includes_tracking_events():
    async with get_logistics_api_env() as (client, token, _):
        headers = {"Authorization": f"Bearer {token}"}
        created = await client.post("/api/v1/logistics/shipments", headers=headers, json={
            "order_id": "ord_api_01", "warehouse_id": "wh_api_casa", "carrier_code": "SIMULATED_EXPRESS",
            "shipping_address_json": {"city": "Casablanca"}, "delivery_contact_json": {"name": "Nadia"},
            "items": [{"order_item_id": "oi_api_01", "sku": "SOLAR-PANEL-400W", "name": "Solar Panel 400W", "quantity": 1}]})
        assert created.status_code == 201, created.text

        listed = await client.get("/api/v1/logistics/shipments", headers=headers)
        assert listed.status_code == 200, listed.text
        assert [s["id"] for s in listed.json()] == [created.json()["id"]]
        assert isinstance(listed.json()[0]["tracking_events"], list)

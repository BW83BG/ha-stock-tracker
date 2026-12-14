"""History failures must not blank the portfolio and must not be retried every update."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.stock_tracker.api import StockApiError
from custom_components.stock_tracker.const import DEFAULT_OPTIONS, DOMAIN

from .conftest import TODAY, make_history

SUBENTRIES = [
    {
        "data": {"symbol": "SAP.DE", "name": "SAP", "asset_type": "stock", "quantity": 10,
                 "purchase_price": 100, "purchase_fees": 5},
        "subentry_type": "stock", "title": "SAP.DE", "unique_id": "SAP.DE",
    },
    {
        "data": {"symbol": "AAPL", "name": "AAPL", "quantity": 0, "plan_amount": 90,
                 "plan_interval": "monthly", "plan_day": 15, "plan_start": "2026-10-01",
                 "plan_fee_included": False},
        "subentry_type": "stock", "title": "AAPL", "unique_id": "AAPL",
    },
]
HIST = "custom_components.stock_tracker.api.YahooClient.async_get_history"


def _state(hass, unique_id):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    assert entity_id, unique_id
    return hass.states.get(entity_id)


async def _setup(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DOMAIN, options=DEFAULT_OPTIONS, subentries_data=SUBENTRIES
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_portfolio_without_plan_history(hass: HomeAssistant, mock_api, freezer) -> None:
    freezer.move_to("2026-11-23 12:00:00+01:00")
    calls = 0

    async def _fail(symbol, start):
        nonlocal calls
        if symbol == "AAPL":
            calls += 1
            raise StockApiError("Rate limit reached (HTTP 429)")
        return make_history(start, TODAY, 0.9)

    with patch(HIST, side_effect=_fail):
        entry = await _setup(hass)
        assert calls == 1

        # The plan position is missing, the portfolio is still valued.
        assert _state(hass, "AAPL_market_value").state == "unavailable"
        value = _state(hass, f"{entry.entry_id}_portfolio_market_value")
        assert float(value.state) == pytest.approx(1500)
        assert value.attributes["missing_positions"] == ["AAPL"]

        # Next update within the back-off: no new request.
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        await entry.runtime_data.async_refresh()
        assert calls == 1

        # After the back-off it is tried again.
        freezer.tick(timedelta(minutes=31))
        await entry.runtime_data.async_refresh()
        assert calls == 2


async def test_history_cache_restored(hass: HomeAssistant, mock_api, hass_storage, freezer) -> None:
    freezer.move_to("2026-11-23 12:00:00+01:00")
    entry = await _setup(hass)
    assert float(_state(hass, "AAPL_plan_quantity").state) == pytest.approx(1.0)
    coordinator = entry.runtime_data
    await coordinator._store.async_save(  # noqa: SLF001
        {k: c.as_dict() for k, c in coordinator._cache.items()}  # noqa: SLF001
    )
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    async def _fail(symbol, start):
        raise StockApiError("Rate limit reached (HTTP 429)")

    with patch(HIST, side_effect=_fail):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # Restart with failing API: the stored history is used.
        assert float(_state(hass, "AAPL_plan_quantity").state) == pytest.approx(1.0)
        value = _state(hass, f"{entry.entry_id}_portfolio_market_value")
        assert "missing_positions" not in value.attributes

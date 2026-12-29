"""onvista history failures fall back to the same ISIN on Yahoo."""

from datetime import date
from unittest.mock import AsyncMock

import pytest

from custom_components.stock_tracker.api import (
    StockApiError,
    SymbolNotFoundError,
    YahooSearchResult,
)
from custom_components.stock_tracker.const import SOURCE_ONVISTA
from custom_components.stock_tracker.sources import Instrument, MarketData

from .conftest import OV_ISIN, TODAY, make_history, make_quote

START = date(2026, 10, 1)
INST = Instrument(f"{OV_ISIN}@GAT", SOURCE_ONVISTA, "FUND", "1", 2, OV_ISIN)
CURRENCIES = {"X.L": "USD", "X.MI": "EUR", "X.DE": "EUR", "AW1R.DE": "EUR"}


@pytest.fixture
def market(freezer):
    freezer.move_to("2026-11-23 12:00:00+01:00")
    m = MarketData(None)
    m.onvista.async_get_history = AsyncMock(side_effect=StockApiError("HTTP 429"))
    m.yahoo.async_search = AsyncMock(
        return_value=[YahooSearchResult(s, None, None, "ETF") for s in ("X.L", "X.MI", "X.DE")]
    )
    m.yahoo.async_get_quote = AsyncMock(
        side_effect=lambda s: make_quote(s, 1, 1, CURRENCIES[s], None)
    )
    m.yahoo.async_get_history = AsyncMock(
        side_effect=lambda s, start: make_history(start, TODAY, 38.0)
    )
    return m


async def test_prefers_xetra_and_remembers_ticker(market) -> None:
    for _ in range(2):
        assert (await market.history(INST, START, "EUR"))[0] == (START, 38.0)
    assert [c.args[0] for c in market.yahoo.async_get_history.await_args_list] == ["X.DE"] * 2
    market.yahoo.async_search.assert_awaited_once_with(OV_ISIN)


async def test_currency_must_match(market) -> None:
    await market.history(INST, START, "USD")
    market.yahoo.async_get_history.assert_awaited_once_with("X.L", START)
    with pytest.raises(StockApiError, match="429"):
        await market.history(INST, START, "CHF")
    with pytest.raises(StockApiError, match="429"):
        await market.history(INST, START)


async def test_incomplete_series_is_skipped(market) -> None:
    def _history(symbol, start):
        if symbol == "X.DE":
            return make_history(date(2026, 11, 2), TODAY, 1.0)
        return make_history(start, TODAY, 38.0)

    market.yahoo.async_get_history.side_effect = _history
    assert (await market.history(INST, START, "EUR"))[0] == (START, 38.0)


async def test_both_sources_fail(market) -> None:
    market.yahoo.async_search.side_effect = SymbolNotFoundError(OV_ISIN)
    with pytest.raises(StockApiError, match="429"):
        await market.history(INST, START, "EUR")


async def test_onvista_is_used_when_it_works(market) -> None:
    market.onvista.async_get_history = AsyncMock(return_value=[(START, 5.0)])
    assert await market.history(INST, START, "EUR") == [(START, 5.0)]
    market.yahoo.async_search.assert_not_awaited()


async def test_known_ticker_skips_search(market) -> None:
    inst = Instrument("IE00BDR55927@GAT", SOURCE_ONVISTA, "FUND", "1", 2, "IE00BDR55927")
    await market.history(inst, START, "EUR")
    market.yahoo.async_get_history.assert_awaited_once_with("AW1R.DE", START)
    market.yahoo.async_search.assert_not_awaited()

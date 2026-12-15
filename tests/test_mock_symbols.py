"""The sample data knows company names and never makes up a price."""
import pytest

from mock.mock_provider import MockAlpacaClient


def test_company_name_finds_the_ticker():
    client = MockAlpacaClient()
    assert client.get_asset("TESLA")["symbol"] == "TSLA"
    with pytest.raises(ValueError, match="Use its ticker, TSLA"):
        client.get_quote("TESLA")


def test_unknown_stock_is_refused():
    with pytest.raises(ValueError, match="only has AAPL"):
        MockAlpacaClient().get_quote("GOOGL")

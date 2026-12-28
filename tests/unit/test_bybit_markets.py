from aat_crypto.bybit import kline_url


def test_kline_url_spot():
    _url, params = kline_url("BTCUSDT", "1m", limit=10)
    assert params["category"] == "spot"


def test_kline_url_linear():
    _url, params = kline_url("BTCUSDT", "1m", limit=10, market="linear")
    assert params["category"] == "linear"


def test_kline_url_category_override():
    _url, params = kline_url("BTCUSDT", "1m", limit=10, category="linear")
    assert params["category"] == "linear"

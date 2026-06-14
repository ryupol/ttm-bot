from bot.selectors import resolve

def test_plain_selector():
    config = {"selectors": {"buy_now_btn": "a.btn-buy"}}
    assert resolve(config, "buy_now_btn") == "a.btn-buy"

def test_zone_template_substitution():
    config = {"selectors": {"zone_link": "a[href*='zone={zone}']"}}
    assert resolve(config, "zone_link", zone="B2") == "a[href*='zone=B2']"

def test_missing_key_raises():
    config = {"selectors": {}}
    try:
        resolve(config, "nonexistent")
        assert False, "should have raised"
    except KeyError:
        pass

from maweb import fuzzy


def s(q, name, artist=""):
    return fuzzy.score(q, {"name": name, "subtitle": artist})


def test_typo_still_matches():
    assert s("winter wonderlad", "Winter Wonderland", "Darlene Love") >= fuzzy.THRESHOLD
    assert s("felix navidad", "Feliz Navidad", "José Feliciano") >= fuzzy.THRESHOLD
    assert s("bing crsby", "White Christmas", "Bing Crosby") >= fuzzy.THRESHOLD


def test_unrelated_names_do_not_match():
    assert s("winter wonderlad", "Wonderwall", "Oasis") < fuzzy.THRESHOLD
    assert s("winter wonderlad", "Let It Snow", "Dean Martin") < fuzzy.THRESHOLD


def test_exact_beats_fuzzy():
    assert s("feliz navidad", "Feliz Navidad") > s("felix navidad", "Feliz Navidad")


def test_accents_and_case_ignored():
    assert s("beyonce", "BEYONCÉ") >= 1.0


def test_fallback_queries():
    assert fuzzy.fallback_queries("winter wonderlad") == ["winter", "wonderlad", "wint", "wond"]
    assert fuzzy.fallback_queries("abba") == []
    assert len(fuzzy.fallback_queries("a very long query with many words")) <= fuzzy.MAX_QUERIES


def test_rank_orders_and_dedupes():
    items = [
        {"uri": "a", "name": "Wintertime", "subtitle": ""},
        {"uri": "b", "name": "Winter Wonderland", "subtitle": ""},
        {"uri": "b", "name": "Winter Wonderland", "subtitle": ""},
    ]
    assert [i["uri"] for i in fuzzy.rank("winter wonderlad", items, 10)] == ["b"]

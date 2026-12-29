from tools.context_processors import languages


def test_language_links_swap_language_prefix(rf):
    request = rf.get("/en/test/at-20261211T130049Z/objects/")
    request.LANGUAGE_CODE = "en"

    links = dict(languages(request)["language_links"])

    assert links["nl"] == "/nl/test/at-20261211T130049Z/objects/"
    assert links["en"] == "/en/test/at-20261211T130049Z/objects/"


def test_language_links_on_unprefixed_url(rf):
    request = rf.get("/account/login/")
    request.LANGUAGE_CODE = "en"

    links = dict(languages(request)["language_links"])

    assert links["nl"] == "/nl/"

from ipaddress import IPv4Address

import pytest

from octopoes.models import DeclaredScanProfile, ScanProfileType
from octopoes.models.explanation import InheritanceSection
from octopoes.models.ooi.dns.zone import Hostname
from octopoes.models.ooi.network import IPAddressV4
from octopoes.models.ooi.web import (
    URL,
    HostnameHTTPURL,
    HTTPHeader,
    HTTPHeaderURL,
    HTTPResource,
    IPAddressHTTPURL,
    header_url_scan_level,
)
from tests.conftest import add_ooi


def make_header_url(http_resource, network, target, key="Location"):
    header = HTTPHeader(resource=http_resource.reference, key=key, value=target)
    return HTTPHeaderURL(header=header.reference, url=URL(network=network.reference, raw=target).reference)


@pytest.mark.parametrize(
    "target, level",
    [
        ("https://www.example.com/", 2),
        ("https://WWW.Example.com/login?next=%7C", 2),
        ("https://example.com/a|b", 2),
        ("https://www.example.org/", 1),
        ("https://example.com.example.org/", 1),
        ("https://notexample.com/", 1),
        ("https://example.com@example.org/", 1),
        ("https://example.org/https://example.com/", 1),
        ("https://192.0.2.1/", 1),
        ("https://localhost/", 1),
    ],
)
def test_redirect_scan_level_depends_on_registrable_domain(http_resource_https, network, target, level):
    assert header_url_scan_level(make_header_url(http_resource_https, network, target)) == level


def test_other_headers_never_get_the_redirect_level(http_resource_https, network):
    header_url = make_header_url(http_resource_https, network, "https://www.example.com/", "Content-Security-Policy")

    assert header_url_scan_level(header_url) == 1


@pytest.mark.parametrize(
    "source, target",
    [("a.github.io", "https://b.github.io/"), ("a.co.uk", "https://b.co.uk/"), ("co.uk", "https://co.uk/")],
)
def test_shared_suffix_is_not_the_same_domain(http_resource_https, network, source, target):
    host = Hostname(name=source, network=network.reference)
    web_url = HostnameHTTPURL(netloc=host.reference, path="/", scheme="https", network=network.reference, port=443)
    resource = HTTPResource(website=http_resource_https.website, web_url=web_url.reference)

    assert header_url_scan_level(make_header_url(resource, network, target)) == 1


def test_redirect_from_an_ip_address_stays_at_level_1(http_resource_https, network):
    address = IPAddressV4(network=network.reference, address=IPv4Address("192.0.2.1"))
    web_url = IPAddressHTTPURL(netloc=address.reference, path="/", scheme="https", network=network.reference, port=443)
    resource = HTTPResource(website=http_resource_https.website, web_url=web_url.reference)

    assert header_url_scan_level(make_header_url(resource, network, "https://192.0.2.1/login")) == 1


def test_json_schema_shows_the_maximum():
    properties = HTTPHeaderURL.model_json_schema()["properties"]

    assert properties["header"]["max_inherit_scan_level"] == 2
    assert properties["url"]["max_issue_scan_level"] == 2


@pytest.fixture
def redirects(octopoes_service, ooi_repository, scan_profile_repository, http_resource_https, network, valid_time):
    """Two redirects from headers at L4: one within the domain and one that leaves it."""
    octopoes_service.ooi_repository = ooi_repository
    octopoes_service.scan_profile_repository = scan_profile_repository

    targets = {}
    for key, name in (("Location", "www.example.com"), ("location", "www.example.org")):
        host = Hostname(name=name, network=network.reference)
        web_url = HostnameHTTPURL(netloc=host.reference, path="/", scheme="https", network=network.reference, port=443)
        url = URL(network=network.reference, raw=f"https://{name}/", web_url=web_url.reference)
        header = HTTPHeader(resource=http_resource_https.reference, key=key, value=str(url.raw))
        header_url = HTTPHeaderURL(header=header.reference, url=url.reference)

        for ooi in (host, web_url, url, header_url):
            add_ooi(ooi, ooi_repository, scan_profile_repository, valid_time)

        ooi_repository.save(header, valid_time)
        scan_profile_repository.save(None, DeclaredScanProfile(reference=header.reference, level=4), valid_time)
        targets[name] = web_url.reference

    return targets


def test_recalculate_gives_level_2_only_within_the_domain(redirects, octopoes_service, valid_time):
    octopoes_service.recalculate_scan_profiles(valid_time)

    levels = {n: octopoes_service.scan_profile_repository.get(r, valid_time).level for n, r in redirects.items()}
    assert levels == {"www.example.com": 2, "www.example.org": 1}


def test_inheritance_explanation_follows_the_redirect(redirects, octopoes_service, valid_time):
    octopoes_service.recalculate_scan_profiles(valid_time)

    for reference in redirects.values():
        profile = octopoes_service.scan_profile_repository.get(reference, valid_time)
        start = InheritanceSection(
            reference=reference, level=profile.level, inherited_level=None, scan_profile_type=profile.scan_profile_type
        )
        chain = octopoes_service.get_scan_profile_inheritance(reference, valid_time, [start])

        assert chain[-1].scan_profile_type == ScanProfileType.DECLARED
        assert "HTTPHeaderURL" in {section.reference.class_ for section in chain}

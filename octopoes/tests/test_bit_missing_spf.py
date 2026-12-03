import pytest
from bits.missing_spf.bit import BIT
from bits.missing_spf.missing_spf import run
from bits.spf_discovery.spf_discovery import run as discover_spf

from octopoes.models import Reference
from octopoes.models.ooi.dns.records import NXDOMAIN, DNSTXTRecord
from octopoes.models.ooi.dns.zone import Hostname
from octopoes.models.ooi.email_security import DNSSPFRecord
from octopoes.models.ooi.findings import Finding, KATFindingType

NETWORK = Reference.from_str("Network|internet")


def test_missing_spf_yields_finding_when_no_record():
    hostname = Hostname(name="example.com", network=NETWORK)

    results = list(run(hostname, [], {}))

    finding_types = [r for r in results if isinstance(r, KATFindingType)]
    findings = [r for r in results if isinstance(r, Finding)]
    assert len(finding_types) == 1
    assert finding_types[0].id == "KAT-NO-SPF"
    assert len(findings) == 1
    assert findings[0].ooi == hostname.reference


def test_missing_spf_no_finding_when_record_present():
    hostname = Hostname(name="example.com", network=NETWORK)
    spf = DNSTXTRecord(hostname=hostname.reference, value="v=spf1 ~all")

    results = list(run(hostname, [spf], {}))

    assert not [r for r in results if isinstance(r, Finding)]


def test_missing_spf_no_finding_for_subdomain():
    hostname = Hostname(name="mail.example.com", network=NETWORK)

    results = list(run(hostname, [], {}))

    assert not [r for r in results if isinstance(r, Finding)]


def test_missing_spf_no_finding_when_nxdomain():
    hostname = Hostname(name="example.com", network=NETWORK)
    nxdomain = NXDOMAIN(hostname=hostname.reference)

    results = list(run(hostname, [nxdomain], {}))

    assert results == []


def test_missing_spf_bit_consumes_txt_records_directly():
    assert any(p.ooi_type is DNSTXTRecord and p.relation_path == "hostname" for p in BIT.parameters)


@pytest.mark.parametrize("value", ["v=spf1", "V=SPF1 -all", "v=spf1 ip4:1.2.3.4 -all"])
def test_missing_spf_recognizes_version(value):
    hostname = Hostname(name="example.com", network=NETWORK)
    txt = DNSTXTRecord(hostname=hostname.reference, value=value)
    assert list(run(hostname, [txt], {})) == []


@pytest.mark.parametrize(
    "value",
    [
        "v=spf1 ip6: 2001::/48 ~all",
        "v=spf1 ip6:2001::/48~all",
        "v=spf1 ip4: 1.2.3.4 -all",
        "v=spf1 a mx ip4:1.2.3.4 ip6:2001:23:22::/48 ip6: 2001::/48~all",
    ],
)
def test_malformed_spf_is_invalid_not_missing(value):
    hostname = Hostname(name="example.com", network=NETWORK)
    txt = DNSTXTRecord(hostname=hostname.reference, value=value)
    unrelated = DNSTXTRecord(hostname=hostname.reference, value="google-site-verification=abc")

    discovery_results = list(discover_spf(txt, [], {}))
    assert KATFindingType(id="KAT-INVALID-SPF") in discovery_results
    assert any(isinstance(result, Finding) for result in discovery_results)
    assert not any(isinstance(result, DNSSPFRecord) for result in discovery_results)
    assert list(run(hostname, [unrelated, txt], {})) == []


@pytest.mark.parametrize("value", ["google-site-verification=abc", "v=spf10 -all", "v=spf1mx -all"])
def test_unrelated_txt_does_not_suppress_missing_spf(value):
    hostname = Hostname(name="example.com", network=NETWORK)
    txt = DNSTXTRecord(hostname=hostname.reference, value=value)
    assert KATFindingType(id="KAT-NO-SPF") in list(run(hostname, [txt], {}))


def test_missing_spf_no_finding_with_only_parsed_spf_record():
    # Origins created before the switch to DNSTXTRecord parameters only carry DNSSPFRecord parameters
    hostname = Hostname(name="example.com", network=NETWORK)
    spf = DNSSPFRecord(
        dns_txt_record=Reference.from_str("DNSTXTRecord|internet|example.com|v=spf1 ~all"), value="v=spf1 ~all"
    )

    assert list(run(hostname, [spf], {})) == []


def test_missing_spf_bit_keeps_spf_record_parameter_for_existing_origins():
    assert any(p.ooi_type is DNSSPFRecord and p.relation_path == "dns_txt_record.hostname" for p in BIT.parameters)

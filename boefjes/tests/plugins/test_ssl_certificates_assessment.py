import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.x509.oid import NameOID

from boefjes.plugins.kat_ssl_certificates import normalize
from boefjes.plugins.kat_ssl_certificates.normalize import run
from octopoes.models.ooi.certificate import TLSCertificateChain
from octopoes.models.ooi.findings import Finding


def host_input(name: str) -> dict:
    return {
        "object_type": "HostnameIPService",
        "primary_key": f"HostnameIPService|internet|192.0.2.10|tcp|443|https|internet|{name}",
    }


HOSTNAME_SERVICE_INPUT = host_input("example.com")

IP_SERVICE_INPUT = {"object_type": "IPService", "primary_key": "IPService|internet|192.0.2.10|tcp|443|https"}


def make_cert(
    common_name: str,
    *,
    issuer_cert=None,
    issuer_key=None,
    not_before: datetime | None = None,
    not_after: datetime | None = None,
    dns_names: list[str] | None = None,
):
    """Build a certificate; self-signed unless an issuer is given."""
    now = datetime.now(UTC)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    if issuer_cert is None:
        issuer_cert, issuer_key = name, key
    issuer_dn = issuer_cert.subject if isinstance(issuer_cert, x509.Certificate) else issuer_cert

    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(issuer_dn)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before or now - timedelta(days=1))
        .not_valid_after(not_after or now + timedelta(days=30))
    )
    if dns_names:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(n) for n in dns_names]), critical=False
        )
    return builder.sign(issuer_key, SHA256()), key


def pem(cert: x509.Certificate) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def sni_output(*certs: x509.Certificate) -> bytes:
    return (
        "Certificate chain\n"
        + "".join(f" {i} s:CN = {c.subject}\n   i:CN = {c.issuer}\n" for i, c in enumerate(certs))
        + "---\nServer certificate\n"
        + "".join(pem(c) for c in certs)
        + "---\nNo client certificate CA names sent\n---\n"
    ).encode()


def oois_for(*certs: x509.Certificate, input_ooi=None):
    return list(run(input_ooi or HOSTNAME_SERVICE_INPUT, sni_output(*certs)))


def finding_types(output) -> dict[str, list[Finding]]:
    types: dict[str, list[Finding]] = {}
    for ooi in output:
        if isinstance(ooi, Finding):
            types.setdefault(str(ooi.finding_type), []).append(ooi)
    return types


@pytest.fixture
def no_trust_store(monkeypatch):
    monkeypatch.setattr(normalize, "_trust_anchors", lambda: ())


@pytest.fixture
def unrelated_store(monkeypatch):
    """A store whose only root is unrelated to the chains under test:
    name checks run; links verify but never terminate at a root."""
    unrelated, _ = make_cert("Unrelated Root CA")
    monkeypatch.setattr(normalize, "_trust_anchors", lambda: (unrelated,))


@pytest.fixture
def trust_store(monkeypatch):
    """A trust store holding exactly the root the tests build."""
    store = {}

    def _anchors():
        return tuple(store.values())

    monkeypatch.setattr(normalize, "_trust_anchors", _anchors)
    return store


def test_missing_intermediate_fires_on_chain(trust_store):
    root, root_key = make_cert("Test Root CA")
    trust_store[hashlib.sha256(root.public_bytes(serialization.Encoding.DER)).hexdigest()] = root
    intermediate, intermediate_key = make_cert("Test Intermediate CA", issuer_cert=root, issuer_key=root_key)
    leaf, _ = make_cert("example.com", issuer_cert=intermediate, issuer_key=intermediate_key)

    findings = finding_types(oois_for(leaf))

    # The intermediate is not presented and the root only anchors itself:
    # the presentation is incomplete.
    assert "KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN" in findings


def test_full_chain_with_trusted_root_is_complete(trust_store):
    root, root_key = make_cert("Test Root CA")
    trust_store[hashlib.sha256(root.public_bytes(serialization.Encoding.DER)).hexdigest()] = root
    intermediate, intermediate_key = make_cert("Test Intermediate CA", issuer_cert=root, issuer_key=root_key)
    leaf, _ = make_cert("example.com", issuer_cert=intermediate, issuer_key=intermediate_key)

    findings = finding_types(oois_for(leaf, intermediate))

    assert "KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN" not in findings


def test_cross_sign_without_its_issuer_leaves_the_chain_incomplete(trust_store):
    # Per the chain-validation rule (#5585 round 2 discussion): each
    # presented certificate must certify its predecessor, and the
    # sequence must terminate at a trusted root. A cross-sign whose
    # root is absent certifies nothing that precedes it and never
    # reaches a root — the chain is incomplete.
    trusted_root, trusted_root_key = make_cert("Trusted Root CA")
    trust_store[hashlib.sha256(trusted_root.public_bytes(serialization.Encoding.DER)).hexdigest()] = trusted_root

    retired_root, retired_root_key = make_cert("Retired Root CA")
    cross_sign, cross_sign_key = make_cert(
        "Test Intermediate CA", issuer_cert=retired_root, issuer_key=retired_root_key
    )
    leaf, _ = make_cert("example.com", issuer_cert=cross_sign, issuer_key=cross_sign_key)

    findings = finding_types(oois_for(leaf, cross_sign))

    # The link leaf<-cross verifies (cross signed the leaf); the chain
    # is well-formed but never reaches a trusted root.
    assert "KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN" in findings
    assert findings["KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN"][0].description is None


def test_junk_after_leaf_is_malformed(trust_store):
    # A presentation containing a certificate that does not certify its
    # predecessor is malformed — a broken link, not a missing one.
    unrelated, unrelated_key = make_cert("Unrelated Root CA")
    trust_store[hashlib.sha256(unrelated.public_bytes(serialization.Encoding.DER)).hexdigest()] = unrelated
    intermediate, intermediate_key = make_cert("Test Intermediate CA", issuer_cert=unrelated, issuer_key=unrelated_key)
    leaf, _ = make_cert("example.com", issuer_cert=intermediate, issuer_key=intermediate_key)
    junk, _ = make_cert("Some Other CA")

    findings = finding_types(oois_for(leaf, junk))

    assert "KATFindingType|KAT-MALFORMED-CERTIFICATE-CHAIN" in findings
    assert "KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN" not in findings
    assert findings["KATFindingType|KAT-MALFORMED-CERTIFICATE-CHAIN"][0].description is None


def test_root_in_store_anchors_directly(trust_store):
    root, root_key = make_cert("Test Root CA")
    trust_store[hashlib.sha256(root.public_bytes(serialization.Encoding.DER)).hexdigest()] = root
    intermediate, intermediate_key = make_cert("Test Intermediate CA", issuer_cert=root, issuer_key=root_key)
    leaf, _ = make_cert("example.com", issuer_cert=intermediate, issuer_key=intermediate_key)

    # The intermediate alone is enough: its issuer is a trusted root.
    findings = finding_types(oois_for(leaf, intermediate))

    assert "KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN" not in findings


def test_self_signed_leaf_fires_self_signed_not_incomplete(trust_store):
    # A store with only an unrelated root: the self-signed leaf anchors nowhere.
    unrelated, _ = make_cert("Unrelated Root CA")
    trust_store[hashlib.sha256(unrelated.public_bytes(serialization.Encoding.DER)).hexdigest()] = unrelated
    self_signed, _ = make_cert("admin.internal", dns_names=["admin.internal"])

    findings = finding_types(oois_for(self_signed))

    # One meaning per finding type: a self-signed leaf is not an incomplete
    # chain, it is its own finding.
    assert "KATFindingType|KAT-SELF-SIGNED-CERTIFICATE" in findings
    assert "KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN" not in findings


def test_trusted_root_presented_alone_fires_nothing(trust_store):
    # A trust anchor presented by itself is neither self-signed (excluded)
    # nor incomplete (it anchors). Its name covers the presentation's to
    # keep the mismatch check out of the way.
    root, _ = make_cert("example.com", dns_names=["example.com"])
    trust_store[hashlib.sha256(root.public_bytes(serialization.Encoding.DER)).hexdigest()] = root

    findings = finding_types(oois_for(root))

    assert findings == {}


def test_no_trust_store_raises(no_trust_store):
    # An empty trust store is a broken worker image: every assessment
    # after it would be void, so the run fails loudly instead of
    # silently assessing nothing.
    import pytest

    with pytest.raises(RuntimeError, match="No trust anchors"):
        list(oois_for(make_cert("example.com")[0]))


def test_hostname_mismatch_fires_on_chain(unrelated_store):
    # The leaf covers api.example.com; the presentation claims example.com.
    leaf, _ = make_cert("api.example.com", dns_names=["api.example.com"])

    findings = finding_types(oois_for(leaf))

    assert "KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH" in findings
    finding = findings["KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH"][0]
    assert str(finding.ooi).startswith("TLSCertificateChain|")


def test_hostname_covered_by_wildcard_does_not_fire(unrelated_store):
    # RFC 6125: a wildcard covers exactly one label, so *.example.com
    # covers www.example.com but not example.com itself.
    leaf, _ = make_cert("example.com", dns_names=["*.example.com"])

    findings = finding_types(oois_for(leaf, input_ooi=host_input("www.example.com")))

    assert "KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH" not in findings

    findings = finding_types(oois_for(leaf, input_ooi=host_input("example.com")))

    assert "KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH" in findings


def test_hostname_covered_by_san_does_not_fire(unrelated_store):
    leaf, _ = make_cert("example.com", dns_names=["example.com", "www.example.com"])

    findings = finding_types(oois_for(leaf))

    assert "KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH" not in findings


def test_sanless_certificate_fires_mismatch(unrelated_store):
    # Modern clients ignore the common name (RFC 6125 leaves the CN to
    # legacy clients), so a certificate without a SAN is rejected regardless
    # of its CN — matching V1, where a SAN-less certificate fired the
    # mismatch. Even a CN identical to the visited name does not save it.
    for cn in ("example.com", "Example.com"):
        leaf, _ = make_cert(cn)
        findings = finding_types(oois_for(leaf))
        assert "KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH" in findings, cn


def test_non_wildcard_san_does_not_cover_sibling_subdomains(unrelated_store):
    # A SAN without the * prefix is not a wildcard: before the check, a SAN
    # m.example.com matched www.example.com (wildcard[2:] on a non-wildcard
    # happens to equal the parent domain) and suppressed the mismatch.
    leaf, _ = make_cert("m.example.com", dns_names=["m.example.com"])

    findings = finding_types(oois_for(leaf, input_ooi=host_input("www.example.com")))

    assert "KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH" in findings


def test_null_sni_presentation_is_never_assessed_for_mismatch(unrelated_store):
    # A connection without a server name claims nothing about a name.
    leaf, _ = make_cert("example.com", dns_names=["*.other.example.com"])

    findings = finding_types(oois_for(leaf, input_ooi=IP_SERVICE_INPUT))

    assert "KATFindingType|KAT-SSL-CERT-HOSTNAME-MISMATCH" not in findings


def test_findings_reference_the_built_objects(unrelated_store):
    # The findings bind to the same OOI objects the normalizer built.
    root, root_key = make_cert("Test Root CA")
    intermediate, intermediate_key = make_cert("Test Intermediate CA", issuer_cert=root, issuer_key=root_key)
    leaf, _ = make_cert("unrelated.example.com", issuer_cert=intermediate, issuer_key=intermediate_key)

    output = oois_for(leaf)
    chains = [o for o in output if isinstance(o, TLSCertificateChain)]
    findings = [o for o in output if isinstance(o, Finding)]

    mismatch = next(f for f in findings if "HOSTNAME-MISMATCH" in str(f.finding_type))
    assert mismatch.ooi == chains[0].reference
    # Findings carry no dynamic description: the text comes from the
    # finding-type registry (kat_finding_types.json).
    assert mismatch.description is None


def test_cross_signed_root_after_a_trusted_path_is_complete(trust_store):
    trusted_root, trusted_root_key = make_cert("Trusted Root CA")
    trust_store[hashlib.sha256(trusted_root.public_bytes(serialization.Encoding.DER)).hexdigest()] = trusted_root
    retired_root, retired_root_key = make_cert("Retired Root CA")
    now = datetime.now(UTC)
    cross_sign = (
        x509.CertificateBuilder()
        .subject_name(trusted_root.subject)
        .issuer_name(retired_root.subject)
        .public_key(trusted_root_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(retired_root_key, SHA256())
    )
    intermediate, intermediate_key = make_cert(
        "Test Intermediate CA", issuer_cert=trusted_root, issuer_key=trusted_root_key
    )
    leaf, _ = make_cert("example.com", issuer_cert=intermediate, issuer_key=intermediate_key, dns_names=["example.com"])

    findings = finding_types(oois_for(leaf, intermediate, cross_sign))

    assert findings == {}


def test_untrusted_private_root_presented_is_incomplete(unrelated_store):
    private_root, private_root_key = make_cert("Private Root CA")
    leaf, _ = make_cert("example.com", issuer_cert=private_root, issuer_key=private_root_key, dns_names=["example.com"])

    findings = finding_types(oois_for(leaf, private_root))

    assert "KATFindingType|KAT-INCOMPLETE-CERTIFICATE-CHAIN" in findings


def test_presentation_of_only_unparsable_entries(unrelated_store):
    raw = (
        b"Certificate chain\n---\nServer certificate\n"
        b"-----BEGIN CERTIFICATE-----\nZm9vYmFy\n-----END CERTIFICATE-----\n---\n"
    )

    findings = finding_types(run(HOSTNAME_SERVICE_INPUT, raw))

    assert "KATFindingType|KAT-UNPARSEABLE-CERTIFICATE" in findings


def test_expired_intermediate_fires_on_the_intermediate(trust_store):
    root, root_key = make_cert("Test Root CA")
    trust_store[hashlib.sha256(root.public_bytes(serialization.Encoding.DER)).hexdigest()] = root
    now = datetime.now(UTC)
    intermediate, intermediate_key = make_cert(
        "Test Intermediate CA",
        issuer_cert=root,
        issuer_key=root_key,
        not_before=now - timedelta(days=100),
        not_after=now - timedelta(days=1),
    )
    leaf, _ = make_cert("example.com", issuer_cert=intermediate, issuer_key=intermediate_key, dns_names=["example.com"])

    output = oois_for(leaf, intermediate)
    expired = finding_types(output)["KATFindingType|KAT-CERTIFICATE-EXPIRED"]

    assert [str(f.ooi) for f in expired] == [f"X509CertificateV2|{intermediate.fingerprint(SHA256()).hex()}"]


def test_trust_anchors_skip_a_certificate_that_cannot_be_parsed(monkeypatch, caplog):
    """One anchor that cryptography refuses must not empty the trust store:
    the others are still loaded and the bad one is skipped with a warning."""
    good, _ = make_cert("Good Root CA")
    unparsable = b"\x30\x03\x02\x01\x00"

    class StubContext:
        def get_ca_certs(self, binary_form=False):
            return [good.public_bytes(serialization.Encoding.DER), unparsable]

    monkeypatch.setattr(normalize.ssl, "create_default_context", StubContext)

    with caplog.at_level("WARNING"):
        anchors = normalize._trust_anchors.__wrapped__()

    assert anchors == (good,)
    assert any("cannot be parsed" in record.message for record in caplog.records)

from reports.report_types.findings_report.report import FindingsReport
from tools.ooi_helpers import SOFTWARE_FINDINGS_PATH

from octopoes.models import Reference
from octopoes.models.ooi.findings import CVEFindingType, Finding, RiskLevelSeverity
from octopoes.models.ooi.software import Software, SoftwareInstance
from octopoes.models.pagination import Paginated
from octopoes.models.tree import ReferenceTree
from octopoes.models.types import OOIType


def test_findings_report_no_findings(mock_octopoes_api_connector, valid_time, hostname, tree_data_no_findings):
    mock_octopoes_api_connector.oois = {hostname.reference: hostname}

    mock_octopoes_api_connector.tree = {hostname.reference: ReferenceTree.model_validate(tree_data_no_findings)}

    report = FindingsReport(mock_octopoes_api_connector)
    data = report.generate_data(str(hostname.reference), valid_time)

    assert data["summary"]["total_by_severity"]["critical"] == 0
    assert data["summary"]["total_by_severity_per_finding_type"]["critical"] == 0
    assert data["summary"]["total_finding_types"] == 0
    assert data["summary"]["total_occurrences"] == 0


def test_findings_report_two_findings_one_finding_type(
    mock_octopoes_api_connector, valid_time, hostname, tree_data_findings, finding_types
):
    mock_octopoes_api_connector.oois = {
        finding_types[0].reference: finding_types[0],
        finding_types[1].reference: finding_types[1],
    }

    # This tree data contains four OOIs, three of which are findings that contain two different finding_types.
    mock_octopoes_api_connector.tree = {hostname.reference: ReferenceTree.model_validate(tree_data_findings)}

    report = FindingsReport(mock_octopoes_api_connector)
    data = report.generate_data(str(hostname.reference), valid_time)

    assert data["finding_types"][0]["finding_type"] == finding_types[0]
    assert data["finding_types"][1]["finding_type"] == finding_types[1]
    assert data["summary"]["total_by_severity"]["critical"] == 3
    assert data["summary"]["total_by_severity_per_finding_type"]["critical"] == 2
    assert data["summary"]["total_finding_types"] == 2
    assert data["summary"]["total_occurrences"] == 3


def test_findings_report_includes_cve_bound_to_software(mock_octopoes_api_connector, valid_time, hostname, ipaddressv4):
    """A CVE hangs on the Software OOI, so the object tree never reaches it (#5321).

    The report has to walk the last hop -- Software -> Finding -- itself, and report the finding
    on the asset running that software rather than on the Software OOI.
    """
    software = Software(name="nginx", version="1.0")
    instance = SoftwareInstance(ooi=ipaddressv4.reference, software=software.reference)
    finding_type = CVEFindingType(id="CVE-2024-0001", risk_score=9.8, risk_severity=RiskLevelSeverity.CRITICAL)
    finding = Finding(finding_type=finding_type.reference, ooi=software.reference, description="")

    mock_octopoes_api_connector.oois = {finding_type.reference: finding_type}
    mock_octopoes_api_connector.tree = {
        hostname.reference: ReferenceTree.model_validate(
            {
                "root": {"reference": str(hostname.reference), "children": {}},
                "store": {str(instance.reference): instance.model_dump(mode="json")},
            }
        )
    }
    mock_octopoes_api_connector.queries = {SOFTWARE_FINDINGS_PATH: {str(software.reference): [finding]}}

    report = FindingsReport(mock_octopoes_api_connector)
    data = report.generate_data(str(hostname.reference), valid_time)

    assert data["finding_types"][0]["finding_type"] == finding_type
    assert data["summary"]["total_occurrences"] == 1
    assert data["summary"]["total_by_severity"]["critical"] == 1

    # Reported on the asset running the software, not on the shared Software OOI the CVE hangs on.
    occurrence = data["finding_types"][0]["occurrences"][0]
    assert occurrence["affected_ooi"] == ipaddressv4.reference
    assert occurrence["finding"].ooi == software.reference


def test_findings_report_attributes_direct_findings_to_their_own_ooi(
    mock_octopoes_api_connector, valid_time, hostname, tree_data_findings, finding_types
):
    """Findings that hang on the object itself keep pointing at it."""
    mock_octopoes_api_connector.oois = {finding_type.reference: finding_type for finding_type in finding_types[:2]}
    mock_octopoes_api_connector.tree = {hostname.reference: ReferenceTree.model_validate(tree_data_findings)}

    report = FindingsReport(mock_octopoes_api_connector)
    data = report.generate_data(str(hostname.reference), valid_time)

    for finding_type in data["finding_types"]:
        for occurrence in finding_type["occurrences"]:
            assert occurrence["affected_ooi"] == occurrence["finding"].ooi


def _software_findings_report(mock_octopoes_api_connector, valid_time, hostname, assets: list[str]):
    """Report on a hostname whose tree holds one vulnerable package, installed on each of `assets`."""
    software = Software(name="nginx", version="1.0")
    instances = [SoftwareInstance(ooi=Reference.from_str(asset), software=software.reference) for asset in assets]
    finding_type = CVEFindingType(id="CVE-2024-0001", risk_score=9.8, risk_severity=RiskLevelSeverity.CRITICAL)
    finding = Finding(finding_type=finding_type.reference, ooi=software.reference, description="")

    mock_octopoes_api_connector.oois = {finding_type.reference: finding_type}
    mock_octopoes_api_connector.tree = {
        hostname.reference: ReferenceTree.model_validate(
            {
                "root": {"reference": str(hostname.reference), "children": {}},
                "store": {str(i.reference): i.model_dump(mode="json") for i in instances},
            }
        )
    }
    # Keyed on the Software: a query per instance would raise a KeyError in the mock.
    mock_octopoes_api_connector.queries = {SOFTWARE_FINDINGS_PATH: {str(software.reference): [finding]}}

    return FindingsReport(mock_octopoes_api_connector).generate_data(str(hostname.reference), valid_time)


def test_findings_report_counts_every_install_of_shared_software(mock_octopoes_api_connector, valid_time, hostname):
    """One package on two ports is two installs: each is an occurrence, on its own asset."""
    ports = ["IPPort|testnetwork|1.1.1.1|tcp|80", "IPPort|testnetwork|1.1.1.1|tcp|443"]
    data = _software_findings_report(mock_octopoes_api_connector, valid_time, hostname, ports)

    occurrences = data["finding_types"][0]["occurrences"]
    assert sorted(str(occurrence["affected_ooi"]) for occurrence in occurrences) == sorted(ports)
    assert data["summary"]["total_occurrences"] == 2
    assert data["summary"]["total_by_severity"]["critical"] == 2
    assert data["summary"]["total_finding_types"] == 1


def test_findings_report_counts_paths_of_one_site_as_one_install(mock_octopoes_api_connector, valid_time, hostname):
    """The same package seen on several paths of one site is one install; another port is another."""
    urls = [
        "HostnameHTTPURL|https|testnetwork|example.com|443|/blog/",
        "HostnameHTTPURL|https|testnetwork|example.com|443|/",
        "HostnameHTTPURL|https|testnetwork|example.com|8443|/",
    ]
    data = _software_findings_report(mock_octopoes_api_connector, valid_time, hostname, urls)

    occurrences = data["finding_types"][0]["occurrences"]
    assert sorted(str(occurrence["affected_ooi"]) for occurrence in occurrences) == [urls[1], urls[2]]
    assert data["summary"]["total_occurrences"] == 2


def test_findings_report_with_more_than_50_finding_types(
    mock_octopoes_api_connector, valid_time, hostname, tree_data_findings, finding_types
):
    """
    Regression test for SSC-ICT-Innovatie/nl-kat-coordination#5628: findings may not
    be dropped when the organisation has more than DEFAULT_LIMIT (50) finding types.
    """
    # 60 unrelated CVE finding types. Ordered by object_type they fill the first
    # page of a limited list_objects call, pushing the KAT finding types out.
    filler_types = [CVEFindingType(id=f"CVE-2020-{i:04d}", description="filler") for i in range(60)]

    mock_octopoes_api_connector.oois = {
        **{finding_type.reference: finding_type for finding_type in filler_types},
        finding_types[0].reference: finding_types[0],
        finding_types[1].reference: finding_types[1],
    }

    mock_octopoes_api_connector.tree = {hostname.reference: ReferenceTree.model_validate(tree_data_findings)}

    # Simulate the real API: list_objects returns at most the first 50 items.
    def limited_list_objects(types, valid_time, offset=0, limit=50, **kwargs):
        items = sorted(mock_octopoes_api_connector.oois.values(), key=lambda ooi: ooi.ooi_type)
        return Paginated[OOIType](items=items[offset : offset + limit], count=len(items))

    mock_octopoes_api_connector.list_objects = limited_list_objects

    report = FindingsReport(mock_octopoes_api_connector)
    data = report.generate_data(str(hostname.reference), valid_time)

    assert data["summary"]["total_by_severity"]["critical"] == 3
    assert data["summary"]["total_finding_types"] == 2
    assert data["summary"]["total_occurrences"] == 3

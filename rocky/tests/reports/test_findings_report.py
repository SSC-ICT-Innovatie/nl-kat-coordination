from reports.report_types.findings_report.report import FindingsReport

from octopoes.models.ooi.findings import CVEFindingType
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

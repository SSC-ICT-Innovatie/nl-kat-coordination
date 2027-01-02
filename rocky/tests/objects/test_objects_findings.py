from datetime import UTC, datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.template.loader import render_to_string
from pytest_django.asserts import assertContains, assertNotContains

from octopoes.models.ooi.findings import Finding, KATFindingType, MutedFindingKind, RiskLevelSeverity
from octopoes.models.pagination import Paginated
from octopoes.models.tree import ReferenceTree
from rocky.views.finding_list import FindingListView
from rocky.views.ooi_add import OOIAddView
from rocky.views.ooi_detail import OOIDetailView
from rocky.views.ooi_findings import OOIFindingListView
from rocky.views.ooi_mute import MuteFindingsBulkView, MuteFindingView
from tests.conftest import setup_request

TREE_DATA = {
    "root": {
        "reference": "Finding|Network|testnetwork|KAT-000",
        "children": {"ooi": [{"reference": "Network|testnetwork", "children": {}}]},
    },
    "store": {
        "Network|testnetwork": {"object_type": "Network", "primary_key": "Network|testnetwork", "name": "testnetwork"},
        "Finding|Network|testnetwork|KAT-000": {
            "object_type": "Finding",
            "primary_key": "Finding|Network|testnetwork|KAT-000",
            "ooi": "Network|testnetwork",
            "finding_type": "KATFindingType|KAT-000",
        },
    },
}


MUTED_FINDING_TREE_DATA = {
    "root": {
        "reference": "MutedFinding|Network|testnetwork|KAT-000",
        "children": {"ooi": [{"reference": "Finding|Network|testnetwork|KAT-000", "children": {}}]},
    },
    "store": {
        "MutedFinding|Network|testnetwork|KAT-000": {
            "object_type": "MutedFinding",
            "primary_key": "MutedFinding|Network|testnetwork|KAT-000",
            "finding": "Finding|Network|testnetwork|KAT-000",
            "reason": "Hallo",
        },
        "Network|testnetwork": {"object_type": "Network", "primary_key": "Network|testnetwork", "name": "testnetwork"},
        "Finding|Network|testnetwork|KAT-000": {
            "object_type": "Finding",
            "primary_key": "Finding|Network|testnetwork|KAT-000",
            "ooi": "Network|testnetwork",
            "finding_type": "KATFindingType|KAT-000",
        },
    },
}


HISTORIC_MOMENT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def test_ooi_finding_list(rf, client_member, mock_organization_view_octopoes):
    mock_organization_view_octopoes().get_tree.return_value = ReferenceTree.model_validate(TREE_DATA)

    request = setup_request(rf.get("ooi_findings"), client_member.user)
    response = OOIFindingListView.as_view()(
        request, organization_code=client_member.organization.code, temporal_context=None, ooi="Network|testnetwork"
    )

    assert response.status_code == 200
    assert mock_organization_view_octopoes().get_tree.call_count == 1
    assertContains(response, "Add finding")


@pytest.mark.parametrize("member", ["superuser_member", "redteam_member"])
def test_mute_finding_button_is_visible(request, member, rf, mock_organization_view_octopoes, mock_scheduler, mocker):
    mocker.patch("katalogus.client.KATalogusClient")
    mock_organization_view_octopoes().get_tree.return_value = ReferenceTree.model_validate(TREE_DATA)

    member = request.getfixturevalue(member)

    response = OOIDetailView.as_view()(
        setup_request(rf.get("ooi_detail", {"ooi_id": "Network|testnetwork"}), member.user),
        organization_code=member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    assertContains(response, "Mute finding")


@pytest.mark.parametrize("member", ["admin_member", "client_member"])
def test_mute_finding_button_is_not_visible_without_perms(
    request, member, rf, mock_organization_view_octopoes, mock_scheduler, mocker
):
    mocker.patch("katalogus.client.KATalogusClient")
    mock_organization_view_octopoes().get_tree.return_value = ReferenceTree.model_validate(TREE_DATA)

    member = request.getfixturevalue(member)

    response = OOIDetailView.as_view()(
        setup_request(rf.get("ooi_detail", {"ooi_id": "Network|testnetwork"}), member.user),
        organization_code=member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    assertNotContains(response, "Mute finding")


@pytest.mark.parametrize("member", ["superuser_member", "redteam_member"])
def test_mute_finding_form_view(request, member, rf, mock_organization_view_octopoes):
    member = request.getfixturevalue(member)
    mock_organization_view_octopoes().get_tree.return_value = ReferenceTree.model_validate(TREE_DATA)
    response = MuteFindingView.as_view()(
        setup_request(rf.get("finding_mute"), member.user),
        organization_code=member.organization.code,
        temporal_context=None,
        ooi="Finding|Network|testnetwork|KAT-000",
    )

    assert response.status_code == 200

    assertContains(response, "Reason:")
    assertContains(response, "Mute")
    assertContains(response, "Cancel")
    assertContains(response, "Suppress finding: ")


@pytest.mark.parametrize("member", ["admin_member", "client_member"])
def test_mute_finding_form_view_no_perms(request, member, rf, mock_organization_view_octopoes):
    member = request.getfixturevalue(member)
    with pytest.raises(PermissionDenied):
        MuteFindingView.as_view()(
            setup_request(rf.get("finding_mute"), member.user),
            organization_code=member.organization.code,
            temporal_context=None,
        )


def test_mute_finding_post(
    rf,
    redteam_member,
    mock_bytes_client,
    mock_scheduler,
    mock_organization_view_octopoes,
    lazy_task_list_with_boefje,
    mocker,
):
    # post from the finding mute view
    muted_finding = MUTED_FINDING_TREE_DATA["store"]["MutedFinding|Network|testnetwork|KAT-000"]
    request = setup_request(
        rf.post(
            "finding_mute",
            {
                "ooi_type": muted_finding["object_type"],
                "finding": muted_finding["finding"],
                "reason": muted_finding["reason"],
            },
        ),
        redteam_member.user,
    )
    # Uses same ooi_add post request to add a MuteFinding object
    response = OOIAddView.as_view()(
        request, organization_code=redteam_member.organization.code, ooi_type="MutedFinding"
    )

    # Redirects to ooi_detail
    assert response.status_code == 302

    mocker.patch("katalogus.client.KATalogusClient")
    resulted_request = setup_request(rf.get(response.url), redteam_member.user)

    mock_organization_view_octopoes().get_tree.return_value = ReferenceTree.model_validate(MUTED_FINDING_TREE_DATA)
    mock_scheduler.get_lazy_task_list.return_value = lazy_task_list_with_boefje

    resulted_response = OOIDetailView.as_view()(
        resulted_request, organization_code=redteam_member.organization.code, temporal_context=None
    )

    assert resulted_response.status_code == 200
    assertContains(resulted_response, "Reason")
    assertContains(resulted_response, "Muted Network|testnetwork|KAT-000")
    assertContains(resulted_response, "MutedFinding")
    assertContains(resulted_response, muted_finding["reason"])
    assertContains(resulted_response, "KAT-000 @ testnetwork")


def test_muted_finding_button_not_presence(rf, mock_organization_view_octopoes, network, finding_types, redteam_member):
    mock_organization_view_octopoes().list_findings.return_value = Paginated[Finding](
        count=1,
        items=[
            Finding(
                finding_type=finding_types[0].reference,
                ooi=network.reference,
                proof="proof",
                description="test description 123",
                reproduce="reproduce",
            )
        ],
    )
    mock_organization_view_octopoes().load_objects_bulk.return_value = {
        network.reference: network,
        finding_types[0].reference: finding_types[0],
    }

    response = FindingListView.as_view()(
        setup_request(rf.get("finding_list"), redteam_member.user),
        organization_code=redteam_member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    assertContains(
        response,
        '<a class="button ghost" href="#mute-findings-modal"><icon aria-hidden="true" '
        'class="icon ti-bell-off"></icon>Mute findings</a>',
    )


@pytest.mark.parametrize("member", ["superuser_member", "redteam_member"])
def test_muted_finding_button_presence_more_findings_and_post(
    rf,
    request,
    member,
    mock_organization_view_octopoes,
    network,
    finding_types,
    mocker,
    mock_bytes_client,
    mock_scheduler,
):
    member = request.getfixturevalue(member)
    finding_1 = Finding(
        finding_type=finding_types[0].reference,
        ooi=network.reference,
        proof="proof",
        description="test description 123",
        reproduce="reproduce",
    )
    finding_2 = Finding(
        finding_type=finding_types[1].reference,
        ooi=network.reference,
        proof="proof",
        description="test description 123",
        reproduce="reproduce",
    )
    mock_organization_view_octopoes().list_findings.return_value = Paginated[Finding](
        count=2, items=[finding_1, finding_2]
    )

    mock_organization_view_octopoes().load_objects_bulk.return_value = {
        network.reference: network,
        finding_types[0].reference: finding_types[0],
        finding_types[1].reference: finding_types[1],
    }

    response = FindingListView.as_view()(
        setup_request(rf.get("finding_list"), member.user),
        organization_code=member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    assertContains(response, '<input class="toggle-all" data-toggle-target="finding" type="checkbox">', html=True)
    assertContains(response, '<input type="checkbox" name="finding" value="' + finding_1.primary_key + '">', html=True)
    assertContains(
        response,
        '<a class="button ghost" href="#mute-findings-modal"><icon aria-hidden="true" '
        'class="icon ti-bell-off"></icon>Mute findings</a>',
    )

    request = setup_request(
        rf.post("finding_mute_bulk", {"finding": [finding_1, finding_2], "reason": "testing"}), member.user
    )

    response_post = MuteFindingsBulkView.as_view()(
        request, organization_code=member.organization.code, temporal_context=None
    )

    assert response_post.status_code == 302


@pytest.mark.parametrize("member", ["admin_member", "client_member"])
def test_can_mute_findings_perms(rf, request, member, mock_organization_view_octopoes, network, finding_types):
    member = request.getfixturevalue(member)
    mock_organization_view_octopoes().list_findings.return_value = Paginated[Finding](
        count=2,
        items=[
            Finding(
                finding_type=finding_types[0].reference,
                ooi=network.reference,
                proof="proof",
                description="test description 123",
                reproduce="reproduce",
            ),
            Finding(
                finding_type=finding_types[1].reference,
                ooi=network.reference,
                proof="proof",
                description="test description 123",
                reproduce="reproduce",
            ),
        ],
    )

    mock_organization_view_octopoes().load_objects_bulk.return_value = {
        network.reference: network,
        finding_types[0].reference: finding_types[0],
        finding_types[1].reference: finding_types[1],
    }

    response = FindingListView.as_view()(
        setup_request(rf.get("finding_list"), member.user),
        organization_code=member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    assertNotContains(
        response,
        '<a class="button ghost" href="#mute-findings-modal"><icon aria-hidden="true" '
        'class="icon ti-bell-off"></icon>Mute findings</a>',
    )


@pytest.mark.parametrize("member", ["superuser_member", "admin_member", "redteam_member", "client_member"])
def test_findings_list_filtering(
    rf,
    request,
    member,
    mock_organization_view_octopoes,
    network,
    finding_types,
    mocker,
    mock_bytes_client,
    mock_scheduler,
):
    member = request.getfixturevalue(member)
    # Severity Critical
    finding_1 = Finding(
        finding_type=finding_types[1].reference,
        ooi=network.reference,
        proof="proof",
        description="test description 123",
        reproduce="reproduce",
    )
    # Severity Low
    finding_2 = Finding(
        finding_type=finding_types[2].reference,
        ooi=network.reference,
        proof="proof",
        description="test description 123",
        reproduce="reproduce",
    )
    mock_organization_view_octopoes().list_findings.return_value = Paginated[Finding](
        count=2, items=[finding_1, finding_2]
    )

    mock_organization_view_octopoes().load_objects_bulk.return_value = {
        network.reference: network,
        finding_types[1].reference: finding_types[1],
        finding_types[2].reference: finding_types[2],
    }

    response = FindingListView.as_view()(
        setup_request(rf.get("finding_list"), member.user),
        organization_code=member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    assert len(response.context_data["object_list"]) == 2

    request_filtering = setup_request(rf.get("finding_list", {"severity": "low"}), member.user)
    FindingListView.as_view()(request_filtering, organization_code=member.organization.code, temporal_context=None)

    assert mock_organization_view_octopoes().list_findings.mock_calls[1].kwargs["severities"] == {RiskLevelSeverity.LOW}


def test_mute_findings_bulk_writes_at_the_viewed_time(rf, redteam_member, mock_organization_view_octopoes, mocker):
    """Muting while viewing a moment in the past records the mute at that moment."""
    create_oois = mocker.patch("rocky.views.ooi_mute.create_oois")
    finding = "Finding|Network|testnetwork|KAT-000"

    request = setup_request(
        rf.post("finding_mute_bulk", {"finding": [finding], "reason": "testing"}), redteam_member.user
    )
    response = MuteFindingsBulkView.as_view()(
        request, organization_code=redteam_member.organization.code, temporal_context=HISTORIC_MOMENT
    )

    assert response.status_code == 302
    assert create_oois.call_args.args[3] == HISTORIC_MOMENT


def test_unmute_findings_bulk_deletes_at_the_viewed_time(rf, redteam_member, mock_organization_view_octopoes):
    """Unmuting while viewing a moment in the past takes effect at that moment, not now."""
    finding = "Finding|Network|testnetwork|KAT-000"

    request = setup_request(
        rf.post("finding_mute_bulk", {"finding": [finding], "unmute": "unmute"}), redteam_member.user
    )
    response = MuteFindingsBulkView.as_view()(
        request, organization_code=redteam_member.organization.code, temporal_context=HISTORIC_MOMENT
    )

    assert response.status_code == 302
    assert mock_organization_view_octopoes().delete_many.call_args.args[1] == HISTORIC_MOMENT


def test_findings_list_shows_current_proof_for_merged_cipher_finding(client_member, network):
    """A re-inferred cipher finding keeps its old description next to the new proof; the table shows the proof."""
    finding = Finding(
        finding_type="KATFindingType|KAT-MEDIUM-TLS-CIPHER",
        ooi=network.reference,
        description="One or more of the cipher suites should not be used because:\nCipher A - removed suite (Medium).",
        proof="One or more of the cipher suites should not be used because:\nCipher B - current suite.",
    )
    finding_type = KATFindingType(id="KAT-MEDIUM-TLS-CIPHER", risk_severity=RiskLevelSeverity.MEDIUM)

    html = render_to_string(
        "oois/ooi_detail_findings_list.html",
        {"findings": [(finding, finding_type)], "ooi": network, "organization": client_member.organization},
    )

    assert "Cipher B - current suite." in html
    assert "Cipher A - removed suite" not in html


@pytest.mark.parametrize("member", ["superuser_member", "redteam_member"])
def test_mute_findings_modal_fields_belong_to_finding_list_form(
    rf, request, member, mock_organization_view_octopoes, network, finding_types
):
    member = request.getfixturevalue(member)
    finding = Finding(finding_type=finding_types[0].reference, ooi=network.reference, proof="proof")
    mock_organization_view_octopoes().list_findings.return_value = Paginated[Finding](count=1, items=[finding])
    mock_organization_view_octopoes().load_objects_bulk.return_value = {
        network.reference: network,
        finding_types[0].reference: finding_types[0],
    }

    response = FindingListView.as_view()(
        setup_request(rf.get("finding_list"), member.user),
        organization_code=member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    # The modal's inputs live outside <form id="finding-list-form">: without the form attribute
    # the browser never submits them with the selected findings.
    assertContains(
        response,
        '<textarea name="reason" cols="5" rows="3" id="id_reason" form="finding-list-form"></textarea>',
        html=True,
    )
    assertContains(
        response,
        '<input type="datetime-local" name="end_valid_time" id="id_end_valid_time" form="finding-list-form">',
        html=True,
    )


def test_mute_findings_bulk_stores_reason_and_expiry(
    rf, redteam_member, mock_organization_view_octopoes, mock_bytes_client, network, finding_types, mocker
):
    create_oois = mocker.patch("rocky.views.ooi_mute.create_oois")
    finding = Finding(finding_type=finding_types[0].reference, ooi=network.reference, proof="proof")
    request = setup_request(
        rf.post(
            "finding_mute_bulk",
            {"finding": [finding.primary_key], "reason": "accepted risk", "end_valid_time": "2027-01-31T12:30"},
        ),
        redteam_member.user,
    )

    response = MuteFindingsBulkView.as_view()(
        request, organization_code=redteam_member.organization.code, temporal_context=None
    )

    assert response.status_code == 302
    muted = create_oois.call_args.args[2]
    assert [m.reason for m in muted] == ["accepted risk"]
    assert create_oois.call_args.args[4] == datetime(2027, 1, 31, 12, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("posted_kind", "expected_kind"),
    [
        ("false_positive", MutedFindingKind.FALSE_POSITIVE),
        ("accepted", MutedFindingKind.ACCEPTED),
        ("muted", MutedFindingKind.MUTED),
        ("bogus", MutedFindingKind.MUTED),
        (None, MutedFindingKind.MUTED),
    ],
)
def test_mute_findings_bulk_kind(
    rf,
    redteam_member,
    mock_organization_view_octopoes,
    mock_bytes_client,
    network,
    finding_types,
    mocker,
    posted_kind,
    expected_kind,
):
    create_oois = mocker.patch("rocky.views.ooi_mute.create_oois")
    finding = Finding(finding_type=finding_types[0].reference, ooi=network.reference)
    data = {"finding": [finding.primary_key], "reason": "testing"}
    if posted_kind is not None:
        data["kind"] = posted_kind

    request = setup_request(rf.post("finding_mute_bulk", data), redteam_member.user)
    response = MuteFindingsBulkView.as_view()(
        request, organization_code=redteam_member.organization.code, temporal_context=None
    )

    assert response.status_code == 302
    (muted_finding,) = create_oois.call_args.args[2]
    assert muted_finding.finding == finding.reference
    assert muted_finding.kind == expected_kind


@pytest.mark.parametrize(
    ("muted_findings", "only_muted", "only_muted_kind", "unmute_label"),
    [
        ("false-positive", True, "false_positive", "Unmark false positives"),
        ("accepted", True, "accepted", "Unmark accepted"),
        ("muted", True, "muted", "Unmute findings"),
        ("all", False, None, None),
        ("non-muted", False, None, None),
    ],
)
def test_findings_list_muted_kind_filter(
    rf,
    redteam_member,
    mock_organization_view_octopoes,
    network,
    finding_types,
    muted_findings,
    only_muted,
    only_muted_kind,
    unmute_label,
):
    finding = Finding(finding_type=finding_types[0].reference, ooi=network.reference)
    mock_organization_view_octopoes().list_findings.return_value = Paginated[Finding](count=1, items=[finding])
    mock_organization_view_octopoes().load_objects_bulk.return_value = {
        network.reference: network,
        finding_types[0].reference: finding_types[0],
    }

    response = FindingListView.as_view()(
        setup_request(rf.get("finding_list", {"muted_findings": muted_findings}), redteam_member.user),
        organization_code=redteam_member.organization.code,
        temporal_context=None,
    )

    assert response.status_code == 200
    kwargs = mock_organization_view_octopoes().list_findings.mock_calls[-1].kwargs
    assert kwargs["only_muted"] is only_muted
    assert kwargs["only_muted_kind"] == only_muted_kind
    if unmute_label:
        assertContains(response, unmute_label)
    else:
        assertContains(response, "Mute findings")
        # the bulk modal's kind select must post with the finding checkboxes
        assertContains(response, '<select name="kind" id="id_kind" form="finding-list-form">')

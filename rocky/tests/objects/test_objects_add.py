import json
import uuid
from datetime import UTC, datetime
from unittest.mock import Mock

from django import forms
from pytest_django.asserts import assertContains
from tools.forms.ooi_form import OOIForm, generate_select_ooi_field

from octopoes.models.ooi.dns.records import DNSTXTRecord
from rocky.views.ooi_add import OOIAddTypeSelectView, OOIAddView
from tests.conftest import setup_request


def test_add_ooi(rf, client_member, mock_organization_view_octopoes, mock_bytes_client):
    request = setup_request(rf.post("ooi_add", {"ooi_type": "Network", "name": "testnetwork"}), client_member.user)

    response = OOIAddView.as_view()(request, organization_code=client_member.organization.code, ooi_type="Network")

    assert response.status_code == 302
    assert response.url == "/en/test/now/objects/details/Network%7Ctestnetwork"

    mock_bytes_client().add_manual_proof.assert_called_once()
    call_args = mock_bytes_client().add_manual_proof.call_args[0]

    assert isinstance(call_args[0], uuid.UUID)

    actual = json.loads(call_args[1])
    expected_fragment = {
        "ooi": {
            "object_type": "Network",
            "scan_profile": None,
            "user_id": client_member.user.id,
            "primary_key": "Network|testnetwork",
            "name": "testnetwork",
        }
    }

    assert expected_fragment.items() <= actual[0].items()
    assert mock_organization_view_octopoes().save_declaration.call_count == 1


def test_add_bad_schema(rf, client_member):
    request = setup_request(
        rf.post("ooi_add", {"ooi_type": "Network", "testnamewrong": "testnetwork"}), client_member.user
    )

    response = OOIAddView.as_view()(request, organization_code=client_member.organization.code, ooi_type="Network")

    assert response.status_code == 200
    assertContains(response, "Error:")
    assertContains(response, "This field is required.")


def test_add_config_ooi_with_empty_dict(rf, client_member, mock_organization_view_octopoes, mock_bytes_client):
    """Regression test for #3933: Django's JSONField treats {} as an empty
    value and rejects it for required fields, but {} is a valid
    dict[str, JsonValue] for the Config model. A Config with an empty config
    dict must be creatable through Rocky."""
    mock_organization_view_octopoes().list_objects.return_value = Mock(items=[Mock(primary_key="Network|internet")])

    request = setup_request(
        rf.post("ooi_add", {"ooi_type": "Config", "ooi": "Network|internet", "bit_id": "test-bit", "config": "{}"}),
        client_member.user,
    )
    response = OOIAddView.as_view()(request, organization_code=client_member.organization.code, ooi_type="Config")

    assert response.status_code == 302
    assert response.url == "/en/test/now/objects/details/Config%7Cinternet%7Ctest-bit"
    mock_bytes_client().add_manual_proof.assert_called_once()


def test_add_netblock_redirects_to_subnet_flow(rf, client_member):
    """NetBlocks cannot be added through the generic form (required start IP
    relation); the add view redirects to the dedicated subnet flow, keeping
    the temporal context in the url."""
    request = setup_request(rf.get("ooi_add"), client_member.user)
    response = OOIAddView.as_view()(
        request, organization_code=client_member.organization.code, ooi_type="IPV4NetBlock", temporal_context=None
    )

    assert response.status_code == 302
    assert response.url == "/en/test/now/objects/add/subnet/"


def test_type_select_redirects_netblock_to_subnet_flow(rf, client_member):
    """Picking a NetBlock in the type select redirects to the subnet flow
    instead of the generic add form, preserving the temporal context."""
    request = setup_request(rf.get("ooi_add_type_select", {"add_ooi_type": "IPV6NetBlock"}), client_member.user)
    response = OOIAddTypeSelectView.as_view()(
        request, organization_code=client_member.organization.code, temporal_context=datetime(2024, 1, 1, tzinfo=UTC)
    )

    assert response.status_code == 302
    assert response.url == "/en/test/at-20240101T000000Z/objects/add/subnet/"


def test_add_ooi_keeps_integer_zero(client_member, mock_organization_view_octopoes):
    """A TTL of 0 is legal DNS ("do not cache"); the form must not drop it as
    a falsy value. Pins the widened clean() filter for #3933."""
    mock_organization_view_octopoes().list_objects.return_value = Mock(
        items=[Mock(primary_key="Hostname|internet|example.com")]
    )

    form = OOIForm(
        DNSTXTRecord,
        mock_organization_view_octopoes(),
        data={"hostname": "Hostname|internet|example.com", "value": "v=spf1 -all", "ttl": "0"},
        user_id=client_member.user.id,
    )
    form.is_valid()

    assert form.clean()["ttl"] == 0


def _mock_connector_with_oois(primary_keys: list[str]) -> Mock:
    connector = Mock()
    connector.list_objects.return_value = Mock(items=[Mock(primary_key=pk) for pk in primary_keys])
    return connector


def _required_single_select_field() -> Mock:
    field = Mock()
    field.is_required.return_value = True
    field.annotation = str  # not a list → single select
    return field


def test_select_ooi_field_preselects_when_single_required_option():
    """A required selector with exactly one available OOI is preselected."""
    connector = _mock_connector_with_oois(["Network|internet"])

    form_field = generate_select_ooi_field(connector, "network", _required_single_select_field(), Mock())

    assert form_field.initial == "Network|internet"


def test_select_ooi_field_no_preselect_when_multiple_options():
    """A required selector with more than one OOI is not preselected."""
    connector = _mock_connector_with_oois(["Network|internet", "Network|internal"])

    form_field = generate_select_ooi_field(connector, "network", _required_single_select_field(), Mock())

    assert form_field.initial is None


def test_select_ooi_field_accepts_value_outside_choices():
    """The select field is a CharField, not a ChoiceField, so it must accept
    OOI references beyond the (limit-50) choices list — the regression that
    broke finding-muting when ChoiceField was used."""
    connector = _mock_connector_with_oois(["Network|internet"])

    form_field = generate_select_ooi_field(connector, "network", _required_single_select_field(), Mock())

    assert isinstance(form_field, forms.CharField)
    assert not isinstance(form_field, forms.ChoiceField)
    assert form_field.clean("Network|not-in-choices") == "Network|not-in-choices"

import pytest
from django.db import transaction
from httpx import ConnectError, Request, Response, codes
from katalogus.client import KATalogusNotAllowedError, verify_response
from tools.models import Organization

from octopoes.models.exception import ObjectNotFoundException
from rocky.exceptions import OrganizationNotDeletedError

pytestmark = pytest.mark.django_db


def katalogus_error(status_code: int) -> KATalogusNotAllowedError:
    """The error the KAT-alogus client raises for a request that gets this status code."""
    try:
        verify_response(Response(status_code, request=Request("GET", "http://katalogus/v1/organisations/test")))
    except KATalogusNotAllowedError as error:
        return error

    raise AssertionError(f"verify_response did not raise KATalogusNotAllowedError for {status_code}")


@pytest.fixture
def services(mocker, mock_models_octopoes):
    """Octopoes and the KAT-alogus, both confirming with a 404 that the organization is gone."""
    katalogus = mocker.patch("katalogus.client.KATalogusClient").return_value
    katalogus.organization_deleted.return_value = True
    octopoes = mock_models_octopoes.return_value
    octopoes.health.side_effect = ObjectNotFoundException("Node not found")
    return katalogus, octopoes


def assert_delete_refused(organization: Organization, message: str) -> None:
    # A savepoint, so the test can still query the database after the refused delete
    with pytest.raises(OrganizationNotDeletedError, match=message), transaction.atomic():
        organization.delete()

    assert Organization.objects.filter(pk=organization.pk).exists()


def test_delete_when_both_services_confirm_the_organization_is_gone(organization, services):
    organization.delete()

    assert not Organization.objects.filter(pk=organization.pk).exists()


def test_delete_is_refused_while_the_octopoes_node_exists(organization, services):
    _, octopoes = services
    octopoes.health.side_effect = None

    assert_delete_refused(organization, f"Organization {organization.code} still exists in Octopoes")


@pytest.mark.parametrize(
    "error",
    [ObjectNotFoundException("Some other object"), ConnectError("timeout")],
    ids=["other 404", "connection error"],
)
def test_delete_is_refused_when_octopoes_cannot_confirm(organization, services, error):
    _, octopoes = services
    octopoes.health.side_effect = error

    assert_delete_refused(
        organization, f"Could not confirm that organization {organization.code} is deleted in Octopoes"
    )


def test_delete_is_refused_while_the_katalogus_organization_exists(organization, services):
    katalogus, _ = services
    katalogus.organization_deleted.return_value = False

    assert_delete_refused(organization, f"Organization {organization.code} still exists in the KAT-alogus")


def test_delete_is_refused_when_the_katalogus_cannot_confirm(organization, services):
    # A 403 does not prove that the organization is gone
    katalogus, _ = services
    katalogus.organization_deleted.side_effect = katalogus_error(codes.FORBIDDEN)

    assert_delete_refused(
        organization, f"Could not confirm that organization {organization.code} is deleted in the KAT-alogus"
    )

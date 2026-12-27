from unittest.mock import patch

import pytest
from account.models import AuthToken
from admin_auto_tests.test_model import ModelAdminTestCase
from crisis_room.models import Dashboard
from django.contrib.messages import get_messages
from django.urls import reverse
from httpx import HTTPError
from model_mommy import mommy, random_gen
from tools.models import Organization

from octopoes.models.exception import ObjectNotFoundException

mommy.generators.add("account.models.LowercaseEmailField", random_gen.gen_email)
mommy.generators.add("tools.fields.LowerCaseSlugField", random_gen.gen_slug)


class OrganizationAdminTestCase(ModelAdminTestCase):
    model = Organization

    def setUp(self):
        super().setUp()

        katalogus_patcher = patch("katalogus.client.KATalogusClient")
        katalogus_patcher.start()
        self.addCleanup(katalogus_patcher.stop)

        octopoes_patcher = patch("rocky.signals.OctopoesAPIConnector")
        octopoes_patcher.start()
        self.addCleanup(octopoes_patcher.stop)

        scheduler_patcher = patch("crisis_room.management.commands.dashboards.scheduler_client")
        scheduler_patcher.start()
        self.addCleanup(scheduler_patcher.stop)

        bytes_patcher = patch("rocky.bytes_client.BytesClient")
        bytes_patcher.start()
        self.addCleanup(bytes_patcher.stop)


class AuthTokenAdminTestCase(ModelAdminTestCase):
    model = AuthToken

    def create_form_instance_data(self, response, instance_data=None):
        ret = super().create_form_instance_data(response, instance_data)

        return ret

    def create(self, commit=True, model=None, follow_fk=True, generate_fk=True, field_values=None):
        model = model or self.model
        field_values = field_values or self.field_values or {}
        if commit:
            instance = mommy.make(model, **field_values)
        else:
            instance = mommy.prepare(model, **field_values, _save_related=True)
        return instance


@pytest.fixture
def organization_services(mocker, mock_models_octopoes):
    """The KAT-alogus and Octopoes, which confirm with a 404 that the organization is gone once it was deleted there."""
    katalogus = mocker.patch("katalogus.client.KATalogusClient").return_value
    katalogus.organization_deleted.return_value = True
    octopoes = mock_models_octopoes.return_value
    octopoes.health.side_effect = ObjectNotFoundException("Node not found")
    return katalogus, octopoes


@pytest.mark.django_db
def test_admin_deletes_organization_with_dashboard(admin_client, organization, organization_services):
    # Deleting an organization in the admin ended in a 500 when it had a dashboard (#5420)
    assert Dashboard.objects.filter(organization=organization).exists()

    response = admin_client.post(reverse("admin:tools_organization_delete", args=[organization.pk]), {"post": "yes"})

    assert response.status_code == 302
    assert not Organization.objects.filter(pk=organization.pk).exists()
    assert not Dashboard.objects.filter(organization_id=organization.pk).exists()


@pytest.mark.django_db
def test_admin_delete_deletes_organization_in_octopoes_and_katalogus(admin_client, organization, organization_services):
    # The admin deleted only the Rocky row and left the Octopoes node and KAT-alogus organization behind (#5663)
    katalogus, octopoes = organization_services

    admin_client.post(reverse("admin:tools_organization_delete", args=[organization.pk]), {"post": "yes"})

    octopoes.delete_node.assert_called_once()
    katalogus.delete_organization.assert_called_once_with(organization.code)
    assert not Organization.objects.filter(pk=organization.pk).exists()


@pytest.mark.django_db
def test_admin_delete_selected_deletes_organizations_in_octopoes_and_katalogus(
    admin_client, organization, organization_b, organization_services
):
    katalogus, octopoes = organization_services

    response = admin_client.post(
        reverse("admin:tools_organization_changelist"),
        {"action": "delete_selected", "_selected_action": [organization.pk, organization_b.pk], "post": "yes"},
    )

    assert response.status_code == 302
    assert octopoes.delete_node.call_count == 2
    assert {call.args[0] for call in katalogus.delete_organization.call_args_list} == {
        organization.code,
        organization_b.code,
    }
    assert not Organization.objects.filter(pk__in=[organization.pk, organization_b.pk]).exists()


@pytest.mark.django_db
def test_admin_delete_is_refused_while_octopoes_node_exists(admin_client, organization, organization_services):
    _, octopoes = organization_services
    octopoes.health.side_effect = None  # the node is still there after delete_node

    response = admin_client.post(reverse("admin:tools_organization_delete", args=[organization.pk]), {"post": "yes"})

    assert response.status_code == 302
    assert Organization.objects.filter(pk=organization.pk).exists()
    assert [str(message) for message in get_messages(response.wsgi_request)] == [
        f"Organization {organization.code} still exists in Octopoes"
    ]


@pytest.mark.django_db
def test_admin_delete_with_octopoes_down_deletes_nothing_and_says_why(
    admin_client, organization, organization_services, mock_models_octopoes
):
    katalogus, octopoes = organization_services
    octopoes.root_health.side_effect = HTTPError("Octopoes is down")

    response = admin_client.post(reverse("admin:tools_organization_delete", args=[organization.pk]), {"post": "yes"})

    assert response.status_code == 302
    assert Organization.objects.filter(pk=organization.pk).exists()
    octopoes.delete_node.assert_not_called()
    katalogus.delete_organization.assert_not_called()
    assert [str(message) for message in get_messages(response.wsgi_request)] == ["Octopoes is not available"]

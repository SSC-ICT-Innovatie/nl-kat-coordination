from unittest.mock import patch

import pytest
from account.models import AuthToken
from admin_auto_tests.test_model import ModelAdminTestCase
from crisis_room.models import Dashboard
from django.urls import reverse
from model_mommy import mommy, random_gen
from tools.models import Organization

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


@pytest.mark.django_db
def test_admin_deletes_organization_with_dashboard(
    admin_client, organization, mock_models_katalogus, mock_models_octopoes
):
    # Deleting an organization in the admin ended in a 500 when it had a dashboard (#5420)
    assert Dashboard.objects.filter(organization=organization).exists()

    response = admin_client.post(reverse("admin:tools_organization_delete", args=[organization.pk]), {"post": "yes"})

    assert response.status_code == 302
    assert not Organization.objects.filter(pk=organization.pk).exists()
    assert not Dashboard.objects.filter(organization_id=organization.pk).exists()

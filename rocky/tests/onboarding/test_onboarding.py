import pytest
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from httpx import HTTPError
from onboarding.forms import OnboardingCreateObjectURLForm
from onboarding.view_helpers import DNS_REPORT_LEAST_CLEARANCE_LEVEL
from onboarding.views import (
    OnboardingAcknowledgeClearanceLevelView,
    OnboardingChooseReportTypeView,
    OnboardingClearanceLevelIntroductionView,
    OnboardingCreateReportRecipe,
    OnboardingIntroductionRegistrationView,
    OnboardingOrganizationSelectView,
    OnboardingOrganizationSetupView,
    OnboardingOrganizationUpdateView,
    OnboardingReportView,
    OnboardingSetClearanceLevelView,
    OnboardingSetupScanOOIAddView,
    OnboardingSetupScanSelectPluginsView,
)
from pytest_django.asserts import assertContains, assertNotContains

from octopoes.models import Reference
from octopoes.models.exception import ObjectNotFoundException
from octopoes.models.ooi.network import Network
from octopoes.models.ooi.web import URL
from tests.conftest import setup_request


def test_onboarding_redirect(rf, superuser):
    """
    Make a request through the Django middleware to see if we get redirected to
    the onboarding flow when logging in as superuser.
    """
    c = Client()
    login = c.force_login(superuser)
    print(login)
    response = c.get("/")
    print(response)
    assert response.status_code == 302
    assert response.headers["Location"] == reverse("step_1_introduction_registration")


def test_step_1_onboarding_introduction(superuser_member, rf):
    response = OnboardingIntroductionRegistrationView.as_view()(
        setup_request(rf.get("step_1_introduction_registration"), superuser_member.user),
        organization_code=superuser_member.organization.code,
    )

    assert response.status_code == 200
    assertContains(response, "Welcome to OpenKAT")
    assertContains(response, "Let's get started")


@pytest.mark.parametrize("member", ["admin_member", "redteam_member", "client_member"])
def test_step_1_onboarding_introduction_forbidden(request, member, rf):
    member = request.getfixturevalue(member)

    with pytest.raises(PermissionDenied):
        OnboardingIntroductionRegistrationView.as_view()(
            setup_request(rf.get("step_1_introduction_registration"), member.user),
            organization_code=member.organization.code,
        )


def test_step_2a_onboarding_create_organization(rf, superuser_member, mock_models_katalogus):
    request = setup_request(
        rf.post("step_2a_organization_setup", {"name": "Test Organization", "code": "test"}), superuser_member.user
    )
    mock_models_katalogus().organization_exists.return_value = False

    response = OnboardingOrganizationSetupView.as_view()(request)
    assert response.status_code == 200
    assertContains(response, "Test Organization")


@pytest.mark.parametrize("member", ["admin_member", "redteam_member", "client_member"])
def test_step_2a_onboarding_create_organization_forbidden(request, rf, member, mock_models_katalogus):
    member = request.getfixturevalue(member)

    request = setup_request(
        rf.post("step_2a_organization_setup", {"name": "Test Organization", "code": "test"}), member.user
    )
    mock_models_katalogus().organization_exists.return_value = False

    with pytest.raises(PermissionDenied):
        OnboardingOrganizationSetupView.as_view()(request)


def test_step_2a_onboarding_create_organization_already_exist_katalogus(
    rf, superuser, mock_katalogus_client, mock_models_octopoes, mocker
):
    mocker.patch("katalogus.client.KATalogusClient")
    mocker.patch("rocky.signals.OctopoesAPIConnector")
    mocker.patch("crisis_room.management.commands.dashboards.scheduler_client")
    mocker.patch("crisis_room.management.commands.dashboards.get_bytes_client")
    request = setup_request(
        rf.post("step_2a_organization_setup", {"name": "Test Organization", "code": "test"}), superuser
    )

    mock_katalogus_client().organization_exists.return_value = True
    mock_katalogus_client().create_organization.side_effect = HTTPError("")

    response = OnboardingOrganizationSetupView.as_view()(request)
    assert response.status_code == 302
    assert response.headers["Location"] == reverse("step_3_indemnification_setup", kwargs={"organization_code": "test"})


def test_step_2a_organization_setup_redirects_to_select_when_multiple_orgs(rf, superuser_member, organization_b):
    """A superuser who is already a member of multiple organizations is redirected
    to the organization selection page instead of the create form."""
    from tools.models import OrganizationMember

    OrganizationMember.objects.create(
        user=superuser_member.user,
        organization=organization_b,
        status=OrganizationMember.STATUSES.ACTIVE,
        trusted_clearance_level=4,
        acknowledged_clearance_level=4,
    )

    request = setup_request(rf.get("step_2a_organization_setup"), superuser_member.user)
    response = OnboardingOrganizationSetupView.as_view()(request)
    assert response.status_code == 302
    assert response.headers["Location"] == reverse("step_2a_organization_select")


def test_step_2a_organization_setup_redirects_to_2b_when_single_org(rf, superuser_member):
    """A superuser who is a member of exactly one organization is redirected
    directly to step 2b for that organization (no unnecessary selection page)."""
    request = setup_request(rf.get("step_2a_organization_setup"), superuser_member.user)
    response = OnboardingOrganizationSetupView.as_view()(request)
    assert response.status_code == 302
    assert response.headers["Location"] == reverse(
        "step_2b_organization_update", kwargs={"organization_code": superuser_member.organization.code}
    )


def test_step_2a_organization_select_shows_list(rf, superuser_member, organization_b):
    """The selection page lists all organizations the user is a member of."""
    from tools.models import OrganizationMember

    OrganizationMember.objects.create(
        user=superuser_member.user,
        organization=organization_b,
        status=OrganizationMember.STATUSES.ACTIVE,
        trusted_clearance_level=4,
        acknowledged_clearance_level=4,
    )

    request = setup_request(rf.get("step_2a_organization_select"), superuser_member.user)
    response = OnboardingOrganizationSelectView.as_view()(request)
    assert response.status_code == 200
    assertContains(response, superuser_member.organization.name)
    assertContains(response, organization_b.name)
    assertContains(response, "Or create a new organization")


def test_step_2a_organization_select_redirects_to_2b(rf, superuser_member, organization_b):
    """Submitting the selection form redirects to step 2b for the chosen organization."""
    from tools.models import OrganizationMember

    OrganizationMember.objects.create(
        user=superuser_member.user,
        organization=organization_b,
        status=OrganizationMember.STATUSES.ACTIVE,
        trusted_clearance_level=4,
        acknowledged_clearance_level=4,
    )

    request = setup_request(
        rf.post("step_2a_organization_select", {"organization": organization_b.pk}), superuser_member.user
    )
    response = OnboardingOrganizationSelectView.as_view()(request)
    assert response.status_code == 302
    assert response.headers["Location"] == reverse(
        "step_2b_organization_update", kwargs={"organization_code": organization_b.code}
    )


def test_step_2a_organization_select_forbidden_for_non_superuser(rf, redteam_member):
    """The selection page requires tools.add_organizationmember permission,
    which regular redteam members do not have."""
    with pytest.raises(PermissionDenied):
        OnboardingOrganizationSelectView.as_view()(
            setup_request(rf.get("step_2a_organization_select"), redteam_member.user)
        )


def test_step_2a_organization_select_excludes_non_member_orgs(rf, superuser_member, organization_b):
    """The selection list only offers organizations the user actually has an
    (unblocked) membership in — not every organization in the database."""
    request = setup_request(rf.get("step_2a_organization_select"), superuser_member.user)
    response = OnboardingOrganizationSelectView.as_view()(request)
    assert response.status_code == 200
    assertContains(response, superuser_member.organization.name)
    assertNotContains(response, organization_b.name)


def test_step_2a_organization_select_excludes_blocked_orgs(rf, superuser_member, organization_b):
    """A blocked membership must not appear in the selection list."""
    from tools.models import OrganizationMember

    OrganizationMember.objects.create(
        user=superuser_member.user,
        organization=organization_b,
        status=OrganizationMember.STATUSES.ACTIVE,
        trusted_clearance_level=4,
        acknowledged_clearance_level=4,
        blocked=True,
    )
    request = setup_request(rf.get("step_2a_organization_select"), superuser_member.user)
    response = OnboardingOrganizationSelectView.as_view()(request)
    assertContains(response, superuser_member.organization.name)
    assertNotContains(response, organization_b.name)


def test_onboarding_middleware_superuser_with_orgs_redirects_to_select(
    rf, superuser_member, organization_b, mock_models_katalogus
):
    """The onboarding middleware sends a superuser who is already a member of an
    organization to the setup page (which branches to select or step 2b),
    not the registration introduction."""
    from tools.models import OrganizationMember

    OrganizationMember.objects.create(
        user=superuser_member.user,
        organization=organization_b,
        status=OrganizationMember.STATUSES.ACTIVE,
        trusted_clearance_level=4,
        acknowledged_clearance_level=4,
    )

    c = Client()
    c.force_login(superuser_member.user)
    session = c.session
    session[DEVICE_ID_SESSION_KEY] = superuser_member.user.staticdevice_set.get().persistent_id
    session.save()
    response = c.get("/crisis-room/")
    assert response.status_code == 302
    assert response.headers["Location"] == reverse("step_2a_organization_setup")


def test_step_2b_onboarding_organization_update(rf, superuser_member, admin_member, redteam_member, client_member):
    response_superuser = OnboardingOrganizationUpdateView.as_view()(
        setup_request(rf.get("step_2b_organization_setup"), superuser_member.user),
        organization_code=superuser_member.organization.code,
    )
    response_admin = OnboardingOrganizationUpdateView.as_view()(
        setup_request(rf.get("step_2b_organization_setup"), admin_member.user),
        organization_code=admin_member.organization.code,
    )

    # Only superusers and admins can update/edt/change organizations
    assert response_superuser.status_code == 200
    assert response_admin.status_code == 200

    with pytest.raises(PermissionDenied):
        OnboardingOrganizationUpdateView.as_view()(
            setup_request(rf.get("step_2b_organization_setup"), redteam_member.user),
            organization_code=redteam_member.organization.code,
        )

    with pytest.raises(PermissionDenied):
        OnboardingOrganizationUpdateView.as_view()(
            setup_request(rf.get("step_2b_organization_setup"), client_member.user),
            organization_code=client_member.organization.code,
        )


def test_step_4_onboarding_acknowledge_clearance_level(rf, redteam_member):
    response = OnboardingAcknowledgeClearanceLevelView.as_view()(
        setup_request(rf.get("step_4_trusted_acknowledge_clearance_level"), redteam_member.user),
        organization_code=redteam_member.organization.code,
    )

    assert response.status_code == 200
    assertContains(response, "Onboarding")
    assertContains(response, "User clearance level")
    assertContains(response, "Trusted clearance level")
    assertContains(response, "Accepted clearance level")
    assertContains(response, "What is my clearance level?")
    assertContains(response, "Continue")
    assertContains(response, "Skip onboarding")
    assertContains(
        response,
        "Your administrator has <strong>trusted</strong> you with a clearance level of <strong>L"
        + str(redteam_member.trusted_clearance_level)
        + "</strong>.",
    )
    (
        "You have also <strong>acknowledged</strong> to use this clearance level of <strong>L"
        + str(redteam_member.acknowledged_clearance_level)
        + "</strong>."
    )

    redteam_member.trusted_clearance_level = 2
    redteam_member.acknowledged_clearance_level = -1
    redteam_member.save()

    response_accept = OnboardingAcknowledgeClearanceLevelView.as_view()(
        setup_request(rf.get("step_4_trusted_acknowledge_clearance_level"), redteam_member.user),
        organization_code=redteam_member.organization.code,
    )

    assertContains(
        response_accept,
        "Your administrator has trusted you with a clearance level of <strong>L"
        + str(redteam_member.trusted_clearance_level)
        + "</strong>.",
    )
    assertContains(response_accept, "You must first accept this clearance level to continue.")


@pytest.mark.parametrize("clearance_level", [-1, 0])
def test_step_4_onboarding_acknowledge_clearance_level_no_clearance(rf, redteam_member, clearance_level):
    response = OnboardingAcknowledgeClearanceLevelView.as_view()(
        setup_request(rf.get("step_4_trusted_acknowledge_clearance_level"), redteam_member.user),
        organization_code=redteam_member.organization.code,
    )

    assert response.status_code == 200
    redteam_member.trusted_clearance_level = clearance_level
    redteam_member.acknowledged_clearance_level = clearance_level
    redteam_member.save()

    response = OnboardingAcknowledgeClearanceLevelView.as_view()(
        setup_request(rf.get("step_4_trusted_acknowledge_clearance_level"), redteam_member.user),
        organization_code=redteam_member.organization.code,
    )
    assertContains(response, "Unfortunately you cannot continue the onboarding.")
    assertContains(
        response,
        "Your administrator has trusted you with a clearance level of <strong>L" + str(clearance_level) + "</strong>.",
    )
    assertContains(
        response,
        "You need at least a clearance level of <strong>L"
        + str(DNS_REPORT_LEAST_CLEARANCE_LEVEL)
        + "</strong> to start a scan.",
    )
    assertContains(response, "Contact your administrator to receive a higher clearance.")

    assertContains(response, "Skip onboarding")


@pytest.mark.parametrize("member", ["superuser_member", "admin_member", "redteam_member", "client_member"])
def test_step_5_onboarding_setup_scan_detail(request, member, rf):
    member = request.getfixturevalue(member)

    response = OnboardingSetupScanOOIAddView.as_view()(
        setup_request(rf.get("step_setup_scan_ooi_add", {"report_type": "dns-report"}), member.user),
        ooi_type="URL",
        organization_code=member.organization.code,
    )

    assert response.status_code == 200

    assertContains(response, "Onboarding")
    assertNotContains(response, "4: Plugins")
    assertNotContains(response, "5: Generating report")
    assertContains(response, "Add an object")
    assertContains(response, "Related objects")
    assertContains(response, "Skip onboarding")


@pytest.mark.parametrize("member", ["superuser_member", "admin_member", "redteam_member", "client_member"])
@pytest.mark.parametrize("already_exists", [False, True])
def test_step_5_onboarding_setup_scan_detail_create_ooi(
    request, member, rf, mock_organization_view_octopoes, url, mock_bytes_client, already_exists
):
    member = request.getfixturevalue(member)
    expected_ooi = URL(network=Network(name="internet").reference, raw=url.raw)
    connector = mock_organization_view_octopoes()
    if already_exists:
        connector.get.return_value = expected_ooi
    else:
        connector.get.side_effect = ObjectNotFoundException("not found")

    response = OnboardingSetupScanOOIAddView.as_view()(
        setup_request(rf.post("step_setup_scan_ooi_add", {"url": url.raw}), member.user),
        ooi_type="URL",
        organization_code=member.organization.code,
    )

    assert response.status_code == 302
    assert response.url == reverse(
        "step_6_set_clearance_level",
        kwargs={"organization_code": member.organization.code, "ooi": expected_ooi.primary_key},
    )
    if already_exists:
        connector.save_declaration.assert_not_called()
    else:
        connector.save_declaration.assert_called_once()


def test_step_5_onboarding_form_rejects_ip_address():
    """#4043: the onboarding DNS report requires a hostname; an IP-address URL
    must be rejected at the form instead of crashing later in get_ooi_pks."""
    form = OnboardingCreateObjectURLForm(data={"url": "http://127.0.0.1"})
    assert not form.is_valid()
    assert "IP address" in str(form.errors["url"])

    # localhost never reaches DNS, so it must be rejected too — including a
    # bare "localhost", which URLField expands to https://localhost
    for localhost_url in ("localhost", "https://localhost:8443", "https://foo.localhost"):
        form = OnboardingCreateObjectURLForm(data={"url": localhost_url})
        assert not form.is_valid(), localhost_url
        assert "localhost" in str(form.errors["url"])

    form = OnboardingCreateObjectURLForm(data={"url": "http://example.com"})
    assert form.is_valid()


def test_step_6_onboarding_set_clearance_level(
    rf, superuser_member, admin_member, redteam_member, client_member, mock_organization_view_octopoes, url
):
    mock_organization_view_octopoes().get.return_value = url
    response_superuser = OnboardingSetClearanceLevelView.as_view()(
        setup_request(rf.get("step_6_set_clearance_level"), superuser_member.user),
        organization_code=superuser_member.organization.code,
        ooi=url.primary_key,
    )
    response_redteam = OnboardingSetClearanceLevelView.as_view()(
        setup_request(rf.get("step_6_set_clearance_level"), redteam_member.user),
        organization_code=redteam_member.organization.code,
        ooi=url.primary_key,
    )

    assert response_redteam.status_code == 200
    assert response_superuser.status_code == 200

    assertContains(response_redteam, "Onboarding")
    assertContains(response_redteam, "Set object clearance level")
    assertContains(response_redteam, "Skip onboarding")
    assertContains(response_redteam, "Set clearance level")

    with pytest.raises(PermissionDenied):
        OnboardingSetClearanceLevelView.as_view()(
            setup_request(rf.get("step_6_set_clearance_level"), admin_member.user),
            organization_code=admin_member.organization.code,
            ooi=url.primary_key,
        )
    with pytest.raises(PermissionDenied):
        OnboardingSetClearanceLevelView.as_view()(
            setup_request(rf.get("step_6_set_clearance_level"), client_member.user),
            organization_code=client_member.organization.code,
            ooi=url.primary_key,
        )


def test_step_7_onboarding_clearance_level_introduction(rf, redteam_member, mock_organization_view_octopoes, url):
    mock_organization_view_octopoes().get.return_value = url
    response = OnboardingClearanceLevelIntroductionView.as_view()(
        setup_request(rf.get("step_clearance_level_introduction"), redteam_member.user),
        organization_code=redteam_member.organization.code,
        ooi=url.primary_key,
    )

    assert response.status_code == 200
    assertContains(response, "Onboarding")
    assertContains(response, "Plugin introduction")
    assertContains(response, "Fierce")
    assertContains(response, "DNS-Zone")
    assertContains(response, "Skip onboarding")
    assertContains(response, "Continue")

    assertNotContains(response, '<div class="action-buttons">', html=True)


@pytest.mark.parametrize("member", ["superuser_member", "redteam_member"])
def test_step_8_onboarding_select_plugins(request, member, rf, mocker, mock_organization_view_octopoes, url):
    mock_organization_view_octopoes().get.return_value = url
    mocker.patch("account.mixins.OrganizationView.katalogus_client")
    member = request.getfixturevalue(member)
    request = setup_request(rf.get("step_setup_scan_select_plugins"), member.user)

    response = OnboardingSetupScanSelectPluginsView.as_view()(
        request, organization_code=member.organization.code, ooi=url.primary_key
    )

    assert response.status_code == 200

    assertContains(response, "Enabling plugins and start scanning")
    assertContains(response, "Boefjes")
    assertContains(response, "Normalizers")
    assertContains(response, "Bits")
    assertContains(response, "Skip onboarding")
    assertContains(response, "Enable and continue")


@pytest.mark.parametrize("member", ["admin_member", "client_member"])
def test_step_8_onboarding_select_plugins_perms(request, member, rf, url):
    member = request.getfixturevalue(member)

    request = setup_request(rf.get("step_setup_scan_select_plugins"), member.user)

    with pytest.raises(PermissionDenied):
        OnboardingSetupScanSelectPluginsView.as_view()(
            request, organization_code=member.organization.code, ooi=url.primary_key
        )


@pytest.mark.parametrize("member", ["superuser_member", "admin_member", "redteam_member", "client_member"])
def test_step_9_onboarding_choose_report_type(request, member, rf, url, mock_organization_view_octopoes):
    member = request.getfixturevalue(member)
    mock_organization_view_octopoes().get.return_value = url
    response = OnboardingChooseReportTypeView.as_view()(
        setup_request(rf.get("step_choose_report_type"), member.user),
        organization_code=member.organization.code,
        ooi=url.primary_key,
    )

    assert response.status_code == 200
    assertContains(response, "Onboarding")
    assertContains(response, "Skip onboarding")
    assertContains(response, "Generate DNS Report")


@pytest.mark.parametrize("member", ["superuser_member", "admin_member", "redteam_member", "client_member"])
def test_step_9a_onboarding_ooi_detail_scan(
    request, mocker, member, mock_bytes_client, rf, mock_organization_view_octopoes, url
):
    member = request.getfixturevalue(member)

    mocker.patch("account.mixins.OrganizationView.katalogus_client")
    mocker.patch("crisis_room.management.commands.dashboards.scheduler_client")
    mock_organization_view_octopoes().get.return_value = url
    mock_bytes_client().upload_raw.return_value = "raw_id"

    response = OnboardingCreateReportRecipe.as_view()(
        setup_request(rf.get("step_9a_setup_scan_ooi_detail"), member.user),
        organization_code=member.organization.code,
        ooi=url.primary_key,
    )

    assert response.status_code == 200

    assertContains(response, "Onboarding")
    assertContains(response, "Generate a report")
    assertContains(response, "Skip onboarding")
    assertContains(response, "Generate DNS Report")


@pytest.mark.parametrize("member", ["superuser_member", "admin_member", "redteam_member", "client_member"])
def test_step_9a_onboarding_ooi_detail_scan_create_report_schedule(
    request, mocker, member, mock_scheduler, mock_bytes_client, rf, mock_organization_view_octopoes, url
):
    member = request.getfixturevalue(member)

    mocker.patch("account.mixins.OrganizationView.katalogus_client")
    mocker.patch("crisis_room.management.commands.dashboards.scheduler_client")
    mock_organization_view_octopoes().get.return_value = url
    mock_bytes_client().upload_raw.return_value = "raw_id"

    request_url = (
        reverse(
            "step_9a_setup_scan_ooi_detail",
            kwargs={"organization_code": member.organization.code, "ooi": url.primary_key},
        )
        + "?report_type=dns-report"
    )

    response = OnboardingCreateReportRecipe.as_view()(
        setup_request(rf.post(request_url), member.user),
        organization_code=member.organization.code,
        ooi=url.primary_key,
    )

    assert response.status_code == 302
    assert "recipe_id" in response.url


@pytest.mark.parametrize(
    "raw_url,web_url_ref",
    [
        ("http://127.0.0.1", "IPAddressHTTPURL|http|testnetwork|127.0.0.1|80|/"),
        ("http://localhost", "HostnameHTTPURL|http|testnetwork|localhost|80|/"),
    ],
)
def test_step_9a_onboarding_ip_address_url_no_crash(
    rf, mocker, redteam_member, mock_bytes_client, mock_organization_view_octopoes, network, raw_url, web_url_ref
):
    """#4043: a URL whose web_url netloc is an IP address (IPAddressHTTPURL)
    must not crash get_ooi_pks with a KeyError, and a localhost URL never
    reaches DNS. The report creation is aborted with a user-friendly error
    instead of a 500 or a useless report."""
    ip_url = URL(network=network.reference, raw=raw_url, web_url=Reference(web_url_ref))

    mocker.patch("account.mixins.OrganizationView.katalogus_client")
    mocker.patch("crisis_room.management.commands.dashboards.scheduler_client")
    mock_organization_view_octopoes().get.return_value = ip_url
    mock_bytes_client().upload_raw.return_value = "raw_id"

    request_url = (
        reverse(
            "step_9a_setup_scan_ooi_detail",
            kwargs={"organization_code": redteam_member.organization.code, "ooi": ip_url.primary_key},
        )
        + "?report_type=dns-report"
    )

    response = OnboardingCreateReportRecipe.as_view()(
        setup_request(rf.post(request_url), redteam_member.user),
        organization_code=redteam_member.organization.code,
        ooi=ip_url.primary_key,
    )

    assert response.status_code == 200  # re-renders the page, no 500 crash


@pytest.mark.parametrize("member", ["superuser_member", "admin_member", "redteam_member", "client_member"])
def test_step_10_onboarding_scanning_boefjes(
    request, member, rf, mock_organization_view_octopoes, url, mocker, mock_bytes_client
):
    member = request.getfixturevalue(member)

    mocker.patch("account.mixins.OrganizationView.katalogus_client")
    mock_organization_view_octopoes().get.return_value = url
    mock_bytes_client().upload_raw.return_value = "raw_id"

    request_url = (
        reverse("step_10_report", kwargs={"organization_code": member.organization.code, "ooi": url.primary_key})
        + f"?report_type=dns-report&ooi={url.primary_key}"
    )

    response = OnboardingReportView.as_view()(
        setup_request(rf.post(request_url), member.user),
        organization_code=member.organization.code,
        ooi=url.primary_key,
    )

    assert response.status_code == 302

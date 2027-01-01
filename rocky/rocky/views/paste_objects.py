from uuid import uuid4

from account.mixins import OrganizationPermissionRequiredMixin, OrganizationView
from django import forms
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse
from django.urls.base import reverse_lazy
from django.utils.translation import gettext as _
from django.views.generic.edit import FormView
from httpx import HTTPError
from tools.forms.paste_objects import CLEARANCE_LEVEL_CHOICES, CLEARANCE_LEVEL_EMPTY_LABEL, PasteObjectsForm
from tools.ooi_blob import ParsedEntry, parse_ooi_blob, subnet_notices

from octopoes.api.models import Declaration
from octopoes.connector import ConnectorException
from octopoes.models import Reference
from octopoes.models.exception import ObjectNotFoundException
from octopoes.models.ooi.network import Network
from rocky.exceptions import (
    AcknowledgedClearanceLevelTooLowException,
    CannotChangeHistoricClearanceLevels,
    IndemnificationNotPresentException,
    TrustedClearanceLevelTooLowException,
)
from rocky.views.mixins import ObservedAtMixin

PASTE_OBJECTS_MIME_TYPE = "manual/txt"


def unique_entries(parsed: list[ParsedEntry]) -> list[ParsedEntry]:
    """The parsed entries without duplicates, in paste order.

    The same value may appear more than once in a paste, but objects are
    identified by their natural key, so each object is added once.
    """
    unique: dict[Reference, ParsedEntry] = {}
    for entry in parsed:
        unique.setdefault(entry.ooi.reference, entry)
    return list(unique.values())


class PasteObjects(OrganizationPermissionRequiredMixin, ObservedAtMixin, OrganizationView, FormView):
    """Add objects by pasting a blob of IPv4/IPv6 addresses, subnets, hostnames and URLs.

    Works in two steps, like the dedicated subnet form: step 1 takes the
    pasted blob, step 2 shows the detected object types for review. The
    type of each value is detected automatically (see
    :mod:`tools.ooi_blob`), so users do not have to pick an object type
    upfront like the single-object flow requires.
    """

    template_name = "paste_objects.html"
    form_class = PasteObjectsForm
    permission_required = "tools.can_scan_organization"

    def get_form(self, form_class=None) -> PasteObjectsForm:
        form = super().get_form(form_class)

        networks = self.octopoes_api_connector.list_objects({Network}, self.observed_at).items
        form.fields["network"].choices = sorted({("internet", "internet")} | {(n.name, n.name) for n in networks})

        # Like SubnetAddView: only members who may set clearance levels get levels,
        # and only up to their own maximum ("" = unchanged is always offered).
        max_level = self.organization_member.max_clearance_level if self.can_set_clearance_level else -1
        form.fields["clearance_level"].choices = [("", CLEARANCE_LEVEL_EMPTY_LABEL)] + CLEARANCE_LEVEL_CHOICES[
            : max_level + 1
        ]

        return form

    @property
    def can_set_clearance_level(self) -> bool:
        return self.may_update_clearance_level and self.organization_member.has_perm("tools.can_set_clearance_level")

    def get_success_url(self):
        return reverse_lazy(
            "ooi_list", kwargs={"organization_code": self.organization.code, "temporal_context": self.temporal_context}
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["step"] = kwargs.get("step", 1)
        context["parsed"] = kwargs.get("parsed")
        context["errors"] = kwargs.get("errors", {})
        context["breadcrumbs"] = [
            {
                "url": reverse(
                    "ooi_list",
                    kwargs={"organization_code": self.organization.code, "temporal_context": self.temporal_context},
                ),
                "text": _("Objects"),
            },
            {
                "url": reverse(
                    "paste_objects",
                    kwargs={"organization_code": self.organization.code, "temporal_context": self.temporal_context},
                ),
                "text": _("Paste objects"),
            },
        ]
        return context

    def form_valid(self, form):
        if self.request.POST.get("step") == "2":
            if not self.process_blob(form):
                return redirect(
                    "paste_objects", organization_code=self.organization.code, temporal_context=self.temporal_context
                )
            return super().form_valid(form)
        return self.render_review(form)

    def form_invalid(self, form):
        # Only the clearance level is validated at the review step. Show the
        # review again with its error: the step 1 page does not render that
        # field, so falling back to it hid the error.
        if self.request.POST.get("step") == "2" and not {"objects", "network"} & form.errors.keys():
            return self.render_review(form)
        return super().form_invalid(form)

    def render_review(self, form):
        """Show the detected object types per line and the clearance level select."""
        parsed, errors = parse_ooi_blob(form.cleaned_data["objects"], form.cleaned_data["network"])

        if not parsed:
            line_numbers = ", ".join(map(str, sorted(errors)))
            form.add_error("objects", _("Object(s) could not be created for line number(s): ") + line_numbers)
            return self.render_to_response(self.get_context_data(form=form, step=1))

        # Count and list what will actually be added, as the success message does.
        parsed = unique_entries(parsed)

        for field_name in ("objects", "network"):
            form.fields[field_name].widget = forms.HiddenInput()

        return self.render_to_response(
            self.get_context_data(form=form, step=2, parsed=parsed, errors=errors, notices=subnet_notices(parsed))
        )

    def add_error_notification(self, error_message):
        messages.add_message(self.request, messages.ERROR, error_message)
        return False

    def add_success_notification(self, success_message):
        messages.add_message(self.request, messages.SUCCESS, success_message)
        return True

    def process_blob(self, form) -> bool:
        network_name = form.cleaned_data["network"]
        parsed, errors = parse_ooi_blob(form.cleaned_data["objects"], network_name)

        if not parsed:
            line_numbers = ", ".join(map(str, sorted(errors)))
            self.add_error_notification(_("Object(s) could not be created for line number(s): ") + line_numbers)
            return False

        entries = unique_entries(parsed)
        network = Network(name=network_name)
        raw_input = form.cleaned_data["objects"].encode("utf-8")
        task_id = uuid4()

        try:
            self.octopoes_api_connector.get(network.reference, self.observed_at)
            network_declarations: list[Declaration] = []  # already known; do not redeclare
        except ObjectNotFoundException:
            network_declarations = [Declaration(ooi=network, valid_time=self.observed_at, task_id=task_id)]
        except (HTTPError, ConnectorException):
            return self.add_error_notification(_("Failed to save data from the pasted objects"))

        declarations = list(network_declarations)
        # Each entry's dependencies (e.g. a netblock's start IP) are
        # declared just before the entry itself.
        for entry in entries:
            for dependency in entry.dependencies:
                declarations.append(Declaration(ooi=dependency, valid_time=self.observed_at, task_id=task_id))
            declarations.append(Declaration(ooi=entry.ooi, valid_time=self.observed_at, task_id=task_id))

        try:
            self.octopoes_api_connector.save_many_declarations(declarations, sync=True)
        except (HTTPError, ConnectorException):
            return self.add_error_notification(_("Failed to save data from the pasted objects"))

        try:
            # The raw paste is stored as evidence so it stays auditable,
            # mirroring the CSV upload flow. Only after the save, so a
            # failed save does not leave evidence for objects that were
            # never added.
            self.bytes_client.add_manual_proof(task_id, raw_input, manual_mime_types={PASTE_OBJECTS_MIME_TYPE})
        except (HTTPError, ConnectorException):
            # The objects do exist now. Say so, instead of reporting that
            # nothing was saved; submitting the same paste again is safe.
            return self.add_error_notification(
                _(
                    "The objects were added, but the pasted text could not be stored as evidence, "
                    "so no clearance level was declared. Submitting the same objects again is safe."
                )
            )

        # Only after the objects exist: a declared profile for an object
        # that failed to save would linger as an orphan.
        self.declare_clearances(form, entries)

        counts: dict[str, int] = {}
        for entry in entries:
            counts[entry.ooi.object_type] = counts.get(entry.ooi.object_type, 0) + 1
        summary = ", ".join(f"{count} × {object_type}" for object_type, count in sorted(counts.items()))

        return self.add_success_notification(_("Object(s) successfully added: ") + summary)

    def declare_clearances(self, form, parsed) -> None:
        """Declare a clearance level for all parsed objects at once (best effort).

        A declared profile can override or lower an existing level, hence
        "declare" rather than "raise" (cf. underdarknl's review note).
        """
        level = form.cleaned_data["clearance_level"]
        if level == "" or not self.can_set_clearance_level:
            return
        try:
            self.raise_clearance_levels([entry.ooi.reference for entry in parsed], int(level))
        except CannotChangeHistoricClearanceLevels:
            self.add_error_notification(
                _("Could not raise clearance levels to L%s on historic timelines") % level.value
            )
        # The next three cannot occur through this view today: without an
        # indemnification can_set_clearance_level is False, and the level
        # choices are capped at the member's max_clearance_level. They stay
        # as defence in depth, in case either of those checks changes.
        except IndemnificationNotPresentException:
            self.add_error_notification(
                _("Could not declare clearance level L%(level)s: indemnification not present at %(org)s.")
                % {"level": level, "org": self.organization.name}
            )
        except TrustedClearanceLevelTooLowException:
            self.add_error_notification(
                _(
                    "Could not declare clearance level L%(level)s: you were trusted a clearance level of "
                    "L%(max)s. Contact your administrator to receive a higher clearance."
                )
                % {"level": level, "max": self.organization_member.max_clearance_level}
            )
        except AcknowledgedClearanceLevelTooLowException:
            self.add_error_notification(
                _(
                    "Could not declare clearance level L%(level)s: you acknowledged a clearance level of "
                    "L%(acknowledged)s. Please accept the clearance level first on your profile page to proceed."
                )
                % {"level": level, "acknowledged": self.organization_member.acknowledged_clearance_level}
            )
        except (HTTPError, ConnectorException):
            self.add_error_notification(_("Could not set the requested clearance level."))

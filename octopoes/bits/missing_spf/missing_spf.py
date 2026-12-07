from collections.abc import Iterator
from typing import Any

import tldextract

from octopoes.models import OOI
from octopoes.models.ooi.dns.records import NXDOMAIN, DNSTXTRecord
from octopoes.models.ooi.dns.zone import Hostname
from octopoes.models.ooi.email_security import DNSSPFRecord
from octopoes.models.ooi.findings import Finding, KATFindingType


def run(
    input_ooi: Hostname, additional_oois: list[DNSTXTRecord | DNSSPFRecord | NXDOMAIN], config: dict[str, Any]
) -> Iterator[OOI]:
    # SPF presence is independent of whether the SPF discovery Bit can parse it.
    has_spf_record = any(
        isinstance(ooi, DNSSPFRecord)
        or (
            isinstance(ooi, DNSTXTRecord) and (ooi.value.lower().startswith("v=spf1 ") or ooi.value.lower() == "v=spf1")
        )
        for ooi in additional_oois
    )
    nxdomains = (ooi for ooi in additional_oois if isinstance(ooi, NXDOMAIN))

    if any(nxdomains):
        return
    # only report finding when there is no SPF record
    if (
        not tldextract.extract(input_ooi.name).subdomain
        and tldextract.extract(input_ooi.name).domain
        and not has_spf_record
    ):
        ft = KATFindingType(id="KAT-NO-SPF")
        yield ft
        yield Finding(
            ooi=input_ooi.reference, finding_type=ft.reference, description="This hostname does not have an SPF record"
        )

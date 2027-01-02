from bits.definitions import BitDefinition, BitParameterDefinition
from octopoes.models.ooi.dns.records import NXDOMAIN, DNSTXTRecord
from octopoes.models.ooi.dns.zone import Hostname
from octopoes.models.ooi.email_security import DNSSPFRecord

BIT = BitDefinition(
    id="missing-spf",
    consumes=Hostname,
    parameters=[
        BitParameterDefinition(ooi_type=DNSTXTRecord, relation_path="hostname"),
        # Origins created before DNSTXTRecord became a parameter only reference DNSSPFRecords until the
        # bits are recalculated; keep accepting those so upgrades don't report a valid SPF record as missing.
        BitParameterDefinition(ooi_type=DNSSPFRecord, relation_path="dns_txt_record.hostname"),
        BitParameterDefinition(ooi_type=NXDOMAIN, relation_path="hostname"),
    ],
    module="bits.missing_spf.missing_spf",
)

from bits.definitions import BitDefinition, BitParameterDefinition
from octopoes.models.ooi.dns.records import NXDOMAIN, DNSTXTRecord
from octopoes.models.ooi.dns.zone import Hostname

BIT = BitDefinition(
    id="missing-spf",
    consumes=Hostname,
    parameters=[
        BitParameterDefinition(ooi_type=DNSTXTRecord, relation_path="hostname"),
        BitParameterDefinition(ooi_type=NXDOMAIN, relation_path="hostname"),
    ],
    module="bits.missing_spf.missing_spf",
)

import json
import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

from boefjes.normalizer_models import NormalizerAffirmation
from boefjes.plugins.kat_kat_finding_types import normalize
from boefjes.plugins.kat_kat_finding_types.normalize import run
from octopoes.models.ooi.findings import KATFindingType, RiskLevelSeverity

CATALOG = Path(normalize.__file__).with_name("kat_finding_types.json").read_bytes()


@pytest.mark.parametrize("finding_type_id", sorted(json.loads(CATALOG)))
def test_kat_finding_types_every_catalog_entry_normalizes(finding_type_id):
    # The boefje hands the whole catalog to the normalizer, so an entry the KATFindingType
    # model rejects fails the task and leaves that finding type without severity or text.
    try:
        oois = list(run({"id": finding_type_id}, CATALOG))
    except ValidationError as error:
        pytest.fail(f"{finding_type_id} is rejected by the KATFindingType model: {error}")

    assert len(oois) == 1
    assert oois[0].ooi.risk_severity != RiskLevelSeverity.UNKNOWN


def test_kat_finding_types_unknown_id_does_not_crash():
    # Ids minted by bits (e.g. KAT-HTTPS-NOT-AVAILABLE) can be absent from the
    # static catalog. data[id] then raised KeyError, failing hydration for every
    # finding of this type.
    oois = list(run({"id": "KAT-HTTPS-NOT-AVAILABLE"}, json.dumps({}).encode()))

    assert oois == [
        NormalizerAffirmation(
            ooi=KATFindingType(id="KAT-HTTPS-NOT-AVAILABLE", risk_severity=RiskLevelSeverity.UNKNOWN, risk_score=None)
        )
    ]


def test_kat_finding_types_known_id():
    raw = json.dumps({"KAT-EXAMPLE": {"risk": "high", "name": "Example", "description": "An example."}}).encode()

    oois = list(run({"id": "KAT-EXAMPLE"}, raw))

    assert len(oois) == 1
    ooi = oois[0].ooi
    assert ooi.id == "KAT-EXAMPLE"
    assert ooi.risk_severity == RiskLevelSeverity.HIGH
    assert ooi.risk_score == 8.9
    assert ooi.name == "Example"


def test_kat_finding_types_missing_risk_key_does_not_crash():
    raw = json.dumps({"KAT-EXAMPLE": {"name": "Example"}}).encode()

    oois = list(run({"id": "KAT-EXAMPLE"}, raw))

    assert len(oois) == 1
    assert oois[0].ooi.risk_severity == RiskLevelSeverity.UNKNOWN
    assert oois[0].ooi.risk_score is None


def test_kat_finding_types_unrecognised_risk_falls_back_to_unknown(caplog):
    raw = json.dumps({"KAT-EXAMPLE": {"risk": "bogus", "name": "Example"}}).encode()

    with caplog.at_level(logging.WARNING):
        oois = list(run({"id": "KAT-EXAMPLE"}, raw))

    assert len(oois) == 1
    assert oois[0].ooi.risk_severity == RiskLevelSeverity.UNKNOWN
    assert oois[0].ooi.risk_score is None
    assert any("Unknown risk level" in record.message for record in caplog.records)

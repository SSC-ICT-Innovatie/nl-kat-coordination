import os
from datetime import datetime

import pytest

from octopoes.models import DeclaredScanProfile, EmptyScanProfile, InheritedScanProfile, ScanLevel, ScanProfileType
from octopoes.models.ooi.dns.zone import Hostname, ResolvedHostname
from octopoes.models.ooi.findings import Finding, KATFindingType
from octopoes.models.ooi.network import IPAddressV4, Network
from octopoes.models.pagination import Paginated
from octopoes.models.path import Path
from octopoes.repositories.ooi_repository import XTDBOOIRepository
from octopoes.repositories.scan_profile_repository import XTDBScanProfileRepository
from octopoes.xtdb.query import Aliased, Query

if os.environ.get("CI") != "1":
    pytest.skip("Needs XTDB multinode container.", allow_module_level=True)


def test_list_oois(xtdb_ooi_repository: XTDBOOIRepository, valid_time: datetime):
    xtdb_ooi_repository.save(Network(name="test"), valid_time)

    assert xtdb_ooi_repository.list_oois({Network}, valid_time) == Paginated(count=0, items=[])

    xtdb_ooi_repository.session.commit()

    # list() does not return any OOI without a scan profile
    assert xtdb_ooi_repository.list_oois({Network}, valid_time) == Paginated(count=0, items=[])


def test_load_bulk(
    xtdb_ooi_repository: XTDBOOIRepository,
    xtdb_scan_profile_repository: XTDBScanProfileRepository,
    valid_time: datetime,
):
    network = Network(name="test")
    xtdb_ooi_repository.save(network, valid_time)

    network2 = Network(name="test2")
    xtdb_ooi_repository.save(network2, valid_time)

    network3 = Network(name="test3")
    xtdb_ooi_repository.save(network3, valid_time)

    xtdb_ooi_repository.session.commit()

    xtdb_scan_profile_repository.save(
        None, DeclaredScanProfile(reference=network.reference, level=ScanLevel.L2), valid_time
    )
    xtdb_scan_profile_repository.save(
        None, DeclaredScanProfile(reference=network2.reference, level=ScanLevel.L2), valid_time
    )
    xtdb_scan_profile_repository.save(
        None, DeclaredScanProfile(reference=network3.reference, level=ScanLevel.L2), valid_time
    )
    xtdb_scan_profile_repository.commit()

    networks = xtdb_ooi_repository.load_bulk(
        {network.reference, network2.reference, network3.reference}, valid_time, include_scan_levels=False
    )
    assert [ooi.reference for ooi in networks.values()] == [network.reference, network2.reference, network3.reference]

    assert networks[network.reference].scan_profile is None
    assert networks[network2.reference].scan_profile is None
    assert networks[network3.reference].scan_profile is None

    networks = xtdb_ooi_repository.load_bulk(
        {network.reference, network2.reference, network3.reference}, valid_time, include_scan_levels=True
    )
    assert [ooi.reference for ooi in networks.values()] == [network.reference, network2.reference, network3.reference]

    assert networks[network.reference].scan_profile is not None
    assert networks[network2.reference].scan_profile is not None
    assert networks[network3.reference].scan_profile is not None


@pytest.fixture
def networks_with_profiles(
    xtdb_ooi_repository: XTDBOOIRepository, xtdb_scan_profile_repository: XTDBScanProfileRepository, valid_time
):
    """Four Networks: declared L1, inherited L3, empty L0, and one without a scan profile.

    The scan-profile lookups in the repository (#5592) must keep returning
    exactly these profiles, so these sets are pinned below."""
    declared, inherited, empty, without = (Network(name=name) for name in ("declared", "inherited", "empty", "none"))
    for network in (declared, inherited, empty, without):
        xtdb_ooi_repository.save(network, valid_time)
    xtdb_ooi_repository.session.commit()

    for profile in (
        DeclaredScanProfile(reference=declared.reference, level=ScanLevel.L1),
        InheritedScanProfile(reference=inherited.reference, level=ScanLevel.L3),
        EmptyScanProfile(reference=empty.reference),
    ):
        xtdb_scan_profile_repository.save(None, profile, valid_time)
    xtdb_scan_profile_repository.commit()

    return declared, inherited, empty, without


def _levels(oois) -> dict:
    return {
        ooi.name: (ooi.scan_profile.scan_profile_type, ooi.scan_profile.level) if ooi.scan_profile else None
        for ooi in oois
    }


def test_list_oois_returns_scan_profiles(xtdb_ooi_repository: XTDBOOIRepository, networks_with_profiles, valid_time):
    everything = xtdb_ooi_repository.list_oois({Network}, valid_time)

    assert everything.count == 3
    assert _levels(everything.items) == {
        "declared": ("declared", ScanLevel.L1),
        "inherited": ("inherited", ScanLevel.L3),
        "empty": ("empty", ScanLevel.L0),
    }


def test_list_oois_filters_on_scan_level_and_type(
    xtdb_ooi_repository: XTDBOOIRepository, networks_with_profiles, valid_time
):
    by_level = xtdb_ooi_repository.list_oois({Network}, valid_time, scan_levels={ScanLevel.L1, ScanLevel.L3})
    assert by_level.count == 2
    assert set(_levels(by_level.items)) == {"declared", "inherited"}

    level_zero = xtdb_ooi_repository.list_oois({Network}, valid_time, scan_levels={ScanLevel.L0})
    assert set(_levels(level_zero.items)) == {"empty"}

    by_type = xtdb_ooi_repository.list_oois({Network}, valid_time, scan_profile_types={ScanProfileType.DECLARED})
    assert set(_levels(by_type.items)) == {"declared"}

    both = xtdb_ooi_repository.list_oois(
        {Network}, valid_time, scan_levels={ScanLevel.L3}, scan_profile_types={ScanProfileType.DECLARED}
    )
    assert both.count == 0
    assert both.items == []

    assert xtdb_ooi_repository.list_oois({Network}, valid_time, limit=0, scan_levels={ScanLevel.L3}).count == 1


def test_list_oois_orders_and_pages_by_scan_level(
    xtdb_ooi_repository: XTDBOOIRepository, networks_with_profiles, valid_time
):
    ordered = xtdb_ooi_repository.list_oois({Network}, valid_time, order_by="scan_level", asc_desc="desc")
    assert [ooi.name for ooi in ordered.items] == ["inherited", "declared", "empty"]

    page = xtdb_ooi_repository.list_oois(
        {Network}, valid_time, order_by="scan_level", asc_desc="asc", limit=1, offset=1
    )
    assert page.count == 3
    assert [ooi.name for ooi in page.items] == ["declared"]

    unpaginated = xtdb_ooi_repository.list_oois({Network}, valid_time, limit=-1)
    assert set(_levels(unpaginated)) == {"declared", "inherited", "empty"}


def test_load_bulk_returns_each_object_once_with_its_scan_profile(
    xtdb_ooi_repository: XTDBOOIRepository, networks_with_profiles, valid_time
):
    references = {network.reference for network in networks_with_profiles}

    as_list = xtdb_ooi_repository.load_bulk_as_list(references, valid_time, include_scan_levels=True)

    # One row per object: an object with a profile used to come back twice,
    # once with the profile and once without it.
    assert len(as_list) == 4
    assert _levels(as_list) == {
        "declared": ("declared", ScanLevel.L1),
        "inherited": ("inherited", ScanLevel.L3),
        "empty": ("empty", ScanLevel.L0),
        "none": None,
    }

    without_levels = xtdb_ooi_repository.load_bulk(references, valid_time, include_scan_levels=False)
    assert all(ooi.scan_profile is None for ooi in without_levels.values())


def test_list_random_only_returns_objects_with_a_scan_profile(
    xtdb_ooi_repository: XTDBOOIRepository, networks_with_profiles, valid_time
):
    assert set(_levels(xtdb_ooi_repository.list_random(valid_time, amount=10))) == {"declared", "inherited", "empty"}

    level_three = xtdb_ooi_repository.list_random(valid_time, amount=10, scan_levels={ScanLevel.L3})
    assert _levels(level_three) == {"inherited": ("inherited", ScanLevel.L3)}


def test_list_oois_without_scan_profile(xtdb_ooi_repository: XTDBOOIRepository, networks_with_profiles, valid_time):
    *_, without = networks_with_profiles

    assert xtdb_ooi_repository.list_oois_without_scan_profile(valid_time) == {without.reference}


def test_get_tree_search_types_returns_descendant_findings(
    xtdb_ooi_repository: XTDBOOIRepository, valid_time: datetime
):
    """Regression test for #5202: get_tree(search_types={Finding}) must return findings attached to
    descendant OOIs, not only findings directly on the root. #5088 pruned the traversal by the leaf
    type, which destroyed the path to deep findings (e.g. a CVE on an HTTPHeader several hops down)."""
    network = Network(name="test")
    hostname = Hostname(network=network.reference, name="example.com")
    address = IPAddressV4(network=network.reference, address="192.0.2.1")
    # Hostname <- ResolvedHostname -> IPAddressV4, so the address is two hops from the hostname.
    resolved = ResolvedHostname(hostname=hostname.reference, address=address.reference)
    finding_type = KATFindingType(id="KAT-DEEP-FINDING")
    # A finding three hops down from the hostname (Hostname <- ResolvedHostname -> IPAddressV4 <- Finding)
    deep_finding = Finding(ooi=address.reference, finding_type=finding_type.reference)
    # And a finding directly on the hostname, to confirm direct findings still come through.
    direct_finding = Finding(ooi=hostname.reference, finding_type=finding_type.reference)

    for ooi in [network, hostname, address, resolved, finding_type, deep_finding, direct_finding]:
        xtdb_ooi_repository.save(ooi, valid_time)
    xtdb_ooi_repository.session.commit()

    tree = xtdb_ooi_repository.get_tree(hostname.reference, valid_time, search_types={Finding}, depth=5)

    finding_references = {ref for ref, ooi in tree.store.items() if ooi.ooi_type == "Finding"}
    assert str(direct_finding.reference) in finding_references
    assert str(deep_finding.reference) in finding_references


def test_complex_query(xtdb_ooi_repository: XTDBOOIRepository, valid_time: datetime):
    network = Network(name="testnetwork")
    network2 = Network(name="testnetwork2")
    xtdb_ooi_repository.save(network, valid_time)
    xtdb_ooi_repository.save(network2, valid_time)
    xtdb_ooi_repository.save(Hostname(network=network2.reference, name="testhostname"), valid_time)
    xtdb_ooi_repository.session.commit()

    # router logic
    object_path = Path.parse("Network.<network[is Hostname]")
    sources = ["Network|testnetwork", "Network|testnetwork2"]
    source_pk_alias = Aliased(object_path.segments[0].source_type, field="primary_key")
    query = (
        Query.from_path(object_path)
        .find(source_pk_alias)
        .pull(Network)
        .where(Network, primary_key=source_pk_alias)
        .where_in(Network, primary_key=sources)
    )

    result = xtdb_ooi_repository.query(query, valid_time)

    assert len(result) == 1

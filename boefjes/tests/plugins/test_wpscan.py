import json
import subprocess

import pytest

from boefjes.plugins.kat_wpscan import main
from boefjes.plugins.kat_wpscan.normalize import run
from octopoes.models.ooi.findings import CVEFindingType, Finding

input_ooi = {"primary_key": "HostnameHTTPURL|internet|https|example.com|443|/"}


def _wpscan_payload(vulnerabilities: list[dict]) -> bytes:
    return json.dumps(
        {
            "banner": {"description": "WordPress Security Scanner"},
            "target_url": "https://example.com/",
            "effective_url": "https://example.com/",
            "interesting_findings": [],
            "version": {"number": "4.9.8", "status": "insecure", "vulnerabilities": vulnerabilities},
        }
    ).encode()


def test_wpscan_normalizer_empty_input():
    assert list(run(input_ooi, b"")) == []


def test_wpscan_normalizer_no_vulnerabilities():
    raw = _wpscan_payload([])
    results = list(run(input_ooi, raw))
    assert [r for r in results if isinstance(r, Finding)] == []


def test_wpscan_normalizer_single_cve_finding():
    raw = _wpscan_payload([{"title": "Stored XSS", "references": {"cve": ["2018-12895"]}}])

    results = list(run(input_ooi, raw))

    finding_types = [r for r in results if isinstance(r, CVEFindingType)]
    findings = [r for r in results if isinstance(r, Finding)]
    assert any(ft.id == "CVE-2018-12895" for ft in finding_types)
    assert any(f.finding_type.tokenized.id == "CVE-2018-12895" for f in findings)


def test_wpscan_normalizer_multiple_cve_findings():
    raw = _wpscan_payload(
        [
            {"title": "Vuln A", "references": {"cve": ["2019-9787"]}},
            {"title": "Vuln B", "references": {"cve": ["2019-16219"]}},
        ]
    )

    results = list(run(input_ooi, raw))

    cve_ids = {ft.id for ft in results if isinstance(ft, CVEFindingType)}
    assert "CVE-2019-9787" in cve_ids
    assert "CVE-2019-16219" in cve_ids


API_TOKEN = "s3cr3t-wpscan-api-token"  # noqa: S105
boefje_meta = {
    "arguments": {
        "input": {
            "software": {"name": "WordPress"},
            "ooi": {"netloc": {"name": "example.com"}, "path": "", "scheme": "https"},
        }
    }
}


def _wpscan_exits(mocker, monkeypatch, returncode: int, stdout: bytes, stderr: bytes = b""):
    monkeypatch.setenv("WP_SCAN_API", API_TOKEN)
    return mocker.patch.object(
        main.subprocess,
        "run",
        side_effect=lambda command, **kwargs: subprocess.CompletedProcess(command, returncode, stdout, stderr),
    )


@pytest.mark.parametrize("returncode", [0, 5], ids=["no vulnerabilities", "vulnerable"])
def test_wpscan_boefje_returns_the_scan_output(mocker, monkeypatch, returncode):
    """wpscan exits 5 when the target is vulnerable: that is the result we scan for, not a failure."""
    stdout = _wpscan_payload([{"title": "Stored XSS", "references": {"cve": ["2018-12895"]}}])
    _wpscan_exits(mocker, monkeypatch, returncode, stdout)

    assert main.run(boefje_meta) == [({"openkat/wp-scan"}, stdout.decode())]


def test_wpscan_boefje_deschedules_when_the_site_is_not_wordpress(mocker, monkeypatch):
    """wpscan itself found no WordPress on the site: stop scheduling it instead of failing on every run."""
    stdout = json.dumps({"scan_aborted": "The remote website is up, but does not seem to be running WordPress."})
    _wpscan_exits(mocker, monkeypatch, 4, stdout.encode())

    assert main.run(boefje_meta) == [
        (
            {"openkat/deschedule"},
            "The remote website is up, but does not seem to be running WordPress. (https://example.com)",
        )
    ]


def test_wpscan_boefje_fails_with_wpscans_reason_and_without_the_api_token(mocker, monkeypatch):
    """The error ends up in the stored raw output of the failed task, so it must not contain the token.

    A site that seems to be down also exits 4, but can be temporary, so it stays an error and is not descheduled."""
    stdout = json.dumps(
        {"scan_aborted": "The url supplied 'https://example.com' seems to be down (Could not resolve hostname)"}
    )
    wpscan = _wpscan_exits(mocker, monkeypatch, 4, stdout.encode())

    with pytest.raises(RuntimeError) as error:
        main.run(boefje_meta)

    assert API_TOKEN in wpscan.call_args.args[0], "the token is passed to wpscan on the command line"
    assert "exited with code 4" in str(error.value)
    assert "seems to be down" in str(error.value)
    assert API_TOKEN not in str(error.value)
    assert API_TOKEN not in repr(error.value)


@pytest.mark.parametrize("stdout", [b"", b"not json", b"[]", b'{"scan_aborted": null}'])
def test_wpscan_boefje_fails_when_the_error_output_is_not_wpscans_json(mocker, monkeypatch, stdout):
    _wpscan_exits(mocker, monkeypatch, 4, stdout, stderr=b"wpscan: something unexpected")

    with pytest.raises(RuntimeError, match="exited with code 4"):
        main.run(boefje_meta)

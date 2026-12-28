import json
import re

import pytest

from boefjes.plugins.kat_wappalyzer.analysis import (
    BODY_PATTERNS,
    LEADING_WILDCARD,
    load_fingerprints,
    software_from_har,
    without_leading_wildcard,
)
from octopoes.models import Reference

TARGET = Reference.from_str("HostnameHTTPURL|https|internet|example.com|443|/")


def _har(*entries: tuple[str, str, str]) -> bytes:
    """A HAR with one response per (url, mime type, body)."""
    return json.dumps(
        {
            "log": {
                "version": "1.2",
                "creator": {"name": "test", "version": "1"},
                "pages": [],
                "entries": [
                    {
                        "startedDateTime": "2026-01-01T00:00:00.000Z",
                        "time": 1,
                        "request": {
                            "method": "GET",
                            "url": url,
                            "httpVersion": "HTTP/1.1",
                            "cookies": [],
                            "headers": [],
                            "queryString": [],
                            "headersSize": -1,
                            "bodySize": -1,
                        },
                        "response": {
                            "status": 200,
                            "statusText": "OK",
                            "httpVersion": "HTTP/1.1",
                            "cookies": [],
                            "headers": [{"name": "Content-Type", "value": mime_type}],
                            "content": {"size": len(body), "mimeType": mime_type, "text": body},
                            "redirectURL": "",
                            "headersSize": -1,
                            "bodySize": -1,
                        },
                        "cache": {},
                        "timings": {"send": 0, "wait": 0, "receive": 0},
                    }
                    for url, mime_type, body in entries
                ],
            }
        }
    ).encode()


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (r".+latestVersion\":\"[\d.]+", r"latestVersion\":\"[\d.]+"),
        (r".*\.twic\.pics", r"\.twic\.pics"),
        (r".+?foo", "foo"),
        (r".*.+foo", "foo"),
        (r"(.+)foo", r"(.+)foo"),  # a captured wildcard can carry the version
        (r"foo.+bar", r"foo.+bar"),
        (r".+", r".+"),  # nothing would be left
    ],
)
def test_without_leading_wildcard(pattern, expected):
    regex = without_leading_wildcard(re.compile(pattern, re.IGNORECASE))

    assert regex.pattern == expected
    assert regex.flags & re.IGNORECASE


def test_no_body_pattern_starts_with_a_wildcard():
    """Such a pattern is quadratic in the length of a line, see without_leading_wildcard."""
    fingerprints = load_fingerprints()

    offenders = [
        f"{fingerprint.id} {kind}: {pattern.regex.pattern}"
        for fingerprint in fingerprints.root.values()
        for kind in BODY_PATTERNS
        for pattern in getattr(fingerprint, kind)
        if LEADING_WILDCARD.match(pattern.regex.pattern) and LEADING_WILDCARD.sub("", pattern.regex.pattern)
    ]

    assert not offenders, "\n".join(offenders)


def test_grafana_version_is_still_read_from_a_script():
    # The bundled Grafana fingerprint is the pattern that made a capture normalizer run
    # for over an hour on one minified bundle. This script is small; the body sizes that
    # matter are covered by test_no_body_pattern_starts_with_a_wildcard.
    script = 'window.grafanaBootData={"settings":{"latestVersion":"11.2.0","version":"10.4.1","env":"production"}};'
    har = _har(
        ("https://example.com/", "text/html", "<html><head><script src=boot.js></script></head></html>"),
        ("https://example.com/boot.js", "application/javascript", script),
    )

    software = {(o.name, o.version) for o in software_from_har(har, TARGET) if o.object_type == "Software"}

    assert ("Grafana", "10.4.1") in software

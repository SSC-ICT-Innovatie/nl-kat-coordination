import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import Field
from pydantic.fields import FieldInfo

from octopoes.models import OOI

# Dynamically determine allowed Field() keyword parameters
_FIELD_SIGNATURE = inspect.signature(Field)
_ALLOWED_FIELD_KWARGS = {
    name
    for name, param in _FIELD_SIGNATURE.parameters.items()
    if param.kind in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY)
}


@dataclass(frozen=True)
class ScanLevelRule:
    """A maximum scan level that depends on the two objects involved.

    `level` receives the object that gives the level and the object that receives it. Its
    result never exceeds `maximum`, which is also the value shown in the JSON schema.
    """

    maximum: int
    level: Callable[[OOI, OOI], int]

    def __call__(self, giving: OOI, receiving: OOI) -> int:
        return min(self.maximum, self.level(giving, receiving))


@dataclass(frozen=True)
class ScanLevelRules:
    """Field metadata: functions do not fit in `json_schema_extra`, which has to be serializable."""

    issue: ScanLevelRule | None = None
    inherit: ScanLevelRule | None = None


def ReferenceField(
    object_type: str | type[OOI],
    *,
    max_issue_scan_level: int | ScanLevelRule | None = None,
    max_inherit_scan_level: int | ScanLevelRule | None = None,
    **kwargs: Any,
) -> FieldInfo:
    if not isinstance(object_type, str):
        object_type = object_type.get_object_type()

    field_kwargs: dict[str, Any] = {}

    # Start with caller-provided json_schema_extra if present
    json_schema_extra = dict(kwargs.pop("json_schema_extra", {}) or {})

    # Always inject your metadata
    json_schema_extra["object_type"] = object_type

    rules = ScanLevelRules(
        issue=max_issue_scan_level if isinstance(max_issue_scan_level, ScanLevelRule) else None,
        inherit=max_inherit_scan_level if isinstance(max_inherit_scan_level, ScanLevelRule) else None,
    )

    if rules.issue is not None:
        max_issue_scan_level = rules.issue.maximum

    if rules.inherit is not None:
        max_inherit_scan_level = rules.inherit.maximum

    if max_issue_scan_level is not None:
        json_schema_extra["max_issue_scan_level"] = max_issue_scan_level

    if max_inherit_scan_level is not None:
        json_schema_extra["max_inherit_scan_level"] = max_inherit_scan_level

    for key, value in kwargs.items():
        if key in _ALLOWED_FIELD_KWARGS:
            field_kwargs[key] = value
        elif value is not None:
            json_schema_extra[key] = value

    field = Field(**field_kwargs, json_schema_extra=json_schema_extra)
    if rules.issue is not None or rules.inherit is not None:
        field.metadata.append(rules)

    return field

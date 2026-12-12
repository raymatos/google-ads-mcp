# Copyright 2026 Google LLC.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Responsive search ads and URL tracking."""

import unicodedata
from urllib.parse import urlencode

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from ads_mcp.tools._mutate_helpers import (
    Session,
    Batch,
    numeric,
    present,
    choice,
    filters,
    Status,
    ChangeStatus,
    tracking,
)

server = FastMCP("ads")

_RSA = "responsive_search_ad."
_TEXT = [_RSA + "headlines", _RSA + "descriptions"]
_URL = [
    "final_urls",
    _RSA + "path1",
    _RSA + "path2",
    "tracking_url_template",
    "final_url_suffix",
    "url_custom_parameters",
]


def _texts(kind, values, pins):
    if values is None:
        if pins is not None:
            raise ToolError(f"Provide {kind}s with pins.")
        return None
    low, high, length, positions = (
        (3, 15, 30, 3) if kind == "headline" else (2, 4, 90, 2)
    )
    if not low <= len(values) <= high:
        raise ToolError(
            f"Expected {low}–{high} {kind}s, received {len(values)}."
        )
    if pins is not None and len(pins) != len(values):
        raise ToolError(
            f"Provide one pin per {kind}, using an empty string for unpinned."
        )
    result = []
    for i, text in enumerate(values):
        size = sum(
            2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
            for c in text
        )
        if not text.strip() or size > length:
            raise ToolError(
                f"{kind}s[{i}] must contain 1–{length} characters (received {size})."
            )
        asset = {"text": text}
        if pins and pins[i]:
            asset["pinned_field"] = choice(
                pins[i], [f"{kind.upper()}_{n+1}" for n in range(positions)]
            )
        result.append(asset)
    return result


def _creative(
    headlines,
    descriptions,
    headline_pins,
    description_pins,
    final_urls,
    path1,
    path2,
):
    if final_urls is not None and (
        not final_urls or any(not s.strip() for s in final_urls)
    ):
        raise ToolError("Provide nonempty final_urls.")
    for key, value in (("path1", path1), ("path2", path2)):
        if value and len(value) > 15:
            raise ToolError(f"{key} exceeds 15 characters.")
    return {
        _TEXT[0]: _texts("headline", headlines, headline_pins),
        _TEXT[1]: _texts("description", descriptions, description_pins),
        "final_urls": final_urls,
        _RSA + "path1": path1,
        _RSA + "path2": path2,
    }


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_ads(
    customer_id: str | int,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List ads with association status, ad ID, type, RSA copy and pins,
    destinations and tracking fields.
    """
    return Session(customer_id, login_customer_id).list_rows(
        "ad_group_ad",
        [
            "resource_name",
            "ad_group",
            "status",
            "ad.id",
            "ad.type",
            *["ad." + k for k in _TEXT + _URL],
        ],
        filters(campaign_id, ad_group_id),
        limit,
    )


def _identity(fields):
    texts = [
        sorted(
            (asset["text"], asset.get("pinned_field", ""))
            for asset in fields[k]
        )
        for k in _TEXT
    ]
    return texts + [
        fields["final_urls"],
        fields.get(_RSA + "path1") or "",
        fields.get(_RSA + "path2") or "",
    ]


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def create_responsive_search_ad(
    customer_id: str | int,
    ad_group_id: str | int,
    headlines: list[str],
    descriptions: list[str],
    final_urls: list[str],
    headline_pins: list[str] | None = None,
    description_pins: list[str] | None = None,
    path1: str | None = None,
    path2: str | None = None,
    tracking_url_template: str | None = None,
    final_url_suffix: str | None = None,
    url_custom_parameters: list[dict] | None = None,
    status: Status = Status.PAUSED,
    allow_duplicate: bool = False,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Create a PAUSED RSA. Use 3–15 headlines of up to 30 characters, 2–4
    descriptions up to 90, and at least one final URL. Parallel pin
    lists use HEADLINE_1 through HEADLINE_3 or DESCRIPTION_1 through
    DESCRIPTION_2, with empty strings for unpinned. Custom parameters
    are {key,value} objects. allow_duplicate bypasses the existing
    creative check.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    group = b.rn("adGroups", ad_group_id)
    fields = _creative(
        headlines,
        descriptions,
        headline_pins,
        description_pins,
        final_urls,
        path1,
        path2,
    )
    if not allow_duplicate:
        rows = b.rows(
            "ad_group_ad",
            ["resource_name", *["ad." + k for k in _TEXT + _URL[:3]]],
            [
                *filters(ad_group_id=ad_group_id),
                "ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'",
                "ad_group_ad.status != 'REMOVED'",
            ],
        )
        for row in rows:
            if _identity(
                {k.removeprefix("ad."): v for k, v in row.items()}
            ) == _identity(fields):
                raise ToolError(f"Duplicate RSA: {row['resource_name']}")
    fields.update(
        tracking(tracking_url_template, final_url_suffix, url_custom_parameters)
    )
    b.create(
        "ad_group_ad",
        group,
        {
            "ad_group": group,
            "status": choice(status, Status.__members__),
            **{"ad." + k: v for k, v in fields.items()},
        },
    )
    return b.run()


def _update_ad(b, ad_id, fields, rsa=False):
    conditions = [f"ad_group_ad.ad.id = {numeric(ad_id)}"]
    if rsa:
        conditions.append("ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'")
    rows = (
        b.rows(
            "ad_group_ad",
            ["ad." + k for k, v in fields.items() if v is not None],
            conditions,
            1,
        )
        if any(v is not None for v in fields.values())
        else []
    )
    if not rows:
        raise ToolError("Provide changes for an existing matching ad.")
    b.update(
        "ad",
        b.rn("ads", ad_id),
        fields,
        before={k.removeprefix("ad."): v for k, v in rows[0].items()},
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def update_responsive_search_ad(
    customer_id: str | int,
    ad_id: str | int,
    headlines: list[str] | None = None,
    descriptions: list[str] | None = None,
    final_urls: list[str] | None = None,
    headline_pins: list[str] | None = None,
    description_pins: list[str] | None = None,
    path1: str | None = None,
    path2: str | None = None,
    tracking_url_template: str | None = None,
    final_url_suffix: str | None = None,
    url_custom_parameters: list[dict] | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Replace supplied RSA fields on the ad itself. Use complete headline
    (3–15, max 30) or description (2–4, max 90) lists with matching
    HEADLINE_1 etc. or DESCRIPTION_1 etc. pin lists. Omitted pins on new
    text are cleared. URL custom parameters replace the list of
    {key,value} objects.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    fields = _creative(
        headlines,
        descriptions,
        headline_pins,
        description_pins,
        final_urls,
        path1,
        path2,
    )
    fields.update(
        tracking(tracking_url_template, final_url_suffix, url_custom_parameters)
    )
    _update_ad(b, ad_id, fields, True)
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_ad_status(
    customer_id: str | int,
    ad_group_id: str | int,
    ad_id: str | int,
    status: ChangeStatus,
    confirm_remove: bool = False,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Enable or pause the ad in its group. REMOVED permanently removes the
    association and requires confirm_remove=true.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    return b.status(
        "ad_group_ad",
        b.rn("adGroupAds", ad_group_id, ad_id),
        status,
        confirm_remove,
    )


def utm_suffix(source, medium, campaign, content, term):
    return urlencode(
        present(
            utm_source=source,
            utm_medium=medium,
            utm_campaign=campaign,
            utm_content=content,
            utm_term=term,
        ),
        safe="{}",
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_tracking_settings(
    customer_id: str | int,
    level: str,
    resource_id: str | int | None = None,
    tracking_url_template: str | None = None,
    final_url_suffix: str | None = None,
    url_custom_parameters: list[dict] | None = None,
    utm_source: str | None = None,
    utm_medium: str | None = None,
    utm_campaign: str | None = None,
    utm_content: str | None = None,
    utm_term: str | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Change tracking at CUSTOMER (omit resource_id), CAMPAIGN, AD_GROUP or AD
    (numeric resource_id). Use a literal suffix without '?' or UTM
    fields to build its replacement. Custom parameters replace the
    {key,value} list and are unavailable on CUSTOMER.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    resource = choice(level, ("CUSTOMER", "CAMPAIGN", "AD_GROUP", "AD")).lower()
    suffix = utm_suffix(
        utm_source, utm_medium, utm_campaign, utm_content, utm_term
    )
    if suffix and final_url_suffix is not None:
        raise ToolError("Use UTM fields or final_url_suffix separately.")
    fields = tracking(
        tracking_url_template, suffix or final_url_suffix, url_custom_parameters
    )
    if resource == "ad":
        _update_ad(b, resource_id, fields)
    elif resource == "customer":
        if resource_id is not None or url_custom_parameters is not None:
            raise ToolError(
                "CUSTOMER accepts neither resource_id nor url_custom_parameters."
            )
        b.update(resource, f"customers/{b.cid}", fields)
    else:
        b.update(
            resource,
            b.rn(
                "campaigns" if resource == "campaign" else "adGroups",
                resource_id,
            ),
            fields,
        )
    return b.run()

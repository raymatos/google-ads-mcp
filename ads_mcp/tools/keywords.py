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

"""Positive keyword edits and negative inventory."""

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from ads_mcp.tools._mutate_helpers import (
    Session,
    Batch,
    numeric,
    choice,
    filters,
    Status,
    micros,
)
from ads_mcp.tools._criteria_helpers import validate_numeric_id_list
from ads_mcp.tools._keyword_notation import normalize_keyword

server = FastMCP("keywords")

_POSITIVE = [
    "ad_group_criterion.type = 'KEYWORD'",
    "ad_group_criterion.negative = FALSE",
    "ad_group_criterion.status != 'REMOVED'",
]
_FIELDS = [
    "resource_name",
    "criterion_id",
    "ad_group",
    "keyword.text",
    "keyword.match_type",
    "status",
    "cpc_bid_micros",
    "final_urls",
]


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_keywords(
    customer_id: str | int,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List non-removed positive keywords, criterion IDs, bids, status and
    final URLs. Narrow by campaign and/or ad group ID.
    """
    return Session(customer_id, login_customer_id).list_rows(
        "ad_group_criterion",
        _FIELDS,
        _POSITIVE + filters(campaign_id, ad_group_id),
        limit,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_negative_keywords(
    customer_id: str | int,
    level: str,
    target_id: str | int,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List keyword exclusions at CAMPAIGN, AD_GROUP or SHARED_SET level. Use
    the numeric parent ID as target_id.
    """
    parent = choice(level, ("CAMPAIGN", "AD_GROUP", "SHARED_SET")).lower()
    resource = (
        "shared_criterion" if parent == "shared_set" else parent + "_criterion"
    )
    conditions = [
        f"{parent}.id = {numeric(target_id)}",
        f"{resource}.type = 'KEYWORD'",
    ]
    if parent != "shared_set":
        conditions.extend(
            [f"{resource}.negative = TRUE", f"{resource}.status != 'REMOVED'"]
        )
    else:
        conditions.append(
            "shared_set.type IN ('NEGATIVE_KEYWORDS','ACCOUNT_LEVEL_NEGATIVE_KEYWORDS')"
        )
    return Session(customer_id, login_customer_id).list_rows(
        resource,
        ["resource_name", "criterion_id", "keyword.text", "keyword.match_type"],
        conditions,
        limit,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_shared_negative_sets(
    customer_id: str | int,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List shared negative keyword and placement sets with IDs, status, member
    counts and reference counts.
    """
    return Session(customer_id, login_customer_id).list_rows(
        "shared_set",
        [
            "resource_name",
            "id",
            "name",
            "type",
            "status",
            "member_count",
            "reference_count",
        ],
        [
            "shared_set.type IN ('NEGATIVE_KEYWORDS','ACCOUNT_LEVEL_NEGATIVE_KEYWORDS','NEGATIVE_PLACEMENTS')"
        ],
        limit,
    )


def _check_keys(item, allowed):
    if "final_url" in item and not isinstance(item["final_url"], str):
        raise ToolError("final_url must be a string.")
    if "cpc_bid" in item and type(item["cpc_bid"]) not in (int, float):
        raise ToolError("cpc_bid must be a number.")
    if set(item) - set(allowed):
        raise ToolError(
            f"Unexpected keyword fields. Allowed keys: {', '.join(allowed)}."
        )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def add_keywords(
    customer_id: str | int,
    ad_group_id: str | int,
    keywords: list[dict],
    status: Status = Status.PAUSED,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Batch add positive keywords to one ad group, PAUSED unless
    status=ENABLED. Each object takes text, match_type (EXACT, PHRASE,
    BROAD), optional cpc_bid in account currency and optional final_url.
    Use [text] or "text" to infer EXACT or PHRASE. Duplicate text and
    match pairs are rejected.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    group = b.rn("adGroups", ad_group_id)
    if not 1 <= len(keywords) <= 5000:
        raise ToolError("Provide 1–5000 keywords.")
    existing = b.rows(
        "ad_group_criterion",
        ["resource_name", "keyword.text", "keyword.match_type"],
        _POSITIVE + filters(ad_group_id=ad_group_id),
    )
    seen = {
        (r["keyword.text"].casefold(), r["keyword.match_type"]): r[
            "resource_name"
        ]
        for r in existing
    }
    for item in keywords:
        _check_keys(item, ["text", "match_type", "cpc_bid", "final_url"])
        text, kind = normalize_keyword(item.get("text"), item.get("match_type"))
        key = (text.casefold(), kind)
        if key in seen:
            raise ToolError(f"Duplicate {kind} keyword '{text}': {seen[key]}")
        seen[key] = "already in this batch"
        b.create(
            "ad_group_criterion",
            text,
            {
                "ad_group": group,
                "keyword.text": text,
                "keyword.match_type": kind,
                "status": choice(status, Status.__members__),
                "cpc_bid_micros": micros(item.get("cpc_bid")),
                "final_urls": (
                    [item["final_url"]] if item.get("final_url") else None
                ),
            },
        )
    return b.run()


def _targets(b, group, ids):
    ids = validate_numeric_id_list(ids, "criterion_ids")
    rows = b.rows(
        "ad_group_criterion",
        _FIELDS,
        [
            *_POSITIVE,
            *filters(ad_group_id=group),
            f"ad_group_criterion.criterion_id IN ({','.join(ids)})",
        ],
    )
    by_id = {str(r["criterion_id"]): r for r in rows}
    if set(ids) - by_id.keys():
        raise ToolError(
            "Only existing positive keywords in this ad group may be changed."
        )
    return [by_id[k] for k in ids]


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def update_keywords(
    customer_id: str | int,
    ad_group_id: str | int,
    keywords: list[dict],
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Update positive keywords in one ad group. Each dict requires
    criterion_id and at least one of cpc_bid (account currency),
    final_url (empty clears), or status (ENABLED or PAUSED).

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    rows = _targets(b, ad_group_id, [k.get("criterion_id") for k in keywords])
    for item, row in zip(keywords, rows):
        _check_keys(item, ["criterion_id", "cpc_bid", "final_url", "status"])
        data = {"cpc_bid_micros": micros(item.get("cpc_bid"))}
        if "status" in item:
            data["status"] = choice(item["status"], Status.__members__)
        if "final_url" in item:
            data["final_urls"] = (
                [item["final_url"]] if item["final_url"] else []
            )
        b.update("ad_group_criterion", row["resource_name"], data, before=row)
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def remove_keywords(
    customer_id: str | int,
    ad_group_id: str | int,
    criterion_ids: list[str],
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Remove positive keywords by numeric criterion IDs within one ad group.
    Review the text and match types before confirming.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    for row in _targets(b, ad_group_id, criterion_ids):
        b.remove(
            "ad_group_criterion",
            row["resource_name"],
            f"{row['keyword.match_type']} {row['keyword.text']}",
        )
    return b.run()

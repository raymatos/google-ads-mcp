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

"""Read-only v26 performance and audit reports."""

from datetime import date, timedelta
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from ads_mcp.tools._mutate_helpers import (
    Session,
    envelope,
    filters,
    numeric,
    quote,
    units,
)

server = FastMCP("reports")
_CAMPAIGN = ["campaign.id", "campaign.name"]
_GROUP = _CAMPAIGN + ["ad_group.id", "ad_group.name"]
_CONVERSIONS = ["metrics.conversions", "metrics.conversions_value"]
_METRICS = [
    "metrics.impressions",
    "metrics.clicks",
    "metrics.cost_micros",
    *_CONVERSIONS,
]


def _dates(start_date, end_date, history=False):
    if start_date is None and end_date is None and not history:
        return "segments.date DURING LAST_30_DAYS"
    today = date.today()
    try:
        end = date.fromisoformat(end_date) if end_date is not None else today
        start = (
            date.fromisoformat(start_date)
            if start_date is not None
            else end - timedelta(days=29)
        )
        if (
            (start_date is not None and start.isoformat() != start_date)
            or (end_date is not None and end.isoformat() != end_date)
            or start > end
        ):
            raise ValueError
    except (ValueError, OverflowError):
        raise ToolError("Use an ordered YYYY-MM-DD date range.")
    if history:
        if start < today - timedelta(days=29) or end > today:
            raise ToolError(
                "change_event dates must be within the last 30 days including today."
            )
        return f"change_event.change_date_time BETWEEN '{start} 00:00:00' AND '{end} 23:59:59'"
    return f"segments.date BETWEEN '{start}' AND '{end}'"


def derive_metrics(row):
    """Compute ratios from aggregate totals, keeping undefined ratios null."""
    cost = units(row["metrics.cost_micros"])
    clicks = row["metrics.clicks"]
    impressions = row["metrics.impressions"]
    conversions = row["metrics.conversions"]
    return dict(
        row,
        cost=cost,
        ctr=clicks / impressions if impressions else None,
        average_cpc=cost / clicks if clicks else None,
        cpa=cost / conversions if conversions else None,
        roas=row["metrics.conversions_value"] / cost if cost else None,
    )


def _run(
    s,
    resource,
    dimensions,
    start,
    end,
    campaign,
    group,
    limit,
    conversions_only=False,
):
    if group is not None and "ad_group.id" not in dimensions:
        dimensions = [*dimensions, "ad_group.id"]
    fields = dimensions + (_CONVERSIONS if conversions_only else _METRICS)
    rows = s.search(
        resource, fields, [_dates(start, end), *filters(campaign, group)], limit
    )
    if not conversions_only:
        rows = [derive_metrics(r) for r in rows]
    return envelope(rows, s.metadata.request_id)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def campaign_performance(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Report campaign totals. With an ad group ID, report only that group's
    contribution. Use inclusive YYYY-MM-DD dates (default last 30
    completed days), optional numeric campaign/ad group filters and a
    positive row limit. Cost is in account currency, CTR and ROAS are
    ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    return _run(
        s,
        "ad_group" if ad_group_id is not None else "campaign",
        _CAMPAIGN,
        *args,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def ad_group_performance(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Report totals by campaign and ad group. Use inclusive YYYY-MM-DD dates
    (default last 30 completed days), optional numeric campaign/ad group
    filters and a positive row limit. Cost is in account currency, CTR
    and ROAS are ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    return _run(s, "ad_group", _GROUP, *args)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def keyword_performance(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Report keyword totals with current quality score, ad relevance, landing
    page experience and expected CTR. Use inclusive YYYY-MM-DD dates
    (default last 30 completed days), optional numeric campaign/ad group
    filters and a positive row limit. Cost is in account currency, CTR
    and ROAS are ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    fields = _GROUP + [
        "ad_group_criterion." + k
        for k in [
            "criterion_id",
            "keyword.text",
            "keyword.match_type",
            "quality_info.quality_score",
            "quality_info.creative_quality_score",
            "quality_info.post_click_quality_score",
            "quality_info.search_predicted_ctr",
        ]
    ]
    return _run(s, "keyword_view", fields, *args)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def ad_performance(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Report totals by ad ID and type in each ad group. Use inclusive
    YYYY-MM-DD dates (default last 30 completed days), optional numeric
    campaign/ad group filters and a positive row limit. Cost is in
    account currency, CTR and ROAS are ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    return _run(
        s,
        "ad_group_ad",
        _GROUP + ["ad_group_ad.ad.id", "ad_group_ad.ad.type"],
        *args,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def search_terms(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Report actual search queries with ADDED, EXCLUDED, ADDED_EXCLUDED or
    NONE status, matched keyword, keyword match type and query match
    type. Use inclusive YYYY-MM-DD dates (default last 30 completed
    days), optional numeric campaign/ad group filters and a positive row
    limit. Cost is in account currency, CTR and ROAS are ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    return _run(
        s,
        "search_term_view",
        _GROUP
        + [
            "search_term_view.search_term",
            "search_term_view.status",
            "segments.keyword.info.text",
            "segments.keyword.info.match_type",
            "segments.search_term_match_type",
        ],
        *args,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def impression_share(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    by_ad_group: bool = False,
    login_customer_id: str | int | None = None,
):
    """Report search, top, absolute top and lost rank shares. Budget loss is
    available at campaign level. Set by_ad_group=true or pass
    ad_group_id for ad group rows. Use inclusive YYYY-MM-DD dates
    (default last 30 completed days), optional numeric campaign/ad group
    filters and a positive row limit. Cost is in account currency, CTR
    and ROAS are ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    group = by_ad_group or ad_group_id is not None
    shares = [
        "metrics.search_impression_share",
        "metrics.search_top_impression_share",
        "metrics.search_absolute_top_impression_share",
        "metrics.search_rank_lost_impression_share",
    ]
    if not group:
        shares.append("metrics.search_budget_lost_impression_share")
    return _run(
        s,
        "ad_group" if group else "campaign",
        (_GROUP if group else _CAMPAIGN) + shares,
        *args,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def device_performance(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Break down campaigns by device or narrow to one ad group. Use inclusive
    YYYY-MM-DD dates (default last 30 completed days), optional numeric
    campaign/ad group filters and a positive row limit. Cost is in
    account currency, CTR and ROAS are ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    return _run(
        s,
        "ad_group" if ad_group_id is not None else "campaign",
        _CAMPAIGN + ["segments.device"],
        *args,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def geo_performance(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Break down performance by campaign, country and location type. Resolve geo
    constant names in a second query. Use inclusive YYYY-MM-DD dates
    (default last 30 completed days), optional numeric campaign/ad group
    filters and a positive row limit. Cost is in account currency, CTR
    and ROAS are ratios.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    result = _run(
        s,
        "geographic_view",
        _CAMPAIGN
        + [
            "geographic_view.country_criterion_id",
            "geographic_view.location_type",
        ],
        *args,
    )
    rows = result["rows"]
    key = "geographic_view.country_criterion_id"
    ids = sorted({numeric(row[key]) for row in rows if row[key]})
    names = {}
    for i in range(0, len(ids), 500):
        geos = s.rows(
            "geo_target_constant",
            ["id", "name"],
            [f"geo_target_constant.id IN ({','.join(ids[i:i+500])})"],
        )
        names.update({g["id"]: g["name"] for g in geos})
    for row in rows:
        row["country_name"] = names.get(row[key])
    return result


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def conversion_action_breakdown(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """Show conversion counts and values by campaign and conversion action.
    Cost and click metrics are incompatible with this segment and are
    omitted. Use inclusive YYYY-MM-DD dates (default last 30 completed
    days), optional numeric campaign/ad group filters and a positive row
    limit.
    """
    s = Session(customer_id, login_customer_id)
    args = (start_date, end_date, campaign_id, ad_group_id, limit)
    return _run(
        s,
        "ad_group" if ad_group_id is not None else "campaign",
        _CAMPAIGN
        + ["segments.conversion_action", "segments.conversion_action_name"],
        *args,
        conversions_only=True,
    )


def _resource_filters(s, resource, campaign, group):
    conditions = []
    if campaign is not None:
        conditions.append(
            f"{resource}.campaign = {quote(s.rn('campaigns',campaign))}"
        )
    if group is not None:
        conditions.append(
            f"{resource}.ad_group = {quote(s.rn('adGroups',group))}"
        )
    return conditions


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def change_history(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List change events newest first, including user, client, operation,
    changed fields and old/new values. Inclusive YYYY-MM-DD dates must
    be within the last 30 days including today. Limit 1–10000.
    """
    if not 1 <= limit <= 10000:
        raise ToolError("change_event limit must be between 1 and 10000.")
    s = Session(customer_id, login_customer_id)
    conditions = [
        _dates(start_date, end_date, True),
        *_resource_filters(s, "change_event", campaign_id, ad_group_id),
    ]
    fields = [
        "change_event." + key
        for key in [
            "change_date_time",
            "user_email",
            "client_type",
            "change_resource_type",
            "change_resource_name",
            "resource_change_operation",
            "changed_fields",
            "old_resource",
            "new_resource",
        ]
    ]
    rows = s.search(
        "change_event",
        fields,
        conditions,
        limit,
        "change_event.change_date_time DESC",
    )
    return envelope(rows, s.metadata.request_id)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_recommendations(
    customer_id: str | int,
    start_date: str | None = None,
    end_date: str | None = None,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List current recommendations with type, campaign and estimated impact.
    This snapshot has no historical dates. Omit start_date and end_date.
    Cannot apply or dismiss recommendations.
    """
    if start_date is not None or end_date is not None:
        raise ToolError(
            "Recommendations are a current snapshot. Omit date filters."
        )
    s = Session(customer_id, login_customer_id)
    return s.list_rows(
        "recommendation",
        ["resource_name", "type", "campaign", "ad_group", "impact"],
        _resource_filters(s, "recommendation", campaign_id, ad_group_id),
        limit,
    )

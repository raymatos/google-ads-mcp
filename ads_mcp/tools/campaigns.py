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

"""Campaign lifecycle, budgets and bidding."""

from datetime import date

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from ads_mcp.tools._mutate_helpers import (
    Session,
    Batch,
    envelope,
    no_op,
    quote,
    present,
    choice,
    filters,
    Status,
    ChangeStatus,
    micros,
    tracking,
)
from ads_mcp import propose_and_confirm as pac
from ads_mcp.tools._criteria_helpers import validate_numeric_id_list

server = FastMCP("campaigns")

_NETWORK = [
    "network_settings." + key
    for key in (
        "target_google_search",
        "target_search_network",
        "target_content_network",
    )
]
_STRATEGIES = {
    "MANUAL_CPC": ["enhanced_cpc_enabled"],
    "MAXIMIZE_CONVERSIONS": ["target_cpa_micros"],
    "MAXIMIZE_CONVERSION_VALUE": ["target_roas"],
    "TARGET_IMPRESSION_SHARE": [
        "location",
        "location_fraction_micros",
        "cpc_bid_ceiling_micros",
    ],
    "TARGET_SPEND": ["cpc_bid_ceiling_micros"],
}


def _dates(start, end):
    result = {}
    for key, value, time in (
        ("start_date_time", start, "00:00:00"),
        ("end_date_time", end, "23:59:59"),
    ):
        if value is not None:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                raise ToolError("Use YYYY-MM-DD campaign dates.")
            result[key] = f"{value} {time}"
    if start and end and end < start:
        raise ToolError("end_date must be on or after start_date.")
    return result


def _network(search, partners, display):
    if partners and search is False:
        raise ToolError("Search partners require Google Search.")
    return dict(zip(_NETWORK, [search, partners, display]))


def _strategy(
    batch, strategy, portfolio, enhanced, cpa, roas, ceiling, share, location
):
    if portfolio is not None:
        if strategy or any(
            x is not None
            for x in (enhanced, cpa, roas, ceiling, share, location)
        ):
            raise ToolError(
                "Specify only portfolio_strategy_id for a portfolio strategy."
            )
        return {"bidding_strategy": batch.rn("biddingStrategies", portfolio)}, [
            "bidding_strategy"
        ]
    name = choice(strategy, _STRATEGIES)
    allowed = _STRATEGIES[name]
    values = present(
        enhanced_cpc_enabled=enhanced,
        target_cpa_micros=micros(cpa),
        target_roas=roas,
        cpc_bid_ceiling_micros=micros(ceiling),
        location_fraction_micros=micros(share),
        location=location,
    )
    invalid = set(values).difference(allowed)
    if invalid:
        raise ToolError(f"{name} does not accept {sorted(invalid)}.")
    if name == "TARGET_IMPRESSION_SHARE" and (
        share is None or not 0 < share <= 1 or not location or not ceiling
    ):
        raise ToolError(
            "Provide impression_share in (0,1], impression_location and a positive cpc_ceiling."
        )
    if name == "MANUAL_CPC":
        values.setdefault("enhanced_cpc_enabled", False)
    # A oneof switch needs leaf paths even when the new strategy is empty.
    return {name.lower(): values}, [name.lower() + "." + k for k in allowed]


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_campaigns(
    customer_id: str | int,
    campaign_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List current campaigns, channel, dates, budget amount and sharing,
    strategy and Search network settings. Filter by numeric campaign ID.
    """
    fields = [
        "campaign." + k
        for k in [
            "resource_name",
            "id",
            "name",
            "status",
            "advertising_channel_type",
            "campaign_budget",
            "start_date_time",
            "end_date_time",
            "bidding_strategy_type",
            "bidding_strategy",
            *_NETWORK,
        ]
    ]
    s = Session(customer_id, login_customer_id)
    rows = s.search(
        "campaign",
        fields
        + [
            "campaign_budget.name",
            "campaign_budget.amount_micros",
            "campaign_budget.explicitly_shared",
        ],
        filters(campaign_id),
        limit,
    )
    return envelope(rows, s.metadata.request_id)


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def create_campaign(
    customer_id: str | int,
    name: str,
    budget_id: str | int | None = None,
    daily_budget: float | None = None,
    advertising_channel_type: str = "SEARCH",
    status: Status = Status.PAUSED,
    bidding_strategy: str | None = None,
    portfolio_strategy_id: str | int | None = None,
    enhanced_cpc: bool | None = None,
    target_cpa: float | None = None,
    target_roas: float | None = None,
    cpc_ceiling: float | None = None,
    impression_share: float | None = None,
    impression_location: str | None = None,
    google_search: bool | None = None,
    search_partners: bool | None = None,
    display_network: bool | None = None,
    geo_target_ids: list[str] | None = None,
    language_ids: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    contains_eu_political_advertising: bool | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Create a PAUSED campaign. Choose budget_id or a new private daily_budget
    in account currency. SEARCH defaults to Google Search only and
    MANUAL_CPC. DISPLAY, DEMAND_GEN and PERFORMANCE_MAX default to
    MAXIMIZE_CONVERSIONS. PMax creates a shell only. Use
    MAXIMIZE_CONVERSION_VALUE with target_roas as a ratio, TARGET_SPEND
    with optional cpc_ceiling, TARGET_IMPRESSION_SHARE with fraction,
    location and ceiling, or supply portfolio_strategy_id alone. Use
    YYYY-MM-DD dates and numeric geo/language constant IDs. Declare EU
    political content explicitly when required.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    channel = choice(
        advertising_channel_type,
        ("SEARCH", "DISPLAY", "DEMAND_GEN", "PERFORMANCE_MAX"),
    )
    if not name.strip() or (budget_id is None) == (daily_budget is None):
        raise ToolError(
            "Provide a name and exactly one of budget_id or daily_budget."
        )
    if bidding_strategy is None and portfolio_strategy_id is None:
        bidding_strategy = (
            "MANUAL_CPC" if channel == "SEARCH" else "MAXIMIZE_CONVERSIONS"
        )
    strategy, _ = _strategy(
        b,
        bidding_strategy,
        portfolio_strategy_id,
        enhanced_cpc,
        target_cpa,
        target_roas,
        cpc_ceiling,
        impression_share,
        impression_location,
    )
    fields = {
        "name": name,
        "status": choice(status, Status.__members__),
        "advertising_channel_type": channel,
        **strategy,
        **_dates(start_date, end_date),
    }
    if contains_eu_political_advertising is not None:
        fields["contains_eu_political_advertising"] = (
            "CONTAINS_EU_POLITICAL_ADVERTISING"
            if contains_eu_political_advertising
            else "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"
        )
    if channel == "PERFORMANCE_MAX" and not set(strategy).intersection(
        ("maximize_conversions", "maximize_conversion_value")
    ):
        raise ToolError(
            "PERFORMANCE_MAX requires MAXIMIZE_CONVERSIONS or MAXIMIZE_CONVERSION_VALUE."
        )
    if channel == "SEARCH":
        fields.update(
            _network(
                True if google_search is None else google_search,
                search_partners or False,
                display_network or False,
            )
        )
    elif any(
        v is not None for v in (google_search, search_partners, display_network)
    ):
        raise ToolError("Only SEARCH supports these network options.")
    b.unique(
        "campaign",
        [f"campaign.name = {quote(name)}", "campaign.status != 'REMOVED'"],
    )
    if daily_budget is not None:
        # Non-shared budgets inherit the campaign name.
        b.unique(
            "campaign_budget",
            [
                f"campaign_budget.name = {quote(name)}",
                "campaign_budget.status != 'REMOVED'",
            ],
        )
        budget = f"customers/{b.cid}/campaignBudgets/-1"
        b.create(
            "campaign_budget",
            name,
            dict(
                resource_name=budget,
                amount_micros=micros(daily_budget),
                explicitly_shared=False,
                delivery_method="STANDARD",
            ),
        )
    else:
        budget = b.rn("campaignBudgets", budget_id)
    campaign = f"customers/{b.cid}/campaigns/-2"
    b.create(
        "campaign",
        name,
        dict(fields, campaign_budget=budget, resource_name=campaign),
    )
    for ids, key, prefix in [
        (geo_target_ids, "location.geo_target_constant", "geoTargetConstants"),
        (language_ids, "language.language_constant", "languageConstants"),
    ]:
        if ids:
            for value in validate_numeric_id_list(ids, key):
                b.create(
                    "campaign_criterion",
                    name,
                    {"campaign": campaign, key: f"{prefix}/{value}"},
                )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def update_campaign(
    customer_id: str | int,
    campaign_id: str | int,
    name: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    tracking_url_template: str | None = None,
    final_url_suffix: str | None = None,
    url_custom_parameters: list[dict] | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Change selected campaign fields. Dates are inclusive YYYY-MM-DD in
    account time. Custom parameters replace the list of {key,value}
    objects.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    b.update(
        "campaign",
        b.rn("campaigns", campaign_id),
        {
            "name": name,
            **_dates(start_date, end_date),
            **tracking(
                tracking_url_template, final_url_suffix, url_custom_parameters
            ),
        },
    )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_campaign_status(
    customer_id: str | int,
    campaign_id: str | int,
    status: ChangeStatus,
    confirm_remove: bool = False,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Enable, pause or permanently remove a campaign. REMOVED requires
    confirm_remove=true and checksum confirmation.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    return b.status(
        "campaign", b.rn("campaigns", campaign_id), status, confirm_remove
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def update_campaign_budget(
    customer_id: str | int,
    campaign_id: str | int | None = None,
    budget_id: str | int | None = None,
    daily_budget: float | None = None,
    delivery_method: str | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Update the budget identified by campaign_id or budget_id. Use daily
    account currency units and/or a delivery method (usually STANDARD).
    Review all affected campaigns before confirming.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    if (campaign_id is None) == (budget_id is None):
        raise ToolError("Specify exactly one of campaign_id and budget_id.")
    changes = present(
        amount_micros=micros(daily_budget),
        delivery_method=delivery_method,
    )
    if not changes:
        raise ToolError("Provide daily_budget or delivery_method.")
    rn = (
        b.rn("campaignBudgets", budget_id)
        if budget_id is not None
        else b.one("campaign", ["campaign_budget"], filters(campaign_id))[
            "campaign_budget"
        ]
    )
    old = b.one(
        "campaign_budget",
        ["amount_micros", "delivery_method"],
        [f"campaign_budget.resource_name = {quote(rn)}"],
    )
    changes = {k: v for k, v in changes.items() if old[k] != v}
    if not changes:
        return no_op(
            f"Current daily budget is {old['amount']} in account currency "
            f"({old['amount_micros']} micros)."
        )
    b.update("campaign_budget", rn, changes, before=old)
    campaigns = b.rows(
        "campaign",
        ["id", "name"],
        [
            f"campaign.campaign_budget = {quote(rn)}",
            "campaign.status != 'REMOVED'",
        ],
    )
    if len(campaigns) > 1:
        affected = ", ".join(
            f"{c['name']} ({c['id']})"
            for c in sorted(campaigns, key=lambda c: c["id"])
        )
        b.items.append(
            pac.ChangeItem(
                "UPDATE",
                "campaign_budget",
                rn,
                "Warning: shared budget",
                f"Changes affect all campaigns: {affected}",
            )
        )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_campaign_bidding_strategy(
    customer_id: str | int,
    campaign_id: str | int,
    bidding_strategy: str | None = None,
    portfolio_strategy_id: str | int | None = None,
    enhanced_cpc: bool | None = None,
    target_cpa: float | None = None,
    target_roas: float | None = None,
    cpc_ceiling: float | None = None,
    impression_share: float | None = None,
    impression_location: str | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Replace bidding. Choose MANUAL_CPC (enhanced_cpc is deprecated),
    MAXIMIZE_CONVERSIONS (optional target_cpa),
    MAXIMIZE_CONVERSION_VALUE (optional target_roas ratio), TARGET_SPEND
    (maximize clicks, optional cpc_ceiling), or TARGET_IMPRESSION_SHARE
    (fraction 0–1, ANYWHERE_ON_PAGE/TOP_OF_PAGE/ABSOLUTE_TOP_OF_PAGE and
    cpc_ceiling). Alternatively give only portfolio_strategy_id.
    Monetary inputs use account currency. Omitted optional targets are
    cleared.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    fields, mask = _strategy(
        b,
        bidding_strategy,
        portfolio_strategy_id,
        enhanced_cpc,
        target_cpa,
        target_roas,
        cpc_ceiling,
        impression_share,
        impression_location,
    )
    keys = ["bidding_strategy_type", "bidding_strategy"] + [
        k.lower() + "." + f for k, values in _STRATEGIES.items() for f in values
    ]
    old = b.one("campaign", keys, filters(campaign_id))
    previous = old["bidding_strategy_type"]
    before = {
        k: v
        for k, v in old.items()
        if k.startswith(previous.lower() + ".")
        or k.startswith("bidding_strategy")
    }
    b.update(
        "campaign",
        b.rn("campaigns", campaign_id),
        fields,
        before={next(iter(fields)): before},
        mask=mask,
    )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_campaign_network_settings(
    customer_id: str | int,
    campaign_id: str | int,
    google_search: bool | None = None,
    search_partners: bool | None = None,
    display_network: bool | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Change only the specified Search network flags. Search partners require
    Google Search.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    b.update(
        "campaign",
        b.rn("campaigns", campaign_id),
        _network(google_search, search_partners, display_network),
    )
    return b.run()

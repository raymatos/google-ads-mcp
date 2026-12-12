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

"""Conversion action ownership and conversion goal controls."""

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from ads_mcp.tools._mutate_helpers import (
    Session,
    Batch,
    numeric,
    quote,
    present,
    choice,
)
from ads_mcp import propose_and_confirm as pac
from ads_mcp.tools._criteria_helpers import validate_numeric_id_list

server = FastMCP("conversions")

_COMMON = ["primary_for_goal", "status"]
_MUTABLE = [
    *_COMMON,
    "name",
    "category",
    "counting_type",
    "value_settings.default_value",
    "value_settings.default_currency_code",
    "value_settings.always_use_default_value",
    "attribution_model_settings.attribution_model",
    "click_through_lookback_window_days",
    "view_through_lookback_window_days",
]
_ACTION = [
    "resource_name",
    "id",
    "type",
    "origin",
    "owner_customer",
    "include_in_conversions_metric",
    *_MUTABLE,
]
_GOAL = ["resource_name", "category", "origin", "biddable"]
_CONFIG = ["resource_name", "goal_config_level", "custom_conversion_goal"]


def _action_info(s, row):
    kind = row["type"]
    imported = kind.startswith(
        (
            "GOOGLE_ANALYTICS_4_",
            "FIREBASE_",
            "FLOODLIGHT_",
            "UNIVERSAL_ANALYTICS_",
            "THIRD_PARTY_APP_ANALYTICS_",
        )
    )
    external = row["owner_customer"] != f"customers/{s.cid}"
    return dict(
        row,
        is_ga4_import=kind.startswith("GOOGLE_ANALYTICS_4_"),
        mutable_fields=[] if external else (_COMMON if imported else _MUTABLE),
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_conversion_actions(
    customer_id: str | int,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List conversion actions, ownership, primary/secondary setting, counting,
    attribution, windows and value rules. mutable_fields is a
    conservative hint for this customer. A custom goal may bid on
    secondary actions.
    """
    s = Session(customer_id, login_customer_id)
    return [
        _action_info(s, r)
        for r in s.rows("conversion_action", _ACTION, limit=limit)
    ]


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def update_conversion_action(
    customer_id: str | int,
    conversion_action_id: str | int,
    primary_for_goal: bool | None = None,
    status: str | None = None,
    name: str | None = None,
    category: str | None = None,
    counting_type: str | None = None,
    default_value: float | None = None,
    default_currency_code: str | None = None,
    always_use_default_value: bool | None = None,
    attribution_model: str | None = None,
    click_through_lookback_window_days: int | None = None,
    view_through_lookback_window_days: int | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Set primary_for_goal=true for PRIMARY or false for SECONDARY, or change
    status, name, category, value and attribution settings. Use
    ONE_PER_CLICK or MANY_PER_CLICK, value in currency units and an ISO
    currency code. Imported actions expose only primary and status. Edit
    manager-owned actions from the owner.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    row = _action_info(
        b,
        b.one(
            "conversion_action",
            _ACTION,
            [f"conversion_action.id = {numeric(conversion_action_id)}"],
        ),
    )
    if not row["owner_customer"]:
        raise ToolError(
            "This system-defined action has no editable owner customer."
        )
    if not row["mutable_fields"]:
        raise ToolError(
            f"Manager-owned conversion action. Edit from the owner account {row['owner_customer']}."
        )
    fields = {
        "primary_for_goal": primary_for_goal,
        "status": status,
        "name": name,
        "category": category,
        "counting_type": counting_type,
        "value_settings.default_value": default_value,
        "value_settings.default_currency_code": default_currency_code,
        "value_settings.always_use_default_value": always_use_default_value,
        "attribution_model_settings.attribution_model": attribution_model,
        "click_through_lookback_window_days": click_through_lookback_window_days,
        "view_through_lookback_window_days": view_through_lookback_window_days,
    }
    forbidden = [
        key
        for key, value in fields.items()
        if value is not None and key not in row["mutable_fields"]
    ]
    if forbidden:
        raise ToolError(
            f"Imported {row['type']} action. Edit {', '.join(forbidden)} at the source. Only primary_for_goal and status are supported here."
        )
    b.update("conversion_action", row["resource_name"], fields, before=row)
    return b.run()


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_customer_conversion_goals(
    customer_id: str | int, login_customer_id: str | int | None = None
):
    """List account-default conversion goals by category and origin with their
    biddable flags.
    """
    return Session(customer_id, login_customer_id).rows(
        "customer_conversion_goal", _GOAL
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_customer_conversion_goal(
    customer_id: str | int,
    category: str,
    origin: str,
    biddable: bool,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Change the account-wide default for one existing category and origin
    pair, such as PURCHASE and WEBSITE. Affects campaigns using customer
    defaults.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    old = b.one(
        "customer_conversion_goal",
        _GOAL,
        [
            f"customer_conversion_goal.category = {quote(category.upper())}",
            f"customer_conversion_goal.origin = {quote(origin.upper())}",
        ],
    )
    b.update(
        "customer_conversion_goal",
        old["resource_name"],
        {"biddable": biddable},
        before=old,
    )
    return b.run()


def _config(s, campaign_id):
    campaign = s.rn("campaigns", campaign_id)
    return s.one(
        "conversion_goal_campaign_config",
        _CONFIG,
        [f"conversion_goal_campaign_config.campaign = {quote(campaign)}"],
    )


def _goals(s, campaign_id):
    campaign = s.rn("campaigns", campaign_id)
    rows = s.rows(
        "campaign_conversion_goal",
        _GOAL,
        [f"campaign_conversion_goal.campaign = {quote(campaign)}"],
    )
    return sorted(rows, key=lambda r: r["resource_name"])


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_campaign_conversion_goals(
    customer_id: str | int,
    campaign_id: str | int,
    login_customer_id: str | int | None = None,
):
    """Show one campaign's category and origin goals, goal_config_level
    (CUSTOMER or CAMPAIGN) and custom goal assignment.
    """
    s = Session(customer_id, login_customer_id)
    return {"goals": _goals(s, campaign_id), "config": _config(s, campaign_id)}


def _override(b, config):
    # Updating a CampaignConversionGoal switches the level implicitly.
    if config["goal_config_level"] != "CAMPAIGN":
        b.items.append(
            pac.ChangeItem(
                "UPDATE",
                "conversion_goal_campaign_config",
                config["resource_name"],
                "goal_config_level",
                "CAMPAIGN",
                config["goal_config_level"],
            )
        )


def _apply_goals(b, campaign_id, goals=None):
    rows = _goals(b, campaign_id)
    purchase_only = goals is None
    if purchase_only:
        if not any(row["category"] == "PURCHASE" for row in rows):
            raise ToolError(
                "No PURCHASE goal exists for this campaign. Configure a PURCHASE conversion action in the conversion account first."
            )
        goals = [
            dict(
                category=row["category"],
                origin=row["origin"],
                biddable=row["category"] == "PURCHASE",
            )
            for row in rows
        ]
    desired = {}
    for goal in goals:
        if (
            set(goal) != {"category", "origin", "biddable"}
            or type(goal["biddable"]) is not bool
        ):
            raise ToolError(
                "Each goal needs category, origin and a boolean biddable."
            )
        key = (str(goal["category"]).upper(), str(goal["origin"]).upper())
        if key in desired:
            raise ToolError(f"Duplicate goal {key}.")
        desired[key] = goal["biddable"]
    for row in rows:
        key = (row["category"], row["origin"])
        if key in desired:
            b.update(
                "campaign_conversion_goal",
                row["resource_name"],
                {"biddable": desired.pop(key)},
                before=row,
            )
    if desired or not b.operations:
        raise ToolError(
            f"Provide existing category/origin pairs. Unmatched goals: {list(desired)}"
        )
    config = _config(b, campaign_id)
    _override(b, config)
    if config["custom_conversion_goal"]:
        if purchase_only:
            _assign(b, config, "")
        else:
            b.items.append(
                pac.ChangeItem(
                    "UPDATE",
                    "conversion_goal_campaign_config",
                    config["resource_name"],
                    "Existing custom goal retained",
                    config["custom_conversion_goal"],
                )
            )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_campaign_conversion_goals(
    customer_id: str | int,
    campaign_id: str | int,
    goals: list[dict],
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Switch to campaign-specific bidding by editing selected goals. Each
    object needs category, origin and boolean biddable. Unlisted pairs
    and any assigned custom goal remain in place.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    return _apply_goals(
        Batch(customer_id, login_customer_id, validate_only, checksum),
        campaign_id,
        goals,
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_campaign_purchase_only_goals(
    customer_id: str | int,
    campaign_id: str | int,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Switch one campaign to campaign-specific goals. Enable all PURCHASE
    origins, disable all other pairs and unassign any custom goal.
    Requires an existing PURCHASE row. Review every change before
    confirming.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    return _apply_goals(
        Batch(customer_id, login_customer_id, validate_only, checksum),
        campaign_id,
    )


def _assign(b, config, rn):
    b.update(
        "conversion_goal_campaign_config",
        config["resource_name"],
        {"custom_conversion_goal": rn},
        before=config,
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def manage_custom_conversion_goals(
    customer_id: str | int,
    operation: str,
    custom_goal_id: str | int | None = None,
    name: str | None = None,
    conversion_action_ids: list[str] | None = None,
    campaign_id: str | int | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """CREATE a named goal with conversion_action_ids or UPDATE a
    custom_goal_id with a new name or complete action list. REMOVE an
    unlinked goal by ID. ASSIGN requires campaign_id and custom_goal_id.
    UNASSIGN clears the campaign's custom goal. Custom goals can bid on
    secondary actions.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    op = choice(operation, ("CREATE", "UPDATE", "REMOVE", "ASSIGN", "UNASSIGN"))
    resource = "custom_conversion_goal"
    if op in ("ASSIGN", "UNASSIGN", "REMOVE") and (
        name is not None or conversion_action_ids is not None
    ):
        raise ToolError(
            "Only CREATE and UPDATE accept name or conversion_action_ids."
        )
    if campaign_id is not None and op not in ("ASSIGN", "UNASSIGN"):
        raise ToolError(
            "Use a separate ASSIGN or UNASSIGN call for a campaign."
        )
    if op in ("ASSIGN", "UNASSIGN"):
        config = _config(b, campaign_id)
        previous = config["custom_conversion_goal"]
        if op == "UNASSIGN":
            if not previous or (
                custom_goal_id is not None
                and previous != b.rn("customConversionGoals", custom_goal_id)
            ):
                raise ToolError("No matching custom goal is assigned.")
            rn = ""
        else:
            rn = b.rn("customConversionGoals", custom_goal_id)
            if previous == rn:
                raise ToolError(f"Already assigned: {rn}")
            _override(b, config)
        _assign(b, config, rn)
    elif op == "REMOVE":
        b.remove(resource, b.rn("customConversionGoals", custom_goal_id))
    else:
        actions = None
        if conversion_action_ids is not None:
            actions = [
                b.rn("conversionActions", i)
                for i in validate_numeric_id_list(
                    conversion_action_ids, "conversion_action_ids"
                )
            ]
        data = present(name=name, conversion_actions=actions)
        if op == "CREATE":
            if not name or not name.strip() or not actions:
                raise ToolError(
                    "CREATE requires name and conversion_action_ids."
                )
            existing = b.rows(
                resource,
                ["resource_name", "name", "conversion_actions"],
                ["custom_conversion_goal.status != 'REMOVED'"],
            )
            for row in existing:
                if row["name"].casefold() == name.casefold() or set(
                    row["conversion_actions"]
                ) == set(actions):
                    raise ToolError(
                        f"Duplicate custom goal: {row['resource_name']}"
                    )
            b.create(resource, name, data)
        else:
            b.update(
                resource, b.rn("customConversionGoals", custom_goal_id), data
            )
    return b.run()

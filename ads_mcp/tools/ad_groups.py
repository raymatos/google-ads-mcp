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

"""Ad groups and device targeting."""

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from ads_mcp.tools._mutate_helpers import (
    Session,
    Batch,
    quote,
    choice,
    filters,
    Status,
    ChangeStatus,
    micros,
)

server = FastMCP("ad_groups")


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_ad_groups(
    customer_id: str | int,
    campaign_id: str | int | None = None,
    ad_group_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List current ad groups with campaign, status, type, CPC, target CPA/ROAS
    and tracking settings.
    """
    return Session(customer_id, login_customer_id).list_rows(
        "ad_group",
        [
            "resource_name",
            "campaign",
            "id",
            "name",
            "type",
            "status",
            "cpc_bid_micros",
            "target_cpa_micros",
            "target_roas",
            "tracking_url_template",
            "final_url_suffix",
        ],
        filters(campaign_id, ad_group_id),
        limit,
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def create_ad_group(
    customer_id: str | int,
    campaign_id: str | int,
    name: str,
    ad_group_type: str = "SEARCH_STANDARD",
    cpc_bid: float | None = None,
    status: Status = Status.PAUSED,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Create a PAUSED ad group in a campaign. Specify a compatible v26 type
    such as SEARCH_STANDARD or DISPLAY_STANDARD. CPC is in account
    currency.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    campaign = b.rn("campaigns", campaign_id)
    if not name.strip():
        raise ToolError("A nonempty ad group name is required.")
    b.unique(
        "ad_group",
        [
            *filters(campaign_id),
            f"ad_group.name = {quote(name)}",
            "ad_group.status != 'REMOVED'",
        ],
    )
    b.create(
        "ad_group",
        name,
        dict(
            campaign=campaign,
            name=name,
            type=ad_group_type,
            status=choice(status, Status.__members__),
            cpc_bid_micros=micros(cpc_bid),
        ),
    )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def update_ad_group(
    customer_id: str | int,
    ad_group_id: str | int,
    name: str | None = None,
    cpc_bid: float | None = None,
    target_cpa: float | None = None,
    target_roas: float | None = None,
    tracking_url_template: str | None = None,
    final_url_suffix: str | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Set only supplied fields. CPC and CPA are account currency amounts. ROAS
    is a ratio. Bids and overrides depend on campaign strategy.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    b.update(
        "ad_group",
        b.rn("adGroups", ad_group_id),
        dict(
            name=name,
            cpc_bid_micros=micros(cpc_bid),
            target_cpa_micros=micros(target_cpa),
            target_roas=target_roas,
            tracking_url_template=tracking_url_template,
            final_url_suffix=final_url_suffix,
        ),
    )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_ad_group_status(
    customer_id: str | int,
    ad_group_id: str | int,
    status: ChangeStatus,
    confirm_remove: bool = False,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Enable or pause an ad group. Permanent removal requires REMOVED and
    confirm_remove=true.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    return b.status(
        "ad_group", b.rn("adGroups", ad_group_id), status, confirm_remove
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def manage_ad_group_targeting(
    customer_id: str | int,
    ad_group_id: str | int,
    device: str | None = None,
    bid_modifier: float | None = None,
    audience_bid_only: bool | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Set a device multiplier (MOBILE, DESKTOP, TABLET or CONNECTED_TV, 0 to
    exclude or 0.1–10). Set audience_bid_only=true for Observation or
    false for Targeting. Other dimensions are preserved.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    group = b.rn("adGroups", ad_group_id)
    if device is not None or bid_modifier is not None:
        device = choice(device, ("MOBILE", "DESKTOP", "TABLET", "CONNECTED_TV"))
        if bid_modifier is None or (
            bid_modifier != 0 and not 0.1 <= bid_modifier <= 10
        ):
            raise ToolError("Use 0 or a device bid_modifier from 0.1 to 10.")
        rows = b.rows(
            "ad_group_bid_modifier",
            [
                "resource_name",
                "device.type",
                "bid_modifier",
                "bid_modifier_source",
            ],
            filters(ad_group_id=ad_group_id),
        )
        old = next((r for r in rows if r["device.type"] == device), None)
        if old and old["bid_modifier_source"] == "AD_GROUP":
            b.update(
                "ad_group_bid_modifier",
                old["resource_name"],
                {"bid_modifier": bid_modifier},
                before=old,
            )
        else:
            b.create(
                "ad_group_bid_modifier",
                group,
                {
                    "ad_group": group,
                    "device.type": device,
                    "bid_modifier": bid_modifier,
                },
            )
    if audience_bid_only is not None:
        key = "targeting_setting.target_restrictions"
        old = b.one("ad_group", [key], filters(ad_group_id=ad_group_id))
        restrictions = [
            r for r in old[key] if r.get("targeting_dimension") != "AUDIENCE"
        ]
        restrictions.append(
            dict(targeting_dimension="AUDIENCE", bid_only=audience_bid_only)
        )
        b.update("ad_group", group, {key: restrictions}, before=old)
    return b.run()

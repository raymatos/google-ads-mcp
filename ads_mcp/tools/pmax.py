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

"""Manage existing Performance Max asset groups."""

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from ads_mcp.tools._mutate_helpers import (
    Session,
    Batch,
    envelope,
    filters,
    ChangeStatus,
)
from ads_mcp.tools.asset_links import links, change_links

server = FastMCP("pmax")


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_asset_groups(
    customer_id: str | int,
    campaign_id: str | int | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List PMax asset groups with campaign, status, paths and landing URLs."""
    return Session(customer_id, login_customer_id).list_rows(
        "asset_group",
        [
            "resource_name",
            "id",
            "name",
            "campaign",
            "status",
            "path1",
            "path2",
            "final_urls",
        ],
        filters(campaign_id),
        limit,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_asset_group_assets(
    customer_id: str | int,
    asset_group_id: str | int,
    field_type: str | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List active and paused asset group links and their roles. Optionally
    filter by field type.
    """
    session = Session(customer_id, login_customer_id)
    rows = links(
        session,
        "asset_group",
        asset_group_id,
        field_type,
        limit,
    )
    return envelope(rows, session.metadata.request_id)


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def set_asset_group_status(
    customer_id: str | int,
    asset_group_id: str | int,
    status: ChangeStatus,
    confirm_remove: bool = False,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Pause or enable a PMax asset group. REMOVED requires
    confirm_remove=true.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    return b.status(
        "asset_group",
        b.rn("assetGroups", asset_group_id),
        status,
        confirm_remove,
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def update_asset_group(
    customer_id: str | int,
    asset_group_id: str | int,
    name: str | None = None,
    final_urls: list[str] | None = None,
    path1: str | None = None,
    path2: str | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Replace an existing PMax asset group's name, final URL list or display
    paths. Unspecified fields remain unchanged.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    b.update(
        "asset_group",
        b.rn("assetGroups", asset_group_id),
        dict(name=name, final_urls=final_urls, path1=path1, path2=path2),
    )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def link_asset_group_assets(
    customer_id: str | int,
    asset_group_id: str | int,
    asset_ids: list[str],
    field_type: str,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Attach assets in an existing group by numeric IDs and one role such as
    HEADLINE, DESCRIPTION or MARKETING_IMAGE. The group must retain all
    required assets.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    return change_links(
        Batch(customer_id, login_customer_id, validate_only, checksum),
        "asset_group",
        asset_group_id,
        asset_ids,
        field_type,
        False,
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def unlink_asset_group_assets(
    customer_id: str | int,
    asset_group_id: str | int,
    asset_ids: list[str],
    field_type: str,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Detach assets in an existing group by numeric IDs and one role such as
    HEADLINE, DESCRIPTION or MARKETING_IMAGE. The group must retain all
    required assets.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    return change_links(
        Batch(customer_id, login_customer_id, validate_only, checksum),
        "asset_group",
        asset_group_id,
        asset_ids,
        field_type,
        True,
    )

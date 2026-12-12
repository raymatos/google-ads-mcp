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

"""Existing asset inventory and links, including helpers shared with PMax."""

from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from ads_mcp.tools import assets_mcp as server
from ads_mcp.tools._criteria_helpers import validate_numeric_id_list
from ads_mcp.tools._mutate_helpers import (
    Session,
    Batch,
    choice,
    envelope,
    quote,
)

_LEVELS = ("CUSTOMER", "CAMPAIGN", "AD_GROUP")
_COLLECTIONS = {
    "campaign": "campaigns",
    "ad_group": "adGroups",
    "asset_group": "assetGroups",
}


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_assets(
    customer_id: str | int,
    asset_type: str | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List assets with IDs and text, sitelink, callout or snippet content.
    Filter by v26 type such as IMAGE, TEXT, SITELINK or YOUTUBE_VIDEO.
    """
    return Session(customer_id, login_customer_id).list_rows(
        "asset",
        [
            "resource_name",
            "id",
            "name",
            "type",
            "final_urls",
            "text_asset.text",
            "sitelink_asset.link_text",
            "callout_asset.callout_text",
            "structured_snippet_asset.header",
            "structured_snippet_asset.values",
        ],
        [f"asset.type = {quote(asset_type.upper())}"] if asset_type else [],
        limit,
    )


def links(session, parent, target_id, field_type, limit=None, assets=None):
    resource = parent + "_asset"
    fields = ["resource_name", "asset", "field_type", "status"]
    conditions = [f"{resource}.status != 'REMOVED'"]
    if parent != "customer":
        fields.append(parent)
        if target_id is not None:
            rn = session.rn(_COLLECTIONS[parent], target_id)
            conditions.append(f"{resource}.{parent} = {quote(rn)}")
    elif target_id is not None:
        raise ToolError("Omit target_id for CUSTOMER.")
    if field_type:
        conditions.append(
            f"{resource}.field_type = {quote(field_type.upper())}"
        )
    if assets:
        conditions.append(
            f"{resource}.asset IN ({', '.join(map(quote,assets))})"
        )
    return session.rows(resource, fields, conditions, limit)


def change_links(b, parent, target_id, asset_ids, field_type, remove):
    if parent != "customer" and target_id is None:
        raise ToolError("An ID for the target entity is required.")
    if not field_type.strip():
        raise ToolError("field_type is required.")
    assets = [
        b.rn("assets", value)
        for value in validate_numeric_id_list(asset_ids, "asset_ids")
    ]
    existing = {
        r["asset"]: r["resource_name"]
        for r in links(b, parent, target_id, field_type, assets=assets)
    }
    resource = parent + "_asset"
    for asset in assets:
        if remove:
            if asset not in existing:
                raise ToolError(f"Missing {field_type} link for {asset}.")
            b.remove(resource, existing[asset])
        else:
            if asset in existing:
                raise ToolError(f"Asset link already exists: {existing[asset]}")
            fields = {"asset": asset, "field_type": field_type.upper()}
            if parent != "customer":
                fields[parent] = b.rn(_COLLECTIONS[parent], target_id)
            b.create(resource, asset, fields)
    return b.run()


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_asset_links(
    customer_id: str | int,
    level: str,
    target_id: str | int | None = None,
    field_type: str | None = None,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List non-removed CUSTOMER, CAMPAIGN or AD_GROUP asset associations.
    Filter by field type and optionally the campaign or ad group ID.
    """
    session = Session(customer_id, login_customer_id)
    rows = links(
        session,
        choice(level, _LEVELS).lower(),
        target_id,
        field_type,
        limit,
    )
    return envelope(rows, session.metadata.request_id)


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def link_assets(
    customer_id: str | int,
    level: str,
    asset_ids: list[str],
    field_type: str,
    target_id: str | int | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Attach existing assets at CUSTOMER (omit target_id), CAMPAIGN or
    AD_GROUP (supply target_id). Specify one compatible field type such
    as SITELINK, CALLOUT, STRUCTURED_SNIPPET or AD_IMAGE per batch.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    return change_links(
        Batch(customer_id, login_customer_id, validate_only, checksum),
        choice(level, _LEVELS).lower(),
        target_id,
        asset_ids,
        field_type,
        False,
    )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def unlink_assets(
    customer_id: str | int,
    level: str,
    asset_ids: list[str],
    field_type: str,
    target_id: str | int | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Detach associations without deleting assets at CUSTOMER (omit
    target_id), CAMPAIGN or AD_GROUP (supply target_id). Specify one
    compatible field type such as SITELINK, CALLOUT, STRUCTURED_SNIPPET
    or AD_IMAGE per batch.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    return change_links(
        Batch(customer_id, login_customer_id, validate_only, checksum),
        choice(level, _LEVELS).lower(),
        target_id,
        asset_ids,
        field_type,
        True,
    )

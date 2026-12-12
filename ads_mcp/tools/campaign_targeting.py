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

"""Location, language and weekly schedule criteria."""

from fastmcp.exceptions import ToolError
from google.ads.googleads.errors import GoogleAdsException
from google.ads.googleads.v26.services.types.geo_target_constant_service import (
    SuggestGeoTargetConstantsRequest,
)
from mcp.types import ToolAnnotations

from ads_mcp import safety
from ads_mcp.tools.campaigns import server
from ads_mcp.tools._criteria_helpers import validate_numeric_id_list
from ads_mcp.tools._mutate_helpers import (
    Batch,
    Session,
    choice,
    envelope,
    filters,
    plain,
    present,
)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def search_geo_targets(
    customer_id: str | int,
    names: list[str],
    locale: str = "en",
    country_code: str | None = None,
    login_customer_id: str | int | None = None,
):
    """Suggest GeoTargetConstant IDs, canonical names, status and reach from
    place names. Optionally narrow by two-letter country code and
    locale.
    """
    session = Session(customer_id, login_customer_id)
    request = SuggestGeoTargetConstantsRequest(
        location_names={"names": names},
        locale=locale,
        country_code=country_code,
    )
    try:
        response = session.get_service(
            "GeoTargetConstantService"
        ).suggest_geo_target_constants(request=request)
        rows = [
            {
                "geo": plain(s.geo_target_constant),
                "reach": s.reach,
                "term": s.search_term,
            }
            for s in response.geo_target_constant_suggestions
        ]
        return envelope(rows, session.metadata.request_id)
    except GoogleAdsException as exc:
        raise ToolError(safety.format_error(exc)) from exc


def _criteria(b, campaign_id, operation, kind, values, negative=False):
    operation = choice(operation, ("ADD", "REMOVE"))
    path, prefix = {
        "LOCATION": ("location.geo_target_constant", "geoTargetConstants"),
        "LANGUAGE": ("language.language_constant", "languageConstants"),
    }[kind]
    campaign = b.rn("campaigns", campaign_id)
    existing = b.rows(
        "campaign_criterion",
        ["resource_name", path],
        [
            *filters(campaign_id),
            f"campaign_criterion.type = '{kind}'",
            f"campaign_criterion.negative = {str(negative).upper()}",
            "campaign_criterion.status != 'REMOVED'",
        ],
    )
    by_constant = {r[path]: r["resource_name"] for r in existing}
    for value in validate_numeric_id_list(values, "constant IDs"):
        constant = f"{prefix}/{value}"
        rn = by_constant.get(constant)
        if operation == "REMOVE":
            if not rn:
                raise ToolError(f"No matching criterion for {constant}.")
            b.remove("campaign_criterion", rn, constant)
        else:
            if rn:
                raise ToolError(f"Duplicate criterion already exists: {rn}")
            b.create(
                "campaign_criterion",
                constant,
                {"campaign": campaign, path: constant, "negative": negative},
            )


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def manage_campaign_geo_targets(
    customer_id: str | int,
    campaign_id: str | int,
    operation: str = "ADD",
    geo_target_ids: list[str] | None = None,
    negative: bool = False,
    positive_geo_target_type: str | None = None,
    negative_geo_target_type: str | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """ADD or REMOVE geo constant IDs as inclusions or, with negative=true,
    exclusions. Optionally update positive/negative geo modes (e.g.
    PRESENCE or positive PRESENCE_OR_INTEREST) with or without IDs.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    if geo_target_ids:
        _criteria(
            b, campaign_id, operation, "LOCATION", geo_target_ids, negative
        )
    if positive_geo_target_type or negative_geo_target_type:
        b.update(
            "campaign",
            b.rn("campaigns", campaign_id),
            {
                "geo_target_type_setting.positive_geo_target_type": positive_geo_target_type,
                "geo_target_type_setting.negative_geo_target_type": negative_geo_target_type,
            },
        )
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def manage_campaign_languages(
    customer_id: str | int,
    campaign_id: str | int,
    operation: str,
    language_ids: list[str],
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """ADD or REMOVE campaign languages by language constant IDs. Review the
    list before confirming.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    _criteria(b, campaign_id, operation, "LANGUAGE", language_ids)
    return b.run()


@server.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True)
)
def manage_campaign_ad_schedule(
    customer_id: str | int,
    campaign_id: str | int,
    operation: str,
    day_of_week: str,
    start_hour: int,
    end_hour: int,
    start_minute: int = 0,
    end_minute: int = 0,
    bid_modifier: float | None = None,
    login_customer_id: str | int | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """ADD or REMOVE an exact weekly interval in account time. Use MONDAY
    through SUNDAY, 24-hour clock, quarter hours and exclusive end
    (24:00 allowed). Optional bid multiplier applies on ADD.

    Propose with validate_only=true. Show change_items and wait for approval
    before retrying in live mode with the same inputs,
    validate_only=false and the checksum.
    """
    b = Batch(customer_id, login_customer_id, validate_only, checksum)
    operation = choice(operation, ("ADD", "REMOVE"))
    minutes = {0: "ZERO", 15: "FIFTEEN", 30: "THIRTY", 45: "FORTY_FIVE"}
    if (
        start_minute not in minutes
        or end_minute not in minutes
        or not 0
        <= start_hour * 60 + start_minute
        < end_hour * 60 + end_minute
        <= 1440
    ):
        raise ToolError(
            "Expected a same-day interval on quarter-hour boundaries."
        )
    schedule = {
        f"ad_schedule.{k}": v
        for k, v in dict(
            day_of_week=day_of_week.upper(),
            start_hour=start_hour,
            end_hour=end_hour,
            start_minute=minutes[start_minute],
            end_minute=minutes[end_minute],
        ).items()
    }
    rows = b.rows(
        "campaign_criterion",
        ["resource_name", *schedule],
        filters(campaign_id)
        + [
            "campaign_criterion.type = 'AD_SCHEDULE'",
            "campaign_criterion.status != 'REMOVED'",
        ],
    )
    rn = next(
        (
            r["resource_name"]
            for r in rows
            if all(r[k] == v for k, v in schedule.items())
        ),
        None,
    )
    if operation == "ADD":
        if rn:
            raise ToolError(f"Schedule already exists: {rn}")
        b.create(
            "campaign_criterion",
            day_of_week,
            {
                **schedule,
                **present(
                    campaign=b.rn("campaigns", campaign_id),
                    bid_modifier=bid_modifier,
                ),
            },
        )
    elif rn:
        b.remove("campaign_criterion", rn, str(schedule))
    else:
        raise ToolError("Schedule interval was not found.")
    return b.run()

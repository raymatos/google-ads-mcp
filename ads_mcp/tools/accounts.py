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

"""Account information and non-committing access checks."""

from uuid import uuid4
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token
from google.ads.googleads.errors import GoogleAdsException
from google.ads.googleads.v26.services.types.google_ads_service import (
    MutateGoogleAdsRequest,
)
from mcp.types import ToolAnnotations

from ads_mcp import safety, utils
from ads_mcp.tools._mutate_helpers import Session, envelope, quote

server = FastMCP("accounts")


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_account_details(
    customer_id: str | int, login_customer_id: str | int | None = None
):
    """Read customer name, currency, time zone, manager and test flags,
    auto-tagging, tracking and conversion ownership, and current status.
    """
    return Session(customer_id, login_customer_id).list_rows(
        "customer",
        [
            "id",
            "descriptive_name",
            "currency_code",
            "time_zone",
            "manager",
            "test_account",
            "auto_tagging_enabled",
            "tracking_url_template",
            "final_url_suffix",
            "status",
            "conversion_tracking_setting.conversion_tracking_id",
            "conversion_tracking_setting.cross_account_conversion_tracking_id",
            "conversion_tracking_setting.conversion_tracking_status",
            "conversion_tracking_setting.google_ads_conversion_customer",
            "conversion_tracking_setting.accepted_customer_data_terms",
        ],
        limit=1,
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_client_accounts(
    customer_id: str | int,
    limit: int = 1000,
    login_customer_id: str | int | None = None,
):
    """List the manager hierarchy with client IDs, names, status and depth.
    Level zero is the manager itself, one is a direct child.
    """
    return Session(customer_id, login_customer_id).list_rows(
        "customer_client",
        [
            "client_customer",
            "id",
            "descriptive_name",
            "manager",
            "level",
            "hidden",
            "test_account",
            "currency_code",
            "time_zone",
            "status",
        ],
        limit=limit,
    )


def _identity(client):
    token = get_access_token()
    if token:
        return (token.claims or {}).get("email")
    credentials = client.credentials
    for key in ("service_account_email", "account"):
        email = getattr(credentials, key, None)
        if isinstance(email, str) and "@" in email:
            return email
    return None


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def check_account_access(
    customer_id: str | int, login_customer_id: str | int | None = None
):
    """Test the configured login route and direct access. Report read access,
    manager flag, role when the credential email matches
    customer_user_access, and a validate-only label creation probe per
    route. Without a credential email, account_user_roles lists visible
    user IDs and roles without identifying the caller. The write probe
    (validate_only_succeeded) is the authoritative write-permission check.
    No changes are submitted. Account restrictions can also block the probe.
    """
    manager = utils.get_login_customer_id(login_customer_id)
    results = []
    request_id = None
    for login in ([manager, None] if manager else [None]):
        # An empty explicit login bypasses the optional manager environment default.
        s = Session(customer_id, login if login or not manager else "")
        result = dict(
            login_customer_id=login,
            route="manager" if login else "direct",
            read_access=False,
            access_role=None,
            validate_only_succeeded=None,
        )
        results.append(result)
        try:
            result.update(s.one("customer", ["manager"]), read_access=True)
            request_id = request_id or s.metadata.request_id
        except ToolError as exc:
            result["read_error"] = str(exc)
            continue
        email = _identity(s.client)
        if email:
            try:
                roles = s.rows(
                    "customer_user_access",
                    ["access_role"],
                    [f"customer_user_access.email_address = {quote(email)}"],
                    1,
                )
                if roles:
                    result["access_role"] = roles[0]["access_role"]
                else:
                    result["role_error"] = (
                        "No direct role found for the authenticated email."
                    )
            except ToolError as exc:
                result["role_error"] = str(exc)
        else:
            result["role_error"] = (
                "Credentials do not expose an authenticated email."
            )
            try:
                result["account_user_roles"] = s.rows(
                    "customer_user_access", ["user_id", "access_role"]
                )
            except ToolError as exc:
                result["account_user_roles_error"] = str(exc)
        request = MutateGoogleAdsRequest(
            customer_id=s.cid,
            validate_only=True,
            mutate_operations=[
                {
                    "label_operation": {
                        "create": {
                            "name": f"MCP permission check {uuid4().hex}"
                        }
                    }
                }
            ],
        )
        try:
            s.service.mutate(request=request)
            result["validate_only_succeeded"] = True
        except GoogleAdsException as exc:
            result.update(
                validate_only_succeeded=False,
                write_error=safety.format_error(exc),
            )
    return envelope(results, request_id)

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

"""Shared v26 search, display and atomic mutation support."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from enum import Enum
from functools import cached_property
import json

from fastmcp.exceptions import ToolError
from google.ads.googleads.errors import GoogleAdsException
from google.ads.googleads.v26.services.types.google_ads_service import (
    MutateGoogleAdsRequest,
    MutateOperation,
    MutateOperationResponse,
)
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import Message
import grpc
import proto

from ads_mcp import propose_and_confirm as pac, safety, utils
from ads_mcp.mcp_header_interceptor import MCPHeaderInterceptor
from ads_mcp.tools._criteria_helpers import validate_numeric_id


class Status(str, Enum):
    PAUSED = "PAUSED"
    ENABLED = "ENABLED"


class ChangeStatus(str, Enum):
    PAUSED = "PAUSED"
    ENABLED = "ENABLED"
    REMOVED = "REMOVED"


def choice(value, allowed):
    name = (value.value if isinstance(value, Enum) else str(value)).upper()
    if name not in allowed:
        raise ToolError(
            f"Invalid value {value!r}. Choose from {', '.join(allowed)}."
        )
    return name


def micros(amount: int | float | Decimal | None) -> int | None:
    """Convert currency units exactly. Reject out-of-range int64 amounts."""
    if amount is None:
        return None
    try:
        number = Decimal(str(amount))
        if number.is_finite() and 0 <= number <= Decimal(
            "9223372036854.775807"
        ):
            result = int(number * 1000000)
            if Decimal(result).scaleb(-6) == number:
                return result
    except InvalidOperation:
        pass
    raise ToolError(
        "Expected a finite non-negative currency amount with at most six decimal places in int64 micros range."
    )


def units(value: int | str) -> float:
    return float(Decimal(str(value)).scaleb(-6))


def display(fields: Mapping) -> dict:
    """Keep raw micros alongside currency amounts, including nested bids."""
    result = {}
    for key, value in fields.items():
        if isinstance(value, Mapping):
            value = display(value)
        if (
            key.endswith("_micros")
            and not key.endswith("fraction_micros")
            and value is not None
        ):
            result[key[:-7]] = units(value)
        result[key] = value
    return result


def numeric(value):
    return validate_numeric_id(value, "id")


def quote(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def present(**values):
    return {k: v for k, v in values.items() if v is not None}


def filters(campaign_id=None, ad_group_id=None):
    return [
        f"{key}.id = {numeric(value)}"
        for key, value in (("campaign", campaign_id), ("ad_group", ad_group_id))
        if value is not None
    ]


def envelope(rows, request_id):
    """Keep request metadata even when a read returns no rows."""
    return {"request_id": request_id, "row_count": len(rows), "rows": rows}


def no_op(detail=""):
    return json.dumps(
        {
            "status": "NO_OP",
            "message": "Already in the requested state, nothing to do."
            + (f" {detail}" if detail else ""),
            "change_items": [],
        }
    )


def plain(value):
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, proto.Message):
        value = type(value).pb(value)
    if isinstance(value, Message):
        return MessageToDict(value, preserving_proto_field_name=True)
    if isinstance(value, Mapping):
        return {k: plain(v) for k, v in value.items()}
    if not isinstance(value, (str, bytes)) and hasattr(value, "__iter__"):
        return [plain(v) for v in value]
    return value


def field(row, path):
    for key in path.split("."):
        if key == "type":
            key = "type_"
        row = getattr(row, key)
    return plain(row)


def nested(fields: Mapping) -> dict:
    """Turn leaf mask paths into the corresponding proto-plus input."""
    data = {}
    for path, value in fields.items():
        if value is None:
            continue
        *parents, key = path.split(".")
        current = data
        for parent in parents:
            current = current.setdefault(parent, {})
        current[key] = value
    return data


def tracking(template, suffix, parameters):
    if parameters is not None and any(
        set(p) != {"key", "value"}
        or not all(isinstance(v, str) and v for v in p.values())
        for p in parameters
    ):
        raise ToolError(
            "Each URL custom parameter needs a nonempty string key and value."
        )
    return present(
        tracking_url_template=template,
        final_url_suffix=suffix,
        url_custom_parameters=parameters,
    )


class _RequestID(grpc.UnaryUnaryClientInterceptor):
    """The unary GAPIC result omits request-id, which gRPC exposes in trailers."""

    request_id = None

    def intercept_unary_unary(self, continuation, client_call_details, request):
        call = continuation(client_call_details, request)
        self.request_id = dict(call.trailing_metadata() or ()).get("request-id")
        return call


class Session:
    """A single invocation. Keep request metadata and clients local to it."""

    def __init__(self, customer_id, login_customer_id):
        self.cid = utils.clean_customer_id(customer_id)
        if not self.cid:
            raise ToolError("customer_id must contain digits.")
        self.login = login_customer_id
        self.metadata = _RequestID()

    @cached_property
    def client(self):
        return utils.get_googleads_client(login_customer_id=self.login)

    @cached_property
    def service(self):
        return self.get_service("GoogleAdsService")

    def get_service(self, name):
        return self.client.get_service(
            name,
            version="v26",
            interceptors=[MCPHeaderInterceptor(), self.metadata],
        )

    def rn(self, collection, *ids):
        return f"customers/{self.cid}/{collection}/" + "~".join(
            numeric(i) for i in ids
        )

    def search(
        self, resource, fields, conditions=(), limit=None, order=None
    ) -> list[dict]:
        """Select a fixed list of fields. Callers validate IDs and quote literals."""
        # Each condition starts with a field path. GAQL requires referenced
        # resource fields in SELECT, but selecting segments.date splits totals.
        selected = list(fields)
        for condition in conditions:
            path = condition.partition(" ")[0]
            owner = path.partition(".")[0]
            if (
                owner not in (resource, "segments", "metrics")
                and path not in selected
            ):
                selected.append(path)
        query = f"SELECT {', '.join(selected)} FROM {resource}"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        if order:
            query += " ORDER BY " + order
        if limit is not None:
            if type(limit) is not int or limit < 1:
                raise ToolError("limit must be a positive integer.")
            query += f" LIMIT {limit}"
        try:
            rows = self.service.search(customer_id=self.cid, query=query)
            return [
                display({key: field(row, key) for key in fields})
                for row in rows
            ]
        except GoogleAdsException as exc:
            raise ToolError(safety.format_error(exc)) from exc

    def rows(self, resource, fields, conditions=(), limit=None) -> list[dict]:
        """Select fields relative to one GAQL resource."""
        prefix = resource + "."
        rows = self.search(
            resource, [prefix + k for k in fields], conditions, limit
        )
        return [{k.removeprefix(prefix): v for k, v in r.items()} for r in rows]

    def list_rows(self, resource, fields, conditions=(), limit=None) -> dict:
        rows = self.rows(resource, fields, conditions, limit)
        return envelope(rows, self.metadata.request_id)

    def one(self, resource, fields, conditions=()) -> dict:
        rows = self.rows(resource, fields, conditions, 2)
        if len(rows) != 1:
            raise ToolError(
                f"Expected one matching {resource}, found {len(rows)}."
            )
        return rows[0]

    def unique(self, resource, conditions):
        rows = self.rows(resource, ["resource_name"], conditions, 1)
        if rows:
            raise ToolError(
                f"Duplicate {resource} already exists: {rows[0]['resource_name']}"
            )


class Batch(Session):
    """Construct one atomic request and bind the review (including old values) to it."""

    def __init__(self, customer_id, login_customer_id, validate_only, checksum):
        safety.check_mutation(validate_only)
        super().__init__(customer_id, login_customer_id)
        self.validate_only = validate_only
        self.checksum = checksum
        self.operations: list[MutateOperation] = []
        self.items: list[pac.ChangeItem] = []

    def _append(self, resource, **op):
        try:
            self.operations.append(
                MutateOperation({resource + "_operation": op})
            )
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise ToolError(f"Invalid {resource} operation: {exc}") from exc

    def create(self, resource, key, fields):
        data = nested(fields)
        self._append(resource, create=data)
        self.items.extend(
            pac.build_change_items("CREATE", resource, key, display(data))
        )

    def update(self, resource, rn, fields, *, before=None, mask=None):
        fields = {k: v for k, v in fields.items() if v is not None}
        if not fields:
            raise ToolError("Provide at least one field to update.")
        if before is None:
            before = self.one(
                resource, fields, [f"{resource}.resource_name = {quote(rn)}"]
            )
        self._append(
            resource,
            update={"resource_name": rn, **nested(fields)},
            update_mask={"paths": mask or list(fields)},
        )
        originals = {
            k: ("(unset)" if v in ("", None) else v)
            for k, v in display(before).items()
        }
        self.items.extend(
            pac.build_change_items(
                "UPDATE", resource, rn, display(fields), originals
            )
        )

    def remove(self, resource, rn, description=None):
        self._append(resource, remove=rn)
        self.items.append(
            pac.ChangeItem(
                "REMOVE", resource, rn, "resource", "REMOVED", description or rn
            )
        )

    def status(self, resource, rn, status, confirm_remove):
        status = choice(status, ChangeStatus.__members__)
        if status == "REMOVED" and not confirm_remove:
            raise ToolError("REMOVED requires confirm_remove=True.")
        old = self.one(
            resource, ["status"], [f"{resource}.resource_name = {quote(rn)}"]
        )
        if old["status"] == status:
            return no_op(f"Current status is {status}.")
        if status == "REMOVED":
            self.remove(resource, rn)
        else:
            self.update(resource, rn, {"status": status}, before=old)
        return self.run()

    def run(self) -> str:
        if not self.operations:
            raise ToolError("No operations requested.")
        request = MutateGoogleAdsRequest(
            customer_id=self.cid,
            mutate_operations=self.operations,
            validate_only=self.validate_only,
        )
        result = {}

        def execute():
            self.metadata.request_id = None
            response = self.service.mutate(request=request)
            rid = getattr(response, "request_id", None)
            if not isinstance(rid, str):
                rid = self.metadata.request_id
            if rid:
                result["request_id"] = rid
            if not self.validate_only:
                names = []
                for item in response.mutate_operation_responses:
                    key = MutateOperationResponse.pb(item).WhichOneof(
                        "response"
                    )
                    names.append(getattr(item, key).resource_name)
                result.update(status="COMMITTED", resource_names=names)
            return json.dumps(result)

        payload = {
            "operations": self.operations,
            "review": [item.to_dict() for item in self.items],
        }
        response = pac.propose_and_confirm(
            customer_id=self.cid,
            validate_only=self.validate_only,
            checksum=self.checksum,
            operation_payload=payload,
            change_items=self.items,
            validate_fn=execute,
            commit_fn=execute,
        )
        if self.validate_only and result:
            return json.dumps({**json.loads(response), **result}, indent=2)
        return response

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

"""Process-wide mutation policy and detailed v26 errors."""

import os
from fastmcp.exceptions import ToolError
import proto
from ads_mcp import utils

MODE_ENV = "GOOGLE_ADS_MCP_MUTATION_MODE"


def mutation_mode() -> str:
    mode = os.environ.get(MODE_ENV, "validate_only")
    if mode not in ("read_only", "validate_only", "live"):
        raise ValueError(
            f"Invalid {MODE_ENV}={mode!r}. Expected read_only, validate_only or live."
        )
    return mode


def check_mutation(validate_only: bool) -> None:
    mode = mutation_mode()
    if not validate_only and mode != "live":
        raise ToolError(
            f"Live changes require {MODE_ENV}=live. No changes made."
        )
    if mode == "read_only":
        raise ToolError(f"Mutations disabled by {MODE_ENV}=read_only.")


def format_error(exc) -> str:
    """Keep the upstream request ID and messages, adding codes and paths."""
    lines = [utils.format_google_ads_error(exc)]
    for error in exc.failure.errors:
        if isinstance(error, proto.Message):
            error = type(error).pb(error)
        codes = []
        for field, value in error.error_code.ListFields():
            if field.enum_type:
                code = field.enum_type.values_by_number.get(value)
                codes.append(f"{field.name}.{code.name if code else value}")
        path = ".".join(
            elem.field_name
            + (f"[{elem.index}]" if elem.HasField("index") else "")
            for elem in error.location.field_path_elements
        )
        if codes or path:
            lines.append(
                f"{', '.join(codes) or 'UNKNOWN'} at {path or 'request'}: {error.message}"
            )
    return "\n".join(lines)

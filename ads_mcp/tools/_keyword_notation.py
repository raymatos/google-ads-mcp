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

"""Parse the Google Ads keyword editor notation for either polarity."""

from enum import Enum
from fastmcp.exceptions import ToolError


def normalize_keyword(text, match_type=None):
    if not isinstance(text, str) or not text.strip():
        raise ToolError("Keyword text must be a non-empty string.")
    text = text.strip()
    if isinstance(match_type, Enum):
        match_type = match_type.value
    match_type = (
        str(match_type).strip().upper() if match_type is not None else None
    )
    for left, right, kind in [("[", "]", "EXACT"), ('"', '"', "PHRASE")]:
        if text.startswith(left) or text.endswith(right):
            if not (
                text.startswith(left)
                and text.endswith(right)
                and text[1:-1].strip()
            ):
                raise ToolError("Malformed keyword notation.")
            if match_type and match_type != kind:
                raise ToolError(
                    f"Keyword notation conflicts with match_type. Expected {kind}."
                )
            return text[1:-1].strip(), kind
    if match_type not in ("BROAD", "EXACT", "PHRASE"):
        raise ToolError(
            "Invalid match_type. Specify EXACT, PHRASE or BROAD for plain text."
        )
    return text, match_type

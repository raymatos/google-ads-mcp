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

"""No credentials or transport. Exercise real v26 messages against a mock service."""

from unittest import TestCase
from unittest.mock import create_autospec, patch

from google.ads.googleads.v26.services.services.google_ads_service import (
    GoogleAdsServiceClient,
)
from google.ads.googleads.v26.services.types.google_ads_service import (
    MutateGoogleAdsResponse,
)

CUSTOMER_ID = "1234567890"
ROOT = f"customers/{CUSTOMER_ID}"


class AdsTest(TestCase):
    def setUp(self):
        self.get_client = self.enterContext(
            patch("ads_mcp.utils.get_googleads_client")
        )
        self.client = self.get_client.return_value
        self.service = create_autospec(GoogleAdsServiceClient, instance=True)
        self.client.get_service.return_value = self.service
        self.service.search.return_value = []
        self.service.mutate.return_value = MutateGoogleAdsResponse()
        self.enterContext(
            patch.dict(
                "os.environ", GOOGLE_ADS_MCP_MUTATION_MODE="validate_only"
            )
        )

    @property
    def request(self):
        return self.service.mutate.call_args.kwargs["request"]

    @property
    def operations(self):
        return self.request.mutate_operations

    @property
    def query(self):
        return self.service.search.call_args.kwargs["query"]

    def search_responses(self, *responses):
        """Simulate the request ID interceptor for successive search calls."""
        replies = iter(responses)

        def search(**kwargs):
            request_id, rows = next(replies)
            capture = self.client.get_service.call_args.kwargs["interceptors"][
                -1
            ]
            capture.request_id = request_id
            return rows

        self.service.search.side_effect = search

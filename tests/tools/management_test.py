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

"""Safety, creation defaults, identity checks and masked updates."""

import json
import os
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from google.ads.googleads.errors import GoogleAdsException
from google.ads.googleads.v26.errors.types.errors import GoogleAdsFailure
from google.ads.googleads.v26.services.types.google_ads_service import (
    GoogleAdsRow as Row,
    MutateGoogleAdsResponse,
)

from ads_mcp import coordinator, safety
from ads_mcp.tools import (
    ad_groups,
    ads,
    asset_links,
    campaign_targeting,
    campaigns,
    keywords,
    labels,
    negative_keywords,
    pmax,
    upload_video,
)
from ads_mcp.tools._mutate_helpers import micros, units
from ads_mcp.tools._keyword_notation import normalize_keyword
from tests.tools._i9_test_case import AdsTest, CUSTOMER_ID, ROOT

RSA = dict(
    ad_group_id=1,
    headlines=["one", "two", "three"],
    descriptions=["first", "second"],
    final_urls=["https://example.org"],
)


class SafetyTest(unittest.IsolatedAsyncioTestCase):
    @patch.dict(os.environ, GOOGLE_ADS_MCP_MUTATION_MODE="read_only")
    async def test_read_only_excludes_upstream_and_new_writes(self):
        parent = FastMCP("reads")
        coordinator.initialize_and_mount_tools(parent)
        tools = await parent.list_tools()
        names = {t.name for t in tools}
        self.assertIn("campaigns_list_campaigns", names)
        self.assertIn("search_search", names)
        self.assertNotIn("labels_manage_labels", names)
        self.assertNotIn("assets_upload_video_asset", names)
        self.assertTrue(all(t.annotations.read_only_hint for t in tools))
        self.assertIn(
            "labels_manage_labels",
            {t.name for t in await coordinator.mcp.list_tools()},
        )

    @patch.dict(os.environ, GOOGLE_ADS_MCP_MUTATION_MODE="typo")
    async def test_bad_startup_mode(self):
        with self.assertRaisesRegex(ValueError, safety.MODE_ENV):
            coordinator.initialize_and_mount_tools(FastMCP("invalid"))

    @patch.dict(os.environ)
    @patch("ads_mcp.utils.get_googleads_client")
    async def test_default_denies_before_any_access(self, client):
        os.environ.pop(safety.MODE_ENV, None)
        self.assertEqual(safety.mutation_mode(), "validate_only")
        with self.assertRaisesRegex(ToolError, "MUTATION_MODE=live"):
            labels.manage_labels(
                CUSTOMER_ID, "CREATE", name="x", validate_only=False
            )
        with self.assertRaisesRegex(ToolError, "MUTATION_MODE=live"):
            await upload_video.upload_video_asset(
                CUSTOMER_ID, "x", "y", "missing.mp4", validate_only=False
            )
        with self.assertRaisesRegex(ToolError, "MUTATION_MODE=live"):
            campaigns.update_campaign(
                CUSTOMER_ID, 1, name="x", validate_only=False
            )
        client.assert_not_called()


class ManagementTest(AdsTest):
    def test_money(self):
        for value, expected in [
            (0, 0),
            (1.25, 1250000),
            (0.29, 290000),
            (0.000001, 1),
            (Decimal("1.000001"), 1000001),
        ]:
            self.assertEqual(micros(value), expected)
            self.assertEqual(units(expected), float(value))
        for value in (
            -1,
            1e-7,
            float("nan"),
            float("inf"),
            True,
            10**14,
            Decimal("1.0000000000000000000000000000000000001"),
        ):
            with self.subTest(value=value), self.assertRaises(ToolError):
                micros(value)

    def test_keyword_notation_and_negatives(self):
        self.assertEqual(normalize_keyword(" [foo] "), ("foo", "EXACT"))
        self.assertEqual(normalize_keyword('"bar"'), ("bar", "PHRASE"))
        self.assertEqual(normalize_keyword("foo", "broad"), ("foo", "BROAD"))
        self.assertEqual(
            negative_keywords._normalize_keywords([{"text": "[foo]"}]),
            [{"text": "foo", "match_type": "EXACT"}],
        )
        for text in ("[foo", "[]", '"bar"'):
            with self.assertRaises(ToolError):
                normalize_keyword(text, "BROAD")

    def test_campaign_atomic_creation(self):
        campaigns.create_campaign(
            "123-456-7890",
            "Launch",
            daily_budget=30,
            geo_target_ids=["1"],
            language_ids=["2"],
            start_date="2027-01-02",
            end_date="2027-01-03",
            contains_eu_political_advertising=False,
        )
        self.assertEqual(self.request.customer_id, CUSTOMER_ID)
        self.assertTrue(self.request.validate_only)
        budget, campaign, location, language = self.operations
        create = campaign.campaign_operation.create
        self.assertEqual(create.status.name, "PAUSED")
        self.assertTrue(create.network_settings.target_google_search)
        self.assertFalse(create.network_settings.target_search_network)
        self.assertEqual(create.start_date_time, "2027-01-02 00:00:00")
        self.assertEqual(create.end_date_time, "2027-01-03 23:59:59")
        self.assertEqual(
            create.campaign_budget,
            budget.campaign_budget_operation.create.resource_name,
        )
        self.assertEqual(
            budget.campaign_budget_operation.create.amount_micros, 30000000
        )
        for criterion in (location, language):
            self.assertEqual(
                criterion.campaign_criterion_operation.create.campaign,
                create.resource_name,
            )

    def test_other_paused_creates(self):
        ad_groups.create_ad_group(CUSTOMER_ID, 1, "Group", cpc_bid=1.25)
        group = self.operations[0].ad_group_operation.create
        self.assertEqual(group.status.name, "PAUSED")
        self.assertEqual(group.cpc_bid_micros, 1250000)
        keywords.add_keywords(
            CUSTOMER_ID, 1, [{"text": "[one]"}, {"text": '"two"'}]
        )
        for op in self.operations:
            self.assertEqual(
                op.ad_group_criterion_operation.create.status.name, "PAUSED"
            )
        ads.create_responsive_search_ad(
            CUSTOMER_ID, **RSA, headline_pins=["HEADLINE_1", "", ""]
        )
        create = self.operations[0].ad_group_ad_operation.create
        self.assertEqual(create.status.name, "PAUSED")
        self.assertEqual(
            create.ad.responsive_search_ad.headlines[0].pinned_field.name,
            "HEADLINE_1",
        )

    def test_duplicate_campaign_and_budget(self):
        for key in ("campaign", "campaign_budget"):
            rn = ROOT + "/existing/1"
            self.service.search.side_effect = (
                [[]] if key == "campaign_budget" else []
            ) + [[Row({key: {"resource_name": rn}})]]
            with self.assertRaisesRegex(ToolError, rn):
                campaigns.create_campaign(
                    CUSTOMER_ID, "O'Neil", daily_budget=30
                )
            self.assertIn("O\\'Neil", self.query)
        self.service.mutate.assert_not_called()

    def test_duplicate_group_and_keyword(self):
        self.service.search.return_value = [
            Row(
                ad_group={"resource_name": "existing-group"},
                ad_group_criterion={
                    "resource_name": "existing-keyword",
                    "keyword": {"text": "ONE", "match_type": "EXACT"},
                },
            )
        ]
        with self.assertRaisesRegex(ToolError, "existing-group"):
            ad_groups.create_ad_group(CUSTOMER_ID, 1, "group")
        with self.assertRaisesRegex(ToolError, "existing-keyword"):
            keywords.add_keywords(CUSTOMER_ID, 1, [{"text": "[one]"}])
        self.service.mutate.assert_not_called()

    def test_rsa_limits(self):
        for key, values in [
            ("headlines", ["x"] * 2),
            ("headlines", ["x"] * 16),
            ("headlines", ["x" * 31] * 3),
            ("descriptions", ["x"]),
            ("descriptions", ["x"] * 5),
            ("descriptions", ["x" * 91] * 2),
        ]:
            with self.subTest(key=key), self.assertRaisesRegex(ToolError, key):
                ads.create_responsive_search_ad(
                    CUSTOMER_ID, **{**RSA, key: values}
                )
        self.service.mutate.assert_not_called()
        ads.create_responsive_search_ad(
            CUSTOMER_ID,
            **{
                **RSA,
                "headlines": ["h" * 30] * 15,
                "descriptions": ["d" * 90] * 4,
            },
        )

    def test_rsa_update_uses_ad_operation(self):
        self.service.search.return_value = [
            Row(
                ad_group_ad={
                    "ad": {
                        "responsive_search_ad": {"headlines": [{"text": "old"}]}
                    }
                }
            )
        ]
        proposal = json.loads(
            ads.update_responsive_search_ad(
                CUSTOMER_ID, 12, headlines=RSA["headlines"]
            )
        )
        op = self.operations[0].ad_operation
        self.assertEqual(
            list(op.update_mask.paths), ["responsive_search_ad.headlines"]
        )
        self.assertIn(
            "old", proposal["change_items"][0]["original_value_readable"]
        )

    def test_budget_review_and_sharing(self):
        self.service.search.side_effect = [
            [Row(campaign_budget={"amount_micros": 1500000})],
            [
                Row(campaign={"id": 1, "name": "first"}),
                Row(campaign={"id": 2, "name": "other"}),
            ],
        ]
        data = json.loads(
            campaigns.update_campaign_budget(
                CUSTOMER_ID, budget_id=4, daily_budget=2.75
            )
        )
        entries = {i["field_readable"]: i for i in data["change_items"]}
        self.assertEqual(entries["amount"]["original_value_readable"], "1.5")
        self.assertEqual(entries["amount_micros"]["value_readable"], "2750000")
        self.assertIn(
            "other (2)", entries["Warning: shared budget"]["value_readable"]
        )
        self.assertTrue(self.request.validate_only)

    def test_matching_budget_skips_mutate_and_shared_lookup(self):
        self.service.search.return_value = [
            Row(
                campaign_budget={
                    "amount_micros": 2500001,
                    "delivery_method": "STANDARD",
                }
            )
        ]
        for changes in (
            dict(daily_budget=2.500001),
            dict(delivery_method="STANDARD"),
            dict(daily_budget=2.500001, delivery_method="STANDARD"),
        ):
            result = json.loads(
                campaigns.update_campaign_budget(
                    CUSTOMER_ID, budget_id=4, **changes
                )
            )
            self.assertEqual(result["status"], "NO_OP")
            self.assertIn("2.500001", result["message"])
            self.assertEqual(result["change_items"], [])
        self.assertEqual(self.service.search.call_count, 3)
        self.service.mutate.assert_not_called()

    def test_budget_only_updates_changed_fields(self):
        self.service.search.side_effect = [
            [Row(campaign={"campaign_budget": ROOT + "/campaignBudgets/4"})],
            [
                Row(
                    campaign_budget={
                        "amount_micros": 2500000,
                        "delivery_method": "STANDARD",
                    }
                )
            ],
            [],
        ]
        data = json.loads(
            campaigns.update_campaign_budget(
                CUSTOMER_ID,
                campaign_id=2,
                daily_budget=3,
                delivery_method="STANDARD",
            )
        )
        self.assertEqual(
            list(
                self.operations[0].campaign_budget_operation.update_mask.paths
            ),
            ["amount_micros"],
        )
        self.assertNotIn("delivery_method", str(data["change_items"]))

    def test_commit_rechecks_review_and_returns_resource_and_request_id(self):
        rn = ROOT + "/campaigns/1"
        self.service.search.return_value = [Row(campaign={"name": "old"})]
        self.service.mutate.return_value = MutateGoogleAdsResponse(
            mutate_operation_responses=[
                {"campaign_result": {"resource_name": rn}}
            ]
        )

        def mutate(request):
            capture = self.client.get_service.call_args.kwargs["interceptors"][
                -1
            ]
            call = MagicMock()
            call.trailing_metadata.return_value = [
                ("request-id", "dry" if request.validate_only else "live")
            ]
            capture.intercept_unary_unary(lambda *args: call, None, request)
            return self.service.mutate.return_value

        self.service.mutate.side_effect = mutate
        proposal = json.loads(
            campaigns.update_campaign(CUSTOMER_ID, 1, name="new")
        )
        self.assertEqual(proposal["request_id"], "dry")
        args = dict(
            name="new", validate_only=False, checksum=proposal["checksum"]
        )
        with self.assertRaisesRegex(ToolError, "MUTATION_MODE=live"):
            campaigns.update_campaign(CUSTOMER_ID, 1, **args)
        with patch.dict(os.environ, GOOGLE_ADS_MCP_MUTATION_MODE="live"):
            self.service.search.return_value = [
                Row(campaign={"name": "changed"})
            ]
            with self.assertRaisesRegex(ToolError, "mismatched"):
                campaigns.update_campaign(CUSTOMER_ID, 1, **args)
            self.service.search.return_value = [Row(campaign={"name": "old"})]
            result = json.loads(
                campaigns.update_campaign(CUSTOMER_ID, 1, **args)
            )
        self.assertEqual(self.service.mutate.call_count, 2)
        self.assertFalse(self.request.validate_only)
        self.assertEqual(result["resource_names"], [rn])
        self.assertEqual(result["request_id"], "live")

    def test_bidding_masks(self):
        self.service.search.return_value = [
            Row(campaign={"bidding_strategy_type": "MANUAL_CPC"})
        ]
        for strategy, options in [
            ("MANUAL_CPC", {}),
            ("MAXIMIZE_CONVERSIONS", {}),
            ("MAXIMIZE_CONVERSION_VALUE", {"target_roas": 2}),
            (
                "TARGET_IMPRESSION_SHARE",
                dict(
                    impression_share=0.8,
                    impression_location="TOP_OF_PAGE",
                    cpc_ceiling=1.25,
                ),
            ),
            ("TARGET_SPEND", {"cpc_ceiling": 1.25}),
        ]:
            campaigns.set_campaign_bidding_strategy(
                CUSTOMER_ID, 1, strategy, **options
            )
            op = self.operations[0].campaign_operation
            self.assertIn(strategy.lower(), op.update)
            self.assertTrue(
                all(
                    path.startswith(strategy.lower() + ".")
                    for path in op.update_mask.paths
                )
            )
        campaigns.set_campaign_bidding_strategy(
            CUSTOMER_ID, 1, portfolio_strategy_id=55
        )
        self.assertEqual(
            self.operations[0].campaign_operation.update.bidding_strategy,
            ROOT + "/biddingStrategies/55",
        )

    def test_remove_requires_confirmation(self):
        with self.assertRaisesRegex(ToolError, "confirm_remove"):
            campaigns.set_campaign_status(CUSTOMER_ID, 1, "REMOVED")
        self.service.search.assert_not_called()
        self.service.search.return_value = [Row(campaign={"status": "PAUSED"})]
        campaigns.set_campaign_status(CUSTOMER_ID, 1, "REMOVED", True)
        self.assertEqual(
            self.operations[0].campaign_operation.remove, ROOT + "/campaigns/1"
        )

    def test_matching_status_setters_skip_mutate(self):
        for fn, resource, ids, status in (
            (campaigns.set_campaign_status, "campaign", [1], "REMOVED"),
            (ad_groups.set_ad_group_status, "ad_group", [1], "ENABLED"),
            (ads.set_ad_status, "ad_group_ad", [1, 2], "PAUSED"),
            (pmax.set_asset_group_status, "asset_group", [1], "PAUSED"),
        ):
            with self.subTest(resource=resource):
                self.service.search.return_value = [
                    Row({resource: {"status": status}})
                ]
                result = json.loads(
                    fn(CUSTOMER_ID, *ids, status, confirm_remove=True)
                )
                self.assertEqual(result["status"], "NO_OP")
                self.assertIn(status, result["message"])
                self.assertEqual(result["change_items"], [])
        self.service.mutate.assert_not_called()

    def test_changed_status_reads_once_and_proposes_update(self):
        self.service.search.return_value = [Row(campaign={"status": "PAUSED"})]
        result = json.loads(
            campaigns.set_campaign_status(CUSTOMER_ID, 1, "ENABLED")
        )
        self.service.search.assert_called_once()
        self.assertEqual(
            result["change_items"][0]["original_value_readable"], "PAUSED"
        )
        self.assertEqual(
            self.operations[0].campaign_operation.update.status.name, "ENABLED"
        )

    def test_schedule_geo_and_language(self):
        campaign_targeting.manage_campaign_ad_schedule(
            CUSTOMER_ID, 1, "ADD", "MONDAY", 8, 17, 15, 45
        )
        self.assertEqual(
            self.operations[
                0
            ].campaign_criterion_operation.create.ad_schedule.start_minute.name,
            "FIFTEEN",
        )
        campaign_targeting.manage_campaign_languages(
            CUSTOMER_ID, 1, "ADD", ["2"]
        )
        self.assertEqual(
            self.operations[
                0
            ].campaign_criterion_operation.create.language.language_constant,
            "languageConstants/2",
        )
        self.service.search.return_value = [
            Row(
                campaign_criterion={
                    "resource_name": "existing",
                    "location": {"geo_target_constant": "geoTargetConstants/5"},
                }
            )
        ]
        campaign_targeting.manage_campaign_geo_targets(
            CUSTOMER_ID, 1, "REMOVE", ["5"]
        )
        self.assertEqual(
            self.operations[0].campaign_criterion_operation.remove, "existing"
        )

    def test_targeting_and_tracking(self):
        self.service.search.return_value = [Row()]
        ad_groups.manage_ad_group_targeting(CUSTOMER_ID, 1, "MOBILE", 0, True)
        self.assertEqual(
            self.operations[
                0
            ].ad_group_bid_modifier_operation.create.device.type_.name,
            "MOBILE",
        )
        self.assertTrue(
            self.operations[1]
            .ad_group_operation.update.targeting_setting.target_restrictions[0]
            .bid_only
        )
        ads.set_tracking_settings(
            CUSTOMER_ID,
            "CUSTOMER",
            utm_source="my site",
            utm_campaign="{campaignid}",
        )
        self.assertEqual(
            self.operations[0].customer_operation.update.final_url_suffix,
            "utm_source=my+site&utm_campaign={campaignid}",
        )

    def test_asset_links_and_unlinks(self):
        for level in ("CAMPAIGN", "AD_GROUP", "CUSTOMER"):
            asset_links.link_assets(
                CUSTOMER_ID,
                level,
                ["1"],
                "SITELINK",
                None if level == "CUSTOMER" else 3,
            )
            self.assertEqual(
                getattr(
                    self.operations[0], level.lower() + "_asset_operation"
                ).create.asset,
                ROOT + "/assets/1",
            )
        self.service.search.return_value = [
            Row(
                asset_group_asset={
                    "asset": ROOT + "/assets/1",
                    "resource_name": "existing-link",
                }
            )
        ]
        pmax.unlink_asset_group_assets(CUSTOMER_ID, 1, ["1"], "HEADLINE")
        self.assertEqual(
            self.operations[0].asset_group_asset_operation.remove,
            "existing-link",
        )

    def test_google_error_details(self):
        failure = GoogleAdsFailure(
            errors=[
                {
                    "message": "bad ID",
                    "error_code": {"request_error": "BAD_RESOURCE_ID"},
                    "location": {
                        "field_path_elements": [
                            {"field_name": "operations", "index": 0},
                            {"field_name": "create"},
                        ]
                    },
                }
            ]
        )
        self.service.mutate.side_effect = GoogleAdsException(
            error=MagicMock(),
            call=MagicMock(),
            failure=GoogleAdsFailure.pb(failure),
            request_id="test-request",
        )
        with self.assertRaises(ToolError) as caught:
            campaigns.create_campaign(CUSTOMER_ID, "Launch", budget_id=1)
        for token in (
            "test-request",
            "BAD_RESOURCE_ID",
            "bad ID",
            "operations[0].create",
        ):
            self.assertIn(token, str(caught.exception))

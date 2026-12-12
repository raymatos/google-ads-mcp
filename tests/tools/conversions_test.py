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

"""Conversion ownership, source constraints and campaign overrides."""

import json
from unittest.mock import MagicMock
from fastmcp.exceptions import ToolError
from google.ads.googleads.errors import GoogleAdsException
from google.ads.googleads.v26.errors.types.errors import GoogleAdsFailure
from google.ads.googleads.v26.services.types.google_ads_service import (
    GoogleAdsRow as Row,
)

from ads_mcp.tools import conversions
from tests.tools._i9_test_case import AdsTest, CUSTOMER_ID, ROOT


def action(kind="WEBPAGE", owner=ROOT):
    return Row(
        conversion_action=dict(
            resource_name=ROOT + "/conversionActions/1",
            id=1,
            type_=kind,
            owner_customer=owner,
            status="ENABLED",
            primary_for_goal=True,
        )
    )


def goal(category, origin, biddable):
    return Row(
        campaign_conversion_goal=dict(
            resource_name=f"{ROOT}/campaignConversionGoals/2~{category}~{origin}",
            category=category,
            origin=origin,
            biddable=biddable,
        )
    )


def config(custom=""):
    return Row(
        conversion_goal_campaign_config=dict(
            resource_name=ROOT + "/conversionGoalCampaignConfigs/2",
            goal_config_level="CUSTOMER",
            custom_conversion_goal=custom,
        )
    )


class ConversionTest(AdsTest):
    def test_primary_to_secondary(self):
        self.service.search.return_value = [action()]
        result = json.loads(
            conversions.update_conversion_action(
                CUSTOMER_ID, 1, primary_for_goal=False
            )
        )
        item = result["change_items"][0]
        self.assertEqual(item["original_value_readable"], "True")
        self.assertEqual(item["value_readable"], "False")
        operation = self.operations[0].conversion_action_operation
        self.assertEqual(
            list(operation.update_mask.paths), ["primary_for_goal"]
        )
        self.assertFalse(operation.update.primary_for_goal)

    def test_native_value_settings_and_attribution(self):
        self.service.search.return_value = [action()]
        conversions.update_conversion_action(
            CUSTOMER_ID,
            1,
            default_value=10.5,
            default_currency_code="USD",
            always_use_default_value=False,
            attribution_model="GOOGLE_ADS_LAST_CLICK",
            counting_type="ONE_PER_CLICK",
            click_through_lookback_window_days=30,
        )
        op = self.operations[0].conversion_action_operation
        self.assertEqual(op.update.value_settings.default_value, 10.5)
        self.assertIn(
            "value_settings.always_use_default_value", op.update_mask.paths
        )
        self.assertIn(
            "attribution_model_settings.attribution_model", op.update_mask.paths
        )

    def test_imported_actions(self):
        for kind in (
            "GOOGLE_ANALYTICS_4_PURCHASE",
            "FIREBASE_IOS_CUSTOM",
            "FLOODLIGHT_ACTION",
        ):
            self.service.search.return_value = [action(kind)]
            row = conversions.list_conversion_actions(CUSTOMER_ID)["rows"][0]
            self.assertEqual(
                row["is_ga4_import"], kind.startswith("GOOGLE_ANALYTICS_4")
            )
            self.assertEqual(
                row["mutable_fields"], ["primary_for_goal", "status"]
            )
            for changes in [
                dict(name="x"),
                dict(default_value=1),
                dict(counting_type="ONE_PER_CLICK"),
                dict(view_through_lookback_window_days=1),
            ]:
                with (
                    self.subTest(kind=kind, changes=changes),
                    self.assertRaisesRegex(ToolError, "source"),
                ):
                    conversions.update_conversion_action(
                        CUSTOMER_ID, 1, **changes
                    )
            conversions.update_conversion_action(
                CUSTOMER_ID, 1, primary_for_goal=False, status="ENABLED"
            )
        self.assertEqual(self.service.mutate.call_count, 3)

    def test_manager_owned(self):
        self.service.search.return_value = [
            action(owner="customers/9999999999")
        ]
        self.assertEqual(
            conversions.list_conversion_actions(CUSTOMER_ID)["rows"][0][
                "mutable_fields"
            ],
            [],
        )
        with self.assertRaisesRegex(
            ToolError, "owner account customers/9999999999"
        ):
            conversions.update_conversion_action(
                CUSTOMER_ID, 1, primary_for_goal=False
            )
        self.service.mutate.assert_not_called()

    def test_system_managed_is_a_hint(self):
        hosted = action()
        hosted.conversion_action.origin = "GOOGLE_HOSTED"
        self.service.search.return_value = [
            action("LEAD_FORM_SUBMIT"),
            hosted,
            action(),
        ]
        rows = conversions.list_conversion_actions(CUSTOMER_ID)["rows"]
        self.assertEqual(
            [r["is_system_managed"] for r in rows], [True, True, False]
        )
        self.assertEqual(rows[0]["mutable_fields"], [])
        self.service.search.return_value = [hosted]
        conversions.update_conversion_action(
            CUSTOMER_ID, 1, primary_for_goal=False
        )
        self.service.mutate.assert_called_once()

    def test_mutate_not_allowed_explains_goal_controls(self):
        lead = action("LEAD_FORM_SUBMIT")
        lead.conversion_action.origin = "GOOGLE_HOSTED"
        self.service.search.return_value = [lead]
        for code in (
            {"mutate_error": "MUTATE_NOT_ALLOWED"},
            {"request_error": "BAD_RESOURCE_ID"},
        ):
            failure = GoogleAdsFailure(
                errors=[{"message": "rejected", "error_code": code}]
            )
            self.service.mutate.side_effect = GoogleAdsException(
                MagicMock(),
                MagicMock(),
                GoogleAdsFailure.pb(failure),
                "request-42",
            )
            with self.assertRaises(ToolError) as caught:
                conversions.update_conversion_action(
                    CUSTOMER_ID, 1, primary_for_goal=False
                )
            message = str(caught.exception)
            self.assertIn("request-42", message)
            self.assertIn("rejected", message)
            if "mutate_error" in code:
                self.assertIn("mutate_error.MUTATE_NOT_ALLOWED", message)
                self.assertIn("Google-managed", message)
                self.assertIn("set_customer_conversion_goal", message)
                self.assertIn("set_campaign_conversion_goals", message)
            else:
                self.assertNotIn("Google-managed", message)
        self.assertEqual(self.service.mutate.call_count, 2)

    def test_campaign_goals_keep_section_request_ids(self):
        self.search_responses(
            ("a", [goal("PURCHASE", "WEBSITE", True)]), ("b", [config()])
        )
        data = conversions.list_campaign_conversion_goals(CUSTOMER_ID, 2)
        self.assertEqual(data["request_ids"], {"goals": "a", "config": "b"})
        self.assertNotIn("request_id", data["goals"][0])
        self.assertNotIn("request_id", data["config"])

    def test_account_goal(self):
        self.service.search.return_value = [
            Row(
                customer_conversion_goal={
                    "resource_name": ROOT
                    + "/customerConversionGoals/PURCHASE~WEBSITE",
                    "category": "PURCHASE",
                    "origin": "WEBSITE",
                    "biddable": True,
                }
            )
        ]
        data = json.loads(
            conversions.set_customer_conversion_goal(
                CUSTOMER_ID, "PURCHASE", "WEBSITE", False
            )
        )
        self.assertEqual(
            data["change_items"][0]["original_value_readable"], "True"
        )
        self.assertFalse(
            self.operations[
                0
            ].customer_conversion_goal_operation.update.biddable
        )

    def test_campaign_specific_goal(self):
        self.service.search.side_effect = [
            [
                goal("PURCHASE", "WEBSITE", False),
                goal("CONTACT", "WEBSITE", True),
            ],
            [config()],
        ]
        result = json.loads(
            conversions.set_campaign_conversion_goals(
                CUSTOMER_ID,
                2,
                [
                    dict(category="PURCHASE", origin="WEBSITE", biddable=True),
                    dict(category="CONTACT", origin="WEBSITE", biddable=True),
                ],
            )
        )
        item, level = result["change_items"]
        self.assertEqual(
            (item["original_value_readable"], item["value_readable"]),
            ("False", "True"),
        )
        self.assertEqual(
            (level["original_value_readable"], level["value_readable"]),
            ("CUSTOMER", "CAMPAIGN"),
        )
        self.assertEqual(len(self.operations), 1)

    def test_purchase_only_all_origins_and_custom_goal(self):
        self.service.search.side_effect = [
            [
                goal("PURCHASE", "APP", False),
                goal("PURCHASE", "WEBSITE", True),
                goal("CONTACT", "WEBSITE", True),
            ],
            [config(ROOT + "/customConversionGoals/3")],
        ]
        data = json.loads(
            conversions.set_campaign_purchase_only_goals(CUSTOMER_ID, 2)
        )
        changes = [
            (item["original_value_readable"], item["value_readable"])
            for item in data["change_items"]
        ]
        self.assertEqual(
            changes[:2],
            [("True", "False"), ("False", "True")],
        )
        self.assertEqual(changes[-1], (ROOT + "/customConversionGoals/3", ""))
        self.assertEqual(len(changes), 4)
        self.assertEqual(len(self.operations), 3)
        for op in self.operations[:2]:
            self.assertEqual(
                list(op.campaign_conversion_goal_operation.update_mask.paths),
                ["biddable"],
            )
        self.assertEqual(
            list(
                self.operations[
                    -1
                ].conversion_goal_campaign_config_operation.update_mask.paths
            ),
            ["custom_conversion_goal"],
        )

    def test_matching_goals_skip_mutate(self):
        rows = [
            goal("PURCHASE", "WEBSITE", True),
            goal("CONTACT", "WEBSITE", False),
        ]
        self.service.search.side_effect = [rows, rows, [config()]]
        for result in (
            conversions.set_campaign_conversion_goals(
                CUSTOMER_ID,
                2,
                [dict(category="CONTACT", origin="WEBSITE", biddable=False)],
            ),
            conversions.set_campaign_purchase_only_goals(CUSTOMER_ID, 2),
        ):
            data = json.loads(result)
            self.assertEqual(data["status"], "NO_OP")
            self.assertIn("nothing to do", data["message"])
            self.assertEqual(data["change_items"], [])
        self.service.mutate.assert_not_called()

    def test_matching_purchase_still_clears_custom_goal(self):
        self.service.search.side_effect = [
            [goal("PURCHASE", "WEBSITE", True)],
            [config(ROOT + "/customConversionGoals/3")],
        ]
        data = json.loads(
            conversions.set_campaign_purchase_only_goals(CUSTOMER_ID, 2)
        )
        self.assertEqual(len(data["change_items"]), 1)
        self.assertEqual(len(self.operations), 1)
        self.assertEqual(
            list(
                self.operations[
                    0
                ].conversion_goal_campaign_config_operation.update_mask.paths
            ),
            ["custom_conversion_goal"],
        )

    def test_empty_or_unmatched_goals_are_errors(self):
        self.service.search.return_value = [goal("PURCHASE", "WEBSITE", True)]
        for goals in (
            [],
            [dict(category="CONTACT", origin="WEBSITE", biddable=False)],
        ):
            with self.assertRaises(ToolError):
                conversions.set_campaign_conversion_goals(CUSTOMER_ID, 2, goals)
        self.service.mutate.assert_not_called()

    def test_no_purchase(self):
        self.service.search.return_value = [goal("CONTACT", "WEBSITE", True)]
        with self.assertRaisesRegex(ToolError, "No PURCHASE"):
            conversions.set_campaign_purchase_only_goals(CUSTOMER_ID, 2)
        self.service.mutate.assert_not_called()

    def test_custom_goal_duplicate_and_assignment(self):
        self.service.search.return_value = [
            Row(
                custom_conversion_goal={
                    "resource_name": "existing-goal",
                    "name": "old",
                    "conversion_actions": [ROOT + "/conversionActions/1"],
                }
            )
        ]
        with self.assertRaisesRegex(ToolError, "existing-goal"):
            conversions.manage_custom_conversion_goals(
                CUSTOMER_ID, "CREATE", name="new", conversion_action_ids=["1"]
            )
        self.service.search.return_value = [config()]
        conversions.manage_custom_conversion_goals(
            CUSTOMER_ID, "ASSIGN", custom_goal_id=5, campaign_id=2
        )
        self.assertEqual(
            self.operations[
                0
            ].conversion_goal_campaign_config_operation.update.custom_conversion_goal,
            ROOT + "/customConversionGoals/5",
        )

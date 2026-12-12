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

"""Read tools exercised with real v26 rows and mocked clients."""

from datetime import date, timedelta
import json
from unittest.mock import MagicMock, patch

from fastmcp.exceptions import ToolError
from google.ads.googleads.errors import GoogleAdsException
from google.ads.googleads.v26.errors.types.errors import GoogleAdsFailure
from google.ads.googleads.v26.services.types.geo_target_constant_service import (
    SuggestGeoTargetConstantsResponse,
)
from google.ads.googleads.v26.services.types.google_ads_service import (
    GoogleAdsRow as Row,
)
from ads_mcp.tools import (
    accounts,
    ad_groups,
    ads,
    asset_links,
    campaign_targeting,
    campaigns,
    conversions,
    keywords,
    pmax,
    reports,
)
from tests.tools._i9_test_case import AdsTest, CUSTOMER_ID


class ReportTest(AdsTest):
    def test_derived_metrics(self):
        self.service.search.return_value = [
            Row(
                metrics={
                    "clicks": 10,
                    "impressions": 100,
                    "cost_micros": 25000000,
                    "conversions": 2,
                    "conversions_value": 100,
                }
            ),
            Row(),
        ]
        self.search_responses(("report", self.service.search.return_value))
        data = reports.campaign_performance(
            CUSTOMER_ID, campaign_id=1, limit=50
        )
        self.assertEqual(data["request_id"], "report")
        self.assertEqual(data["row_count"], 2)
        result, empty = data["rows"]
        self.assertNotIn("request_id", result)
        self.assertNotIn("request_id", empty)
        for key, value in dict(
            cost=25, ctr=0.1, average_cpc=2.5, cpa=12.5, roas=4
        ).items():
            self.assertEqual(result[key], value)
            if key != "cost":
                self.assertIsNone(empty[key])
        self.assertIn("segments.date DURING LAST_30_DAYS", self.query)
        self.assertIn("campaign.id = 1", self.query)
        self.assertIn("LIMIT 50", self.query)
        self.assertNotIn("status", self.query)

    def test_report_shapes_and_conditions(self):
        self.service.search.return_value = [Row()]
        for fn in [
            reports.campaign_performance,
            reports.ad_group_performance,
            reports.keyword_performance,
            reports.ad_performance,
            reports.search_terms,
            reports.impression_share,
            reports.device_performance,
            reports.geo_performance,
            reports.conversion_action_breakdown,
        ]:
            with self.subTest(fn=fn.__name__):
                rows = fn(CUSTOMER_ID, "2026-01-01", "2026-01-31", 1, 2, 50)
                if fn != reports.conversion_action_breakdown:
                    self.assertIn("roas", rows["rows"][0])
                selected = (
                    self.query.split(" FROM ")[0]
                    .removeprefix("SELECT ")
                    .split(", ")
                )
                for key in ["campaign.id", "campaign.name", "ad_group.id"]:
                    self.assertEqual(selected.count(key), 1)
                self.assertNotIn("segments.date", selected)
                where = self.query.split(" WHERE ")[1]
                self.assertIn("ad_group.id = 2", where)
                self.assertIn("BETWEEN '2026-01-01' AND '2026-01-31'", where)
                self.assertNotIn("status", where)
        reports.impression_share(CUSTOMER_ID)
        self.assertIn("metrics.search_budget_lost_impression_share", self.query)
        reports.impression_share(CUSTOMER_ID, by_ad_group=True)
        self.assertNotIn(
            "metrics.search_budget_lost_impression_share", self.query
        )

    def test_search_term_segments(self):
        self.service.search.return_value = [
            Row(
                search_term_view={"search_term": "shirts", "status": "ADDED"},
                segments={
                    "search_term_match_type": "NEAR_EXACT",
                    "keyword": {
                        "info": {"text": "shirt", "match_type": "EXACT"}
                    },
                },
            )
        ]
        row = reports.search_terms(CUSTOMER_ID)["rows"][0]
        self.assertNotIn("segments.match_type", self.query)
        self.assertEqual(row["search_term_view.search_term"], "shirts")
        self.assertEqual(row["search_term_view.status"], "ADDED")
        self.assertEqual(row["segments.search_term_match_type"], "NEAR_EXACT")
        self.assertEqual(row["segments.keyword.info.text"], "shirt")
        self.assertEqual(row["segments.keyword.info.match_type"], "EXACT")

    def test_geo_resolution(self):
        self.search_responses(
            ("main", [Row(geographic_view={"country_criterion_id": 1})]),
            ("lookup", [Row(geo_target_constant={"id": 1, "name": "Country"})]),
        )
        data = reports.geo_performance(CUSTOMER_ID)
        self.assertEqual(data["request_id"], "main")
        self.assertEqual(data["rows"][0]["country_name"], "Country")
        self.assertIn("campaign.id", data["rows"][0])
        self.assertIn("campaign.name", data["rows"][0])
        self.assertNotIn("ad_group.id", data["rows"][0])

    def test_conversion_breakdown_excludes_cost(self):
        self.service.search.return_value = [Row()]
        reports.conversion_action_breakdown(CUSTOMER_ID)
        self.assertIn("segments.conversion_action_name", self.query)
        self.assertNotIn("cost", self.query)
        self.assertNotIn("clicks", self.query)

    def test_bad_dates_or_ids(self):
        for kwargs in [
            dict(start_date="20260101"),
            dict(end_date="invalid"),
            dict(start_date="2026-02-01", end_date="2026-01-01"),
            dict(campaign_id="1 OR 2"),
            dict(limit=0),
        ]:
            with self.assertRaises(ToolError):
                reports.keyword_performance(CUSTOMER_ID, **kwargs)
        self.service.search.assert_not_called()

    def test_history_bounds(self):
        today = date.today()
        for args in (
            dict(start_date=str(today - timedelta(days=30))),
            dict(end_date=str(today + timedelta(days=1))),
            dict(limit=10001),
            dict(limit=0),
        ):
            with self.assertRaises(ToolError):
                reports.change_history(CUSTOMER_ID, **args)
        self.service.search.return_value = [
            Row(
                change_event={
                    "changed_fields": {"paths": ["status"]},
                    "new_resource": {"campaign": {"status": "ENABLED"}},
                }
            )
        ]
        rows = reports.change_history(CUSTOMER_ID, limit=10000)
        self.assertIn("change_event.change_date_time BETWEEN", self.query)
        self.assertIn("LIMIT 10000", self.query)
        self.assertIn("ENABLED", json.dumps(rows))

    def test_inventory_fields_exist(self):
        self.service.search.return_value = [Row()]
        for fn in (
            accounts.get_account_details,
            accounts.list_client_accounts,
            campaigns.list_campaigns,
            ad_groups.list_ad_groups,
            ads.list_ads,
            keywords.list_keywords,
            keywords.list_shared_negative_sets,
            asset_links.list_assets,
            pmax.list_asset_groups,
            conversions.list_conversion_actions,
            conversions.list_customer_conversion_goals,
            reports.list_recommendations,
        ):
            with self.subTest(fn=fn.__name__):
                data = fn(CUSTOMER_ID)
                self.assertEqual(set(data), {"request_id", "row_count", "rows"})
                self.assertEqual(data["row_count"], 1)
                self.assertNotIn("request_id", data["rows"][0])
                json.dumps(data)
        for level in ("CAMPAIGN", "AD_GROUP", "SHARED_SET"):
            keywords.list_negative_keywords(CUSTOMER_ID, level, 1)
        self.service.mutate.assert_not_called()

    def test_filtered_lists_select_referenced_fields(self):
        both = dict(campaign_id=1, ad_group_id=2)
        for fn, kwargs, fields in (
            (campaigns.list_campaigns, dict(campaign_id=1), ["campaign.id"]),
            (pmax.list_asset_groups, dict(campaign_id=1), ["campaign.id"]),
            (ad_groups.list_ad_groups, both, ["campaign.id", "ad_group.id"]),
            (ads.list_ads, both, ["campaign.id", "ad_group.id"]),
            (keywords.list_keywords, both, ["campaign.id", "ad_group.id"]),
            (
                keywords.list_negative_keywords,
                dict(level="AD_GROUP", target_id=2),
                ["ad_group.id"],
            ),
            (
                keywords.list_negative_keywords,
                dict(level="CAMPAIGN", target_id=1),
                ["campaign.id"],
            ),
            (
                keywords.list_negative_keywords,
                dict(level="SHARED_SET", target_id=3),
                ["shared_set.id", "shared_set.type"],
            ),
        ):
            with self.subTest(fn=fn.__name__, kwargs=kwargs):
                fn(CUSTOMER_ID, **kwargs)
                selected = (
                    self.query.split(" FROM ")[0]
                    .removeprefix("SELECT ")
                    .split(", ")
                )
                for field in fields:
                    self.assertEqual(selected.count(field), 1)

    def test_empty_lists_have_an_envelope(self):
        for fn, args in (
            (keywords.list_shared_negative_sets, ()),
            (accounts.get_account_details, ()),
            (asset_links.list_asset_links, ("CUSTOMER",)),
            (pmax.list_asset_group_assets, (4,)),
            (reports.change_history, ()),
            (reports.search_terms, ()),
        ):
            with self.subTest(fn=fn.__name__):
                self.search_responses(("empty", []))
                self.assertEqual(
                    fn(CUSTOMER_ID, *args),
                    {"request_id": "empty", "row_count": 0, "rows": []},
                )

    def test_geo_suggestion_envelope(self):
        service = self.client.get_service.return_value = MagicMock()
        service.suggest_geo_target_constants.return_value = (
            SuggestGeoTargetConstantsResponse(
                geo_target_constant_suggestions=[{"search_term": "Boston"}]
            )
        )
        data = campaign_targeting.search_geo_targets(CUSTOMER_ID, ["Boston"])
        self.assertEqual(data["row_count"], 1)
        self.assertIn("request_id", data)
        self.assertNotIn("request_id", data["rows"][0])

    @patch.dict("os.environ", GOOGLE_ADS_LOGIN_CUSTOMER_ID="9999999999")
    def test_probe_manager_and_direct_access(self):
        self.client.credentials.account = "user@example.org"
        self.service.search.return_value = [
            Row(
                customer={"manager": False},
                customer_user_access={"access_role": "ADMIN"},
            )
        ]
        manager, direct = accounts.check_account_access(CUSTOMER_ID)["rows"]
        self.assertEqual(manager["login_customer_id"], "9999999999")
        self.assertEqual(direct["route"], "direct")
        self.assertEqual(direct["access_role"], "ADMIN")
        self.assertEqual(
            self.get_client.call_args.kwargs["login_customer_id"], ""
        )
        self.assertEqual(self.service.mutate.call_count, 2)
        for call in self.service.mutate.call_args_list:
            self.assertTrue(call.kwargs["request"].validate_only)

    def test_probe_without_email_lists_only_ids_and_roles(self):
        roles = [
            {"user_id": 1, "access_role": "ADMIN"},
            {"user_id": 2, "access_role": "READ_ONLY"},
        ]
        self.search_responses(
            ("customer", [Row()]),
            (
                "roles",
                [
                    Row(
                        customer_user_access={
                            **r,
                            "email_address": "private@example.org",
                        }
                    )
                    for r in roles
                ],
            ),
        )
        data = accounts.check_account_access(CUSTOMER_ID, login_customer_id="")
        self.assertEqual(data["request_id"], "customer")
        route = data["rows"][0]
        self.assertIsNone(route["access_role"])
        self.assertIn("email", route["role_error"])
        self.assertEqual(route["account_user_roles"], roles)
        self.assertNotIn("email_address", self.query)
        self.assertTrue(route["validate_only_succeeded"])
        self.assertTrue(self.request.validate_only)

    def test_probe_runs_even_when_role_list_is_denied(self):
        self.service.search.side_effect = [
            [Row()],
            GoogleAdsException(
                MagicMock(),
                MagicMock(),
                GoogleAdsFailure(errors=[{"message": "denied"}]),
                "req",
            ),
        ]
        route = accounts.check_account_access(
            CUSTOMER_ID, login_customer_id=""
        )["rows"][0]
        self.assertIn("denied", route["account_user_roles_error"])
        self.assertTrue(route["validate_only_succeeded"])

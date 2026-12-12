# Google Ads MCP · i9 fork

The `i9-main` branch adds 59 tools to the nine upstream tools. Use it to inspect account access, manage campaigns and conversion goals, edit ads and targeting, and run reports. The bundled configuration exposes **68 tools** (31 reads and 37 mutations) and retains the upstream resources. Live writes are disabled by default.

## Install and configure

Follow the [ADC setup](../README.md#mode-a-local-stdio-with-application-default-credentials-adc). In your MCP client's stdio launcher, replace the placeholder with a tested SHA or release tag available on the fork.

```sh
uvx --from 'git+https://github.com/raymatos/google-ads-mcp@<commit-or-tag>' google-ads-mcp
```

Set these variables in the server process. Keep credentials and secrets outside the checkout.

| Variable | Use |
| --- | --- |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to Application Default Credentials with Google Ads access. Omit if ADC is already configured. |
| `GOOGLE_ADS_DEVELOPER_TOKEN` | Supply a developer token through your deployment's secret store when required. |
| `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | Optional manager ID. Leave unset for direct access. An explicit tool argument takes precedence. |
| `GOOGLE_ADS_MCP_TOOLS_CONFIG` | Optional YAML path. A configured namespace list replaces the defaults. Add new categories explicitly to existing allowlists. |
| `GOOGLE_ADS_MCP_MUTATION_MODE` | Choose a mode below and restart the server after changing it. |

Each new tool accepts a customer ID like `1234567890` or `123-456-7890` and optional `login_customer_id`. Other IDs are numeric. Start with `customers_list_accessible_customers`. Then try `accounts_check_account_access` for a client. It checks the configured manager if present and direct access. It reports a role only when it can match the credential email to a visible user-access row.

When ADC exposes no email, each readable route has `access_role: null` and a `role_error`. If permitted, `account_user_roles` lists visible users by `user_id` and `access_role` only. These roles cannot identify the caller. If the lookup fails, `account_user_roles_error` records the failure and the probe still runs. Use `validate_only_succeeded` as the authoritative write-permission check for the label probe on that route.

## Read results

Read the `rows` array from each i9 read, list or report, including account details and geo suggestions. The envelope includes the number of rows returned and one request ID, which is null if unavailable. For example, an empty shared negative set list returns

```json
{"request_id": "example-id", "row_count": 0, "rows": []}
```

Geo reports use the performance query's ID. The access check uses the first available successful customer read ID. `conversions_list_campaign_conversion_goals` keeps its named `goals` and `config` sections with a top-level `request_ids` map keyed by section. Upstream tools retain their original response formats.

## Mutation modes

| Mode | Behavior |
| --- | --- |
| `read_only` | Mount only reads. The access diagnostic can still validate a label creation request. It cannot create a label. |
| `validate_only` (default) | Mount all enabled tools. Reject commits before API access, including upstream writes and video uploads. |
| `live` | Allow commits with a matching checksum. Tools still propose by default. |

Other values fail startup. YAML filtering applies in every mode. The access probe can fail due to account restrictions. Success does not guarantee permission for every operation.

1. Omit `validate_only` or set it to true. New mutations use an atomic v26 `GoogleAdsService.Mutate` dry run. Upstream video upload has a local preflight only.
2. Show the user the proposed `change_items`, including current values, replacement values and warnings. Shared budget changes affect every listed campaign. Wait for explicit approval.
3. In live mode, repeat with the same inputs, `validate_only=false` and the returned `checksum`. New tools bind the checksum to the customer, operations and reviewed changes. Propose again if a reviewed value changed. The checksum does not replace authorization or prevent concurrent edits after the final read.
4. New mutations return committed `resource_names`. Keep the `request_id` when available for troubleshooting. Failures include messages, codes, field paths and request IDs supplied by Google.

For example, propose a Search campaign and private budget together with `campaigns_create_campaign` and the following arguments.

```json
{
  "customer_id": "1234567890",
  "name": "Search pilot",
  "daily_budget": 30.0,
  "bidding_strategy": "MANUAL_CPC",
  "validate_only": true
}
```

Campaigns, ad groups, RSAs and positive keywords default to `PAUSED`. Explicitly request `ENABLED` to enable them. Status tools require `confirm_remove=true` for `REMOVED`. Use account currency amounts such as 1.25 for 1250000 micros. The tools reject negative and sub-micro amounts and show both units and micros for micro-denominated fields. ROAS is a ratio, so 3 means 300%.

Campaign goal setters, campaign budget updates and the campaign, ad group, ad and asset group status setters read current values first. They omit unchanged fields. When everything matches, they return `status: "NO_OP"`, a message and empty `change_items`. They skip the mutate call and issue no checksum. Budget no-op messages include the current amount in account currency and micros.

Duplicate checks cover campaign and derived budget names, ad group names within a campaign, keyword text and match type within a group, criteria, links and custom goal names or action sets. RSA creation accepts `allow_duplicate` to bypass its creative comparison. Google still enforces its own constraints. Use `[blue shirt]` for EXACT and `"blue shirt"` for PHRASE in positive or negative keyword text. Plain text needs an explicit match type.

## Default mounted tools

| Name | Category | Access |
| --- | --- | --- |
| `accounts_check_account_access` | `accounts` | Read |
| `accounts_get_account_details` | `accounts` | Read |
| `accounts_list_client_accounts` | `accounts` | Read |
| `ad_groups_create_ad_group` | `ad_groups` | Mutate |
| `ad_groups_list_ad_groups` | `ad_groups` | Read |
| `ad_groups_manage_ad_group_targeting` | `ad_groups` | Mutate |
| `ad_groups_set_ad_group_status` | `ad_groups` | Mutate |
| `ad_groups_update_ad_group` | `ad_groups` | Mutate |
| `ads_create_responsive_search_ad` | `ads` | Mutate |
| `ads_list_ads` | `ads` | Read |
| `ads_set_ad_status` | `ads` | Mutate |
| `ads_set_tracking_settings` | `ads` | Mutate |
| `ads_update_responsive_search_ad` | `ads` | Mutate |
| `assets_create_asset` | `assets` | Mutate |
| `assets_link_assets` | `assets` | Mutate |
| `assets_list_asset_links` | `assets` | Read |
| `assets_list_assets` | `assets` | Read |
| `assets_unlink_assets` | `assets` | Mutate |
| `assets_upload_video_asset` | `assets` | Mutate |
| `campaigns_create_campaign` | `campaigns` | Mutate |
| `campaigns_list_campaigns` | `campaigns` | Read |
| `campaigns_manage_campaign_ad_schedule` | `campaigns` | Mutate |
| `campaigns_manage_campaign_geo_targets` | `campaigns` | Mutate |
| `campaigns_manage_campaign_languages` | `campaigns` | Mutate |
| `campaigns_search_geo_targets` | `campaigns` | Read |
| `campaigns_set_campaign_bidding_strategy` | `campaigns` | Mutate |
| `campaigns_set_campaign_network_settings` | `campaigns` | Mutate |
| `campaigns_set_campaign_status` | `campaigns` | Mutate |
| `campaigns_update_campaign` | `campaigns` | Mutate |
| `campaigns_update_campaign_budget` | `campaigns` | Mutate |
| `conversions_list_campaign_conversion_goals` | `conversions` | Read |
| `conversions_list_conversion_actions` | `conversions` | Read |
| `conversions_list_customer_conversion_goals` | `conversions` | Read |
| `conversions_manage_custom_conversion_goals` | `conversions` | Mutate |
| `conversions_set_campaign_conversion_goals` | `conversions` | Mutate |
| `conversions_set_campaign_purchase_only_goals` | `conversions` | Mutate |
| `conversions_set_customer_conversion_goal` | `conversions` | Mutate |
| `conversions_update_conversion_action` | `conversions` | Mutate |
| `criteria_manage_negative_keywords` | `criteria` | Mutate |
| `criteria_manage_shared_negative_sets` | `criteria` | Mutate |
| `customers_list_accessible_customers` | `customers` | Read |
| `keywords_add_keywords` | `keywords` | Mutate |
| `keywords_list_keywords` | `keywords` | Read |
| `keywords_list_negative_keywords` | `keywords` | Read |
| `keywords_list_shared_negative_sets` | `keywords` | Read |
| `keywords_remove_keywords` | `keywords` | Mutate |
| `keywords_update_keywords` | `keywords` | Mutate |
| `labels_manage_label_associations` | `labels` | Mutate |
| `labels_manage_labels` | `labels` | Mutate |
| `metadata_get_resource_metadata` | `metadata` | Read |
| `pmax_link_asset_group_assets` | `pmax` | Mutate |
| `pmax_list_asset_group_assets` | `pmax` | Read |
| `pmax_list_asset_groups` | `pmax` | Read |
| `pmax_set_asset_group_status` | `pmax` | Mutate |
| `pmax_unlink_asset_group_assets` | `pmax` | Mutate |
| `pmax_update_asset_group` | `pmax` | Mutate |
| `reports_ad_group_performance` | `reports` | Read |
| `reports_ad_performance` | `reports` | Read |
| `reports_campaign_performance` | `reports` | Read |
| `reports_change_history` | `reports` | Read |
| `reports_conversion_action_breakdown` | `reports` | Read |
| `reports_device_performance` | `reports` | Read |
| `reports_geo_performance` | `reports` | Read |
| `reports_impression_share` | `reports` | Read |
| `reports_keyword_performance` | `reports` | Read |
| `reports_list_recommendations` | `reports` | Read |
| `reports_search_terms` | `reports` | Read |
| `search_search` | `search` | Read |

## Google Ads API limitations

- **Campaign creation.** Search defaults to Google Search only. DISPLAY, DEMAND_GEN and PERFORMANCE_MAX use a basic configuration subject to account eligibility and Google validation. Other channels require specialized settings and are rejected. Provide `contains_eu_political_advertising` when required. The fork never infers this declaration. v26 uses local `start_date_time` and `end_date_time`, so inclusive dates map to 00:00:00 and 23:59:59.
- **Performance Max.** Creation builds a campaign shell only. It can fail if additional brand settings or assets are required. A complete new group requires an atomic mutation with temporary IDs, minimum text and image assets and any required campaign-level brand links. There is no `create_asset_group` tool because the requirements vary with feeds and brand guidelines. Create the initial group through Google Ads, then edit it or link assets here.
- **Bidding and targeting.** Enhanced CPC is deprecated. v26 still exposes the manual CPC flag, but Google can reject it, particularly on Search and Display. Ad group targeting covers device multipliers and audience Observation/Targeting. Individual demographic and audience bid modifiers are outside this implementation. Use quarter-hour schedules with up to six intervals per weekday. Split overnight windows at midnight.
- **Ads and tracking.** RSA edits use an ad update operation with leaf field masks. Supplied text lists replace their assets and pins. Customers have a tracking template and suffix but no URL custom parameters. At lower levels, supplying custom parameters replaces the entire list. UTM inputs build a replacement suffix.
- **Conversions.** The fork conservatively restricts GA4, Firebase, Floodlight, Universal Analytics and third-party app imports to primary/secondary and status changes. Edit names, values, counting, windows and other source-controlled fields at the source. Google may impose further restrictions. Edit manager-owned actions with the owner as target customer. A manager login alone does not transfer ownership.
- **Google-managed conversions.** `conversions_list_conversion_actions` sets `is_system_managed` for `LEAD_FORM_SUBMIT`, the `GOOGLE_HOSTED` type and any action with `GOOGLE_HOSTED` origin. These rows show an empty `mutable_fields` hint. The update tool still submits eligible requests for Google to decide. If Google returns `mutate_error.MUTATE_NOT_ALLOWED`, the error explains that system actions cannot be edited through the API. Control bidding with `conversions_set_customer_conversion_goal` or `conversions_set_campaign_conversion_goals`.
- **Goals.** Changing a campaign goal's biddable flag switches the campaign to campaign-specific settings. Matching flags alone leave inherited settings in place. Custom goals can bid on secondary actions. Purchase-only therefore clears any custom assignment even when all flags already match. It cannot synthesize missing PURCHASE goals or change the underlying actions. Assign or unassign a custom goal separately from creating or editing it.
- **Reports.** Standard reports default to the last 30 completed days. Use inclusive YYYY-MM-DD pairs for reproducible results. With only an end date the range begins 29 days earlier. With only a start date it ends today. Historical reports retain paused and removed entities. CTR, average CPC, CPA and ROAS are null for zero denominators. Budget lost impression share is campaign-level. Conversion-action segmentation omits incompatible costs and clicks. Geographic results group by campaign, country and location type. Country names resolve in a separate lookup. Search terms report the query match type in `segments.search_term_match_type` and the matched keyword in `segments.keyword.info.text` and `segments.keyword.info.match_type`.
- **History and recommendations.** Change events require a finite range within the last 30 calendar days including today and a limit of 1–10000. Local date checks use the server's current date. Recommendations are a current snapshot and reject date filters. They cannot be applied or dismissed here.
- **Validation.** Offline tests use real v26 messages with mock services. Only Google can verify GAQL compatibility, policy and account eligibility. Run proposals in the intended account before enabling live writes.

## Sync, pin and roll back

From a clean `i9-main` working tree, merge the official remote and resolve any registration, safety or smoke fixture conflicts.

```sh
git fetch upstream && git merge upstream/main
.venv/bin/python -m unittest discover -s tests -p "*_test.py"
.venv/bin/python -m unittest tests/smoke/smoke_test.py
```

For intentional catalog changes, run `env -u GEMINI_API_KEY .venv/bin/python -m tests.smoke.generate_golden`, inspect the diff and repeat the smoke tests. Pin deployments to the tested SHA or tag. Keep the previous pin for rollback.

To return to the official server, change the launcher to the following command and restart the client.

```sh
uvx --from 'git+https://github.com/googleads/google-ads-mcp@<tested-upstream-commit-or-tag>' google-ads-mcp
```

Upstream lacks the mutation-mode switch. For a read-only rollback, first allowlist just `customers`, `search` and `metadata` in the upstream YAML. Switching servers does not undo account changes.

.PHONY: help v1-closeout-local v1-closeout-quick v1-closeout-deployed v1-closeout-deployed-only v1-closeout-dispatch v1-closeout-summary v1-byom-api-regression v1-canary-smoke v1-canary-workflow v1-canary-lifecycle v1-canary-go-no-go v1-canary-conversion-ready v1-canary-pixel v1-canary-webhook-auth v1-canary-webhook-hmac v1-canary-webhook-freshness v1-canary-webhook-rate-limit v1-canary-webhook-security-status v1-canary-webhook-security v1-canary-qps-load-latency v1-canary-qps-page-slo v1-canary-qps-page-slo-strict v1-canary-safe v1-canary-balanced v1-canary-aggressive v1-conversion-regression v1-gate phase0-regression phase0-dashboard-build phase0-gate

help:
	@echo "Targets:"
	@echo "  make v1-closeout-local   # Run consolidated local closeout checks"
	@echo "  make v1-closeout-quick   # Run quick closeout profile (no dashboard production build)"
	@echo "  make v1-closeout-deployed # Run closeout with deployed canary gates enabled"
	@echo "  make v1-closeout-deployed-only # Run deployed canary gates only (skip local suites)"
	@echo "  make v1-closeout-dispatch # Dispatch/watch deployed closeout via GitHub Actions"
	@echo "  make v1-closeout-summary # Render latest closeout JSON report as markdown"
	@echo "  make v1-byom-api-regression # Run BYOM optimizer API/e2e regression suite"
	@echo "  make v1-canary-smoke     # Run canary smoke wrapper (env-driven)"
	@echo "  make v1-canary-workflow  # Run canary with score+propose workflow gate"
	@echo "  make v1-canary-lifecycle # Run canary with workflow + proposal lifecycle gate"
	@echo "  make v1-canary-go-no-go  # Strict go/no-go canary profile"
	@echo "  make v1-canary-conversion-ready # Require conversion readiness=ready"
	@echo "  make v1-canary-pixel     # Run canary with conversion pixel gate"
	@echo "  make v1-canary-webhook-auth # Run canary with conversion webhook auth gate"
	@echo "  make v1-canary-webhook-hmac # Run canary with conversion webhook HMAC gate"
	@echo "  make v1-canary-webhook-freshness # Run canary with conversion webhook freshness gate"
	@echo "  make v1-canary-webhook-rate-limit # Run canary with conversion webhook rate-limit gate"
	@echo "  make v1-canary-webhook-security-status # Run canary with webhook security-status gate"
	@echo "  make v1-canary-webhook-security # Run bundled webhook security gate suite"
	@echo "  make v1-canary-qps-load-latency # Run canary with QPS startup API latency budgets"
	@echo "  make v1-canary-qps-page-slo # Run canary with QPS page p95 SLO summary budgets"
	@echo "  make v1-canary-qps-page-slo-strict # Run QPS page SLO canary with strict API rollup enforcement"
	@echo "  make v1-canary-safe      # Run workflow canary with safe preset"
	@echo "  make v1-canary-balanced  # Run workflow canary with balanced preset"
	@echo "  make v1-canary-aggressive # Run workflow canary with aggressive preset"
	@echo "  make v1-conversion-regression # Run conversion/readiness regression tests"
	@echo "  make v1-pretargeting-regression # Run push, refresh, and bidder-access regression tests"
	@echo "  make v1-gate             # Run phase0 gate + conversion and pretargeting regression"
	@echo "  make phase0-regression   # Run core Phase 0 regression tests"
	@echo "  make phase0-dashboard-build  # Build dashboard production bundle"
	@echo "  make phase0-gate         # Run regression tests + dashboard build"
	@echo "Env presets: CATSCAN_CANARY_PROFILE=safe|balanced|aggressive, CATSCAN_CANARY_RUN_PIXEL=1, CATSCAN_CANARY_REQUIRE_CONVERSION_READY=1, CATSCAN_CANARY_RUN_WEBHOOK_AUTH=1, CATSCAN_CANARY_RUN_WEBHOOK_HMAC=1"
	@echo "Closeout env: CATSCAN_CLOSEOUT_PROFILE=full|quick|deployed_only, CATSCAN_CLOSEOUT_RUN_DEPLOYED=1 (also run deployed canaries), CATSCAN_CLOSEOUT_ALLOW_DEPLOYED_BLOCKED=1 (treat exit 2 as blocked), CATSCAN_CLOSEOUT_REPORT_PATH=/tmp/v1_closeout_last_run.md, CATSCAN_CLOSEOUT_REPORT_JSON_PATH=/tmp/v1_closeout_last_run.json, CATSCAN_CLOSEOUT_SUMMARY_PATH=/tmp/v1_closeout_summary.md"

v1-closeout-local:
	bash scripts/run_v1_closeout_local.sh

v1-closeout-quick:
	CATSCAN_CLOSEOUT_PROFILE=quick bash scripts/run_v1_closeout_local.sh

v1-closeout-deployed:
	CATSCAN_CLOSEOUT_RUN_DEPLOYED=1 CATSCAN_CLOSEOUT_ALLOW_DEPLOYED_BLOCKED=$${CATSCAN_CLOSEOUT_ALLOW_DEPLOYED_BLOCKED:-0} bash scripts/run_v1_closeout_local.sh

v1-closeout-deployed-only:
	CATSCAN_CLOSEOUT_PROFILE=deployed_only CATSCAN_CLOSEOUT_RUN_DEPLOYED=1 CATSCAN_CLOSEOUT_ALLOW_DEPLOYED_BLOCKED=$${CATSCAN_CLOSEOUT_ALLOW_DEPLOYED_BLOCKED:-0} bash scripts/run_v1_closeout_local.sh

v1-closeout-dispatch:
	bash scripts/run_v1_closeout_deployed_dispatch.sh \
	  --buyer-id "$${CATSCAN_BUYER_ID:-}" \
	  --api-base-url "$${CATSCAN_API_BASE_URL:-https://your-deployment.example.com/api}" \
	  --model-id "$${CATSCAN_MODEL_ID:-}" \
	  --profile "$${CATSCAN_CANARY_PROFILE:-balanced}" \
	  --since-hours "$${CATSCAN_CANARY_QPS_PAGE_SLO_SINCE_HOURS:-168}" \
	  --allow-blocked "$${CATSCAN_CLOSEOUT_ALLOW_BLOCKED:-false}"

v1-closeout-summary:
	python3 scripts/render_v1_closeout_summary.py \
	  --title "$${CATSCAN_CLOSEOUT_SUMMARY_TITLE:-V1 Closeout Report}" \
	  --report-json "$${CATSCAN_CLOSEOUT_REPORT_JSON_PATH:-/tmp/v1_closeout_last_run.json}" \
	  --summary-path "$${CATSCAN_CLOSEOUT_SUMMARY_PATH:-}"

v1-byom-api-regression:
	pytest -q \
	  tests/test_optimizer_models_api.py \
	  tests/test_optimizer_scoring_api.py \
	  tests/test_optimizer_proposals_api.py \
	  tests/test_optimizer_workflows_api.py \
	  tests/test_optimizer_economics_api.py \
	  tests/test_optimizer_setup_settings_api.py \
	  tests/test_optimizer_e2e_api.py

v1-canary-smoke:
	bash scripts/run_v1_canary_smoke.sh

v1-canary-workflow:
	CATSCAN_CANARY_RUN_WORKFLOW=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-lifecycle:
	CATSCAN_CANARY_RUN_WORKFLOW=1 CATSCAN_CANARY_RUN_LIFECYCLE=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-go-no-go:
	CATSCAN_CANARY_RUN_WORKFLOW=1 \
	CATSCAN_CANARY_RUN_LIFECYCLE=1 \
	CATSCAN_CANARY_REQUIRE_HEALTHY_READINESS=1 \
	CATSCAN_CANARY_REQUIRE_CONVERSION_READY=1 \
	bash scripts/run_v1_canary_smoke.sh

v1-canary-conversion-ready:
	CATSCAN_CANARY_REQUIRE_CONVERSION_READY=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-pixel:
	CATSCAN_CANARY_RUN_PIXEL=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-webhook-auth:
	CATSCAN_CANARY_RUN_WEBHOOK_AUTH=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-webhook-hmac:
	CATSCAN_CANARY_RUN_WEBHOOK_HMAC=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-webhook-freshness:
	CATSCAN_CANARY_RUN_WEBHOOK_FRESHNESS=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-webhook-rate-limit:
	CATSCAN_CANARY_RUN_WEBHOOK_RATE_LIMIT=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-webhook-security-status:
	CATSCAN_CANARY_RUN_WEBHOOK_SECURITY_STATUS=1 bash scripts/run_v1_canary_smoke.sh

v1-canary-webhook-security:
	CATSCAN_CANARY_RUN_WEBHOOK_AUTH=1 \
	CATSCAN_CANARY_RUN_WEBHOOK_HMAC=1 \
	CATSCAN_CANARY_RUN_WEBHOOK_FRESHNESS=1 \
	CATSCAN_CANARY_RUN_WEBHOOK_RATE_LIMIT=1 \
	CATSCAN_CANARY_RUN_WEBHOOK_SECURITY_STATUS=1 \
	CATSCAN_CANARY_WEBHOOK_RATE_LIMIT_PER_WINDOW=$${CATSCAN_CANARY_WEBHOOK_RATE_LIMIT_PER_WINDOW:-1} \
	CATSCAN_CANARY_WEBHOOK_RATE_LIMIT_WINDOW_SECONDS=$${CATSCAN_CANARY_WEBHOOK_RATE_LIMIT_WINDOW_SECONDS:-60} \
	CATSCAN_CANARY_MIN_SECURED_WEBHOOK_SOURCES=$${CATSCAN_CANARY_MIN_SECURED_WEBHOOK_SOURCES:-1} \
	bash scripts/run_v1_canary_smoke.sh

v1-canary-qps-load-latency:
	CATSCAN_CANARY_RUN_QPS_LOAD_LATENCY=1 \
	CATSCAN_CANARY_QPS_LATENCY_DAYS=$${CATSCAN_CANARY_QPS_LATENCY_DAYS:-14} \
	CATSCAN_CANARY_MAX_SETTINGS_ENDPOINTS_LATENCY_MS=$${CATSCAN_CANARY_MAX_SETTINGS_ENDPOINTS_LATENCY_MS:-8000} \
	CATSCAN_CANARY_MAX_SETTINGS_PRETARGETING_LATENCY_MS=$${CATSCAN_CANARY_MAX_SETTINGS_PRETARGETING_LATENCY_MS:-10000} \
	CATSCAN_CANARY_MAX_HOME_CONFIGS_LATENCY_MS=$${CATSCAN_CANARY_MAX_HOME_CONFIGS_LATENCY_MS:-12000} \
	CATSCAN_CANARY_MAX_HOME_ENDPOINT_EFFICIENCY_LATENCY_MS=$${CATSCAN_CANARY_MAX_HOME_ENDPOINT_EFFICIENCY_LATENCY_MS:-12000} \
	bash scripts/run_v1_canary_smoke.sh

v1-canary-qps-page-slo:
	CATSCAN_CANARY_RUN_QPS_PAGE_SLO=1 \
	CATSCAN_CANARY_QPS_PAGE_SLO_SINCE_HOURS=$${CATSCAN_CANARY_QPS_PAGE_SLO_SINCE_HOURS:-24} \
	CATSCAN_CANARY_QPS_PAGE_SLO_MIN_SAMPLES=$${CATSCAN_CANARY_QPS_PAGE_SLO_MIN_SAMPLES:-1} \
	CATSCAN_CANARY_MAX_QPS_PAGE_P95_FIRST_ROW_MS=$${CATSCAN_CANARY_MAX_QPS_PAGE_P95_FIRST_ROW_MS:-6000} \
	CATSCAN_CANARY_MAX_QPS_PAGE_P95_HYDRATED_MS=$${CATSCAN_CANARY_MAX_QPS_PAGE_P95_HYDRATED_MS:-8000} \
	CATSCAN_CANARY_QPS_PAGE_REQUIRE_API_ROLLUP=$${CATSCAN_CANARY_QPS_PAGE_REQUIRE_API_ROLLUP:-0} \
	bash scripts/run_v1_canary_smoke.sh

v1-canary-qps-page-slo-strict:
	CATSCAN_CANARY_RUN_QPS_PAGE_SLO=1 \
	CATSCAN_CANARY_QPS_PAGE_SLO_SINCE_HOURS=$${CATSCAN_CANARY_QPS_PAGE_SLO_SINCE_HOURS:-24} \
	CATSCAN_CANARY_QPS_PAGE_SLO_MIN_SAMPLES=$${CATSCAN_CANARY_QPS_PAGE_SLO_MIN_SAMPLES:-1} \
	CATSCAN_CANARY_MAX_QPS_PAGE_P95_FIRST_ROW_MS=$${CATSCAN_CANARY_MAX_QPS_PAGE_P95_FIRST_ROW_MS:-6000} \
	CATSCAN_CANARY_MAX_QPS_PAGE_P95_HYDRATED_MS=$${CATSCAN_CANARY_MAX_QPS_PAGE_P95_HYDRATED_MS:-8000} \
	CATSCAN_CANARY_QPS_PAGE_REQUIRE_API_ROLLUP=1 \
	bash scripts/run_v1_canary_smoke.sh

v1-canary-safe:
	CATSCAN_CANARY_RUN_WORKFLOW=1 CATSCAN_CANARY_PROFILE=safe bash scripts/run_v1_canary_smoke.sh

v1-canary-balanced:
	CATSCAN_CANARY_RUN_WORKFLOW=1 CATSCAN_CANARY_PROFILE=balanced bash scripts/run_v1_canary_smoke.sh

v1-canary-aggressive:
	CATSCAN_CANARY_RUN_WORKFLOW=1 CATSCAN_CANARY_PROFILE=aggressive bash scripts/run_v1_canary_smoke.sh

v1-conversion-regression:
	pytest -q \
	  tests/test_conversion_readiness.py \
	  tests/test_conversions_service.py \
	  tests/test_conversions_api.py \
	  tests/test_conversion_ingestion_service.py \
	  tests/test_conversion_connector_fixtures.py \
	  tests/test_v1_canary_smoke.py

phase0-regression:
	pytest -q \
	  tests/test_v1_canary_smoke.py \
	  tests/test_import_foundation_contracts.py \
	  tests/test_data_health_service.py \
	  tests/test_system_data_health_api.py

phase0-dashboard-build:
	npm --prefix dashboard run build -- --webpack

phase0-gate: phase0-regression phase0-dashboard-build

.PHONY: v1-pretargeting-regression
v1-pretargeting-regression: v1-pretargeting-python v1-pretargeting-dashboard

.PHONY: v1-pretargeting-python v1-pretargeting-dashboard
v1-pretargeting-python:
	pytest -q \
	  tests/test_actions_service.py \
	  tests/test_actions_service_apply_refresh.py \
	  tests/test_settings_pretargeting_sync_api.py \
	  tests/test_pretargeting_build_config_row.py \
	  tests/test_pretargeting_repo_query_shapes.py \
	  tests/test_pretargeting_service_cache.py \
	  tests/test_changes_service_cache.py \
	  tests/test_cross_seat_authz_regression.py

v1-pretargeting-dashboard:
	cd dashboard && node_modules/.bin/vitest run src/__tests__/pretargeting-refresh.test.ts

v1-gate: phase0-gate v1-conversion-regression v1-pretargeting-regression

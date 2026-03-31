# S3 Event Trait Validator

## Overview

This script fetches events from the S3 bucket for a given account GUID (or its hash) and validates event attributes against the specifications defined in the reference markdown files.

**Supported Modes:**
- **Client Events (CLIENT-EVENTS)**: Default mode - validates iOS/Android client-side events
- **Backend Events (BACKEND-EVENTS)**: Use `--backend-events` flag - validates server-side events

**Key Point:** For client events, **Event Properties** (Sections 1-6 in reference MD) are validated from `properties`, and **User Attributes** (Section 7) are validated from `context.traits`. Backend events validate only `properties`. The validator automatically reads from the correct JSON path based on the mode.

## Validation Scope

### Attribute Extraction Source

| Mode | Flag | Reads From | What | Example |
|------|------|-----------|------|---------|
| **Client — Event Properties** | _(default)_ | `event.properties` | Sections 1-6 (Custom + Auto-Applied + Placeholders) | `event["properties"]["feature_category"]` |
| **Client — User Attributes** | _(default, auto)_ | `event.context.traits` | Section 7 (Fixed User Attributes) | `event["context"]["traits"]["account_state"]` |
| **Backend Events** | `--backend-events` | `event.properties` | Custom + Auto-Applied + Placeholders | `event["properties"]["change_type"]` |

### What IS Validated:

| Validation Type | Description | Example Failure |
|-----------------|-------------|-----------------|
| **Missing Required** | Required attribute not present | `feature_category` missing |
| **Null Not Allowed** | Attribute is null but shouldn't be | `previous_state: null` |
| **Invalid Data Type** | Wrong type (string/number/boolean) | Expected `boolean`, got `string` |
| **Invalid Enum Value** | Value not in allowed enum list | `"invalid"` not in `[enabled, disabled, ...]` |
| **Invalid Pattern** | Value doesn't match regex pattern | Doesn't match `^[A-Za-z0-9...]+$` |
| **Invalid Min/Max** | Number out of allowed range | Value `-5` is less than `min:0` |

### What is NOT Validated (by default):
- **Auto-applied attributes** (Section 5.1 & 5.2 in reference doc)
- These are implemented uniformly across all events
- Use `--validate-auto-applied` flag to validate these separately
- **Note:** User Attributes (Section 7, `context.traits`) ARE validated in standard mode but NOT in auto-applied mode

## Optimizations

1. **Skip After Validation**: Only validates first N occurrences of each event type (default: 3). Remaining occurrences are skipped to save time.
2. **Verbose Debug Mode**: Shows breakdown of skipped events when using `--verbose`

## Prerequisites

- Python 3.8+
- AWS SSO configured and logged in (see below)
- ReadOnly access to one of these AWS accounts:
  - **Staging:** `your-aws-account-stg` (XXXXXXXXXXXX)
  - **Production:** `your-aws-account-prd` (XXXXXXXXXXXX)

```bash
pip install -r requirements.txt
```

### AWS SSO Configuration (One-Time Setup)

If AWS SSO is not already configured locally, follow these steps:

**Step 1:** Run AWS SSO configuration:
```bash
aws configure sso
```

**Step 2:** Follow the prompts:

| Prompt | Value |
|--------|-------|
| SSO session name | Any name (e.g., `your-aws-profile`) |
| SSO start URL | `https://d-xxxxxxxxxx.awsapps.com/start` (find this in AWS access portal first page) |
| SSO region | `eu-west-1` |
| Scopes | Press Enter (default) |

**Step 3:** When prompted "There are XX AWS accounts available to you":
- Select either staging (`XXXXXXXXXXXX`) or production (`XXXXXXXXXXXX`) account
- Select the role (e.g., `ReadOnly`)
- Give a profile name (e.g., `your-aws-profile-stg`)

**Step 4:** Verify configuration:
```bash
# Login
aws sso login --profile <your-profile>

# Verify identity
aws sts get-caller-identity --profile <your-profile>

# Test S3 access
aws s3 ls s3://your-stg-legacy-bucket --profile <your-profile>
```

Once S3 access is verified, AWS SSO is configured. Proceed with running the script.

### AWS SSO Login (Before Each Session)

If SSO session has expired, re-authenticate:

```bash
aws sso login --profile <your-profile-name>
```

## Client vs Backend Events

### Sync IDs by Event Type

The script uses different S3 sync IDs depending on the event type:

| Event Type | Environment | Platform | Sync ID |
|------------|-------------|----------|---------|
| **Client** | Staging | iOS | `your-stg-ios-sync-id` |
| **Client** | Staging | Android | `your-stg-android-sync-id` |
| **Client** | Prod | iOS | `your-prd-ios-sync-id` |
| **Client** | Prod | Android | `your-prd-android-sync-id` |
| **Backend** | Staging | _(single — no platform split)_ | `your-stg-backend-sync-id` |
| **Backend** | Prod | _(single — no platform split)_ | `your-prd-backend-sync-id` |

> **Note:** Backend events use a single sync ID regardless of `--platform` flag. When `--backend-events` is used, the `--platform` flag is ignored.

### S3 Buckets

Events are stored across two S3 buckets with a cutoff date of **YYYY-MM-DD**:

| Bucket | Environment | Date Range | Notes |
|--------|-------------|-----------|-------|
| `your-stg-legacy-bucket` | Staging | Before YYYY-MM-DD | Legacy (POC) bucket |
| `your-stg-bucket` | Staging | YYYY-MM-DD onwards | Current bucket |
| `your-prd-legacy-bucket` | Prod | Before YYYY-MM-DD | Legacy (POC) bucket |
| `your-prd-bucket` | Prod | YYYY-MM-DD onwards | Current bucket |

The script **automatically** selects the correct bucket per date. If your date range spans the cutoff (e.g. Feb 20 to Mar 1), it will scan the legacy bucket for dates before Feb 24 and the current bucket for Feb 24 onwards. This applies to both client and backend events.

### Reference Documents

| Event Type | Reference File | Ticket |
|------------|----------------|--------|
| **Client** | `COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md` | CLIENT-EVENTS |
| **Backend** | `COMPLETE_BACKEND_EVENT_ATTRIBUTE_REFERENCE.md` | BACKEND-EVENTS |

### Backend Events Covered

| Event ID | Event Name |
|----------|------------|
| 0013 | Service Monitoring Changed |
| 4001 | User Account Changed |
| 4002 | Device Registered |
| 4003 | Device Disabled |
| 4004 | ATT CSI Notification Received |
| 4005 | Micropush Threat Alert Sent |

## Usage

### Required Arguments

| Argument | Description |
|----------|-------------|
| `--account-guid` OR `--account-guid-hash` | Account identifier(s), comma-separated for multiple (one required) |
| `--aws-profile` | AWS SSO profile name. Optional — omit when running via GitHub Actions (credentials injected via environment variables automatically) |

### Basic Examples

```bash
# CLIENT EVENTS (default)
# With raw account GUID (gets hashed automatically)
python3 s3_event_trait_validator.py \
    --account-guid "abc123-def456-ghi789" \
    --aws-profile "your-profile-name"

# With pre-hashed account GUID (used directly)
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb4841602bf60d10cd27e933a37b3724ae5d682a6361bc84775b3b4dc1" \
    --aws-profile "your-profile-name"

# BACKEND EVENTS (use --backend-events flag)
python3 s3_event_trait_validator.py \
    --account-guid "abc123-def456-ghi789" \
    --aws-profile "your-profile-name" \
    --backend-events

# Backend events with HTML report
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb..." \
    --aws-profile "your-profile-name" \
    --backend-events \
    --html backend_validation_report.html

# PRODUCTION ENVIRONMENT (use --prod flag, works with both client and backend)
python3 s3_event_trait_validator.py \
    --account-guid "abc123-def456-ghi789" \
    --aws-profile "your-prd-profile" \
    --prod

# Prod + Backend events
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb..." \
    --aws-profile "your-prd-profile" \
    --backend-events \
    --prod

# MULTIPLE ACCOUNTS (comma-separated, single combined report)
python3 s3_event_trait_validator.py \
    --account-guid "guid1-abc,guid2-def,guid3-ghi" \
    --aws-profile "your-profile-name"

# Multiple pre-hashed accounts
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb...,a3b2c1d0..." \
    --aws-profile "your-profile-name" \
    --html multi_account_report.html
```

### Date Range Options

```bash
# Today only (default)
python3 s3_event_trait_validator.py \
    --account-guid "abc123" \
    --aws-profile "your-profile"

# Last 7 days
python3 s3_event_trait_validator.py \
    --account-guid "abc123" \
    --aws-profile "your-profile" \
    --days-back 6

# Specific date range
python3 s3_event_trait_validator.py \
    --account-guid "abc123" \
    --aws-profile "your-profile" \
    --start-date 2025-01-15 \
    --end-date 2025-01-20
```

### Full Example with All Options

```bash
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb..." \
    --aws-profile "your-aws-profile-stg" \
    --platform ios \
    --start-date 2025-01-26 \
    --end-date 2025-01-30 \
    --validate-count 5 \
    --output my_report.json \
    --html my_report.html \
    --verbose
```

## All Parameters

| Parameter | Required | Default | Description |
|-----------|----------|---------|-------------|
| `--account-guid` | One of these | - | Raw Account GUID(s), comma-separated for multiple (will be SHA256 hashed) |
| `--account-guid-hash` | required | - | Pre-hashed Account GUID(s), comma-separated for multiple (used directly as userId) |
| `--aws-profile` | No | `None` | AWS SSO profile name. Optional — omit when running via GitHub Actions (env-based credentials used automatically) |
| `--platform` | No | `ios` | Platform: `ios`, `android`, or `both` |
| `--days-back` | No | `0` | Days to look back from today (0=today only) |
| `--start-date` | No | - | Start date for range (YYYY-MM-DD) |
| `--end-date` | No | - | End date for range (YYYY-MM-DD) |
| `--validate-count` | No | `3` | Validate only first N occurrences of each event type (also controls sample count for `--validate-auto-applied`) |
| `--max-files-per-day` | No | `0` | Limit .gz files per day (0=all) |
| `--reference-md` | No | See below | Path to reference markdown file |
| `--output` | No | `validation_report.json` | Output JSON report path |
| `--html` | No | - | Generate HTML report (optional: specify filename, default: `validation_report.html`) |
| `--validate-auto-applied` | No | `False` | Validate only auto-applied attributes (Section 5.1 & 5.2). Skips all other validations. |
| `--include-events` | No | - | Comma-separated list of event names to force-include in auto-applied validation. Only valid with `--validate-auto-applied`. |
| `--backend-events` | No | `False` | Validate backend events (BACKEND-EVENTS) instead of client events (CLIENT-EVENTS). Uses different sync IDs and reference MD. |
| `--prod` | No | `False` | Validate against production environment. Default is staging. Uses prod S3 buckets and prod sync IDs. |
| `--verbose` | No | `False` | Show detailed debug info including skipped events breakdown |

**Default Reference Paths:**
- **Client Events:** `COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md`
- **Backend Events:** `COMPLETE_BACKEND_EVENT_ATTRIBUTE_REFERENCE.md`

## Date Options Rules

| Scenario | Valid? |
|----------|--------|
| `--days-back 5` | ✓ |
| `--start-date 2025-01-01 --end-date 2025-01-15` | ✓ |
| No date args (defaults to today) | ✓ |
| `--days-back 5 --start-date 2025-01-01` | ✗ Error - cannot use both |
| `--start-date 2025-01-01` (no end-date) | ✗ Error - need both |

## How Validation Works

### Step 1: Parse the MD File

The script reads the appropriate reference MD file based on mode and extracts:
- **Client mode**: `COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md`
- **Backend mode**: `COMPLETE_BACKEND_EVENT_ATTRIBUTE_REFERENCE.md`

Extracted data includes:
- Event name, ID, type, placeholders
- Custom attributes with: `Required`, `Allow Null`, `Data Type`, `Validation`, `Validation Value`
- Placeholder definitions with their attributes

### Step 2: Fetch Events from S3

- Hashes account_guid using SHA256 (or uses pre-hashed value)
- Scans S3 bucket for matching events by userId
- Filters events for the specified date range

### Step 3: Validate Each Event

For each event occurrence, checks:

```
CLIENT EVENTS (default) — Event Properties:
┌─────────────────────────────────────────────────────────────┐
│  Event: "Feature State Changed" from S3                     │
│  properties: {            ◄── Validates Event Properties    │
│    "feature_category": "calls and texts",                   │
│    "feature_name": "call filtering",                        │
│    "previous_state": "enabled",                             │
│    "new_state": "disabled"                                  │
│  }                                                          │
└─────────────────────────────────────────────────────────────┘

CLIENT EVENTS (default) — User Attributes:
┌─────────────────────────────────────────────────────────────┐
│  Event: "Feature State Changed" from S3                     │
│  context: {                                                 │
│    traits: {              ◄── Validates User Attributes     │
│      "account_state": "active",                             │
│      "subscription.plan_tier": "advanced",                  │
│      "att_customer": true                                   │
│    }                                                        │
│  }                                                          │
└─────────────────────────────────────────────────────────────┘

BACKEND EVENTS (--backend-events):
┌─────────────────────────────────────────────────────────────┐
│  Event: "User Account Changed" from S3                      │
│  properties: {            ◄── Validates from here           │
│    "change_type": "update",                                 │
│    "account_state.previous": "active",                      │
│    "subscription.plan_tier.new": "advanced"                 │
│  }                                                          │
└─────────────────────────────────────────────────────────────┘
                            ↓
┌─────────────────────────────────────────────────────────────┐
│  Validation Checks:                                         │
│                                                             │
│  1. Missing Required?                                       │
│     → feature_category: Required=yes ✓ Present              │
│     → previous_state: Required=yes ✓ Present                │
│                                                             │
│  2. Null Not Allowed?                                       │
│     → All values non-null ✓                                 │
│                                                             │
│  3. Data Type?                                              │
│     → feature_category: string ✓ Is string                  │
│                                                             │
│  4. Enum Value?                                             │
│     → feature_category: "calls and texts"                   │
│       Allowed: [calls and texts, network, device, ...]      │
│       ✓ Valid                                               │
│                                                             │
│  5. Pattern? (if applicable)                                │
│     → screen_name matches ^[A-Za-z0-9...]+$ ✓               │
│                                                             │
│  6. Min/Max? (if applicable)                                │
│     → alerts.count >= 0 ✓                                   │
└─────────────────────────────────────────────────────────────┘
```

## Output

### Console Output Example

```
======================================================================
S3 EVENT PROPERTIES VALIDATOR - CLIENT EVENTS (CLIENT-EVENTS)
ENVIRONMENT: STAGING
======================================================================

[CONFIG] Validate first 3 occurrence(s) of each event type
[CONFIG] Skip remaining occurrences to save time
[CONFIG] Auto-applied attributes (Section 5.1 & 5.2) are EXCLUDED
[CONFIG] Validating properties (CLIENT EVENTS (CLIENT-EVENTS))
[CONFIG] Date range: 2025-01-26 to 2025-01-30

[PARSER] Loaded 46 events
[PARSER]   - 25 events have custom attributes
[PARSER]   - 37 events use placeholders
[PARSER] Loaded 19 placeholder definitions

[S3 FETCHER] Target userId: 719c54eb...
[S3 FETCHER] Using AWS profile: your-profile
[S3 FETCHER] Scanning dates: 2025-01-26, 2025-01-27, 2025-01-28

[IOS] Sync ID: your-stg-ios-sync-id (client)
  [2025-01-26] Found 35 .gz files
  [2025-01-27] Found 213 .gz files

[S3 FETCHER] Total events fetched: 1439

======================================================================
VALIDATING EVENT-SPECIFIC ATTRIBUTES IN PROPERTIES
======================================================================

[EXECUTION SUMMARY]
  Total Events Fetched: 1439
  Unique Event Types Seen: 19
  Actually Validated: 45
  Skipped (identify/unknown): 1200
  Skipped (already validated): 194
  Time Saved: ~194 validations skipped!

[VALIDATION RESULTS]
  Valid: 42
  Invalid: 3
  Pass Rate: 93.3%

[BY EVENT TYPE]
----------------------------------------------------------------------
  ✓ [0002] Permissions Changed:
      Occurrences: 13 total, 3 validated, 10 skipped
      Results: 3 valid, 0 invalid
  ✓ [0003] Feature State Changed:
      Occurrences: 14 total, 3 validated, 11 skipped
      Results: 3 valid, 0 invalid
  ✗ [0012] Threat Alert:
      Occurrences: 5 total, 3 validated, 2 skipped
      Results: 1 valid, 2 invalid
      Placeholders: identity_type, kpi_garbage
      ✗ Missing Required: threat_category
      ✗ Invalid Enum Value: action
  ✗ [0019] Daily Checkin:
      Occurrences: 3 total, 3 validated, 0 skipped
      Results: 2 valid, 1 invalid
      ✗ Invalid Min/Max: identity_monitoring.alerts.count
----------------------------------------------------------------------

[OUTPUT] Report saved to: validation_report.json

======================================================================
VALIDATING USER ATTRIBUTES IN context.traits (Section 7)
======================================================================

[USER-ATTRS] Validating context.traits against 78 User Attributes (Section 7)
  ✅ PASS Permissions Changed (13 instances)
  ✅ PASS Feature State Changed (14 instances)
  ✅ PASS Daily Checkin (3 instances)
  ...

[USER-ATTRS] Results: 19 passed, 0 failed out of 19 event types

[OUTPUT] User Attributes JSON saved to: validation_report_user_attributes.json
======================================================================

✓ EVENT PROPERTIES PASSED: All 42 validated events have valid properties
✓ USER ATTRIBUTES PASSED: All 19 event types have valid context.traits
```

### Understanding "Skipped" Events

| Skip Type | Meaning |
|-----------|---------|
| `Skipped (identify/unknown)` | Event type is `identify` or not a track/screen event |
| `Skipped (already validated)` | Already validated N occurrences of this event type |

**Example:** If "Feature State Changed" shows `14 total, 3 validated, 11 skipped`:
- 3 complete event payloads were validated (ALL attributes checked with ALL validation types)
- 11 were skipped because we already validated 3 (same implementation, no need to repeat)

### JSON Report Structure

```json
{
  "metadata": {
    "account_guid": "abc123-def456",
    "user_id_hash": "719c54eb...",
    "platform": "ios",
    "date_config": {
      "mode": "date_range",
      "days_back": null,
      "start_date": "2025-01-26",
      "end_date": "2025-01-30"
    },
    "validate_count_per_event": 3,
    "validation_target": "properties",
    "environment": "staging",
    "timestamp": "2025-02-04T17:30:00.123456",
    "validation_scope": "Custom + Placeholder attributes in properties (excludes auto-applied)"
  },
  "summary": {
    "total_events": 1439,
    "total_unique_events": 19,
    "validated_count": 45,
    "skipped_untrackable": 1200,
    "skipped_already_validated": 194,
    "total_valid": 42,
    "total_invalid": 3,
    "pass_rate": "93.3%"
  },
  "by_event": {
    "Feature State Changed": {
      "event_id": "0003",
      "placeholders": [],
      "total_occurrences": 14,
      "validated": 3,
      "valid": 3,
      "invalid": 0,
      "skipped_after_validation": 11,
      "issues": {
        "missing_required": [],
        "null_not_allowed": [],
        "invalid_data_type": [],
        "invalid_enum_value": [],
        "invalid_pattern": [],
        "invalid_minmax": []
      }
    },
    "Threat Alert": {
      "event_id": "0012",
      "placeholders": ["identity_type", "kpi_garbage"],
      "total_occurrences": 5,
      "validated": 3,
      "valid": 1,
      "invalid": 2,
      "skipped_after_validation": 2,
      "issues": {
        "missing_required": ["threat_category"],
        "null_not_allowed": [],
        "invalid_data_type": [],
        "invalid_enum_value": ["action"],
        "invalid_pattern": [],
        "invalid_minmax": []
      }
    }
  }
}
```

## HTML Report (Optional)

Generate a professional, styled HTML report by adding the `--html` flag:

```bash
# Default filename (validation_report.html)
python3 s3_event_trait_validator.py ... --html

# Custom filename
python3 s3_event_trait_validator.py ... --html my_report.html
```

### HTML Report Features

| Feature | Description |
|---------|-------------|
| **Modern Dark Theme** | Professional gradient-based design |
| **Summary Cards** | Visual metrics for Total Events, Unique Types, Valid, Invalid, Not Triggered, Pass Rate |
| **Event Coverage** | Shows ALL events from reference doc grouped by category |
| **Collapsible Sections** | Click category headers to expand/collapse |
| **Status Indicators** | ✓ Valid (green), ✗ Invalid (red), ○ Not Triggered (gray) |
| **Issue Details** | Failed validation details shown inline |
| **Placeholder Tags** | Visual tags showing which placeholders each event uses |
| **Pass Rate Bar** | Visual progress indicator with color coding |
| **Execution Time** | Displayed in header alongside generation timestamp |
| **Event Dates** | Shows event trigger date (single or range) per event row |
| **User Attributes Section** | Separate section for context.traits validation with matching card layout |

### Event Coverage Categories

The HTML report groups all 46 defined events into categories:

- **KPI Events (0XXX)**: Device Registered, Permissions Changed, Feature State Changed, etc.
- **Click Events (1XXX)**: Data Copied, Navigation Click, UI Interaction
- **Screen View Events (2XXX)**: Screen, Pre-Auth Screen, Home Dashboard, Cards, Modals, etc.
- **Other Events (3XXX)**: App Opened, App Closed

Each event shows:
- Event ID and name
- Validation status (Valid / Invalid / Not Triggered)
- Count of validated/valid/invalid occurrences
- Placeholders used
- Detailed issues for invalid events

## Auto-Applied Attribute Validation

Validate auto-applied attributes (Section 5.1 & 5.2) separately using the `--validate-auto-applied` flag:

```bash
# Basic usage - samples 3 events of each type
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb..." \
    --aws-profile "your-profile" \
    --validate-auto-applied

# With HTML report
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb..." \
    --aws-profile "your-profile" \
    --validate-auto-applied \
    --html auto_applied_report.html

# Sample 5 events instead of default 3
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb..." \
    --aws-profile "your-profile" \
    --validate-auto-applied \
    --validate-count 5

# Force-include specific events in sampling
python3 s3_event_trait_validator.py \
    --account-guid-hash "719c54eb..." \
    --aws-profile "your-profile" \
    --validate-auto-applied \
    --include-events "App Updated,Vault Unlocked"
```

### Force-Include Events (`--include-events`)

By default, auto-applied validation randomly samples N events. Use `--include-events` to ensure specific events are always included:

- Events in the list are prioritized first (one instance per event name)
- Remaining slots are filled with random samples
- If you have 3 sample slots and 2 forced events → 2 forced + 1 random
- Only valid when used with `--validate-auto-applied`

**Example:** To always validate "App Updated" and "Vault Unlocked":
```bash
--validate-auto-applied --include-events "App Updated,Vault Unlocked"
```

### What This Mode Does

1. **Groups** all events by unique event name within each category
2. **Validates** each unique event type (up to `--validate-count` types)
3. **Retry-Until-Pass**: For each event type, tries ALL available instances until one passes
   - Handles intermittent failures where early-fired events have incomplete `context.traits`
   - Only shows failure if ALL instances of an event type fail
4. **Validates** Section 5.1 attributes for Custom Events (KPI, Click, Other)
5. **Validates** Section 5.2 attributes for Screen View Events
6. **Skips** all custom/placeholder attribute validation
7. **Skips** User Attributes validation (Section 7) — already covered in standard mode

### Auto-Applied Attributes Checked

| Section | Event Types | Attributes |
|---------|-------------|------------|
| **5.1** | Custom Events (KPI, Click, Other) | 42 attributes including `device.internal_build`, `account_guid_hash`, `vault_unlocked`, `identities.counts.key-value_list`, etc. |
| **5.2** | Screen View Events | 42 attributes (similar to 5.1 but specific to screen views) |

### Console Output Example

```
======================================================================
S3 EVENT PROPERTIES VALIDATOR - CLIENT EVENTS (CLIENT-EVENTS)
ENVIRONMENT: STAGING
======================================================================

[MODE] Auto-Applied Attribute Validation (Section 5.1 & 5.2) - properties
[CONFIG] Sample 3 Custom Events + 3 Screen View Events

[AUTO-APPLIED] Validating 3 Custom Event types (Section 5.1) - checking properties...
  ✓ Feature State Changed: 42/42 attributes valid
  ✓ Password Generated: 42/42 attributes valid
  ✓ Data Copied: 42/42 attributes valid

[AUTO-APPLIED] Validating 3 Screen View Event types (Section 5.2) - checking properties...
  ✓ Pre-Auth Screen: 42/42 attributes valid
  ✓ Card: 42/42 attributes valid
  ✓ Modal: 42/42 attributes valid

[EXECUTION SUMMARY]
  Custom Events Available: 12
  Custom Events Sampled: 3
  Screen View Events Available: 11
  Screen View Events Sampled: 3

[VALIDATION RESULTS]
  Total Valid: 6
  Total Invalid: 0
  Pass Rate: 100.0%
```

### JSON Report Structure (Auto-Applied Mode)

```json
{
  "metadata": {
    "validation_mode": "auto_applied",
    "sample_count": 3,
    "validation_scope": "Auto-applied attributes only (Section 5.1 & 5.2)"
  },
  "summary": {
    "total_events": 239,
    "custom_events_sampled": 3,
    "custom_attrs_checked": 42,
    "screen_view_events_sampled": 3,
    "screen_view_attrs_checked": 42,
    "total_valid": 5,
    "total_invalid": 1,
    "pass_rate": "83.3%"
  },
  "custom_events": {
    "results": [
      {
        "event_name": "Feature State Changed",
        "valid": true,
        "total_attrs": 42,
        "valid_attrs": 42,
        "invalid_attrs": 0
      }
    ]
  },
  "screen_view_events": {
    "results": [...]
  }
}
```

## Troubleshooting

### "Unable to locate credentials"
```bash
# Login to AWS SSO first
aws sso login --profile <your-profile-name>
```

### No Events Found
- Verify the account GUID / hash is correct
- Check if events exist for the specified date range
- Try expanding the date range with `--days-back` or `--start-date`/`--end-date`

### Reference Document Not Found
- Verify the path to `COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md`
- Use `--reference-md` to specify custom path

### Too Many Events Skipped
- Use `--verbose` to see breakdown of why events are skipped
- Check if event names in S3 match names in reference document

### Validation Failures
- **Missing Required**: Check if the attribute is being sent in the event payload
- **Invalid Enum Value**: Check if the value matches one of the allowed enum values (case-insensitive)
- **Invalid Data Type**: Check if the value type matches (string/number/boolean)
- **Invalid Min/Max**: Check if numeric value is within the allowed range

## Related Files

- **Client Events Reference:** `COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md` (CLIENT-EVENTS)
- **Backend Events Reference:** `COMPLETE_BACKEND_EVENT_ATTRIBUTE_REFERENCE.md` (BACKEND-EVENTS)
- **Original S3 Fetcher**: `hightouch-event-validation/python/s3-event-fetcher.py`
- **JIRA Tickets**: CLIENT-EVENTS (Client Events), BACKEND-EVENTS (Backend Events)

---

## Event Coverage Status

This section documents the validation coverage status of all events defined in the SDK Data Plan.

### Legend

| Symbol | Status | Description |
|--------|--------|-------------|
| 🟢 | Validated | Successfully triggered and validated |
| 🔴 | Not Validated | Unable to validate or not required (Android-only, not implemented, etc.) |

### Coverage Summary

| Category | Total  | 🟢 Validated | 🔴 Not Validated | Coverage |
|----------|--------|--------------|------------------|----------|
| KPI Events (0XXX) | 24     | 18           | 6                | 75%      |
| Click Events (1XXX) | 4      | 4            | 0                | 100%     |
| Screen View Events (2XXX) | 17     | 16           | 1                | 94%      |
| Other Events (3XXX) | 1      | 1            | 0                | 100%     |
| **TOTAL** | **46** | **39**       | **7**            | **85%**  |

---

### KPI Events (0XXX)

| ID | Event Name | Status | Notes |
|----|------------|--------|-------|
| 0001 | Device Registered | 🟢 | |
| 0002 | Permissions Changed | 🟢 | |
| 0003 | Feature State Changed | 🟢 | |
| 0005 | Reverse Number Searched | 🟢 | |
| 0006 | Recovery Key Downloaded | 🔴 | Not implemented for mParticle as well |
| 0007 | Password Account Changed | 🟢 | |
| 0008 | Password Generated | 🟢 | |
| 0009 | Vault Unlocked | 🟢 | |
| 0010 | Autofill Performed | 🟢 | |
| 0011 | Identity Changed | 🟢 | |
| 0012 | Threat Alert | 🟢 | |
| 0013 | Service Monitoring Changed | 🟢 | |
| 0014 | App Scan | 🔴 | Android Only |
| 0015 | Push Message | 🟢 | |
| 0017 | $experiment_started | 🔴 | N/A |
| 0018 | Device Security Feature Used | 🔴 | Android Only |
| 0019 | Daily Checkin | 🟢 | |
| 0020 | User Account Changed | 🟢 | |
| 0021 | Call Reported | 🟢 | |
| 0022 | Block List Updated | 🟢 | |
| 0023 | Incoming Call Blocked | 🔴 | Unable to trigger |
| 0024 | App Updated | 🟢 | |
| 0025 | Background Process | 🟢 | |
| 0026 | In App Subscription Purchased | 🔴 | Not implemented for mParticle as well |

### Click Events (1XXX)

| ID | Event Name | Status | Notes |
|----|------------|--------|-------|
| 1001 | Data Copied | 🟢 | |
| 1002 | Navigation Click | 🟢 | |
| 1003 | UI Interaction | 🟢 | |
| 1004 | External Link Click | 🟢 | |

### Screen View Events (2XXX)

| ID | Event Name | Status | Notes |
|----|------------|--------|-------|
| 2001 | Screen | 🟢 |  |
| 2002 | Pre-Auth Screen | 🟢 | |
| 2003 | Home Dashboard Screen | 🟢 | |
| 2004 | Calls and Texts Screen | 🟢 | |
| 2005 | Identity and Password Screen | 🟢 | |
| 2006 | Network Screen | 🟢 | |
| 2007 | Finance Screen | 🟢 | |
| 2007 | Chrome Overlay | 🔴 | Android Only |
| 2007 | Safari Dialog | 🟢 | |
| 2007 | Safari Extension Sheet | 🟢 | |
| 2008 | Device Screen | 🟢 | |
| 2008 | Upsell Screen | 🟢 | |
| 2101 | Card | 🟢 | |
| 2102 | Modal | 🟢 | |
| 2103 | Drawer | 🟢 | |
| 2104 | Toast | 🟢 | |
| 2105 | Autofill Flow | 🟢 | |

### Other Events (3XXX)

| ID | Event Name | Status | Notes |
|----|------------|--------|-------|
| 3001 | Form Submitted | 🟢 | |

---

### Events Not Validated (Summary)

| ID | Event Name | Reason |
|----|------------|--------|
| 0006 | Recovery Key Downloaded | Not implemented for mParticle as well |
| 0014 | App Scan | Android Only |
| 0017 | $experiment_started | N/A |
| 0018 | Device Security Feature Used | Android Only |
| 0023 | Incoming Call Blocked | Unable to trigger |
| 0026 | In App Subscription Purchased | Not implemented for mParticle as well |
| 2007 | Chrome Overlay | Android Only |

---

## Author

Author - QE

---

## Changelog

### 2026-03-24 (Latest)

**GitHub Actions Support (GH-ACTIONS)**
- `--aws-profile` changed from required to optional (default: `None`)
- When omitted, boto3 falls back to environment-based AWS credentials automatically
- Enables GitHub Actions workflow to authenticate via `aws-actions/configure-aws-credentials` without a local SSO profile
- Local usage with `--aws-profile` remains unchanged
### 2026-03-12

**Enhancements & Fixes**
- **Environment label** shown in HTML report header (e.g., `🌐 PROD` or `🌐 STAGING`)
- **Execution time** now shown in human-readable format (`3m 24.9s` instead of `204.9s`) in both console and HTML report header
- **Date of Event** shown per event in HTML report — single date if one occurrence, date range if multiple (e.g., `📅 2026-03-01 → 2026-03-05`). Applies to both Event Properties and User Attributes sections
- **User Attributes HTML** now matches Event Properties styling: summary cards grid (Event Types, Valid, Invalid, Attributes Checked, Pass Rate), styled header banner, collapsible category box, and consistent error message format
- **Error message format** in User Attributes now matches Event Properties format (e.g., `INVALID_DATA_TYPE: attr (expected: type, got: type, value: 'val')` instead of `TYPE_MISMATCH: attr expected type, got type (val)`)
- **Parser fix**: Section 7 table headers with padded column widths (from Google Sheets export) are now correctly detected

### 2026-03-11

**Event Properties / User Attributes Split (CLIENT-EVENTS)**
- Client events now validate **Event Properties** (Sections 1-6) from `properties` instead of `context.traits`
- New **User Attributes validation** (Section 7) added — validates 78 fixed attributes from `context.traits`
- User Attributes validation runs automatically in standard mode (no extra flag needed)
- User Attributes validation is **skipped** in auto-applied mode (`--validate-auto-applied`)
- Combined HTML report: User Attributes results appear as a new section at the bottom of the standard HTML report
- Separate `_user_attributes.json` file generated alongside the standard JSON report
- Exit code reflects both: fails if either Event Properties OR User Attributes have failures
- Backend mode is completely unaffected by these changes
- Reference MD updated: Sections 1-6 marked as "validated under `properties`", new Section 7 for User Attributes

### 2026-03-06

**Backend Sync ID Collapsed**
- Backend events now use a single sync ID (`your-stg-backend-sync-id`) — no iOS/Android split
- `--platform` flag is ignored when `--backend-events` is used (with a console note)
- Eliminates duplicate scanning that occurred when using `--platform both` with backend events

**S3 Bucket Auto-Split**
- Events before YYYY-MM-DD are in legacy bucket (POC), events from YYYY-MM-DD onwards are in current bucket
- Script automatically selects the correct bucket per date — no manual flag needed
- Date ranges spanning the cutoff are handled seamlessly (e.g. Feb 20 to Mar 1)
- Applies to both client and backend event modes
- Console output shows `(legacy)` label for files from the old bucket

**Production Environment Support**
- Added `--prod` flag to validate against production S3 buckets and sync IDs
- Default remains staging when `--prod` is not passed
- Prod buckets: `your-prd-bucket` / `your-prd-legacy-bucket`
- Prod sync IDs: Client iOS `your-prd-ios-...`, Client Android `your-prd-android-...`, Backend `your-prd-backend-...`
- Console banner and JSON/HTML report metadata include environment label
- Bucket auto-split (legacy vs current) works identically for both environments

**Multi-Account Support**
- `--account-guid` and `--account-guid-hash` now accept comma-separated values for multiple accounts
- Events from all accounts are fetched and merged into a single combined report
- Console shows per-account fetch progress with numbered labels
- JSON/HTML reports store all account GUIDs and user ID hashes
- Single account usage remains unchanged (no breaking changes)

### 2026-03-03

**Critical Fix: Backend Events Validate `properties` Instead of `context.traits`**
- Backend events (`--backend-events`) now correctly read attributes from top-level `properties` object
- Client events (default) continue to read from `context.traits`
- This applies to both `EventTraitValidator` (standard mode) and `AutoAppliedValidator` (`--validate-auto-applied` mode)
- All console output, HTML reports, and JSON reports now dynamically show the correct validation target (`properties` or `context.traits`) based on mode
- HTML report title, subtitle, issues header, footer, and `<title>` tag all reflect the correct ticket (`BACKEND-EVENTS` for backend, `CLIENT-EVENTS` for client)

**Removed Issue Truncation**
- HTML reports now show ALL validation issues per event (previously capped at 5 with "... and N more issues")
- Console output in auto-applied mode now shows all issues (previously capped at 5)
- Console output in standard mode now shows all issues (previously capped at 15)

### 2026-02-10

**New Feature: Backend Events Support (BACKEND-EVENTS)**
- Added `--backend-events` flag to validate server-side backend events
- Backend events use separate sync IDs:
  - iOS: `084cfcfd-a9f4-4cef-8688-ce838c2a4729`
  - Android: `your-stg-backend-sync-id`
- Automatically selects correct reference MD based on mode:
  - Client: `COMPLETE_EVENT_ATTRIBUTE_REFERENCE.md`
  - Backend: `COMPLETE_BACKEND_EVENT_ATTRIBUTE_REFERENCE.md`
- Backend events covered: Service Monitoring Changed (0013), User Account Changed (4001), Device Registered (4002), Device Disabled (4003), ATT CSI Notification Received (4004), Micropush Threat Alert Sent (4005)
- Parser updated to handle `# 1. BACKEND EVENTS` section in reference MD
- Console output now shows event type: `[IOS] Sync ID: xxx (client)` or `[IOS] Sync ID: xxx (backend)`

### 2026-02-09

**Major Changes:**
- **Validates `context.traits` instead of `properties`**: CLIENT-EVENTS requirement - iOS sends user-level attributes in `context.traits`, and this validator now specifically checks that object.
- **Retry-Until-Pass for Auto-Applied Validation**: For each unique event type, the validator now tries ALL available instances until one passes. This handles intermittent failures where early-fired events (before app fully initializes) have incomplete `context.traits`. Only shows failure if ALL instances fail.
- **Customer ID in Auto-Applied HTML Report**: The Configuration section now displays the full Customer ID (userId hash) for traceability.

**Bug Fixes:**
- **Wrapped S3 Format Support**: Fixed validator not finding events stored in wrapped format (events inside `payload` field). S3 contains both wrapped (~78%) and direct (~22%) format events - now both are properly processed.
- **Screen Event Name Mapping**: Fixed screen events with explicit `name` field (e.g., "Autofill Flow", "Safari Dialog", "Safari Extension Sheet") being incorrectly mapped by `element.object_type` instead of their actual name.

**New Features:**
- **`--include-events` argument**: Force-include specific events in auto-applied validation sampling. Only valid with `--validate-auto-applied`.
- **Days Back Date Display**: HTML report now shows actual dates covered (e.g., "2 (0=today) → 2026-02-07, 2026-02-08, 2026-02-09") for better traceability when reviewing old reports.

**Coverage Improvements:**
- Now successfully validating: Autofill Performed, User Account Changed, Safari Dialog, Safari Extension Sheet
- Coverage increased from 71% to 79%

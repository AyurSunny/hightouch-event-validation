# COMPLETE BACKEND EVENT ATTRIBUTE REFERENCE
**Source:** SDK Data Plan (replace with your spec name)
**Generated:** Sample Template
**Status:** Skeleton - Attributes to be filled from your specification

---

## TABLE OF CONTENTS

1. [Backend Events](#1-backend-events)
2. [Auto-Applied Attributes](#2-auto-applied-attributes)
3. [Placeholder Definitions](#3-placeholder-definitions)

---

# 1. BACKEND EVENTS

## 0001 - Service Configuration Changed
**Type:** Custom Other
**Description:** When a user makes changes to the services they are using
**Placeholders:** `<backend_common>`

### Custom Attributes

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| change_type | string | no | yes | Indicates the type of change | enum | added, deleted, edited, revoked |
| service_name | string | no | yes | The service that was changed | | |
| service_category | string | no | no | Category of the service | enum | monitoring, alerts, reports |

---

## 4001 - User Account Changed
**Type:** Custom Other
**Description:** When the account state, subscription, or plan changes
**Placeholders:** `<account_id_required>`, `<backend_common>`

### Custom Attributes

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| change_type | string | no | yes | The type of change made to the account | enum | creation, update, suspension, deletion |
| account_state.previous | string | yes | yes | Account status before the change | enum | active, suspended, deleted |
| account_state.new | string | no | yes | Account status after the change | enum | active, suspended, deleted |
| plan.previous | string | yes | no | Previous subscription plan | | |
| plan.new | string | no | no | New subscription plan | | |

---

# 2. AUTO-APPLIED ATTRIBUTES

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| server_timestamp | string | no | yes | Server-side UTC timestamp | | DateTime |
| source_system | string | no | yes | System that generated the event | | |
| api_version | string | no | no | API version used | | |

---

# 3. PLACEHOLDER DEFINITIONS

## `<backend_common>`

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| event_id | string | no | yes | Unique event type identifier | | |
| correlation_id | string | no | no | ID to correlate related events | | |

## `<account_id_required>`

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| account_guid | string | no | yes | Unique account identifier (GUID) | | |
| account_region | string | no | no | Region of the account | enum | us, eu, ap |

# COMPLETE EVENT ATTRIBUTE REFERENCE (CLIENT)
**Source:** SDK Data Plan (replace with your spec name)
**Generated:** Sample Template
**Status:** Required/Allow Null columns populated from source spec; maintain manually if schema changes

---

## TABLE OF CONTENTS

1. [KPI Events (0XXX)](#1-kpi-events-0xxx)
2. [Click Events (1XXX)](#2-click-events-1xxx)
3. [Screen View Events (2XXX)](#3-screen-view-events-2xxx)
4. [Other Events (3XXX)](#4-other-events-3xxx)
5. [Auto-Applied Event Properties](#5-auto-applied-event-properties)
6. [Placeholder Definitions](#6-placeholder-definitions)
7. [User Attributes](#7-user-attributes)

---

# 1. KPI EVENTS (0XXX)
> *Validated under `properties` in the event payload*

## 0001 - User Signed In
**Type:** Custom Other
**Description:** When a user logs in to their account
**Placeholders:** `<subscription_info>`, `<kpi_common>`

### Custom Attributes

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| new_user_registration | boolean | no | yes | True if this is the user's first login | | |
| login_method | string | no | yes | Method used to authenticate | enum | email, sso, social, biometric |
| session_duration | number | no | no | Duration of previous session in seconds | minmax | min:0 |

### From Placeholders
- `<subscription_info>` - See Section 6
- `<kpi_common>` - See Section 6

---

## 0002 - Settings Changed
**Type:** Custom Other
**Description:** When the user modifies their application settings
**Placeholders:** `<kpi_common>`

### Custom Attributes

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| setting_name | string | no | yes | Name of the setting changed | | |
| setting_value.previous | string | yes | no | Previous value of the setting | | |
| setting_value.new | string | no | yes | New value of the setting | | |
| setting_category | string | no | no | Category of the setting | enum | privacy, notifications, display, account |

---

# 2. CLICK EVENTS (1XXX)
> *Validated under `properties` in the event payload*

## 1001 - Button Clicked
**Type:** Click
**Description:** When the user taps/clicks a UI button
**Placeholders:** `<click_common>`

### Custom Attributes

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| button_id | string | no | yes | Identifier for the button | | |
| button_text | string | no | no | Display text of the button | | |
| screen_name | string | no | yes | Screen where button was clicked | | |
| action_type | string | no | no | Type of action triggered | enum | navigate, submit, toggle, expand |

---

# 3. SCREEN VIEW EVENTS (2XXX)
> *Validated under `properties` in the event payload*

## 2001 - Home Screen
**Type:** Screen View
**Description:** When the home/dashboard screen is viewed

### Custom Attributes

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| screen_id | string | no | yes | Identifier for the screen | | |
| referrer_screen | string | yes | no | The screen the user came from | | |
| load_time_ms | number | no | no | Time to load the screen in ms | minmax | min:0 |

---

# 4. OTHER EVENTS (3XXX)

## 3001 - Form Submitted
**Type:** Custom Other
**Description:** When a form is submitted by the user

### Custom Attributes

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| form_name | string | no | yes | Name of the submitted form | | |
| field_count | number | no | no | Number of fields in the form | minmax | min:1 |
| submission_result | string | no | yes | Result of the submission | enum | success, failure, validation_error |

---

# 5. AUTO-APPLIED EVENT PROPERTIES
> *These attributes are automatically added to every event by the SDK*

## 5.1 - Auto-Applied Properties (All Events)

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| app_version | string | no | yes | Current application version | pattern | ^\d+\.\d+\.\d+$ |
| platform | string | no | yes | Client platform | enum | ios, android |
| os_version | string | no | yes | Device OS version | | |
| device_model | string | no | no | Device model identifier | | |
| locale | string | no | yes | User's locale setting | pattern | ^[a-z]{2}_[A-Z]{2}$ |

## 5.2 - Auto-Applied Properties (KPI Events Only)

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| session_id | string | no | yes | Current session identifier | | |
| event_timestamp | string | no | yes | ISO 8601 timestamp of event | | DateTime |
| network_type | string | yes | no | Current network connection type | enum | wifi, cellular, offline |

---

# 6. PLACEHOLDER DEFINITIONS
> *Reusable attribute groups referenced by events via `<placeholder_name>`*

## 5.1 Auto-Applied Properties (All Events)

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| app_version | string | no | yes | Current version of the application | | |
| platform | string | no | yes | Platform the event was fired from | enum | ios, android |
| os_version | string | no | yes | Operating system version | | |
| device_model | string | no | no | Device hardware model | | |
| locale | string | no | yes | Device locale setting | pattern | ^[a-z]{2}_[A-Z]{2}$ |

## 5.2 Auto-Applied Properties (KPI Events Only)

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| session_id | string | no | yes | Unique session identifier | | |
| event_sequence | number | no | yes | Sequence number within session | minmax | min:1 |

---

# 6. PLACEHOLDER DEFINITIONS
> *Reusable attribute groups referenced by events via `<placeholder_name>`*

## `<subscription_info>`

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| subscription.tier | string | no | yes | Current subscription tier | enum | free, basic, premium, enterprise |
| subscription.status | string | no | yes | Status of the subscription | enum | active, expired, trial |
| subscription.start_date | string | no | no | Subscription start date (ISO 8601) | | DateTime |

## `<kpi_common>`

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| event_id | string | no | yes | Unique event type identifier | | |
| timestamp_utc | string | no | yes | UTC timestamp (ISO 8601) | | DateTime |

## `<click_common>`

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| element_type | string | no | yes | Type of UI element clicked | enum | button, link, icon, card |
| element_id | string | no | no | Identifier for the element | | |

---

# 7. USER ATTRIBUTES
> *Validated under `context.traits` in the event payload*

| Attribute | Data Type | Allow Null | Required | Description | Validation | Validation Value |
|-----------|-----------|------------|----------|-------------|------------|------------------|
| user_id | string | no | yes | Unique user identifier | | |
| email_verified | boolean | no | no | Whether user email is verified | | |
| account_created_at | string | no | yes | Account creation date (ISO 8601) | | DateTime |
| subscription_tier | string | no | no | Current subscription tier | enum | free, basic, premium, enterprise |
| device_count | number | no | no | Number of devices registered | minmax | min:0 |

# HighTouch Event Validation (JMeter)

This repository contains an automated JMeter-based validation flow used to verify analytics events streamed from HighTouch for both **Android** and **iOS** event sources.

The flow is designed to:

- Validate whether **expected event names** appear in HighTouch responses.
- Identify which expected events are **missing**.
- Parse the event payloads and **group events by `userId`**.
- Display, for each userId:
    - All event names triggered
    - Count of occurrences per event
- Support running:
    - ✔ Locally via JMeter GUI
    - ✔ Locally via CLI
    - ✔ Automatically in CloudBees using a Jenkins pipeline

---

## Repository Structure

- **jmeter/hightouch-event-validation.jmx**  
  The main JMeter test plan, containing:
    - HTTP requests for Android & iOS debug event APIs
    - JSR223 validations:
        - Event presence & missing analysis
        - UserId-based event grouping
    - Disabled legacy assertions (for reference only)

- **jmeter/expected-events.csv**  
  The **single source of truth** for all expected event names.

- **ci/Jenkinsfile**  
  Pipeline for automated execution in CloudBees.

---

## Running the Test Locally (CLI) — Recommended

```bash
jmeter -n \
  -t jmeter/hightouch-event-validation.jmx \
  -l results.jtl \
  -j jmeter.log
```

✔ Relative paths resolve correctly in CLI.

After execution, open **jmeter.log** and look for:

- `Loaded X expected events`
- `ANDROID EVENT PRESENCE REPORT`
- `IOS EVENT PRESENCE REPORT`
- `USERID EVENT GROUPING`

---

## Running via JMeter GUI — Important Note

JMeter GUI uses its **bin/** folder as the working directory, so relative CSV paths do **not** work.

### To fix this, set an absolute path:

1. Open the JMX file
2. Expand **Global Variables**
3. Add:

| Name | Value |
|------|--------|
| `expectedEventsFile` | `/ABSOLUTE/PATH/TO/jmeter/expected-events.csv` |

If not configured, you will see:

```
ERROR: Could not load expected events from any of: [...]
FOUND (0 / 0 expected events)
```

---

## Understanding the Logs

### ✔ Event Presence Report

Shows which expected events were found and how many times:

```
========== ANDROID EVENT PRESENCE REPORT ==========
FOUND (41 / 45 expected events):
  UI Interaction -> 8 occurrence(s)
  Application Opened -> 12 occurrence(s)
  ...
MISSING (4 events):
  Threat Alert
  ...
```

### ✔ UserId Event Grouping

Shows how events are distributed per user:

```
=========== ANDROID USERID EVENT GROUPING ===========
UserId: abc123...(total events: 73)
  Screen -> 29
  Identify -> 11
  UI Interaction -> 8
  ...
```

This is extremely useful for validating flows across multiple devices or accounts.

---

## CloudBees (Jenkins) Execution

The included `ci/Jenkinsfile`:

- Checks out the repository
- Runs JMeter in **non-GUI** mode
- Archives:
    - results.jtl
    - jmeter.log

Relative paths work correctly in CI — no additional config needed.

---

## S3-Based Validation

For accessing historical events beyond the 100-event API limit:

### Quick Start

1. Install Python dependencies:
   ```bash
   pip3 install -r python/requirements.txt
   ```

2. Fetch events from S3:
   ```bash
   python3 python/s3-event-fetcher.py \
       --account-guid "your-account-guid" \
       --platform both \
       --days-back 0
   ```

3. Validate events:
   ```bash
   jmeter -n \
       -t jmeter/s3-event-validation.jmx \
       -l results.jtl \
       -j jmeter.log
   ```

For detailed documentation, see [python/README.md](python/README.md)

---

## Client & Backend HighTouch Event Validation

For validating event attributes in HighTouch events against SDK Data Plan specifications.
- **Client events:** Validates `context.traits` attributes
- **Backend events:** Validates `properties` attributes

**What it validates:**
- Missing required attributes
- Null values where not allowed
- Data type validation (string/number/boolean)
- Enum value validation
- Pattern (regex) validation
- Min/Max range validation

### Quick Start

1. Install dependencies:
```bash
   pip install -r client-and-backend-htevents-validation/requirements.txt
```

2. Login to AWS SSO:
```bash
   aws sso login --profile <your-profile-name>
```

3. Run client event validation:
```bash
   python3 client-and-backend-htevents-validation/s3_event_trait_validator.py \
       --account-guid-hash "your-userid-hash" \
       --aws-profile "your-profile" \
       --html report.html
```

4. Run backend event validation:
```bash
   python3 client-and-backend-htevents-validation/s3_event_trait_validator.py \
       --account-guid-hash "your-userid-hash" \
       --aws-profile "your-profile" \
       --backend-events \
       --html backend_report.html
```

5. For auto-applied attributes only (Section 5.1 & 5.2):
```bash
   python3 client-and-backend-htevents-validation/s3_event_trait_validator.py \
       --account-guid-hash "your-userid-hash" \
       --aws-profile "your-profile" \
       --validate-auto-applied \
       --html auto_applied_report.html
```

For detailed documentation, see [client-and-backend-htevents-validation/README.md](client-and-backend-htevents-validation/README.md)
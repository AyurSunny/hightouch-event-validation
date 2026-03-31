# S3 Event Fetcher - HighTouch Analytics Validation

## Overview

This Python script fetches events from the S3 bucket where HighTouch automatically pushes analytics events, filters them by userId (SHA256 hashed account GUID), and outputs them in a format compatible with the existing JMeter validation framework.

**Purpose:** Overcome the HighTouch API 100-event limitation by accessing S3 with long-term retention

---

## Prerequisites

### 1. Python Dependencies

```bash
pip install boto3
```

### 2. AWS Credentials

The script uses boto3, which requires AWS credentials. Ensure one of the following is configured:

**Option A: Environment Variables**
```bash
export AWS_ACCESS_KEY_ID="your-access-key"
export AWS_SECRET_ACCESS_KEY="your-secret-key"
export AWS_SESSION_TOKEN="your-session-token"  # If using temporary credentials
```

**Option B: AWS CLI Configuration**
```bash
aws configure
```

**Option C: IAM Role** (if running on EC2/Jenkins with IAM role)

### 3. Required S3 Permissions

The AWS credentials must have the following S3 permissions:
- `s3:ListBucket` on your configured S3 bucket
- `s3:GetObject` on your configured S3 bucket path

---

## Usage

### Basic Usage

Fetch events for a specific account GUID from today only:

```bash
python3 s3-event-fetcher.py \
    --account-guid "your-account-guid-here" \
    --platform both
```

### Common Scenarios

**1. Fetch today's events for iOS only:**
```bash
python3 s3-event-fetcher.py \
    --account-guid "abc-123-def-456" \
    --platform ios \
    --days-back 0
```

**2. Fetch last 7 days for both platforms:**
```bash
python3 s3-event-fetcher.py \
    --account-guid "abc-123-def-456" \
    --platform both \
    --days-back 6
```

**3. Limit files per day (for testing/debugging):**
```bash
python3 s3-event-fetcher.py \
    --account-guid "abc-123-def-456" \
    --platform both \
    --days-back 2 \
    --max-files-per-day 10
```

**4. Verbose output with custom output file:**
```bash
python3 s3-event-fetcher.py \
    --account-guid "abc-123-def-456" \
    --platform android \
    --days-back 1 \
    --output my-events.json \
    --verbose
```

---

## Parameters

| Parameter | Required | Default | Description |
|-----------|----------|---------|-------------|
| `--account-guid` | Yes | - | Account GUID (will be SHA256 hashed to userId) |
| `--platform` | No | `both` | Platform to scan: `both`, `ios`, or `android` |
| `--days-back` | No | `0` | Days to look back (0=today, 1=today+yesterday, 7=last week) |
| `--max-files-per-day` | No | `0` | Max .gz files per day (0=all, useful for limiting large datasets) |
| `--output` | No | `filtered-events.json` | Output JSON file path |
| `--verbose` | No | `False` | Enable verbose logging |

---

## Output Format

The script generates a JSON file with the following structure (compatible with HighTouch API format):

```json
{
  "data": {
    "getLiveSourceEvents": {
      "events": [
        {
          "id": "message-id-1",
          "payload": {
            "userId": "hashed-user-id",
            "type": "track",
            "event": "Application Opened",
            "timestamp": "2025-12-16T10:09:18.180Z"
          }
        }
      ]
    }
  },
  "metadata": {
    "source": "s3",
    "account_guid": "your-account-guid",
    "user_id": "hashed-sha256-userid",
    "platform": "both",
    "days_back": 0,
    "date_range": ["2025-12-16"],
    "total_files_scanned": 45,
    "total_files_with_matches": 8,
    "total_events_found": 127,
    "timestamp": "2025-12-16T19:45:30.123456"
  }
}
```

This format can be directly consumed by the existing JMeter validation framework.

---

## S3 Bucket Structure

```
your-s3-bucket-name/
└── hightouch-events/
    └── workspaceId=XXXXX/
        ├── syncId=<ios-sync-id>/
        │   ├── 2025-11-10/
        │   │   ├── file1.gz
        │   │   └── ...
        │   └── 2025-12-16/
        └── syncId=<android-sync-id>/
            └── (same structure)
```

**File Format:**
- Compressed: `.gz` files
- Content: JSONL (JSON Lines - one JSON object per line)
- Each event has `userId` field (SHA256 hashed account GUID)

---

## Integration with JMeter

### Step 1: Run Python Script
```bash
python3 s3-event-fetcher.py \
    --account-guid "abc-123" \
    --platform both \
    --days-back 0 \
    --output filtered-events.json
```

### Step 2: Run JMeter Validation
```bash
jmeter -n \
    -t jmeter/s3-event-validation.jmx \
    -l results.jtl \
    -j jmeter.log
```

The JMeter script reads `filtered-events.json` and applies the same validation logic as the API-based approach.

---

## Troubleshooting

### Error: "Failed to initialize S3 client"
**Solution:** Check AWS credentials are configured correctly.

### Error: "Failed to list objects in ..."
**Solution:** Verify S3 bucket permissions and that the bucket/path exists.

### Warning: "No events found for the specified userId"
**Possible reasons:**
1. No events triggered for this account GUID in the specified timeframe
2. Wrong account GUID provided
3. Events are in a different date range than scanned

### Performance: Script is slow
**Solutions:**
1. Use `--max-files-per-day` to limit files processed
2. Reduce `--days-back` to scan fewer dates
3. Run for specific platform instead of `both`

---

## Configuration

All configuration is loaded from environment variables. See `.env.example` in the repo root for the full list of required variables including S3 bucket names, workspace IDs, sync IDs, and AWS region.

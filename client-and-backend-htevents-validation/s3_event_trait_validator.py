#!/usr/bin/env python3
"""
S3 Event Trait Validator (v3 - Optimized with Skip-After-Validation)
=====================================================================
Fetches events from S3 bucket for a given account GUID, validates event attributes
against reference MD specification.

SUPPORTED MODES:
- Client Events: Default mode, validates iOS/Android client events
- Backend Events: Use --backend-events flag to validate server-side events

VALIDATION SCOPE:
- Event Properties: Validates 'properties' object (Sections 1-6 in reference MD)
- User Attributes (client only): Validates 'context.traits' object (Section 7 in reference MD)
- Custom attributes specific to each event
- Placeholder-expanded attributes for each event
- EXCLUDES: Auto-applied attributes (Section 5.1 & 5.2) unless --validate-auto-applied is used

OPTIMIZATION:
- Only validates first N occurrences of each event type (default: 3)
- Skips remaining occurrences to avoid redundant validation
- Saves significant time when same events are triggered repeatedly
"""

import boto3
import gzip
import json
import hashlib
import sys
import re
import os
from datetime import datetime, timedelta
from pathlib import Path
from collections import defaultdict
from typing import Dict, List, Set, Tuple, Optional, Any
from html import escape as html_escape

# =============================================================================
# CONFIGURATION
# =============================================================================

# =============================================================================
# CONFIGURATION (loaded from environment variables)
# =============================================================================

S3_BUCKETS = {
    'staging': {
        'current': os.environ.get('S3_BUCKET_STG_CURRENT', 'your-stg-bucket'),
        'legacy': os.environ.get('S3_BUCKET_STG_LEGACY', 'your-stg-legacy-bucket')
    },
    'prod': {
        'current': os.environ.get('S3_BUCKET_PRD_CURRENT', 'your-prd-bucket'),
        'legacy': os.environ.get('S3_BUCKET_PRD_LEGACY', 'your-prd-legacy-bucket')
    }
}
S3_BUCKET_CUTOFF_DATE = os.environ.get('S3_BUCKET_CUTOFF_DATE', '2026-01-01')  # Events before this date are in legacy bucket
S3_BASE_PATH = os.environ.get('S3_BASE_PATH', 'hightouch-events/workspaceId=XXXXX')
AWS_REGION = os.environ.get('AWS_REGION', 'us-east-1')

# Platform-specific sync IDs (separated by event type and environment)
# Client events have separate iOS/Android sync IDs
# Backend events have a single sync ID (no platform split)
SYNC_IDS = {
    'staging': {
        'client': {
            'ios': os.environ.get('SYNC_ID_STG_CLIENT_IOS', 'your-stg-ios-sync-id'),
            'android': os.environ.get('SYNC_ID_STG_CLIENT_ANDROID', 'your-stg-android-sync-id')
        },
        'backend': os.environ.get('SYNC_ID_STG_BACKEND', 'your-stg-backend-sync-id')
    },
    'prod': {
        'client': {
            'ios': os.environ.get('SYNC_ID_PRD_CLIENT_IOS', 'your-prd-ios-sync-id'),
            'android': os.environ.get('SYNC_ID_PRD_CLIENT_ANDROID', 'your-prd-android-sync-id')
        },
        'backend': os.environ.get('SYNC_ID_PRD_BACKEND', 'your-prd-backend-sync-id')
    }
}

# Default path to the reference documents
# Client Events Reference MD
DEFAULT_CLIENT_REFERENCE_MD = 'COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md'

# Backend Events Reference MD
DEFAULT_BACKEND_REFERENCE_MD = 'COMPLETE_BACKEND_EVENT_ATTRIBUTE_REFERENCE.md'

# Default reference (client events)
DEFAULT_REFERENCE_MD = DEFAULT_CLIENT_REFERENCE_MD

# Default: Validate only first N occurrences of each event type
DEFAULT_VALIDATE_COUNT = 3


# =============================================================================
# MD PARSER - Parses the COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md
# =============================================================================

class EventAttributeParser:
    """
    Parses COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md to extract:
    - Event definitions (event ID, name, type, placeholders)
    - Custom attribute requirements (Required yes/no, Allow Null yes/no)
    - Placeholder definitions and their attributes

    NOTE: Auto-applied attributes (Section 5.1 & 5.2) are NOT used for validation
          as they are implemented uniformly across all events.
    """

    def __init__(self, md_path: str):
        self.md_path = md_path
        self.events: Dict[str, dict] = {}  # event_name -> event_def
        self.placeholders: Dict[str, List[dict]] = {}  # placeholder_name -> [attributes]
        self.auto_applied_custom: List[dict] = []  # Section 5.1 - Auto-applied to ALL Custom Events
        self.auto_applied_screen_view: List[dict] = []  # Section 5.2 - Auto-applied to ALL Screen View Events
        self.user_attributes: List[dict] = []  # Section 7 - User Attributes (validated under context.traits)

        self._parse()

    def _parse(self):
        """Parse the markdown file"""
        print(f"\n[PARSER] Reading reference document: {self.md_path}")

        with open(self.md_path, 'r', encoding='utf-8') as f:
            content = f.read()

        lines = content.split('\n')

        current_section = None
        current_event = None
        current_placeholder = None
        in_table = False
        in_custom_attributes = False

        i = 0
        while i < len(lines):
            line = lines[i].strip()

            # Detect section headers (pattern-based for flexibility with both Client and Backend MDs)
            if line.startswith('# 1. KPI EVENTS'):
                current_section = 'kpi'
            elif line.startswith('# 2. CLICK EVENTS'):
                current_section = 'click'
            elif line.startswith('# 3. SCREEN VIEW EVENTS'):
                current_section = 'screen_view'
            elif line.startswith('# 4. OTHER EVENTS'):
                current_section = 'other'
            elif 'BACKEND EVENTS' in line.upper() and line.startswith('#'):
                current_section = 'backend'
            elif 'AUTO-APPLIED ATTRIBUTES' in line.upper() and line.startswith('#'):
                current_section = 'auto_applied'
                current_event = None
            elif 'Auto-Applied to ALL Custom Events' in line or 'Auto-Applied to ALL Backend Events' in line:
                current_section = 'auto_applied_custom'
                current_event = None
                in_table = False
            elif 'Auto-Applied to ALL Screen View Events' in line:
                current_section = 'auto_applied_screen_view'
                current_event = None
                in_table = False
            elif 'PLACEHOLDER DEFINITIONS' in line.upper() and line.startswith('#'):
                current_section = 'placeholders'
            elif 'USER ATTRIBUTES' in line.upper() and line.startswith('# 7'):
                current_section = 'user_attributes'
                current_event = None
                current_placeholder = None
                in_table = False

            # Parse event definitions
            event_match = re.match(r'^## (\d{4}) - (.+)$', line)
            if event_match and current_section in ['kpi', 'click', 'screen_view', 'other', 'backend']:
                event_id = event_match.group(1)
                event_name = event_match.group(2).strip()
                current_event = {
                    'id': event_id,
                    'name': event_name,
                    'type': self._get_event_type(current_section),
                    'placeholders': [],
                    'custom_attributes': []
                }
                self.events[event_name] = current_event
                in_table = False
                in_custom_attributes = False
                current_placeholder = None

            # Parse placeholder references
            placeholder_match = re.match(r'^\*\*Placeholders:\*\* (.+)$', line)
            if placeholder_match and current_event:
                placeholders_str = placeholder_match.group(1)
                placeholders = re.findall(r'`<([^>]+)>`|`([^`]+)`', placeholders_str)
                for p in placeholders:
                    ph_name = p[0] if p[0] else p[1]
                    if ph_name and ph_name not in ['x', '']:
                        current_event['placeholders'].append(ph_name)

            # Detect "### Custom Attributes" section
            if line == '### Custom Attributes' and current_event:
                in_custom_attributes = True

            # Parse placeholder definitions in Section 6
            placeholder_def_match = re.match(r'^## `<?([^>`]+)>?`$', line)
            if placeholder_def_match and current_section == 'placeholders':
                ph_name = placeholder_def_match.group(1)
                current_placeholder = ph_name
                self.placeholders[ph_name] = []
                current_event = None
                in_table = False

            # Parse table headers (flexible match — handles padded column widths)
            if line.startswith('| Attribute') and '| Required |' in line:
                in_table = True
                i += 1  # Skip separator line
                i += 1
                continue

            # Parse table rows
            if in_table and line.startswith('|') and not line.startswith('|--'):
                cells = [c.strip() for c in line.split('|')[1:-1]]
                if len(cells) >= 4:
                    attr = {
                        'name': cells[0] if len(cells) > 0 else '',
                        'data_type': cells[1].lower() if len(cells) > 1 else '',
                        'allow_null': cells[2].lower() if len(cells) > 2 else '',
                        'required': cells[3].lower() if len(cells) > 3 else '',
                        'description': cells[4] if len(cells) > 4 else '',
                        'validation': cells[5].lower() if len(cells) > 5 else '',
                        'validation_value': cells[6] if len(cells) > 6 else '',
                    }

                    if attr['name'] and attr['name'] != '---':
                        if current_section == 'user_attributes':
                            self.user_attributes.append(attr)
                        elif current_section == 'auto_applied_custom':
                            self.auto_applied_custom.append(attr)
                        elif current_section == 'auto_applied_screen_view':
                            self.auto_applied_screen_view.append(attr)
                        elif current_placeholder and current_section == 'placeholders':
                            self.placeholders[current_placeholder].append(attr)
                        elif current_event and in_custom_attributes:
                            current_event['custom_attributes'].append(attr)

            # End of table
            if in_table and (line == '---' or line.startswith('### From Placeholders')):
                in_table = False

            i += 1

        events_with_custom = sum(1 for e in self.events.values() if e['custom_attributes'])
        events_with_placeholders = sum(1 for e in self.events.values() if e['placeholders'])

        print(f"[PARSER] Loaded {len(self.events)} events")
        print(f"[PARSER]   - {events_with_custom} events have custom attributes")
        print(f"[PARSER]   - {events_with_placeholders} events use placeholders")
        print(f"[PARSER] Loaded {len(self.placeholders)} placeholder definitions")
        print(
            f"[PARSER] Loaded {len(self.auto_applied_custom)} auto-applied attributes for Custom Events (Section 5.1)")
        print(
            f"[PARSER] Loaded {len(self.auto_applied_screen_view)} auto-applied attributes for Screen View Events (Section 5.2)")
        print(
            f"[PARSER] Loaded {len(self.user_attributes)} user attributes for context.traits validation (Section 7)")

    def _get_event_type(self, section: str) -> str:
        mapping = {
            'kpi': 'Custom',
            'click': 'Custom',
            'screen_view': 'Screen View',
            'other': 'Custom',
            'backend': 'Custom'
        }
        return mapping.get(section, 'Unknown')

    def get_event_specific_attributes(self, event_name: str) -> Dict[str, dict]:
        """
        Get event-specific attributes with full validation details.
        ONLY includes custom attributes + placeholder attributes.

        Returns:
            Dict mapping attribute name to full attribute definition:
            {
                'feature_category': {
                    'name': 'feature_category',
                    'data_type': 'string',
                    'allow_null': 'no',
                    'required': 'yes',
                    'validation': 'enum',
                    'validation_value': 'calls and texts, network, ...'
                },
                ...
            }
        """
        attributes = {}

        event = self.events.get(event_name)
        if not event:
            return attributes

        # Custom attributes
        for attr in event['custom_attributes']:
            if attr['name']:
                attributes[attr['name']] = attr

        # Placeholder attributes
        for ph_name in event['placeholders']:
            ph_attrs = self.placeholders.get(ph_name, [])
            for attr in ph_attrs:
                if attr['name']:
                    attributes[attr['name']] = attr

        return attributes

    def get_event_info(self, event_name: str) -> Optional[dict]:
        return self.events.get(event_name)

    def get_auto_applied_attributes(self, event_type: str) -> Dict[str, dict]:
        """
        Get auto-applied attributes for Custom Events or Screen View Events.

        Args:
            event_type: 'custom' for Section 5.1, 'screen_view' for Section 5.2

        Returns:
            Dict mapping attribute name to full attribute definition
        """
        attributes = {}

        if event_type == 'custom':
            attr_list = self.auto_applied_custom
        elif event_type == 'screen_view':
            attr_list = self.auto_applied_screen_view
        else:
            return attributes

        for attr in attr_list:
            if attr['name']:
                attributes[attr['name']] = attr

        return attributes

    def get_custom_events(self) -> List[str]:
        """Get list of Custom event names (KPI, Click, Other - IDs starting with 0, 1, 3)"""
        return [name for name, info in self.events.items()
                if info['type'] == 'Custom']

    def get_screen_view_events(self) -> List[str]:
        """Get list of Screen View event names (IDs starting with 2)"""
        return [name for name, info in self.events.items()
                if info['type'] == 'Screen View']

    def get_user_attributes(self) -> Dict[str, dict]:
        """Get Section 7 user attributes as dict keyed by attribute name (for context.traits validation)"""
        return {attr['name']: attr for attr in self.user_attributes if attr.get('name')}


# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

def format_duration(seconds: float) -> str:
    """Format seconds into human-readable duration (e.g., 3m 24.9s, 1h 5m 12s)"""
    if seconds < 60:
        return f"{seconds:.1f}s"
    elif seconds < 3600:
        mins = int(seconds // 60)
        secs = seconds % 60
        return f"{mins}m {secs:.1f}s"
    else:
        hrs = int(seconds // 3600)
        mins = int((seconds % 3600) // 60)
        secs = seconds % 60
        return f"{hrs}h {mins}m {secs:.0f}s"


def extract_event_date(event: dict) -> Optional[str]:
    """Extract date string (YYYY-MM-DD) from event payload timestamp."""
    for field in ('timestamp', 'sentAt', 'originalTimestamp', 'receivedAt'):
        ts = event.get(field)
        if ts and isinstance(ts, str):
            try:
                return ts[:10]  # YYYY-MM-DD
            except (IndexError, TypeError):
                continue
    return None


# =============================================================================
# S3 EVENT FETCHER
# =============================================================================

def hash_account_guid(guid: str) -> str:
    return hashlib.sha256(guid.encode('utf-8')).hexdigest()


def get_date_folders(days_back: int = None, start_date: str = None, end_date: str = None) -> List[str]:
    """
    Generate list of date folder names to scan.

    Two modes:
    1. days_back: Scan from today going back N days
    2. start_date + end_date: Scan specific date range

    Returns list of date strings in 'YYYY-MM-DD' format
    """
    dates = []

    if start_date and end_date:
        # Date range mode
        try:
            start = datetime.strptime(start_date, '%Y-%m-%d')
            end = datetime.strptime(end_date, '%Y-%m-%d')

            if start > end:
                start, end = end, start  # Swap if reversed

            current = start
            while current <= end:
                dates.append(current.strftime('%Y-%m-%d'))
                current += timedelta(days=1)
        except ValueError as e:
            print(f"[ERROR] Invalid date format: {e}")
            print("[ERROR] Use YYYY-MM-DD format (e.g., 2025-01-15)")
            sys.exit(1)
    else:
        # Days back mode (default to 0 if not specified)
        days = days_back if days_back is not None else 0
        for i in range(days + 1):
            date = datetime.now() - timedelta(days=i)
            dates.append(date.strftime('%Y-%m-%d'))

    return dates


def list_s3_files(s3_client, bucket: str, sync_id: str, date_folder: str, max_files: int = 0) -> List[str]:
    prefix = f'{S3_BASE_PATH}/syncId={sync_id}/{date_folder}/'

    try:
        paginator = s3_client.get_paginator('list_objects_v2')
        page_iterator = paginator.paginate(Bucket=bucket, Prefix=prefix)
    except Exception as e:
        print(f"    ERROR: Failed to create paginator for listing objects: {e}")
        return []

    files: List[str] = []

    try:
        for page in page_iterator:
            contents = page.get('Contents', [])
            for obj in contents:
                key = obj.get('Key')
                if key and key.endswith('.gz'):
                    files.append(key)
                    if max_files > 0 and len(files) >= max_files:
                        return files
    except Exception as e:
        print(f"    ERROR: Failed to list objects: {e}")
        return files

    return files


def download_and_filter_events(s3_client, bucket: str, file_key: str, target_user_ids: set) -> List[dict]:
    filtered = []

    try:
        response = s3_client.get_object(Bucket=bucket, Key=file_key)
        compressed_data = response['Body'].read()
        decompressed = gzip.decompress(compressed_data).decode('utf-8')

        for line in decompressed.strip().split('\n'):
            if not line.strip():
                continue
            try:
                raw_event = json.loads(line)

                # Handle both wrapped and direct event formats
                # Wrapped format: event data is inside 'payload' field
                # Direct format: event data is at top level
                if 'payload' in raw_event:
                    # Wrapped format - extract payload
                    payload = raw_event.get('payload', {})
                    if isinstance(payload, str):
                        payload = json.loads(payload)
                    event = payload
                else:
                    # Direct format
                    event = raw_event

                if event.get('userId') in target_user_ids:
                    filtered.append(event)
            except json.JSONDecodeError:
                continue
    except Exception as e:
        print(f"    ERROR processing file: {e}")

    return filtered


def fetch_s3_events(user_ids: list, platform: str = 'both', days_back: int = None,
                    start_date: str = None, end_date: str = None,
                    max_files_per_day: int = 0, aws_profile: str = None,
                    verbose: bool = False, is_backend: bool = False,
                    environment: str = 'staging') -> List[dict]:
    """
    Fetch all events from S3 for the given userId(s) (hashed account GUIDs).

    Args:
        user_ids: List of SHA256 hashed account GUIDs (userId in events)
        platform: 'ios', 'android', or 'both'
        days_back: Number of days to look back (mutually exclusive with start_date/end_date)
        start_date: Start date for range (YYYY-MM-DD)
        end_date: End date for range (YYYY-MM-DD)
        max_files_per_day: Limit files per day (0=all)
        aws_profile: AWS profile name for SSO authentication
        verbose: Enable verbose output
        is_backend: If True, use backend syncIds; if False, use client syncIds
        environment: 'staging' or 'prod'
    """
    target_user_ids = set(user_ids)
    env_label = environment.upper()
    print(f"\n[S3 FETCHER] Target userId(s): {len(target_user_ids)}")
    print(f"[S3 FETCHER] Environment: {env_label}")

    # Resolve buckets and sync IDs for the environment
    env_buckets = S3_BUCKETS[environment]
    env_sync_ids = SYNC_IDS[environment]
    bucket_current = env_buckets['current']
    bucket_legacy = env_buckets['legacy']

    # Create boto3 session with profile if specified
    if aws_profile:
        print(f"[S3 FETCHER] Using AWS profile: {aws_profile}")
        session = boto3.Session(profile_name=aws_profile)
        s3_client = session.client('s3', region_name=AWS_REGION)
    else:
        s3_client = boto3.client('s3', region_name=AWS_REGION)

    platforms = ['ios', 'android'] if platform == 'both' else [platform]
    date_folders = get_date_folders(days_back=days_back, start_date=start_date, end_date=end_date)

    print(f"[S3 FETCHER] Scanning dates: {', '.join(date_folders)}")

    # Split dates by bucket cutoff
    legacy_dates = [d for d in date_folders if d < S3_BUCKET_CUTOFF_DATE]
    current_dates = [d for d in date_folders if d >= S3_BUCKET_CUTOFF_DATE]

    if legacy_dates and current_dates:
        print(f"[S3 FETCHER] Date range spans bucket cutoff ({S3_BUCKET_CUTOFF_DATE}):")
        print(f"  Legacy bucket ({bucket_legacy}): {legacy_dates[0]} to {legacy_dates[-1]}")
        print(f"  Current bucket ({bucket_current}): {current_dates[0]} to {current_dates[-1]}")
    elif legacy_dates:
        print(f"[S3 FETCHER] All dates before cutoff — using legacy bucket: {bucket_legacy}")
    else:
        print(f"[S3 FETCHER] Using bucket: {bucket_current}")

    all_events = []

    # For backend events: single sync ID, ignore --platform flag
    if is_backend:
        sync_id = env_sync_ids['backend']
        print(f"\n[BACKEND] Sync ID: {sync_id} (single — no platform split)")
        if platform != 'ios':
            print(f"[BACKEND] Note: --platform flag ignored for backend events (single sync ID)")

        for date in date_folders:
            bucket = bucket_legacy if date < S3_BUCKET_CUTOFF_DATE else bucket_current
            files = list_s3_files(s3_client, bucket, sync_id, date, max_files_per_day)

            if not files:
                print(f"  [{date}] No files found")
                continue

            bucket_label = "(legacy)" if date < S3_BUCKET_CUTOFF_DATE else ""
            print(f"  [{date}] Found {len(files)} .gz files {bucket_label}")

            for file_key in files:
                events = download_and_filter_events(s3_client, bucket, file_key, target_user_ids)
                if events:
                    all_events.extend(events)
                    if verbose:
                        print(f"    → Found {len(events)} events in {Path(file_key).name}")
    else:
        # Client events: platform-specific sync IDs
        for plat in platforms:
            sync_id = env_sync_ids['client'][plat]
            print(f"\n[{plat.upper()}] Sync ID: {sync_id} (client)")

            for date in date_folders:
                bucket = bucket_legacy if date < S3_BUCKET_CUTOFF_DATE else bucket_current
                files = list_s3_files(s3_client, bucket, sync_id, date, max_files_per_day)

                if not files:
                    print(f"  [{date}] No files found")
                    continue

                bucket_label = "(legacy)" if date < S3_BUCKET_CUTOFF_DATE else ""
                print(f"  [{date}] Found {len(files)} .gz files {bucket_label}")

                for file_key in files:
                    events = download_and_filter_events(s3_client, bucket, file_key, target_user_ids)
                    if events:
                        all_events.extend(events)
                        if verbose:
                            print(f"    → Found {len(events)} events in {Path(file_key).name}")

    print(f"\n[S3 FETCHER] Total events fetched: {len(all_events)}")
    return all_events


# =============================================================================
# EVENT TRAIT VALIDATOR (with Skip-After-Validation Optimization)
# Validates Event Properties from 'properties' (Sections 1-6)
# =============================================================================

class EventTraitValidator:
    """
    Validates event properties against the reference document.

    Reads from 'properties' for both client (CLIENT-EVENTS) and backend (BACKEND-EVENTS) events.

    OPTIMIZATION: Only validates first N occurrences of each event type.
    Once validated (pass or fail), remaining occurrences are skipped.
    """

    def __init__(self, parser: EventAttributeParser, validate_count: int = DEFAULT_VALIDATE_COUNT, backend_events: bool = False):
        self.parser = parser
        self.validate_count = validate_count
        self.backend_events = backend_events

        # Track validation state per event type
        self.validation_tracker: Dict[str, dict] = defaultdict(lambda: {
            'validated_count': 0,
            'valid_count': 0,
            'invalid_count': 0,
            'skipped_after_validation': 0,
            'issues': {
                'missing_required': set(),
                'null_not_allowed': set(),
                'invalid_data_type': set(),
                'invalid_enum_value': set(),
                'invalid_pattern': set(),
                'invalid_minmax': set()
            },
            'issue_details': [],  # Store full details with values for debugging
            'event_dates': set()  # Track dates of validated events
        })

    def _validate_data_type(self, value: Any, expected_type: str) -> bool:
        """Validate that value matches expected data type."""
        if expected_type == 'string':
            return isinstance(value, str)
        elif expected_type == 'number':
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        elif expected_type == 'boolean':
            return isinstance(value, bool)
        elif expected_type == 'array':
            return isinstance(value, list)
        elif expected_type == 'object':
            return isinstance(value, dict)
        # Unknown type - don't fail validation
        return True

    def _validate_enum(self, value: Any, enum_values: str) -> bool:
        """Validate that value is one of the allowed enum values."""
        # None values should be handled before calling this function
        # but double-check here for safety
        if value is None:
            return True  # Null handling is done elsewhere (allow_null check)
        if not isinstance(value, str):
            return False
        # Parse enum values (comma-separated)
        allowed = [v.strip().lower() for v in enum_values.split(',')]
        return value.lower() in allowed

    def _validate_pattern(self, value: Any, pattern: str) -> bool:
        """Validate that value matches the regex pattern."""
        if value is None:
            return True  # Null handling is done elsewhere
        if not isinstance(value, str):
            return False
        try:
            return bool(re.fullmatch(pattern, value))
        except re.error:
            # Invalid regex pattern - don't fail validation
            return True

    def _validate_minmax(self, value: Any, minmax_str: str) -> Tuple[bool, str]:
        """
        Validate that numeric value is within min/max range.

        Args:
            value: The value to validate
            minmax_str: String like "min:0" or "max:100" or "min:0,max:100"

        Returns:
            Tuple of (is_valid, error_message)
        """
        if value is None:
            return True, ""  # Null handling is done elsewhere
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False, "not a number"

        min_val = None
        max_val = None

        # Parse minmax string (e.g., "min:0" or "min:0,max:100")
        parts = minmax_str.replace(' ', '').split(',')
        for part in parts:
            if part.startswith('min:'):
                try:
                    min_val = float(part[4:])
                except ValueError:
                    pass
            elif part.startswith('max:'):
                try:
                    max_val = float(part[4:])
                except ValueError:
                    pass

        # Validate
        if min_val is not None and value < min_val:
            return False, f"value {value} < min {min_val}"
        if max_val is not None and value > max_val:
            return False, f"value {value} > max {max_val}"

        return True, ""

    def _get_event_name(self, event: dict) -> Tuple[str, bool]:
        """
        Extract event name from event payload.
        Returns: (event_name, is_trackable) - is_trackable=False for identify/unknown
        """
        event_type = event.get('type', '')

        if event_type == 'track':
            return event.get('event', 'Unknown'), True
        elif event_type == 'screen':
            return self._map_screen_event(event), True
        elif event_type == 'identify':
            return 'identify', False
        else:
            return f'unknown ({event_type})', False

    def _map_screen_event(self, event: dict) -> str:
        # First check the 'name' field for specific screen events like "Autofill Flow"
        event_name = event.get('name', '')
        if event_name and event_name in self.parser.events:
            return event_name

        props = event.get('properties', {})
        object_type = props.get('element.object_type', props.get('object_type', 'screen'))
        app_area = props.get('app_area', '')

        object_type_lower = object_type.lower() if object_type else ''

        object_type_mapping = {
            'card': 'Card',
            'modal': 'Modal',
            'drawer': 'Drawer',
            'toast': 'Toast',
            'dialog': 'Safari Dialog',
            'extension sheet': 'Safari Extension Sheet',
            'chrome overlay': 'Chrome Overlay',
        }

        if object_type_lower in object_type_mapping:
            return object_type_mapping[object_type_lower]

        area_lower = app_area.lower() if app_area else ''

        area_mapping = {
            'pre-auth': 'Pre-Auth Screen',
            'home': 'Home Dashboard Screen',
            'calls and texts': 'Calls and Texts Screen',
            'id and password': 'Identity and Password Screen',
            'network': 'Network Screen',
            'finance': 'Finance Screen',
            'device': 'Device Screen',
            'upsell': 'Upsell Screen',
        }

        if area_lower in area_mapping:
            return area_mapping[area_lower]

        return 'Screen'

    def validate_event(self, event: dict) -> dict:
        """
        Validate a single event's properties (Event Properties).
        Returns validation result or skip indicator.
        """
        event_name, is_trackable = self._get_event_name(event)
        tracker = self.validation_tracker[event_name]

        result = {
            'event_name': event_name,
            'action': None,  # 'validated', 'skipped_untrackable', 'skipped_already_validated'
            'valid': None,
            'missing_required': [],
            'null_not_allowed': [],
            'invalid_data_type': [],
            'invalid_enum_value': [],
            'invalid_pattern': [],
            'invalid_minmax': []
        }

        # Skip untrackable events (identify, unknown)
        if not is_trackable:
            result['action'] = 'skipped_untrackable'
            return result

        # Check if we've already validated enough of this event type
        if tracker['validated_count'] >= self.validate_count:
            tracker['skipped_after_validation'] += 1
            result['action'] = 'skipped_already_validated'
            return result

        # Perform validation
        result['action'] = 'validated'
        tracker['validated_count'] += 1

        # Track event date
        event_date = extract_event_date(event)
        if event_date:
            tracker['event_dates'].add(event_date)

        # Check if event is in reference
        event_info = self.parser.get_event_info(event_name)
        if not event_info:
            result['valid'] = True  # Unknown event, can't validate
            tracker['valid_count'] += 1
            return result

        # Extract Event Properties from 'properties' for both client and backend modes
        # Client events (CLIENT-EVENTS): Event Properties are in 'properties'
        # Backend events (BACKEND-EVENTS): attributes are in top-level 'properties'
        traits = event.get('properties', {})
        if not traits:
            traits = {}

        # Get event-specific attributes (full details including validation rules)
        attr_definitions = self.parser.get_event_specific_attributes(event_name)

        # No custom/placeholder attributes defined
        if not attr_definitions:
            result['valid'] = True
            tracker['valid_count'] += 1
            return result

        # Validate
        trait_keys = set(traits.keys())
        is_valid = True

        for attr_name, attr_def in attr_definitions.items():
            # 1. Check missing required
            if attr_def.get('required') == 'yes' and attr_name not in trait_keys:
                result['missing_required'].append(attr_name)
                tracker['issues']['missing_required'].add(attr_name)
                tracker['issue_details'].append(f"MISSING_REQUIRED: {attr_name}")
                is_valid = False
                continue  # Can't validate further if missing

            # Skip if attribute not present (and not required)
            if attr_name not in trait_keys:
                continue

            value = traits[attr_name]

            # 2. Check null not allowed
            if attr_def.get('allow_null') == 'no' and value is None:
                result['null_not_allowed'].append(f"{attr_name} (value: None, allow_null: no)")
                tracker['issues']['null_not_allowed'].add(attr_name)
                tracker['issue_details'].append(f"NULL_NOT_ALLOWED: {attr_name} = None (allow_null: no)")
                is_valid = False
                continue  # Can't validate type/enum if null

            # Skip further validation if value is null (and null is allowed)
            if value is None:
                continue

            # 3. Check data type
            expected_type = attr_def.get('data_type', '').lower()
            if expected_type and not self._validate_data_type(value, expected_type):
                detail = f"{attr_name} (expected: {expected_type}, got: {type(value).__name__}, value: {repr(value)})"
                result['invalid_data_type'].append(detail)
                tracker['issues']['invalid_data_type'].add(attr_name)
                tracker['issue_details'].append(f"INVALID_DATA_TYPE: {detail}")
                is_valid = False

            # 4. Check enum validation
            validation_type = attr_def.get('validation', '').lower()
            validation_value = attr_def.get('validation_value', '')

            if validation_type == 'enum' and validation_value:
                if not self._validate_enum(value, validation_value):
                    # Show first few allowed values to help debug
                    allowed_preview = ', '.join(validation_value.split(',')[:5])
                    if len(validation_value.split(',')) > 5:
                        allowed_preview += ', ...'
                    detail = f"{attr_name} (value: {repr(value)}, allowed: [{allowed_preview}])"
                    result['invalid_enum_value'].append(detail)
                    tracker['issues']['invalid_enum_value'].add(attr_name)
                    tracker['issue_details'].append(f"INVALID_ENUM: {detail}")
                    is_valid = False

            # 5. Check pattern validation
            elif validation_type == 'pattern' and validation_value:
                if not self._validate_pattern(value, validation_value):
                    detail = f"{attr_name} (value: {repr(value)}, pattern: {validation_value})"
                    result['invalid_pattern'].append(detail)
                    tracker['issues']['invalid_pattern'].add(attr_name)
                    tracker['issue_details'].append(f"INVALID_PATTERN: {detail}")
                    is_valid = False

            # 6. Check minmax validation
            elif validation_type == 'minmax' and validation_value:
                is_minmax_valid, minmax_error = self._validate_minmax(value, validation_value)
                if not is_minmax_valid:
                    detail = f"{attr_name} (value: {repr(value)}, rule: {validation_value}, error: {minmax_error})"
                    result['invalid_minmax'].append(detail)
                    tracker['issues']['invalid_minmax'].add(attr_name)
                    tracker['issue_details'].append(f"INVALID_MINMAX: {detail}")
                    is_valid = False

        result['valid'] = is_valid
        if is_valid:
            tracker['valid_count'] += 1
        else:
            tracker['invalid_count'] += 1

        return result

    def validate_all(self, events: List[dict], verbose: bool = False) -> dict:
        """
        Validate all events with skip-after-validation optimization.
        """
        total_events = len(events)
        validated_count = 0
        skipped_untrackable = 0
        skipped_already_validated = 0

        # Track unknown event types for debugging
        unknown_event_types = defaultdict(int)
        unknown_event_names = defaultdict(int)

        for event in events:
            result = self.validate_event(event)

            if result['action'] == 'validated':
                validated_count += 1
            elif result['action'] == 'skipped_untrackable':
                skipped_untrackable += 1
                # Track what's being skipped
                event_type = event.get('type', 'NO_TYPE')
                unknown_event_types[event_type] += 1
                if event_type == 'track':
                    unknown_event_names[event.get('event', 'NO_EVENT')] += 1
            elif result['action'] == 'skipped_already_validated':
                skipped_already_validated += 1

        # Print debug info about skipped events
        if verbose and skipped_untrackable > 0:
            print(f"\n[DEBUG] Skipped untrackable events breakdown:")
            print(f"  By event type:")
            for etype, count in sorted(unknown_event_types.items(), key=lambda x: -x[1]):
                print(f"    {etype}: {count}")
            if unknown_event_names:
                print(f"  Unknown track event names:")
                for ename, count in sorted(unknown_event_names.items(), key=lambda x: -x[1])[:10]:
                    print(f"    '{ename}': {count}")

        # Build summary
        # Count unique event types (excluding untrackable like 'identify')
        unique_event_types = len(self.validation_tracker)

        summary = {
            'total_events': total_events,
            'total_unique_events': unique_event_types,
            'validated_count': validated_count,
            'skipped_untrackable': skipped_untrackable,
            'skipped_already_validated': skipped_already_validated,
            'validate_limit_per_event': self.validate_count,
            'by_event': {}
        }

        total_valid = 0
        total_invalid = 0

        for event_name, tracker in self.validation_tracker.items():
            event_info = self.parser.get_event_info(event_name)

            summary['by_event'][event_name] = {
                'event_id': event_info['id'] if event_info else None,
                'placeholders': event_info['placeholders'] if event_info else [],
                'total_occurrences': tracker['validated_count'] + tracker['skipped_after_validation'],
                'validated': tracker['validated_count'],
                'valid': tracker['valid_count'],
                'invalid': tracker['invalid_count'],
                'skipped_after_validation': tracker['skipped_after_validation'],
                'issues': {
                    'missing_required': sorted(tracker['issues']['missing_required']),
                    'null_not_allowed': sorted(tracker['issues']['null_not_allowed']),
                    'invalid_data_type': sorted(tracker['issues']['invalid_data_type']),
                    'invalid_enum_value': sorted(tracker['issues']['invalid_enum_value']),
                    'invalid_pattern': sorted(tracker['issues']['invalid_pattern']),
                    'invalid_minmax': sorted(tracker['issues']['invalid_minmax'])
                },
                'issue_details': tracker['issue_details'],  # Full details with values
                'event_dates': sorted(tracker['event_dates'])  # Dates of validated events
            }

            total_valid += tracker['valid_count']
            total_invalid += tracker['invalid_count']

        summary['total_valid'] = total_valid
        summary['total_invalid'] = total_invalid

        return summary


# =============================================================================
# AUTO-APPLIED ATTRIBUTE VALIDATOR
# Validates auto-applied Event Properties from 'properties' (Section 5.1 & 5.2)
# =============================================================================

class AutoAppliedValidator:
    """
    Validates auto-applied attributes (Section 5.1 & 5.2) from 'properties'.
    Samples 3 Custom Events and 3 Screen View Events.

    Reads from 'properties' for both client and backend events.
    """

    def __init__(self, parser: EventAttributeParser, sample_count: int = 3, backend_events: bool = False):
        self.parser = parser
        self.sample_count = sample_count
        self.backend_events = backend_events

        # Get auto-applied attribute definitions
        self.custom_attrs = parser.get_auto_applied_attributes('custom')
        self.screen_view_attrs = parser.get_auto_applied_attributes('screen_view')

    def _validate_data_type(self, value: Any, expected_type: str) -> bool:
        """Validate data type matches expected"""
        if value is None:
            return True  # Null handling done elsewhere

        type_map = {
            'string': str,
            'number': (int, float),
            'boolean': bool,
        }

        expected = type_map.get(expected_type)
        if not expected:
            return True

        # For numeric types, explicitly exclude booleans since bool is a subclass of int.
        if expected_type == 'number':
            return isinstance(value, (int, float)) and not isinstance(value, bool)

        return isinstance(value, expected)

    def _validate_enum(self, value: Any, enum_values: str) -> bool:
        """Validate value is in enum list"""
        if value is None:
            return True

        allowed = [v.strip().lower() for v in enum_values.split(',')]
        return str(value).lower() in allowed

    def _validate_pattern(self, value: Any, pattern: str) -> bool:
        """Validate value matches regex pattern"""
        if value is None:
            return True

        try:
            return bool(re.match(pattern, str(value)))
        except re.error:
            return True

    def _validate_minmax(self, value: Any, rule: str) -> bool:
        """Validate numeric value against min/max rules"""
        if value is None:
            return True

        try:
            num_value = float(value)
            parts = rule.split(',')
            for part in parts:
                part = part.strip().lower()
                if part.startswith('min:'):
                    min_val = float(part.split(':')[1])
                    if num_value < min_val:
                        return False
                elif part.startswith('max:'):
                    max_val = float(part.split(':')[1])
                    if num_value > max_val:
                        return False
            return True
        except (ValueError, IndexError):
            return True

    def validate_event(self, event: dict, attr_definitions: Dict[str, dict]) -> dict:
        """
        Validate a single event's auto-applied attributes from properties.
        """
        result = {
            'valid': True,
            'total_attrs': len(attr_definitions),
            'valid_attrs': 0,
            'invalid_attrs': 0,
            'issues': [],
            'issue_details': []
        }

        # Extract Event Properties from 'properties' for both client and backend modes
        # Client events (CLIENT-EVENTS): Event Properties are in 'properties'
        # Backend events (BACKEND-EVENTS): attributes are in top-level 'properties'
        traits = event.get('properties', {})
        if not traits:
            traits = {}

        for attr_name, attr_def in attr_definitions.items():
            is_valid = True

            # Check required
            if attr_def.get('required') == 'yes' and attr_name not in traits:
                result['issues'].append(f"missing_required:{attr_name}")
                result['issue_details'].append(f"MISSING_REQUIRED: {attr_name}")
                is_valid = False
                result['invalid_attrs'] += 1
                continue

            # Skip if not present and not required
            if attr_name not in traits:
                result['valid_attrs'] += 1
                continue

            value = traits[attr_name]

            # Check null not allowed
            if attr_def.get('allow_null') == 'no' and value is None:
                result['issues'].append(f"null_not_allowed:{attr_name}")
                result['issue_details'].append(f"NULL_NOT_ALLOWED: {attr_name} = None")
                is_valid = False
                result['invalid_attrs'] += 1
                continue

            # Skip further checks if null
            if value is None:
                result['valid_attrs'] += 1
                continue

            # Check data type
            expected_type = attr_def.get('data_type', '')
            if expected_type and not self._validate_data_type(value, expected_type):
                actual_type = type(value).__name__
                result['issues'].append(f"invalid_type:{attr_name}")
                result['issue_details'].append(
                    f"INVALID_TYPE: {attr_name} (expected: {expected_type}, got: {actual_type}, value: {repr(value)[:50]})")
                is_valid = False

            # Check enum
            validation = attr_def.get('validation', '')
            validation_value = attr_def.get('validation_value', '')

            if validation == 'enum' and validation_value:
                if not self._validate_enum(value, validation_value):
                    result['issues'].append(f"invalid_enum:{attr_name}")
                    result['issue_details'].append(f"INVALID_ENUM: {attr_name} (value: {repr(value)[:30]})")
                    is_valid = False

            # Check pattern
            if validation == 'pattern' and validation_value:
                if not self._validate_pattern(value, validation_value):
                    result['issues'].append(f"invalid_pattern:{attr_name}")
                    result['issue_details'].append(f"INVALID_PATTERN: {attr_name} (value: {repr(value)[:30]})")
                    is_valid = False

            # Check minmax
            if validation == 'minmax' and validation_value:
                if not self._validate_minmax(value, validation_value):
                    result['issues'].append(f"invalid_minmax:{attr_name}")
                    result['issue_details'].append(f"INVALID_MINMAX: {attr_name} (value: {value})")
                    is_valid = False

            if is_valid:
                result['valid_attrs'] += 1
            else:
                result['invalid_attrs'] += 1

        result['valid'] = result['invalid_attrs'] == 0
        return result

    def validate_all(self, events: List[dict], verbose: bool = False, include_events: List[str] = None) -> dict:
        """
        Validate auto-applied attributes from properties with retry-until-pass logic.

        For each unique event type, tries ALL available instances until one passes.
        This handles intermittent issues where early-fired events have incomplete traits.

        Args:
            events: List of event dicts
            verbose: Enable verbose output
            include_events: List of event names to force-include in validation
        Returns validation summary.
        """
        include_events = include_events or []

        # Group events by type and name
        # custom_events_by_name: {event_name: [event1, event2, ...]}
        custom_events_by_name = defaultdict(list)
        screen_view_events_by_name = defaultdict(list)

        for event in events:
            event_type = event.get('type', '')

            if event_type == 'screen':
                event_name = event.get('name', '') or 'Unknown Screen'
                screen_view_events_by_name[event_name].append(event)
            elif event_type == 'track':
                event_name = event.get('event', '')
                if not event_name:
                    continue
                event_info = self.parser.get_event_info(event_name)
                if event_info:
                    if event_info['type'] == 'Screen View':
                        screen_view_events_by_name[event_name].append(event)
                    else:
                        custom_events_by_name[event_name].append(event)

        # Determine which event names to validate
        # Priority: include_events first, then sample from remaining
        custom_names_to_validate = []
        screen_view_names_to_validate = []

        # Add forced events first
        for name in include_events:
            if name in custom_events_by_name and name not in custom_names_to_validate:
                custom_names_to_validate.append(name)
            elif name in screen_view_events_by_name and name not in screen_view_names_to_validate:
                screen_view_names_to_validate.append(name)

        # Fill remaining slots with other event names
        remaining_custom = [n for n in custom_events_by_name.keys() if n not in custom_names_to_validate]
        remaining_screen = [n for n in screen_view_events_by_name.keys() if n not in screen_view_names_to_validate]

        import random
        random.shuffle(remaining_custom)
        random.shuffle(remaining_screen)

        slots_left_custom = max(0, self.sample_count - len(custom_names_to_validate))
        slots_left_screen = max(0, self.sample_count - len(screen_view_names_to_validate))

        custom_names_to_validate.extend(remaining_custom[:slots_left_custom])
        screen_view_names_to_validate.extend(remaining_screen[:slots_left_screen])

        summary = {
            'mode': 'auto_applied_validation',
            'sample_count': self.sample_count,
            'custom_events': {
                'available': len(custom_events_by_name),
                'sampled': len(custom_names_to_validate),
                'attr_count': len(self.custom_attrs),
                'results': []
            },
            'screen_view_events': {
                'available': len(screen_view_events_by_name),
                'sampled': len(screen_view_names_to_validate),
                'attr_count': len(self.screen_view_attrs),
                'results': []
            },
            'total_valid': 0,
            'total_invalid': 0
        }

        _target = "properties"

        # Validate Custom Events with retry-until-pass
        print(
            f"\n[AUTO-APPLIED] Validating {len(custom_names_to_validate)} Custom Event types (Section 5.1) - checking {_target}...")
        for event_name in custom_names_to_validate:
            instances = custom_events_by_name[event_name]
            final_result = None

            # Try all instances until one passes
            for instance in instances:
                result = self.validate_event(instance, self.custom_attrs)
                result['event_name'] = event_name

                if result['valid']:
                    final_result = result
                    break  # Found a passing instance, stop trying
                else:
                    final_result = result  # Keep last failure in case all fail

            summary['custom_events']['results'].append(final_result)

            if final_result['valid']:
                summary['total_valid'] += 1
            else:
                summary['total_invalid'] += 1

            status = "✓" if final_result['valid'] else "✗"
            print(
                f"  {status} {event_name}: {final_result['valid_attrs']}/{final_result['total_attrs']} attributes valid")
            if final_result['issue_details'] and not final_result['valid']:
                for issue in final_result['issue_details']:
                    print(f"      ✗ {issue}")

        # Validate Screen View Events with retry-until-pass
        print(
            f"\n[AUTO-APPLIED] Validating {len(screen_view_names_to_validate)} Screen View Event types (Section 5.2) - checking {_target}...")
        for event_name in screen_view_names_to_validate:
            instances = screen_view_events_by_name[event_name]
            final_result = None

            # Try all instances until one passes
            for instance in instances:
                result = self.validate_event(instance, self.screen_view_attrs)
                result['event_name'] = event_name

                if result['valid']:
                    final_result = result
                    break  # Found a passing instance, stop trying
                else:
                    final_result = result  # Keep last failure in case all fail

            summary['screen_view_events']['results'].append(final_result)

            if final_result['valid']:
                summary['total_valid'] += 1
            else:
                summary['total_invalid'] += 1

            status = "✓" if final_result['valid'] else "✗"
            print(
                f"  {status} {event_name}: {final_result['valid_attrs']}/{final_result['total_attrs']} attributes valid")
            if final_result['issue_details'] and not final_result['valid']:
                for issue in final_result['issue_details']:
                    print(f"      ✗ {issue}")

        return summary


# =============================================================================
# USER ATTRIBUTE VALIDATOR (Section 7 - context.traits)
# =============================================================================

class UserAttributeValidator:
    """
    Validates context.traits against Section 7 (User Attributes) of the reference document.

    CLIENT-EVENTS: User Attributes are a fixed set of attributes present in context.traits
    for every client event. This is separate from Event Properties (validated under properties).

    NOTE: This validator is CLIENT-ONLY. Backend events do not have User Attributes.
    """

    def __init__(self, parser: EventAttributeParser, sample_count: int = 3):
        self.parser = parser
        self.sample_count = sample_count
        self.user_attr_defs = parser.get_user_attributes()

    def validate_single_event(self, event: dict) -> dict:
        """Validate a single event's context.traits against Section 7 User Attributes."""
        result = {
            'valid': True,
            'total_attrs': len(self.user_attr_defs),
            'valid_attrs': 0,
            'invalid_attrs': 0,
            'issues': [],
            'issue_details': []
        }

        # Extract context.traits
        context = event.get('context', {})
        traits = context.get('traits', {})
        if not traits:
            traits = {}

        for attr_name, attr_def in self.user_attr_defs.items():
            is_valid = True

            # Check required
            if attr_def.get('required') == 'yes' and attr_name not in traits:
                result['issues'].append(f"missing_required:{attr_name}")
                result['issue_details'].append(f"MISSING_REQUIRED: {attr_name}")
                is_valid = False
                result['invalid_attrs'] += 1
                continue

            # Skip if not present and not required
            if attr_name not in traits:
                result['valid_attrs'] += 1
                continue

            value = traits[attr_name]

            # Check null not allowed
            if attr_def.get('allow_null') == 'no' and value is None:
                result['issues'].append(f"null_not_allowed:{attr_name}")
                result['issue_details'].append(f"NULL_NOT_ALLOWED: {attr_name} = None (allow_null: no)")
                is_valid = False

            # Check string "null" when allow_null is no
            if attr_def.get('allow_null') == 'no' and isinstance(value, str) and value.lower() == 'null':
                result['issues'].append(f"string_null:{attr_name}")
                result['issue_details'].append(f"STRING_NULL: {attr_name} = \"null\" (string, allow_null: no)")
                is_valid = False

            # Type validation
            if value is not None and not (isinstance(value, str) and value.lower() == 'null'):
                expected_type = attr_def.get('data_type', '')
                type_valid = True
                if expected_type == 'string' and not isinstance(value, str):
                    type_valid = False
                elif expected_type == 'number' and (not isinstance(value, (int, float)) or isinstance(value, bool)):
                    type_valid = False
                elif expected_type == 'boolean' and not isinstance(value, bool):
                    # Also accept string "true"/"false" as booleans (known SDK behavior)
                    if isinstance(value, str) and value.lower() in ('true', 'false'):
                        type_valid = True
                    else:
                        type_valid = False

                if not type_valid:
                    detail = f"{attr_name} (expected: {expected_type}, got: {type(value).__name__}, value: {repr(value)})"
                    result['issues'].append(f"type_mismatch:{attr_name}")
                    result['issue_details'].append(f"INVALID_DATA_TYPE: {detail}")
                    is_valid = False

            # Enum validation
            if attr_def.get('validation') == 'enum' and value is not None:
                enum_str = attr_def.get('validation_value', '')
                if enum_str:
                    allowed = [v.strip().lower() for v in enum_str.split(',')]
                    val_check = str(value).strip().lower()
                    if val_check not in allowed and val_check != 'null':
                        allowed_preview = ', '.join(enum_str.split(',')[:5])
                        if len(enum_str.split(',')) > 5:
                            allowed_preview += ', ...'
                        detail = f"{attr_name} (value: {repr(value)}, allowed: [{allowed_preview}])"
                        result['issues'].append(f"enum_invalid:{attr_name}")
                        result['issue_details'].append(f"INVALID_ENUM_VALUE: {detail}")
                        is_valid = False

            # MinMax validation
            if attr_def.get('validation') == 'minmax' and value is not None:
                minmax_str = attr_def.get('validation_value', '')
                if 'min:' in minmax_str:
                    try:
                        min_val = float(minmax_str.split('min:')[1].split(',')[0].split('}')[0].strip())
                        if isinstance(value, (int, float)) and not isinstance(value, bool) and value < min_val:
                            detail = f"{attr_name} (value: {value}, min: {min_val})"
                            result['issues'].append(f"minmax_violation:{attr_name}")
                            result['issue_details'].append(f"INVALID_MINMAX: {detail}")
                            is_valid = False
                    except (ValueError, IndexError):
                        pass

            if is_valid:
                result['valid_attrs'] += 1
            else:
                result['invalid_attrs'] += 1

        if result['invalid_attrs'] > 0:
            result['valid'] = False

        return result

    def validate_all(self, events: list, verbose: bool = False) -> dict:
        """
        Validate context.traits User Attributes across all events with retry-until-pass logic.
        Samples events and validates each against Section 7.
        """
        if not self.user_attr_defs:
            print("[USER-ATTRS] No User Attributes found in Section 7. Skipping.")
            return {
                'total_events': len(events),
                'sampled': 0,
                'total_valid': 0,
                'total_invalid': 0,
                'attr_count': 0,
                'results': [],
                'retry_passed': []
            }

        print(f"\n[USER-ATTRS] Validating context.traits against {len(self.user_attr_defs)} User Attributes (Section 7)")

        # Group events by event name
        events_by_name = {}
        for event in events:
            event_name = event.get('event', event.get('name', ''))
            if not event_name or event_name == 'identify':
                continue
            if event_name not in events_by_name:
                events_by_name[event_name] = []
            events_by_name[event_name].append(event)

        total_valid = 0
        total_invalid = 0
        results = []
        retry_passed = []

        for event_name, event_list in sorted(events_by_name.items()):
            # Retry-until-pass: try all instances, pass if ANY passes
            best_result = None
            passed = False

            # Collect dates from all instances
            event_dates = set()
            for evt in event_list:
                d = extract_event_date(evt)
                if d:
                    event_dates.add(d)

            for idx, event in enumerate(event_list):
                result = self.validate_single_event(event)
                result['event_name'] = event_name
                result['instance_index'] = idx
                result['message_id'] = event.get('messageId', 'N/A')

                if result['valid']:
                    passed = True
                    best_result = result
                    break
                elif best_result is None or result['invalid_attrs'] < best_result['invalid_attrs']:
                    best_result = result

            if passed:
                total_valid += 1
                if idx > 0:
                    retry_passed.append({'event_name': event_name, 'passed_on_instance': idx})
            else:
                total_invalid += 1

            best_result['retry_passed'] = passed and idx > 0
            best_result['total_instances'] = len(event_list)
            best_result['event_dates'] = sorted(event_dates)
            results.append(best_result)

            status = "✅ PASS" if passed else "❌ FAIL"
            if verbose or not passed:
                print(f"  {status} {event_name} ({len(event_list)} instances)")
                if not passed and best_result.get('issue_details'):
                    for detail in best_result['issue_details'][:5]:
                        print(f"       ↳ {detail}")

        print(f"\n[USER-ATTRS] Results: {total_valid} passed, {total_invalid} failed out of {len(events_by_name)} event types")
        if retry_passed:
            print(f"[USER-ATTRS] {len(retry_passed)} event type(s) passed on retry (early instances had incomplete traits)")

        return {
            'total_events': len(events),
            'event_types_checked': len(events_by_name),
            'sampled': len(results),
            'total_valid': total_valid,
            'total_invalid': total_invalid,
            'attr_count': len(self.user_attr_defs),
            'results': results,
            'retry_passed': retry_passed
        }


# =============================================================================
# HTML REPORT GENERATOR
# =============================================================================

def generate_html_report(report: dict, parser: 'EventAttributeParser', output_path: str):
    """
    Generate a professional HTML report with event coverage.
    Shows all events from reference doc: validated, invalid, or not triggered.
    """

    metadata = report['metadata']
    summary = report['summary']
    by_event = report['by_event']

    # Get all events from reference doc
    all_events = parser.events  # {event_name: {id, type, placeholders, attributes}}

    # Categorize events by ID prefix
    categories = {
        'KPI Events (0XXX)': [],
        'Click Events (1XXX)': [],
        'Screen View Events (2XXX)': [],
        'Other Events (3XXX)': []
    }

    for event_name, event_info in all_events.items():
        event_id = event_info.get('id', '----')

        # Get validation status from results
        event_result = by_event.get(event_name, None)

        if event_result and event_result['validated'] > 0:
            status = 'valid' if event_result['invalid'] == 0 else 'invalid'
            validated = event_result['validated']
            valid_count = event_result['valid']
            invalid_count = event_result['invalid']
            issues = event_result.get('issue_details', [])
            event_dates = event_result.get('event_dates', [])
        else:
            status = 'not_triggered'
            validated = 0
            valid_count = 0
            invalid_count = 0
            issues = []
            event_dates = []

        event_data = {
            'id': event_id,
            'name': event_name,
            'status': status,
            'validated': validated,
            'valid': valid_count,
            'invalid': invalid_count,
            'issues': issues,
            'placeholders': event_info.get('placeholders', []),
            'event_dates': event_dates
        }

        # Categorize by ID
        if event_id.startswith('0'):
            categories['KPI Events (0XXX)'].append(event_data)
        elif event_id.startswith('1'):
            categories['Click Events (1XXX)'].append(event_data)
        elif event_id.startswith('2'):
            categories['Screen View Events (2XXX)'].append(event_data)
        elif event_id.startswith('3'):
            categories['Other Events (3XXX)'].append(event_data)
        else:
            categories['Other Events (3XXX)'].append(event_data)

    # Sort each category by event ID
    for cat in categories:
        categories[cat].sort(key=lambda x: x['id'])

    # Calculate coverage stats
    total_defined = len(all_events)
    triggered = sum(1 for e in by_event.values() if e['validated'] > 0)
    not_triggered = total_defined - triggered

    # Generate HTML
    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>S3 Event Validation Report - {metadata.get('validation_target', 'properties')}</title>
    <style>
        * {{
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }}

        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
            min-height: 100vh;
            color: #e4e4e7;
            line-height: 1.6;
        }}

        .container {{
            max-width: 1400px;
            margin: 0 auto;
            padding: 2rem;
        }}

        /* Header */
        .header {{
            text-align: center;
            margin-bottom: 2rem;
            padding: 2rem;
            background: linear-gradient(135deg, #0f3460 0%, #1a1a40 100%);
            border-radius: 16px;
            border: 1px solid #3a3a5c;
            box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3);
        }}

        .header h1 {{
            font-size: 2rem;
            font-weight: 700;
            background: linear-gradient(90deg, #00d9ff, #00ff88);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            background-clip: text;
            margin-bottom: 0.5rem;
        }}

        .header .subtitle {{
            color: #94a3b8;
            font-size: 0.95rem;
        }}

        .header .timestamp {{
            color: #64748b;
            font-size: 0.85rem;
            margin-top: 0.5rem;
        }}

        /* Summary Cards */
        .summary-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 1rem;
            margin-bottom: 2rem;
        }}

        .card {{
            background: linear-gradient(135deg, #1e1e3f 0%, #2a2a4a 100%);
            border-radius: 12px;
            padding: 1.5rem;
            border: 1px solid #3a3a5c;
            text-align: center;
            transition: transform 0.2s, box-shadow 0.2s;
        }}

        .card:hover {{
            transform: translateY(-2px);
            box-shadow: 0 8px 24px rgba(0, 0, 0, 0.3);
        }}

        .card .value {{
            font-size: 2.2rem;
            font-weight: 700;
            margin-bottom: 0.25rem;
        }}

        .card .label {{
            color: #94a3b8;
            font-size: 0.85rem;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }}

        .card.primary .value {{ color: #00d9ff; }}
        .card.success .value {{ color: #22c55e; }}
        .card.danger .value {{ color: #ef4444; }}
        .card.warning .value {{ color: #f59e0b; }}
        .card.info .value {{ color: #8b5cf6; }}

        /* Metadata */
        .metadata {{
            background: #1e1e3f;
            border-radius: 12px;
            padding: 1.5rem;
            margin-bottom: 2rem;
            border: 1px solid #3a3a5c;
        }}

        .metadata h3 {{
            color: #00d9ff;
            margin-bottom: 1rem;
            font-size: 1rem;
            text-transform: uppercase;
            letter-spacing: 1px;
        }}

        .metadata-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
            gap: 0.75rem;
        }}

        .metadata-item {{
            display: flex;
            gap: 0.5rem;
        }}

        .metadata-item .key {{
            color: #64748b;
            min-width: 140px;
        }}

        .metadata-item .val {{
            color: #e4e4e7;
            word-break: break-all;
        }}

        /* Category Section */
        .category {{
            background: #1e1e3f;
            border-radius: 12px;
            margin-bottom: 1.5rem;
            border: 1px solid #3a3a5c;
            overflow: hidden;
        }}

        .category-header {{
            background: linear-gradient(90deg, #0f3460 0%, #1a1a40 100%);
            padding: 1rem 1.5rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            cursor: pointer;
            user-select: none;
        }}

        .category-header:hover {{
            background: linear-gradient(90deg, #153a6e 0%, #222250 100%);
        }}

        .category-header h2 {{
            font-size: 1.1rem;
            font-weight: 600;
            color: #f8fafc;
        }}

        .category-stats {{
            display: flex;
            gap: 1rem;
            font-size: 0.85rem;
        }}

        .category-stats span {{
            padding: 0.25rem 0.75rem;
            border-radius: 20px;
            font-weight: 500;
        }}

        .stat-valid {{ background: rgba(34, 197, 94, 0.2); color: #22c55e; }}
        .stat-invalid {{ background: rgba(239, 68, 68, 0.2); color: #ef4444; }}
        .stat-not-triggered {{ background: rgba(148, 163, 184, 0.2); color: #94a3b8; }}

        .category-content {{
            padding: 0;
        }}

        /* Event Row */
        .event-row {{
            display: flex;
            align-items: flex-start;
            padding: 1rem 1.5rem;
            border-bottom: 1px solid #2a2a4a;
            transition: background 0.2s;
        }}

        .event-row:last-child {{
            border-bottom: none;
        }}

        .event-row:hover {{
            background: rgba(255, 255, 255, 0.02);
        }}

        .event-status {{
            width: 32px;
            height: 32px;
            border-radius: 8px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 1rem;
            margin-right: 1rem;
            flex-shrink: 0;
        }}

        .status-valid {{
            background: rgba(34, 197, 94, 0.15);
            color: #22c55e;
        }}

        .status-invalid {{
            background: rgba(239, 68, 68, 0.15);
            color: #ef4444;
        }}

        .status-not-triggered {{
            background: rgba(148, 163, 184, 0.1);
            color: #64748b;
        }}

        .event-info {{
            flex: 1;
        }}

        .event-name {{
            font-weight: 600;
            color: #f8fafc;
            margin-bottom: 0.25rem;
        }}

        .event-id {{
            color: #00d9ff;
            font-family: 'Monaco', 'Consolas', monospace;
            font-size: 0.85rem;
            margin-right: 0.5rem;
        }}

        .event-meta {{
            font-size: 0.85rem;
            color: #64748b;
        }}

        .event-meta .validated {{
            color: #94a3b8;
        }}

        .event-meta .valid-count {{
            color: #22c55e;
        }}

        .event-meta .invalid-count {{
            color: #ef4444;
        }}

        /* Issues */
        .issues {{
            margin-top: 0.75rem;
            padding: 0.75rem;
            background: rgba(239, 68, 68, 0.1);
            border-radius: 8px;
            border-left: 3px solid #ef4444;
        }}

        .issues-title {{
            font-size: 0.8rem;
            color: #ef4444;
            margin-bottom: 0.5rem;
            font-weight: 600;
        }}

        .issue-item {{
            font-size: 0.8rem;
            color: #fca5a5;
            padding: 0.25rem 0;
            font-family: 'Monaco', 'Consolas', monospace;
            word-break: break-all;
        }}

        .issues-more {{
            font-size: 0.75rem;
            color: #94a3b8;
            font-style: italic;
            margin-top: 0.5rem;
        }}

        /* Placeholders */
        .placeholders {{
            margin-top: 0.5rem;
        }}

        .placeholder-tag {{
            display: inline-block;
            background: rgba(139, 92, 246, 0.2);
            color: #a78bfa;
            padding: 0.15rem 0.5rem;
            border-radius: 4px;
            font-size: 0.75rem;
            margin-right: 0.25rem;
            margin-bottom: 0.25rem;
        }}

        /* Footer */
        .footer {{
            text-align: center;
            padding: 2rem;
            color: #64748b;
            font-size: 0.85rem;
        }}

        .footer a {{
            color: #00d9ff;
            text-decoration: none;
        }}

        /* Pass Rate Indicator */
        .pass-rate-bar {{
            height: 8px;
            background: #2a2a4a;
            border-radius: 4px;
            overflow: hidden;
            margin-top: 0.5rem;
        }}

        .pass-rate-fill {{
            height: 100%;
            background: linear-gradient(90deg, #22c55e, #16a34a);
            border-radius: 4px;
            transition: width 0.5s ease;
        }}

        /* Collapsible */
        .collapse-icon {{
            transition: transform 0.2s;
            color: #64748b;
        }}

        .category.collapsed .collapse-icon {{
            transform: rotate(-90deg);
        }}

        .category.collapsed .category-content {{
            display: none;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🔍 S3 Event {metadata.get('validation_target', 'properties')} Validation Report</h1>
            <div class="subtitle">{'BACKEND-EVENTS' if metadata.get('is_backend') else 'CLIENT-EVENTS'}: Validating {metadata.get('validation_target', 'properties')} (Custom + Placeholder Attributes)</div>
            <div class="timestamp">Generated: {metadata['timestamp']} · 🌐 {metadata.get('environment', 'N/A').upper()} · ⏱ {metadata.get('execution_time', 'N/A')}</div>
        </div>
'''

    # Summary cards
    pass_rate_num = float(summary['pass_rate'].replace('%', '')) if summary['pass_rate'] != 'N/A' else 0

    html += f'''
        <div class="summary-grid">
            <div class="card primary">
                <div class="value">{summary['total_events']:,}</div>
                <div class="label">Total Events</div>
            </div>
            <div class="card info">
                <div class="value">{summary['total_unique_events']}</div>
                <div class="label">Unique Types</div>
            </div>
            <div class="card primary">
                <div class="value">{summary['validated_count']}</div>
                <div class="label">Validated</div>
            </div>
            <div class="card success">
                <div class="value">{summary['total_valid']}</div>
                <div class="label">Valid</div>
            </div>
            <div class="card danger">
                <div class="value">{summary['total_invalid']}</div>
                <div class="label">Invalid</div>
            </div>
            <div class="card warning">
                <div class="value">{not_triggered}</div>
                <div class="label">Not Triggered</div>
            </div>
            <div class="card">
                <div class="value" style="color: {'#22c55e' if pass_rate_num >= 90 else '#f59e0b' if pass_rate_num >= 70 else '#ef4444'};">{summary['pass_rate']}</div>
                <div class="label">Pass Rate</div>
                <div class="pass-rate-bar">
                    <div class="pass-rate-fill" style="width: {pass_rate_num}%;"></div>
                </div>
            </div>
            <div class="card info">
                <div class="value">{total_defined}</div>
                <div class="label">Defined Events</div>
            </div>
        </div>
'''

    # Metadata section
    html += f'''
        <div class="metadata">
            <h3>📋 Configuration</h3>
            <div class="metadata-grid">
                <div class="metadata-item">
                    <span class="key">Platform:</span>
                    <span class="val">{metadata['platform'].upper()}</span>
                </div>
                <div class="metadata-item">
                    <span class="key">User ID Hash(es):</span>
                    <span class="val">{', '.join(metadata['user_id_hashes']) if isinstance(metadata.get('user_id_hashes'), list) else metadata.get('user_id_hashes', metadata.get('user_id_hash', 'N/A'))}</span>
                </div>
                <div class="metadata-item">
                    <span class="key">Date Mode:</span>
                    <span class="val">{metadata['date_config']['mode']}</span>
                </div>
                <div class="metadata-item">
                    <span class="key">Validate Count:</span>
                    <span class="val">{metadata['validate_count_per_event']} per event type</span>
                </div>
'''

    if metadata['date_config']['start_date']:
        html += f'''
                <div class="metadata-item">
                    <span class="key">Date Range:</span>
                    <span class="val">{metadata['date_config']['start_date']} to {metadata['date_config']['end_date']}</span>
                </div>
'''
    else:
        # Calculate actual dates covered
        days_back = metadata['date_config']['days_back']
        report_date = datetime.fromisoformat(metadata['timestamp'].split('T')[0])
        dates_covered = [(report_date - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days_back + 1)]
        dates_str = ', '.join(reversed(dates_covered))  # oldest to newest
        html += f'''
                <div class="metadata-item">
                    <span class="key">Days Back:</span>
                    <span class="val">{days_back} (0=today) → {dates_str}</span>
                </div>
'''

    html += '''
            </div>
        </div>
'''

    # Event categories
    html += f'''
        <h2 style="color: #00d9ff; margin-bottom: 1rem; font-size: 1.2rem;">📊 Event Coverage by Category ({metadata.get('validation_target', 'properties')} validation)</h2>
'''

    for cat_name, events in categories.items():
        if not events:
            continue

        # Calculate category stats
        cat_valid = sum(1 for e in events if e['status'] == 'valid')
        cat_invalid = sum(1 for e in events if e['status'] == 'invalid')
        cat_not_triggered = sum(1 for e in events if e['status'] == 'not_triggered')

        html += f'''
        <div class="category">
            <div class="category-header" onclick="this.parentElement.classList.toggle('collapsed')">
                <h2>{cat_name}</h2>
                <div class="category-stats">
                    <span class="stat-valid">✓ {cat_valid}</span>
                    <span class="stat-invalid">✗ {cat_invalid}</span>
                    <span class="stat-not-triggered">○ {cat_not_triggered}</span>
                    <span class="collapse-icon">▼</span>
                </div>
            </div>
            <div class="category-content">
'''

        for event in events:
            status_class = f"status-{event['status'].replace('_', '-')}"
            status_icon = '✓' if event['status'] == 'valid' else '✗' if event['status'] == 'invalid' else '○'

            html += f'''
                <div class="event-row">
                    <div class="event-status {status_class}">{status_icon}</div>
                    <div class="event-info">
                        <div class="event-name">
                            <span class="event-id">[{event['id']}]</span>
                            {event['name']}
                        </div>
'''

            if event['status'] == 'not_triggered':
                html += '''
                        <div class="event-meta">Not triggered in test data</div>
'''
            else:
                date_str = ''
                if event['event_dates']:
                    dates = event['event_dates']
                    if len(dates) == 1:
                        date_str = f' · <span style="color:#64748b;">📅 {dates[0]}</span>'
                    else:
                        date_str = f' · <span style="color:#64748b;">📅 {dates[0]} → {dates[-1]}</span>'
                html += f'''
                        <div class="event-meta">
                            <span class="validated">{event['validated']} validated</span> · 
                            <span class="valid-count">{event['valid']} valid</span> · 
                            <span class="invalid-count">{event['invalid']} invalid</span>{date_str}
                        </div>
'''

            # Show placeholders
            if event['placeholders']:
                html += '''
                        <div class="placeholders">
'''
                for ph in event['placeholders']:
                    html += f'''
                            <span class="placeholder-tag">{ph}</span>
'''
                html += '''
                        </div>
'''

            # Show issues for invalid events
            if event['status'] == 'invalid' and event['issues']:
                html += f'''
                        <div class="issues">
                            <div class="issues-title">Validation Issues ({metadata.get('validation_target', 'properties')}):</div>
'''
                for issue in event['issues']:
                    html += f'''
                            <div class="issue-item">• {html_escape(str(issue))}</div>
'''
                html += '''
                        </div>
'''

            html += '''
                    </div>
                </div>
'''

        html += '''
            </div>
        </div>
'''

    # User Attributes Section (Section 7 - context.traits) — client mode only
    user_attr_summary = report.get('user_attr_summary')
    if user_attr_summary and user_attr_summary.get('results'):
        ua_results = user_attr_summary['results']
        ua_valid = user_attr_summary.get('total_valid', 0)
        ua_invalid = user_attr_summary.get('total_invalid', 0)
        ua_attr_count = user_attr_summary.get('attr_count', 0)
        ua_total = ua_valid + ua_invalid
        ua_pass_rate = (ua_valid / ua_total * 100) if ua_total > 0 else 0

        html += f'''
        <div style="margin-top: 3rem; padding-top: 1.5rem; border-top: 2px solid #00d9ff;">

            <div class="header">
                <h1>🔐 User Attributes Validation Report</h1>
                <div class="subtitle">CLIENT-EVENTS: Validating context.traits (Section 7 — Fixed User Attributes)</div>
                <div class="timestamp">Validated {ua_attr_count} attributes across {ua_total} event types</div>
            </div>

            <div class="summary-grid">
                <div class="card primary">
                    <div class="value">{ua_total}</div>
                    <div class="label">Event Types</div>
                </div>
                <div class="card success">
                    <div class="value">{ua_valid}</div>
                    <div class="label">Valid</div>
                </div>
                <div class="card danger">
                    <div class="value">{ua_invalid}</div>
                    <div class="label">Invalid</div>
                </div>
                <div class="card info">
                    <div class="value">{ua_attr_count}</div>
                    <div class="label">Attributes Checked</div>
                </div>
                <div class="card">
                    <div class="value" style="color: {'#22c55e' if ua_pass_rate >= 90 else '#f59e0b' if ua_pass_rate >= 70 else '#ef4444'};">{ua_pass_rate:.1f}%</div>
                    <div class="label">Pass Rate</div>
                    <div class="pass-rate-bar">
                        <div class="pass-rate-fill" style="width: {ua_pass_rate}%;"></div>
                    </div>
                </div>
            </div>

            <div class="category">
                <div class="category-header" onclick="this.parentElement.classList.toggle('collapsed')">
                    <h2>User Attributes (context.traits)</h2>
                    <div class="category-stats">
                        <span class="stat-valid">✓ {ua_valid}</span>
                        <span class="stat-invalid">✗ {ua_invalid}</span>
                        <span class="collapse-icon">▼</span>
                    </div>
                </div>
                <div class="category-content">
'''

        sorted_ua = sorted(ua_results, key=lambda r: (r.get('valid', True), r.get('event_name', '')))
        for res in sorted_ua:
            ev_name = res.get('event_name', 'Unknown')
            is_valid = res.get('valid', True)
            instances = res.get('total_instances', 0)
            valid_attrs = res.get('valid_attrs', 0)
            invalid_attrs = res.get('invalid_attrs', 0)

            status_class = 'status-valid' if is_valid else 'status-invalid'
            status_icon = '✓' if is_valid else '✗'

            retry_html = ''
            if res.get('retry_passed'):
                retry_html = ' <span style="background:rgba(34,197,94,0.15);color:#22c55e;padding:2px 8px;border-radius:4px;font-size:0.75rem;margin-left:0.5rem;">retry-pass</span>'

            html += f'''
                <div class="event-row">
                    <div class="event-status {status_class}">{status_icon}</div>
                    <div class="event-info">
                        <div class="event-name">
                            {ev_name}{retry_html}
                        </div>
                        <div class="event-meta">
                            <span class="validated">{instances} instances</span> ·
                            <span class="valid-count">{valid_attrs} valid attrs</span> ·
                            <span class="invalid-count">{invalid_attrs} invalid attrs</span>'''

            ua_dates = res.get('event_dates', [])
            if ua_dates:
                if len(ua_dates) == 1:
                    html += f' · <span style="color:#64748b;">📅 {ua_dates[0]}</span>'
                else:
                    html += f' · <span style="color:#64748b;">📅 {ua_dates[0]} → {ua_dates[-1]}</span>'

            html += '''
                        </div>
'''

            if not is_valid and res.get('issue_details'):
                html += '''
                        <div class="issues">
                            <div class="issues-title">Validation Issues (context.traits):</div>
'''
                for detail in res['issue_details']:
                    html += f'''
                            <div class="issue-item">• {html_escape(str(detail))}</div>
'''
                html += '''
                        </div>
'''

            html += '''
                    </div>
                </div>
'''

        html += '''
                </div>
            </div>
        </div>
'''

    # Footer
    html += f'''
        <div class="footer">
            <p>S3 Event {metadata.get('validation_target', 'properties')} Validator · {'BACKEND-EVENTS' if metadata.get('is_backend') else 'CLIENT-EVENTS'} · Event Validation QA</p>
        </div>
    </div>
</body>
</html>
'''

    # Write HTML file
    with open(output_path, 'w') as f:
        f.write(html)

    print(f"[OUTPUT] HTML report saved to: {output_path}")


def generate_auto_applied_html_report(report: dict, parser: 'EventAttributeParser', output_path: str):
    """
    Generate HTML report for auto-applied attribute validation (properties).
    """

    metadata = report['metadata']
    summary = report['summary']
    custom_events = report['custom_events']
    screen_view_events = report['screen_view_events']

    pass_rate_num = float(summary['pass_rate'].replace('%', '')) if summary['pass_rate'] != 'N/A' else 0

    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Auto-Applied Attribute Validation Report - {metadata.get('validation_target', 'properties')}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
            min-height: 100vh;
            color: #e4e4e7;
            line-height: 1.6;
        }}
        .container {{ max-width: 1200px; margin: 0 auto; padding: 2rem; }}
        .header {{
            text-align: center;
            margin-bottom: 2rem;
            padding: 2rem;
            background: linear-gradient(135deg, #0f3460 0%, #1a1a40 100%);
            border-radius: 16px;
            border: 1px solid #3a3a5c;
        }}
        .header h1 {{
            font-size: 1.8rem;
            background: linear-gradient(90deg, #f59e0b, #ef4444);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 0.5rem;
        }}
        .header .subtitle {{ color: #94a3b8; font-size: 0.95rem; }}
        .header .timestamp {{ color: #64748b; font-size: 0.85rem; margin-top: 0.5rem; }}
        .summary-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 1rem;
            margin-bottom: 2rem;
        }}
        .card {{
            background: linear-gradient(135deg, #1e1e3f 0%, #2a2a4a 100%);
            border-radius: 12px;
            padding: 1.25rem;
            border: 1px solid #3a3a5c;
            text-align: center;
        }}
        .card .value {{ font-size: 1.8rem; font-weight: 700; margin-bottom: 0.25rem; }}
        .card .label {{ color: #94a3b8; font-size: 0.8rem; text-transform: uppercase; }}
        .card.success .value {{ color: #22c55e; }}
        .card.danger .value {{ color: #ef4444; }}
        .card.info .value {{ color: #8b5cf6; }}
        .card.warning .value {{ color: #f59e0b; }}
        .section {{
            background: #1e1e3f;
            border-radius: 12px;
            margin-bottom: 1.5rem;
            border: 1px solid #3a3a5c;
            overflow: hidden;
        }}
        .section-header {{
            background: linear-gradient(90deg, #0f3460 0%, #1a1a40 100%);
            padding: 1rem 1.5rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .section-header h2 {{ font-size: 1.1rem; color: #f8fafc; }}
        .section-header .badge {{
            padding: 0.25rem 0.75rem;
            border-radius: 20px;
            font-size: 0.8rem;
            font-weight: 500;
        }}
        .badge-success {{ background: rgba(34, 197, 94, 0.2); color: #22c55e; }}
        .badge-danger {{ background: rgba(239, 68, 68, 0.2); color: #ef4444; }}
        .badge-info {{ background: rgba(139, 92, 246, 0.2); color: #a78bfa; }}
        .event-item {{
            padding: 1rem 1.5rem;
            border-bottom: 1px solid #2a2a4a;
            display: flex;
            align-items: flex-start;
            gap: 1rem;
        }}
        .event-item:last-child {{ border-bottom: none; }}
        .event-status {{
            width: 28px;
            height: 28px;
            border-radius: 6px;
            display: flex;
            align-items: center;
            justify-content: center;
            flex-shrink: 0;
        }}
        .status-valid {{ background: rgba(34, 197, 94, 0.15); color: #22c55e; }}
        .status-invalid {{ background: rgba(239, 68, 68, 0.15); color: #ef4444; }}
        .event-info {{ flex: 1; }}
        .event-name {{ font-weight: 600; color: #f8fafc; margin-bottom: 0.25rem; }}
        .event-stats {{ font-size: 0.85rem; color: #94a3b8; }}
        .event-stats .valid {{ color: #22c55e; }}
        .event-stats .invalid {{ color: #ef4444; }}
        .issues {{
            margin-top: 0.75rem;
            padding: 0.75rem;
            background: rgba(239, 68, 68, 0.1);
            border-radius: 6px;
            border-left: 3px solid #ef4444;
        }}
        .issue-item {{
            font-size: 0.8rem;
            color: #fca5a5;
            padding: 0.2rem 0;
            font-family: 'Monaco', monospace;
        }}
        .attr-info {{
            background: #2a2a4a;
            padding: 1rem 1.5rem;
            font-size: 0.85rem;
            color: #94a3b8;
            border-top: 1px solid #3a3a5c;
        }}
        .footer {{
            text-align: center;
            padding: 2rem;
            color: #64748b;
            font-size: 0.85rem;
        }}
        .pass-rate-bar {{
            height: 6px;
            background: #2a2a4a;
            border-radius: 3px;
            overflow: hidden;
            margin-top: 0.5rem;
        }}
        .pass-rate-fill {{
            height: 100%;
            background: linear-gradient(90deg, #22c55e, #16a34a);
            border-radius: 3px;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>⚙️ Auto-Applied Attribute Validation ({metadata.get('validation_target', 'properties')})</h1>
            <div class="subtitle">{'BACKEND-EVENTS' if metadata.get('is_backend') else 'CLIENT-EVENTS'}: Section 5.1 (Custom Events) & Section 5.2 (Screen View Events)</div>
            <div class="timestamp">Generated: {metadata['timestamp']} · 🌐 {metadata.get('environment', 'N/A').upper()} · ⏱ {metadata.get('execution_time', 'N/A')}</div>
        </div>

        <div class="summary-grid">
            <div class="card info">
                <div class="value">{summary['total_events']:,}</div>
                <div class="label">Total Events</div>
            </div>
            <div class="card warning">
                <div class="value">{summary['custom_events_sampled']}</div>
                <div class="label">Unique Custom Events</div>
            </div>
            <div class="card warning">
                <div class="value">{summary['screen_view_events_sampled']}</div>
                <div class="label">Unique Screen View Events</div>
            </div>
            <div class="card success">
                <div class="value">{summary['total_valid']}</div>
                <div class="label">Valid</div>
            </div>
            <div class="card danger">
                <div class="value">{summary['total_invalid']}</div>
                <div class="label">Invalid</div>
            </div>
            <div class="card">
                <div class="value" style="color: {'#22c55e' if pass_rate_num >= 90 else '#f59e0b' if pass_rate_num >= 70 else '#ef4444'};">{summary['pass_rate']}</div>
                <div class="label">Pass Rate</div>
                <div class="pass-rate-bar">
                    <div class="pass-rate-fill" style="width: {pass_rate_num}%;"></div>
                </div>
            </div>
        </div>

        <div class="section" style="margin-bottom: 1.5rem;">
            <div class="section-header">
                <h2>📋 Configuration</h2>
            </div>
            <div style="padding: 1rem 1.5rem; font-size: 0.9rem;">
                <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 0.75rem;">
                    <div><span style="color: #64748b;">Platform:</span> <span style="color: #e4e4e7;">{metadata['platform'].upper()}</span></div>
                    <div><span style="color: #64748b;">Sample Count:</span> <span style="color: #e4e4e7;">{metadata['sample_count']} per event type</span></div>
                    <div style="grid-column: 1 / -1;"><span style="color: #64748b;">Customer ID(s) (userId hash):</span> <span style="color: #00d9ff; font-family: Monaco, monospace; font-size: 0.85rem;">{', '.join(metadata['user_id_hashes']) if isinstance(metadata.get('user_id_hashes'), list) else metadata.get('user_id_hashes', metadata.get('user_id_hash', 'N/A'))}</span></div>
                    <div><span style="color: #64748b;">Date Mode:</span> <span style="color: #e4e4e7;">{metadata['date_config']['mode']}</span></div>
                    <div><span style="color: #64748b;">Days Back:</span> <span style="color: #e4e4e7;">{metadata['date_config'].get('days_back', 'N/A')}</span></div>
                </div>
            </div>
        </div>
'''

    # Custom Events Section
    custom_valid = sum(1 for r in custom_events['results'] if r['valid'])
    custom_invalid = len(custom_events['results']) - custom_valid

    html += f'''
        <div class="section">
            <div class="section-header">
                <h2>📦 Custom Events (Section 5.1) - {metadata.get('validation_target', 'properties')}</h2>
                <div>
                    <span class="badge badge-success">✓ {custom_valid}</span>
                    <span class="badge badge-danger">✗ {custom_invalid}</span>
                    <span class="badge badge-info">{custom_events['attr_count']} attrs</span>
                </div>
            </div>
            <div class="attr-info">
                Checking {custom_events['attr_count']} auto-applied attributes in {metadata.get('validation_target', 'properties')} per event (sampled {custom_events['sampled']} of {custom_events['available']} available)
            </div>
'''

    for result in custom_events['results']:
        status_class = 'status-valid' if result['valid'] else 'status-invalid'
        status_icon = '✓' if result['valid'] else '✗'

        html += f'''
            <div class="event-item">
                <div class="event-status {status_class}">{status_icon}</div>
                <div class="event-info">
                    <div class="event-name">{result['event_name']}</div>
                    <div class="event-stats">
                        <span class="valid">{result['valid_attrs']} valid</span> / 
                        <span class="invalid">{result['invalid_attrs']} invalid</span> / 
                        {result['total_attrs']} total attributes
                    </div>
'''

        if result.get('issue_details'):
            html += '''
                    <div class="issues">
'''
            for issue in result['issue_details']:
                html += f'''
                        <div class="issue-item">• {html_escape(str(issue))}</div>
'''
            html += '''
                    </div>
'''

        html += '''
                </div>
            </div>
'''

    html += '''
        </div>
'''

    # Screen View Events Section
    sv_valid = sum(1 for r in screen_view_events['results'] if r['valid'])
    sv_invalid = len(screen_view_events['results']) - sv_valid

    html += f'''
        <div class="section">
            <div class="section-header">
                <h2>📱 Screen View Events (Section 5.2) - {metadata.get('validation_target', 'properties')}</h2>
                <div>
                    <span class="badge badge-success">✓ {sv_valid}</span>
                    <span class="badge badge-danger">✗ {sv_invalid}</span>
                    <span class="badge badge-info">{screen_view_events['attr_count']} attrs</span>
                </div>
            </div>
            <div class="attr-info">
                Checking {screen_view_events['attr_count']} auto-applied attributes in {metadata.get('validation_target', 'properties')} per event (sampled {screen_view_events['sampled']} of {screen_view_events['available']} available)
            </div>
'''

    for result in screen_view_events['results']:
        status_class = 'status-valid' if result['valid'] else 'status-invalid'
        status_icon = '✓' if result['valid'] else '✗'

        html += f'''
            <div class="event-item">
                <div class="event-status {status_class}">{status_icon}</div>
                <div class="event-info">
                    <div class="event-name">{result['event_name']}</div>
                    <div class="event-stats">
                        <span class="valid">{result['valid_attrs']} valid</span> / 
                        <span class="invalid">{result['invalid_attrs']} invalid</span> / 
                        {result['total_attrs']} total attributes
                    </div>
'''

        if result.get('issue_details'):
            html += '''
                    <div class="issues">
'''
            for issue in result['issue_details']:
                html += f'''
                        <div class="issue-item">• {html_escape(str(issue))}</div>
'''
            html += '''
                    </div>
'''

        html += '''
                </div>
            </div>
'''

    html += '''
        </div>
'''

    # Footer
    html += f'''
        <div class="footer">
            <p>Auto-Applied {metadata.get('validation_target', 'properties')} Validator · {'BACKEND-EVENTS' if metadata.get('is_backend') else 'CLIENT-EVENTS'} · Event Validation QA</p>
        </div>
    </div>
</body>
</html>
'''

    with open(output_path, 'w') as f:
        f.write(html)

    print(f"[OUTPUT] HTML report saved to: {output_path}")


# =============================================================================
# MAIN
# =============================================================================

def main():
    import argparse
    import time

    script_start_time = time.time()

    parser = argparse.ArgumentParser(
        description='Validate S3 event attributes. Client events: validates properties (Event Properties) + context.traits (User Attributes). Backend events (--backend-events): validates properties only.'
    )

    # Mutually exclusive group: either --account-guid OR --account-guid-hash
    guid_group = parser.add_mutually_exclusive_group(required=True)
    guid_group.add_argument(
        '--account-guid',
        help='Account GUID(s), comma-separated for multiple (will be SHA256 hashed to match userId)'
    )
    guid_group.add_argument(
        '--account-guid-hash',
        help='Already hashed account GUID(s), comma-separated for multiple (used directly as userId)'
    )

    parser.add_argument(
        '--platform',
        choices=['both', 'ios', 'android'],
        default='ios',
        help='Platform to fetch events from'
    )
    parser.add_argument(
        '--days-back',
        type=int,
        default=None,
        help='Number of days to look back from today (0=today only). Cannot be used with --start-date/--end-date'
    )
    parser.add_argument(
        '--start-date',
        type=str,
        default=None,
        help='Start date for date range (format: YYYY-MM-DD). Use with --end-date'
    )
    parser.add_argument(
        '--end-date',
        type=str,
        default=None,
        help='End date for date range (format: YYYY-MM-DD). Use with --start-date'
    )
    parser.add_argument(
        '--aws-profile',
        type=str,
        required=False,
        default=None,
        help='AWS profile name for SSO authentication. Optional — if not provided, falls back to environment-based credentials (e.g. GitHub Actions)'
    )
    parser.add_argument(
        '--max-files-per-day',
        type=int,
        default=0,
        help='Max .gz files per day (0=all)'
    )
    parser.add_argument(
        '--validate-count',
        type=int,
        default=DEFAULT_VALIDATE_COUNT,
        help=f'Validate only first N occurrences of each event type (default: {DEFAULT_VALIDATE_COUNT})'
    )
    parser.add_argument(
        '--reference-md',
        default=DEFAULT_REFERENCE_MD,
        help='Path to COMPLETE_CLIENT_EVENT_ATTRIBUTE_REFERENCE.md'
    )
    parser.add_argument(
        '--output',
        default='validation_report.json',
        help='Output JSON report path'
    )
    parser.add_argument(
        '--html',
        type=str,
        nargs='?',
        const='validation_report.html',
        default=None,
        help='Generate HTML report (optional: specify filename, default: validation_report.html)'
    )
    parser.add_argument(
        '--validate-auto-applied',
        action='store_true',
        help='Validate only auto-applied attributes (Section 5.1 & 5.2). Samples 3 Custom + 3 Screen View events. Skips all other validations.'
    )
    parser.add_argument(
        '--include-events',
        type=str,
        default=None,
        help='Comma-separated list of event names to force-include in auto-applied validation (e.g., "App Updated,Vault Unlocked")'
    )
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Enable verbose output'
    )
    parser.add_argument(
        '--backend-events',
        action='store_true',
        help='Validate backend events (BACKEND-EVENTS) instead of client events (CLIENT-EVENTS)'
    )
    parser.add_argument(
        '--prod',
        action='store_true',
        help='Validate against production environment. Default is staging.'
    )

    args = parser.parse_args()

    # Resolve environment
    args.environment = 'prod' if args.prod else 'staging'

    # Validate date arguments
    has_days_back = args.days_back is not None
    has_date_range = args.start_date is not None or args.end_date is not None

    if has_days_back and has_date_range:
        print("[ERROR] Cannot use --days-back together with --start-date/--end-date")
        print("[ERROR] Use either --days-back OR (--start-date and --end-date)")
        sys.exit(1)

    if (args.start_date and not args.end_date) or (args.end_date and not args.start_date):
        print("[ERROR] Both --start-date and --end-date must be provided together")
        sys.exit(1)

    # Validate --include-events requires --validate-auto-applied
    if args.include_events and not args.validate_auto_applied:
        print("[ERROR] --include-events can only be used with --validate-auto-applied")
        sys.exit(1)

    # Select reference MD based on --backend-events flag
    if args.backend_events:
        args.reference_md = DEFAULT_BACKEND_REFERENCE_MD
        validation_mode = "BACKEND EVENTS (BACKEND-EVENTS)"
    else:
        # Use default or user-provided reference MD
        if args.reference_md == DEFAULT_REFERENCE_MD:
            args.reference_md = DEFAULT_CLIENT_REFERENCE_MD
        validation_mode = "CLIENT EVENTS (CLIENT-EVENTS)"

    # Default to today if no date option specified
    if not has_days_back and not has_date_range:
        args.days_back = 0

    # Determine validation target label based on mode
    # Both client and backend now validate Event Properties under 'properties'
    # Client mode additionally validates User Attributes under 'context.traits' (Section 7)
    validation_target = "properties"

    print("=" * 70)
    print(f"S3 EVENT {validation_target.upper()} VALIDATOR - {validation_mode}")
    print(f"ENVIRONMENT: {args.environment.upper()}")
    print("=" * 70)

    if args.validate_auto_applied:
        print(f"\n[MODE] Auto-Applied Attribute Validation (Section 5.1 & 5.2) - {validation_target}")
        print(f"[CONFIG] Sample {args.validate_count} Custom Events + {args.validate_count} Screen View Events")
    else:
        print(f"\n[CONFIG] Validate first {args.validate_count} occurrence(s) of each event type")
        print("[CONFIG] Skip remaining occurrences to save time")
        print("[CONFIG] Auto-applied attributes (Section 5.1 & 5.2) are EXCLUDED")
        print(f"[CONFIG] Validating {validation_target} ({validation_mode})")

    # Show date range config
    if args.start_date and args.end_date:
        print(f"[CONFIG] Date range: {args.start_date} to {args.end_date}")
    else:
        print(f"[CONFIG] Days back: {args.days_back} (0=today only)")

    # Parse reference document
    if not os.path.exists(args.reference_md):
        print(f"\n[ERROR] Reference document not found: {args.reference_md}")
        sys.exit(1)

    attr_parser = EventAttributeParser(args.reference_md)

    # Determine userIds (hash if needed) — supports comma-separated multiple accounts
    account_guids = []
    user_ids = []

    if args.account_guid:
        raw_guids = [g.strip() for g in args.account_guid.split(',') if g.strip()]
        for guid in raw_guids:
            hashed = hash_account_guid(guid)
            account_guids.append(guid)
            user_ids.append(hashed)
        print(f"\n[CONFIG] Account GUID(s): {len(account_guids)}")
        for i, (g, h) in enumerate(zip(account_guids, user_ids), 1):
            print(f"  [{i}] {g} → {h}")
    else:
        raw_hashes = [h.strip() for h in args.account_guid_hash.split(',') if h.strip()]
        for h in raw_hashes:
            user_ids.append(h)
        print(f"\n[CONFIG] Pre-hashed userId(s): {len(user_ids)}")
        for i, h in enumerate(user_ids, 1):
            print(f"  [{i}] {h}")

    # Fetch events from S3 — single pass for all accounts
    events = fetch_s3_events(
        user_ids=user_ids,
        platform=args.platform,
        days_back=args.days_back,
        start_date=args.start_date,
        end_date=args.end_date,
        max_files_per_day=args.max_files_per_day,
        aws_profile=args.aws_profile,
        verbose=args.verbose,
        is_backend=args.backend_events,
        environment=args.environment
    )

    if not events:
        print("\n[WARNING] No events found. Cannot validate.")
        sys.exit(0)

    # Branch based on validation mode
    if args.validate_auto_applied:
        # AUTO-APPLIED VALIDATION MODE
        print("\n" + "=" * 70)
        print(f"VALIDATING AUTO-APPLIED ATTRIBUTES IN {validation_target} (Section 5.1 & 5.2)")
        print("=" * 70)
        print(f"\n[MODE] Auto-applied validation only - checking {validation_target}")
        print(f"[MODE] Sampling {args.validate_count} Custom Events + {args.validate_count} Screen View Events")
        print(f"[MODE] Skipping all custom/placeholder attribute validation")

        auto_validator = AutoAppliedValidator(attr_parser, sample_count=args.validate_count, backend_events=args.backend_events)
        include_events = [e.strip() for e in args.include_events.split(',')] if args.include_events else []
        summary = auto_validator.validate_all(events, verbose=args.verbose, include_events=include_events)

        # Print summary
        print(f"\n[EXECUTION SUMMARY]")
        print(f"  Custom Events Available: {summary['custom_events']['available']}")
        print(f"  Custom Events Sampled: {summary['custom_events']['sampled']}")
        print(f"  Screen View Events Available: {summary['screen_view_events']['available']}")
        print(f"  Screen View Events Sampled: {summary['screen_view_events']['sampled']}")

        print(f"\n[VALIDATION RESULTS]")
        print(f"  Total Valid: {summary['total_valid']}")
        print(f"  Total Invalid: {summary['total_invalid']}")
        total_sampled = summary['custom_events']['sampled'] + summary['screen_view_events']['sampled']
        if total_sampled > 0:
            pass_rate = (summary['total_valid'] / total_sampled) * 100
            print(f"  Pass Rate: {pass_rate:.1f}%")

        print("-" * 70)

        # Save report
        report = {
            'metadata': {
                'account_guids': account_guids if account_guids else '(provided as hashes)',
                'user_id_hashes': user_ids,
                'platform': args.platform,
                'date_config': {
                    'mode': 'date_range' if args.start_date else 'days_back',
                    'days_back': args.days_back,
                    'start_date': args.start_date,
                    'end_date': args.end_date
                },
                'validation_mode': 'auto_applied',
                'validation_target': validation_target,
                'is_backend': args.backend_events,
                'environment': args.environment,
                'sample_count': args.validate_count,
                'reference_md': args.reference_md,
                'timestamp': datetime.now().isoformat(),
                'validation_scope': f'Auto-applied attributes in {validation_target} (Section 5.1 & 5.2)'
            },
            'summary': {
                'total_events': len(events),
                'custom_events_available': summary['custom_events']['available'],
                'custom_events_sampled': summary['custom_events']['sampled'],
                'custom_attrs_checked': summary['custom_events']['attr_count'],
                'screen_view_events_available': summary['screen_view_events']['available'],
                'screen_view_events_sampled': summary['screen_view_events']['sampled'],
                'screen_view_attrs_checked': summary['screen_view_events']['attr_count'],
                'total_valid': summary['total_valid'],
                'total_invalid': summary['total_invalid'],
                'pass_rate': f"{pass_rate:.1f}%" if total_sampled > 0 else "N/A"
            },
            'custom_events': summary['custom_events'],
            'screen_view_events': summary['screen_view_events']
        }

        with open(args.output, 'w') as f:
            json.dump(report, f, indent=2, default=str)

        print(f"\n[OUTPUT] Report saved to: {args.output}")

        # User Attributes validation is NOT run in auto-applied mode
        # (already validated in standard mode which runs first)

        # Add execution time to report for HTML
        report['metadata']['execution_time'] = format_duration(time.time() - script_start_time)

        # Generate HTML report (no User Attributes section in auto-applied mode)
        if args.html:
            generate_auto_applied_html_report(report, attr_parser, args.html)

        print("=" * 70)

        # Exit code
        elapsed = time.time() - script_start_time
        print(f"\n⏱ Execution time: {format_duration(elapsed)}")
        if summary['total_invalid'] > 0:
            print(f"\n✗ AUTO-APPLIED FAILED: {summary['total_invalid']} sampled event(s) have properties auto-applied attribute issues")
            sys.exit(1)
        else:
            print(f"\n✓ AUTO-APPLIED PASSED: All {summary['total_valid']} sampled events have valid properties auto-applied attributes")
            sys.exit(0)

    # STANDARD VALIDATION MODE (custom + placeholder attributes)
    # Validate events
    print("\n" + "=" * 70)
    print(f"VALIDATING EVENT-SPECIFIC ATTRIBUTES IN {validation_target}")
    print("=" * 70)

    validator = EventTraitValidator(attr_parser, validate_count=args.validate_count, backend_events=args.backend_events)
    summary = validator.validate_all(events, verbose=args.verbose)

    # Print summary
    print(f"\n[EXECUTION SUMMARY]")
    print(f"  Total Events Fetched: {summary['total_events']}")
    print(f"  Unique Event Types Seen: {summary['total_unique_events']}")
    print(f"  Actually Validated: {summary['validated_count']}")
    print(f"  Skipped (identify/unknown): {summary['skipped_untrackable']}")
    print(f"  Skipped (already validated): {summary['skipped_already_validated']}")
    print(f"  Time Saved: ~{summary['skipped_already_validated']} validations skipped!")

    print(f"\n[VALIDATION RESULTS]")
    print(f"  Valid: {summary['total_valid']}")
    print(f"  Invalid: {summary['total_invalid']}")

    if summary['validated_count'] > 0:
        pass_rate = (summary['total_valid'] / summary['validated_count']) * 100
        print(f"  Pass Rate: {pass_rate:.1f}%")

    print(f"\n[BY EVENT TYPE]")
    print("-" * 70)

    # Sort by event ID
    sorted_events = sorted(
        summary['by_event'].items(),
        key=lambda x: x[1]['event_id'] or '9999'
    )

    for event_name, stats in sorted_events:
        event_id_str = f"[{stats['event_id']}]" if stats['event_id'] else "[----]"

        if stats['validated'] == 0:
            # Only untrackable occurrences
            print(f"  ⊘ {event_id_str} {event_name}: {stats['total_occurrences']} occurrences (not validated)")
            continue

        status = "✓" if stats['invalid'] == 0 else "✗"

        print(f"  {status} {event_id_str} {event_name}:")
        print(
            f"      Occurrences: {stats['total_occurrences']} total, {stats['validated']} validated, {stats['skipped_after_validation']} skipped")
        print(f"      Results: {stats['valid']} valid, {stats['invalid']} invalid")

        if stats['placeholders']:
            print(f"      Placeholders: {', '.join(stats['placeholders'])}")

        if stats['invalid'] > 0:
            # Show detailed issues with values
            if stats.get('issue_details'):
                print(f"      Issues ({validation_target}):")
                for detail in stats['issue_details']:
                    print(f"        ✗ {detail}")
            else:
                # Fallback to summary (shouldn't happen with new code)
                if stats['issues']['missing_required']:
                    print(f"      ✗ Missing Required: {', '.join(stats['issues']['missing_required'])}")
                if stats['issues']['null_not_allowed']:
                    print(f"      ✗ Null Not Allowed: {', '.join(stats['issues']['null_not_allowed'])}")
                if stats['issues']['invalid_data_type']:
                    print(f"      ✗ Invalid Data Type: {', '.join(stats['issues']['invalid_data_type'])}")
                if stats['issues']['invalid_enum_value']:
                    print(f"      ✗ Invalid Enum Value: {', '.join(stats['issues']['invalid_enum_value'])}")
                if stats['issues']['invalid_pattern']:
                    print(f"      ✗ Invalid Pattern: {', '.join(stats['issues']['invalid_pattern'])}")
                if stats['issues']['invalid_minmax']:
                    print(f"      ✗ Invalid Min/Max: {', '.join(stats['issues']['invalid_minmax'])}")

    print("-" * 70)

    # Save report
    report = {
        'metadata': {
            'account_guids': account_guids if account_guids else '(provided as hashes)',
            'user_id_hashes': user_ids,
            'platform': args.platform,
            'date_config': {
                'mode': 'date_range' if args.start_date else 'days_back',
                'days_back': args.days_back,
                'start_date': args.start_date,
                'end_date': args.end_date
            },
            'validate_count_per_event': args.validate_count,
            'validation_target': validation_target,
            'is_backend': args.backend_events,
            'environment': args.environment,
            'reference_md': args.reference_md,
            'timestamp': datetime.now().isoformat(),
            'validation_scope': f'Custom + Placeholder attributes in {validation_target} (excludes auto-applied)'
        },
        'summary': {
            'total_events': summary['total_events'],
            'total_unique_events': summary['total_unique_events'],
            'validated_count': summary['validated_count'],
            'skipped_untrackable': summary['skipped_untrackable'],
            'skipped_already_validated': summary['skipped_already_validated'],
            'total_valid': summary['total_valid'],
            'total_invalid': summary['total_invalid'],
            'pass_rate': f"{(summary['total_valid'] / summary['validated_count'] * 100):.1f}%" if summary[
                                                                                                      'validated_count'] > 0 else "N/A"
        },
        'by_event': summary['by_event']
    }

    with open(args.output, 'w') as f:
        json.dump(report, f, indent=2, default=str)

    print(f"\n[OUTPUT] Report saved to: {args.output}")

    # =================================================================
    # USER ATTRIBUTES VALIDATION (Section 7 - context.traits)
    # Client mode only — validates fixed User Attributes under context.traits
    # =================================================================
    user_attr_summary = None
    if not args.backend_events and attr_parser.user_attributes:
        print("\n" + "=" * 70)
        print("VALIDATING USER ATTRIBUTES IN context.traits (Section 7)")
        print("=" * 70)

        user_attr_validator = UserAttributeValidator(attr_parser)
        user_attr_summary = user_attr_validator.validate_all(events, verbose=args.verbose)

        ua_json_path = args.output.replace('.json', '_user_attributes.json')
        with open(ua_json_path, 'w') as f:
            ua_report = {'metadata': report['metadata'].copy(), 'summary': user_attr_summary}
            ua_report['metadata']['validation_target'] = 'context.traits'
            json.dump(ua_report, f, indent=2, default=str)
        print(f"[OUTPUT] User Attributes JSON saved to: {ua_json_path}")

    # Add user_attr_summary to report so HTML generator can include it
    report['user_attr_summary'] = user_attr_summary

    # Add execution time to report for HTML
    elapsed = time.time() - script_start_time
    report['metadata']['execution_time'] = format_duration(elapsed)

    # Generate combined HTML report (includes User Attributes section if available)
    if args.html:
        generate_html_report(report, attr_parser, args.html)

    print("=" * 70)

    # Exit code
    print(f"\n⏱ Execution time: {format_duration(elapsed)}")

    has_event_prop_failures = summary['total_invalid'] > 0
    has_user_attr_failures = user_attr_summary and user_attr_summary.get('total_invalid', 0) > 0

    if has_event_prop_failures or has_user_attr_failures:
        if has_event_prop_failures:
            print(f"\n✗ EVENT PROPERTIES FAILED: {summary['total_invalid']} event(s) have properties issues")
        if has_user_attr_failures:
            print(f"✗ USER ATTRIBUTES FAILED: {user_attr_summary['total_invalid']} event type(s) have context.traits issues")
        sys.exit(1)
    else:
        print(f"\n✓ EVENT PROPERTIES PASSED: All {summary['total_valid']} validated events have valid properties")
        if user_attr_summary:
            print(f"✓ USER ATTRIBUTES PASSED: All {user_attr_summary['total_valid']} event types have valid context.traits")
        sys.exit(0)


if __name__ == '__main__':
    main()

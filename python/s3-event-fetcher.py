#!/usr/bin/env python3
"""
S3 Event Fetcher for HighTouch Analytics Validation
====================================================
Fetches events from S3 bucket, filters by userId (SHA256 hashed account GUID),
and outputs filtered events in JSON format for JMeter validation.
"""

import boto3
import gzip
import json
import hashlib
import sys
import os
from datetime import datetime, timedelta
from pathlib import Path

# =============================================================================
# CONFIGURATION (loaded from environment variables)
# =============================================================================

S3_BUCKET = os.environ.get('S3_BUCKET', 'your-s3-bucket-name')
S3_BASE_PATH = os.environ.get('S3_BASE_PATH', 'hightouch-events/workspaceId=XXXXX')
AWS_REGION = os.environ.get('AWS_REGION', 'us-east-1')

# Platform-specific sync IDs
SYNC_IDS = {
    'ios': os.environ.get('SYNC_ID_IOS', 'your-ios-sync-id'),
    'android': os.environ.get('SYNC_ID_ANDROID', 'your-android-sync-id')
}

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def hash_account_guid(guid):
    """
    Hash account GUID using SHA256 to match userId in events.
    
    Args:
        guid (str): Account GUID to hash
        
    Returns:
        str: SHA256 hex digest
    """
    return hashlib.sha256(guid.encode('utf-8')).hexdigest()


def get_date_folders(days_back):
    """
    Generate list of date folder names to scan.
    
    Args:
        days_back (int): Number of days to look back (0 = today only)
        
    Returns:
        list: Date strings in 'YYYY-MM-DD' format
    """
    dates = []
    for i in range(days_back + 1):
        date = datetime.now() - timedelta(days=i)
        dates.append(date.strftime('%Y-%m-%d'))
    return dates


def list_s3_files(s3_client, bucket, sync_id, date_folder, max_files=0):
    """
    List all .gz files in a specific S3 date folder.
    
    Args:
        s3_client: boto3 S3 client
        bucket (str): S3 bucket name
        sync_id (str): Platform sync ID (UUID)
        date_folder (str): Date folder name (YYYY-MM-DD)
        max_files (int): Maximum files to return (0 = all)
        
    Returns:
        list: S3 object keys for .gz files
    """
    prefix = f'{S3_BASE_PATH}/syncId={sync_id}/{date_folder}/'
    
    try:
        response = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
    except Exception as e:
        print(f"    ERROR: Failed to list objects in {prefix}: {e}")
        return []
    
    files = []
    if 'Contents' in response:
        for obj in response['Contents']:
            key = obj['Key']
            # Only include .gz files
            if key.endswith('.gz'):
                files.append(key)
    
    # Limit files if specified
    if max_files > 0:
        files = files[:max_files]
    
    return files


def download_and_filter_events(s3_client, bucket, file_key, target_user_id):
    """
    Download a .gz file from S3, decompress, and filter events by userId.
    
    Args:
        s3_client: boto3 S3 client
        bucket (str): S3 bucket name
        file_key (str): S3 object key
        target_user_id (str): Target userId (hashed) to filter
        
    Returns:
        list: Filtered event objects matching target userId
    """
    filtered_events = []
    
    try:
        # Download file from S3
        response = s3_client.get_object(Bucket=bucket, Key=file_key)
        compressed_data = response['Body'].read()
        
        # Decompress gzip
        decompressed = gzip.decompress(compressed_data).decode('utf-8')
        
        # Process line by line (JSONL format - one JSON per line)
        for line_num, line in enumerate(decompressed.strip().split('\n'), 1):
            if not line.strip():
                continue
            
            try:
                event = json.loads(line)
                
                # Filter by userId
                event_user_id = event.get('userId')
                if event_user_id == target_user_id:
                    filtered_events.append(event)
                    
            except json.JSONDecodeError as e:
                print(f"      WARNING: Line {line_num} - Invalid JSON: {e}")
                continue
                
    except Exception as e:
        print(f"    ERROR: Failed to process {file_key}: {e}")
    
    return filtered_events


# =============================================================================
# MAIN FUNCTION
# =============================================================================

def main():
    import argparse
    
    parser = argparse.ArgumentParser(
        description='Fetch and filter HighTouch events from S3 by userId'
    )
    parser.add_argument(
        '--account-guid',
        required=True,
        help='Account GUID (will be SHA256 hashed to userId)'
    )
    parser.add_argument(
        '--platform',
        choices=['both', 'ios', 'android'],
        default='both',
        help='Which platform events to fetch'
    )
    parser.add_argument(
        '--days-back',
        type=int,
        default=0,
        help='Number of days to look back (0=today, 1=today+yesterday)'
    )
    parser.add_argument(
        '--max-files-per-day',
        type=int,
        default=0,
        help='Maximum .gz files to process per day (0=all files)'
    )
    parser.add_argument(
        '--output',
        default='filtered-events.json',
        help='Output JSON file path'
    )
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Enable verbose logging'
    )
    
    args = parser.parse_args()
    
    # =============================================================================
    # SETUP
    # =============================================================================
    
    print("=" * 70)
    print("S3 EVENT FETCHER - HighTouch Analytics Validation")
    print("=" * 70)
    
    # Hash account GUID to get target userId
    target_user_id = hash_account_guid(args.account_guid)
    print(f"\n[CONFIG]")
    print(f"  Account GUID: {args.account_guid}")
    print(f"  Target userId (SHA256): {target_user_id}")
    print(f"  Platform: {args.platform}")
    print(f"  Days back: {args.days_back}")
    print(f"  Max files per day: {args.max_files_per_day if args.max_files_per_day > 0 else 'ALL'}")
    print(f"  Output file: {args.output}")
    
    # Initialize S3 client
    try:
        s3_client = boto3.client('s3', region_name=AWS_REGION)
        print(f"\n[S3] Connected to region: {AWS_REGION}")
    except Exception as e:
        print(f"\n[ERROR] Failed to initialize S3 client: {e}")
        sys.exit(1)
    
    # Determine platforms to scan
    platforms = ['ios', 'android'] if args.platform == 'both' else [args.platform]
    
    # Get date folders to scan
    date_folders = get_date_folders(args.days_back)
    print(f"\n[DATES] Scanning date folders: {', '.join(date_folders)}")
    
    # =============================================================================
    # SCAN S3 AND FILTER EVENTS
    # =============================================================================
    
    all_events = []
    total_files_scanned = 0
    total_files_with_matches = 0
    
    print("\n" + "=" * 70)
    print("SCANNING S3 BUCKETS")
    print("=" * 70)
    
    for platform in platforms:
        sync_id = SYNC_IDS[platform]
        print(f"\n[{platform.upper()}] Sync ID: {sync_id}")
        
        platform_events = []
        
        for date in date_folders:
            print(f"\n  [{date}]")
            
            # List all .gz files in this date folder
            files = list_s3_files(
                s3_client,
                S3_BUCKET,
                sync_id,
                date,
                args.max_files_per_day
            )
            
            if not files:
                print(f"    No .gz files found")
                continue
            
            print(f"    Found {len(files)} .gz files")
            
            # Process each file
            date_events = []
            files_with_matches = 0
            
            for idx, file_key in enumerate(files, 1):
                if args.verbose:
                    print(f"    Processing file {idx}/{len(files)}: {Path(file_key).name}")
                
                events = download_and_filter_events(
                    s3_client,
                    S3_BUCKET,
                    file_key,
                    target_user_id
                )
                
                if events:
                    date_events.extend(events)
                    files_with_matches += 1
                    if args.verbose:
                        print(f"      → Found {len(events)} matching events")
                
                total_files_scanned += 1
            
            # Summary for this date
            if date_events:
                platform_events.extend(date_events)
                total_files_with_matches += files_with_matches
                print(f"    ✓ Found {len(date_events)} events in {files_with_matches} files")
            else:
                print(f"    ✗ No matching events found")
        
        # Summary for this platform
        if platform_events:
            all_events.extend(platform_events)
            print(f"\n  [{platform.upper()} TOTAL] {len(platform_events)} events")
    
    # =============================================================================
    # SAVE RESULTS
    # =============================================================================
    
    print("\n" + "=" * 70)
    print("SAVING RESULTS")
    print("=" * 70)
    
    # Structure output similar to HighTouch API response
    output_data = {
        "data": {
            "getLiveSourceEvents": {
                "events": [
                    {
                        "id": event.get('messageId', 'unknown'),
                        "payload": event
                    }
                    for event in all_events
                ]
            }
        },
        "metadata": {
            "source": "s3",
            "account_guid": args.account_guid,
            "user_id": target_user_id,
            "platform": args.platform,
            "days_back": args.days_back,
            "date_range": date_folders,
            "total_files_scanned": total_files_scanned,
            "total_files_with_matches": total_files_with_matches,
            "total_events_found": len(all_events),
            "timestamp": datetime.now().isoformat()
        }
    }
    
    # Save to file
    try:
        with open(args.output, 'w') as f:
            json.dump(output_data, f, indent=2)
        print(f"\n✓ Output saved to: {args.output}")
    except Exception as e:
        print(f"\n✗ ERROR: Failed to save output file: {e}")
        sys.exit(1)
    
    # =============================================================================
    # SUMMARY
    # =============================================================================
    
    print("\n" + "=" * 70)
    print("SUMMARY")
    print("=" * 70)
    print(f"  Total files scanned: {total_files_scanned}")
    print(f"  Files with matches: {total_files_with_matches}")
    print(f"  Total events found: {len(all_events)}")
    print(f"  Output file: {args.output}")
    print("=" * 70)
    
    # Exit with appropriate code
    if len(all_events) == 0:
        print("\n⚠ WARNING: No events found for the specified userId")
        sys.exit(0)  # Not an error, just no data
    else:
        print(f"\n✓ SUCCESS: Found {len(all_events)} events")
        sys.exit(0)


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""
Test script for RSS collector.

Usage:
    python test_rss.py [feed_url] [limit]
    
Examples:
    python test_rss.py
    python test_rss.py https://hnrss.org/frontpage 5
    python test_rss.py https://news.ycombinator.com/rss 10
"""

import sys
from collectors.rss import RSSCollector

def main():
    # Parse command line arguments
    if len(sys.argv) > 1:
        feed_url = sys.argv[1]
        limit = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    else:
        # Default: Hacker News RSS feed
        feed_url = "https://hnrss.org/frontpage"
        limit = 5
    
    print(f"Testing RSS Collector with feed: {feed_url}", file=sys.stderr)
    print(f"Limit: {limit} items\n", file=sys.stderr)
    
    # Create and run collector
    collector = RSSCollector(
        feed_url=feed_url,
        limit=limit,
        metadata={"source": "rss", "feed": feed_url}
    )
    
    result = collector.run()
    
    # Print summary to stderr (stdout has JSON)
    print(f"\n{'='*60}", file=sys.stderr)
    print(f"Status: {result.status}", file=sys.stderr)
    if result.status == "success":
        print(f"Items collected: {result.count}", file=sys.stderr)
    else:
        print(f"Error: {result.error}", file=sys.stderr)
    print('='*60, file=sys.stderr)

if __name__ == "__main__":
    main()

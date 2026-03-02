"""
Test script for GitHub collector error handling and edge cases.
"""

import logging
from unittest.mock import Mock, patch

import requests

from collectors import GitHubTrendingCollector
from collectors.utils import NetworkError, ParsingError, RateLimitError

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)


def test_successful_collection():
    """Test normal successful collection."""
    print("\n=== Test 1: Successful Collection ===")
    collector = GitHubTrendingCollector()
    result = collector.collect(limit=3)
    
    assert result.success, f"Collection failed: {result.error}"
    assert len(result.data) > 0, "No data collected"
    assert result.metadata['actual_count'] == len(result.data)
    
    # Verify data structure
    for item in result.data:
        assert 'rank' in item
        assert 'full_name' in item
        assert 'url' in item
        assert 'fetched_date' in item
    
    print(f"✓ Collected {len(result.data)} repos successfully")
    print(f"✓ Sample repo: {result.data[0]['full_name']}")


def test_timeout_handling():
    """Test timeout error handling."""
    print("\n=== Test 2: Timeout Handling ===")
    
    collector = GitHubTrendingCollector(timeout=0.001)  # Very short timeout
    
    with patch.object(collector.session, 'get') as mock_get:
        mock_get.side_effect = requests.Timeout("Connection timed out")
        result = collector.collect()
    
    assert not result.success, "Should have failed due to timeout"
    assert "timeout" in result.error.lower() or "network" in result.error.lower()
    assert len(result.data) == 0
    
    print(f"✓ Timeout handled correctly: {result.error}")


def test_rate_limit_handling():
    """Test rate limit error handling."""
    print("\n=== Test 3: Rate Limit Handling ===")
    
    collector = GitHubTrendingCollector()
    
    # Mock a rate limit response
    mock_response = Mock()
    mock_response.status_code = 429
    mock_response.headers = {'Retry-After': '60'}
    
    with patch.object(collector.session, 'get', return_value=mock_response):
        result = collector.collect()
    
    assert not result.success, "Should have failed due to rate limit"
    assert "rate limit" in result.error.lower()
    
    print(f"✓ Rate limit handled correctly: {result.error}")


def test_network_error_handling():
    """Test network error handling."""
    print("\n=== Test 4: Network Error Handling ===")
    
    collector = GitHubTrendingCollector()
    
    with patch.object(collector.session, 'get') as mock_get:
        mock_get.side_effect = requests.ConnectionError("Connection refused")
        result = collector.collect()
    
    assert not result.success, "Should have failed due to connection error"
    assert "network" in result.error.lower() or "connection" in result.error.lower()
    
    print(f"✓ Network error handled correctly: {result.error}")


def test_parsing_error_handling():
    """Test parsing error handling."""
    print("\n=== Test 5: Parsing Error Handling ===")
    
    collector = GitHubTrendingCollector()
    
    # Mock a response with invalid HTML
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.text = "<html><body>Invalid structure</body></html>"
    mock_response.headers = {}
    
    with patch.object(collector.session, 'get', return_value=mock_response):
        result = collector.collect()
    
    # Should succeed but return empty list (no articles found)
    assert result.success, "Should succeed with empty result"
    assert len(result.data) == 0, "Should return empty data"
    
    print(f"✓ Parsing edge case handled: {len(result.data)} repos found")


def test_http_404_handling():
    """Test 404 error handling."""
    print("\n=== Test 6: HTTP 404 Handling ===")
    
    collector = GitHubTrendingCollector()
    
    mock_response = Mock()
    mock_response.status_code = 404
    mock_response.headers = {}  # Add empty headers dict
    mock_response.raise_for_status.side_effect = requests.HTTPError("404 Not Found")
    
    with patch.object(collector.session, 'get', return_value=mock_response):
        result = collector.collect()
    
    assert not result.success, "Should have failed due to 404"
    assert "404" in result.error or "not found" in result.error.lower()
    
    print(f"✓ 404 error handled correctly: {result.error}")


def test_partial_parsing():
    """Test that partial parsing failures don't break entire collection."""
    print("\n=== Test 7: Partial Parsing Resilience ===")
    
    # This test uses real collection but verifies resilience
    collector = GitHubTrendingCollector()
    result = collector.collect(limit=10)
    
    # Should succeed even if some repos fail to parse
    assert result.success, f"Collection should succeed even with partial failures: {result.error}"
    
    print(f"✓ Collected {len(result.data)} repos with resilient parsing")


def test_different_time_ranges():
    """Test different time range parameters."""
    print("\n=== Test 8: Different Time Ranges ===")
    
    collector = GitHubTrendingCollector()
    
    for since in ['daily', 'weekly', 'monthly']:
        result = collector.collect(since=since, limit=2)
        assert result.success, f"Failed for time range '{since}': {result.error}"
        assert result.metadata['since'] == since
        print(f"✓ {since.capitalize()}: {len(result.data)} repos")


def test_language_filtering():
    """Test language filtering."""
    print("\n=== Test 9: Language Filtering ===")
    
    collector = GitHubTrendingCollector()
    
    # Test with specific language
    result = collector.collect(language='python', limit=3)
    assert result.success, f"Failed for Python: {result.error}"
    assert result.metadata['language'] == 'python'
    
    # Most repos should be Python (though not guaranteed)
    print(f"✓ Python filter: {len(result.data)} repos collected")
    for item in result.data[:3]:
        print(f"  - {item['full_name']}: {item.get('language', 'N/A')}")


def main():
    """Run all tests."""
    print("=" * 60)
    print("GitHub Collector Comprehensive Test Suite")
    print("=" * 60)
    
    tests = [
        test_successful_collection,
        test_timeout_handling,
        test_rate_limit_handling,
        test_network_error_handling,
        test_parsing_error_handling,
        test_http_404_handling,
        test_partial_parsing,
        test_different_time_ranges,
        test_language_filtering,
    ]
    
    passed = 0
    failed = 0
    
    for test in tests:
        try:
            test()
            passed += 1
        except AssertionError as e:
            print(f"✗ FAILED: {e}")
            failed += 1
        except Exception as e:
            print(f"✗ ERROR: {e}")
            failed += 1
    
    print("\n" + "=" * 60)
    print(f"Results: {passed} passed, {failed} failed")
    print("=" * 60)
    
    return failed == 0


if __name__ == "__main__":
    success = main()
    exit(0 if success else 1)

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test script to verify that all search results output is in English only.
This script tests the API endpoints and checks for Chinese characters in responses.
"""

import requests
import json
import sys
import time
from typing import Dict, Any, List

BASE_URL = "http://localhost:5000"

def contains_chinese(text: str) -> bool:
    """Check if text contains Chinese characters"""
    if not text or not isinstance(text, str):
        return False
    return any('\u4e00' <= ch <= '\u9fff' for ch in text)

def check_text_fields(obj: Dict[str, Any], path: str = "", issues: List[str] = None) -> List[str]:
    """Recursively check all text fields in an object for Chinese characters"""
    if issues is None:
        issues = []
    
    if isinstance(obj, dict):
        for key, value in obj.items():
            current_path = f"{path}.{key}" if path else key
            if isinstance(value, str):
                if contains_chinese(value):
                    issues.append(f"Chinese found in {current_path}: {value[:100]}...")
            elif isinstance(value, list):
                for i, item in enumerate(value):
                    check_text_fields(item, f"{current_path}[{i}]", issues)
            elif isinstance(value, dict):
                check_text_fields(value, current_path, issues)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            check_text_fields(item, f"{path}[{i}]", issues)
    elif isinstance(obj, str):
        if contains_chinese(obj):
            issues.append(f"Chinese found in {path}: {obj[:100]}...")
    
    return issues

def test_login(username: str = "admin", password: str = "admin123") -> Dict[str, Any]:
    """Login and return session info"""
    try:
        response = requests.post(
            f"{BASE_URL}/api/user/login",
            json={"username": username, "password": password}
        )
        if response.status_code == 200:
            return {"success": True, "cookies": response.cookies}
        return {"success": False, "error": response.text}
    except Exception as e:
        return {"success": False, "error": str(e)}

def test_search(keywords: str, search_type: str = "datasets", cookies: Any = None) -> Dict[str, Any]:
    """Start a search task and wait for completion"""
    try:
        # Start search
        response = requests.post(
            f"{BASE_URL}/api/start",
            json={
                "keywords": keywords,
                "max_papers": 3,
                "search_type": search_type,
                "time_range": "auto",
                "sort_by": "smart"
            },
            cookies=cookies
        )
        
        if response.status_code != 200:
            return {"success": False, "error": f"Start failed: {response.text}"}
        
        # Wait for task to complete
        max_wait = 300  # 5 minutes
        start_time = time.time()
        
        while time.time() - start_time < max_wait:
            status_response = requests.get(f"{BASE_URL}/api/status", cookies=cookies)
            if status_response.status_code == 200:
                status = status_response.json()
                if not status.get('running', False):
                    # Task completed
                    return {
                        "success": True,
                        "status": status,
                        "papers": status.get('papers', [])
                    }
            time.sleep(2)
        
        return {"success": False, "error": "Task timeout"}
        
    except Exception as e:
        return {"success": False, "error": str(e)}

def test_english_output():
    """Test that all search results are in English"""
    print("=" * 70)
    print("Testing English Output for Search Results")
    print("=" * 70)
    
    # Login
    print("\n1. Logging in...")
    login_result = test_login()
    if not login_result["success"]:
        print(f"❌ Login failed: {login_result.get('error')}")
        return False
    
    cookies = login_result["cookies"]
    print("✅ Login successful")
    
    # Test dataset search
    print("\n2. Testing dataset search...")
    search_result = test_search("LLM prompt training", "datasets", cookies)
    
    if not search_result["success"]:
        print(f"❌ Search failed: {search_result.get('error')}")
        return False
    
    papers = search_result.get("papers", [])
    if not papers:
        print("⚠️  No results returned")
        return True
    
    print(f"✅ Search completed, found {len(papers)} results")
    
    # Check for Chinese in results
    print("\n3. Checking for Chinese characters in results...")
    all_issues = []
    
    for i, paper in enumerate(papers):
        print(f"\n   Checking result {i+1}: {paper.get('title', 'Unknown')[:50]}...")
        issues = check_text_fields(paper, f"result[{i}]")
        if issues:
            all_issues.extend(issues)
            for issue in issues:
                print(f"   ❌ {issue}")
        else:
            print(f"   ✅ No Chinese found")
    
    # Summary
    print("\n" + "=" * 70)
    if all_issues:
        print(f"❌ FAILED: Found {len(all_issues)} Chinese text issues:")
        for issue in all_issues[:10]:  # Show first 10
            print(f"   - {issue}")
        if len(all_issues) > 10:
            print(f"   ... and {len(all_issues) - 10} more issues")
        return False
    else:
        print("✅ PASSED: All search results are in English!")
        return True

if __name__ == "__main__":
    try:
        success = test_english_output()
        sys.exit(0 if success else 1)
    except requests.exceptions.ConnectionError:
        print("❌ Error: Cannot connect to server. Please make sure the Flask app is running.")
        print("   Run: python run_web.py")
        sys.exit(1)
    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


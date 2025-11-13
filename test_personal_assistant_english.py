#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test script to verify that the personal assistant responds in English.
"""

import requests
import json
import sys
from typing import Dict, Any

BASE_URL = "http://localhost:5000"

def test_login(username: str, password: str) -> Dict[str, Any]:
    """Login and return session info."""
    response = requests.post(
        f"{BASE_URL}/api/login",
        json={"username": username, "password": password}
    )
    if response.status_code == 200:
        return {"success": True, "cookies": response.cookies}
    return {"success": False, "error": response.text}

def test_personal_chat(message: str, cookies: Any) -> Dict[str, Any]:
    """Send a message to personal assistant and get response."""
    response = requests.post(
        f"{BASE_URL}/api/personal_chat",
        json={"message": message},
        cookies=cookies
    )
    if response.status_code == 200:
        return {"success": True, "data": response.json()}
    return {"success": False, "error": response.text, "status": response.status_code}

def is_english(text: str) -> bool:
    """Check if text is primarily in English."""
    if not text:
        return False
    
    # Count English vs Chinese characters
    english_chars = sum(1 for c in text if ord(c) < 128 and c.isalpha())
    chinese_chars = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    total_alpha = english_chars + chinese_chars
    
    if total_alpha == 0:
        return True  # No alphabetic characters, consider as neutral
    
    english_ratio = english_chars / total_alpha
    return english_ratio > 0.7  # At least 70% English

def reset_user_memory(cookies: Any):
    """Reset user memory to clear any Chinese responses."""
    response = requests.post(
        f"{BASE_URL}/api/user/memory/refresh",
        cookies=cookies
    )
    return response.status_code == 200

def test_english_responses():
    """Test that personal assistant responds in English."""
    print("=" * 60)
    print("Testing Personal Assistant English Responses")
    print("=" * 60)
    
    # Test credentials
    username = "admin"
    password = "admin123"
    
    # Login
    print("\n1. Logging in...")
    login_result = test_login(username, password)
    if not login_result["success"]:
        print(f"❌ Login failed: {login_result.get('error')}")
        return False
    
    cookies = login_result["cookies"]
    print("✅ Login successful")
    
    # Reset memory to start fresh
    print("\n2. Resetting user memory to clear old Chinese responses...")
    if reset_user_memory(cookies):
        print("✅ Memory reset successful")
    else:
        print("⚠️  Memory reset failed (may not be critical)")
    
    # Test messages
    test_messages = [
        ("hello", "English greeting"),
        ("你好", "Chinese greeting - should get English response"),
        ("how are you?", "English question"),
        ("what can you help me with?", "English question about capabilities"),
        ("请用英文回答", "Chinese request - should get English response"),
        ("tell me about LLM", "English technical question"),
    ]
    
    all_passed = True
    
    print("\n3. Testing responses...")
    for i, (message, description) in enumerate(test_messages, 1):
        print(f"\n{i}. Testing: '{message}' ({description})")
        result = test_personal_chat(message, cookies)
        
        if not result["success"]:
            print(f"   ❌ Request failed: {result.get('error')}")
            all_passed = False
            continue
        
        reply = result["data"].get("reply", "")
        if len(reply) > 200:
            print(f"   Reply: {reply[:200]}...")
        else:
            print(f"   Reply: {reply}")
        
        if is_english(reply):
            print("   ✅ Response is in English")
        else:
            print("   ❌ Response contains too much Chinese")
            print(f"   Full reply: {reply}")
            all_passed = False
    
    print("\n" + "=" * 60)
    if all_passed:
        print("✅ All tests passed! Personal assistant responds in English.")
    else:
        print("❌ Some tests failed. Personal assistant may still use Chinese.")
    print("=" * 60)
    
    return all_passed

if __name__ == "__main__":
    try:
        success = test_english_responses()
        sys.exit(0 if success else 1)
    except requests.exceptions.ConnectionError:
        print("❌ Error: Cannot connect to server. Please make sure the Flask app is running.")
        print("   Run: python run_web.py")
        sys.exit(1)
    except Exception as e:
        print(f"❌ Error: {e}")
        sys.exit(1)


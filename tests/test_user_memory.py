#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
针对 per-user 记忆模块的集成测试：
- 指令解析与记忆存储
- 回复前缀注入与问答历史记录
- 推荐询问生成
"""

from __future__ import annotations

import shutil
import sys
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import (  # noqa: E402
    app,
    USERS_FILE,
    USER_MEMORY_FILE,
    load_users,
    save_users,
    hash_password,
    get_user_memory,
)


@pytest.fixture(autouse=True)
def isolate_user_files():
    """备份用户与记忆文件，测试后恢复，避免污染真实数据。"""
    users_backup = USERS_FILE.read_text(encoding='utf-8') if USERS_FILE.exists() else None
    memory_backup = USER_MEMORY_FILE.read_text(encoding='utf-8') if USER_MEMORY_FILE.exists() else None

    if USERS_FILE.exists():
        USERS_FILE.unlink()
    if USER_MEMORY_FILE.exists():
        USER_MEMORY_FILE.unlink()

    yield

    USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    USER_MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)

    if users_backup is None:
        try:
            USERS_FILE.unlink()
        except FileNotFoundError:
            pass
    else:
        USERS_FILE.write_text(users_backup, encoding='utf-8')

    if memory_backup is None:
        try:
            USER_MEMORY_FILE.unlink()
        except FileNotFoundError:
            pass
    else:
        USER_MEMORY_FILE.write_text(memory_backup, encoding='utf-8')


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as test_client:
        yield test_client


def _create_user(username: str, password: str) -> None:
    users = load_users()
    users[username] = {
        'username': username,
        'password': hash_password(password),
        'email': '',
        'created_at': datetime.now().isoformat()
    }
    save_users(users)


def _login(client, username: str, password: str):
    response = client.post('/api/user/login', json={
        'username': username,
        'password': password
    })
    assert response.status_code == 200, response.get_data(as_text=True)


def _stub_openai(monkeypatch, reply_text: str = "测试回复"):
    """为个人助手对话打桩，避免真实调用外部接口。"""

    class DummyOpenAI:
        def __init__(self, *args, **kwargs):
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **kwargs: SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content=reply_text))]
                    )
                )
            )

    monkeypatch.setitem(sys.modules, 'openai', SimpleNamespace(OpenAI=DummyOpenAI))


def _ensure_user_dir(username: str) -> Path:
    user_dir = PROJECT_ROOT / 'papers_output' / username
    user_dir.mkdir(parents=True, exist_ok=True)
    return user_dir


def test_personal_chat_memory_instruction_sets_prefix(client):
    username = f"user_{uuid.uuid4().hex[:6]}"
    password = 'pass1234'

    _create_user(username, password)
    _login(client, username, password)

    response = client.post('/api/personal_chat', json={'message': '以后回答每次输出你好小明'})
    assert response.status_code == 200
    data = response.get_json()
    assert data['memory_updated'] is True
    assert data['reply'].startswith('你好小明')

    memory = get_user_memory(username)
    assert memory['response_prefix'] == '你好小明'
    assert memory['custom_instructions']


def test_personal_chat_applies_prefix_and_records_history(client, monkeypatch):
    username = f"user_{uuid.uuid4().hex[:6]}"
    password = 'pass1234'

    _create_user(username, password)
    _login(client, username, password)

    # 先设置记忆指令
    client.post('/api/personal_chat', json={'message': '以后回答每次输出你好小明'})

    _stub_openai(monkeypatch, reply_text="这是模型回复")

    response = client.post('/api/personal_chat', json={'message': '测试问题'})
    assert response.status_code == 200
    data = response.get_json()
    assert data['reply'].startswith('你好小明')
    assert "这是模型回复" in data['reply']

    memory = get_user_memory(username)
    history = memory['qa_history']
    assert len(history) == 1
    assert history[0]['question'] == '测试问题'
    assert history[0]['answer'].startswith('你好小明')


def test_recommendations_reflect_history(client, monkeypatch):
    username = f"user_{uuid.uuid4().hex[:6]}"
    password = 'pass1234'

    _create_user(username, password)
    _login(client, username, password)
    client.post('/api/personal_chat', json={'message': '以后回答每次输出你好小明'})

    _stub_openai(monkeypatch, reply_text="推荐测试回复")
    client.post('/api/personal_chat', json={'message': '我们最近研究什么方向？'})

    resp = client.get('/api/recommendations')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['source'] == 'qa_history'
    assert data['recommendations']
    assert any('我们最近研究什么方向' in item for item in data['recommendations'])


def test_refresh_memory_endpoint(client):
    username = f"user_{uuid.uuid4().hex[:6]}"
    password = 'pass1234'

    _create_user(username, password)
    _login(client, username, password)

    client.post('/api/personal_chat', json={'message': '以后回答每次输出你好小明'})
    client.post('/api/personal_chat', json={'message': '测试刷新历史'})

    response = client.post('/api/user/memory/refresh')
    assert response.status_code == 200
    data = response.get_json()
    assert data['memory']['response_prefix'] == ''
    assert data['memory']['qa_history'] == []
    assert data['memory']['response_preferences']['include_word_count_on_any_reply'] is False
    assert data['memory']['response_preferences']['include_word_count_on_summary'] is False


def test_summary_wordcount_preference(client, monkeypatch):
    username = f"user_{uuid.uuid4().hex[:6]}"
    password = 'pass1234'
    user_dir = _ensure_user_dir(username)

    try:
        _create_user(username, password)
        _login(client, username, password)

        report_path = user_dir / 'report.md'
        report_path.write_text('测试报告内容，用于统计字数。' * 5, encoding='utf-8')

        client.post('/api/personal_chat', json={'message': '以后每次让你概括报告时，告诉我选择的文件有多少字数'})

        _stub_openai(monkeypatch, reply_text="概括结果")
        response = client.post('/api/personal_chat', json={
            'message': '请帮我概括报告',
            'files': ['report.md']
        })
        assert response.status_code == 200
        data = response.get_json()
        assert '文件字数统计' in data['reply']
        assert 'report.md' in data['reply']
        assert '概括结果' in data['reply']
    finally:
        shutil.rmtree(user_dir, ignore_errors=True)


def test_any_reply_wordcount_preference(client, monkeypatch):
    username = f"user_{uuid.uuid4().hex[:6]}"
    password = 'pass1234'
    user_dir = _ensure_user_dir(username)

    try:
        _create_user(username, password)
        _login(client, username, password)

        report_path = user_dir / 'analysis.md'
        report_path.write_text('示例内容包含多段文字。' * 4, encoding='utf-8')

        client.post('/api/personal_chat', json={'message': '以后每次让你用所选择的文件回答时，告诉我选择的文件有多少字数'})

        _stub_openai(monkeypatch, reply_text="分析结果")
        response = client.post('/api/personal_chat', json={
            'message': '请基于这些文件做分析',
            'files': ['analysis.md']
        })
        assert response.status_code == 200
        data = response.get_json()
        assert '文件字数统计' in data['reply']
        assert 'analysis.md' in data['reply']
        assert '分析结果' in data['reply']
    finally:
        shutil.rmtree(user_dir, ignore_errors=True)


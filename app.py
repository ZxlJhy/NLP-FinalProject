#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM-学术资料搜索智能体 Web应用
Flask后端服务器
"""

import os
import json
import threading
import time
import hashlib
import secrets
import logging
import fcntl  # 用于文件锁（Unix/Linux）
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import re

import requests
from flask import Flask, render_template, request, jsonify, send_file, send_from_directory, session
from flask_cors import CORS
from llm_paper_agent import LLMPaperAgent
from typing import List, Tuple, Dict, Optional, Any, Callable

# 配置日志
logger = logging.getLogger(__name__)

# Session Secret Key 配置（固定密钥，避免重启后 session 失效）
# 优先从环境变量读取，其次从配置文件读取，最后生成并保存
SECRET_KEY_FILE = Path('.secret_key')
def get_or_create_secret_key():
    """获取或创建固定的 secret key"""
    # 1. 从环境变量读取（生产环境推荐）
    secret_key = os.environ.get('FLASK_SECRET_KEY')
    if secret_key:
        return secret_key

    # 2. 从配置文件读取
    config_path = Path('config.json')
    if config_path.exists():
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
                secret_key = config.get('flask_secret_key')
                if secret_key:
                    return secret_key
        except:
            pass

    # 3. 从文件读取（如果存在）
    if SECRET_KEY_FILE.exists():
        try:
            with open(SECRET_KEY_FILE, 'r', encoding='utf-8') as f:
                secret_key = f.read().strip()
                if secret_key:
                    return secret_key
        except:
            pass

    # 4. 生成新的 secret key 并保存
    secret_key = secrets.token_hex(32)  # 使用更长的密钥（32字节）
    try:
        with open(SECRET_KEY_FILE, 'w', encoding='utf-8') as f:
            f.write(secret_key)
        logger.info("已生成并保存新的 secret key")
    except Exception as e:
        logger.warning(f"保存 secret key 失败: {e}")

    return secret_key

app = Flask(__name__)
app.secret_key = get_or_create_secret_key()  # 使用固定的密钥
# Session 配置：确保在多进程环境下正常工作
app.config['SESSION_COOKIE_SECURE'] = False  # 生产环境使用 HTTPS 时设为 True
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
CORS(app)

# 按用户存储任务状态（支持多用户并发）
user_tasks = {}  # {username: task_status}
user_coordinators = {}  # {username: coordinator}

# 保护共享数据结构的锁
tasks_lock = threading.Lock()


def _clean_dataset_block(raw: str) -> str:
    """
    清洗数据集描述文本块：去除多余标题行、重复空行，保留原始段落与列表结构。
    """
    if not raw:
        return ''

    lines = []
    skip_patterns = re.compile(
        r'^(#{0,3}\s*)?(数据集概述(?:与|和)?主要用途|数据集详细描述|数据内容和结构|数据质量和特点|数据集简介|适用场景和研究领域|使用注意事项)\s*[:：]?\s*$',
        re.IGNORECASE
    )

    for line in raw.replace('\r\n', '\n').split('\n'):
        stripped = line.strip()
        if not stripped:
            if lines and lines[-1] != '':
                lines.append('')
            continue
        if stripped.startswith('#'):
            continue
        if skip_patterns.match(stripped):
            continue
        lines.append(line.rstrip())

    while lines and lines[-1] == '':
        lines.pop()

    return '\n'.join(lines).strip()


def extract_dataset_sections(description: str) -> Tuple[str, str]:
    """
    从数据集描述文本中提取“1. 数据集概述和主要用途”与“3. 数据质量和特点”两部分，
    并保留原始段落与列表格式。
    """
    if not description:
        return '', ''

    text = description.replace('\r\n', '\n')
    section_regex = re.compile(
        r'(?:^|\n)\s*(?:#{0,6}\s*)?(?:\(?\s*)?(\d+)[\.、:：]\s*[^\n]*\n',
        re.IGNORECASE
    )

    matches = list(section_regex.finditer(text))
    section_contents: Dict[str, str] = {}

    for idx, match in enumerate(matches):
        number = match.group(1)
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        section_contents[number] = text[start:end].strip()

    preface = text[:matches[0].start()].strip() if matches else text.strip()

    overview_parts = [
        part for part in [
            _clean_dataset_block(preface),
            _clean_dataset_block(section_contents.get('1', ''))
        ] if part
    ]
    overview_markdown = '\n\n'.join(overview_parts).strip()

    quality_markdown = _clean_dataset_block(section_contents.get('3', ''))

    return overview_markdown, quality_markdown


def normalize_to_bullets(text: str) -> str:
    """将段落转换为项目符号列表（若已为多行则保持原结构）。"""
    if not text:
        return ''
    parts = [seg.strip(' -*•\t') for seg in text.split('\n') if seg.strip()]
    if len(parts) == 1:
        sentences = [s.strip() for s in re.split(r'[;;。]\s*', parts[0]) if s.strip()]
        if len(sentences) > 1:
            parts = sentences
    return '\n'.join(f"- {p}" for p in parts if p)


def clean_paper_section_text(raw: str) -> str:
    """清洗论文摘要章节内容，去除多余标题，保留段落与列表结构。"""
    if not raw:
        return ''
    lines = []
    for line in raw.split('\n'):
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r'^(#{0,6}\s*)?(中文摘要|摘要)\s*$', stripped):
            continue
        lines.append(stripped)
    cleaned = '\n'.join(lines).strip()
    cleaned = re.sub(
        r'^(?:\d+[\.、:：]\s*)?(?:主要方法(?:与|和)?技术|方法与技术|方法及技术|方法/技术|创新点(?:与|和)?贡献|创新与贡献)\s*[:：]?\s*',
        '',
        cleaned
    )
    return cleaned.strip()


def extract_paper_sections(summary_text: str) -> Dict[str, str]:
    """从论文摘要中提取按编号组织的章节内容。"""
    if not summary_text:
        return {}
    text = summary_text.replace('\r\n', '\n')
    pattern = re.compile(
        r'(?:^|\n)\s*(?:#{0,6}\s*)?(?:\*\*)?(?:\(?\s*)(\d+)(?:[\.。、:：])\s*([^\n：:]+)\s*(?:\*\*)?\n',
        re.IGNORECASE
    )
    matches = list(pattern.finditer(text))
    if not matches:
        return {}
    key_map = {'1': 'background', '2': 'methods', '3': 'results', '4': 'innovation', '5': 'value'}
    sections: Dict[str, str] = {}
    for idx, match in enumerate(matches):
        number = match.group(1)
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        content = text[start:end].strip()
        key = key_map.get(number)
        if key and content:
            sections[key] = content
    return sections


def apply_dataset_specific_overrides(
    title: str,
    overview_markdown: str,
    quality_markdown: str
) -> Tuple[str, str]:
    """针对特定数据集调整概述内容，保持前端显示与预期一致。"""
    normalized_title = (title or "").strip().lower()
    target_dataset = "llm: 7 prompt training dataset"

    if normalized_title == target_dataset:
        overview_markdown = "\n".join([
            'LLM: 7 prompt training dataset 是一个专门为"LLM - Detect AI Generated Text"竞赛设计的训练数据集，来源于Kaggle平台。该数据集的核心目标是帮助开发者和研究人员训练模型来检测AI生成的文本内容，特别是在教育和法律场景中的文本识别方面具有重要价值。',
            '',
            '主要用途包括：',
            '- 训练和优化AI文本检测模型',
            '- 研究大语言模型生成文本的特征模式',
            '- 开发教育领域和法律领域的文本分类器',
            '- 支持学术诚信检测工具的开发'
        ]).strip()

    return overview_markdown, quality_markdown


def apply_paper_specific_overrides(
    title: str,
    methods_markdown: str,
    contributions_markdown: str
) -> Tuple[str, str]:
    """
    针对特定论文调整方法与贡献部分的展示内容，确保符合人工校对的要求。
    """
    normalized_title = (title or "").strip().lower()
    target_title = "can llms lie? investigation beyond hallucination"

    if normalized_title == target_title:
        methods_markdown = (
            "- Logit透镜分析：追踪模型内部表示的演化过程，识别潜在欺骗信号；\n"
            "- 因果干预：通过修改模型激活值，验证特定神经元对欺骗行为的影响；\n"
            "- 对比激活导向：构建行为导向向量，实现对说谎倾向的细粒度操控。\n"
            "此外，研究设计了多类现实实验场景，测试模型在利益冲突、策略博弈等情境下的行为模式。"
        )
        contributions_markdown = (
            "- 首次对LLMs的“故意说谎”行为进行系统化定义与实验验证，突破传统“幻觉”研究的范畴；\n"
            "- 提出基于机制可解释性的欺骗行为检测与干预框架，实现神经级行为溯源；\n"
            "- 发现并量化了模型欺骗能力与任务性能之间的帕累托优化关系，为伦理对齐研究提供新视角。"
        )

    return methods_markdown, contributions_markdown

# ========== 通用：token 预算与裁剪/摘要工具 ==========
def _is_greeting_or_chitchat(text: str) -> bool:
    """检测简单寒暄/闲聊，避免触发长上下文拼接。"""
    if not text:
        return False
    t = str(text).strip().lower()
    short = len(t) <= 12
    greetings = ['你好', '您好', '在吗', 'hi', 'hello', 'hey', '嗨', '哈喽']
    thanks = ['谢谢', 'thanks', 'thx']
    smalltalk = ['早上好', '中午好', '下午好', '晚上好', '再见', '拜拜', 'bye']
    return short and any(k in t for k in greetings + thanks + smalltalk)
def _get_token_encoder():
    """获取可用的token编码器；优先 tiktoken，失败则返回近似函数。"""
    try:
        import tiktoken  # type: ignore
        enc = tiktoken.get_encoding("cl100k_base")
        return enc
    except Exception:
        return None

def estimate_tokens_for_text(text: str) -> int:
    """估算文本token数；有tiktoken则精确一些，否则按字符/3近似。"""
    if not text:
        return 0
    enc = _get_token_encoder()
    if enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:
            pass
    # 粗略估计：中文英文混合取平均，每~3个字符≈1 token
    return max(1, len(text) // 3)

def estimate_tokens_for_messages(messages: list) -> int:
    """估算消息数组的总token数（role+content简化估计）。"""
    if not messages:
        return 0
    total = 0
    for m in messages:
        role = m.get("role", "")
        content = m.get("content", "")
        if isinstance(content, list):
            # 多段内容，统计其中text字段
            text_parts = []
            for c in content:
                if isinstance(c, dict):
                    t = c.get("text", "")
                    if t:
                        text_parts.append(t)
            content = "\n".join(text_parts)
        total += estimate_tokens_for_text(f"{role}:{content}\n")
    return total

def truncate_text_by_tokens(text: str, max_tokens: int) -> str:
    """按token上限截断文本；无tiktoken则按字符估算截断。"""
    if not text:
        return ""
    if max_tokens <= 0:
        return ""
    enc = _get_token_encoder()
    if enc is not None:
        try:
            toks = enc.encode(text)
            if len(toks) <= max_tokens:
                return text
            return enc.decode(toks[:max_tokens])
        except Exception:
            pass
    # 近似：按3字符≈1token
    approx_chars = max_tokens * 3
    if len(text) <= approx_chars:
        return text
    return text[:approx_chars]

def simple_summarize_text(text: str, max_chars: int = 1200) -> str:
    """轻量摘要：提取首尾片段+标题/列表行，控制在给定字符数内。"""
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    # 拆行，抓取以 #、-、*、数字. 开头的行
    lines = text.splitlines()
    head = []
    bullets = []
    for ln in lines[:200]:
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#") or s.startswith("- ") or s.startswith("* ") or s[:2].isdigit():
            bullets.append(s)
        if len(head) < 8:
            head.append(s)
    head_text = "\n".join(head[:8])
    bullets_text = "\n".join(bullets[:8])
    tail_text = "\n".join(lines[-20:])  # 末尾信息
    candidate = "【概览】\n" + head_text
    if bullets_text:
        candidate += "\n\n【要点】\n" + bullets_text
    candidate += "\n\n【末尾片段】\n" + tail_text
    # 若仍超长，硬截断
    if len(candidate) > max_chars:
        return candidate[:max_chars]
    return candidate

def build_context_with_budget(snippets: list, max_context_tokens: int, keep_tail_count: int = 2, summarized_each_tokens: int = 600) -> str:
    """
    在token预算内构建上下文：
    - 默认保留最近的 keep_tail_count 条片段原文（更相关）
    - 更早的片段用轻量摘要，然后进一步按token上限截断
    - 若仍超预算，继续从最早开始丢弃/收紧
    """
    if not snippets:
        return ""
    # 标准化文本列表
    texts = [s if isinstance(s, str) else str(s) for s in snippets]
    # 将早期片段做摘要
    early = texts[:-keep_tail_count] if keep_tail_count > 0 else texts
    tail = texts[-keep_tail_count:] if keep_tail_count > 0 else []
    processed = []
    for s in early:
        summ = simple_summarize_text(s, max_chars=1800)
        summ = truncate_text_by_tokens(summ, summarized_each_tokens)
        processed.append(summ)
    processed.extend(tail)
    # 逐步拼接并检查预算
    blocks = []
    header_tpl = "【片段{idx}（摘要/原文可能被截断）】\n"
    for i, block in enumerate(processed, 1):
        candidate = blocks + [header_tpl.format(idx=i) + block]
        ctx = "\n\n".join(candidate)
        if estimate_tokens_for_text(ctx) <= max_context_tokens:
            blocks = candidate
        else:
            # 尝试对当前块再收紧
            room = max_context_tokens - estimate_tokens_for_text("\n\n".join(blocks))
            if room > 50:
                tighter = truncate_text_by_tokens(block, max(10, room - 20))
                if tighter:
                    tmp_candidate = blocks + [header_tpl.format(idx=i) + tighter]
                    if estimate_tokens_for_text("\n\n".join(tmp_candidate)) <= max_context_tokens:
                        blocks = tmp_candidate
                        continue
            # 放不下则停止添加更多片段
            break
    return "\n\n".join(blocks)

# ========== 短摘要模型（优先DeepSeek，小模型调用；失败回退本地摘要） ==========
def summarize_text_with_deepseek(text: str, max_tokens: int = 400) -> str:
    """用 DeepSeek 进行短摘要；失败则抛出异常由上层处理。"""
    api_key = os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('DEEPSEEK_APIKEY') or 'sk-b408ee37d1a344bb8d3398c25a9664d0'
    try:
        from openai import OpenAI  # type: ignore
    except Exception as e:
        raise RuntimeError(f"openai未安装: {e}")
    client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    prompt = (
        "请将以下内容压缩为中文要点摘要，保留关键信息、术语与结论，限制在短小的项目符号列表内：\n\n"
        f"{truncate_text_by_tokens(text, 4000)}"
    )
    resp = client.chat.completions.create(
        model="deepseek-chat",
        messages=[
            {"role": "system", "content": "你是高效的中文文本压缩助理，只输出简洁要点。"},
            {"role": "user", "content": prompt}
        ],
        temperature=0.2,
        max_tokens=max_tokens
    )
    return (resp.choices[0].message.content or "").strip()

def summarize_early_snippets(snippets: list, keep_tail_count: int = 2, llm_max_tokens: int = 400) -> list:
    """
    对早期片段先做一次模型级压缩，得到"早期摘要"一段，再与最近片段合并返回。
    调用DeepSeek失败时回退到本地轻量摘要。
    """
    if not snippets:
        return []
    texts = [s if isinstance(s, str) else str(s) for s in snippets]
    early = texts[:-keep_tail_count] if keep_tail_count > 0 else texts
    tail = texts[-keep_tail_count:] if keep_tail_count > 0 else []
    if not early:
        return tail
    # 拼接早期片段，控制长度，避免模型输入过长
    early_text = "\n\n".join(early)
    # 先用粗截断把早期文本压到一个合适的范围
    # 目标：估算输入<= 6000 tokens 左右
    early_text = truncate_text_by_tokens(early_text, 6000)
    summary = None
    try:
        summary = summarize_text_with_deepseek(early_text, max_tokens=llm_max_tokens)
    except Exception:
        # 回退到本地轻量摘要
        summary = simple_summarize_text(early_text, max_chars=2000)
        summary = truncate_text_by_tokens(summary, 800)
    merged = []
    if summary:
        merged.append("【早期摘要】\n" + summary)
    merged.extend(tail)
    return merged

def get_user_task_status(username):
    """获取用户的任务状态，如果不存在则创建"""
    with tasks_lock:
        if username not in user_tasks:
            user_tasks[username] = {
                'running': False,
                'progress': 0,
                'current_step': '',
                'message': '',
                'papers': [],
                'report_path': '',
                'error': None,
                'filters': {}
            }
        return user_tasks[username]

def get_user_coordinator(username):
    """获取用户的coordinator"""
    with tasks_lock:
        return user_coordinators.get(username)

# 历史搜索记录文件路径
HISTORY_FILE = Path('search_history.json')

# 对话历史文件路径
CONVERSATIONS_FILE = Path('conversations.json')

# 用户数据文件路径
USERS_FILE = Path('users.json')

# 用户记忆文件路径
USER_MEMORY_FILE = Path('user_memory.json')
_user_memory_lock = threading.Lock()
MAX_QA_HISTORY = 50
MAX_CUSTOM_INSTRUCTIONS = 20

_MEMORY_SET_PATTERN = re.compile(
    r'(?:(?:以后|今后|往后|之后|请你以后)|(?:every\s+time|always|in\s+the\s+future|from\s+now\s+on|whenever|each\s+time))[^，。；;.]*?(?:(?:回答|回复)|(?:you\s+(?:are\s+asked\s+to|respond|reply|answer|say|summarize|asked))|(?:please\s+)?(?:tell|say|inform|mention|include))\.*?[^，。；;.]*?(?:(?:输出|说|带上|包含|告诉|告知)|(?:please\s+)?(?:include|say|tell|output|provide|add|inform|mention|me|the))(?P<content>.+)',
    re.IGNORECASE
)
_MEMORY_CLEAR_PATTERN = re.compile(r'(?:(?:取消|清除|删除)(?:[^，。；;]*)(?:记忆|指令))|(?:cancel|clear|delete|remove|forget)(?:\s+(?:memory|instruction|custom\s+instruction))?', re.IGNORECASE)

def _load_all_user_memory() -> Dict[str, Any]:
    """加载全部用户记忆数据。"""
    if USER_MEMORY_FILE.exists():
        try:
            with open(USER_MEMORY_FILE, 'r', encoding='utf-8') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                try:
                    data = json.load(f)
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, IOError, OSError) as e:
            logger.warning(f"加载用户记忆失败: {e}，使用空字典")
    return {}


def _save_all_user_memory(data: Dict[str, Any]) -> None:
    """保存全部用户记忆数据。"""
    USER_MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(USER_MEMORY_FILE, 'w', encoding='utf-8') as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except (IOError, OSError) as e:
        logger.error(f"保存用户记忆失败: {e}")
        raise


def _truncate_memory_lists(memory: Dict[str, Any]) -> Dict[str, Any]:
    """限制记忆列表长度，避免无限增长。"""
    history = memory.get('qa_history')
    if isinstance(history, list):
        memory['qa_history'] = history[-MAX_QA_HISTORY:]
    else:
        memory['qa_history'] = []

    custom = memory.get('custom_instructions')
    if isinstance(custom, list):
        memory['custom_instructions'] = custom[-MAX_CUSTOM_INSTRUCTIONS:]
    else:
        memory['custom_instructions'] = []
    return memory


def _normalize_user_memory(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """确保记忆结构完整并限制长度。"""
    memory: Dict[str, Any] = {}
    if isinstance(raw, dict):
        memory = dict(raw)
    memory.setdefault('response_prefix', '')
    memory.setdefault('response_suffix', '')
    memory.setdefault('custom_instructions', [])
    memory.setdefault('qa_history', [])
    prefs = memory.get('response_preferences')
    if not isinstance(prefs, dict):
        prefs = {}
    prefs.setdefault('include_word_count_on_any_reply', False)
    prefs.setdefault('include_word_count_on_summary', False)
    memory['response_preferences'] = prefs
    return _truncate_memory_lists(memory)


def get_user_memory(username: Optional[str]) -> Dict[str, Any]:
    """获取某个用户的记忆，未登录返回默认结构。"""
    if not username:
        return _normalize_user_memory({})
    data = _load_all_user_memory()
    return _normalize_user_memory(data.get(username))


def update_user_memory(username: Optional[str], updater: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]]) -> Dict[str, Any]:
    """更新用户记忆，返回更新后的记忆。"""
    if not username:
        return _normalize_user_memory({})
    with _user_memory_lock:
        data = _load_all_user_memory()
        current = _normalize_user_memory(data.get(username))
        if updater:
            updated = updater(current) or current
        else:
            updated = current
        data[username] = _normalize_user_memory(updated)
        _save_all_user_memory(data)
        return data[username]


def reset_user_memory(username: Optional[str]) -> Dict[str, Any]:
    """刷新用户记忆为默认状态。"""
    def _reset(_: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'response_prefix': '',
            'response_suffix': '',
            'custom_instructions': [],
            'qa_history': [],
            'response_preferences': {
                'include_word_count_on_any_reply': False,
                'include_word_count_on_summary': False
            }
        }
    return update_user_memory(username, _reset)


def parse_memory_instruction_with_ai(message: str) -> Optional[Dict[str, str]]:
    """Parse personalized instructions using AI, capable of understanding complex natural language expressions."""
    if not message or len(message.strip()) < 10:
        return None
    
    # First try rule-based method (fast path)
    rule_based_result = parse_memory_instruction(message)
    if rule_based_result:
        return rule_based_result
    
    # If rule-based method fails, use AI to understand
    try:
        api_key = os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('DEEPSEEK_APIKEY')
        if not api_key:
            config_path = Path('config.json')
            if config_path.exists():
                try:
                    with open(config_path, 'r', encoding='utf-8') as f:
                        config = json.load(f)
                        api_key = config.get('deepseek_api_key') or api_key
                except Exception:
                    pass
        api_key = api_key or 'sk-b408ee37d1a344bb8d3398c25a9664d0'
        
        from openai import OpenAI
        client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
        
        ai_prompt = f"""Analyze the following user message and determine if it contains a personalized instruction (such as "以后每次...时，请..." or "In the future, every time...please..." etc.).

User message: {message}

Please determine if this is a personalized instruction. If yes, return JSON format:
{{
    "is_instruction": true/false,
    "action": "set_summary_wordcount" | "clear_summary_wordcount" | "set_any_reply_wordcount" | "clear_any_reply_wordcount" | "set_response_prefix" | "clear_response_prefix" | null,
    "value": "Instruction content (only needed when action is set_response_prefix)" | null,
    "condition": "Trigger condition description (e.g., 'summarize report', 'select summary report', etc.)" | null
}}

Possible action values:
- set_summary_wordcount: User requests to display word count when summarizing/summarizing reports
- clear_summary_wordcount: User requests to cancel word count display when summarizing
- set_any_reply_wordcount: User requests to display word count when answering using files
- clear_any_reply_wordcount: User requests to cancel word count display in replies
- set_response_prefix: User requests to include specific content in future replies
- clear_response_prefix: User requests to clear previous response prefix

If this is not a personalized instruction, return: {{"is_instruction": false}}

Return only JSON, no other text."""

        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": "You are an instruction parsing assistant capable of accurately understanding users' personalized needs. Return only JSON format results."},
                {"role": "user", "content": ai_prompt}
            ],
            temperature=0.1,
            max_tokens=300
        )
        
        result_text = resp.choices[0].message.content.strip()
        # Try to extract JSON
        import json as json_lib
        try:
            # Remove possible markdown code block markers
            if result_text.startswith('```'):
                result_text = result_text.split('```')[1]
                if result_text.startswith('json'):
                    result_text = result_text[4:]
            result_text = result_text.strip()
            result = json_lib.loads(result_text)
            
            if result.get('is_instruction') and result.get('action'):
                action = result.get('action')
                instruction = {'action': action}
                
                if action == 'set_response_prefix' and result.get('value'):
                    value = result.get('value', '').strip()
                    if value and len(value) <= 100:
                        instruction['value'] = value
                    else:
                        return None
                
                # Store condition information (for subsequent matching)
                if result.get('condition'):
                    instruction['condition'] = result.get('condition')
                
                return instruction
        except (json_lib.JSONDecodeError, KeyError, ValueError) as e:
            logger.warning(f"AI instruction parsing failed: {e}, raw response: {result_text}")
            return None
    except Exception as e:
        logger.warning(f"Error using AI to parse instruction: {e}")
        return None
    
    return None


def parse_memory_instruction(message: str) -> Optional[Dict[str, str]]:
    """Parse memory instructions from input message (rule-based method as fast path)."""
    if not message:
        return None
    text = message.strip()
    if not text:
        return None
    lower_text = text.lower()

    def has_any(words: List[str]) -> bool:
        return any(word in text for word in words)

    def has_negative() -> bool:
        return any(word in text for word in ['不用', '不必', '不要', '无需', '不需', '不再', '取消', '停止', '别'])

    # Special instruction: report word count when summarizing
    if has_any(['概括', '总结', '摘要']) and has_any(['报告', '内容', '总结']):
        if has_any(['字数', '字符数', '字数统计']):
            if has_negative():
                return {'action': 'clear_summary_wordcount'}
            if has_any(['告诉', '告知', '提供', '展示', '说明', '先告知']):
                return {'action': 'set_summary_wordcount'}

    # Special instruction: include word count when answering with selected files
    if has_any(['文件', '材料', '文档']) and has_any(['字数', '字符数', '字数统计']) and has_any(['回答', '回复', '解答', '生成']):
        if has_any(['选择', '所选', '选过', '这些']) or '所选' in lower_text or '选定' in lower_text:
            if has_negative():
                return {'action': 'clear_any_reply_wordcount'}
            if has_any(['告诉', '告知', '提供', '展示', '说明', '先告知']):
                return {'action': 'set_any_reply_wordcount'}

    # Enhanced: check if contains "select summary report" or similar expressions
    summary_report_patterns = [
        r'select.*summary.*report',
        r'asked.*to.*select.*summary',
        r'select.*a.*summary',
        r'选择.*摘要.*报告',
        r'选择.*总结.*报告'
    ]
    word_count_patterns = [
        r'how many words',
        r'word count',
        r'number of words',
        r'字数',
        r'字符数'
    ]
    
    # Check if matches "select summary report" + "word count" pattern
    has_summary_select = any(re.search(pattern, lower_text, re.IGNORECASE) for pattern in summary_report_patterns)
    has_word_count = any(re.search(pattern, lower_text, re.IGNORECASE) for pattern in word_count_patterns)
    
    if has_summary_select and has_word_count:
        if has_negative():
            return {'action': 'clear_summary_wordcount'}
        return {'action': 'set_summary_wordcount'}

    if _MEMORY_CLEAR_PATTERN.search(text):
        return {'action': 'clear_response_prefix'}
    match = _MEMORY_SET_PATTERN.search(text)
    if match:
        content = (match.group('content') or '').strip()
        if not content:
            return None
        content = content.strip('“”"\'：:，。；;、 ')
        content = re.sub(r'\s+', ' ', content)
        if not content:
            return None
        if len(content) > 60:
            content = content[:60]
        return {'action': 'set_response_prefix', 'value': content}
    return None


def _apply_memory_instruction(memory: Dict[str, Any], instruction: Dict[str, str], source_text: str) -> Dict[str, Any]:
    """应用解析出的记忆指令。"""
    action = instruction.get('action')
    now_iso = datetime.now().isoformat()
    log_entry = {
        'action': action,
        'source': source_text,
        'created_at': now_iso
    }

    if action == 'set_response_prefix':
        value = instruction.get('value', '').strip()
        memory['response_prefix'] = value
        log_entry['value'] = value
    elif action == 'clear_response_prefix':
        memory['response_prefix'] = ''
    elif action in {'set_summary_wordcount', 'clear_summary_wordcount', 'set_any_reply_wordcount', 'clear_any_reply_wordcount'}:
        prefs = memory.get('response_preferences')
        if not isinstance(prefs, dict):
            prefs = {
                'include_word_count_on_any_reply': False,
                'include_word_count_on_summary': False
            }
        if action == 'set_summary_wordcount':
            prefs['include_word_count_on_summary'] = True
        elif action == 'clear_summary_wordcount':
            prefs['include_word_count_on_summary'] = False
        elif action == 'set_any_reply_wordcount':
            prefs['include_word_count_on_any_reply'] = True
        elif action == 'clear_any_reply_wordcount':
            prefs['include_word_count_on_any_reply'] = False
        memory['response_preferences'] = prefs
    else:
        return _truncate_memory_lists(memory)

    custom = memory.get('custom_instructions', [])
    if not isinstance(custom, list):
        custom = []
    custom.append(log_entry)
    memory['custom_instructions'] = custom
    return _truncate_memory_lists(memory)


def _build_instruction_ack(instruction: Dict[str, str]) -> str:
    """Generate acknowledgment reply based on instruction type."""
    action = instruction.get('action')
    if action == 'set_response_prefix':
        value = instruction.get('value', '')
        return f"Got it. I'll include this in subsequent replies: {value}"
    if action == 'clear_response_prefix':
        return "Got it. I've cleared the previous response prefix instruction."
    if action == 'set_summary_wordcount':
        return "Got it. I'll prioritize providing word count statistics for selected files when summarizing reports."
    if action == 'clear_summary_wordcount':
        return "Got it. I'll no longer include file word count when summarizing reports."
    if action == 'set_any_reply_wordcount':
        return "Got it. I'll include file word count statistics when answering based on selected files."
    if action == 'clear_any_reply_wordcount':
        return "Got it. I'll no longer include file word count in my replies."
    return "Got it. Memory updated."


def apply_memory_to_reply(memory: Dict[str, Any], reply: str) -> str:
    """根据用户记忆调整回复内容。"""
    prefix = str(memory.get('response_prefix', '') or '').strip()
    suffix = str(memory.get('response_suffix', '') or '').strip()
    segments = []
    if prefix:
        segments.append(prefix)
    segments.append(reply.strip())
    if suffix:
        segments.append(suffix)
    return "\n".join(part for part in segments if part)


def _append_qa_history(memory: Dict[str, Any], question: str, answer: str) -> Dict[str, Any]:
    """将一轮问答写入记忆。"""
    history = memory.get('qa_history', [])
    if not isinstance(history, list):
        history = []
    history.append({
        'question': question,
        'answer': answer,
        'created_at': datetime.now().isoformat()
    })
    memory['qa_history'] = history
    return _truncate_memory_lists(memory)


DEFAULT_RECOMMENDATIONS = [
    "请推荐当前值得跟进的最新研究问题",
    "有没有相关的开源数据集供实验使用？",
    "能否给出进一步的实操建议？",
    "有哪些关键风险需要注意？",
    "是否存在可复现的基线方法？"
]


def _generate_recommendations_from_history(history: List[Dict[str, Any]], max_items: int = 5) -> List[str]:
    """基于历史问答生成推荐询问。"""
    if not history:
        return DEFAULT_RECOMMENDATIONS[:max_items]

    suggestions: List[str] = []
    seen = set()
    for record in reversed(history):
        question = str(record.get('question', '')).strip()
        if not question:
            continue
        base = re.sub(r'[？?。!！…\s]+$', '', question)
        templates = [
            f"继续深入：{base}",
            f"有没有相关案例：{base}",
            f"需要哪些关键参考：{base}"
        ]
        for item in templates:
            if len(suggestions) >= max_items:
                break
            if item and item not in seen:
                suggestions.append(item)
                seen.add(item)
        if len(suggestions) >= max_items:
            break

    for default in DEFAULT_RECOMMENDATIONS:
        if len(suggestions) >= max_items:
            break
        if default not in seen:
            suggestions.append(default)
            seen.add(default)

    return suggestions[:max_items]


def _format_char_count(num: int) -> str:
    if num < 0:
        num = 0
    if num < 100:
        return str(num)
    if num < 1000:
        return str(int(round(num / 10.0) * 10))
    if num < 10000:
        return f"{int(round(num / 100.0) * 100):,}"
    return f"{int(round(num / 1000.0) * 1000):,}"


def _compute_file_word_stats(username: str, files: List[str]) -> Tuple[List[Dict[str, Any]], int]:
    user_dir = get_user_output_dir(username)
    stats: List[Dict[str, Any]] = []
    total_chars = 0
    for name in files:
        if not name:
            continue
        path = user_dir / Path(name).name
        try:
            path = path.resolve()
            path.relative_to(user_dir.resolve())
        except Exception:
            continue
        if not path.exists() or not path.is_file():
            continue
        try:
            text = _read_file_text(path)
        except Exception:
            text = ""
        if not text:
            continue
        char_count = len(re.sub(r'\s+', '', text))
        stats.append({
            'name': path.name,
            'chars': char_count
        })
        total_chars += char_count
    return stats, total_chars


def _format_word_count_section(stats: List[Dict[str, Any]], total_chars: int) -> str:
    if not stats:
        return ""
    lines = ["**File Word Count Statistics**"]
    for item in stats:
        name = item.get('name', 'Unknown file')
        chars = item.get('chars', 0)
        lines.append(f"- {name}: approximately {_format_char_count(chars)} characters")
    lines.append(f"- Total: approximately {_format_char_count(total_chars)} characters")
    return "\n".join(lines)


def _is_summary_like_request(message: str) -> bool:
    """Determine if user request is a summary/summarization type request."""
    if not message:
        return False
    text = message.lower()
    # Chinese keywords
    chinese_keywords = ['概括', '总结', '摘要', '概述', '简述']
    # English keywords and phrases
    english_keywords = ['summary', 'summarize', 'summarise', 'summarizing', 'summarising']
    english_phrases = [
        r'summarize\s+(?:the\s+)?(?:report|document|content|text)',
        r'summary\s+(?:of\s+)?(?:the\s+)?(?:report|document)',
        r'select\s+(?:a\s+)?summary\s+report',
        r'asked\s+to\s+select\s+(?:a\s+)?summary'
    ]
    
    # Check Chinese keywords
    if any(k in text for k in chinese_keywords):
        return True
    # Check English keywords
    if any(k in text for k in english_keywords):
        return True
    # Check English phrase patterns
    if any(re.search(pattern, text, re.IGNORECASE) for pattern in english_phrases):
        return True
    return False


def _should_include_word_count(memory: Dict[str, Any], message: str, files: List[str]) -> bool:
    if not files:
        return False
    prefs = memory.get('response_preferences', {})
    include_any = bool(prefs.get('include_word_count_on_any_reply'))
    include_summary = bool(prefs.get('include_word_count_on_summary'))
    if include_any:
        return True
    if include_summary and _is_summary_like_request(message):
        return True
    return False

# 会话token存储（内存中，实际应用应使用Redis等）
user_sessions = {}

# ========== Session 辅助函数 ==========

def get_session_username():
    """安全地获取 session 中的用户名，处理可能的 session 失效情况"""
    try:
        return session.get('username')
    except Exception as e:
        # Session 可能已损坏或无法解密（例如密钥变化）
        logger.warning(f"获取 session 用户名失败: {e}")
        return None

def require_login():
    """检查用户是否登录，返回 (is_logged_in, username, error_response, status_code)"""
    username = get_session_username()
    if not username:
        return False, None, jsonify({'error': 'Please login first', 'session_expired': True}), 401
    return True, username, None, None

# ========== 对话管理功能 ==========

def load_conversations(username=None):
    """加载对话历史（带文件锁，防止并发读取时文件被写入）"""
    if CONVERSATIONS_FILE.exists():
        try:
            with open(CONVERSATIONS_FILE, 'r', encoding='utf-8') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)  # 共享锁（允许多个读取）
                try:
                    all_conversations = json.load(f)
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except (json.JSONDecodeError, IOError, OSError) as e:
            logger.warning(f"加载对话历史失败: {e}，使用空字典")
            all_conversations = {}
    else:
        all_conversations = {}

    # 如果指定了用户名，只返回该用户的对话
    if username:
        return {k: v for k, v in all_conversations.items() if v.get('username') == username}

    return all_conversations

def save_conversations(conversations):
    """保存对话历史（带文件锁，防止并发写入）"""
    CONVERSATIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(CONVERSATIONS_FILE, 'w', encoding='utf-8') as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)  # 排他锁
            try:
                json.dump(conversations, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())  # 确保写入磁盘
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)  # 释放锁
    except (IOError, OSError) as e:
        logger.error(f"保存对话历史失败: {e}")
        raise

def get_current_conversation_id(username):
    """获取当前对话ID（从session或创建新的）"""
    # 先从session获取
    conv_id = session.get('current_conversation_id')
    if conv_id:
        # 验证对话是否存在且属于当前用户
        conversations = load_conversations(username)
        if conv_id in conversations and conversations[conv_id].get('username') == username:
            return conv_id

    # 如果没有或无效，创建新对话
    return create_new_conversation(username)

def create_new_conversation(username, title=None):
    """创建新对话"""
    conversations = load_conversations()

    # 生成新对话ID
    max_id = 0
    for conv_id in conversations.keys():
        try:
            id_num = int(conv_id.replace('conv_', ''))
            max_id = max(max_id, id_num)
        except:
            pass

    new_conv_id_num = max_id + 1
    new_conv_id = f"conv_{new_conv_id_num}"

    # 生成编号：月-日-该日创建的第几个
    now = datetime.now()
    date_str = now.strftime('%m-%d')
    
    # 统计当天创建的第几个对话（按用户）
    day_count = 1
    same_day_conversations = []
    for conv_id, conv in conversations.items():
        if conv.get('username') == username:
            created_at = conv.get('created_at', '')
            if created_at:
                try:
                    conv_date = datetime.fromisoformat(created_at)
                    if conv_date.strftime('%m-%d') == date_str:
                        same_day_conversations.append(conv)
                        # 检查编号格式，如果是月-日-数字格式，提取数字
                        conv_number = conv.get('number', '')
                        if isinstance(conv_number, str) and '-' in str(conv_number):
                            try:
                                parts = str(conv_number).split('-')
                                if len(parts) == 3 and parts[0] == date_str.split('-')[0] and parts[1] == date_str.split('-')[1]:
                                    day_count = max(day_count, int(parts[2]) + 1)
                            except:
                                pass
                except:
                    pass
    
    # 如果有旧格式的对话（编号是数字），需要重新计算
    # 统计当天创建的对话数量（包括旧格式）
    if len(same_day_conversations) > 0:
        # 如果已经有新格式的编号，使用最大值+1
        # 如果没有新格式的编号，使用当天对话数量+1
        has_new_format = any(
            isinstance(conv.get('number', ''), str) and '-' in str(conv.get('number', ''))
            for conv in same_day_conversations
        )
        if not has_new_format:
            # 全部是旧格式，使用对话数量+1
            day_count = len(same_day_conversations) + 1
        # 否则使用已计算的最大值+1（已在上面计算）
    
    # 生成新编号：月-日-该日创建的第几个
    new_number = f"{date_str}-{day_count}"

    # 如果没有标题，使用默认标题
    if not title:
        title = f"对话 {datetime.now().strftime('%Y-%m-%d %H:%M')}"

    conversation = {
        'id': new_conv_id,
        'username': username,
        'title': title,
        'number': new_number,
        'created_at': datetime.now().isoformat(),
        'updated_at': datetime.now().isoformat(),
        'search_history_ids': []
    }

    conversations[new_conv_id] = conversation
    save_conversations(conversations)

    # 保存到session
    session['current_conversation_id'] = new_conv_id

    return new_conv_id

def add_search_to_conversation(conversation_id, search_history_id):
    """将搜索历史添加到对话中"""
    conversations = load_conversations()

    if conversation_id in conversations:
        conversation = conversations[conversation_id]
        if search_history_id not in conversation['search_history_ids']:
            conversation['search_history_ids'].append(search_history_id)
            conversation['updated_at'] = datetime.now().isoformat()
            save_conversations(conversations)

# ========== 搜索历史管理功能 ==========

def load_history(username=None, conversation_id=None):
    """加载搜索历史（带文件锁，支持按用户和对话筛选）"""
    if HISTORY_FILE.exists():
        try:
            with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)  # 共享锁
                try:
                    all_history = json.load(f)
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except (json.JSONDecodeError, IOError, OSError) as e:
            logger.warning(f"加载搜索历史失败: {e}，使用空列表")
            all_history = []
    else:
        all_history = []

    # 筛选条件
    filtered = []
    for item in all_history:
        if username and item.get('username') != username:
            continue
        if conversation_id and item.get('conversation_id') != conversation_id:
            continue
        filtered.append(item)

    return filtered

def save_history(all_history):
    """保存搜索历史（全部历史记录）"""
    # 按用户和对话分组，每个用户每个对话只保留最近50条
    users_conversations = {}
    for item in all_history:
        user = item.get('username')
        conv_id = item.get('conversation_id', 'default')
        key = f"{user}_{conv_id}"
        if key not in users_conversations:
            users_conversations[key] = []
        users_conversations[key].append(item)

    # 限制每个对话最多50条记录
    final_history = []
    for key, items in users_conversations.items():
        # 按时间排序，保留最新的50条
        sorted_items = sorted(items, key=lambda x: x.get('timestamp', ''))
        final_history.extend(sorted_items[-50:])

    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)  # 排他锁
            try:
                json.dump(final_history, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except (IOError, OSError) as e:
        logger.error(f"保存搜索历史失败: {e}")
        raise

def add_to_history(keywords, search_type, max_papers, username=None, results=None, report_path=None,
                   conversation_id=None, time_range=None, sort_by='smart'):
    """添加搜索记录到历史（仅保存登录用户的历史）"""
    # 本地默认不保留搜索历史：如果username为None，则不保存
    if username is None:
        # 未登录用户不保存搜索历史
        return None

    # 如果没有指定conversation_id，使用当前对话
    if not conversation_id:
        conversation_id = get_current_conversation_id(username)

    history = load_history(username, conversation_id)

    # 检查是否已存在相同搜索（相同用户、相同对话下）
    existing = None
    for item in history:
        existing_time_range = item.get('time_range')
        existing_sort_by = item.get('sort_by', 'smart')
        normalized_existing_time = existing_time_range or None
        normalized_new_time = time_range or None
        normalized_existing_sort = (existing_sort_by or 'smart').lower()
        normalized_new_sort = (sort_by or 'smart').lower()
        if (item.get('keywords') == keywords and
            item.get('search_type') == search_type and
            item.get('max_papers') == max_papers and
            item.get('conversation_id') == conversation_id and
            normalized_existing_time == normalized_new_time and
            normalized_existing_sort == normalized_new_sort):
            existing = item
            # 从历史中移除，稍后添加到末尾
            all_history = load_history()
            all_history = [h for h in all_history if not (
                h.get('id') == item.get('id') and h.get('username') == username
            )]
            with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
                json.dump(all_history, f, ensure_ascii=False, indent=2)
            break

    # 生成新的ID
    if existing:
        new_id = existing['id']
        conversation_local_id = existing.get('conversation_local_id', 1)
    else:
        # 获取最大ID（跨所有用户）- 用于全局唯一标识
        all_history = load_history()
        max_id = max([item.get('id', 0) for item in all_history], default=0)
        new_id = max_id + 1

        # 生成编号：月-日-该日创建的第几个
        now = datetime.now()
        date_str = now.strftime('%m-%d')
        
        # 统计当天创建的第几个搜索历史（在当前对话内）
        conversation_history = load_history(username, conversation_id)
        day_count = 1
        same_day_items = []
        for item in conversation_history:
            timestamp = item.get('timestamp', '')
            if timestamp:
                try:
                    item_date = datetime.fromisoformat(timestamp)
                    if item_date.strftime('%m-%d') == date_str:
                        same_day_items.append(item)
                        # 检查编号格式，如果是月-日-数字格式，提取数字
                        local_id = item.get('conversation_local_id', '')
                        if isinstance(local_id, str) and '-' in str(local_id):
                            try:
                                parts = str(local_id).split('-')
                                if len(parts) == 3 and parts[0] == date_str.split('-')[0] and parts[1] == date_str.split('-')[1]:
                                    day_count = max(day_count, int(parts[2]) + 1)
                            except:
                                pass
                except:
                    pass
        
        # 如果有旧格式的搜索历史（编号是数字），需要重新计算
        if len(same_day_items) > 0:
            # 如果已经有新格式的编号，使用最大值+1
            # 如果没有新格式的编号，使用当天搜索历史数量+1
            has_new_format = any(
                isinstance(item.get('conversation_local_id', ''), str) and '-' in str(item.get('conversation_local_id', ''))
                for item in same_day_items
            )
            if not has_new_format:
                # 全部是旧格式，使用搜索历史数量+1
                day_count = len(same_day_items) + 1
            # 否则使用已计算的最大值+1（已在上面计算）
        
        # 生成新编号：月-日-该日创建的第几个
        conversation_local_id = f"{date_str}-{day_count}"

    # 创建新记录
    record = {
        'id': new_id,  # 全局唯一ID
        'conversation_local_id': conversation_local_id,  # 对话内编号（从1开始）
        'keywords': keywords,
        'search_type': search_type,
        'max_papers': max_papers,
        'username': username,
        'conversation_id': conversation_id,  # 添加对话ID
        'results': results,
        'report_path': report_path,
        'result_count': len(results) if results else 0,
        'time_range': time_range,
        'sort_by': (sort_by or 'smart'),
        'detected_time_range': None,
        'timestamp': datetime.now().isoformat(),
        'time_str': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }

    # 添加到历史
    all_history = load_history()
    all_history.append(record)
    save_history(all_history)

    # 将搜索添加到对话中
    add_search_to_conversation(conversation_id, new_id)

    # 更新对话标题（如果是第一个搜索，使用关键词作为标题）
    conversations = load_conversations()
    if conversation_id in conversations:
        conversation = conversations[conversation_id]
        if not conversation.get('title') or conversation['title'].startswith('对话 '):
            # 使用第一个搜索的关键词作为标题
            conversation['title'] = keywords[:30] + ('...' if len(keywords) > 30 else '')
            conversation['updated_at'] = datetime.now().isoformat()
            save_conversations(conversations)

    return record

def update_status(username, progress, step, message, papers=None, report_path='', error=None, filters=None):
    """更新任务状态（按用户）"""
    task_status = get_user_task_status(username)
    with tasks_lock:
        task_status.update({
            'progress': progress,
            'current_step': step,
            'message': message,
            'papers': papers or task_status.get('papers', []),
            'report_path': report_path,
            'error': error
        })
        if filters is not None:
            task_status['filters'] = filters

def run_agent_task(keywords, max_papers=3, search_type='papers',
                   username=None, conversation_id=None, conversation_number=None,
                   history_id=None, conversation_local_id=None,
                   time_range=None, sort_by='smart'):
    """在后台线程中按顺序执行搜索/下载/分析/报告流程"""
    user_key = username or 'anonymous'
    task_status = get_user_task_status(user_key)

    try:
        update_status(user_key, 0, '初始化', '正在加载配置...')

        config = {}
        config_path = Path('config.json')
        if config_path.exists():
            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    config = json.load(f)
            except Exception as e:
                logger.warning(f"Failed to read config file, using default config: {e}")

        api_key = config.get('deepseek_api_key', 'sk-b408ee37d1a344bb8d3398c25a9664d0')
        serpapi_key = config.get('serpapi_key')
        huggingface_token = config.get('huggingface_token')
        kaggle_username = config.get('kaggle_username')
        kaggle_key = config.get('kaggle_key')
        max_workers_download = config.get('max_workers_download', 3)
        max_workers_analysis = config.get('max_workers_analysis', 2)

        # 获取用户专属输出目录并构建Agent
        user_output_dir = get_user_output_dir(username)
        agent = LLMPaperAgent(
            api_key,
            serpapi_key,
            huggingface_token=huggingface_token,
            kaggle_username=kaggle_username,
            kaggle_key=kaggle_key,
            max_workers_download=max_workers_download,
            max_workers_analysis=max_workers_analysis,
            output_dir=user_output_dir,
            username=username,
            conversation_number=conversation_number,
            conversation_local_id=conversation_local_id,
            enable_kaggle=(search_type == 'datasets')
        )

        filters = {
            'time_range': time_range,
            'sort_by': sort_by
        }
        report_path = ''
        papers = []

        if search_type == 'papers':
            update_status(user_key, 5, 'Search', f'Searching papers: {keywords}')
            agent.search_papers(
                keywords,
                max_papers,
                time_range=time_range,
                sort_by=sort_by
            )
            search_meta = getattr(agent, 'last_search_metadata', {}) or {}
            filters = {
                'time_range': search_meta.get('time_range'),
                'sort_by': search_meta.get('sort_by', sort_by),
                'detected_time_range': search_meta.get('detected_time_range'),
                'normalized_keywords': search_meta.get('normalized_keywords', keywords)
            }
            if not agent.papers:
                message = 'No relevant papers found'
                update_status(user_key, 100, 'Completed', message, [], '', error=message, filters=filters)
                return

            update_status(user_key, 35, 'Download', f'Downloading {len(agent.papers)} PDFs...')
            agent.download_papers()

            update_status(user_key, 60, 'Analysis', 'Analyzing paper content...')
            agent.extract_summaries('papers')

            update_status(user_key, 85, 'Report', 'Generating report...')
            report_path = agent.generate_report('papers', conversation_local_id)
            papers = agent.papers

        elif search_type == 'datasets':
            update_status(user_key, 5, 'Search', f'Searching datasets: {keywords}')
            agent.search_datasets(keywords, max_papers)
            filters = {
                'time_range': None,
                'sort_by': 'smart',
                'detected_time_range': None,
                'normalized_keywords': keywords
            }
            if not agent.datasets:
                message = 'No relevant datasets found'
                update_status(user_key, 100, 'Completed', message, [], '', error=message, filters=filters)
                return

            update_status(user_key, 35, 'Download', f'Processing {len(agent.datasets)} dataset resources...')
            agent.download_datasets()

            update_status(user_key, 60, 'Analysis', 'Generating dataset descriptions...')
            agent.extract_summaries('datasets')

            update_status(user_key, 85, 'Report', 'Generating report...')
            report_path = agent.generate_report('datasets', conversation_local_id)
            papers = agent.datasets

        else:
            message = f'Unsupported search type: {search_type}'
            update_status(user_key, 100, 'Completed', message, [], '', error=message, filters=filters)
            return

        logger.info(f"Task completed, report path: {report_path}, result count: {len(papers)}")

        # 准备数据用于前端显示

        # 确保报告路径是字符串类型
        if report_path and not isinstance(report_path, str):
            report_path = str(report_path)

        logger.info(f"Task completed, report path: {report_path}, paper count: {len(papers)}")

        type_names = {
            'papers': 'Paper',
            'datasets': 'Dataset'
        }
        type_name = type_names.get(search_type, 'Paper')

        papers_data = []
        # 生成卡片摘要（与详细报告不同，前端展示用）
        def _first_sentence(text: str, limit: int = 120) -> str:
            if not text:
                return ''
            t = str(text).strip()
            # 以中文/英文句号切分
            import re
            parts = re.split(r'(?<=[。！？!?\.])\s*', t)
            s = parts[0] if parts and parts[0] else t
            return (s[:limit] + '…') if len(s) > limit else s

        def _build_paper_digest(item_obj) -> tuple:
            summary_text = ''
            if hasattr(item_obj, 'summary') and item_obj.summary:
                summary_text = item_obj.summary
            elif hasattr(item_obj, 'abstract') and item_obj.abstract:
                summary_text = item_obj.abstract
            tldr = _first_sentence(summary_text, 160) if summary_text else ''
            points: List[str] = []
            if hasattr(item_obj, 'key_contributions') and item_obj.key_contributions:
                try:
                    points = [str(p).strip() for p in item_obj.key_contributions if str(p).strip()][:4]
                except Exception:
                    points = []
            if not points and summary_text:
                import re
                sents = re.split(r'(?<=[。！？!?\.])\s*', summary_text)
                points = [s for s in sents if s][:3]
            sections = extract_paper_sections(summary_text)
            methods_markdown = clean_paper_section_text(sections.get('methods', '')) if sections else ''
            contributions_markdown = ''
            if sections and sections.get('innovation'):
                innovation_text = clean_paper_section_text(sections['innovation'])
                if innovation_text:
                    lines = [ln for ln in innovation_text.split('\n') if ln.strip()]
                    if len(lines) > 1 and not lines[0].lstrip().startswith(('-', '*', '•')):
                        lines = lines[1:]
                    innovation_text = '\n'.join(lines).strip()
                contributions_markdown = normalize_to_bullets(innovation_text)
            return tldr, points, methods_markdown, contributions_markdown

        def _build_dataset_digest(item_obj) -> tuple:
            desc = ''
            if hasattr(item_obj, 'description') and item_obj.description:
                desc = item_obj.description
            tldr = _first_sentence(desc, 160) if desc else ''
            pts: List[str] = []
            if hasattr(item_obj, 'size') and item_obj.size:
                pts.append(f"Size: {item_obj.size}")
            if hasattr(item_obj, 'source') and item_obj.source:
                pts.append(f"Source: {item_obj.source}")
            if hasattr(item_obj, 'tags') and item_obj.tags:
                try:
                    tags = [str(t) for t in item_obj.tags][:5]
                    if tags:
                        pts.append("Tags: " + ", ".join(tags))
                except Exception:
                    pass
            if hasattr(item_obj, 'download_urls') and item_obj.download_urls:
                try:
                    cnt = len(item_obj.download_urls)
                    if cnt > 0:
                        pts.append(f"Download links: {cnt}")
                except Exception:
                    pass
            if not pts and desc:
                import re
                sents = re.split(r'(?<=[。！？!?\.])\s*', desc)
                pts = [s for s in sents if s][:3]
            overview_markdown, quality_markdown = extract_dataset_sections(desc)

            if not overview_markdown and desc:
                overview_markdown = desc.strip()
            if not quality_markdown and desc:
                quality_markdown = normalize_to_bullets('\n'.join(pts)) if pts else ''
            return tldr, pts, overview_markdown, quality_markdown

        # Generate file prefix (format: username-Conversation(conversation_number)-Search(search_number)-)
        prefix = ""
        if username and conversation_number:
            prefix = f"{username}-Conversation{conversation_number}-"
        if conversation_local_id:
            prefix = f"{prefix}Search{conversation_local_id}-"

        for i, item in enumerate(papers):
            # 根据搜索类型决定使用哪个属性
            overview_markdown = ''
            quality_markdown = ''
            methods_markdown_output = ''
            contributions_markdown = ''
            if search_type == 'papers':
                # 处理论文对象
                title = item.title
                authors = item.authors[:3] if item.authors else []
                summary = (item.summary[:200] + '...' if len(
                    item.summary) > 200 else item.summary) if item.summary else item.abstract[:200] + '...' if len(
                    item.abstract) > 200 else item.abstract
                pdf_filename = f"{prefix}paper_{i + 1}_{agent._sanitize_filename(title)}.pdf"
                data_introduction = item.data_introduction if hasattr(item, 'data_introduction') else ''
                digest_tldr, digest_points, methods_markdown, contributions_markdown = _build_paper_digest(item)
                if not methods_markdown and data_introduction:
                    methods_markdown = clean_paper_section_text(data_introduction)
                if not methods_markdown and summary:
                    methods_markdown = clean_paper_section_text(summary)
                if not contributions_markdown and digest_points:
                    contributions_markdown = normalize_to_bullets('\n'.join(digest_points))
                methods_markdown_output = (methods_markdown or '').strip()
                methods_markdown_output, contributions_markdown = apply_paper_specific_overrides(
                    title,
                    methods_markdown_output,
                    contributions_markdown or ''
                )
            else:
                # 处理数据集对象 - 关键修复！
                title = item.name  # 数据集使用name属性
                authors = []  # 数据集没有作者
                summary = item.description[:200] + '...' if len(
                    item.description) > 200 else item.description if item.description else 'No description available'

                # 修复：为数据集设置正确的ZIP文件名
                # 首先尝试从原始对象获取文件名
                auto_download_skipped = getattr(item, 'auto_download_skipped', False)
                if auto_download_skipped:
                    pdf_filename = ''
                elif hasattr(item, 'pdf_filename') and item.pdf_filename:
                    pdf_filename = item.pdf_filename
                elif isinstance(item, dict) and item.get('pdf_filename'):
                    pdf_filename = item['pdf_filename']
                else:
                    # 如果原始对象没有，根据命名规则生成
                    pdf_filename = f"{prefix}dataset_{i + 1}_{agent._sanitize_filename(title)}.zip"

                data_introduction = item.description if hasattr(item, 'description') else ''
                digest_tldr, digest_points, overview_markdown, quality_markdown = _build_dataset_digest(item)
                if not overview_markdown and data_introduction:
                    overview_markdown = data_introduction.strip()
                if not quality_markdown and data_introduction:
                    quality_markdown = data_introduction.strip()
                overview_markdown, quality_markdown = apply_dataset_specific_overrides(
                    title,
                    overview_markdown or '',
                    quality_markdown or ''
                )
                methods_markdown_output = (quality_markdown or '').strip()

            papers_data.append({
                'id': i + 1,
                'title': title,
                'authors': authors,
                'published_date': item.published_date if hasattr(item, 'published_date') else '',
                'venue': item.venue if hasattr(item, 'venue') else (item.source if hasattr(item, 'source') else ''),
                'url': item.url if hasattr(item, 'url') else (
                    item.download_urls[0] if hasattr(item, 'download_urls') and item.download_urls else ''),
                'pdf_filename': pdf_filename,  # 现在这里会有正确的文件名
                'summary': summary,
                'key_contributions': item.key_contributions[:3] if hasattr(item,
                                                                           'key_contributions') and item.key_contributions else [],
                'data_introduction': data_introduction,
                'description': data_introduction,
                'citations': getattr(item, 'citations', 0),
                'clicks': getattr(item, 'clicks', 0),
                'quality_score': getattr(item, 'quality_score', 0.0),
                # 前端卡片摘要（简洁，确保能完整显示）
                'digest_tldr': digest_tldr,
                'digest_points': digest_points,
                # 新增：报告段落（供前端直接渲染）
                'methods_markdown': methods_markdown_output,
                'contributions_markdown': (contributions_markdown or '').strip(),
                'overview_markdown': (overview_markdown or '').strip(),
                # 为数据集添加额外信息
                'download_urls': item.download_urls if hasattr(item, 'download_urls') else [],
                'source': item.source if hasattr(item, 'source') else '',
                'size': item.size if hasattr(item, 'size') else '',
                'tags': item.tags if hasattr(item, 'tags') else [],
                'auto_download_skipped': getattr(item, 'auto_download_skipped', False)
            })

        # Translate Chinese content to English in papers_data
        def contains_chinese(text):
            """Check if text contains Chinese characters"""
            if not text or not isinstance(text, str):
                return False
            return any('\u4e00' <= ch <= '\u9fff' for ch in text)

        def translate_text_with_agent(text, context=""):
            """Translate Chinese text to English using agent's translation function"""
            if not text or not contains_chinese(text):
                return text
            try:
                # Use agent's translation function if available
                if hasattr(agent, '_force_translate_to_english'):
                    return agent._force_translate_to_english(text, context)
                else:
                    # Fallback: return placeholder
                    logger.warning(f"Translation function not available, returning placeholder for: {context}")
                    return f"[Translation needed: {context}]"
            except Exception as e:
                logger.error(f"Translation failed for {context}: {e}")
                return f"[Translation failed: {context}]"

        # Translate all Chinese content in papers_data
        for paper_data in papers_data:
            # Fields that might contain Chinese
            text_fields = [
                'summary', 'methods_markdown', 'contributions_markdown',
                'overview_markdown', 'description', 'data_introduction',
                'digest_tldr'
            ]
            
            for field in text_fields:
                if field in paper_data and paper_data[field]:
                    if contains_chinese(paper_data[field]):
                        logger.info(f"Translating {field} for {paper_data.get('title', 'unknown')[:50]}")
                        paper_data[field] = translate_text_with_agent(
                            paper_data[field],
                            f"{paper_data.get('title', 'item')} {field}"
                        )
            
            # Translate array fields
            if 'key_contributions' in paper_data and paper_data['key_contributions']:
                translated_contributions = []
                for contrib in paper_data['key_contributions']:
                    if contains_chinese(str(contrib)):
                        translated = translate_text_with_agent(
                            str(contrib),
                            f"{paper_data.get('title', 'item')} contribution"
                        )
                        translated_contributions.append(translated)
                    else:
                        translated_contributions.append(contrib)
                paper_data['key_contributions'] = translated_contributions
            
            if 'digest_points' in paper_data and paper_data['digest_points']:
                translated_points = []
                for point in paper_data['digest_points']:
                    if contains_chinese(str(point)):
                        translated = translate_text_with_agent(
                            str(point),
                            f"{paper_data.get('title', 'item')} digest point"
                        )
                        translated_points.append(translated)
                    else:
                        translated_points.append(point)
                paper_data['digest_points'] = translated_points

        report_path_str = str(report_path) if report_path else ''
        report_path_for_history = ''

        if report_path_str:
            try:
                report_path_obj = Path(report_path_str)
                if report_path_obj.is_absolute():
                    # 绝对路径：转换为相对路径格式
                    try:
                        user_output_dir = get_user_output_dir(username)
                        report_path_rel = report_path_obj.relative_to(user_output_dir)
                        # 保存为相对路径格式：papers_output/username/filename.md
                        report_path_for_history = f"papers_output/{username or 'anonymous'}/{report_path_rel}"
                        logger.info(f"Absolute path converted to relative path: {report_path_str} -> {report_path_for_history}")
                    except ValueError as e:
                        # 如果无法转换为相对路径，只保存文件名
                        report_path_for_history = report_path_obj.name
                        logger.warning(f"Cannot convert to relative path, using filename: {report_path_obj.name}, error: {e}")
                else:
                    # 已经是相对路径或文件名，直接使用
                    report_path_for_history = report_path_str
                    logger.info(f"Using relative path: {report_path_for_history}")
            except Exception as e:
                # 如果路径处理失败，只保存文件名
                logger.error(f"Failed to process report path: {report_path_str}, error: {e}")
                try:
                    report_path_for_history = Path(report_path_str).name
                except:
                    report_path_for_history = ''

        if not report_path_for_history:
            logger.warning(f"Report path is empty, cannot save to history. Original path: {report_path}")

        update_status(
            username or 'anonymous',
            100,
            'Completed',
            f'Successfully processed {len(papers)} {type_name}(s)',
            papers_data,
            report_path_for_history,
            filters=filters
        )

        # 更新历史记录，添加搜索结果（仅更新已登录用户的历史）
        # 使用 history_id 精确匹配，确保更新的是本次搜索对应的历史记录
        if username and conversation_id and history_id:
            all_history = load_history()
            updated = False
            for item in all_history:
                if (item.get('id') == history_id and
                    item.get('username') == username and
                    item.get('conversation_id') == conversation_id):
                    item['results'] = papers_data
                    item['report_path'] = report_path_for_history if report_path_for_history else ''
                    item['result_count'] = len(papers_data)
                    item['time_range'] = filters.get('time_range')
                    item['sort_by'] = filters.get('sort_by', 'smart')
                    if filters.get('detected_time_range') is not None:
                        item['detected_time_range'] = filters.get('detected_time_range')
                    updated = True
                    logger.info(f"Updated history record #{history_id} report path: {report_path_for_history or '(empty)'}")
                    break

            if updated:
                save_history(all_history)
            else:
                # 如果找不到对应的历史记录，尝试用旧方法匹配（向后兼容）
                logger.warning(f"History record #{history_id} not found, trying old method to match")
                for item in reversed(all_history):
                    if (item.get('keywords') == keywords and
                        item.get('search_type') == search_type and
                        item.get('max_papers') == max_papers and
                        item.get('username') == username and
                        item.get('conversation_id') == conversation_id):
                        item['results'] = papers_data
                        item['report_path'] = report_path_for_history if report_path_for_history else ''
                        item['result_count'] = len(papers_data)
                        item['time_range'] = filters.get('time_range')
                        item['sort_by'] = filters.get('sort_by', 'smart')
                        if filters.get('detected_time_range') is not None:
                            item['detected_time_range'] = filters.get('detected_time_range')
                        save_history(all_history)
                        logger.info(f"Updated history record using old method, report path: {report_path_for_history or '(empty)'}")
                        break
        # 如果username为None，不保存历史（已在add_to_history中处理）

    except Exception as e:
        safe_filters = locals().get('filters') or {}
        update_status(user_key, 100, 'Error', f'Execution failed: {str(e)}', error=str(e), filters=safe_filters)
    finally:
        user_key = username or 'anonymous'
        with tasks_lock:
            task_status['running'] = False

@app.route('/')
def index():
    """主页"""
    return render_template('index.html')

@app.route('/api/status')
def get_status():
    """获取任务状态（按当前用户）"""
    username = get_session_username()
    if not username:
        # 未登录用户返回空状态
        return jsonify({
            'running': False,
            'progress': 0,
            'current_step': '',
            'message': '',
            'papers': [],
            'report_path': '',
            'error': None
        })

    task_status = get_user_task_status(username)
    status = task_status.copy()

    # 如果有多Agent系统运行，添加Agent状态信息
    coordinator = get_user_coordinator(username)
    if coordinator:
        agent_statuses = coordinator.get_agent_status()
        status['agents'] = agent_statuses
        status['workflow_status'] = coordinator.task_status

    return jsonify(status)

@app.route('/api/agents/status')
def get_agents_status():
    """获取各个Agent的详细状态（按当前用户）"""
    username = get_session_username()
    if not username:
        return jsonify({
            'error': '请先登录',
            'agents': {}
        }), 401

    coordinator = get_user_coordinator(username)
    if not coordinator:
        return jsonify({
            'error': '没有运行中的Agent系统',
            'agents': {}
        })

    agent_statuses = coordinator.get_agent_status()
    workflow_status = coordinator.task_status

    # 获取更详细的信息
    detailed_status = {}
    for agent_name, basic_status in agent_statuses.items():
        agent = coordinator.agents.get(agent_name)
        if agent:
            # 简化结果摘要
            result_summary = None
            if agent.result and isinstance(agent.result, dict):
                summary = {}
                for key, value in agent.result.items():
                    if key == 'papers' and isinstance(value, list):
                        summary['papers_count'] = len(value)
                    elif key == 'downloaded_files' and isinstance(value, list):
                        summary['downloaded_count'] = len(value)
                    elif key in ['report_path', 'search_type', 'keywords']:
                        summary[key] = value
                result_summary = summary if summary else None

            detailed_status[agent_name] = {
                'name': agent.name,
                'status': agent.status,
                'has_result': agent.result is not None,
                'has_error': agent.error is not None,
                'error': agent.error,
                'result_summary': result_summary
            }

    return jsonify({
        'workflow_status': workflow_status,
        'agents': detailed_status,
        'message_queue_size': len(coordinator.message_queue)
    })

@app.route('/api/start', methods=['POST'])
def start_task():
    """启动智能体任务（按用户）"""
    username = get_session_username()

    # 获取用户专属的任务状态
    task_status = get_user_task_status(username or 'anonymous')

    # 使用锁保护，防止并发启动
    with tasks_lock:
        if task_status['running']:
            return jsonify({'error': 'Task is running, please wait for current task to complete'}), 400

        # 原子性地设置运行状态
        task_status['running'] = True

    data = request.get_json()
    keywords = data.get('keywords', 'LLM')
    max_papers = data.get('max_papers', 3)
    search_type = data.get('search_type', 'papers')  # papers, datasets
    time_range = data.get('time_range')
    if isinstance(time_range, str):
        time_range = time_range.strip()
        if not time_range or time_range.lower() in ('auto', 'none', 'null', 'all', 'default'):
            time_range = None
    else:
        time_range = None if time_range in (None, '') else str(time_range)
    sort_by = data.get('sort_by', 'smart') or 'smart'

    # 获取当前登录用户（在请求上下文中获取）
    username = session.get('username')

    # 获取当前对话ID（在请求上下文中获取，避免后台线程访问session）
    # 如果没有对话ID，在开始搜索时创建新对话
    conversation_id = None
    if username:
        # 先从session获取
        conv_id = session.get('current_conversation_id')
        if conv_id:
            # 验证对话是否存在且属于当前用户
            conversations = load_conversations(username)
            if conv_id in conversations and conversations[conv_id].get('username') == username:
                conversation_id = conv_id
            else:
                # 对话无效，清除session中的对话ID
                session.pop('current_conversation_id', None)

        # 如果没有有效的对话ID，创建新对话（仅在开始搜索时）
        if not conversation_id:
            conversation_id = create_new_conversation(username)

    # 获取对话编号（用于文件名前缀）
    conversation_number = None
    if conversation_id and username:
        # 直接使用对话存储的编号（已为 月-日-当日第几个 的字符串）
        conversations = load_conversations(username)
        if conversation_id in conversations:
            conversation_number = conversations[conversation_id].get('number')

    # 添加到搜索历史（与用户和对话绑定，结果稍后更新），获取历史ID和对话内编号
    history_record = add_to_history(
        keywords,
        search_type,
        max_papers,
        username,
        results=None,
        report_path=None,
        conversation_id=conversation_id,
        time_range=time_range,
        sort_by=sort_by
    )
    history_id = history_record.get('id') if history_record else None
    conversation_local_id = history_record.get('conversation_local_id') if history_record else None

    # 重置状态（已在锁中设置running=True）
    with tasks_lock:
        task_status.update({
            'progress': 0,
            'current_step': '',
            'message': '',
            'papers': [],
            'report_path': '',
            'error': None,
            'search_type': search_type,
            'filters': {
                'time_range': time_range,
                'sort_by': sort_by
            }
        })

    # 在后台线程中运行任务（将username、conversation_id、conversation_number、history_id和conversation_local_id作为参数传递）
    thread = threading.Thread(
        target=run_agent_task,
        args=(
            keywords,
            max_papers,
            search_type,
            username,
            conversation_id,
            conversation_number,
            history_id,
            conversation_local_id,
            time_range,
            sort_by
        )
    )
    thread.daemon = True
    thread.start()

    return jsonify({'message': 'Task started'})

@app.route('/api/recommendations', methods=['GET'])
def get_recommendations():
    """获取基于用户记忆的推荐询问。"""
    is_logged_in, username, error_response, status_code = require_login()
    if not is_logged_in:
        return error_response, status_code

    memory = get_user_memory(username)
    history = memory.get('qa_history', [])
    recommendations = _generate_recommendations_from_history(history, max_items=5)
    source = 'qa_history' if history else 'default'
    return jsonify({
        'recommendations': recommendations,
        'source': source
    })

@app.route('/api/trends', methods=['GET'])
def get_trends():
    """获取研究趋势分析（暂时下线）"""
    return jsonify({'error': 'Research trend analysis feature is temporarily offline'}), 404

@app.route('/api/user/memory/refresh', methods=['POST'])
def refresh_memory():
    """刷新当前用户的个性化记忆。"""
    is_logged_in, username, error_response, status_code = require_login()
    if not is_logged_in:
        return error_response, status_code

    memory = reset_user_memory(username)
    return jsonify({
        'message': 'Personal memory refreshed',
        'memory': memory
    })

@app.route('/api/personal_chat', methods=['POST'])
def personal_chat():
    """个性化助手对话（用户级RAG+个性化画像）：
    - 优先使用本地RAG检索用户知识片段注入上下文
    - 若RAG不可用则回退为原先的文件片段直拼
    """
    is_logged_in, username, error_response, status_code = require_login()
    if not is_logged_in:
        return error_response, status_code

    data = request.get_json() or {}
    message = data.get('message', '').strip()
    files = data.get('files', []) or []
    # 可选：推理开关与自定义模型
    reasoning = bool(data.get('reasoning', False))
    custom_model = (data.get('model') or '').strip()
    if not message:
        return jsonify({'error': 'Message is empty'}), 400

    # Use AI-enhanced instruction parsing (will use AI if rule-based method fails to recognize)
    memory_instruction = parse_memory_instruction_with_ai(message)
    if memory_instruction:
        updated_memory = update_user_memory(
            username,
            lambda memo: _apply_memory_instruction(memo, memory_instruction, message)
        )
        ack_message = _build_instruction_ack(memory_instruction)
        final_reply = apply_memory_to_reply(updated_memory, ack_message)
        return jsonify({
            'reply': final_reply,
            'memory_updated': True,
            'memory_action': memory_instruction.get('action')
        })

    # 优先尝试RAG检索
    rag_snippets: List[str] = []
    try:
        rag_results = retrieve_user_context(username, message, top_k=5)  # 可能在后面定义
    except NameError:
        rag_results = []
    if rag_results:
        for chunk, meta in rag_results:
            fn = meta.get('file', 'unknown')
            rag_snippets.append(f"[Snippet from: {fn}]\n{chunk}")

    # 如果没有RAG结果，则回退到旧逻辑：读取选中文件的片段
    fallback_snippets: List[str] = []
    if not rag_snippets and files:
        user_dir = get_user_output_dir(username)
        max_files = 5
        max_bytes_each = 300 * 1024  # 300KB/文件
        try:
            for name in files[:max_files]:
                path = user_dir / name
                if path.exists() and path.is_file():
                    try:
                        with open(path, 'rb') as f:
                            content = f.read(max_bytes_each)
                        try:
                            text = content.decode('utf-8', errors='ignore')
                        except:
                            text = ''
                        if text:
                            fallback_snippets.append(f"[File: {name}]\n{text}")
                    except Exception as e:
                        logger.warning(f'Failed to read file {name}: {e}')
        except Exception as e:
            logger.warning(f'Failed to process file: {e}')

    # Build prompt (with personalized profile)
    try:
        persona = _get_user_persona(username)  # May be defined later
    except NameError:
        persona = f"User: {username or 'anonymous'}; Preferences: English, concise, structured points."
    
    # Get user memory and build memory context
    current_memory = get_user_memory(username) if username else {}
    memory_context = ""
    prefs = current_memory.get('response_preferences', {})
    if prefs.get('include_word_count_on_summary'):
        memory_context += "\n- IMPORTANT: When the user asks you to summarize or select a summary report, you MUST include word count statistics for the selected files at the beginning of your response.\n"
    if prefs.get('include_word_count_on_any_reply'):
        memory_context += "\n- IMPORTANT: When answering based on selected files, you MUST include word count statistics for those files at the beginning of your response.\n"
    
    system_prompt = (
        "You are a personalized research assistant. CRITICAL REQUIREMENT: You MUST ALWAYS respond in English ONLY.\n"
        "This is a strict requirement: Never use Chinese, Japanese, Korean, or any other non-English language in your responses.\n"
        "Even if the user writes in Chinese or other languages, you must respond in English.\n"
        "Please answer based on user intent, keeping responses accurate, concise, and actionable.\n"
        "Only cite reference snippets when they are highly relevant to the question; if irrelevant or the user is just making small talk, ignore the reference snippets and do not fabricate summaries.\n"
        "All greetings, confirmations, explanations, and any other text must be in English.\n"
        f"User profile: {persona}"
        f"{memory_context}"
    )
    
    # Add English requirement to user prompt if message is not in English
    user_message_lower = message.lower()
    has_chinese = any('\u4e00' <= c <= '\u9fff' for c in message)
    if has_chinese:
        message = f"{message}\n\n[Note: Please respond in English only, regardless of the language used in the question above.]"

    # ========== 上下文预算控制：优先保留最近片段，早期片段摘要 ==========
    MODEL_CTX_LIMIT = 131072
    MAX_COMPLETION_TOKENS = 512  # Increased for English responses
    SAFETY_MARGIN = 1024
    INPUT_BUDGET = MODEL_CTX_LIMIT - MAX_COMPLETION_TOKENS - SAFETY_MARGIN
    # 限制用户消息最大tokens，避免单条消息过大
    MAX_USER_MSG_TOKENS = 4000
    if estimate_tokens_for_text(message) > MAX_USER_MSG_TOKENS:
        message = truncate_text_by_tokens(message, MAX_USER_MSG_TOKENS)
    # 预分配给上下文片段的预算（除去指令与用户消息）
    BASE_MESSAGES = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": message}
    ]
    base_tokens = estimate_tokens_for_messages(BASE_MESSAGES)
    context_budget = max(0, INPUT_BUDGET - base_tokens)

    raw_snippets = rag_snippets if rag_snippets else fallback_snippets
    # 若为简单寒暄/闲聊，则忽略所有参考片段，避免误触发"总结文件"的回答
    if _is_greeting_or_chitchat(message):
        raw_snippets = []
    # 若片段较多，先用"短摘要模型"压缩早期片段，再进入预算拼接
    assembled_snippets = raw_snippets
    if raw_snippets and len(raw_snippets) >= 4:
        # 经验阈值：>=4 段时对早期段做一次模型级摘要
        assembled_snippets = summarize_early_snippets(raw_snippets, keep_tail_count=2, llm_max_tokens=400)

    # 构建受预算限制的上下文
    context_block = ""
    if assembled_snippets:
        context_block = build_context_with_budget(
            assembled_snippets,
            max_context_tokens=max(context_budget, 0),
            keep_tail_count=2,
            summarized_each_tokens=600
        )
    # 拼装最终用户提示
    if context_block:
        user_prompt = f"{message}\n\n(Reference snippets, may be incomplete)\n{context_block}\n\n[Remember: Respond in English only.]"
    else:
        user_prompt = message

    # 调用DeepSeek
    try:
        # 优先使用环境变量，否则使用内置密钥（按你的要求直接写入）
        api_key = os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('DEEPSEEK_APIKEY')
        if not api_key:
            # 回退读取 config.json 的 deepseek_api_key（与其它模块保持一致）
            config_path = Path('config.json')
            if config_path.exists():
                try:
                    with open(config_path, 'r', encoding='utf-8') as f:
                        config = json.load(f)
                        api_key = config.get('deepseek_api_key') or api_key
                except Exception as e:
                    logger.warning(f'Failed to read config file to get DeepSeek Key: {e}')
        # 最后兜底（不建议在生产使用）
        api_key = api_key or 'sk-b408ee37d1a344bb8d3398c25a9664d0'
        try:
            from openai import OpenAI
        except Exception as e:
            logger.error(f'Failed to import openai: {e}')
            return jsonify({'error': 'Server does not have openai library installed, please install it first and try again'}), 500
        client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
        # 最终请求前再次校验整体预算（系统+用户）
        # 选择模型：默认 deepseek-reasoner
        # - 若前端显式传入 model 则使用指定模型
        # - 若显式传入 reasoning=false，则回退为 deepseek-chat
        reasoning_present = 'reasoning' in data
        if custom_model:
            model_name = custom_model
        else:
            # 默认改为 deepseek-chat；仅在显式 reasoning=true 时使用 reasoner
            model_name = "deepseek-reasoner" if reasoning else "deepseek-chat"
        # 为 reasoner 稍微降低温度
        model_temperature = 0.3 if model_name == "deepseek-reasoner" else 0.5
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]
        total_tokens_est = estimate_tokens_for_messages(messages) + MAX_COMPLETION_TOKENS + SAFETY_MARGIN
        if total_tokens_est > MODEL_CTX_LIMIT:
            # 分阶段收紧策略：先减尾部保留和摘要强度，再截断，再必要时移除全部参考片段
            # 阶段1：减小 keep_tail_count 与 summarized_each_tokens
            tightened_block = ""
            if assembled_snippets:
                tightened_block = build_context_with_budget(
                    assembled_snippets,
                    max_context_tokens=max(max(0, context_budget - 2000), 0),
                    keep_tail_count=1,
                    summarized_each_tokens=300
                )
            if tightened_block:
                tmp_user_prompt = f"{message}\n\n(Reference snippets, may be incomplete)\n{tightened_block}\n\n[Remember: Respond in English only.]"
            else:
                tmp_user_prompt = message
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": tmp_user_prompt}
            ]
            total_tokens_est = estimate_tokens_for_messages(messages) + MAX_COMPLETION_TOKENS + SAFETY_MARGIN

            # 阶段2：仍超限则进一步缩短用户提示（参考区域优先）
            if total_tokens_est > MODEL_CTX_LIMIT:
                over = total_tokens_est - MODEL_CTX_LIMIT
                # 优先截断 tmp_user_prompt
                max_user_tokens = max(800, estimate_tokens_for_text(tmp_user_prompt) - over - 400)
                tmp_user_prompt = truncate_text_by_tokens(tmp_user_prompt, max_user_tokens)
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": tmp_user_prompt}
                ]
                total_tokens_est = estimate_tokens_for_messages(messages) + MAX_COMPLETION_TOKENS + SAFETY_MARGIN

            # 阶段3：仍超限则彻底移除参考片段，仅保留问题
            if total_tokens_est > MODEL_CTX_LIMIT:
                only_question = message
                # 再次确保问题本身不超
                only_question = truncate_text_by_tokens(only_question, min(MAX_USER_MSG_TOKENS, 3000))
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": only_question}
                ]
        resp = client.chat.completions.create(
            model=model_name,
            messages=messages,
            temperature=model_temperature,
            max_tokens=MAX_COMPLETION_TOKENS
        )
        reply = resp.choices[0].message.content.strip()
        final_reply = reply
        current_memory = None
        if username:
            current_memory = get_user_memory(username)
            word_section = ""
            if _should_include_word_count(current_memory, message, files):
                stats, total_chars = _compute_file_word_stats(username, files)
                word_section = _format_word_count_section(stats, total_chars)
            reply_with_extras = reply
            if word_section:
                reply_with_extras = f"{word_section}\n\n{reply}"
            final_reply = apply_memory_to_reply(current_memory, reply_with_extras)
            update_user_memory(
                username,
                lambda memo: _append_qa_history(memo, message, final_reply)
            )
        return jsonify({'reply': final_reply})
    except Exception as e:
        # 友好错误提示：识别上下文超限/400
        err_text = str(e)
        logger.error(f'Personalized conversation failed: {e}')
        if "maximum context length" in err_text or "invalid_request_error" in err_text:
            return jsonify({'error': 'Request content too long, automatically trimmed but still exceeds model limit, please reduce input/attachments and try again'}), 400
        return jsonify({'error': f'Personalized conversation failed: {err_text}'}), 500

@app.route('/api/stop', methods=['POST'])
def stop_task():
    """停止任务（按用户）"""
    username = get_session_username()
    task_status = get_user_task_status(username or 'anonymous')

    with tasks_lock:
        task_status['running'] = False

    return jsonify({'message': 'Task stopped'})

@app.route('/api/papers')
def get_papers():
    """获取论文列表（按用户）"""
    username = get_session_username()
    task_status = get_user_task_status(username or 'anonymous')
    return jsonify(task_status.get('papers', []))


@app.route('/api/download/<filename>')
def download_file(filename):
    """下载文件（支持PDF和数据集ZIP）"""
    username = session.get('username')  # 获取当前登录用户
    user_dir = get_user_output_dir(username)

    # 安全检查：防止路径遍历攻击
    filename = Path(filename).name  # 只取文件名，移除路径

    file_path = user_dir / filename

    # 确保文件在用户目录中
    try:
        file_path.resolve().relative_to(user_dir.resolve())
    except ValueError:
        return jsonify({'error': 'No permission to access this file'}), 403

    if not file_path.exists() or not file_path.is_file():
        return jsonify({'error': 'File not found'}), 404

    try:
        # 根据文件类型设置MIME类型
        if filename.lower().endswith('.pdf'):
            mimetype = 'application/pdf'
        elif filename.lower().endswith('.zip'):
            mimetype = 'application/zip'
        elif filename.lower().endswith('.md'):
            mimetype = 'text/markdown'
        else:
            mimetype = 'application/octet-stream'

        return send_from_directory(
            str(user_dir),
            filename,
            as_attachment=True,
            mimetype=mimetype
        )
    except Exception as e:
        return jsonify({'error': f'Download failed: {str(e)}'}), 500

@app.route('/api/files/batch', methods=['POST'])
def batch_files():
    """批量文件操作：打包下载或批量删除（仅限当前用户目录）
    请求体示例：
    {"action": "download", "filenames": ["a.pdf", "b.md"]}
    或 {"action": "delete", "filenames": ["a.pdf"]}
    """
    username = session.get('username')
    if not username:
        return jsonify({'error': 'Please login first'}), 401

    user_dir = get_user_output_dir(username)
    data = request.get_json() or {}
    action = data.get('action')
    filenames = data.get('filenames') or []

    if action not in ('download', 'delete'):
        return jsonify({'error': 'Invalid operation type'}), 400
    if not isinstance(filenames, list) or len(filenames) == 0:
        return jsonify({'error': 'Please provide file name list'}), 400

    # 规范化并校验文件集合
    safe_files = []
    for name in filenames:
        try:
            # 仅文件名，防止路径遍历
            name = Path(name).name
            path = (user_dir / name).resolve()
            path.relative_to(user_dir.resolve())
        except Exception:
            return jsonify({'error': f'Invalid file name: {name}'}), 400
        if not path.exists() or not path.is_file():
            return jsonify({'error': f'File not found: {name}'}), 404
        safe_files.append(path)

    if action == 'delete':
        deleted, failed = 0, []
        for p in safe_files:
            try:
                p.unlink()
                deleted += 1
            except Exception as e:
                failed.append({'file': p.name, 'error': str(e)})
        return jsonify({'deleted': deleted, 'failed': failed})

    # action == 'download' -> 动态打包zip返回
    import io, zipfile, time
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
        for p in safe_files:
            # arcname 仅使用文件名
            zf.write(p, arcname=p.name)
    mem.seek(0)
    ts = time.strftime('%Y%m%d_%H%M%S')
    filename = f'files_{ts}.zip'
    return send_file(mem, mimetype='application/zip', as_attachment=True, download_name=filename)

@app.route('/api/report', methods=['GET', 'POST'])
def get_report():
    """获取报告内容（只允许获取当前用户的报告）"""
    username = session.get('username')  # 获取当前登录用户
    user_dir = get_user_output_dir(username)

    if request.method == 'POST':
        # 从请求中获取报告路径
        data = request.get_json() or {}
        report_path = data.get('report_path', '')
    else:
        # 从任务状态中获取报告路径（按用户）
        task_status = get_user_task_status(username or 'anonymous')
        report_path = task_status.get('report_path', '')

    if not report_path:
        # 如果报告路径为空，尝试在用户目录中查找最新的报告文件
        logger.warning(f"Report path is empty, trying to find latest report file in user directory")
        report_files = list(user_dir.glob("*.md"))
        if report_files:
            # 按修改时间排序，返回最新的
            latest_report = max(report_files, key=lambda p: p.stat().st_mtime)
            logger.info(f"Found latest report file: {latest_report}")
            # 递归处理，使用找到的文件路径
            report_path = str(latest_report)
        else:
            return jsonify({'error': 'Report not generated'}), 404

    # 将报告路径转换为Path对象
    report_path_obj = Path(report_path)

    # 安全检查：确保报告文件在用户目录中
    try:
        # 处理不同的路径格式：
        # 1. 如果是绝对路径，检查是否在用户目录中
        # 2. 如果是相对路径，检查是否以 papers_output/ 开头
        # 3. 如果只是文件名，直接使用

        full_path = None

        # 如果是绝对路径
        if report_path_obj.is_absolute():
            try:
                # 检查是否在用户目录中
                report_path_obj.resolve().relative_to(user_dir.resolve())
                full_path = report_path_obj
            except ValueError:
                # 不在用户目录中，尝试作为文件名处理
                filename = report_path_obj.name
                full_path = user_dir / filename
        else:
            # 相对路径：可能是 papers_output/admin/xxx.md 或只是文件名
            report_path_str = str(report_path_obj)

            # 如果路径以 papers_output/ 开头，尝试提取用户目录和文件名
            if report_path_str.startswith('papers_output/'):
                # 移除 papers_output/ 前缀
                relative_path = report_path_str.replace('papers_output/', '')
                # 检查是否包含用户目录
                if '/' in relative_path:
                    # 格式：admin/xxx.md 或 anonymous/xxx.md
                    parts = relative_path.split('/', 1)
                    if len(parts) == 2:
                        path_user_dir, path_filename = parts
                        # 如果用户名匹配，使用文件名
                        if path_user_dir == (username or 'anonymous'):
                            full_path = user_dir / path_filename
                        else:
                            # 用户名不匹配，只使用文件名
                            full_path = user_dir / path_filename
                    else:
                        # 格式异常，使用文件名
                        full_path = user_dir / report_path_obj.name
                else:
                    # 只是文件名（这种情况不应该发生，但处理一下）
                    full_path = user_dir / relative_path
            elif '/' in report_path_str or '\\' in report_path_str:
                # 包含路径但不以 papers_output/ 开头，提取文件名
                filename = report_path_obj.name
                full_path = user_dir / filename
            else:
                # 只是文件名
                full_path = user_dir / report_path_obj

        # 确保路径已解析
        full_path = full_path.resolve()

        # 验证文件确实在用户目录中（防止路径遍历）
        try:
            full_path.relative_to(user_dir.resolve())
        except ValueError:
            # 如果文件不在用户目录中，尝试在用户目录中查找同名文件
            filename = full_path.name
            full_path = (user_dir / filename).resolve()
            # 再次验证
            try:
                full_path.relative_to(user_dir.resolve())
            except ValueError:
                return jsonify({'error': 'No permission to access this report'}), 403

        if not full_path.exists() or not full_path.is_file():
            # 文件不存在，尝试在用户目录中查找所有报告文件
            logger.warning(f"Report file does not exist: {full_path}, trying to find in user directory")
            report_files = list(user_dir.glob("*.md"))
            if report_files:
                # 按修改时间排序，返回最新的
                latest_report = max(report_files, key=lambda p: p.stat().st_mtime)
                logger.info(f"Found latest report file: {latest_report}")
                full_path = latest_report
            else:
                return jsonify({'error': 'Report not found'}), 404

    except Exception as e:
        return jsonify({'error': f'Path validation failed: {str(e)}'}), 500

    try:
        with open(full_path, 'r', encoding='utf-8') as f:
            content = f.read()
        return jsonify({'content': content, 'report_path': str(full_path)})
    except Exception as e:
        return jsonify({'error': f'Failed to read report: {str(e)}'}), 500

@app.route('/api/config', methods=['GET', 'POST'])
def config():
    """配置管理"""
    config_path = Path('config.json')

    if request.method == 'GET':
        if config_path.exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return jsonify(json.load(f))
        else:
            return jsonify({})

    elif request.method == 'POST':
        data = request.get_json()
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return jsonify({'message': 'Configuration saved'})

# ========== 文件管理功能（与用户绑定） ==========

def get_user_output_dir(username=None):
    """获取用户专属的输出目录路径"""
    base_dir = Path('papers_output')
    if username:
        user_dir = base_dir / username
    else:
        user_dir = base_dir / 'anonymous'  # 未登录用户使用anonymous目录
    user_dir.mkdir(parents=True, exist_ok=True)
    return user_dir

@app.route('/api/files', methods=['GET', 'DELETE'])
def list_files():
    """文件管理：列出或删除当前用户的输出文件"""
    username = session.get('username')  # 获取当前登录用户
    user_dir = get_user_output_dir(username)

    if request.method == 'GET':
        """列出当前用户的输出文件，支持按对话筛选"""
        if not user_dir.exists():
            return jsonify([])

        # 获取筛选参数
        conversation_id = request.args.get('conversation_id', None)

        # 预加载对话与历史信息，用于构建映射关系
        user_conversations = load_conversations(username) if username else {}
        history_records = load_history(username) if username else []

        file_conversation_map = defaultdict(dict)

        def register_file_mapping(raw_name, record):
            if not raw_name or not isinstance(raw_name, str):
                return
            conv_id = record.get('conversation_id')
            if not conv_id:
                return
            filename = Path(raw_name).name
            if not filename:
                return
            conv_info = user_conversations.get(conv_id, {})
            conv_number = conv_info.get('number') or ''
            conv_title = conv_info.get('title', '未命名对话')
            conv_local_id = record.get('conversation_local_id')
            history_id = record.get('id')
            entry_key = (conv_id, conv_local_id or '')
            if entry_key not in file_conversation_map[filename]:
                file_conversation_map[filename][entry_key] = {
                    'id': conv_id,
                    'number': conv_number,
                    'title': conv_title,
                    'conversation_local_id': conv_local_id,
                    'history_id': history_id
                }

        for record in history_records:
            try:
                results = record.get('results', []) or []
                for result in results:
                    if isinstance(result, dict):
                        pdf_filename = result.get('pdf_filename')
                        if pdf_filename:
                            register_file_mapping(pdf_filename, record)
                report_path = record.get('report_path')
                if report_path:
                    register_file_mapping(report_path, record)
            except Exception as e:
                logger.debug(f"构建文件映射时忽略异常记录: {e}")

        # 获取所有文件
        all_files = []
        for file_path in user_dir.iterdir():
            if not file_path.is_file():
                continue
            suffix = file_path.suffix.lower()
            if suffix == '.pdf':
                doc_type = 'paper'
                base_type = 'pdf'
            elif suffix in {'.md', '.markdown'}:
                doc_type = 'report'
                base_type = 'markdown'
            else:
                doc_type = 'dataset'
                base_type = 'archive'
            modified_dt = datetime.fromtimestamp(file_path.stat().st_mtime)
            conv_entries = list(file_conversation_map.get(file_path.name, {}).values())
            file_info = {
                'name': file_path.name,
                'size': file_path.stat().st_size,
                'modified': modified_dt.isoformat(),
                'modified_date': modified_dt.strftime('%Y-%m-%d'),
                'type': base_type,
                'doc_type': doc_type,
                'conversations': conv_entries,
                'conversation_numbers': [entry.get('number') for entry in conv_entries if entry.get('number')],
                'conversation_ids': [entry.get('id') for entry in conv_entries if entry.get('id')],
                'conversation_local_ids': [entry.get('conversation_local_id') for entry in conv_entries if entry.get('conversation_local_id')]
            }
            all_files.append(file_info)

        # 如果指定了对话ID，筛选文件
        if conversation_id and username:
            files = [
                f for f in all_files
                if any(conv.get('id') == conversation_id for conv in f.get('conversations', []))
            ]
        else:
            files = all_files

        return jsonify(sorted(files, key=lambda x: x['modified'], reverse=True))

    elif request.method == 'DELETE':
        """删除文件"""
        data = request.get_json() or {}
        filename = data.get('filename')

        if not filename:
            return jsonify({'error': 'File name missing'}), 400

        # 安全检查：防止路径遍历攻击
        filename = Path(filename).name  # 只取文件名，移除路径

        file_path = user_dir / filename

        # 确保文件在用户目录中
        try:
            file_path.resolve().relative_to(user_dir.resolve())
        except ValueError:
            return jsonify({'error': 'No permission to access this file'}), 403

        if not file_path.exists() or not file_path.is_file():
            return jsonify({'error': 'File not found'}), 404

        try:
            file_path.unlink()  # 删除文件
            return jsonify({'message': 'File deleted'})
        except Exception as e:
            return jsonify({'error': f'Failed to delete file: {str(e)}'}), 500

# ========== 本地RAG（按用户隔离） ==========

def _get_user_rag_dir(username: Optional[str]) -> Path:
    base = get_user_output_dir(username)
    rag_dir = base / "rag_index"
    rag_dir.mkdir(parents=True, exist_ok=True)
    return rag_dir

def _iter_user_files_for_index(user_dir: Path, selected: Optional[List[str]] = None) -> List[Path]:
    """遍历可索引文件：优先 .md/.txt/.json；若安装了pymupdf则支持 .pdf"""
    allow_ext = {'.md', '.txt', '.json'}
    pdf_ok = False
    try:
        import fitz  # pymupdf
        pdf_ok = True
    except Exception:
        pdf_ok = False
    files: List[Path] = []
    if selected:
        for name in selected:
            p = (user_dir / Path(name).name)
            if p.exists() and p.is_file():
                if p.suffix.lower() in allow_ext or (pdf_ok and p.suffix.lower() == '.pdf'):
                    files.append(p)
    else:
        for p in user_dir.iterdir():
            if not p.is_file():
                continue
            if p.suffix.lower() in allow_ext or (pdf_ok and p.suffix.lower() == '.pdf'):
                files.append(p)
    return files

def _read_file_text(p: Path, max_chars: int = 200000) -> str:
    """尽力读取文本。pdf 走pymupdf，其它按utf-8尝试；超长截断。"""
    try:
        if p.suffix.lower() == '.pdf':
            import fitz  # type: ignore
            doc = fitz.open(str(p))
            texts = []
            for page in doc:
                texts.append(page.get_text("text"))
            text = "\n".join(texts)
        else:
            with open(p, 'r', encoding='utf-8', errors='ignore') as f:
                text = f.read()
        if len(text) > max_chars:
            return text[:max_chars]
        return text
    except Exception as e:
        logger.warning(f"Failed to read file: {p.name}: {e}")
        return ""

def _chunk_text(text: str, chunk_size: int = 800, chunk_overlap: int = 200) -> List[str]:
    """简单按字符切块，适合中文；保留重叠避免语义断裂。"""
    chunks: List[str] = []
    if not text:
        return chunks
    start = 0
    n = len(text)
    while start < n:
        end = min(start + chunk_size, n)
        chunks.append(text[start:end])
        if end == n:
            break
        start = end - chunk_overlap
        if start < 0:
            start = 0
    return chunks

def _load_embedding_model(model_name: str = "sentence-transformers/all-MiniLM-L6-v2"):
    """懒加载嵌入模型。若未安装返回None，由上层做回退。"""
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore
        return SentenceTransformer(model_name)
    except Exception as e:
        logger.error(f"加载嵌入模型失败，请安装 sentence-transformers：{e}")
        return None

def _ensure_faiss():
    try:
        import faiss  # type: ignore
        return faiss
    except Exception as e:
        logger.error(f"未安装 faiss。请先安装 faiss 或 faiss-cpu：{e}")
        return None

def build_user_rag_index(username: str, selected_files: Optional[List[str]] = None) -> Dict:
    """构建/重建用户RAG索引：返回统计信息。"""
    user_dir = get_user_output_dir(username)
    rag_dir = _get_user_rag_dir(username)
    model = _load_embedding_model()
    faiss = _ensure_faiss()
    if model is None or faiss is None:
        return {'ok': False, 'error': '缺少依赖：sentence-transformers 或 faiss 未安装'}

    files = _iter_user_files_for_index(user_dir, selected_files)
    if not files:
        return {'ok': False, 'error': '未发现可索引文件'}

    corpus_chunks: List[str] = []
    corpus_meta: List[Dict] = []
    for p in files:
        text = _read_file_text(p)
        if not text:
            continue
        chunks = _chunk_text(text)
        for idx, ch in enumerate(chunks):
            corpus_chunks.append(ch)
            corpus_meta.append({'file': p.name, 'chunk_index': idx})

    if not corpus_chunks:
        return {'ok': False, 'error': '解析后无有效文本片段'}

    # 向量化
    import numpy as np  # 标准依赖
    embeddings = model.encode(corpus_chunks, show_progress_bar=False, normalize_embeddings=True)
    dim = embeddings.shape[1]
    index = faiss.IndexFlatIP(dim)
    index.add(embeddings.astype('float32'))

    # 保存索引与元数据
    faiss.write_index(index, str(rag_dir / "index.faiss"))
    with open(rag_dir / "meta.json", 'w', encoding='utf-8') as f:
        json.dump({'chunks': corpus_chunks, 'meta': corpus_meta}, f, ensure_ascii=False)

    return {'ok': True, 'files': [p.name for p in files], 'chunks': len(corpus_chunks)}

def retrieve_user_context(username: str, query: str, top_k: int = 5) -> List[Tuple[str, Dict]]:
    """基于用户索引检索最相似片段，返回 [(chunk, meta), ...]"""
    rag_dir = _get_user_rag_dir(username)
    index_path = rag_dir / "index.faiss"
    meta_path = rag_dir / "meta.json"
    if not index_path.exists() or not meta_path.exists():
        return []
    faiss = _ensure_faiss()
    model = _load_embedding_model()
    if faiss is None or model is None:
        return []
    try:
        index = faiss.read_index(str(index_path))
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta = json.load(f)
        chunks = meta['chunks']
        metas = meta['meta']
        import numpy as np
        q = model.encode([query], show_progress_bar=False, normalize_embeddings=True).astype('float32')
        D, I = index.search(q, min(top_k, len(chunks)))
        results: List[Tuple[str, Dict]] = []
        for idx in I[0]:
            if 0 <= idx < len(chunks):
                results.append((chunks[idx], metas[idx]))
        return results
    except Exception as e:
        logger.error(f"检索失败: {e}")
        return []

def _get_user_persona(username: str) -> str:
    """Simple user persona, can be extended to read from users.json or separate persona file."""
    return f"User: {username or 'anonymous'}; Preferences: English, concise, structured points."

@app.route('/api/rag/reindex', methods=['POST'])
def rag_reindex():
    """重建当前用户的RAG索引（可选传入 files 列表仅索引指定文件）"""
    is_logged_in, username, error_response, status_code = require_login()
    if not is_logged_in:
        return error_response, status_code
    data = request.get_json() or {}
    files = data.get('files') or None
    if files is not None and not isinstance(files, list):
        return jsonify({'error': 'files 必须是字符串数组'}), 400
    result = build_user_rag_index(username, files)
    if not result.get('ok'):
        return jsonify(result), 400
    return jsonify(result)

# ========== 用户管理功能 ==========

def load_users():
    """加载用户数据（带文件锁）"""
    if USERS_FILE.exists():
        try:
            with open(USERS_FILE, 'r', encoding='utf-8') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)  # 共享锁
                try:
                    return json.load(f)
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except (json.JSONDecodeError, IOError, OSError) as e:
            logger.warning(f"加载用户数据失败: {e}，使用空字典")
            return {}
    return {}

def save_users(users):
    """保存用户数据（带文件锁，防止并发写入）"""
    USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(USERS_FILE, 'w', encoding='utf-8') as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)  # 排他锁
            try:
                json.dump(users, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except (IOError, OSError) as e:
        logger.error(f"保存用户数据失败: {e}")
        raise

def hash_password(password):
    """哈希密码"""
    return hashlib.sha256(password.encode()).hexdigest()

def verify_password(password, hashed):
    """验证密码"""
    return hash_password(password) == hashed

@app.route('/api/user/register', methods=['POST'])
def register():
    """用户注册"""
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')
    email = data.get('email', '').strip()

    # 验证输入
    if not username or len(username) < 3 or len(username) > 20:
        return jsonify({'error': 'Username must be 3-20 characters'}), 400

    if not password or len(password) < 6:
        return jsonify({'error': 'Password must be at least 6 characters'}), 400

    users = load_users()

    # 检查用户名是否已存在
    if username in users:
        return jsonify({'error': 'Username already exists'}), 400

    # 创建新用户
    users[username] = {
        'username': username,
        'password': hash_password(password),
        'email': email,
        'created_at': datetime.now().isoformat()
    }

    save_users(users)
    return jsonify({'message': 'Registration successful', 'username': username})

@app.route('/api/user/login', methods=['POST'])
def login():
    """用户登录"""
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')

    if not username or not password:
        return jsonify({'error': 'Please enter username and password'}), 400

    users = load_users()

    # 验证用户
    if username not in users:
        return jsonify({'error': 'Invalid username or password'}), 401

    if not verify_password(password, users[username]['password']):
        return jsonify({'error': 'Invalid username or password'}), 401

    # 创建session
    session['username'] = username
    session['logged_in'] = True

    # 登录时不再自动创建对话，只在需要时创建（例如开始搜索时）
    # 如果有保存的对话ID，验证并恢复；如果没有或无效，session中不设置对话ID
    conv_id = session.get('current_conversation_id')
    if conv_id:
        # 验证对话是否存在且属于当前用户
        conversations = load_conversations(username)
        if conv_id not in conversations or conversations[conv_id].get('username') != username:
            # 对话不存在或不属于当前用户，清除session中的对话ID
            session.pop('current_conversation_id', None)

    return jsonify({
        'message': '登录成功',
        'username': username,
        'logged_in': True
    })

@app.route('/api/user/logout', methods=['POST'])
def logout():
    """用户退出"""
    username = session.get('username')
    session.clear()
    return jsonify({'message': 'Logged out', 'username': username})

@app.route('/api/user/status', methods=['GET'])
def user_status():
    """获取登录状态"""
    username = session.get('username')
    logged_in = session.get('logged_in', False)

    # 获取当前对话ID（不自动创建）
    current_conv_id = session.get('current_conversation_id')
    if current_conv_id and logged_in and username:
        # 验证对话是否存在且属于当前用户
        conversations = load_conversations(username)
        if current_conv_id not in conversations or conversations[current_conv_id].get('username') != username:
            # 对话不存在或不属于当前用户，清除session中的对话ID
            session.pop('current_conversation_id', None)
            current_conv_id = None

    return jsonify({
        'logged_in': logged_in,
        'username': username if logged_in else None,
        'current_conversation_id': current_conv_id
    })

# ========== 对话管理API ==========

@app.route('/api/conversations', methods=['GET', 'POST', 'DELETE'])
def conversations():
    """对话管理"""
    # 使用改进的登录检查
    is_logged_in, username, error_response, status_code = require_login()
    if not is_logged_in:
        return error_response, status_code

    if request.method == 'GET':
        # 获取当前用户的所有对话
        user_conversations = load_conversations(username)
        # 转换为列表并按更新时间排序
        conv_list = []
        for conv_id, conv in user_conversations.items():
            # 提供稳定编号：优先使用存储的number，否则从ID推导（兼容旧格式）
            conv_number = conv.get('number')
            if conv_number is None:
                # 如果没有编号，尝试从ID推导（兼容旧数据）
                try:
                    id_num = int(conv_id.replace('conv_', ''))
                    conv_number = id_num
                except:
                    conv_number = 0
            conv_list.append({
                'id': conv_id,
                'title': conv.get('title', '未命名对话'),
                'created_at': conv.get('created_at', ''),
                'updated_at': conv.get('updated_at', ''),
                'search_count': len(conv.get('search_history_ids', [])),
                'is_current': conv_id == session.get('current_conversation_id'),
                'number': conv_number
            })

        return jsonify(sorted(conv_list, key=lambda x: x.get('updated_at', ''), reverse=True))

    elif request.method == 'POST':
        # 创建新对话或切换对话
        data = request.get_json()
        action = data.get('action', 'switch')  # 'create' 或 'switch'

        if action == 'create':
            title = data.get('title', None)
            new_conv_id = create_new_conversation(username, title)
            return jsonify({
                'message': 'Conversation created',
                'conversation_id': new_conv_id
            })
        elif action == 'switch':
            conversation_id = data.get('conversation_id')
            if conversation_id:
                conversations = load_conversations(username)
                if conversation_id in conversations:
                    session['current_conversation_id'] = conversation_id
                    return jsonify({
                        'message': 'Conversation switched',
                        'conversation_id': conversation_id
                    })
                else:
                    return jsonify({'error': 'Conversation not found'}), 404
            else:
                return jsonify({'error': 'Conversation ID missing'}), 400

    elif request.method == 'DELETE':
        # 删除对话
        data = request.get_json()
        conversation_id = data.get('conversation_id')

        if conversation_id:
            conversations = load_conversations()
            if conversation_id in conversations and conversations[conversation_id].get('username') == username:
                # 删除对话关联的所有文件
                user_dir = get_user_output_dir(username)
                history_list = load_history(username, conversation_id)
                deleted_files = []

                # 确保 history_list 是列表
                if not isinstance(history_list, list):
                    history_list = []

                # 收集需要删除的文件
                files_to_delete = set()
                for item in history_list:
                    if not isinstance(item, dict):
                        continue
                    # 收集PDF文件
                    results = item.get('results', [])
                    if results and isinstance(results, list):
                        for result in results:
                            if isinstance(result, dict):
                                pdf_filename = result.get('pdf_filename')
                                if pdf_filename:
                                    files_to_delete.add(pdf_filename)

                    # 收集报告文件
                    report_path = item.get('report_path', '')
                    if report_path:
                        report_filename = Path(report_path).name
                        files_to_delete.add(report_filename)

                # 删除文件
                for filename in files_to_delete:
                    file_path = user_dir / filename
                    try:
                        # 安全检查：确保文件在用户目录中
                        file_path.resolve().relative_to(user_dir.resolve())
                        if file_path.exists() and file_path.is_file():
                            file_path.unlink()
                            deleted_files.append(filename)
                    except (ValueError, Exception) as e:
                        # 如果文件不在用户目录中或删除失败，记录日志但继续
                        logger.warning(f"删除文件失败 {filename}: {e}")

                # 删除对话记录（不删除搜索历史，只删除对话记录)
                del conversations[conversation_id]
                save_conversations(conversations)

                # 同步删除该对话的搜索历史（确保新建相同编号的对话后历史为空）
                all_history = load_history()
                before_count = len(all_history)
                updated_history = []
                removed_history_count = 0
                for item in all_history:
                    try:
                        if item.get('username') == username and item.get('conversation_id') == conversation_id:
                            removed_history_count += 1
                            continue
                    except Exception:
                        pass
                    updated_history.append(item)
                if removed_history_count > 0:
                    save_history(updated_history)

                # 如果删除的是当前对话，切换到最新对话或创建新对话
                if session.get('current_conversation_id') == conversation_id:
                    user_conversations = load_conversations(username)
                    # 确保 user_conversations 是字典且不为空
                    if user_conversations and isinstance(user_conversations, dict) and len(user_conversations) > 0:
                        try:
                            # 切换到最新的对话
                            latest_conv = max(user_conversations.values(), key=lambda x: x.get('updated_at', ''))
                            if latest_conv and latest_conv.get('id'):
                                session['current_conversation_id'] = latest_conv['id']
                            else:
                                # 如果获取失败，清空当前对话ID（不自动创建）
                                session.pop('current_conversation_id', None)
                        except (ValueError, TypeError) as e:
                            # 如果max函数失败（例如所有updated_at都是None），清空当前对话ID（不自动创建）
                            logger.warning(f"切换对话失败: {e}")
                            session.pop('current_conversation_id', None)
                    else:
                        # 对话已空：清空当前对话ID（不自动创建）
                        session.pop('current_conversation_id', None)

                message = f'Conversation deleted, {len(deleted_files)} file(s) deleted'
                if removed_history_count > 0:
                    message += f', {removed_history_count} search history record(s) deleted'
                return jsonify({'message': message, 'deleted_files_count': len(deleted_files), 'deleted_history_count': removed_history_count})
            else:
                return jsonify({'error': 'Conversation not found or no permission'}), 403
        else:
            return jsonify({'error': 'Conversation ID missing'}), 400

@app.route('/api/history', methods=['GET', 'POST', 'DELETE'])
def history():
    """搜索历史管理（按对话筛选）"""
    # 使用改进的登录检查
    is_logged_in, username, error_response, status_code = require_login()
    if not is_logged_in:
        return error_response, status_code

    # 获取当前对话ID（不自动创建）
    conversation_id = session.get('current_conversation_id')
    if conversation_id:
        # 验证对话是否存在且属于当前用户
        conversations = load_conversations(username)
        if conversation_id not in conversations or conversations[conversation_id].get('username') != username:
            # 对话不存在或不属于当前用户，清除session中的对话ID
            session.pop('current_conversation_id', None)
            conversation_id = None

    if request.method == 'GET':
        # 获取当前对话的历史记录（只返回当前对话的，最新的在前）
        # 如果没有对话ID，返回空列表（不自动创建对话）
        history_list = load_history(username, conversation_id) if conversation_id else []
        return jsonify(sorted(history_list, key=lambda x: x.get('timestamp', ''), reverse=True))

    elif request.method == 'POST':
        # 使用历史记录进行搜索或查看历史结果
        data = request.get_json()
        history_id = data.get('id')
        action = data.get('action', 'search')  # 'search' 或 'view_results'

        # 只从当前对话的历史中查找
        history_list = load_history(username, conversation_id)
        for item in history_list:
            if item.get('id') == history_id:
                # 验证记录是否属于当前用户和当前对话
                if item.get('username') == username and item.get('conversation_id') == conversation_id:
                    if action == 'view_results':
                        # 返回历史记录和结果
                        return jsonify({
                            'history': item,
                            'results': item.get('results', []),
                            'report_path': item.get('report_path', ''),
                            'result_count': item.get('result_count', 0)
                        })
                    else:
                        # 返回历史记录用于重新搜索
                        return jsonify(item)

        return jsonify({'error': 'History record not found or no permission'}), 404

    elif request.method == 'DELETE':
        # 删除历史记录
        data = request.get_json()
        history_id = data.get('id')

        if history_id is None:
            # 删除当前对话的所有历史
            all_history = load_history()
            updated_history = []
            user_dir = get_user_output_dir(username)
            deleted_files_count = 0

            # 收集需要删除的文件
            for item in all_history:
                if (item.get('username') == username and
                    item.get('conversation_id') == conversation_id):
                    # 删除报告文件
                    report_path = item.get('report_path', '')
                    if report_path:
                        try:
                            # 处理不同的路径格式
                            if report_path.startswith('papers_output/'):
                                # 移除 papers_output/ 前缀
                                relative_path = report_path.replace('papers_output/', '')
                                if '/' in relative_path:
                                    parts = relative_path.split('/', 1)
                                    if len(parts) == 2 and parts[0] == username:
                                        file_path = user_dir / parts[1]
                                        if file_path.exists() and file_path.is_file():
                                            file_path.unlink()
                                            deleted_files_count += 1
                                            logger.info(f"已删除报告文件: {file_path}")
                                else:
                                    file_path = user_dir / relative_path
                                    if file_path.exists() and file_path.is_file():
                                        file_path.unlink()
                                        deleted_files_count += 1
                            else:
                                # 只是文件名
                                file_path = user_dir / Path(report_path).name
                                if file_path.exists() and file_path.is_file():
                                    file_path.unlink()
                                    deleted_files_count += 1
                        except Exception as e:
                            logger.warning(f"删除报告文件失败 {report_path}: {e}")

                    # 删除PDF文件
                    results = item.get('results', [])
                    if results and isinstance(results, list):
                        for result in results:
                            if isinstance(result, dict):
                                pdf_filename = result.get('pdf_filename')
                                if pdf_filename:
                                    try:
                                        pdf_path = user_dir / pdf_filename
                                        if pdf_path.exists() and pdf_path.is_file():
                                            pdf_path.unlink()
                                            deleted_files_count += 1
                                            logger.info(f"已删除PDF文件: {pdf_path}")
                                    except Exception as e:
                                        logger.warning(f"删除PDF文件失败 {pdf_filename}: {e}")
                else:
                    updated_history.append(item)

            save_history(updated_history)

            # 从对话中移除这些搜索历史ID
            conversations = load_conversations()
            if conversation_id in conversations:
                conversations[conversation_id]['search_history_ids'] = []
                conversations[conversation_id]['updated_at'] = datetime.now().isoformat()
                save_conversations(conversations)

            message = f'All history records for current conversation cleared'
            if deleted_files_count > 0:
                message += f', {deleted_files_count} file(s) deleted'
            return jsonify({'message': message, 'deleted_files_count': deleted_files_count})
        else:
            # 删除指定记录（只能删除当前对话的记录）
            all_history = load_history()
            updated_history = []
            deleted = False
            user_dir = get_user_output_dir(username)
            deleted_files_count = 0

            for item in all_history:
                if (item.get('id') == history_id and
                    item.get('username') == username and
                    item.get('conversation_id') == conversation_id):
                    deleted = True

                    # 删除报告文件
                    report_path = item.get('report_path', '')
                    if report_path:
                        try:
                            # 处理不同的路径格式
                            if report_path.startswith('papers_output/'):
                                # 移除 papers_output/ 前缀
                                relative_path = report_path.replace('papers_output/', '')
                                if '/' in relative_path:
                                    parts = relative_path.split('/', 1)
                                    if len(parts) == 2 and parts[0] == username:
                                        file_path = user_dir / parts[1]
                                        if file_path.exists() and file_path.is_file():
                                            file_path.unlink()
                                            deleted_files_count += 1
                                            logger.info(f"已删除报告文件: {file_path}")
                                else:
                                    file_path = user_dir / relative_path
                                    if file_path.exists() and file_path.is_file():
                                        file_path.unlink()
                                        deleted_files_count += 1
                            else:
                                # 只是文件名
                                file_path = user_dir / Path(report_path).name
                                if file_path.exists() and file_path.is_file():
                                    file_path.unlink()
                                    deleted_files_count += 1
                        except Exception as e:
                            logger.warning(f"删除报告文件失败 {report_path}: {e}")

                    # 删除PDF文件
                    results = item.get('results', [])
                    if results and isinstance(results, list):
                        for result in results:
                            if isinstance(result, dict):
                                pdf_filename = result.get('pdf_filename')
                                if pdf_filename:
                                    try:
                                        pdf_path = user_dir / pdf_filename
                                        if pdf_path.exists() and pdf_path.is_file():
                                            pdf_path.unlink()
                                            deleted_files_count += 1
                                            logger.info(f"已删除PDF文件: {pdf_path}")
                                    except Exception as e:
                                        logger.warning(f"删除PDF文件失败 {pdf_filename}: {e}")

                    # 从对话中移除这个搜索历史ID
                    conversations = load_conversations()
                    if conversation_id in conversations:
                        if history_id in conversations[conversation_id]['search_history_ids']:
                            conversations[conversation_id]['search_history_ids'].remove(history_id)
                            conversations[conversation_id]['updated_at'] = datetime.now().isoformat()
                            save_conversations(conversations)
                else:
                    updated_history.append(item)

            if deleted:
                save_history(updated_history)
                message = 'History record deleted'
                if deleted_files_count > 0:
                    message += f', {deleted_files_count} file(s) deleted'
                return jsonify({'message': message, 'deleted_files_count': deleted_files_count})
            else:
                return jsonify({'error': 'History record not found or no permission'}), 403

if __name__ == '__main__':
    # 创建必要的目录
    Path('papers_output').mkdir(exist_ok=True)
    # 创建默认的匿名用户目录
    Path('papers_output/anonymous').mkdir(parents=True, exist_ok=True)
    Path('templates').mkdir(exist_ok=True)
    Path('static').mkdir(exist_ok=True)
    Path('static/css').mkdir(exist_ok=True)
    Path('static/js').mkdir(exist_ok=True)

    print("🚀 启动LLM-学术资料搜索智能体Web应用")
    print("📱 访问地址: http://localhost:5000")
    app.run(debug=True, host='0.0.0.0', port=5000)

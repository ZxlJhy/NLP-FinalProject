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
from datetime import datetime
from pathlib import Path

import requests
from flask import Flask, render_template, request, jsonify, send_file, send_from_directory, session
from flask_cors import CORS
from llm_paper_agent import LLMPaperAgent
from multi_agent_system import CoordinatorAgent, RecommendationAgent, TrendAnalysisAgent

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
                'error': None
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
        return False, None, jsonify({'error': '请先登录', 'session_expired': True}), 401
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

def add_to_history(keywords, search_type, max_papers, username=None, results=None, report_path=None, conversation_id=None):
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
        if (item.get('keywords') == keywords and
            item.get('search_type') == search_type and
            item.get('max_papers') == max_papers and
            item.get('conversation_id') == conversation_id):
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

def update_status(username, progress, step, message, papers=None, report_path='', error=None):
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

def run_agent_task(keywords, max_papers=3, search_type='papers', username=None, conversation_id=None, conversation_number=None, history_id=None, conversation_local_id=None):
    """在后台线程中运行多Agent协作任务（按用户隔离）"""
    # 获取用户专属的任务状态
    task_status = get_user_task_status(username or 'anonymous')

    try:
        update_status(username or 'anonymous', 0, '初始化', '正在初始化多Agent系统...')

        # 加载配置
        config_path = Path('config.json')
        if config_path.exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            api_key = config.get('deepseek_api_key', 'sk-b408ee37d1a344bb8d3398c25a9664d0')
            serpapi_key = config.get('serpapi_key', None)
        else:
            api_key = 'sk-b408ee37d1a344bb8d3398c25a9664d0'
            serpapi_key = None

        # 从配置读取并发设置
        max_workers_download = config.get('max_workers_download', 3)
        max_workers_analysis = config.get('max_workers_analysis', 2)

        # 获取用户专属的输出目录
        user_output_dir = get_user_output_dir(username)

        # 创建协调Agent（传入并发配置、用户输出目录、用户名、对话编号、历史ID和对话内编号）
        coordinator = CoordinatorAgent(
            api_key,
            serpapi_key,
            max_workers_download=max_workers_download,
            max_workers_analysis=max_workers_analysis,
            output_dir=user_output_dir,
            username=username,
            conversation_number=conversation_number,
            history_id=history_id,
            conversation_local_id=conversation_local_id
        )
        # 保存用户的coordinator引用
        user_key = username or 'anonymous'
        with tasks_lock:
            user_coordinators[user_key] = coordinator

        # 设置状态更新回调
        def status_callback(progress, agent_name, message):
            """状态更新回调函数"""
            # 转换Agent名称为中文
            agent_names = {
                'SearchAgent': '搜索',
                'DownloadAgent': '下载',
                'AnalysisAgent': '分析',
                'ReportAgent': '报告',
                'Coordinator': '协调'
            }
            step_name = agent_names.get(agent_name, agent_name)
            update_status(username or 'anonymous', progress, step_name, message)

        coordinator.set_status_callback(status_callback)

        # 执行多Agent工作流程
        result = coordinator.execute_workflow(keywords, max_papers, search_type)

        if result.get('error'):
            update_status(username or 'anonymous', 100, '完成', result['error'], error=result['error'])
            return

        # 准备数据用于前端显示
        papers = result.get('papers', [])
        report_path = result.get('report_path', '')

        # 确保报告路径是字符串类型
        if report_path and not isinstance(report_path, str):
            report_path = str(report_path)

        logger.info(f"任务完成，报告路径: {report_path}, 论文数量: {len(papers)}")

        type_names = {
            'papers': '论文',
            'datasets': '数据集'
        }
        type_name = type_names.get(search_type, '论文')

        papers_data = []
        # 创建临时Agent用于文件名处理（使用用户目录）
        from llm_paper_agent import LLMPaperAgent
        temp_agent = LLMPaperAgent('temp', None, output_dir=user_output_dir,
                                   username=username, conversation_number=conversation_number,
                                   conversation_local_id=conversation_local_id)

        # 生成文件前缀（格式：用户名-对话(对话编号)-搜索(搜索编号)-）
        # 生成文件前缀（格式：用户名-对话(对话编号)-搜索(搜索编号)-）
        prefix = ""
        if username and conversation_number:
            prefix = f"{username}-对话{conversation_number}-"
        if conversation_local_id:
            prefix = f"{prefix}搜索{conversation_local_id}-"

        for i, item in enumerate(papers):
            # 根据搜索类型决定使用哪个属性
            if search_type == 'papers':
                # 处理论文对象
                title = item.title
                authors = item.authors[:3] if item.authors else []
                summary = (item.summary[:200] + '...' if len(
                    item.summary) > 200 else item.summary) if item.summary else item.abstract[:200] + '...' if len(
                    item.abstract) > 200 else item.abstract
                pdf_filename = f"{prefix}paper_{i + 1}_{temp_agent._sanitize_filename(title)}.pdf"
                data_introduction = item.data_introduction if hasattr(item, 'data_introduction') else ''
            else:
                # 处理数据集对象 - 关键修复！
                title = item.name  # 数据集使用name属性
                authors = []  # 数据集没有作者
                summary = item.description[:200] + '...' if len(
                    item.description) > 200 else item.description if item.description else '暂无描述'

                # 修复：为数据集设置正确的ZIP文件名
                # 首先尝试从原始对象获取文件名
                if hasattr(item, 'pdf_filename') and item.pdf_filename:
                    pdf_filename = item.pdf_filename
                elif isinstance(item, dict) and item.get('pdf_filename'):
                    pdf_filename = item['pdf_filename']
                else:
                    # 如果原始对象没有，根据命名规则生成
                    pdf_filename = f"{prefix}dataset_{i + 1}_{temp_agent._sanitize_filename(title)}.zip"

                data_introduction = item.description if hasattr(item, 'description') else ''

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
                # 为数据集添加额外信息
                'download_urls': item.download_urls if hasattr(item, 'download_urls') else [],
                'source': item.source if hasattr(item, 'source') else '',
                'size': item.size if hasattr(item, 'size') else '',
                'tags': item.tags if hasattr(item, 'tags') else []
            })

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
                        logger.info(f"绝对路径转换为相对路径: {report_path_str} -> {report_path_for_history}")
                    except ValueError as e:
                        # 如果无法转换为相对路径，只保存文件名
                        report_path_for_history = report_path_obj.name
                        logger.warning(f"无法转换为相对路径，使用文件名: {report_path_obj.name}, 错误: {e}")
                else:
                    # 已经是相对路径或文件名，直接使用
                    report_path_for_history = report_path_str
                    logger.info(f"使用相对路径: {report_path_for_history}")
            except Exception as e:
                # 如果路径处理失败，只保存文件名
                logger.error(f"处理报告路径失败: {report_path_str}, 错误: {e}")
                try:
                    report_path_for_history = Path(report_path_str).name
                except:
                    report_path_for_history = ''

        if not report_path_for_history:
            logger.warning(f"报告路径为空，无法保存到历史记录。原始路径: {report_path}")

        update_status(username or 'anonymous', 100, '完成', f'成功处理 {len(papers)} 个{type_name}', papers_data, report_path_for_history)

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
                    updated = True
                    logger.info(f"已更新历史记录 #{history_id} 的报告路径: {report_path_for_history or '(空)'}")
                    break

            if updated:
                save_history(all_history)
            else:
                # 如果找不到对应的历史记录，尝试用旧方法匹配（向后兼容）
                logger.warning(f"未找到历史记录 #{history_id}，尝试使用旧方法匹配")
                for item in reversed(all_history):
                    if (item.get('keywords') == keywords and
                        item.get('search_type') == search_type and
                        item.get('max_papers') == max_papers and
                        item.get('username') == username and
                        item.get('conversation_id') == conversation_id):
                        item['results'] = papers_data
                        item['report_path'] = report_path_for_history if report_path_for_history else ''
                        item['result_count'] = len(papers_data)
                        save_history(all_history)
                        logger.info(f"使用旧方法更新历史记录，报告路径: {report_path_for_history or '(空)'}")
                        break
        # 如果username为None，不保存历史（已在add_to_history中处理）

    except Exception as e:
        update_status(username or 'anonymous', 100, '错误', f'执行失败: {str(e)}', error=str(e))
    finally:
        user_key = username or 'anonymous'
        with tasks_lock:
            task_status['running'] = False
            # 任务完成后清除coordinator引用
            if user_key in user_coordinators:
                del user_coordinators[user_key]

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
            return jsonify({'error': '任务正在运行中，请等待当前任务完成'}), 400

        # 原子性地设置运行状态
        task_status['running'] = True

    data = request.get_json()
    keywords = data.get('keywords', 'LLM reasoning optimization inference acceleration')
    max_papers = data.get('max_papers', 3)
    search_type = data.get('search_type', 'papers')  # papers, datasets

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
        conversations = load_conversations(username)
        # 找到对话在列表中的位置（倒序编号）
        conv_list = sorted(conversations.items(), key=lambda x: x[1].get('updated_at', ''), reverse=True)
        for idx, (conv_id, conv) in enumerate(conv_list):
            if conv_id == conversation_id:
                conversation_number = len(conv_list) - idx  # 倒序编号，最新的为1
                break

    # 添加到搜索历史（与用户和对话绑定，结果稍后更新），获取历史ID和对话内编号
    history_record = add_to_history(keywords, search_type, max_papers, username, results=None, report_path=None, conversation_id=conversation_id)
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
            'search_type': search_type
        })

    # 在后台线程中运行任务（将username、conversation_id、conversation_number、history_id和conversation_local_id作为参数传递）
    thread = threading.Thread(target=run_agent_task, args=(keywords, max_papers, search_type, username, conversation_id, conversation_number, history_id, conversation_local_id))
    thread.daemon = True
    thread.start()

    return jsonify({'message': '任务已启动'})

@app.route('/api/recommendations', methods=['GET'])
def get_recommendations():
    """获取个性化推荐（暂时下线）"""
    return jsonify({'error': '个性化推荐功能已暂时下线'}), 404

@app.route('/api/trends', methods=['GET'])
def get_trends():
    """获取研究趋势分析（暂时下线）"""
    return jsonify({'error': '研究趋势分析功能已暂时下线'}), 404

@app.route('/api/stop', methods=['POST'])
def stop_task():
    """停止任务（按用户）"""
    username = get_session_username()
    task_status = get_user_task_status(username or 'anonymous')

    with tasks_lock:
        task_status['running'] = False

    return jsonify({'message': '任务已停止'})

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
        return jsonify({'error': '无权访问此文件'}), 403

    if not file_path.exists() or not file_path.is_file():
        return jsonify({'error': '文件未找到'}), 404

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
        return jsonify({'error': f'下载失败: {str(e)}'}), 500

@app.route('/api/files/batch', methods=['POST'])
def batch_files():
    """批量文件操作：打包下载或批量删除（仅限当前用户目录）
    请求体示例：
    {"action": "download", "filenames": ["a.pdf", "b.md"]}
    或 {"action": "delete", "filenames": ["a.pdf"]}
    """
    username = session.get('username')
    if not username:
        return jsonify({'error': '请先登录'}), 401

    user_dir = get_user_output_dir(username)
    data = request.get_json() or {}
    action = data.get('action')
    filenames = data.get('filenames') or []

    if action not in ('download', 'delete'):
        return jsonify({'error': '无效的操作类型'}), 400
    if not isinstance(filenames, list) or len(filenames) == 0:
        return jsonify({'error': '请提供待处理的文件名列表'}), 400

    # 规范化并校验文件集合
    safe_files = []
    for name in filenames:
        try:
            # 仅文件名，防止路径遍历
            name = Path(name).name
            path = (user_dir / name).resolve()
            path.relative_to(user_dir.resolve())
        except Exception:
            return jsonify({'error': f'非法文件名: {name}'}), 400
        if not path.exists() or not path.is_file():
            return jsonify({'error': f'文件不存在: {name}'}), 404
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
        logger.warning(f"报告路径为空，尝试在用户目录中查找最新的报告文件")
        report_files = list(user_dir.glob("*.md"))
        if report_files:
            # 按修改时间排序，返回最新的
            latest_report = max(report_files, key=lambda p: p.stat().st_mtime)
            logger.info(f"找到最新的报告文件: {latest_report}")
            # 递归处理，使用找到的文件路径
            report_path = str(latest_report)
        else:
            return jsonify({'error': '报告未生成'}), 404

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
                return jsonify({'error': '无权访问此报告'}), 403

        if not full_path.exists() or not full_path.is_file():
            # 文件不存在，尝试在用户目录中查找所有报告文件
            logger.warning(f"报告文件不存在: {full_path}，尝试在用户目录中查找")
            report_files = list(user_dir.glob("*.md"))
            if report_files:
                # 按修改时间排序，返回最新的
                latest_report = max(report_files, key=lambda p: p.stat().st_mtime)
                logger.info(f"找到最新的报告文件: {latest_report}")
                full_path = latest_report
            else:
                return jsonify({'error': '报告未找到'}), 404

    except Exception as e:
        return jsonify({'error': f'路径验证失败: {str(e)}'}), 500

    try:
        with open(full_path, 'r', encoding='utf-8') as f:
            content = f.read()
        return jsonify({'content': content, 'report_path': str(full_path)})
    except Exception as e:
        return jsonify({'error': f'读取报告失败: {str(e)}'}), 500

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
        return jsonify({'message': '配置已保存'})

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

        # 获取所有文件
        all_files = []
        for file_path in user_dir.iterdir():
            if file_path.is_file():
                all_files.append({
                    'name': file_path.name,
                    'size': file_path.stat().st_size,
                    'modified': datetime.fromtimestamp(file_path.stat().st_mtime).isoformat(),
                    'type': 'pdf' if file_path.suffix == '.pdf' else 'markdown' if file_path.suffix == '.md' else 'other'
                })

        # 如果指定了对话ID，筛选文件
        if conversation_id and username:
            # 从搜索历史中查找该对话的所有文件
            history_list = load_history(username, conversation_id)
            conversation_files = set()

            # 收集该对话的所有文件名
            for item in history_list:
                # 收集PDF文件
                results = item.get('results', [])
                for result in results:
                    pdf_filename = result.get('pdf_filename')
                    if pdf_filename:
                        conversation_files.add(pdf_filename)

                # 收集报告文件
                report_path = item.get('report_path', '')
                if report_path:
                    # 提取文件名（可能包含路径）
                    report_filename = Path(report_path).name
                    conversation_files.add(report_filename)

            # 只返回属于该对话的文件
            files = [f for f in all_files if f['name'] in conversation_files]
        else:
            # 返回所有文件
            files = all_files

        return jsonify(sorted(files, key=lambda x: x['modified'], reverse=True))

    elif request.method == 'DELETE':
        """删除文件"""
        data = request.get_json() or {}
        filename = data.get('filename')

        if not filename:
            return jsonify({'error': '缺少文件名'}), 400

        # 安全检查：防止路径遍历攻击
        filename = Path(filename).name  # 只取文件名，移除路径

        file_path = user_dir / filename

        # 确保文件在用户目录中
        try:
            file_path.resolve().relative_to(user_dir.resolve())
        except ValueError:
            return jsonify({'error': '无权访问此文件'}), 403

        if not file_path.exists() or not file_path.is_file():
            return jsonify({'error': '文件未找到'}), 404

        try:
            file_path.unlink()  # 删除文件
            return jsonify({'message': '文件已删除'})
        except Exception as e:
            return jsonify({'error': f'删除文件失败: {str(e)}'}), 500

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
        return jsonify({'error': '用户名长度必须在3-20个字符之间'}), 400

    if not password or len(password) < 6:
        return jsonify({'error': '密码长度至少为6个字符'}), 400

    users = load_users()

    # 检查用户名是否已存在
    if username in users:
        return jsonify({'error': '用户名已存在'}), 400

    # 创建新用户
    users[username] = {
        'username': username,
        'password': hash_password(password),
        'email': email,
        'created_at': datetime.now().isoformat()
    }

    save_users(users)
    return jsonify({'message': '注册成功', 'username': username})

@app.route('/api/user/login', methods=['POST'])
def login():
    """用户登录"""
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')

    if not username or not password:
        return jsonify({'error': '请输入用户名和密码'}), 400

    users = load_users()

    # 验证用户
    if username not in users:
        return jsonify({'error': '用户名或密码错误'}), 401

    if not verify_password(password, users[username]['password']):
        return jsonify({'error': '用户名或密码错误'}), 401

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
    return jsonify({'message': '已退出登录', 'username': username})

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
                'message': '对话已创建',
                'conversation_id': new_conv_id
            })
        elif action == 'switch':
            conversation_id = data.get('conversation_id')
            if conversation_id:
                conversations = load_conversations(username)
                if conversation_id in conversations:
                    session['current_conversation_id'] = conversation_id
                    return jsonify({
                        'message': '已切换对话',
                        'conversation_id': conversation_id
                    })
                else:
                    return jsonify({'error': '对话不存在'}), 404
            else:
                return jsonify({'error': '缺少对话ID'}), 400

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

                message = f'对话已删除，已删除 {len(deleted_files)} 个文件'
                if removed_history_count > 0:
                    message += f'，已删除 {removed_history_count} 条搜索历史'
                return jsonify({'message': message, 'deleted_files_count': len(deleted_files), 'deleted_history_count': removed_history_count})
            else:
                return jsonify({'error': '对话不存在或无权限'}), 403
        else:
            return jsonify({'error': '缺少对话ID'}), 400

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

        return jsonify({'error': '历史记录不存在或无权限访问'}), 404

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

            message = f'已清空当前对话的所有历史记录'
            if deleted_files_count > 0:
                message += f'，已删除 {deleted_files_count} 个文件'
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
                message = '已删除历史记录'
                if deleted_files_count > 0:
                    message += f'，已删除 {deleted_files_count} 个文件'
                return jsonify({'message': message, 'deleted_files_count': deleted_files_count})
            else:
                return jsonify({'error': '历史记录不存在或无权限'}), 403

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

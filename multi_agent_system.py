#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多Agent协作系统
将搜索、下载、分析、报告生成等任务分配给不同的专业化Agent
"""

import os
import json
import logging
import threading
from pathlib import Path
from typing import List, Dict, Optional, Callable
from dataclasses import dataclass, field
from datetime import datetime
from openai import OpenAI
from llm_paper_agent import Paper, LLMPaperAgent

logger = logging.getLogger(__name__)


@dataclass
class AgentMessage:
    """Agent之间的消息"""
    sender: str
    receiver: str
    message_type: str  # 'task', 'result', 'status', 'error'
    content: Dict
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


class BaseAgent:
    """基础Agent类"""

    def __init__(self, name: str, coordinator=None):
        self.name = name
        self.coordinator = coordinator
        self.status = 'idle'  # idle, running, completed, error
        self.result = None
        self.error = None

    def execute(self, task_data: Dict) -> Dict:
        """执行任务（子类需要实现）"""
        raise NotImplementedError

    def send_message(self, receiver: str, message_type: str, content: Dict):
        """向其他Agent发送消息"""
        if self.coordinator:
            message = AgentMessage(
                sender=self.name,
                receiver=receiver,
                message_type=message_type,
                content=content
            )
            self.coordinator.route_message(message)

    def log(self, message: str, level='info'):
        """记录日志"""
        log_func = getattr(logger, level, logger.info)
        log_func(f"[{self.name}] {message}")


class SearchAgent(BaseAgent):
    """搜索Agent - 专门负责搜索论文和数据集"""

    def __init__(self, serpapi_key: str = None, coordinator=None):
        super().__init__('SearchAgent', coordinator)
        self.serpapi_key = serpapi_key
        self.base_agent = None  # 复用LLMPaperAgent的搜索功能

    def execute(self, task_data: Dict) -> Dict:
        """执行搜索任务"""
        self.status = 'running'
        self.log(f"开始搜索: {task_data.get('keywords')}")

        try:
            keywords = task_data.get('keywords', '')
            search_type = task_data.get('search_type', 'papers')
            max_items = task_data.get('max_papers', 3)
            time_range = task_data.get('time_range')
            sort_by = task_data.get('sort_by', 'smart')

            # 初始化基础Agent（仅用于搜索）
            if not self.base_agent:
                # 需要一个临时的API key，实际搜索不需要LLM
                temp_key = 'sk-temp'  # 临时key，搜索不需要LLM API
                # 从coordinator获取输出目录（搜索阶段不需要，但保持一致性）
                output_dir = None
                if self.coordinator:
                    output_dir = getattr(self.coordinator, 'output_dir', None)
                self.base_agent = LLMPaperAgent(temp_key, self.serpapi_key, max_workers_download=3,
                                                max_workers_analysis=2, output_dir=output_dir)

            if search_type == 'papers':
                items = self.base_agent.search_papers(
                    keywords,
                    max_items,
                    time_range=time_range,
                    sort_by=sort_by
                )
                items_key = 'papers'
            elif search_type == 'datasets':
                items = self.base_agent.search_datasets(keywords, max_items)
                items_key = 'datasets'
            else:
                raise ValueError(f"未知的搜索类型: {search_type}")

            metadata = {}
            if search_type == 'papers':
                metadata = getattr(self.base_agent, 'last_search_metadata', {}) or {}
            self.status = 'completed'
            self.result = {
                items_key: items,  # 动态键名
                'search_type': search_type,
                'keywords': keywords,
                'filters': {
                    'time_range': metadata.get('time_range'),
                    'sort_by': metadata.get('sort_by'),
                    'detected_time_range': metadata.get('detected_time_range'),
                    'normalized_keywords': metadata.get('normalized_keywords')
                }
            }
            self.log(f"Search completed, found {len(items)} results")
            return self.result

        except Exception as e:
            self.status = 'error'
            self.error = str(e)
            self.log(f"搜索失败: {e}", 'error')
            raise


class DownloadAgent(BaseAgent):
    """下载Agent - 专门负责下载PDF文件和数据集"""

    def __init__(self, coordinator=None, output_dir=None, username=None, conversation_number=None,
                 conversation_local_id=None, huggingface_token=None, kaggle_username=None, kaggle_key=None):
        super().__init__('DownloadAgent', coordinator)
        self.base_agent = None
        self.output_dir = output_dir  # 用户专属输出目录
        self.username = username  # 用户名（用于文件前缀）
        self.conversation_number = conversation_number  # 对话编号（用于文件前缀）
        self.conversation_local_id = conversation_local_id  # 对话内搜索编号（用于文件前缀）
        self.huggingface_token = huggingface_token  # HuggingFace token
        self.kaggle_username = kaggle_username  # Kaggle 用户名
        self.kaggle_key = kaggle_key  # Kaggle API key

    def execute(self, task_data: Dict) -> Dict:
        """执行下载任务"""
        self.status = 'running'
        items = task_data.get('papers', [])
        search_type = task_data.get('search_type', 'papers')

        self.log(f"开始下载 {len(items)} 个{search_type}文件")

        try:
            if not self.base_agent:
                temp_key = 'sk-temp'
                self.base_agent = LLMPaperAgent(
                    temp_key,
                    None,
                    huggingface_token=self.huggingface_token,
                    kaggle_username=self.kaggle_username,
                    kaggle_key=self.kaggle_key,
                    max_workers_download=3,
                    max_workers_analysis=2,
                    output_dir=self.output_dir,
                    username=self.username,
                    conversation_number=self.conversation_number,
                    conversation_local_id=self.conversation_local_id
                )

            # 根据搜索类型设置数据
            if search_type == 'papers':
                self.base_agent.papers = items
            else:
                self.base_agent.datasets = items

            downloaded_files = []
            updated_items = []

            if search_type == 'papers':
                # 下载论文PDF
                downloaded_files = self.base_agent.download_papers()
                updated_items = self.base_agent.papers
                self.log(f"Paper download completed, successfully downloaded {len(downloaded_files)} PDF files")
            else:
                # 下载数据集
                downloaded_files = self.base_agent.download_datasets()
                updated_items = self.base_agent.datasets
                self.log(f"Dataset download completed, successfully downloaded {len(downloaded_files)} dataset files")

                # 为数据集设置文件名字段 - 添加详细调试
                for i, dataset in enumerate(updated_items):
                    # 生成数据集文件名
                    prefix = self.base_agent._get_filename_prefix()
                    dataset_name_clean = self.base_agent._sanitize_filename(dataset.name)
                    filename = f"{prefix}dataset_{i + 1}_{dataset_name_clean}.zip"

                    skipped = False
                    if hasattr(dataset, '__dict__'):
                        skipped = bool(dataset.__dict__.get('auto_download_skipped'))
                    elif isinstance(dataset, dict):
                        skipped = bool(dataset.get('auto_download_skipped'))

                    if skipped:
                        self.log(f"数据集 {i + 1} 超过100MB，未自动下载，仅保留下载链接。")
                        if hasattr(dataset, '__dict__'):
                            dataset.__dict__['pdf_filename'] = ''
                        elif isinstance(dataset, dict):
                            dataset['pdf_filename'] = ''
                        continue

                    self.log(f"为数据集 {i + 1} 生成文件名: {filename}")
                    self.log(f"数据集类型: {type(dataset)}")
                    self.log(f"数据集属性: {dir(dataset) if hasattr(dataset, '__dict__') else '不是对象'}")

                    # 为数据集设置文件名字段
                    if hasattr(dataset, '__dict__'):
                        dataset.__dict__['pdf_filename'] = filename
                        self.log(f"设置对象属性 pdf_filename: {dataset.pdf_filename}")
                    elif isinstance(dataset, dict):
                        dataset['pdf_filename'] = filename
                        self.log(f"设置字典键 pdf_filename: {dataset['pdf_filename']}")
                    else:
                        self.log(f"未知的数据集类型: {type(dataset)}")

                    # 再次验证设置是否成功
                    if hasattr(dataset, 'pdf_filename'):
                        self.log(f"验证: 对象 pdf_filename = {dataset.pdf_filename}")
                    elif isinstance(dataset, dict) and 'pdf_filename' in dataset:
                        self.log(f"验证: 字典 pdf_filename = {dataset['pdf_filename']}")
                    else:
                        self.log("警告: pdf_filename 设置失败")

            self.status = 'completed'
            self.result = {
                'papers': updated_items,  # 返回更新后的数据
                'downloaded_files': downloaded_files,
                'search_type': search_type
            }

            # 最终验证
            self.log(f"最终结果中的数据集数量: {len(updated_items)}")
            for i, item in enumerate(updated_items):
                if hasattr(item, 'pdf_filename'):
                    self.log(f"最终结果数据集 {i + 1} pdf_filename: {item.pdf_filename}")
                elif isinstance(item, dict) and 'pdf_filename' in item:
                    self.log(f"最终结果数据集 {i + 1} pdf_filename: {item['pdf_filename']}")
                else:
                    self.log(f"最终结果数据集 {i + 1} 没有 pdf_filename")

            self.log(f"Download completed, successfully downloaded {len(downloaded_files)} files")
            return self.result

        except Exception as e:
            self.status = 'error'
            self.error = str(e)
            self.log(f"下载失败: {e}", 'error')
            raise


class AnalysisAgent(BaseAgent):
    """分析Agent - 专门负责使用LLM进行分析"""

    def __init__(self, deepseek_api_key: str, coordinator=None, max_workers: int = 2, output_dir=None, username=None,
                 conversation_number=None, conversation_local_id=None):
        super().__init__('AnalysisAgent', coordinator)
        self.api_key = deepseek_api_key
        self.max_workers = max_workers  # 并行分析的工作线程数
        self.output_dir = output_dir  # 用户专属输出目录
        self.username = username  # 用户名（用于文件前缀）
        self.conversation_number = conversation_number  # 对话编号（用于文件前缀）
        self.conversation_local_id = conversation_local_id  # 对话内搜索编号（用于文件前缀）
        self.client = OpenAI(
            api_key=deepseek_api_key,
            base_url="https://api.deepseek.com"
        )
        self.base_agent = None

    def execute(self, task_data: Dict) -> Dict:
        """执行分析任务"""
        self.status = 'running'
        items = task_data.get('papers', [])
        search_type = task_data.get('search_type', 'papers')

        self.log(f"开始分析 {len(items)} 个项目")

        try:
            # 每次都重新创建，确保papers是最新的（传递并发配置和输出目录）
            # 从coordinator获取输出目录和用户信息
            output_dir = None
            username = None
            conversation_number = None
            if self.coordinator:
                output_dir = getattr(self.coordinator, 'output_dir', None)
                username = getattr(self.coordinator, 'username', None)
                conversation_number = getattr(self.coordinator, 'conversation_number', None)

            # 如果coordinator没有，使用自己的
            if not username:
                username = self.username
            if not conversation_number:
                conversation_number = self.conversation_number

            self.base_agent = LLMPaperAgent(
                self.api_key,
                None,
                max_workers_download=3,  # 下载已经在DownloadAgent中完成
                max_workers_analysis=self.max_workers,
                output_dir=output_dir,
                username=username,
                conversation_number=conversation_number
            )
            if search_type == 'papers':
                self.base_agent.papers = items
            else:
                self.base_agent.datasets = items  # 如果是数据集，设置到datasets

            # 执行分析（这会修改self.base_agent.papers）
            self.base_agent.extract_summaries(search_type=search_type)

            # 获取分析后的数据
            if search_type == 'papers':
                analyzed_items = self.base_agent.papers
            else:
                analyzed_items = self.base_agent.datasets
                # 调试：检查分析后的数据集是否还有pdf_filename
                for i, item in enumerate(analyzed_items):
                    if hasattr(item, 'pdf_filename'):
                        self.log(f"分析后数据集 {i + 1} pdf_filename: {item.pdf_filename}")
                    elif isinstance(item, dict) and 'pdf_filename' in item:
                        self.log(f"分析后数据集 {i + 1} pdf_filename: {item['pdf_filename']}")
                    else:
                        self.log(f"分析后数据集 {i + 1} 没有 pdf_filename")

            self.status = 'completed'
            self.result = {
                'papers': analyzed_items,  # 仍然返回papers字段保持接口一致
                'search_type': search_type
            }
            self.log(f"Analysis completed")
            return self.result

        except Exception as e:
            self.status = 'error'
            self.error = str(e)
            self.log(f"分析失败: {e}", 'error')
            raise


class ReportAgent(BaseAgent):
    """报告Agent - 专门负责生成报告"""

    def __init__(self, coordinator=None, output_dir=None, username=None, conversation_number=None,
                 conversation_local_id=None):
        super().__init__('ReportAgent', coordinator)
        self.base_agent = None
        self.output_dir = output_dir  # 用户专属输出目录
        self.username = username  # 用户名（用于文件前缀）
        self.conversation_number = conversation_number  # 对话编号（用于文件前缀）
        self.conversation_local_id = conversation_local_id  # 对话内编号（用于报告命名）

    def execute(self, task_data: Dict) -> Dict:
        """执行报告生成任务"""
        self.status = 'running'
        items = task_data.get('papers', [])
        search_type = task_data.get('search_type', 'papers')

        self.log("开始生成报告")

        try:
            if not self.base_agent:
                temp_key = 'sk-temp'
                self.base_agent = LLMPaperAgent(
                    temp_key,
                    None,
                    max_workers_download=3,
                    max_workers_analysis=2,
                    output_dir=self.output_dir,
                    username=self.username,
                    conversation_number=self.conversation_number,
                    conversation_local_id=self.conversation_local_id
                )

            # 根据搜索类型设置正确的数据
            if search_type == 'papers':
                self.base_agent.papers = items
            else:
                self.base_agent.datasets = items

            # 生成报告
            report_path = self.base_agent.generate_report(search_type=search_type,
                                                          conversation_local_id=self.conversation_local_id)

            self.status = 'completed'
            self.result = {
                'papers': items,
                'report_path': report_path,
                'search_type': search_type
            }
            self.log(f"Report generation completed: {report_path}")
            return self.result

        except Exception as e:
            self.status = 'error'
            self.error = str(e)
            self.log(f"报告生成失败: {e}", 'error')
            raise


class RecommendationAgent(BaseAgent):
    """个性化推荐Agent - 基于用户对话历史提供个性化推荐"""

    def __init__(self, deepseek_api_key: str, coordinator=None):
        super().__init__('RecommendationAgent', coordinator)
        self.api_key = deepseek_api_key
        self.client = OpenAI(
            api_key=deepseek_api_key,
            base_url="https://api.deepseek.com"
        )

    def execute(self, task_data: Dict) -> Dict:
        """执行个性化推荐任务"""
        self.status = 'running'
        conversation_history = task_data.get('conversation_history', [])
        username = task_data.get('username', None)

        self.log("开始生成个性化推荐")

        try:
            # 分析对话历史，提取用户兴趣点
            keywords_list = []
            search_types = []
            for item in conversation_history:
                keywords_list.append(item.get('keywords', ''))
                search_types.append(item.get('search_type', 'papers'))

            # 构建提示词
            keywords_summary = ', '.join(set(keywords_list[:10]))  # 取最近10个不同的关键词
            type_summary = ', '.join(set(search_types))

            prompt = f"""Based on the user's search history, provide 5 personalized research recommendations. User's keywords of interest include: {keywords_summary}. Search types: {type_summary}.

Please analyze the user's areas of interest and recommend:
1. Research directions (2-3)
2. Emerging technologies or methods worth watching (2-3)

Please respond in English, format as JSON:
{{
    "research_directions": ["Direction 1", "Direction 2", "Direction 3"],
    "emerging_technologies": ["Technology 1", "Technology 2", "Technology 3"],
    "recommended_keywords": ["Keyword 1", "Keyword 2", "Keyword 3", "Keyword 4", "Keyword 5"],
    "reasoning": "Recommendation reasoning (brief explanation)"
}}"""

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system",
                     "content": "You are an academic research recommendation expert, capable of providing accurate personalized recommendations based on user search history."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.7,
                max_tokens=1500
            )

            result_text = response.choices[0].message.content.strip()

            # 尝试解析JSON（处理可能的markdown代码块）
            import re
            json_match = re.search(r'\{[\s\S]*\}', result_text)
            if json_match:
                result_text = json_match.group(0)

            try:
                recommendation_data = json.loads(result_text)
            except:
                # 如果解析失败，使用默认结构
                recommendation_data = {
                    "research_directions": ["Recommended research directions based on user history"],
                    "emerging_technologies": ["Related emerging technologies"],
                    "recommended_keywords": keywords_list[:5] if keywords_list else ["LLM", "AI", "Machine Learning"],
                    "reasoning": "Based on analysis of your search history"
                }

            self.status = 'completed'
            self.result = {
                'recommendations': recommendation_data,
                'history_summary': {
                    'total_searches': len(conversation_history),
                    'keywords': keywords_summary
                }
            }
            self.log(f"个性化推荐生成完成")
            return self.result

        except Exception as e:
            self.status = 'error'
            self.error = str(e)
            self.log(f"推荐生成失败: {e}", 'error')
            raise


class TrendAnalysisAgent(BaseAgent):
    """研究趋势分析Agent - 分析研究趋势和预测热点"""

    def __init__(self, deepseek_api_key: str, coordinator=None):
        super().__init__('TrendAnalysisAgent', coordinator)
        self.api_key = deepseek_api_key
        self.client = OpenAI(
            api_key=deepseek_api_key,
            base_url="https://api.deepseek.com"
        )

    def execute(self, task_data: Dict) -> Dict:
        """执行研究趋势分析任务"""
        self.status = 'running'
        conversation_history = task_data.get('conversation_history', [])
        papers_data = task_data.get('papers', [])

        self.log("开始分析研究趋势")

        try:
            # 分析对话历史和论文数据
            keywords_list = [item.get('keywords', '') for item in conversation_history[-10:]]
            keywords_summary = ', '.join(set(keywords_list))

            # 提取论文信息用于趋势分析
            paper_titles = [p.get('title', '') if isinstance(p, dict) else getattr(p, 'title', '') for p in
                            papers_data[-20:]]
            paper_dates = [p.get('published_date', '') if isinstance(p, dict) else getattr(p, 'published_date', '') for
                           p in papers_data[-20:]]

            prompt = f"""Based on the user's search history and paper data, analyze research trends and predict future hotspots.

User's keywords of interest: {keywords_summary}
Recent paper titles (examples): {', '.join(paper_titles[:5]) if paper_titles else 'None'}
Paper publication date range: {min(paper_dates) if paper_dates else 'Unknown'} to {max(paper_dates) if paper_dates else 'Unknown'}

Please analyze and provide:
1. Current research trends (3-5 trends)
2. Future research hotspot predictions for the next 1-2 years (3-5 hotspots)
3. Potential research opportunities (2-3 opportunities)

Please respond in English, format as JSON:
{{
    "current_trends": [
        {{"trend": "Trend name", "description": "Trend description", "impact": "High/Medium/Low"}},
        ...
    ],
    "future_hotspots": [
        {{"hotspot": "Hotspot name", "description": "Hotspot description", "timeline": "Expected time"}},
        ...
    ],
    "research_opportunities": [
        {{"opportunity": "Opportunity name", "description": "Opportunity description", "potential": "High/Medium/Low"}},
        ...
    ],
    "summary": "Overall trend summary (2-3 sentences)"
}}"""

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system",
                     "content": "You are a research trend analysis expert, capable of gaining insights into the development direction and future trends of academic research based on data."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.7,
                max_tokens=2000
            )

            result_text = response.choices[0].message.content.strip()

            # 尝试解析JSON（处理可能的markdown代码块）
            import re
            json_match = re.search(r'\{[\s\S]*\}', result_text)
            if json_match:
                result_text = json_match.group(0)

            try:
                trend_data = json.loads(result_text)
            except:
                # 如果解析失败，使用默认结构
                trend_data = {
                    "current_trends": [
                        {"trend": "Research trends based on user history analysis", "description": "Emerging related research directions", "impact": "Medium"}
                    ],
                    "future_hotspots": [
                        {"hotspot": "Predicted research hotspots", "description": "Potential future hotspot directions", "timeline": "1-2 years"}
                    ],
                    "research_opportunities": [
                        {"opportunity": "Research opportunities", "description": "Research directions worth watching", "potential": "Medium"}
                    ],
                    "summary": "Research trend overview based on analysis of your search history"
                }

            self.status = 'completed'
            self.result = {
                'trend_analysis': trend_data,
                'analysis_basis': {
                    'searches_count': len(conversation_history),
                    'papers_count': len(papers_data)
                }
            }
            self.log(f"Research trend analysis completed")
            return self.result

        except Exception as e:
            self.status = 'error'
            self.error = str(e)
            self.log(f"趋势分析失败: {e}", 'error')
            raise


class CoordinatorAgent:
    """协调Agent - 负责协调多个Agent的协作"""

    def __init__(self, deepseek_api_key: str, serpapi_key: str = None,
                 max_workers_download: int = 3, max_workers_analysis: int = 2, output_dir: Path = None,
                 username: str = None, conversation_number: int = None, history_id: int = None,
                 conversation_local_id: int = None, huggingface_token: str = None,
                 kaggle_username: str = None, kaggle_key: str = None):
        self.agents = {}
        self.message_queue = []
        self.task_status = {
            'status': 'idle',
            'current_agent': None,
            'progress': 0,
            'message': ''
        }
        self.status_callback: Optional[Callable] = None
        self.output_dir = output_dir  # 用户专属输出目录
        self.username = username  # 用户名（用于文件前缀）
        self.conversation_number = conversation_number  # 对话编号（用于文件前缀）
        self.history_id = history_id  # 搜索历史ID（全局唯一，用于系统内部）
        self.conversation_local_id = conversation_local_id  # 对话内编号（用于报告命名和显示）
        self.huggingface_token = huggingface_token  # HuggingFace token
        self.kaggle_username = kaggle_username  # Kaggle 用户名
        self.kaggle_key = kaggle_key  # Kaggle API key

        # 创建各个专业化Agent（传递并发配置和输出目录）
        self.agents['search'] = SearchAgent(serpapi_key, self)
        self.agents['download'] = DownloadAgent(self, output_dir=output_dir, username=username,
                                                conversation_number=conversation_number,
                                                conversation_local_id=conversation_local_id,
                                                huggingface_token=huggingface_token,
                                                kaggle_username=kaggle_username,
                                                kaggle_key=kaggle_key)
        self.agents['analysis'] = AnalysisAgent(deepseek_api_key, self, max_workers_analysis, output_dir=output_dir,
                                                username=username, conversation_number=conversation_number,
                                                conversation_local_id=conversation_local_id)
        self.agents['report'] = ReportAgent(self, output_dir=output_dir, username=username,
                                            conversation_number=conversation_number,
                                            conversation_local_id=conversation_local_id)

        # 保存配置用于传递给基础Agent
        self.max_workers_download = max_workers_download
        self.max_workers_analysis = max_workers_analysis

        logger.info(
            f"多Agent系统初始化完成 (下载并发数: {max_workers_download}, 分析并发数: {max_workers_analysis}, 输出目录: {output_dir})")

    def set_status_callback(self, callback: Callable):
        """设置状态更新回调函数"""
        self.status_callback = callback

    def update_status(self, agent_name: str, progress: int, message: str):
        """更新任务状态"""
        self.task_status.update({
            'status': 'running',
            'current_agent': agent_name,
            'progress': progress,
            'message': message
        })

        if self.status_callback:
            try:
                self.status_callback(progress, agent_name, message)
            except Exception as e:
                logger.error(f"状态回调失败: {e}")

    def route_message(self, message: AgentMessage):
        """路由消息到目标Agent"""
        self.message_queue.append(message)
        logger.info(f"收到消息: {message.sender} -> {message.receiver}: {message.message_type}")

    def execute_workflow(self, keywords: str, max_papers: int = 3,
                         search_type: str = 'papers',
                         time_range: str = None,
                         sort_by: str = 'smart') -> Dict:
        """执行完整的工作流程"""
        self.task_status['status'] = 'running'
        workflow_result = {
            'keywords': keywords,
            'search_type': search_type,
            'items': [],
            'report_path': '',
            'error': None,
            'filters': {
                'time_range': time_range,
                'sort_by': sort_by
            }
        }

        try:
            # 阶段1: 搜索
            self.update_status('SearchAgent', 10, f'Searching keywords: {keywords}')
            search_result = self.agents['search'].execute({
                'keywords': keywords,
                'search_type': search_type,
                'max_papers': max_papers,
                'time_range': time_range,
                'sort_by': sort_by
            })
            # 动态获取搜索结果
            items_key = 'papers' if search_type == 'papers' else 'datasets'
            items = search_result.get(items_key, [])
            filters_meta = search_result.get('filters') or {}
            workflow_result['filters'] = {
                'time_range': filters_meta.get('time_range', time_range),
                'sort_by': filters_meta.get('sort_by', sort_by),
                'detected_time_range': filters_meta.get('detected_time_range'),
                'normalized_keywords': filters_meta.get('normalized_keywords', keywords)
            }
            # 搜索完成后立即更新状态
            if items:
                self.update_status('SearchAgent', 20, f'Search completed, found {len(items)} results')

            if not items:
                workflow_result['error'] = f'No relevant {search_type} found'
                self.task_status['status'] = 'completed'
                self.update_status('SearchAgent', 20, 'Search completed, no results found')
                return workflow_result

            # Stage 2: Download
            download_type_name = 'PDF files' if search_type == 'papers' else 'dataset files'
            self.update_status('DownloadAgent', 30, f'Downloading {len(items)} {download_type_name}...')

            download_result = self.agents['download'].execute({
                'papers': items,
                'search_type': search_type
            })

            # 关键修改：确保下载后的数据正确传递
            items = download_result.get('papers', items)
            downloaded_files = download_result.get('downloaded_files', [])

            # 记录下载的文件信息（用于调试）
            if downloaded_files:
                logger.info(f"下载的文件列表: {downloaded_files}")

                # 对于数据集，确保pdf_filename字段存在
                if search_type == 'datasets':
                    for i, item in enumerate(items):
                        if hasattr(item, 'pdf_filename') and item.pdf_filename:
                            logger.info(f"数据集 {i + 1} 的文件名: {item.pdf_filename}")
                        elif isinstance(item, dict) and item.get('pdf_filename'):
                            logger.info(f"数据集 {i + 1} 的文件名: {item['pdf_filename']}")
                        else:
                            # 如果没有文件名，尝试生成一个
                            prefix = self._get_filename_prefix()
                            dataset_name = getattr(item, 'name', None)
                            if dataset_name is None and isinstance(item, dict):
                                dataset_name = item.get('name', f'dataset_{i + 1}')
                            if dataset_name is None:
                                dataset_name = f'dataset_{i + 1}'
                            dataset_name_clean = self._sanitize_filename(dataset_name)
                            filename = f"{prefix}dataset_{i + 1}_{dataset_name_clean}.zip"

                            if hasattr(item, '__dict__'):
                                item.__dict__['pdf_filename'] = filename
                            elif isinstance(item, dict):
                                item['pdf_filename'] = filename
                            logger.info(f"为数据集 {i + 1} 生成文件名: {filename}")

            download_status = f'Download completed, successfully downloaded {len(downloaded_files)} files'
            self.update_status('DownloadAgent', 50, download_status)

            # Stage 3: Analysis
            self.update_status('AnalysisAgent', 60, 'Analyzing content using DeepSeek API...')
            analysis_result = self.agents['analysis'].execute({
                'papers': items,
                'search_type': search_type
            })
            analyzed_items = analysis_result.get('papers', items)
            # Update status immediately after analysis completion
            self.update_status('AnalysisAgent', 70, 'Analysis completed')

            # Stage 4: Generate report
            self.update_status('ReportAgent', 80, 'Generating structured report...')
            report_result = self.agents['report'].execute({
                'papers': analyzed_items,
                'search_type': search_type
            })
            # Update status immediately after report generation completion
            self.update_status('ReportAgent', 95, 'Report generation completed')

            # 准备最终结果 - 确保包含正确的数据
            workflow_result['papers'] = analyzed_items
            workflow_result['report_path'] = report_result.get('report_path', '')

            # 记录最终结果中的文件名信息（用于调试）
            if search_type == 'datasets':
                for i, item in enumerate(analyzed_items):
                    if hasattr(item, 'pdf_filename') and item.pdf_filename:
                        logger.info(f"最终结果中数据集 {i + 1} 的文件名: {item.pdf_filename}")
                    elif isinstance(item, dict) and item.get('pdf_filename'):
                        logger.info(f"最终结果中数据集 {i + 1} 的文件名: {item['pdf_filename']}")

            self.update_status('Coordinator', 100, 'All tasks completed')
            self.task_status['status'] = 'completed'

            logger.info("Workflow execution completed")
            return workflow_result

        except Exception as e:
            self.task_status['status'] = 'error'
            workflow_result['error'] = str(e)
            self.update_status('Coordinator', 100, f'Execution failed: {str(e)}')
            logger.error(f"Workflow execution failed: {e}")
            return workflow_result

    # 添加辅助方法到 CoordinatorAgent
    def _get_filename_prefix(self):
        """生成文件名前缀"""
        prefix = ""
        if self.username:
            prefix += f"{self.username}-"
        if self.conversation_number:
            prefix += f"对话{self.conversation_number}-"
        if self.conversation_local_id:
            prefix += f"搜索{self.conversation_local_id}-"
        return prefix

    def _sanitize_filename(self, filename):
        """清理文件名"""
        import re
        if not filename:
            return 'dataset'

        # 移除或替换非法字符
        clean = re.sub(r'[<>:"/\\|?*]', '_', filename)
        clean = clean.replace('\n', '_').replace('\r', '_')
        clean = clean[:50]  # 限制长度
        return clean.strip()

    def get_agent_status(self, agent_name: str = None) -> Dict:
        """获取Agent状态"""
        if agent_name:
            agent = self.agents.get(agent_name)
            if agent:
                return {
                    'name': agent.name,
                    'status': agent.status,
                    'has_result': agent.result is not None,
                    'has_error': agent.error is not None
                }
            return {}
        else:
            return {
                name: {
                    'status': agent.status,
                    'has_result': agent.result is not None,
                    'has_error': agent.error is not None
                }
                for name, agent in self.agents.items()
            }

    def reset(self):
        """重置所有Agent状态"""
        for agent in self.agents.values():
            agent.status = 'idle'
            agent.result = None
            agent.error = None
        self.task_status['status'] = 'idle'
        self.task_status['current_agent'] = None
        self.task_status['progress'] = 0
        self.message_queue = []


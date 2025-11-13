#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM Academic Resource Search Agent
Uses DeepSeek API for academic resource search, download, and summary generation
"""

import os
import json
import time
import requests
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
import zipfile
import textwrap

# 第三方库导入
import arxiv
from bs4 import BeautifulSoup
import PyPDF2
from openai import OpenAI

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('llm_agent.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


@dataclass
class Paper:
    """论文数据结构"""
    title: str
    authors: List[str]
    abstract: str
    url: str
    pdf_url: str
    published_date: str
    citations: int = 0
    venue: str = ""
    summary: str = ""
    key_contributions: List[str] = None
    data_introduction: str = ""  # 数据介绍（用于数据集）
    clicks: int = 0                   # 点击次数（部分数据源可提供，缺省为0）
    quality_score: float = 0.0        # 论文质量评分（综合指标，运行时计算）

    def __post_init__(self):
        if self.key_contributions is None:
            self.key_contributions = []
        if self.clicks is None:
            self.clicks = 0
        if self.quality_score is None:
            self.quality_score = 0.0


@dataclass
class Dataset:
    """数据集数据结构"""
    name: str
    description: str
    download_urls: List[str]
    source: str  # HuggingFace, Kaggle, etc.
    size: str = ""
    format: str = ""
    license: str = ""
    tags: List[str] = None
    dataset_id: str = ""  # 数据集唯一标识
    total_bytes: int = 0  # 数据集总大小（字节，用于下载策略）

    def __post_init__(self):
        if self.tags is None:
            self.tags = []


class LLMPaperAgent:
    """LLM Academic Resource Search Agent"""

    # 时间范围映射配置
    TIME_RANGE_KEYWORDS = {
        '1d': ['1d', '1 day', '24h', '24小时内', '一天内', '近一天', '最近一天', '最近24小时', '1天内', '一天之内'],
        '3d': ['3d', '3 days', '72h', '72小时内', '三天内', '近三天', '最近三天', '最近72小时', '3天内', '三日内'],
        '7d': ['7d', '7 days', '一周内', '七天内', '7天内', '近一周', '最近一周', '最近7天', '近七天'],
        '30d': ['30d', '30 days', '一月内', '一个月内', '30天内', '近一月', '最近一个月', '最近30天'],
        '365d': ['365d', '365 days', '一年内', '近一年', '最近一年', '12个月内', '十二个月内', '最近12个月', '最近365天']
    }
    TIME_RANGE_ALIASES = {
        alias.strip().lower(): key
        for key, aliases in TIME_RANGE_KEYWORDS.items()
        for alias in aliases
    }
    # 额外保留中文别名（lower不会生效的情况）
    EXTRA_TIME_RANGE_ALIASES = {
        alias: key
        for key, aliases in TIME_RANGE_KEYWORDS.items()
        for alias in aliases
    }
    TIME_RANGE_ORDER = ['1d', '3d', '7d', '30d', '365d']
    TIME_RANGE_DELTAS = {
        '1d': timedelta(days=1),
        '3d': timedelta(days=3),
        '7d': timedelta(days=7),
        '30d': timedelta(days=30),
        '365d': timedelta(days=365)
    }
    TIME_RANGE_SUFFIX_PAIRS = sorted(
        [
            (alias, key)
            for key, aliases in TIME_RANGE_KEYWORDS.items()
            for alias in aliases
        ],
        key=lambda x: len(x[0]),
        reverse=True
    )

    def __init__(self, deepseek_api_key: str, serpapi_key: str = None,
                 huggingface_token: str = None, kaggle_username: str = None,
                 kaggle_key: str = None, max_workers_download: int = 3,
                 max_workers_analysis: int = 2, output_dir: Path = None,
                 username: str = None, conversation_number: int = None,
                 conversation_local_id: int = None, enable_kaggle: bool = True):
        self.deepseek_api_key = deepseek_api_key
        self.serpapi_key = serpapi_key
        self.huggingface_token = huggingface_token
        self.kaggle_username = kaggle_username
        self.kaggle_key = kaggle_key
        self.enable_kaggle = enable_kaggle

        self.client = OpenAI(
            api_key=deepseek_api_key,
            base_url="https://api.deepseek.com"
        )
        self.papers = []
        self.datasets = []  # 新增：专门存储数据集

        # 如果指定了输出目录，使用指定的；否则使用 anonymous 目录
        if output_dir:
            self.output_dir = Path(output_dir)
        else:
            self.output_dir = Path("papers_output/anonymous")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.max_workers_download = max_workers_download  # PDF下载并发数
        self.max_workers_analysis = max_workers_analysis  # LLM分析并发数
        self.username = username  # 用户名（用于文件前缀）
        self.conversation_number = conversation_number  # 对话编号（用于文件前缀）
        self.conversation_local_id = conversation_local_id  # 对话内搜索编号（用于文件前缀）

        # 最近一次搜索的元数据
        self.last_search_metadata: Dict[str, Optional[str]] = {}

        # 初始化API客户端
        self._init_api_clients()

    def _init_api_clients(self):
        """初始化各种API客户端"""
        # HuggingFace数据集搜索API不需要token，但下载可能需要
        self.hf_headers = {}
        if self.huggingface_token:
            self.hf_headers["Authorization"] = f"Bearer {self.huggingface_token}"

        # Kaggle API配置
        if self.enable_kaggle:
            self._setup_kaggle_config()

    def _setup_kaggle_config(self):
        """设置Kaggle配置"""
        try:
            # 检查是否已有kaggle.json配置
            kaggle_config_path = Path.home() / '.kaggle' / 'kaggle.json'

            # 如果提供了kaggle用户名和密钥，但还没有配置文件，则创建
            if self.kaggle_username and self.kaggle_key and not kaggle_config_path.exists():
                kaggle_config_path.parent.mkdir(parents=True, exist_ok=True)

                kaggle_config = {
                    "username": self.kaggle_username,
                    "key": self.kaggle_key
                }

                with open(kaggle_config_path, 'w') as f:
                    json.dump(kaggle_config, f)

                # 设置正确的文件权限（Kaggle要求）
                kaggle_config_path.chmod(0o600)

                logger.info("已创建Kaggle配置文件")
            elif kaggle_config_path.exists():
                logger.info("使用现有的Kaggle配置文件")
            else:
                logger.warning("未配置Kaggle认证信息，Kaggle数据集功能可能无法使用")

        except Exception as e:
            logger.error(f"Kaggle配置设置失败: {e}")

    # ==================== 论文搜索方法 ====================

    def _normalize_time_range(self, value: Optional[str]) -> Optional[str]:
        """归一化时间范围字符串，返回标准key或None"""
        if value is None:
            return None
        s = str(value).strip()
        if not s:
            return None
        # 处理常见的“不限”/自动等
        if s in ('不限', '全部', '无', '默认'):
            return None
        lower = s.lower()
        if lower in ('auto', 'all', 'any', 'none', 'default'):
            return None
        if lower in self.TIME_RANGE_ALIASES:
            return self.TIME_RANGE_ALIASES[lower]
        if s in self.EXTRA_TIME_RANGE_ALIASES:
            return self.EXTRA_TIME_RANGE_ALIASES[s]
        # 去掉括号尝试
        stripped = s.strip('()（）').strip()
        lower_stripped = stripped.lower()
        if lower_stripped in self.TIME_RANGE_ALIASES:
            return self.TIME_RANGE_ALIASES[lower_stripped]
        if stripped in self.EXTRA_TIME_RANGE_ALIASES:
            return self.EXTRA_TIME_RANGE_ALIASES[stripped]
        return None

    def _extract_time_range_from_keywords(self, keywords: str) -> Tuple[str, Optional[str]]:
        """从关键词末尾解析出时间范围标记，返回(净化后的关键词, 解析到的范围)"""
        if not keywords:
            return keywords, None
        base = str(keywords).strip()
        detected = None

        # 先尝试直接匹配长尾别名（优先长度长的，避免“天内”误匹配）
        for alias, key in self.TIME_RANGE_SUFFIX_PAIRS:
            if alias and base.endswith(alias):
                candidate = base[:-len(alias)].strip()
                if candidate:
                    detected = key
                    base = candidate
                    return base, detected

        # 尝试以空格分词（兼容英文关键词）
        tokens = base.split()
        if tokens:
            tail = tokens[-1]
            normalized = self._normalize_time_range(tail)
            if not normalized:
                normalized = self._normalize_time_range(tail.strip('()（）'))
            if normalized:
                detected = normalized
                base = " ".join(tokens[:-1]).strip()
                return base, detected

        # 最后再次检查（防止中文无空格且尾部包含别名）
        for alias, key in self.TIME_RANGE_SUFFIX_PAIRS:
            if alias and base.endswith(alias):
                candidate = base[:-len(alias)].strip()
                if candidate:
                    detected = key
                    base = candidate
                    break

        return base, detected

    def _safe_parse_date(self, value: str) -> Optional[datetime]:
        """将字符串转换为datetime，失败返回None"""
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d")
        except Exception:
            pass
        try:
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S")
        except Exception:
            return None

    def _filter_by_time_range(self, papers: List[Paper], time_range: Optional[str]) -> List[Paper]:
        """根据时间范围过滤论文"""
        normalized = self._normalize_time_range(time_range)
        if not normalized or normalized not in self.TIME_RANGE_DELTAS:
            return papers

        threshold = datetime.utcnow() - self.TIME_RANGE_DELTAS[normalized]
        filtered: List[Paper] = []
        for paper in papers:
            dt = self._safe_parse_date(getattr(paper, 'published_date', ''))
            if dt and dt >= threshold:
                filtered.append(paper)
        return filtered

    def _extract_int_from_text(self, text: Optional[str]) -> int:
        """从文本中提取第一个整数"""
        if not text:
            return 0
        import re
        match = re.search(r'(\d+)', str(text))
        if match:
            try:
                return int(match.group(1))
            except Exception:
                return 0
        return 0

    def _enrich_paper_metrics(self, papers: List[Paper]) -> List[Paper]:
        """计算点击量（若可能）与论文质量评分"""
        now = datetime.utcnow()
        for paper in papers:
            # 标准化引用数与点击数
            try:
                paper.citations = int(paper.citations or 0)
            except Exception:
                paper.citations = 0
            try:
                paper.clicks = int(paper.clicks or 0)
            except Exception:
                paper.clicks = 0

            if paper.clicks <= 0 and paper.citations > 0:
                # 若未提供点击量，以引用量作为近似
                paper.clicks = paper.citations

            published_dt = self._safe_parse_date(getattr(paper, 'published_date', ''))
            age_days = (now - published_dt).days if published_dt else None
            if age_days is not None and age_days < 0:
                age_days = 0

            # 计算质量分：考虑新颖性（时间）、影响力（引用）、权威性（venue）
            recency_score = 0.0
            if age_days is not None:
                recency_score = max(0.0, 1.0 - min(age_days, 365) / 365.0)

            citation_score = min(1.0, paper.citations / 200.0) if paper.citations else 0.0
            venue_bonus = 0.1 if paper.venue and paper.venue.lower() not in ('arxiv', 'google scholar') else 0.0

            paper.quality_score = round(0.5 * recency_score + 0.4 * citation_score + venue_bonus, 4)
        return papers
    def search_papers(self, keywords: str, max_papers: int = 5,
                      time_range: Optional[str] = None, sort_by: str = 'smart') -> List[Paper]:
        """并行搜索论文"""
        logger.info(f"开始搜索关键词: {keywords}, time_range={time_range}, sort_by={sort_by}")

        normalized_keywords, detected_range = self._extract_time_range_from_keywords(keywords)
        query_keywords = normalized_keywords or keywords
        normalized_time_range = self._normalize_time_range(time_range) or detected_range

        # 归一化排序方式
        sort_by_normalized = (sort_by or 'smart').strip().lower()
        allowed_sorting = {'smart', 'time', 'citations', 'clicks'}
        if sort_by_normalized not in allowed_sorting:
            sort_by_normalized = 'smart'

        arxiv_papers = []
        scholar_papers = []

        # 并行搜索ArXiv和Google Scholar
        with ThreadPoolExecutor(max_workers=2) as executor:
            arxiv_future = executor.submit(self._search_arxiv, query_keywords, max_papers)
            scholar_future = executor.submit(self._search_google_scholar, query_keywords, max_papers)

            try:
                arxiv_papers = arxiv_future.result(timeout=30)
            except Exception as e:
                logger.error(f"ArXiv搜索失败: {e}")

            try:
                scholar_papers = scholar_future.result(timeout=30)
            except Exception as e:
                logger.error(f"Google Scholar搜索失败: {e}")

        # 合并结果并去重
        all_papers = arxiv_papers + scholar_papers
        unique_papers = self._deduplicate_papers(all_papers)

        # 按时间范围过滤
        filtered_papers = self._filter_by_time_range(unique_papers, normalized_time_range)
        if normalized_time_range and not filtered_papers:
            logger.info("时间范围过滤后无结果，回退为不筛选时间")
            filtered_papers = unique_papers
            normalized_time_range = None

        # 丰富指标
        enriched_papers = self._enrich_paper_metrics(filtered_papers)

        def _paper_dt(p: Paper):
            return self._safe_parse_date(getattr(p, 'published_date', '')) or datetime(1970, 1, 1)

        if sort_by_normalized == 'citations':
            sorted_papers = sorted(enriched_papers, key=lambda x: (x.citations, _paper_dt(x)), reverse=True)
        elif sort_by_normalized == 'clicks':
            sorted_papers = sorted(enriched_papers, key=lambda x: (x.clicks, x.citations, _paper_dt(x)), reverse=True)
        elif sort_by_normalized == 'time':
            sorted_papers = sorted(enriched_papers,
                                   key=lambda x: (_paper_dt(x), x.citations, x.quality_score),
                                   reverse=True)
        else:
            # 默认：综合排序（时间 -> 质量 -> 引用 -> 点击）
            sorted_papers = sorted(
                enriched_papers,
                key=lambda x: (_paper_dt(x), x.quality_score, x.citations, x.clicks),
                reverse=True
            )

        self.papers = sorted_papers[:max_papers]
        self.last_search_metadata = {
            'time_range': normalized_time_range,
            'detected_time_range': detected_range,
            'sort_by': sort_by_normalized,
            'normalized_keywords': query_keywords
        }
        logger.info(f"找到 {len(self.papers)} 篇论文，实际排序方式：{sort_by_normalized}，时间过滤：{normalized_time_range}")
        return self.papers

    def _search_arxiv(self, keywords: str, max_papers: int) -> List[Paper]:
        """搜索ArXiv论文"""
        papers = []
        try:
            # 构建搜索查询
            query = f"all:{keywords} AND (cat:cs.AI OR cat:cs.LG OR cat:cs.CL)"

            # 搜索最近一年的论文
            search = arxiv.Search(
                query=query,
                max_results=max_papers * 2,  # 搜索更多以过滤
                sort_by=arxiv.SortCriterion.SubmittedDate,
                sort_order=arxiv.SortOrder.Descending
            )

            for result in search.results():
                paper = Paper(
                    title=result.title,
                    authors=[author.name for author in result.authors],
                    abstract=result.summary,
                    url=result.entry_id,
                    pdf_url=result.pdf_url,
                    published_date=result.published.strftime("%Y-%m-%d"),
                    venue="ArXiv"
                )
                papers.append(paper)

        except Exception as e:
            logger.error(f"ArXiv搜索失败: {e}")

        return papers

    def _search_google_scholar(self, keywords: str, max_papers: int) -> List[Paper]:
        """搜索Google Scholar论文（使用SerpAPI）"""
        papers = []

        if not self.serpapi_key:
            logger.warning("未配置SerpAPI密钥，跳过Google Scholar搜索")
            return papers

        try:
            from serpapi import GoogleSearch

            logger.info(f"开始搜索Google Scholar: {keywords}")

            # 配置SerpAPI参数
            params = {
                "engine": "google_scholar",
                "q": keywords,
                "api_key": self.serpapi_key,
                "num": max_papers * 2,  # 搜索更多以过滤
                "hl": "en",  # 语言设置为英文
                "as_ylo": "2023",  # 限制为2023年及以后的论文
            }

            search = GoogleSearch(params)
            results = search.get_dict()

            # 解析搜索结果
            organic_results = results.get("organic_results", [])
            logger.info(f"Google Scholar找到 {len(organic_results)} 篇论文")

            for result in organic_results:
                try:
                    # 提取标题
                    title = result.get("title", "")

                    # 提取作者信息
                    authors = []
                    if "publication_info" in result:
                        pub_info = result["publication_info"]
                        if "authors" in pub_info:
                            authors = [author.get("name", "") for author in pub_info["authors"]]

                    # 提取摘要
                    abstract = result.get("snippet", "")

                    # 提取链接
                    url = result.get("link", "")

                    # 提取PDF链接（如果有）
                    pdf_url = ""
                    if "resources" in result and result["resources"]:
                        pdf_url = result["resources"][0].get("link", "")

                    # 提取发表日期（使用规范化方法，避免“2410-01-01”等错误）
                    published_date = ""
                    if "publication_info" in result:
                        pub_info = result["publication_info"]
                        summary = pub_info.get("summary", "")
                        published_date = self._normalize_published_date(summary)

                    # 提取引用量
                    citations = 0
                    if "inline_links" in result:
                        inline_links = result["inline_links"]
                        if "cited_by" in inline_links:
                            cited_by = inline_links["cited_by"]
                            citations = cited_by.get("total", 0)

                    # 提取点击量（部分字段可能提供）
                    clicks = 0
                    inline_links = result.get("inline_links", {})
                    if isinstance(inline_links, dict):
                        for link_meta in inline_links.values():
                            if isinstance(link_meta, dict):
                                total_val = link_meta.get("total")
                                text_val = link_meta.get("text")
                                if isinstance(total_val, int):
                                    clicks = max(clicks, total_val)
                                elif isinstance(total_val, str):
                                    clicks = max(clicks, self._extract_int_from_text(total_val))
                                if text_val:
                                    clicks = max(clicks, self._extract_int_from_text(text_val))
                            elif isinstance(link_meta, list):
                                for item in link_meta:
                                    if isinstance(item, dict):
                                        total_val = item.get("total")
                                        text_val = item.get("text")
                                        if isinstance(total_val, int):
                                            clicks = max(clicks, total_val)
                                        elif isinstance(total_val, str):
                                            clicks = max(clicks, self._extract_int_from_text(total_val))
                                        if text_val:
                                            clicks = max(clicks, self._extract_int_from_text(text_val))
                    if clicks <= 0 and citations > 0:
                        clicks = citations

                    # 提取发表期刊/会议
                    venue = ""
                    if "publication_info" in result:
                        pub_info = result["publication_info"]
                        summary = pub_info.get("summary", "")
                        # 尝试提取期刊/会议名称
                        if "arXiv" not in summary:
                            venue = summary.split("-")[0].strip() if "-" in summary else summary

                    # 如果没有可解析的发布日期，则留空（前端显示“未知”）
                    # 注意：排序已在上游用默认最早时间处理空值
                    if not published_date:
                        published_date = ""

                    # 创建Paper对象
                    paper = Paper(
                        title=title,
                        authors=authors[:5] if authors else [],  # 最多5个作者
                        abstract=abstract,
                        url=url,
                        pdf_url=pdf_url if pdf_url else url,  # 如果没有PDF链接，使用原链接
                        published_date=published_date,
                        citations=citations,
                        venue=venue or "Google Scholar",
                        clicks=clicks
                    )
                    papers.append(paper)

                except Exception as e:
                    logger.error(f"解析Google Scholar结果失败: {e}")
                    continue

            logger.info(f"成功解析 {len(papers)} 篇Google Scholar论文")

        except ImportError:
            logger.error("未安装google-search-results库，请运行: pip install google-search-results")
        except Exception as e:
            logger.error(f"Google Scholar搜索失败: {e}")

        return papers

    def _deduplicate_papers(self, papers: List[Paper]) -> List[Paper]:
        """去重论文"""
        seen_titles = set()
        unique_papers = []

        for paper in papers:
            title_lower = paper.title.lower().strip()
            if title_lower not in seen_titles:
                seen_titles.add(title_lower)
                unique_papers.append(paper)

        return unique_papers

    # ==================== 数据集搜索方法 ====================

    def search_datasets(self, keywords: str, max_datasets: int = 5) -> List[Dataset]:
        """搜索数据集 - 仅使用Kaggle"""
        logger.info(f"开始搜索数据集: {keywords}")
        datasets = []

        # 只搜索Kaggle数据源
        try:
            kaggle_datasets = self._search_kaggle_datasets(keywords, max_datasets)
            datasets.extend(kaggle_datasets)
        except Exception as e:
            logger.error(f"Kaggle数据集搜索失败: {e}")

        # 去重并限制数量
        unique_datasets = self._deduplicate_datasets(datasets)
        self.datasets = unique_datasets[:max_datasets]
        logger.info(f"找到 {len(self.datasets)} 个数据集")
        return self.datasets

    def _search_huggingface_datasets(self, keywords: str, max_datasets: int) -> List[Dataset]:
        """搜索HuggingFace数据集"""
        datasets = []
        try:
            # 使用HuggingFace Hub API搜索数据集
            try:
                from huggingface_hub import list_datasets

                # 搜索数据集
                hf_datasets = list_datasets(
                    search=keywords,
                    limit=max_datasets
                )

                for hf_dataset in hf_datasets:
                    try:
                        dataset_id = hf_dataset.id

                        # 构建下载URLs
                        download_urls = [f"https://huggingface.co/datasets/{dataset_id}"]

                        dataset = Dataset(
                            name=hf_dataset.id,
                            description=getattr(hf_dataset, 'description', '')[:500],
                            download_urls=download_urls,
                            source="HuggingFace",
                            size="",  # 需要通过其他API获取
                            tags=getattr(hf_dataset, 'tags', [])[:5],
                            dataset_id=dataset_id
                        )
                        datasets.append(dataset)

                    except Exception as e:
                        logger.warning(f"处理HuggingFace数据集 {hf_dataset.id} 失败: {e}")
                        continue

            except ImportError:
                logger.warning("huggingface_hub库未安装，使用备用API")
                return self._search_huggingface_datasets_fallback(keywords, max_datasets)

        except Exception as e:
            logger.error(f"HuggingFace数据集搜索失败: {e}")

        return datasets

    def _search_huggingface_datasets_fallback(self, keywords: str, max_datasets: int) -> List[Dataset]:
        """HuggingFace数据集搜索备用方案"""
        datasets = []
        try:
            url = "https://huggingface.co/api/datasets"
            params = {
                "search": keywords,
                "limit": max_datasets,
                "full": "true"
            }

            response = requests.get(url, headers=self.hf_headers, params=params, timeout=30)
            response.raise_for_status()

            data = response.json()

            for item in data:
                try:
                    dataset_id = item.get('id', '')
                    if not dataset_id:
                        continue

                    # 获取数据集详情
                    detail_url = f"https://huggingface.co/api/datasets/{dataset_id}"
                    detail_response = requests.get(detail_url, headers=self.hf_headers, timeout=30)

                    if detail_response.status_code == 200:
                        detail_data = detail_response.json()

                        # 构建下载URLs
                        download_urls = []
                        if 'siblings' in detail_data:
                            for file_info in detail_data['siblings']:
                                if file_info['rfilename'].endswith(('.csv', '.json', '.txt', '.parquet')):
                                    download_url = f"https://huggingface.co/datasets/{dataset_id}/raw/main/{file_info['rfilename']}"
                                    download_urls.append(download_url)

                        if not download_urls:
                            download_urls = [f"https://huggingface.co/datasets/{dataset_id}"]

                        dataset = Dataset(
                            name=detail_data.get('id', dataset_id),
                            description=detail_data.get('description', '')[:500],
                            download_urls=download_urls,
                            source="HuggingFace",
                            size=detail_data.get('size', ''),
                            tags=detail_data.get('tags', [])[:5],
                            dataset_id=dataset_id
                        )
                        datasets.append(dataset)

                except Exception as e:
                    logger.warning(f"处理HuggingFace数据集失败: {e}")
                    continue

        except Exception as e:
            logger.error(f"HuggingFace数据集搜索备用方案失败: {e}")

        return datasets

    def _search_kaggle_datasets(self, keywords: str, max_datasets: int) -> List[Dataset]:
        """搜索Kaggle数据集 - 兼容最新API版本"""
        datasets = []
        try:
            from kaggle.api.kaggle_api_extended import KaggleApi

            api = KaggleApi()
            api.authenticate()

            # 搜索数据集
            kaggle_datasets = api.dataset_list(search=keywords)

            logger.info(f"Kaggle API返回了 {len(kaggle_datasets)} 个数据集")

            for kaggle_dataset in kaggle_datasets[:max_datasets]:
                try:
                    # 使用安全的属性获取方式
                    dataset_title = getattr(kaggle_dataset, 'title', 'Unknown Dataset')

                    # 获取ref - 这是Kaggle数据集的唯一标识符
                    dataset_ref = getattr(kaggle_dataset, 'ref', '')
                    if not dataset_ref:
                        # 备用方案：从title生成ref
                        dataset_ref = dataset_title.lower().replace(' ', '-')

                    # 构建Kaggle数据集页面URL
                    dataset_url = f"https://www.kaggle.com/datasets/{dataset_ref}"

                    # 获取描述信息
                    description = getattr(kaggle_dataset, 'subtitle', '')
                    if not description:
                        description = getattr(kaggle_dataset, 'description', f"Kaggle dataset about {keywords}")

                    # 获取其他信息
                    size = str(getattr(kaggle_dataset, 'totalBytes', 'Unknown'))
                    raw_tags = getattr(kaggle_dataset, 'tags', [])
                    license_info = getattr(kaggle_dataset, 'licenseName', 'Unknown')

                    # 安全处理tags - 提取tag名称
                    safe_tags = []
                    for tag in raw_tags:
                        if isinstance(tag, dict):
                            # 如果是字典，提取name字段
                            safe_tags.append(tag.get('name', str(tag)))
                        elif isinstance(tag, str):
                            safe_tags.append(tag)
                        else:
                            safe_tags.append(str(tag))

                    dataset_size_bytes = getattr(kaggle_dataset, 'total_bytes', None)
                    if dataset_size_bytes is None:
                        dataset_size_bytes = getattr(kaggle_dataset, '_total_bytes', 0) or 0

                    dataset = Dataset(
                        name=dataset_title,
                        description=description[:500],
                        download_urls=[dataset_url],
                        source="Kaggle",
                        size=size,
                        tags=safe_tags[:5],
                        license=license_info,
                        dataset_id=dataset_ref,
                        total_bytes=int(dataset_size_bytes or 0)
                    )
                    datasets.append(dataset)
                    logger.info(f"成功处理Kaggle数据集: {dataset_title}")

                except Exception as e:
                    logger.warning(f"处理Kaggle数据集 {getattr(kaggle_dataset, 'title', 'Unknown')} 失败: {e}")
                    continue

        except ImportError:
            logger.warning("kaggle库未安装，使用备用API")
            return self._search_kaggle_datasets_fallback(keywords, max_datasets)

        return datasets

    def _search_kaggle_datasets_fallback(self, keywords: str, max_datasets: int) -> List[Dataset]:
        """Kaggle数据集搜索备用方案"""
        datasets = []
        try:
            url = "https://www.kaggle.com/api/v1/datasets/list"
            params = {
                "search": keywords,
                "page": 1,
                "page_size": max_datasets,
                "sort_by": "hottest"
            }

            auth = (self.kaggle_username, self.kaggle_key) if self.kaggle_username and self.kaggle_key else None

            if auth:
                response = requests.get(url, params=params, auth=auth, timeout=30)
                if response.status_code == 200:
                    data = response.json()

                    for item in data:
                        try:
                            dataset_ref = f"{item['owner']}/{item['ref']}"

                            dataset = Dataset(
                                name=item.get('title', ''),
                                description=item.get('description', '')[:500],
                                download_urls=[dataset_ref],
                                source="Kaggle",
                                size=str(item.get('totalBytes', 0)),
                                tags=item.get('tags', [])[:5],
                                license=item.get('licenseName', ''),
                                dataset_id=dataset_ref,
                                total_bytes=int(item.get('totalBytes', 0) or 0)
                            )
                            datasets.append(dataset)

                        except Exception as e:
                            logger.warning(f"处理Kaggle数据集失败: {e}")
                            continue
            else:
                logger.warning("未配置Kaggle认证信息，跳过Kaggle数据集搜索")

        except Exception as e:
            logger.error(f"Kaggle数据集搜索备用方案失败: {e}")

        return datasets

    def _deduplicate_datasets(self, datasets: List[Dataset]) -> List[Dataset]:
        """去重数据集"""
        seen_names = set()
        unique_datasets = []

        for dataset in datasets:
            name_lower = dataset.name.lower().strip()
            if name_lower not in seen_names:
                seen_names.add(name_lower)
                unique_datasets.append(dataset)

        return unique_datasets

    # ==================== 下载方法 ====================

    def download_papers(self) -> List[str]:
        """并行下载论文PDF"""
        downloaded_files = []
        lock = Lock()

        def download_single_paper(paper: Paper, index: int) -> Optional[str]:
            """下载单个论文（带重试机制）"""
            # Generate filename (format: username-Conversation(conversation_number)-Search(search_number)-paper_index_title.pdf)
            prefix = ""
            if self.username and self.conversation_number:
                prefix = f"{self.username}-Conversation{self.conversation_number}-"
            if self.conversation_local_id:
                prefix = f"{prefix}Search{self.conversation_local_id}-"
            filename = f"{prefix}paper_{index + 1}_{self._sanitize_filename(paper.title)}.pdf"
            filepath = self.output_dir / filename

            if filepath.exists():
                logger.info(f"文件已存在，跳过: {filename}")
                with lock:
                    downloaded_files.append(str(filepath))
                return str(filepath)

            logger.info(f"下载论文 {index + 1}/{len(self.papers)}: {paper.title[:50]}...")

            # 尝试下载PDF（带重试机制）
            pdf_urls_to_try = [paper.pdf_url]
            
            # 如果pdf_url看起来不是PDF链接（例如是HTML页面），尝试从页面提取
            if not paper.pdf_url.endswith('.pdf') and paper.url:
                extracted_pdf = self._extract_pdf_url_from_page(paper.url)
                if extracted_pdf:
                    pdf_urls_to_try.insert(0, extracted_pdf)  # 优先尝试提取的PDF链接
            
            # 尝试下载
            for attempt, pdf_url in enumerate(pdf_urls_to_try, 1):
                try:
                    response = requests.get(pdf_url, timeout=30, stream=True, headers={'User-Agent': 'Mozilla/5.0'})
                    response.raise_for_status()
                    
                    # 检查响应内容类型
                    content_type = response.headers.get('Content-Type', '').lower()
                    if 'pdf' not in content_type and not pdf_url.endswith('.pdf'):
                        # 如果不是PDF，可能是HTML页面，继续尝试下一个URL
                        if attempt < len(pdf_urls_to_try):
                            continue
                        raise ValueError(f"响应不是PDF格式: {content_type}")

                    # 保存文件
                    with open(filepath, 'wb') as f:
                        for chunk in response.iter_content(chunk_size=8192):
                            f.write(chunk)
                    
                    # 验证文件是否为有效的PDF
                    try:
                        with open(filepath, 'rb') as f:
                            header = f.read(4)
                            if header != b'%PDF':
                                raise ValueError("下载的文件不是有效的PDF")
                    except Exception:
                        # 删除无效文件
                        if filepath.exists():
                            filepath.unlink()
                        raise ValueError("下载的文件不是有效的PDF")

                    with lock:
                        downloaded_files.append(str(filepath))
                    logger.info(f"已下载: {filename}")
                    return str(filepath)

                except Exception as e:
                    if attempt < len(pdf_urls_to_try):
                        logger.warning(f"下载尝试 {attempt} 失败，尝试下一个URL: {e}")
                        continue
                    else:
                        logger.warning(f"所有URL尝试失败: {e}")

            # 如果所有URL都失败，尝试重新搜索论文
            logger.info(f"尝试重新搜索论文PDF: {paper.title[:50]}...")
            retry_pdf_url = self._retry_search_paper_pdf(paper)
            if retry_pdf_url:
                try:
                    response = requests.get(retry_pdf_url, timeout=30, stream=True, headers={'User-Agent': 'Mozilla/5.0'})
                    response.raise_for_status()
                    
                    # 保存文件
                    with open(filepath, 'wb') as f:
                        for chunk in response.iter_content(chunk_size=8192):
                            f.write(chunk)
                    
                    # 验证文件是否为有效的PDF
                    try:
                        with open(filepath, 'rb') as f:
                            header = f.read(4)
                            if header != b'%PDF':
                                raise ValueError("下载的文件不是有效的PDF")
                    except Exception:
                        if filepath.exists():
                            filepath.unlink()
                        raise ValueError("下载的文件不是有效的PDF")

                    with lock:
                        downloaded_files.append(str(filepath))
                    logger.info(f"通过重新搜索成功下载: {filename}")
                    return str(filepath)
                except Exception as e:
                    logger.error(f"使用重新搜索的PDF链接下载失败: {e}")

            # 所有尝试都失败
            logger.error(f"下载论文失败 {paper.title[:50]}...: 所有重试方法均失败")
            return None

        # 使用线程池并行下载
        with ThreadPoolExecutor(max_workers=self.max_workers_download) as executor:
            futures = [
                executor.submit(download_single_paper, paper, i)
                for i, paper in enumerate(self.papers)
            ]

            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    logger.error(f"下载任务异常: {e}")

        return downloaded_files

    def download_datasets(self) -> List[str]:
        """并行下载数据集"""
        if not self.datasets:
            logger.warning("没有可下载的数据集")
            return []

        downloaded_files = []
        lock = Lock()
        MAX_AUTO_DOWNLOAD_SIZE = 100 * 1024 * 1024  # 100MB 自动下载阈值

        def download_single_dataset(dataset: Dataset, index: int) -> List[str]:
            """下载单个数据集"""
            try:
                logger.info(f"下载数据集 {index + 1}/{len(self.datasets)}: {dataset.name}")

                dataset_total_bytes = getattr(dataset, 'total_bytes', 0) or 0
                if dataset_total_bytes > MAX_AUTO_DOWNLOAD_SIZE:
                    logger.info(
                        f"数据集 {dataset.name} 大小约 {dataset_total_bytes / (1024 * 1024):.2f}MB，超过100MB，跳过自动下载，仅提供下载链接。")
                    if hasattr(dataset, '__dict__'):
                        dataset.__dict__['auto_download_skipped'] = True
                    elif isinstance(dataset, dict):
                        dataset['auto_download_skipped'] = True
                    return []

                dataset_files = []

                # 生成数据集目录
                prefix = self._get_filename_prefix()
                dataset_name_clean = self._sanitize_filename(dataset.name)
                dataset_folder = self.output_dir / f"{prefix}dataset_{index + 1}_{dataset_name_clean}"
                dataset_folder.mkdir(exist_ok=True)

                # 根据数据源使用不同的下载方法（仅支持Kaggle）
                if dataset.source == "Kaggle":
                    dataset_files = self._download_kaggle_dataset(dataset, dataset_folder)
                else:
                    # 对于非Kaggle数据源，使用通用下载方法
                    dataset_files = self._download_generic_dataset(dataset, dataset_folder)

                # 关键修改：创建ZIP文件
                zip_files = []
                if dataset_files:
                    import zipfile
                    zip_filename = f"{prefix}dataset_{index + 1}_{dataset_name_clean}.zip"
                    zip_path = self.output_dir / zip_filename

                    try:
                        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                            for file_path in dataset_files:
                                file_path_obj = Path(file_path)
                                if file_path_obj.exists() and file_path_obj.is_file():
                                    # 在ZIP中使用相对路径
                                    arcname = file_path_obj.name
                                    zip_file.write(file_path, arcname)

                        logger.info(f"已创建数据集ZIP文件: {zip_filename}")
                        zip_files.append(str(zip_path))
                    except Exception as e:
                        logger.error(f"创建ZIP文件失败: {e}")
                        # 如果ZIP创建失败，返回原始文件
                        zip_files.extend(dataset_files)

                with lock:
                    downloaded_files.extend(zip_files if zip_files else dataset_files)

                return zip_files if zip_files else dataset_files

            except Exception as e:
                logger.error(f"下载数据集失败 {dataset.name}: {e}")
                return []

        # 使用线程池并行下载（添加超时保护）
        all_downloaded_files = []
        with ThreadPoolExecutor(max_workers=min(self.max_workers_download, len(self.datasets))) as executor:
            futures = {
                executor.submit(download_single_dataset, dataset, i): (i, dataset.name)
                for i, dataset in enumerate(self.datasets)
            }

            for future in as_completed(futures, timeout=180):  # 总超时3分钟（3个数据集 * 30秒 + 缓冲）
                try:
                    files = future.result(timeout=35)  # 单个任务超时35秒（略大于30秒，给一些缓冲）
                    all_downloaded_files.extend(files)
                    idx, name = futures[future]
                    logger.info(f"数据集 {idx + 1}/{len(self.datasets)} ({name}) 下载完成")
                except TimeoutError as e:
                    idx, name = futures[future]
                    logger.error(f"数据集 {idx + 1}/{len(self.datasets)} ({name}) 下载超时: {e}")
                except Exception as e:
                    idx, name = futures[future]
                    logger.error(f"数据集 {idx + 1}/{len(self.datasets)} ({name}) 下载任务异常: {e}")

        logger.info(f"成功下载 {len(all_downloaded_files)} 个数据集文件")
        return all_downloaded_files

    def _download_huggingface_dataset(self, dataset: Dataset, dataset_folder: Path) -> List[str]:
        """下载HuggingFace数据集（优化版：只下载必要文件，限制大小）"""
        dataset_files = []
        # 文件大小限制：单个文件最大100MB，总大小最大100MB
        MAX_SINGLE_FILE_SIZE = 100 * 1024 * 1024  # 100MB
        MAX_TOTAL_SIZE = 100 * 1024 * 1024  # 100MB
        total_downloaded = 0
        
        # 检查 dataset_id 是否有效
        if not dataset.dataset_id or not dataset.dataset_id.strip():
            logger.warning(f"数据集 {dataset.name} 的 dataset_id 为空，使用备用下载方法")
            return self._download_huggingface_fallback(dataset, dataset_folder)
        
        try:
            # 使用huggingface_hub库下载
            try:
                from huggingface_hub import hf_hub_download, list_repo_files
                from huggingface_hub.utils import HfHubHTTPError

                logger.info(f"使用huggingface_hub下载数据集: {dataset.dataset_id}")

                local_dir = dataset_folder / "huggingface_dataset"
                local_dir.mkdir(exist_ok=True)

                # 获取仓库文件列表
                try:
                    repo_files = list_repo_files(
                        repo_id=dataset.dataset_id,
                        repo_type="dataset",
                        token=self.huggingface_token
                    )
                    logger.info(f"数据集包含 {len(repo_files)} 个文件")
                except Exception as e:
                    logger.warning(f"无法获取文件列表: {e}，使用备用下载方法")
                    return self._download_huggingface_fallback(dataset, dataset_folder)

                # 优先下载的文件类型（按优先级）
                priority_patterns = [
                    r'README\.md$',
                    r'README\.txt$',
                    r'\.json$',
                    r'\.jsonl$',
                    r'\.csv$',
                    r'\.tsv$',
                    r'\.txt$',
                    r'\.md$',
                    r'\.py$',
                    r'\.yaml$',
                    r'\.yml$',
                ]

                # 需要跳过的文件类型（通常很大）
                skip_patterns = [
                    r'\.parquet$',
                    r'\.arrow$',
                    r'\.feather$',
                    r'\.h5$',
                    r'\.hdf5$',
                    r'\.pkl$',
                    r'\.pickle$',
                    r'\.bin$',
                    r'\.safetensors$',
                ]

                import re
                import os

                # 按优先级排序文件
                priority_files = []
                other_files = []
                skip_files = []

                for file_path in repo_files:
                    file_name = os.path.basename(file_path)
                    # 检查是否需要跳过
                    if any(re.search(pattern, file_name, re.IGNORECASE) for pattern in skip_patterns):
                        skip_files.append(file_path)
                        continue
                    
                    # 检查优先级
                    matched = False
                    for pattern in priority_patterns:
                        if re.search(pattern, file_name, re.IGNORECASE):
                            priority_files.append(file_path)
                            matched = True
                            break
                    
                    if not matched:
                        other_files.append(file_path)

                # 先下载优先级文件，然后下载其他文件（限制数量）
                files_to_download = priority_files[:10] + other_files[:5]  # 最多下载15个文件
                
                logger.info(f"将下载 {len(files_to_download)} 个文件（跳过 {len(skip_files)} 个大文件）")

                for file_path in files_to_download:
                    if total_downloaded >= MAX_TOTAL_SIZE:
                        logger.warning(f"已达到总大小限制 ({MAX_TOTAL_SIZE / 1024 / 1024:.1f}MB)，停止下载")
                        break

                    try:
                        # 检查文件大小（如果可能）
                        try:
                            from huggingface_hub import get_paths_info
                            file_info = get_paths_info(
                                repo_id=dataset.dataset_id,
                                paths=[file_path],
                                repo_type="dataset",
                                token=self.huggingface_token
                            )
                            if file_info and len(file_info) > 0:
                                file_size = file_info[0].size if hasattr(file_info[0], 'size') else None
                                if file_size and file_size > MAX_SINGLE_FILE_SIZE:
                                    logger.warning(f"跳过大文件: {file_path} ({file_size / 1024 / 1024:.1f}MB)")
                                    continue
                        except:
                            pass  # 如果无法获取大小信息，继续下载

                        # 下载文件
                        logger.info(f"下载文件: {file_path}")
                        downloaded_path = hf_hub_download(
                            repo_id=dataset.dataset_id,
                            filename=file_path,
                            repo_type="dataset",
                            local_dir=local_dir,
                            token=self.huggingface_token,
                            timeout=300  # 5分钟超时
                        )

                        # 检查实际下载的文件大小
                        if os.path.exists(downloaded_path):
                            file_size = os.path.getsize(downloaded_path)
                            if file_size > MAX_SINGLE_FILE_SIZE:
                                logger.warning(f"文件过大 ({file_size / 1024 / 1024:.1f}MB)，删除: {file_path}")
                                os.remove(downloaded_path)
                                continue
                            
                            total_downloaded += file_size
                            dataset_files.append(downloaded_path)
                            logger.info(f"已下载: {file_path} ({file_size / 1024 / 1024:.1f}MB)")

                    except HfHubHTTPError as e:
                        if e.status_code == 404:
                            logger.warning(f"文件不存在: {file_path}")
                        else:
                            logger.error(f"下载文件失败 {file_path}: {e}")
                        continue
                    except Exception as e:
                        logger.error(f"下载文件失败 {file_path}: {e}")
                        continue

            except ImportError:
                logger.warning("huggingface_hub库未安装，使用备用下载方法")
                return self._download_huggingface_fallback(dataset, dataset_folder)

        except Exception as e:
            logger.error(f"HuggingFace数据集下载失败 {dataset.name}: {e}")
            # 备用方案：直接下载文件
            return self._download_huggingface_fallback(dataset, dataset_folder)

        logger.info(f"数据集下载完成，共下载 {len(dataset_files)} 个文件，总大小 {total_downloaded / 1024 / 1024:.1f}MB")
        return dataset_files

    def _download_huggingface_fallback(self, dataset: Dataset, dataset_folder: Path) -> List[str]:
        """HuggingFace数据集下载备用方案（带大小限制）"""
        dataset_files = []
        MAX_SINGLE_FILE_SIZE = 100 * 1024 * 1024  # 100MB
        MAX_TOTAL_SIZE = 100 * 1024 * 1024  # 100MB
        total_downloaded = 0
        
        # 检查 download_urls 是否有效
        if not dataset.download_urls or len(dataset.download_urls) == 0:
            logger.error(f"数据集 {dataset.name} 没有可用的下载链接")
            return []
        
        for i, url in enumerate(dataset.download_urls[:3]):  # 最多下载3个文件
            if total_downloaded >= MAX_TOTAL_SIZE:
                logger.warning(f"已达到总大小限制 ({MAX_TOTAL_SIZE / 1024 / 1024:.1f}MB)，停止下载")
                break
                
            try:
                filename = f"huggingface_file_{i + 1}_{Path(url).name if Path(url).name else 'data'}"
                filepath = dataset_folder / filename

                # 先检查文件大小（通过HEAD请求）
                try:
                    if "/raw/" in url:
                        head_response = requests.head(url, headers=self.hf_headers, timeout=30, allow_redirects=True)
                    else:
                        head_response = requests.head(url, timeout=30, allow_redirects=True)
                    
                    content_length = head_response.headers.get('Content-Length')
                    if content_length:
                        file_size = int(content_length)
                        if file_size > MAX_SINGLE_FILE_SIZE:
                            logger.warning(f"跳过大文件: {filename} ({file_size / 1024 / 1024:.1f}MB)")
                            continue
                except:
                    pass  # 如果无法获取大小，继续下载

                if "/raw/" in url:
                    response = requests.get(url, headers=self.hf_headers, timeout=300, stream=True)
                else:
                    response = requests.get(url, timeout=300, stream=True)

                response.raise_for_status()

                downloaded_size = 0
                with open(filepath, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                            downloaded_size += len(chunk)
                            # 检查下载大小
                            if downloaded_size > MAX_SINGLE_FILE_SIZE:
                                logger.warning(f"文件过大 ({downloaded_size / 1024 / 1024:.1f}MB)，停止下载: {filename}")
                                f.close()
                                if filepath.exists():
                                    filepath.unlink()
                                break
                            
                            if total_downloaded + downloaded_size > MAX_TOTAL_SIZE:
                                logger.warning(f"将达到总大小限制，停止下载: {filename}")
                                f.close()
                                if filepath.exists():
                                    filepath.unlink()
                                break

                # 检查最终文件大小
                if filepath.exists():
                    final_size = filepath.stat().st_size
                    if final_size > MAX_SINGLE_FILE_SIZE:
                        logger.warning(f"文件过大 ({final_size / 1024 / 1024:.1f}MB)，删除: {filename}")
                        filepath.unlink()
                        continue
                    
                    total_downloaded += final_size
                    dataset_files.append(str(filepath))
                    logger.info(f"已下载HuggingFace文件: {filename} ({final_size / 1024 / 1024:.1f}MB)")

            except Exception as e:
                logger.error(f"下载HuggingFace文件失败 {url}: {e}")
                continue

        logger.info(f"备用下载完成，共下载 {len(dataset_files)} 个文件，总大小 {total_downloaded / 1024 / 1024:.1f}MB")
        return dataset_files

    def _download_kaggle_dataset(self, dataset: Dataset, dataset_folder: Path) -> List[str]:
        """下载Kaggle数据集（带大小限制）"""
        dataset_files = []
        MAX_SINGLE_FILE_SIZE = 100 * 1024 * 1024  # 100MB
        MAX_TOTAL_SIZE = 100 * 1024 * 1024  # 100MB
        total_downloaded = 0
        
        # 检查 dataset_id 是否有效
        if not dataset.dataset_id or not dataset.dataset_id.strip():
            logger.warning(f"数据集 {dataset.name} 的 dataset_id 为空，使用备用下载方法")
            return self._download_kaggle_fallback(dataset, dataset_folder)
        
        try:
            # 使用Kaggle官方API下载
            try:
                from kaggle.api.kaggle_api_extended import KaggleApi

                api = KaggleApi()
                api.authenticate()

                logger.info(f"使用Kaggle API下载数据集: {dataset.dataset_id}")

                # 下载数据集（使用线程超时保护）
                from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
                import threading
                
                download_result = [None]
                download_exception = [None]
                
                def download_task():
                    try:
                        api.dataset_download_files(
                            dataset.dataset_id,
                            path=dataset_folder,
                            unzip=True,  # 自动解压
                            quiet=False
                        )
                        download_result[0] = True
                    except Exception as e:
                        download_exception[0] = e
                
                # 在单独线程中执行下载，设置30秒超时
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(download_task)
                    try:
                        future.result(timeout=30)  # 30秒超时
                    except FutureTimeoutError:
                        logger.warning(f"Kaggle API下载超时: {dataset.dataset_id}，使用备用下载方法")
                        return self._download_kaggle_fallback(dataset, dataset_folder)
                    except Exception as e:
                        if download_exception[0]:
                            logger.warning(f"Kaggle API下载失败: {download_exception[0]}，使用备用下载方法")
                        else:
                            logger.warning(f"Kaggle API下载失败: {e}，使用备用下载方法")
                        return self._download_kaggle_fallback(dataset, dataset_folder)
                
                if not download_result[0]:
                    logger.warning(f"Kaggle API下载未完成: {dataset.dataset_id}，使用备用下载方法")
                    return self._download_kaggle_fallback(dataset, dataset_folder)

                # 记录所有下载的文件，并检查大小
                for file_path in dataset_folder.rglob("*"):
                    if file_path.is_file():
                        file_size = file_path.stat().st_size
                        if file_size > MAX_SINGLE_FILE_SIZE:
                            logger.warning(f"文件过大 ({file_size / 1024 / 1024:.1f}MB)，删除: {file_path.name}")
                            file_path.unlink()
                            continue
                        
                        if total_downloaded + file_size > MAX_TOTAL_SIZE:
                            logger.warning(f"将达到总大小限制，删除: {file_path.name}")
                            file_path.unlink()
                            continue
                        
                        total_downloaded += file_size
                        dataset_files.append(str(file_path))
                        logger.info(f"已下载Kaggle文件: {file_path.name} ({file_size / 1024 / 1024:.1f}MB)")

            except ImportError:
                logger.warning("kaggle库未安装，使用备用下载方法")
                return self._download_kaggle_fallback(dataset, dataset_folder)

        except Exception as e:
            logger.error(f"Kaggle数据集下载失败 {dataset.name}: {e}")
            # 备用方案
            return self._download_kaggle_fallback(dataset, dataset_folder)

        logger.info(f"Kaggle下载完成，共下载 {len(dataset_files)} 个文件，总大小 {total_downloaded / 1024 / 1024:.1f}MB")
        return dataset_files

    def _download_kaggle_fallback(self, dataset: Dataset, dataset_folder: Path) -> List[str]:
        """Kaggle数据集下载备用方案（带大小限制）"""
        dataset_files = []
        MAX_SINGLE_FILE_SIZE = 100 * 1024 * 1024  # 100MB
        MAX_TOTAL_SIZE = 100 * 1024 * 1024  # 100MB
        total_downloaded = 0
        
        # 检查 download_urls 是否有效
        if not dataset.download_urls or len(dataset.download_urls) == 0:
            logger.error(f"数据集 {dataset.name} 没有可用的下载链接")
            return []
        
        for i, url in enumerate(dataset.download_urls[:3]):
            if total_downloaded >= MAX_TOTAL_SIZE:
                logger.warning(f"已达到总大小限制 ({MAX_TOTAL_SIZE / 1024 / 1024:.1f}MB)，停止下载")
                break
                
            try:
                filename = f"kaggle_file_{i + 1}.zip"  # Kaggle下载通常是zip文件
                filepath = dataset_folder / filename

                # 先检查文件大小（通过HEAD请求）
                try:
                    auth = (self.kaggle_username, self.kaggle_key) if self.kaggle_username and self.kaggle_key else None
                    head_response = requests.head(url, auth=auth, timeout=30, allow_redirects=True)
                    content_length = head_response.headers.get('Content-Length')
                    if content_length:
                        file_size = int(content_length)
                        if file_size > MAX_SINGLE_FILE_SIZE:
                            logger.warning(f"跳过大文件: {filename} ({file_size / 1024 / 1024:.1f}MB)")
                            continue
                except:
                    pass  # 如果无法获取大小，继续下载

                auth = (self.kaggle_username, self.kaggle_key) if self.kaggle_username and self.kaggle_key else None
                response = requests.get(url, auth=auth, timeout=300, stream=True)
                response.raise_for_status()

                downloaded_size = 0
                with open(filepath, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                            downloaded_size += len(chunk)
                            # 检查下载大小
                            if downloaded_size > MAX_SINGLE_FILE_SIZE:
                                logger.warning(f"文件过大 ({downloaded_size / 1024 / 1024:.1f}MB)，停止下载: {filename}")
                                f.close()
                                if filepath.exists():
                                    filepath.unlink()
                                break
                            
                            if total_downloaded + downloaded_size > MAX_TOTAL_SIZE:
                                logger.warning(f"将达到总大小限制，停止下载: {filename}")
                                f.close()
                                if filepath.exists():
                                    filepath.unlink()
                                break

                # 检查最终文件大小
                if not filepath.exists():
                    continue
                    
                final_size = filepath.stat().st_size
                if final_size > MAX_SINGLE_FILE_SIZE:
                    logger.warning(f"文件过大 ({final_size / 1024 / 1024:.1f}MB)，删除: {filename}")
                    filepath.unlink()
                    continue

                total_downloaded += final_size
                dataset_files.append(str(filepath))
                logger.info(f"已下载Kaggle文件: {filename} ({final_size / 1024 / 1024:.1f}MB)")

                # 解压文件（只解压小文件）
                try:
                    extract_path = dataset_folder / "extracted"
                    extract_path.mkdir(exist_ok=True)

                    with zipfile.ZipFile(filepath, 'r') as zip_ref:
                        # 检查zip文件中的文件大小
                        zip_info_list = zip_ref.infolist()
                        total_extract_size = sum(info.file_size for info in zip_info_list)
                        
                        if total_extract_size > MAX_TOTAL_SIZE - total_downloaded:
                            logger.warning(f"解压后文件总大小过大 ({total_extract_size / 1024 / 1024:.1f}MB)，跳过解压")
                        else:
                            zip_ref.extractall(extract_path)
                            logger.info(f"已解压到: {extract_path}")

                            # 添加解压后的文件（检查大小）
                            for extracted_file in extract_path.rglob("*"):
                                if extracted_file.is_file():
                                    ext_size = extracted_file.stat().st_size
                                    if ext_size > MAX_SINGLE_FILE_SIZE:
                                        logger.warning(f"解压文件过大 ({ext_size / 1024 / 1024:.1f}MB)，删除: {extracted_file.name}")
                                        extracted_file.unlink()
                                        continue
                                    
                                    if total_downloaded + ext_size > MAX_TOTAL_SIZE:
                                        logger.warning(f"将达到总大小限制，删除: {extracted_file.name}")
                                        extracted_file.unlink()
                                        continue
                                    
                                    total_downloaded += ext_size
                                    dataset_files.append(str(extracted_file))

                except Exception as e:
                    logger.warning(f"解压Kaggle文件失败: {e}")

            except Exception as e:
                logger.error(f"下载Kaggle文件失败 {url}: {e}")
                continue

        logger.info(f"Kaggle备用下载完成，共下载 {len(dataset_files)} 个文件，总大小 {total_downloaded / 1024 / 1024:.1f}MB")
        return dataset_files

    def _download_generic_dataset(self, dataset: Dataset, dataset_folder: Path) -> List[str]:
        """下载通用数据集（带大小限制）"""
        dataset_files = []
        MAX_SINGLE_FILE_SIZE = 500 * 1024 * 1024  # 500MB
        MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024  # 2GB
        total_downloaded = 0
        
        # 检查 download_urls 是否有效
        if not dataset.download_urls or len(dataset.download_urls) == 0:
            logger.error(f"数据集 {dataset.name} 没有可用的下载链接")
            return []
        
        for i, url in enumerate(dataset.download_urls[:3]):
            if total_downloaded >= MAX_TOTAL_SIZE:
                logger.warning(f"已达到总大小限制 ({MAX_TOTAL_SIZE / 1024 / 1024:.1f}MB)，停止下载")
                break
                
            try:
                filename = f"data_file_{i + 1}_{Path(url).name if Path(url).name else 'dataset'}"
                filepath = dataset_folder / filename

                # 先检查文件大小（通过HEAD请求）
                try:
                    head_response = requests.head(url, timeout=30, allow_redirects=True)
                    content_length = head_response.headers.get('Content-Length')
                    if content_length:
                        file_size = int(content_length)
                        if file_size > MAX_SINGLE_FILE_SIZE:
                            logger.warning(f"跳过大文件: {filename} ({file_size / 1024 / 1024:.1f}MB)")
                            continue
                except:
                    pass  # 如果无法获取大小，继续下载

                response = requests.get(url, timeout=300, stream=True)
                response.raise_for_status()

                downloaded_size = 0
                with open(filepath, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                            downloaded_size += len(chunk)
                            # 检查下载大小
                            if downloaded_size > MAX_SINGLE_FILE_SIZE:
                                logger.warning(f"文件过大 ({downloaded_size / 1024 / 1024:.1f}MB)，停止下载: {filename}")
                                f.close()
                                if filepath.exists():
                                    filepath.unlink()
                                break
                            
                            if total_downloaded + downloaded_size > MAX_TOTAL_SIZE:
                                logger.warning(f"将达到总大小限制，停止下载: {filename}")
                                f.close()
                                if filepath.exists():
                                    filepath.unlink()
                                break

                # 检查最终文件大小
                if filepath.exists():
                    final_size = filepath.stat().st_size
                    if final_size > MAX_SINGLE_FILE_SIZE:
                        logger.warning(f"文件过大 ({final_size / 1024 / 1024:.1f}MB)，删除: {filename}")
                        filepath.unlink()
                        continue
                    
                    total_downloaded += final_size
                    dataset_files.append(str(filepath))
                    logger.info(f"已下载通用文件: {filename} ({final_size / 1024 / 1024:.1f}MB)")

            except Exception as e:
                logger.error(f"下载通用文件失败 {url}: {e}")
                continue

        logger.info(f"通用下载完成，共下载 {len(dataset_files)} 个文件，总大小 {total_downloaded / 1024 / 1024:.1f}MB")
        return dataset_files

    # ==================== 工具方法 ====================

    def _contains_chinese(self, text: str) -> bool:
        """判断文本是否包含中文字符"""
        if not text:
            return False
        return any('\u4e00' <= ch <= '\u9fff' for ch in str(text))

    def _force_translate_to_english(self, text: str, context: str = "") -> str:
        """Force translate Chinese content to English"""
        try:
            prompt = f"""
CRITICAL: You MUST translate the following content into fluent English ONLY. Never output Chinese, Japanese, Korean, or any other non-English language.

Context: {context}

Content to translate:
{text}

IMPORTANT: 
- Translate all Chinese text to English
- Preserve the original format and structure
- Keep technical terms accurate
- Output ONLY the translated English text, no explanations or notes
"""
            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "You are a professional translator. CRITICAL REQUIREMENT: You MUST ALWAYS output English ONLY. Never use Chinese, Japanese, Korean, or any other non-English language. Translate all non-English content to English while preserving format and technical accuracy."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=2000,
                temperature=0.2
            )
            translated = response.choices[0].message.content.strip()
            # Remove any potential Chinese that might still be in the response
            if self._contains_chinese(translated):
                logger.warning(f"Translation still contains Chinese, attempting second pass")
                # Try one more time with even stricter prompt
                prompt2 = f"Translate this to English ONLY. Remove all Chinese characters: {translated[:500]}"
                response2 = self.client.chat.completions.create(
                    model="deepseek-chat",
                    messages=[
                        {"role": "system", "content": "You are a translator. Output English ONLY. No Chinese allowed."},
                        {"role": "user", "content": prompt2}
                    ],
                    max_tokens=1000,
                    temperature=0.1
                )
                translated = response2.choices[0].message.content.strip()
            return translated
        except Exception as e:
            logger.error(f"English translation failed: {e}")
            # Return a placeholder if translation fails
            return f"[Translation failed: {context}]"

    def _extract_pdf_url_from_page(self, url: str) -> Optional[str]:
        """从论文页面URL中提取PDF下载链接（支持NeurIPS、OpenReview等常见会议网站）"""
        try:
            # 处理NeurIPS会议网站
            if 'proceedings.neurips.cc' in url or 'neurips.cc' in url:
                # NeurIPS的PDF链接格式：将-Abstract-Conference.html替换为.pdf
                if '-Abstract-' in url:
                    pdf_url = url.replace('-Abstract-Conference.html', '.pdf')
                    pdf_url = pdf_url.replace('-Abstract.html', '.pdf')
                    return pdf_url
                # 或者尝试从页面中提取
                try:
                    response = requests.get(url, timeout=15, headers={'User-Agent': 'Mozilla/5.0'})
                    if response.status_code == 200:
                        soup = BeautifulSoup(response.text, 'html.parser')
                        # 查找PDF链接
                        pdf_links = soup.find_all('a', href=re.compile(r'\.pdf$'))
                        if pdf_links:
                            pdf_href = pdf_links[0].get('href')
                            if pdf_href:
                                if pdf_href.startswith('http'):
                                    return pdf_href
                                elif pdf_href.startswith('/'):
                                    from urllib.parse import urljoin
                                    return urljoin(url, pdf_href)
                except Exception as e:
                    logger.debug(f"从NeurIPS页面提取PDF链接失败: {e}")

            # 处理OpenReview网站
            if 'openreview.net' in url:
                # OpenReview的PDF链接通常在页面中
                try:
                    response = requests.get(url, timeout=15, headers={'User-Agent': 'Mozilla/5.0'})
                    if response.status_code == 200:
                        soup = BeautifulSoup(response.text, 'html.parser')
                        # 查找PDF链接
                        pdf_links = soup.find_all('a', href=re.compile(r'\.pdf|pdf'))
                        for link in pdf_links:
                            href = link.get('href', '')
                            if 'pdf' in href.lower():
                                if href.startswith('http'):
                                    return href
                                elif href.startswith('/'):
                                    from urllib.parse import urljoin
                                    return urljoin(url, href)
                except Exception as e:
                    logger.debug(f"从OpenReview页面提取PDF链接失败: {e}")

            # 通用方法：尝试从页面中查找PDF链接
            try:
                response = requests.get(url, timeout=15, headers={'User-Agent': 'Mozilla/5.0'})
                if response.status_code == 200:
                    soup = BeautifulSoup(response.text, 'html.parser')
                    # 查找所有可能的PDF链接
                    pdf_links = soup.find_all('a', href=re.compile(r'\.pdf$|pdf', re.I))
                    for link in pdf_links:
                        href = link.get('href', '')
                        text = link.get_text().lower()
                        if 'pdf' in text or href.endswith('.pdf'):
                            if href.startswith('http'):
                                return href
                            elif href.startswith('/'):
                                from urllib.parse import urljoin
                                return urljoin(url, href)
            except Exception as e:
                logger.debug(f"从页面提取PDF链接失败: {e}")

        except Exception as e:
            logger.debug(f"提取PDF链接时出错: {e}")

        return None

    def _retry_search_paper_pdf(self, paper: Paper) -> Optional[str]:
        """重新搜索论文的PDF链接（使用ArXiv）"""
        try:
            logger.info(f"尝试重新搜索论文PDF: {paper.title[:50]}...")
            
            # 使用论文标题搜索ArXiv
            search_query = f"ti:{paper.title}"
            search = arxiv.Search(
                query=search_query,
                max_results=5,
                sort_by=arxiv.SortCriterion.Relevance
            )
            
            results = list(search.results())
            if results:
                # 找到最匹配的结果
                for result in results:
                    # 简单匹配标题相似度
                    if result.title.lower().strip() == paper.title.lower().strip():
                        logger.info(f"在ArXiv找到匹配论文: {result.title}")
                        return result.pdf_url
                    # 或者检查标题是否包含关键词
                    paper_keywords = set(paper.title.lower().split())
                    result_keywords = set(result.title.lower().split())
                    if len(paper_keywords & result_keywords) >= 3:  # 至少3个共同词
                        logger.info(f"在ArXiv找到相似论文: {result.title}")
                        return result.pdf_url
                
                # 如果没有精确匹配，返回第一个结果的PDF链接
                if results:
                    logger.info(f"使用ArXiv搜索结果: {results[0].title}")
                    return results[0].pdf_url
        except Exception as e:
            logger.warning(f"重新搜索论文PDF失败: {e}")
        
        return None

    def _sanitize_filename(self, filename: str) -> str:
        """清理文件名"""
        # 移除或替换非法字符
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        filename = filename[:50]  # 限制长度
        return filename.strip()

    def _get_filename_prefix(self) -> str:
        """Get filename prefix"""
        prefix = ""
        if self.username and self.conversation_number:
            prefix = f"{self.username}-Conversation{self.conversation_number}-"
        if self.conversation_local_id:
            prefix = f"{prefix}Search{self.conversation_local_id}-"
        return prefix

    def _normalize_published_date(self, text: str) -> str:
        """从任意文本中提取并规范化日期为YYYY-MM-DD，避免出现2410-01-01之类错误。
        处理规则（按优先级）：
        - 匹配 YYYY[-/]MM[-/]DD
        - 匹配 YYYY
        - 匹配 YY[-/]MM[-/]DD -> 20YY
        - 范围校验：年份必须在[1950, 2100]，否则返回空
        """
        try:
            if not text:
                return ""
            import re
            s = str(text)
            # 1) YYYY[-/]MM[-/]DD
            m = re.search(r'(?P<y>\\d{4})[\\-/](?P<m>\\d{1,2})[\\-/](?P<d>\\d{1,2})', s)
            if m:
                y = int(m.group('y')); mth = int(m.group('m')); d = int(m.group('d'))
                if 1950 <= y <= 2100 and 1 <= mth <= 12 and 1 <= d <= 31:
                    return f"{y:04d}-{mth:02d}-{d:02d}"
            # 2) YYYY
            m = re.search(r'(?P<y>\\d{4})', s)
            if m:
                y = int(m.group('y'))
                if 1950 <= y <= 2100:
                    return f"{y:04d}-01-01"
            # 3) YY[-/]MM[-/]DD -> 20YY
            m = re.search(r'(?P<y>\\d{2})[\\-/](?P<m>\\d{1,2})[\\-/](?P<d>\\d{1,2})', s)
            if m:
                y = 2000 + int(m.group('y'))
                mth = int(m.group('m')); d = int(m.group('d'))
                if 2000 <= y <= 2099 and 1 <= mth <= 12 and 1 <= d <= 31:
                    return f"{y:04d}-{mth:02d}-{d:02d}"
        except:
            pass
        return ""

    def _extract_pdf_text(self, pdf_path: Path) -> str:
        """提取PDF文本内容"""
        try:
            with open(pdf_path, 'rb') as file:
                pdf_reader = PyPDF2.PdfReader(file)
                text = ""

                # 只读取前几页以避免token限制
                max_pages = min(5, len(pdf_reader.pages))
                for page_num in range(max_pages):
                    page = pdf_reader.pages[page_num]
                    text += page.extract_text() + "\n"

                return text[:8000]  # 限制文本长度

        except Exception as e:
            logger.error(f"PDF文本提取失败: {e}")
            return ""

    # ==================== LLM分析方法 ====================

    def extract_summaries(self, search_type: str = 'papers'):
        """并行使用LLM提取论文摘要或数据集介绍"""

        logger.info(
            f"extract_summaries开始: search_type={search_type}, papers数量={len(self.papers)}, datasets数量={len(self.datasets)}")

        if search_type == 'papers':
            items = self.papers  # 使用 self.papers
            process_func = self._process_single_paper
        elif search_type == 'datasets':
            items = self.datasets  # 使用 self.datasets
            process_func = self._process_single_dataset
        else:
            logger.error(f"不支持的搜索类型: {search_type}")
            return []

        # 使用线程池并行处理（避免API限流）
        processed_items = [None] * len(items)

        with ThreadPoolExecutor(max_workers=self.max_workers_analysis) as executor:
            futures = {
                executor.submit(process_func, item, i): i
                for i, item in enumerate(items)
            }

            for future in as_completed(futures):
                index = futures[future]
                try:
                    processed_items[index] = future.result()
                except Exception as e:
                    logger.error(f"处理任务异常: {e}")
                    processed_items[index] = items[index]

        # 更新对应的列表
        if search_type == 'papers':
            self.papers = [p for p in processed_items if p is not None]
            logger.info(f"论文处理完成: 最终papers数量={len(self.papers)}")  # 添加调试
            return self.papers
        else:
            self.datasets = [d for d in processed_items if d is not None]
            logger.info(f"数据集处理完成: 最终datasets数量={len(self.datasets)}")  # 添加调试
            return self.datasets



    def _process_single_paper(self, paper: Paper, index: int) -> Paper:
        """处理单个论文"""
        try:
            logger.info(f"处理论文 {index + 1}: {paper.title[:50]}...")

            # 生成文件名
            prefix = self._get_filename_prefix()
            pdf_path = self.output_dir / f"{prefix}paper_{index + 1}_{self._sanitize_filename(paper.title)}.pdf"

            if pdf_path.exists():
                # 提取PDF文本
                pdf_text = self._extract_pdf_text(pdf_path)

                # 使用LLM生成摘要
                summary = self._generate_summary_with_llm(paper.title, paper.abstract, pdf_text)
                paper.summary = summary

                # 提取关键贡献
                contributions = self._extract_contributions_with_llm(paper.title, pdf_text)
                paper.key_contributions = contributions
            else:
                logger.warning(f"PDF文件不存在: {pdf_path}")
                # 如果没有PDF，使用摘要生成简单介绍
                paper.summary = self._generate_summary_with_llm(paper.title, paper.abstract, "")

            logger.info(f"完成处理论文: {paper.title[:50]}...")
            return paper

        except Exception as e:
            logger.error(f"处理论文失败 {paper.title}: {e}")
            return paper

    def _process_single_dataset(self, dataset: Dataset, index: int) -> Dataset:
        """处理单个数据集"""
        try:
            logger.info(f"处理数据集 {index + 1}: {dataset.name}")

            # 生成数据集详细描述
            description = self._generate_dataset_description_with_llm(
                dataset.name,
                dataset.source,
                dataset.description,
                dataset.format,
                dataset.size,
                dataset.tags,
                dataset.license
            )
            dataset.description = description

            logger.info(f"完成处理数据集: {dataset.name}")
            return dataset

        except Exception as e:
            logger.error(f"处理数据集失败 {dataset.name}: {e}")
            return dataset

    def _generate_dataset_description_with_llm(self, name: str, source: str, description: str,
                                               format: str, size: str, tags: List[str], license: str) -> str:
        """使用LLM生成数据集详细描述"""
        try:
            # 安全处理tags，确保所有元素都是字符串
            safe_tags = []
            for tag in tags:
                if isinstance(tag, dict):
                    # 如果是字典，提取name字段
                    safe_tags.append(tag.get('name', str(tag)))
                elif isinstance(tag, str):
                    safe_tags.append(tag)
                else:
                    # 如果是其他对象，转换为字符串
                    safe_tags.append(str(tag))

            tags_str = ', '.join(safe_tags) if safe_tags else 'None'

            prompt = f"""
CRITICAL: You MUST respond in English ONLY. Never use Chinese, Japanese, Korean, or any other non-English language.

Please generate a detailed English description for the following dataset:

Dataset Name: {name}
Data Source: {source}
Original Description: {description}
Data Format: {format}
Data Size: {size}
Tags: {tags_str}
License: {license}

Please generate a detailed description including the following sections:
1. Dataset Overview and Main Purpose
2. Data Content and Structure
3. Data Quality and Characteristics
4. Applicable Scenarios and Research Areas
5. Usage Notes

The description should be detailed and accurate, helping researchers understand the value and applicability of this dataset.

IMPORTANT: If the original description contains Chinese or other non-English text, translate it to English. All output must be in English only.
"""

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "You are a professional dataset analysis assistant. CRITICAL REQUIREMENT: You MUST ALWAYS respond in English ONLY. Never use Chinese, Japanese, Korean, or any other non-English language. Even if the input contains other languages, you must translate and respond in English only."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=2000,
                temperature=0.3
            )

            result = response.choices[0].message.content.strip()
            # Force translation if Chinese detected (double check)
            if self._contains_chinese(result):
                logger.warning(f"Dataset description contains Chinese, forcing translation: {name}")
                result = self._force_translate_to_english(result, f"Dataset {name} description")
            # Final check - if still contains Chinese, return error message
            if self._contains_chinese(result):
                logger.error(f"Translation failed for dataset {name}, returning English placeholder")
                return f"English description generation failed for dataset: {name}. Please refer to the original dataset page for details."
            return result

        except Exception as e:
            logger.error(f"Dataset description generation failed: {e}")
            # If original description contains Chinese, try to translate it
            if self._contains_chinese(description):
                try:
                    return self._force_translate_to_english(description, f"Dataset {name} description")
                except:
                    return f"English description generation failed for dataset: {name}. Please refer to the original dataset page for details."
            # If no Chinese, return as is (might be empty or English)
            return description if description else f"Description not available for dataset: {name}."

    def _generate_summary_with_llm(self, title: str, abstract: str, pdf_text: str) -> str:
        """使用DeepSeek API生成论文摘要"""
        try:
            prompt = f"""
CRITICAL: You MUST respond in English ONLY. Never use Chinese, Japanese, Korean, or any other non-English language.

Please generate a detailed English summary for the following academic paper:

Paper Title: {title}

Original Abstract: {abstract}

Paper Content Snippet: {pdf_text[:2000]}

Please generate an English summary including the following sections:
1. Research Background and Motivation
2. Main Methods and Technologies
3. Experimental Results and Performance
4. Innovations and Contributions
5. Practical Application Value

The summary should be detailed and accurate, highlighting the core contributions of the paper.

IMPORTANT: If the paper title, abstract, or content contains Chinese or other non-English text, translate it to English. All output must be in English only.
"""

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "You are a professional AI research assistant. CRITICAL REQUIREMENT: You MUST ALWAYS respond in English ONLY. Never use Chinese, Japanese, Korean, or any other non-English language. Even if the input contains other languages, you must translate and respond in English only."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=2000,
                temperature=0.3
            )

            summary = response.choices[0].message.content.strip()
            # Force translation if Chinese detected (double check)
            if self._contains_chinese(summary):
                logger.warning(f"Paper summary contains Chinese, forcing translation: {title[:50]}")
                summary = self._force_translate_to_english(summary, f"Paper {title} summary")
            # Final check - if still contains Chinese, return error message
            if self._contains_chinese(summary):
                logger.error(f"Translation failed for paper {title[:50]}, returning English placeholder")
                return f"English summary generation failed for paper: {title}. Please refer to the original paper for details."
            return summary

        except Exception as e:
            logger.error(f"LLM summary generation failed: {e}")
            return "Summary generation failed"
    def _extract_contributions_with_llm(self, title: str, pdf_text: str) -> List[str]:
        """Use LLM to extract key contributions"""
        try:
            prompt = f"""
CRITICAL: You MUST respond in English ONLY. Never use Chinese, Japanese, Korean, or any other non-English language.

Please extract 3-5 key contributions from the following paper:

Paper Title: {title}
Paper Content: {pdf_text[:1500]}

Please list the main contributions of this paper in concise bullet points, each contribution not exceeding 50 words.

IMPORTANT: If the paper title or content contains Chinese or other non-English text, translate it to English. All output must be in English only.
"""

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "You are a professional academic paper analysis assistant. CRITICAL REQUIREMENT: You MUST ALWAYS respond in English ONLY. Never use Chinese, Japanese, Korean, or any other non-English language. Even if the input contains other languages, you must translate and respond in English only."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=800,
                temperature=0.3
            )

            # Parse contributions
            content = response.choices[0].message.content.strip()
            contributions = [line.strip() for line in content.split('\n') if line.strip()]
            # Force translation if Chinese detected
            if any(self._contains_chinese(line) for line in contributions):
                logger.warning(f"Paper contributions contain Chinese, forcing translation: {title[:50]}")
                translated = self._force_translate_to_english(content, f"Paper {title} contributions")
                contributions = [line.strip() for line in translated.split('\n') if line.strip()]
            # Final check - filter out any remaining Chinese contributions
            contributions = [c for c in contributions if not self._contains_chinese(c)]
            if not contributions:
                return ["Contribution extraction completed (translated to English)"]
            return contributions[:5]  # Max 5 contributions

        except Exception as e:
            logger.error(f"Contribution extraction failed: {e}")
            return ["Contribution extraction failed"]


    # ==================== 报告生成方法 ====================

    def generate_report(self, search_type: str = 'papers', conversation_local_id: int = None) -> str:
        """生成结构化报告"""
        # Generate different report titles based on search type
        type_names = {
            'papers': 'Paper',
            'datasets': 'Dataset'
        }
        type_name = type_names.get(search_type, 'Paper')

        # Generate report filename
        prefix = self._get_filename_prefix()
        report_path = self.output_dir / f"{prefix}{type_name}ResearchReport_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"

        # 根据类型生成不同的报告内容
        if search_type == 'papers':
            report_content = f"""## Academic Paper Research Report

Generated Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
Number of Papers: {len(self.papers)}

### Executive Summary

This report collects and analyzes {len(self.papers)} relevant academic papers, covering the latest developments in multiple research fields.

### Detailed Paper Analysis

"""

            for i, paper in enumerate(self.papers, 1):
                report_content += f"""
#### {i}. {paper.title}

**Authors**: {', '.join(paper.authors[:3]) if paper.authors else 'Unknown'}{' et al.' if len(paper.authors) > 3 else ''}

**Published Date**: {paper.published_date}

**Venue**: {paper.venue}

**Citations**: {paper.citations}

**Paper Link**: {paper.url}

**PDF Download**: {paper.pdf_url}

##### Abstract
{paper.summary if paper.summary else paper.abstract}

"""
                if paper.key_contributions:
                    report_content += """##### Key Contributions
"""
                    for j, contribution in enumerate(paper.key_contributions, 1):
                        report_content += f"{j}. {contribution}\n"

                report_content += "\n---\n"

            report_content += """
### Summary and Recommendations

Based on the analysis of the above papers, here are some key findings and research trends:

1. **Technical Development**: Focus on the latest technological breakthroughs and methodological innovations
2. **Research Hotspots**: Identify current research hotspots and trends in the field
3. **Application Value**: Evaluate the practical application potential of research results
4. **Research Directions**: Provide direction recommendations for subsequent research

It is recommended to conduct in-depth research on relevant papers and select appropriate research directions based on actual needs.
"""


        elif search_type == 'datasets':

            report_content = textwrap.dedent(f"""\
                ## Dataset Research Report

                Generated Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
                Number of Datasets: {len(self.datasets)}

                ### Executive Summary

                This report collects and analyzes {len(self.datasets)} relevant datasets, covering data resources in multiple fields.

                ### Detailed Dataset Analysis

                """)

            for i, dataset in enumerate(self.datasets, 1):

                dataset_name_clean = self._sanitize_filename(dataset.name)

                # 安全处理tags

                safe_tags = []
                tags = dataset.tags or []

                for tag in tags:

                    if isinstance(tag, dict):

                        safe_tags.append(tag.get('name', str(tag)))

                    elif isinstance(tag, str):

                        safe_tags.append(tag)

                    else:

                        safe_tags.append(str(tag))

                tags_str = ', '.join(safe_tags) if safe_tags else 'None'

                block = (
                    f"#### {i}. {dataset.name}\n\n"
                    f"**Data Source**: {dataset.source or 'Not provided'}\n\n"
                    f"**Tags**: {tags_str}\n\n"
                    f"**Dataset ID**: {dataset.dataset_id or dataset_name_clean}\n\n"
                    "**Download Links**:\n"
                )
                report_content += block

                download_urls = dataset.download_urls or []
                for j, url in enumerate(download_urls[:3]):
                    report_content += f"- [File {j + 1}]({url})\n"
                if download_urls:
                    report_content += "\n"

                description_raw = dataset.description or ""
                description_clean = textwrap.dedent(str(description_raw)).strip()
                description = description_clean if description_clean else "No description available."

                contribution_raw = ""
                if hasattr(dataset, 'summary') and dataset.summary:
                    contribution_raw = dataset.summary
                contribution_clean = textwrap.dedent(str(contribution_raw)).strip()
                contribution = contribution_clean if contribution_clean else ""

                detail_block = (
                    "##### Dataset Overview and Main Purpose\n\n"
                    f"{description}\n"
                )

                report_content += detail_block + "\n"

                report_content += "---\n"
        # Save report
        try:
            with open(report_path, 'w', encoding='utf-8') as f:
                f.write(report_content)
        except Exception as e:
            logger.error(f"Failed to save report: {e}")
            raise

        return str(report_path)

    # ==================== 主要执行流程 ====================


def run(self, keywords: str = "LLM reasoning optimization inference acceleration",
        search_type: str = 'papers') -> str:
    """Run the complete search and analysis workflow"""
    logger.info(f"Starting LLM Academic Resource Search Agent, search type: {search_type}")

    try:
        if search_type == 'papers':
            # 1. Search papers
            self.search_papers(keywords, max_papers=3)
            logger.info(f"Paper search completed: found {len(self.papers)} papers")

            if not self.papers:
                logger.error("No relevant papers found")
                return "No relevant papers found"

            # 2. Download PDFs
            downloaded_files = self.download_papers()
            logger.info(f"Successfully downloaded {len(downloaded_files)} PDF files")

            # 3. Extract summaries
            self.extract_summaries('papers')
            logger.info(f"Summary extraction completed: {len(self.papers)} papers remaining")

            # 4. Generate report
            report_path = self.generate_report('papers')

        elif search_type == 'datasets':
            # 1. Search datasets
            self.search_datasets(keywords, max_datasets=3)
            logger.info(f"Dataset search completed: found {len(self.datasets)} datasets")

            if not self.datasets:
                logger.error("No relevant datasets found")
                return "No relevant datasets found"

            # 2. Download datasets
            downloaded_files = self.download_datasets()
            logger.info(f"Successfully downloaded {len(downloaded_files)} dataset files")

            # 3. Extract descriptions
            self.extract_summaries('datasets')
            logger.info(f"Dataset description extraction completed: {len(self.datasets)} datasets remaining")

            # 4. Generate report
            report_path = self.generate_report('datasets')

        else:
            logger.error(f"Unsupported search type: {search_type}")
            return f"Unsupported search type: {search_type}"

        logger.info("Agent execution completed")
        return report_path

    except Exception as e:
        logger.error(f"Agent execution failed: {e}")
        return f"Execution failed: {e}"

def main():
    """主函数"""
    # 从配置文件读取API密钥
    config_path = Path("config.json")
    if config_path.exists():
        with open(config_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        deepseek_key = config.get('deepseek_api_key', 'sk-b408ee37d1a344bb8d3398c25a9664d0')
        serpapi_key = config.get('serpapi_key', None)
        hf_token = config.get('huggingface_token', None)
        kaggle_username = config.get('kaggle_username', None)
        kaggle_key = config.get('kaggle_key', None)
    else:
        deepseek_key = "sk-b408ee37d1a344bb8d3398c25a9664d0"
        serpapi_key = None
        hf_token = None
        kaggle_username = None
        kaggle_key = None

    # 创建智能体
    agent = LLMPaperAgent(
        deepseek_key,
        serpapi_key,
        huggingface_token=hf_token,
        kaggle_username=kaggle_username,
        kaggle_key=kaggle_key
    )

    # 运行智能体
    result = agent.run("LLM reasoning optimization inference acceleration")
    print(f"\nExecution result: {result}")


if __name__ == "__main__":
    main()
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM-学术资料搜索智能体
使用DeepSeek API进行学术资料搜索、下载和摘要生成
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

    def __post_init__(self):
        if self.key_contributions is None:
            self.key_contributions = []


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

    def __post_init__(self):
        if self.tags is None:
            self.tags = []


class LLMPaperAgent:
    """LLM-学术资料搜索智能体"""

    def __init__(self, deepseek_api_key: str, serpapi_key: str = None,
                 huggingface_token: str = None, kaggle_username: str = None,
                 kaggle_key: str = None, max_workers_download: int = 3,
                 max_workers_analysis: int = 2, output_dir: Path = None,
                 username: str = None, conversation_number: int = None,
                 conversation_local_id: int = None):
        self.deepseek_api_key = deepseek_api_key
        self.serpapi_key = serpapi_key
        self.huggingface_token = huggingface_token
        self.kaggle_username = kaggle_username
        self.kaggle_key = kaggle_key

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

        # 初始化API客户端
        self._init_api_clients()

    def _init_api_clients(self):
        """初始化各种API客户端"""
        # HuggingFace数据集搜索API不需要token，但下载可能需要
        self.hf_headers = {}
        if self.huggingface_token:
            self.hf_headers["Authorization"] = f"Bearer {self.huggingface_token}"

        # Kaggle API配置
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

    def search_papers(self, keywords: str, max_papers: int = 5) -> List[Paper]:
        """并行搜索论文"""
        logger.info(f"开始搜索关键词: {keywords}")

        arxiv_papers = []
        scholar_papers = []

        # 并行搜索ArXiv和Google Scholar
        with ThreadPoolExecutor(max_workers=2) as executor:
            arxiv_future = executor.submit(self._search_arxiv, keywords, max_papers)
            scholar_future = executor.submit(self._search_google_scholar, keywords, max_papers)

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

        # 按时间和引用量排序
        sorted_papers = sorted(unique_papers,
                               key=lambda x: (x.published_date, x.citations),
                               reverse=True)

        self.papers = sorted_papers[:max_papers]
        logger.info(f"找到 {len(self.papers)} 篇论文")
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

                    # 提取发表日期
                    published_date = ""
                    if "publication_info" in result:
                        pub_info = result["publication_info"]
                        summary = pub_info.get("summary", "")
                        # 尝试从summary中提取日期
                        import re
                        date_match = re.search(r'\d{4}', summary)
                        if date_match:
                            published_date = date_match.group(0) + "-01-01"

                    # 提取引用量
                    citations = 0
                    if "inline_links" in result:
                        inline_links = result["inline_links"]
                        if "cited_by" in inline_links:
                            cited_by = inline_links["cited_by"]
                            citations = cited_by.get("total", 0)

                    # 提取发表期刊/会议
                    venue = ""
                    if "publication_info" in result:
                        pub_info = result["publication_info"]
                        summary = pub_info.get("summary", "")
                        # 尝试提取期刊/会议名称
                        if "arXiv" not in summary:
                            venue = summary.split("-")[0].strip() if "-" in summary else summary

                    # 如果没有发布日期，使用当前日期作为默认值
                    if not published_date:
                        published_date = datetime.now().strftime("%Y-%m-%d")

                    # 创建Paper对象
                    paper = Paper(
                        title=title,
                        authors=authors[:5] if authors else [],  # 最多5个作者
                        abstract=abstract,
                        url=url,
                        pdf_url=pdf_url if pdf_url else url,  # 如果没有PDF链接，使用原链接
                        published_date=published_date,
                        citations=citations,
                        venue=venue or "Google Scholar"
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
        """搜索数据集 - 使用Kaggle和HuggingFace"""
        logger.info(f"开始搜索数据集: {keywords}")
        datasets = []

        # 并行搜索多个数据源
        with ThreadPoolExecutor(max_workers=2) as executor:
            hf_future = executor.submit(self._search_huggingface_datasets, keywords, max_datasets)
            kaggle_future = executor.submit(self._search_kaggle_datasets, keywords, max_datasets)

            try:
                hf_datasets = hf_future.result(timeout=30)
                datasets.extend(hf_datasets)
            except Exception as e:
                logger.error(f"HuggingFace数据集搜索失败: {e}")

            try:
                kaggle_datasets = kaggle_future.result(timeout=30)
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

                    dataset = Dataset(
                        name=dataset_title,
                        description=description[:500],
                        download_urls=[dataset_url],
                        source="Kaggle",
                        size=size,
                        tags=safe_tags[:5],
                        license=license_info,
                        dataset_id=dataset_ref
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
                                dataset_id=dataset_ref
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
            """下载单个论文"""
            try:
                logger.info(f"下载论文 {index + 1}/{len(self.papers)}: {paper.title[:50]}...")

                # 生成文件名（格式：用户名-对话(对话编号)-搜索(搜索编号)-paper_序号_标题.pdf）
                prefix = ""
                if self.username and self.conversation_number:
                    prefix = f"{self.username}-对话{self.conversation_number}-"
                if self.conversation_local_id:
                    prefix = f"{prefix}搜索{self.conversation_local_id}-"
                filename = f"{prefix}paper_{index + 1}_{self._sanitize_filename(paper.title)}.pdf"
                filepath = self.output_dir / filename

                if filepath.exists():
                    logger.info(f"文件已存在，跳过: {filename}")
                    with lock:
                        downloaded_files.append(str(filepath))
                    return str(filepath)

                # 下载PDF
                response = requests.get(paper.pdf_url, timeout=30, stream=True)
                response.raise_for_status()

                # 保存文件
                with open(filepath, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)

                with lock:
                    downloaded_files.append(str(filepath))
                logger.info(f"已下载: {filename}")
                return str(filepath)

            except Exception as e:
                logger.error(f"下载论文失败 {paper.title}: {e}")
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

        def download_single_dataset(dataset: Dataset, index: int) -> List[str]:
            """下载单个数据集"""
            try:
                logger.info(f"下载数据集 {index + 1}/{len(self.datasets)}: {dataset.name}")

                dataset_files = []

                # 生成数据集目录
                prefix = self._get_filename_prefix()
                dataset_name_clean = self._sanitize_filename(dataset.name)
                dataset_folder = self.output_dir / f"{prefix}dataset_{index + 1}_{dataset_name_clean}"
                dataset_folder.mkdir(exist_ok=True)

                # 根据数据源使用不同的下载方法
                if dataset.source == "HuggingFace":
                    dataset_files = self._download_huggingface_dataset(dataset, dataset_folder)
                elif dataset.source == "Kaggle":
                    dataset_files = self._download_kaggle_dataset(dataset, dataset_folder)
                else:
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

        # 使用线程池并行下载
        all_downloaded_files = []
        with ThreadPoolExecutor(max_workers=min(self.max_workers_download, len(self.datasets))) as executor:
            futures = [
                executor.submit(download_single_dataset, dataset, i)
                for i, dataset in enumerate(self.datasets)
            ]

            for future in as_completed(futures):
                try:
                    files = future.result()
                    all_downloaded_files.extend(files)
                except Exception as e:
                    logger.error(f"数据集下载任务异常: {e}")

        logger.info(f"成功下载 {len(all_downloaded_files)} 个数据集文件")
        return all_downloaded_files

    def _download_huggingface_dataset(self, dataset: Dataset, dataset_folder: Path) -> List[str]:
        """下载HuggingFace数据集（优化版：只下载必要文件，限制大小）"""
        dataset_files = []
        # 文件大小限制：单个文件最大500MB，总大小最大2GB
        MAX_SINGLE_FILE_SIZE = 500 * 1024 * 1024  # 500MB
        MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024  # 2GB
        total_downloaded = 0
        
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
        MAX_SINGLE_FILE_SIZE = 500 * 1024 * 1024  # 500MB
        MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024  # 2GB
        total_downloaded = 0
        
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
        MAX_SINGLE_FILE_SIZE = 500 * 1024 * 1024  # 500MB
        MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024  # 2GB
        total_downloaded = 0
        
        try:
            # 使用Kaggle官方API下载
            try:
                from kaggle.api.kaggle_api_extended import KaggleApi

                api = KaggleApi()
                api.authenticate()

                logger.info(f"使用Kaggle API下载数据集: {dataset.dataset_id}")

                # 下载数据集
                api.dataset_download_files(
                    dataset.dataset_id,
                    path=dataset_folder,
                    unzip=True,  # 自动解压
                    quiet=False
                )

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
        MAX_SINGLE_FILE_SIZE = 500 * 1024 * 1024  # 500MB
        MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024  # 2GB
        total_downloaded = 0
        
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

    def _sanitize_filename(self, filename: str) -> str:
        """清理文件名"""
        # 移除或替换非法字符
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        filename = filename[:50]  # 限制长度
        return filename.strip()

    def _get_filename_prefix(self) -> str:
        """获取文件名前缀"""
        prefix = ""
        if self.username and self.conversation_number:
            prefix = f"{self.username}-对话{self.conversation_number}-"
        if self.conversation_local_id:
            prefix = f"{prefix}搜索{self.conversation_local_id}-"
        return prefix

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

            tags_str = ', '.join(safe_tags) if safe_tags else '无'

            prompt = f"""
    请为以下数据集生成详细的中文描述：

    数据集名称: {name}
    数据源: {source}
    原始描述: {description}
    数据格式: {format}
    数据大小: {size}
    标签: {tags_str}
    许可证: {license}

    请生成包含以下部分的详细描述：
    1. 数据集概述和主要用途
    2. 数据内容和结构
    3. 数据质量和特点
    4. 适用场景和研究领域
    5. 使用注意事项

    描述应该详细、准确，帮助研究者了解该数据集的价值和适用性。
    """

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "你是一个专业的数据集分析助手，擅长分析和介绍学术数据集。"},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=2000,
                temperature=0.3
            )

            return response.choices[0].message.content.strip()

        except Exception as e:
            logger.error(f"数据集描述生成失败: {e}")
            return description

    def _generate_summary_with_llm(self, title: str, abstract: str, pdf_text: str) -> str:
        """使用DeepSeek API生成论文摘要"""
        try:
            prompt = f"""
请为以下学术论文生成详细的中文摘要：

论文标题: {title}

原始摘要: {abstract}

论文内容片段: {pdf_text[:2000]}

请生成包含以下部分的中文摘要：
1. 研究背景和动机
2. 主要方法和技术
3. 实验结果和性能
4. 创新点和贡献
5. 实际应用价值

摘要应该详细、准确，突出论文的核心贡献。
"""

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "你是一个专业的AI研究助手，擅长分析和总结学术论文。"},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=2000,
                temperature=0.3
            )

            return response.choices[0].message.content.strip()

        except Exception as e:
            logger.error(f"LLM摘要生成失败: {e}")
            return "摘要生成失败"
    def _extract_contributions_with_llm(self, title: str, pdf_text: str) -> List[str]:
        """使用LLM提取关键贡献点"""
        try:
            prompt = f"""
请从以下论文中提取3-5个关键贡献点：

论文标题: {title}
论文内容: {pdf_text[:1500]}

请以简洁的要点形式列出该论文的主要贡献，每个贡献点不超过50字。
"""

            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "你是一个专业的学术论文分析助手。"},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=800,
                temperature=0.3
            )

            # 解析贡献点
            content = response.choices[0].message.content.strip()
            contributions = [line.strip() for line in content.split('\n') if line.strip()]
            return contributions[:5]  # 最多5个贡献点

        except Exception as e:
            logger.error(f"贡献点提取失败: {e}")
            return ["贡献点提取失败"]


    # ==================== 报告生成方法 ====================

    def generate_report(self, search_type: str = 'papers', conversation_local_id: int = None) -> str:
        """生成结构化报告"""
        # 根据搜索类型生成不同的报告标题
        type_names = {
            'papers': '论文',
            'datasets': '数据集'
        }
        type_name = type_names.get(search_type, '论文')

        # 生成报告文件名
        prefix = self._get_filename_prefix()
        report_path = self.output_dir / f"{prefix}{type_name}研究报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"

        # 根据类型生成不同的报告内容
        if search_type == 'papers':
            report_content = f"""## 学术论文研究报告

生成时间: {datetime.now().strftime('%Y年%m月%d日 %H:%M:%S')}
论文数量: {len(self.papers)}

### 执行摘要

本报告收集并分析了{len(self.papers)}篇相关学术论文，涵盖了多个研究领域的最新进展。

### 论文详细分析

"""

            for i, paper in enumerate(self.papers, 1):
                report_content += f"""
#### {i}. {paper.title}

**作者**: {', '.join(paper.authors[:3]) if paper.authors else '未知'}{'等' if len(paper.authors) > 3 else ''}

**发表时间**: {paper.published_date}

**发表期刊/会议**: {paper.venue}

**引用量**: {paper.citations}

**论文链接**: {paper.url}

**PDF下载**: {paper.pdf_url}

##### 摘要
{paper.summary if paper.summary else paper.abstract}

"""
                if paper.key_contributions:
                    report_content += """##### 关键贡献
"""
                    for j, contribution in enumerate(paper.key_contributions, 1):
                        report_content += f"{j}. {contribution}\n"

                report_content += "\n---\n"

            report_content += """
### 总结与建议

基于对以上论文的分析，以下是一些关键发现和研究趋势：

1. **技术发展**: 关注最新的技术突破和方法创新
2. **研究热点**: 识别当前领域的研究热点和趋势
3. **应用价值**: 评估研究成果的实际应用潜力
4. **研究方向**: 为后续研究提供方向建议

建议深入研究相关论文，结合实际需求选择适合的研究方向。
"""


        elif search_type == 'datasets':

            report_content = f"""## 数据集研究报告


       生成时间: {datetime.now().strftime('%Y年%m月%d日 %H:%M:%S')}

       数据集数量: {len(self.datasets)}


       ### 执行摘要


       本报告收集并分析了{len(self.datasets)}个相关数据集，涵盖了多个领域的数据资源。


       ### 数据集详细分析


       """

            for i, dataset in enumerate(self.datasets, 1):

                dataset_name_clean = self._sanitize_filename(dataset.name)

                # 安全处理tags

                safe_tags = []

                for tag in dataset.tags:

                    if isinstance(tag, dict):

                        safe_tags.append(tag.get('name', str(tag)))

                    elif isinstance(tag, str):

                        safe_tags.append(tag)

                    else:

                        safe_tags.append(str(tag))

                tags_str = ', '.join(safe_tags) if safe_tags else '无'

                report_content += f"""

       #### {i}. {dataset.name}


       **数据源**: {dataset.source}


       **数据大小**: {dataset.size}


       **数据格式**: {dataset.format}


       **许可证**: {dataset.license if dataset.license else '未指定'}


       **标签**: {tags_str}


       **数据集ID**: {dataset.dataset_id}


       **下载链接**: 

       """

                for j, url in enumerate(dataset.download_urls[:3]):
                    report_content += f"  - [文件{j + 1}]({url})\n"

                report_content += f"""

       ##### 数据介绍

       {dataset.description}


       """

                report_content += "\n---\n"
        # 保存报告
        try:
            with open(report_path, 'w', encoding='utf-8') as f:
                f.write(report_content)
        except Exception as e:
            logger.error(f"保存报告失败: {e}")
            raise

        return str(report_path)

    # ==================== 主要执行流程 ====================


def run(self, keywords: str = "LLM reasoning optimization inference acceleration",
        search_type: str = 'papers') -> str:
    """运行完整的搜索和分析流程"""
    logger.info(f"开始执行LLM-学术资料搜索智能体，搜索类型: {search_type}")

    try:
        if search_type == 'papers':
            # 1. 搜索论文
            self.search_papers(keywords, max_papers=3)
            logger.info(f"论文搜索完成: 找到{len(self.papers)}篇论文")

            if not self.papers:
                logger.error("未找到相关论文")
                return "未找到相关论文"

            # 2. 下载PDF
            downloaded_files = self.download_papers()
            logger.info(f"成功下载 {len(downloaded_files)} 个PDF文件")

            # 3. 提取摘要
            self.extract_summaries('papers')
            logger.info(f"摘要提取完成: 剩余{len(self.papers)}篇论文")

            # 4. 生成报告
            report_path = self.generate_report('papers')

        elif search_type == 'datasets':
            # 1. 搜索数据集
            self.search_datasets(keywords, max_datasets=3)
            logger.info(f"数据集搜索完成: 找到{len(self.datasets)}个数据集")

            if not self.datasets:
                logger.error("未找到相关数据集")
                return "未找到相关数据集"

            # 2. 下载数据集
            downloaded_files = self.download_datasets()
            logger.info(f"成功下载 {len(downloaded_files)} 个数据集文件")

            # 3. 提取介绍
            self.extract_summaries('datasets')
            logger.info(f"数据集介绍提取完成: 剩余{len(self.datasets)}个数据集")

            # 4. 生成报告
            report_path = self.generate_report('datasets')

        else:
            logger.error(f"不支持的搜索类型: {search_type}")
            return f"不支持的搜索类型: {search_type}"

        logger.info("智能体执行完成")
        return report_path

    except Exception as e:
        logger.error(f"智能体执行失败: {e}")
        return f"执行失败: {e}"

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
    print(f"\n执行结果: {result}")


if __name__ == "__main__":
    main()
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
from typing import List, Dict, Optional
from dataclasses import dataclass
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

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

class LLMPaperAgent:
    """LLM-学术资料搜索智能体"""
    
    def __init__(self, deepseek_api_key: str, serpapi_key: str = None, max_workers_download: int = 3, max_workers_analysis: int = 2, output_dir: Path = None, username: str = None, conversation_number: int = None, conversation_local_id: int = None):
        self.deepseek_api_key = deepseek_api_key
        self.serpapi_key = serpapi_key
        self.client = OpenAI(
            api_key=deepseek_api_key,
            base_url="https://api.deepseek.com"
        )
        self.papers = []
        # 如果指定了输出目录，使用指定的；否则使用 anonymous 目录（避免文件散落在根目录）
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
    
    def search_datasets(self, keywords: str, max_datasets: int = 5) -> List[Paper]:
        """搜索数据集"""
        logger.info(f"开始搜索数据集: {keywords}")
        papers = []
        
        try:
            # 使用Google Scholar搜索数据集相关论文和资源
            if self.serpapi_key:
                from serpapi import GoogleSearch
                
                # 构建数据集搜索查询
                query = f"{keywords} dataset OR {keywords} datasets"
                
                params = {
                    "engine": "google_scholar",
                    "q": query,
                    "api_key": self.serpapi_key,
                    "num": max_datasets * 2,
                    "hl": "en",
                }
                
                search = GoogleSearch(params)
                results = search.get_dict()
                organic_results = results.get("organic_results", [])
                
                for result in organic_results[:max_datasets * 2]:
                    title = result.get("title", "")
                    
                    # 过滤出数据集相关的结果
                    if any(word in title.lower() for word in ["dataset", "datasets", "data set", "corpus", "benchmark"]):
                        paper = Paper(
                            title=title,
                            authors=[],
                            abstract=result.get("snippet", ""),
                            url=result.get("link", ""),
                            pdf_url="",
                            published_date=datetime.now().strftime("%Y-%m-%d"),
                            venue="Dataset"
                        )
                        papers.append(paper)
            
            # 如果没有SerpAPI，尝试在ArXiv中搜索数据集论文
            if not papers:
                query = f"all:{keywords} dataset AND (cat:cs.LG OR cat:cs.AI)"
                search = arxiv.Search(
                    query=query,
                    max_results=max_datasets,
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
                        venue="ArXiv Dataset"
                    )
                    papers.append(paper)
                    
        except Exception as e:
            logger.error(f"数据集搜索失败: {e}")
        
        self.papers = papers[:max_datasets]
        logger.info(f"找到 {len(self.papers)} 个数据集")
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
    
    def download_papers(self) -> List[str]:
        """并行下载论文PDF"""
        downloaded_files = []
        lock = Lock()
        
        def download_single_paper(paper: Paper, index: int) -> Optional[str]:
            """下载单个论文"""
            try:
                logger.info(f"下载论文 {index+1}/{len(self.papers)}: {paper.title[:50]}...")
                
                # 生成文件名（格式：用户名-对话(对话编号)-搜索(搜索编号)-paper_序号_标题.pdf）
                prefix = ""
                if self.username and self.conversation_number:
                    prefix = f"{self.username}-对话{self.conversation_number}-"
                if self.conversation_local_id:
                    prefix = f"{prefix}搜索{self.conversation_local_id}-"
                filename = f"{prefix}paper_{index+1}_{self._sanitize_filename(paper.title)}.pdf"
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
    
    def _sanitize_filename(self, filename: str) -> str:
        """清理文件名"""
        # 移除或替换非法字符
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        filename = filename[:50]  # 限制长度
        return filename.strip()
    
    def extract_summaries(self, search_type: str = 'papers') -> List[Paper]:
        """并行使用LLM提取论文摘要或数据集介绍"""
        def process_single_paper(paper: Paper, index: int) -> Paper:
            """处理单个论文"""
            try:
                logger.info(f"处理 {index+1}/{len(self.papers)}: {paper.title[:50]}...")
                
                if search_type == 'papers':
                    # 处理论文
                    # 生成文件名（格式：用户名-对话(对话编号)-搜索(搜索编号)-paper_序号_标题.pdf）
                    prefix = ""
                    if self.username and self.conversation_number:
                        prefix = f"{self.username}-对话{self.conversation_number}-"
                    if self.conversation_local_id:
                        prefix = f"{prefix}搜索{self.conversation_local_id}-"
                    pdf_path = self.output_dir / f"{prefix}paper_{index+1}_{self._sanitize_filename(paper.title)}.pdf"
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
                        
                elif search_type == 'datasets':
                    # 处理数据集：生成数据介绍
                    data_intro = self._generate_data_introduction_with_llm(paper.title, paper.abstract)
                    paper.data_introduction = data_intro
                    
                    # 也生成摘要
                    summary = self._generate_summary_with_llm(paper.title, paper.abstract, "")
                    paper.summary = summary
                    
                    # 提取关键特点
                    contributions = self._extract_dataset_features_with_llm(paper.title, paper.abstract)
                    paper.key_contributions = contributions
                
                logger.info(f"完成处理: {paper.title[:50]}...")
                return paper
                
            except Exception as e:
                logger.error(f"处理失败 {paper.title}: {e}")
                return paper
        
        # 使用线程池并行处理（避免API限流）
        processed_papers = [None] * len(self.papers)
        
        with ThreadPoolExecutor(max_workers=self.max_workers_analysis) as executor:
            futures = {
                executor.submit(process_single_paper, paper, i): i
                for i, paper in enumerate(self.papers)
            }
            
            for future in as_completed(futures):
                index = futures[future]
                try:
                    processed_papers[index] = future.result()
                except Exception as e:
                    logger.error(f"处理任务异常: {e}")
                    processed_papers[index] = self.papers[index]
        
        self.papers = [p for p in processed_papers if p is not None]
        return self.papers
    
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
    
    def _generate_summary_with_llm(self, title: str, abstract: str, pdf_text: str) -> str:
        """使用DeepSeek API生成论文摘要"""
        try:
            prompt = f"""
请为以下LLM推理优化相关论文生成详细的中文摘要：

论文标题: {title}

原始摘要: {abstract}

论文内容片段: {pdf_text[:2000]}

请生成包含以下部分的中文摘要：
1. 研究背景和动机
2. 主要方法和技术
3. 实验结果和性能提升
4. 创新点和贡献
5. 实际应用价值

摘要应该详细、准确，突出论文在LLM推理优化方面的贡献。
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

请以简洁的要点形式列出该论文在LLM推理优化方面的主要贡献，每个贡献点不超过50字。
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
    
    def _generate_data_introduction_with_llm(self, title: str, abstract: str) -> str:
        """使用DeepSeek API生成数据集介绍"""
        try:
            prompt = f"""
请为以下数据集生成详细的中文数据介绍：

数据集名称: {title}

数据集描述: {abstract}

请生成包含以下部分的中文数据介绍：
1. 数据集概述和用途
2. 数据规模和结构
3. 数据来源和采集方式
4. 数据特点和优势
5. 适用场景和应用领域
6. 数据获取方式和许可协议（如果信息可用）

数据介绍应该详细、准确，帮助研究者了解该数据集的价值和适用性。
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
            logger.error(f"数据介绍生成失败: {e}")
            return "数据介绍生成失败"
    
    def _extract_dataset_features_with_llm(self, title: str, abstract: str) -> List[str]:
        """使用LLM提取数据集关键特点"""
        try:
            prompt = f"""
请从以下数据集中提取3-5个关键特点：

数据集名称: {title}
数据集描述: {abstract}

请以简洁的要点形式列出该数据集的主要特点，每个特点不超过50字。
"""
            
            response = self.client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": "你是一个专业的数据集分析助手。"},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=800,
                temperature=0.3
            )
            
            # 解析特点
            content = response.choices[0].message.content.strip()
            features = [line.strip() for line in content.split('\n') if line.strip()]
            return features[:5]  # 最多5个特点
            
        except Exception as e:
            logger.error(f"数据集特点提取失败: {e}")
            return ["特点提取失败"]
    
    def generate_report(self, search_type: str = 'papers', conversation_local_id: int = None) -> str:
        """生成结构化报告"""
        # 根据搜索类型生成不同的报告标题
        type_names = {
            'papers': '论文',
            'datasets': '数据集'
        }
        type_name = type_names.get(search_type, '论文')
        
        # 生成报告文件名（格式：用户名-对话(对话编号)-搜索(搜索编号)-论文研究报告_时间戳.md）
        prefix = ""
        if self.username and self.conversation_number:
            prefix = f"{self.username}-对话{self.conversation_number}-"
        # 如果提供了对话内编号，添加到文件名中
        if conversation_local_id or self.conversation_local_id:
            search_id = conversation_local_id or self.conversation_local_id
            prefix = f"{prefix}搜索{search_id}-"
        report_path = self.output_dir / f"{prefix}{type_name}研究报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        
        # 生成文件前缀（用于报告中的PDF链接，格式：用户名-对话(对话编号)-搜索(搜索编号)-）
        file_prefix = ""
        if self.username and self.conversation_number:
            file_prefix = f"{self.username}-对话{self.conversation_number}-"
        if conversation_local_id or self.conversation_local_id:
            search_id = conversation_local_id or self.conversation_local_id
            file_prefix = f"{file_prefix}搜索{search_id}-"
        
        # 根据类型生成不同的报告内容
        if search_type == 'papers':
            report_content = f"""## LLM推理优化论文研究报告

生成时间: {datetime.now().strftime('%Y年%m月%d日 %H:%M:%S')}
论文数量: {len(self.papers)}

### 执行摘要

本报告收集并分析了{len(self.papers)}篇关于LLM推理优化的最新学术论文，涵盖了推理加速、模型压缩、计算优化等多个方面。

### 论文详细分析

"""
        elif search_type == 'datasets':
            report_content = f"""## 数据集研究报告

生成时间: {datetime.now().strftime('%Y年%m月%d日 %H:%M:%S')}
数据集数量: {len(self.papers)}

### 执行摘要

本报告收集并分析了{len(self.papers)}个相关数据集，涵盖了机器学习、深度学习等领域的数据资源。

### 数据集详细分析

"""
        
        for i, paper in enumerate(self.papers, 1):
            report_content += f"""
#### {i}. {paper.title}

"""
            if search_type == 'papers':
                report_content += f"""**作者**: {', '.join(paper.authors[:3]) if paper.authors else '未知'}{'等' if len(paper.authors) > 3 else ''}

**发表时间**: {paper.published_date}

**发表期刊/会议**: {paper.venue}

**论文链接**: {paper.url}

**PDF下载**: {file_prefix}paper_{i+1}_{self._sanitize_filename(paper.title)}.pdf

"""
            else:
                report_content += f"""**来源**: {paper.venue}

**链接**: {paper.url}

**发现时间**: {paper.published_date}

"""
            
            report_content += f"""##### 摘要
{paper.summary if paper.summary else paper.abstract}

"""
            
            # 如果是数据集，添加数据介绍
            if search_type == 'datasets' and paper.data_introduction:
                report_content += f"""##### 数据介绍
{paper.data_introduction}

"""
            
            if paper.key_contributions:
                report_content += """##### 关键特点
"""
                for j, contribution in enumerate(paper.key_contributions, 1):
                    report_content += f"{j}. {contribution}\n"
            
            report_content += "\n---\n"
        
        # 添加总结部分
        if search_type == 'papers':
            report_content += """
### 总结与建议

基于对以上论文的分析，LLM推理优化领域的主要发展趋势包括：

1. **模型压缩技术**: 通过量化、剪枝等方法减少模型大小
2. **推理加速算法**: 优化注意力机制和计算流程
3. **硬件优化**: 针对特定硬件的推理优化
4. **动态推理**: 根据输入复杂度调整推理策略

建议关注这些论文中提到的具体技术实现和实验效果，结合实际应用场景选择合适的优化方案。
"""
        elif search_type == 'datasets':
            report_content += """
### 总结与建议

基于对以上数据集的分析，以下是一些关键发现：

1. **数据集多样性**: 不同数据集适用于不同的研究场景
2. **数据质量**: 建议关注数据集的标注质量和数据规模
3. **适用性**: 根据具体研究需求选择合适的数据集
4. **数据获取**: 注意数据集的许可协议和使用限制

建议根据研究目标和领域特点，选择最适合的数据集进行实验。
"""
        
        report_content += "\n---\n*本报告由LLM-学术资料搜索智能体自动生成*\n"
        
        # 保存报告
        try:
            with open(report_path, 'w', encoding='utf-8') as f:
                f.write(report_content)
        except Exception as e:
            logger.error(f"保存报告失败: {e}")
            raise

        return str(report_path)
    
    def run(self, keywords: str = "LLM reasoning optimization inference acceleration") -> str:
        """运行完整的论文搜索和分析流程"""
        logger.info("开始执行LLM-学术资料搜索智能体")
        
        try:
            # 1. 搜索论文
            self.search_papers(keywords, max_papers=3)
            
            if not self.papers:
                logger.error("未找到相关论文")
                return "未找到相关论文"
            
            # 2. 下载PDF
            downloaded_files = self.download_papers()
            logger.info(f"成功下载 {len(downloaded_files)} 个PDF文件")
            
            # 3. 提取摘要
            self.extract_summaries()
            
            # 4. 生成报告
            report_path = self.generate_report()
            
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
    else:
        deepseek_key = "sk-b408ee37d1a344bb8d3398c25a9664d0"
        serpapi_key = None
    
    # 创建智能体
    agent = LLMPaperAgent(deepseek_key, serpapi_key)
    
    # 运行智能体
    result = agent.run("LLM reasoning optimization inference acceleration")
    print(f"\n执行结果: {result}")

if __name__ == "__main__":
    main()

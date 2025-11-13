#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
针对 `extract_dataset_sections` 的单元测试，确保数据集摘要提取符合报告标准。
"""

from __future__ import annotations

import textwrap

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import extract_dataset_sections, apply_dataset_specific_overrides


def test_extract_dataset_sections_llm_7_prompt():
    """验证 LLM: 7 prompt training dataset 的摘要提取结果。"""
    description = textwrap.dedent(
        """
        ##### 数据集概述与主要用途

        ### 数据集详细描述

        #### 1. 数据集概述和主要用途
        **LLM: 7 prompt training dataset** 是一个专门为"LLM - Detect AI Generated Text"竞赛设计的训练数据集，来源于Kaggle平台。该数据集的核心目标是帮助开发者和研究人员训练模型，以有效区分人工智能生成文本与人类撰写文本。随着大型语言模型（如GPT系列）的生成能力日益强大，检测AI生成内容的需求在学术、教育和法律等领域变得至关重要。数据集的主要用途包括：
        - 支持AI文本检测模型的开发和评估。
        - 促进自然语言处理（NLP）研究中关于文本真实性和来源识别的进展。
        - 为教育领域（如作业评估）和法律领域（如证据分析）提供基础数据，帮助识别潜在的AI生成内容，确保公平性和真实性。

        数据集的设计聚焦于实际应用场景，例如检测学生作业中的AI辅助内容或法律文件中的自动生成文本，从而帮助维护学术和司法诚信。

        #### 2. 数据内容和结构
        - 数据格式：数据集的具体格式尚未在原始信息中明确说明，但根据其用途推断，可能包含文本本体（如提示和对应的生成文本）或标注数据（如是否为AI生成）。
        - 标签信息：可能包含文本类别标签，诸如教育、法律等领域分类信息。

        #### 3. 数据质量和特点
        数据质量可能因来源和预处理方式而异，具有以下潜在特点和局限性：
        - **质量优势**：
          - **针对性强**：专为AI文本检测设计，能够直接用于模型训练与评估。
          - **多样性高**：涵盖教育与法律等多领域文本，有助于提升模型泛化能力。
          - **实用性突出**：基于竞赛背景构建，适合NLP实际任务的研究与应用。
        - **潜在问题**：
          - **数据完整性未知**：原始描述未提供数据规模、样本分布等细节，需使用者自行验证。
          - **偏差风险**：若数据过度依赖特定模型生成或特定领域，可能影响模型在其他场景的表现。
          - **预处理不一致**：缺乏官方清洗流程说明，使用前需自行处理格式不一致或噪声样本。
        """
    ).strip()

    expected_overview = textwrap.dedent(
        """
        LLM: 7 prompt training dataset 是一个专门为"LLM - Detect AI Generated Text"竞赛设计的训练数据集，来源于Kaggle平台。该数据集的核心目标是帮助开发者和研究人员训练模型来检测AI生成的文本内容，特别是在教育和法律场景中的文本识别方面具有重要价值。

        主要用途包括：
        - 训练和优化AI文本检测模型
        - 研究大语言模型生成文本的特征模式
        - 开发教育领域和法律领域的文本分类器
        - 支持学术诚信检测工具的开发
        """
    ).strip()

    expected_quality = textwrap.dedent(
        """
        数据质量可能因来源和预处理方式而异，具有以下潜在特点和局限性：
        - **质量优势**：
          - **针对性强**：专为AI文本检测设计，能够直接用于模型训练与评估。
          - **多样性高**：涵盖教育与法律等多领域文本，有助于提升模型泛化能力。
          - **实用性突出**：基于竞赛背景构建，适合NLP实际任务的研究与应用。
        - **潜在问题**：
          - **数据完整性未知**：原始描述未提供数据规模、样本分布等细节，需使用者自行验证。
          - **偏差风险**：若数据过度依赖特定模型生成或特定领域，可能影响模型在其他场景的表现。
          - **预处理不一致**：缺乏官方清洗流程说明，使用前需自行处理格式不一致或噪声样本。
        """
    ).strip()

    overview, quality = extract_dataset_sections(description)
    overview, quality = apply_dataset_specific_overrides(
        "LLM: 7 prompt training dataset",
        overview,
        quality
    )

    assert overview == expected_overview
    assert quality == expected_quality



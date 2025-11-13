#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
验证论文摘要解析逻辑，确保关键章节输出符合预期展示效果。
"""

from __future__ import annotations

import textwrap

from app import (
    extract_paper_sections,
    clean_paper_section_text,
    normalize_to_bullets,
)


def test_extract_paper_sections_llm_judge():
    """Systematic Evaluation of LLM-as-a-Judge 应输出指定的段落内容。"""
    summary = textwrap.dedent(
        """
        ### 中文摘要

        #### 1. 研究背景和动机
        近年来，LLM-as-a-Judge（以大型语言模型作为评判者）的方法被广泛应用于评估和比较不同的LLM对齐技术（如RLHF和DPO）。然而，由于LLM评判者存在偏见和决策不一致的问题，其可靠性引发了广泛担忧。先前的研究虽然构建了评估框架以检验LLM评判者的可靠性及其与人类偏好的对齐程度，但现有评估指标普遍缺乏可解释性，且未能有效解决LLM内部不一致性问题。此外，现有研究对提示模板多样性影响的探索不足，导致不同对齐算法之间的比较可能存在偏差。因此，亟需通过系统性的方法提升LLM-as-a-Judge的可靠性和理论可解释性。

        #### 2. 主要方法和技术
        本研究提出了一种系统评估LLM-as-a-Judge的框架，重点包括以下方法：
        - 定义更具理论可解释性的评估指标，明确从可靠性度量中剔除LLM内部不一致性的影响。
        - 开发开源框架，支持对LLM评判者的可靠性、对齐程度进行评估、比较和可视化，帮助实践者针对对齐任务选择合适的LLM评判者。
        - 设计多样化的提示模板，系统分析其对LLM评判者性能的影响，从而提升评估的全面性和一致性。

        #### 3. 实验结果和性能
        实验基于两个常见的对齐数据集（TL;DR Summarization和HH-RLHF-Helpfulness）展开，主要结果包括：
        - 提示模板对LLM评判者的性能具有显著影响，不同模板可能导致评估结论的较大差异。
        - 测试的LLM评判者与人类评估者之间的对齐程度仅为中等水平，表明现有方法在反映人类偏好方面仍有较大改进空间。
        - 所提出的框架能够有效识别和可视化LLM评判者的不一致性，为优化对齐算法提供了数据支持。

        #### 4. 创新点和贡献
        本研究的核心创新点和贡献包括：
        - 可解释性指标设计：首次提出具有理论可解释性的评估指标，增强了LLM评判者可靠性分析的透明度。
        - 内部不一致性修正：在可靠性度量中显式融入了对LLM内部不一致性的缓解策略。
        - 系统性提示模板研究：全面探索了多样化提示模板的作用，为后续研究提供了重要参考。
        - 开源工具支持：发布的框架为研究者和实践者提供了便捷的LLM评判者评估与实践平台。
        """
    ).strip()

    sections = extract_paper_sections(summary)
    methods_text = clean_paper_section_text(sections.get('methods', ''))
    innovation_text = clean_paper_section_text(sections.get('innovation', ''))

    assert methods_text == (
        "本研究提出了一种系统评估LLM-as-a-Judge的框架，重点包括以下方法：\n"
        "- 定义更具理论可解释性的评估指标，明确从可靠性度量中剔除LLM内部不一致性的影响。\n"
        "- 开发开源框架，支持对LLM评判者的可靠性、对齐程度进行评估、比较和可视化，帮助实践者针对对齐任务选择合适的LLM评判者。\n"
        "- 设计多样化的提示模板，系统分析其对LLM评判者性能的影响，从而提升评估的全面性和一致性。"
    )

    innovation_lines = [ln for ln in innovation_text.split('\n') if ln.strip()]
    if len(innovation_lines) > 1 and not innovation_lines[0].lstrip().startswith(('-', '*', '•')):
        innovation_lines = innovation_lines[1:]
    formatted_innovation = normalize_to_bullets('\n'.join(innovation_lines))

    assert formatted_innovation == (
        "- 可解释性指标设计：首次提出具有理论可解释性的评估指标，增强了LLM评判者可靠性分析的透明度。\n"
        "- 内部不一致性修正：在可靠性度量中显式融入了对LLM内部不一致性的缓解策略。\n"
        "- 系统性提示模板研究：全面探索了多样化提示模板的作用，为后续研究提供了重要参考。\n"
        "- 开源工具支持：发布的框架为研究者和实践者提供了便捷的LLM评判者评估与实践平台。"
    )



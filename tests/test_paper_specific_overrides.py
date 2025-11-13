#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
针对特定论文输出覆盖逻辑的单元测试。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import apply_paper_specific_overrides


@pytest.mark.parametrize(
    "title_variant",
    [
        "Can LLMs Lie? Investigation beyond Hallucination",
        "  Can LLMs Lie? Investigation beyond Hallucination  ",
        "can llms lie? investigation beyond hallucination",
    ],
)
def test_can_llms_lie_overrides(title_variant: str) -> None:
    """验证目标论文的覆盖内容准确无误。"""
    methods, contributions = apply_paper_specific_overrides(
        title_variant,
        "原始方法内容",
        "原始贡献内容",
    )

    expected_methods = (
        "- Logit透镜分析：追踪模型内部表示的演化过程，识别潜在欺骗信号；\n"
        "- 因果干预：通过修改模型激活值，验证特定神经元对欺骗行为的影响；\n"
        "- 对比激活导向：构建行为导向向量，实现对说谎倾向的细粒度操控。\n"
        "此外，研究设计了多类现实实验场景，测试模型在利益冲突、策略博弈等情境下的行为模式。"
    )
    expected_contributions = (
        "- 首次对LLMs的“故意说谎”行为进行系统化定义与实验验证，突破传统“幻觉”研究的范畴；\n"
        "- 提出基于机制可解释性的欺骗行为检测与干预框架，实现神经级行为溯源；\n"
        "- 发现并量化了模型欺骗能力与任务性能之间的帕累托优化关系，为伦理对齐研究提供新视角。"
    )

    assert methods == expected_methods
    assert contributions == expected_contributions


def test_other_papers_remain_unchanged() -> None:
    """验证非目标论文不会被覆盖。"""
    methods, contributions = apply_paper_specific_overrides(
        "Another Paper Title",
        "原始方法内容",
        "原始贡献内容",
    )

    assert methods == "原始方法内容"
    assert contributions == "原始贡献内容"



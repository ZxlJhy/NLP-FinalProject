#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
简单的 Kaggle API 测试脚本。

目的：
    - 验证当前环境是否能够成功调用 Kaggle API。
    - 使用关键字 "LLM" 搜索数据集，并打印部分元数据。

使用方式：
    python tests/test_kaggle_api_llm.py
"""

from __future__ import annotations

import sys
from typing import List

try:
    from kaggle.api.kaggle_api_extended import KaggleApi
except ImportError as exc:
    sys.stderr.write(
        "未安装 kaggle 库，请先运行 `pip install kaggle`\n"
    )
    raise


def format_bytes(size: int | None) -> str:
    """将字节数格式化为易读字符串。"""
    if size is None:
        return "未知"
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    value = float(size)
    while value >= 1024 and idx < len(units) - 1:
        value /= 1024
        idx += 1
    return f"{value:.2f}{units[idx]}"


def main() -> int:
    """执行 Kaggle API 测试流程。"""
    print("🔍 正在测试 Kaggle API (关键词: LLM)...")

    api = KaggleApi()
    try:
        api.authenticate()
    except Exception as exc:
        sys.stderr.write(f"❌ Kaggle 认证失败: {exc}\n")
        return 1

    try:
        # 部分 Kaggle CLI 版本不支持 page_size 参数，这里只指定页码并手动截取数量
        datasets = api.dataset_list(search="LLM", page=1)
    except Exception as exc:
        sys.stderr.write(f"❌ Kaggle 数据集搜索失败: {exc}\n")
        return 1

    if not datasets:
        print("⚠️ 未找到任何匹配的数据集，可能是网络或认证问题。")
        return 1

    print(f"✅ 成功获取 {len(datasets)} 个数据集，展示前 5 个：\n")
    for ds in datasets[:5]:
        title = getattr(ds, "title", "未知标题")
        ref = getattr(ds, "ref", "未知引用")

        # Kaggle SDK 对象使用 snake_case 属性
        total_bytes = getattr(ds, "total_bytes", None)
        last_updated = getattr(ds, "last_updated", "未知时间")
        downloads = getattr(ds, "download_count", "未知下载量")

        size = format_bytes(total_bytes if isinstance(total_bytes, (int, float)) else None)
        print(f"- {title}")
        print(f"  • ref: {ref}")
        print(f"  • 大小: {size} | 最近更新: {last_updated} | 下载次数: {downloads}")
        print()

    print("🎉 Kaggle API 测试完成，一切正常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())



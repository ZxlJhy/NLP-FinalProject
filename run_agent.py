#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM-学术资料搜索智能体运行脚本

"""

import json
import sys
from pathlib import Path
from llm_paper_agent import LLMPaperAgent
def load_config():
    """加载配置文件"""
    config_path = Path("config.json")
    if config_path.exists():
        with open(config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    else:
        # 默认配置
        return {
            "deepseek_api_key": "sk-b408ee37d1a344bb8d3398c25a9664d0",
            "max_papers": 3,
            "search_keywords": "LLM reasoning optimization inference acceleration",
            "huggingface_token": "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",
            "kaggle_username": "daijingwen",
            "kaggle_key": "d88ccdca0c07b0883233adb1040288ed"
        }

def main():
    """主函数"""
    print("=" * 60)
    print("🤖 LLM-学术资料搜索智能体")
    print("=" * 60)

    # 加载配置
    config = load_config()

    # 获取用户输入
    if len(sys.argv) > 1:
        keywords = " ".join(sys.argv[1:])
    else:
        keywords = input("请输入搜索关键词 (默认: LLM推理优化): ").strip()
        if not keywords:
            keywords = "LLM reasoning optimization inference acceleration"

    print(f"\n🔍 搜索关键词: {keywords}")
    print(f"📊 计划搜索论文数量: {config.get('max_papers', 3)}")
    print("\n开始执行...")

    try:
        # 创建智能体
        deepseek_key = config.get('deepseek_api_key', 'sk-b408ee37d1a344bb8d3398c25a9664d0')
        serpapi_key = config.get('serpapi_key', None)
        # 命令行工具使用 anonymous 目录，与 Web 应用保持一致
        output_dir = Path("papers_output/anonymous")
        output_dir.mkdir(parents=True, exist_ok=True)
        agent = LLMPaperAgent(deepseek_key, serpapi_key, output_dir=output_dir)

        # 运行智能体
        result = agent.run(keywords)

        if "执行失败" in result:
            print(f"\n❌ {result}")
            return 1
        else:
            print(f"\n✅ 执行成功!")
            print(f"📄 报告文件: {result}")
            print(f"📁 输出目录: papers_output/")

            # 显示找到的论文
            if agent.papers:
                print(f"\n📚 找到的论文:")
                for i, paper in enumerate(agent.papers, 1):
                    print(f"  {i}. {paper.title[:60]}...")
                    print(f"     作者: {', '.join(paper.authors[:2])}{'等' if len(paper.authors) > 2 else ''}")
                    print(f"     时间: {paper.published_date}")
                    print()

            return 0

    except KeyboardInterrupt:
        print("\n\n⏹️  用户中断执行")
        return 1
    except Exception as e:
        print(f"\n❌ 执行出错: {e}")
        return 1


if __name__ == "__main__":
    exit_code = main()
    sys.exit(exit_code)
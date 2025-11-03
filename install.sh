#!/bin/bash
# LLM论文搜索智能体安装脚本

echo "🤖 LLM论文搜索智能体安装脚本"
echo "================================"

# 检查Python版本
python_version=$(python3 --version 2>&1)
if [[ $? -ne 0 ]]; then
    echo "❌ 错误: 未找到Python3，请先安装Python 3.8+"
    exit 1
fi

echo "✅ 检测到Python版本: $python_version"

# 创建虚拟环境（可选）
read -p "是否创建虚拟环境? (y/n): " create_venv
if [[ $create_venv == "y" || $create_venv == "Y" ]]; then
    echo "📦 创建虚拟环境..."
    python3 -m venv llm_agent_env
    source llm_agent_env/bin/activate
    echo "✅ 虚拟环境已激活"
fi

# 安装依赖
echo "📥 安装依赖包..."
pip install -r requirements.txt

if [[ $? -eq 0 ]]; then
    echo "✅ 依赖安装成功"
else
    echo "❌ 依赖安装失败"
    exit 1
fi

# 创建输出目录
mkdir -p papers_output
echo "✅ 创建输出目录: papers_output/"

# 设置执行权限
chmod +x run_agent.py
chmod +x llm_paper_agent.py

echo ""
echo "🎉 安装完成!"
echo ""
echo "使用方法:"
echo "  python run_agent.py                    # 使用默认关键词"
echo "  python run_agent.py 'your keywords'    # 自定义关键词"
echo ""
echo "配置文件: config.json"
echo "输出目录: papers_output/"
echo ""

if [[ $create_venv == "y" || $create_venv == "Y" ]]; then
    echo "注意: 下次使用时请先激活虚拟环境:"
    echo "  source llm_agent_env/bin/activate"
fi

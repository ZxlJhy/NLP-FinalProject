#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM-学术资料搜索智能体 Web应用启动脚本
"""

import os
import sys
from pathlib import Path

def check_dependencies():
    """检查依赖包"""
    try:
        import flask
        import flask_cors
        print("✅ Flask依赖检查通过")
        return True
    except ImportError as e:
        print(f"❌ 缺少依赖包: {e}")
        print("请运行: pip install -r requirements.txt")
        return False

def create_directories():
    """创建必要的目录"""
    directories = ['papers_output', 'papers_output/anonymous', 'templates', 'static', 'static/css', 'static/js']
    for directory in directories:
        Path(directory).mkdir(parents=True, exist_ok=True)
    print("✅ 目录结构检查完成")

def main():
    """主函数"""
    print("🚀 启动LLM-学术资料搜索智能体Web应用")
    print("=" * 50)
    
    # 检查依赖
    if not check_dependencies():
        sys.exit(1)
    
    # 创建目录
    create_directories()
    
    # 启动应用
    try:
        from app import app
        print("📱 Web应用启动成功!")
        print("🌐 访问地址: http://localhost:5000")
        print("🛑 按 Ctrl+C 停止服务")
        print("=" * 50)
        
        app.run(debug=False, host='0.0.0.0', port=5000)
        
    except KeyboardInterrupt:
        print("\n👋 服务已停止")
    except Exception as e:
        print(f"❌ 启动失败: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()

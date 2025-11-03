# 🚀 快速运行指南

## 一、安装依赖（首次运行）

```bash
cd /root/hku/10-27
pip install -r requirements.txt
```

## 二、选择运行方式

### 🌐 方式1：Web界面（推荐）

```bash
# 启动Web服务器
python run_web.py

# 打开浏览器访问
# http://localhost:5000
```

**特点**：
- ✅ 图形化界面，操作简单
- ✅ 实时进度显示
- ✅ 无需命令行操作

### 💻 方式2：命令行

```bash
# 直接运行（使用config.json中的配置）
python llm_paper_agent.py

# 或者使用运行脚本（可自定义关键词）
python run_agent.py "your keywords here"
```

**特点**：
- ✅ 快速执行
- ✅ 适合脚本集成
- ✅ 适合批量处理

## 三、配置API密钥

### 方法1：编辑配置文件

编辑 `config.json`：
```json
{
    "deepseek_api_key": "sk-your-api-key-here",
    "max_papers": 3
}
```

### 方法2：Web界面配置

1. 启动Web应用
2. 点击右上角"配置"按钮
3. 输入API密钥并保存

## 四、查看结果

### Web界面
- 在网页上直接查看论文列表
- 点击"下载PDF"或"下载报告"

### 命令行
```bash
# 查看生成的文件
ls -lh papers_output/

# 查看报告内容
cat papers_output/LLM推理优化论文报告_*.md
```

## 五、常见问题

### ❓ 依赖安装失败？
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### ❓ API调用失败？
- 检查 `config.json` 中的API密钥
- 确认密钥有效且有额度

### ❓ Web界面打不开？
```bash
# 检查端口是否被占用
netstat -an | grep 5000

# 修改端口（在app.py中）
# app.run(port=5001)
```

### ❓ 查看详细日志？
```bash
tail -f llm_agent.log
```

## ⏱️ 执行时间

- 搜索：5-10秒
- 下载：10-30秒/篇
- AI分析：30-60秒/篇
- **总计（3篇）**：约3-5分钟

---

**需要帮助？** 查看 `README.md` 获取完整文档。

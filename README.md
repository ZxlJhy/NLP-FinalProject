# LLM-学术资料搜索智能体

一个基于DeepSeek API的智能体，能够自动搜索、下载和分析学术论文和数据集，并生成结构化报告。

## 功能特性

- 🔍 **智能搜索**: 支持ArXiv和Google Scholar论文搜索
- 📥 **自动下载**: 自动下载论文PDF文件
- 🤖 **AI摘要**: 使用DeepSeek API生成详细的中文摘要
- 📊 **结构化报告**: 生成Markdown格式的研究报告
- 📚 **学术资料**: 支持论文和数据集搜索

## 🚀 快速开始

### 环境要求

- Python 3.8+
- 稳定的网络连接
- DeepSeek API密钥

### 1. 安装依赖

```bash
# 进入项目目录
cd /root/hku/10-27

# 安装所有依赖包
pip install -r requirements.txt
```

主要依赖包括：
- `openai` - DeepSeek API客户端
- `arxiv` - ArXiv论文搜索
- `flask` / `flask-cors` - Web服务器
- `PyPDF2` - PDF文件处理
- `requests` - HTTP请求
- `beautifulsoup4` - 网页解析

### 2. 配置API密钥

编辑 `config.json` 文件，设置您的DeepSeek API密钥：

```json
{
    "deepseek_api_key": "sk-your-api-key-here",
    "max_papers": 3,
    "search_keywords": "LLM reasoning optimization"
}
```

**或者**通过Web界面的配置功能设置（推荐）。

### 3. 运行项目

#### 🌐 方式一：Web界面（推荐）

启动Web应用：

```bash
python run_web.py
```

或者：

```bash
python app.py
```

然后在浏览器中访问：**http://localhost:5000**

**Web界面优势**：
- 📊 实时进度显示
- 🎨 现代化UI设计  
- ⚙️ 图形化配置管理
- 📁 文件管理功能
- 👁️ 报告预览功能

#### 💻 方式二：命令行界面

**使用运行脚本**：

```bash
# 使用默认关键词
python run_agent.py

# 自定义搜索关键词
python run_agent.py "transformer optimization quantization"
```

**直接运行主程序**：

```bash
python llm_paper_agent.py
```

这将使用 `config.json` 中的默认配置运行。

#### 📝 方式三：Python代码调用

```python
from llm_paper_agent import LLMPaperAgent

# 创建智能体实例
agent = LLMPaperAgent("your-deepseek-api-key")

# 运行搜索和分析
report_path = agent.run("LLM reasoning optimization")

print(f"报告已生成: {report_path}")
```

### 4. 查看结果

执行完成后，在 `papers_output/` 目录下会生成：

- 📄 **论文PDF文件**: `paper_1_标题.pdf`, `paper_2_标题.pdf`, ...
- 📊 **详细的研究报告**: `LLM推理优化论文报告_YYYYMMDD_HHMMSS.md`
- 📋 **执行日志文件**: `llm_agent.log`

**在Web界面中**，您可以直接：
- 查看论文列表和摘要
- 预览完整报告
- 下载PDF和报告文件

## 配置说明

编辑 `config.json` 文件可以自定义配置：

```json
{
    "deepseek_api_key": "your-api-key",
    "max_papers": 3,
    "search_keywords": "LLM reasoning optimization",
    "max_tokens": 2000,
    "temperature": 0.3
}
```

## 工作流程

1. **论文搜索**: 在ArXiv上搜索相关论文
2. **结果筛选**: 按时间和引用量排序
3. **PDF下载**: 自动下载论文PDF文件
4. **内容提取**: 从PDF中提取文本内容
5. **AI分析**: 使用DeepSeek API生成摘要和贡献点
6. **报告生成**: 生成结构化的Markdown报告

## 输出示例

生成的报告包含以下部分：

- 执行摘要
- 论文详细分析（标题、作者、摘要、贡献点）
- 总结与建议
- 技术发展趋势分析

## 注意事项

1. **API密钥**: 请确保DeepSeek API密钥有效且有足够额度
2. **网络连接**: 需要稳定的网络连接来下载论文
3. **存储空间**: 确保有足够空间存储PDF文件
4. **处理时间**: 每篇论文的处理时间约1-2分钟

## 📖 详细运行说明

### Web界面运行步骤

1. **启动服务器**
   ```bash
   python run_web.py
   ```
   看到以下输出表示启动成功：
   ```
   🚀 启动LLM-学术资料搜索智能体Web应用
   ✅ Flask依赖检查通过
   ✅ 目录结构检查完成
   📱 Web应用启动成功!
   🌐 访问地址: http://localhost:5000
   ```

2. **打开浏览器**
   - 访问 `http://localhost:5000`
   - 如果是在远程服务器，使用 `http://服务器IP:5000`

3. **使用界面**
   - 输入搜索关键词
   - 选择论文数量（3-10篇）
   - 点击"开始搜索"
   - 实时查看进度
   - 浏览结果并下载文件

### 命令行运行步骤

1. **检查配置**
   ```bash
   cat config.json
   ```
   确保API密钥已配置。

2. **运行脚本**
   ```bash
   python llm_paper_agent.py
   ```

3. **查看输出**
   - 终端会显示实时日志
   - 进度信息会实时更新
   - 完成后显示报告路径

4. **查看结果**
   ```bash
   ls -lh papers_output/
   cat papers_output/LLM推理优化论文报告_*.md
   ```

### 执行时间估算

- **搜索阶段**: 5-10秒（取决于网络）
- **下载阶段**: 10-30秒/篇（取决于PDF大小）
- **AI分析阶段**: 30-60秒/篇（取决于API响应速度）
- **报告生成**: 1-2秒

**总计**: 处理3篇论文大约需要 **3-5分钟**

## 故障排除

### 常见问题

#### 1. 依赖安装失败

**问题**: `pip install -r requirements.txt` 失败

**解决方案**:
```bash
# 更新pip
pip install --upgrade pip

# 使用清华镜像源
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

#### 2. API调用失败

**问题**: `HTTP 401` 或 `Invalid API key`

**解决方案**:
- 检查 `config.json` 中的API密钥是否正确
- 确认API密钥有效且有足够额度
- 在Web界面中重新配置API密钥

#### 3. PDF下载失败

**问题**: `Connection timeout` 或 `Failed to download`

**解决方案**:
- 检查网络连接
- 某些论文可能需要代理访问
- 查看日志文件了解详细错误信息

#### 4. Web界面无法访问

**问题**: 浏览器无法打开 `http://localhost:5000`

**解决方案**:
```bash
# 检查端口是否被占用
netstat -an | grep 5000

# 如果端口被占用，修改app.py中的端口号
# app.run(host='0.0.0.0', port=5001)
```

#### 5. 文本提取失败

**问题**: PDF无法提取文本或提取不完整

**解决方案**:
- 某些PDF可能是扫描版，无法提取文本
- 系统会自动使用摘要作为补充
- 查看日志文件了解详情

### 日志查看

**命令行日志**: 直接在终端查看输出

**文件日志**: 
```bash
# 查看完整日志
cat llm_agent.log

# 查看最近的错误
tail -n 50 llm_agent.log | grep ERROR

# 实时监控日志
tail -f llm_agent.log
```

**Web界面日志**: 在浏览器控制台（F12）查看JavaScript错误

## 扩展功能

- 支持更多学术搜索引擎
- 集成邮件发送功能
- 支持Notion/Word导出
- 添加论文质量评分
- 支持批量处理

## 技术栈

- Python 3.8+
- DeepSeek API
- ArXiv API
- PyPDF2 (PDF处理)
- BeautifulSoup (网页解析)
- OpenAI SDK

## 许可证

MIT License

---

如有问题或建议，请提交Issue或Pull Request。

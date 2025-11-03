# 多Agent协作系统说明

## 架构概述

本系统采用多Agent协作架构，将原本的单体Agent拆分为多个专业化Agent，实现更好的模块化和可扩展性。

## Agent组成

### 1. SearchAgent（搜索Agent）
**职责**：专门负责搜索论文和数据集
- 支持ArXiv和Google Scholar搜索
- 自动去重和排序
- 返回搜索结果列表

### 2. DownloadAgent（下载Agent）
**职责**：专门负责下载PDF文件
- 下载论文PDF文件
- 处理文件命名和存储
- 仅对论文类型执行（数据集不需要下载）

### 3. AnalysisAgent（分析Agent）
**职责**：专门负责使用LLM进行分析
- 使用DeepSeek API提取摘要
- 生成关键贡献点
- 生成数据介绍（对数据集）
- 这是唯一需要DeepSeek API的Agent

### 4. ReportAgent（报告Agent）
**职责**：专门负责生成报告
- 生成Markdown格式的结构化报告
- 支持论文和数据集两种类型
- 保存报告文件

### 5. CoordinatorAgent（协调Agent）
**职责**：协调所有Agent的工作流程
- 管理Agent之间的消息传递
- 协调工作流程执行
- 更新任务状态
- 处理错误和异常

## 工作流程

```
用户请求
    ↓
CoordinatorAgent
    ↓
1. SearchAgent → 搜索论文/数据集
    ↓
2. DownloadAgent → 下载PDF（仅论文）
    ↓
3. AnalysisAgent → LLM分析内容
    ↓
4. ReportAgent → 生成报告
    ↓
返回结果
```

## 优势

1. **模块化**：每个Agent职责单一，易于维护和扩展
2. **可扩展性**：可以轻松添加新的Agent或修改现有Agent
3. **错误隔离**：某个Agent出错不会影响其他Agent
4. **状态透明**：可以清楚看到每个Agent的工作状态
5. **并行潜力**：未来可以实现部分Agent的并行执行

## 消息传递机制

Agent之间通过消息队列进行通信：
- `AgentMessage` 类定义了消息结构
- Coordinator负责消息路由
- 支持任务、结果、状态、错误等多种消息类型

## 状态管理

每个Agent都有独立的状态：
- `idle`: 空闲
- `running`: 运行中
- `completed`: 完成
- `error`: 错误

Coordinator跟踪整个工作流程的状态和进度。

## 使用示例

```python
# 创建协调Agent
coordinator = CoordinatorAgent(api_key, serpapi_key)

# 设置状态回调
def status_callback(progress, agent_name, message):
    print(f"[{agent_name}] {progress}%: {message}")

coordinator.set_status_callback(status_callback)

# 执行工作流程
result = coordinator.execute_workflow(
    keywords="LLM optimization",
    max_papers=3,
    search_type="papers"
)
```

## 未来扩展

1. **并行处理**：让SearchAgent的多个搜索源并行执行
2. **Agent池**：创建多个相同类型的Agent并行工作
3. **智能调度**：根据任务复杂度动态分配Agent
4. **Agent监控**：添加更详细的Agent性能监控
5. **消息持久化**：保存Agent通信记录用于调试


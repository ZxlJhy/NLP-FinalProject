# 🔍 搜索优先级说明

## 📊 当前搜索优先级机制

### 搜索执行顺序

代码中的执行顺序（`llm_paper_agent.py` 第67-89行）：

```python
# 1. 先搜索ArXiv
arxiv_papers = self._search_arxiv(keywords, max_papers)

# 2. 再搜索Google Scholar  
scholar_papers = self._search_google_scholar(keywords, max_papers)

# 3. 合并结果（ArXiv在前）
all_papers = arxiv_papers + scholar_papers

# 4. 去重
unique_papers = self._deduplicate_papers(all_papers)

# 5. 排序
sorted_papers = sorted(unique_papers, 
                     key=lambda x: (x.published_date, x.citations), 
                     reverse=True)

# 6. 取前N篇
self.papers = sorted_papers[:max_papers]
```

---

## 🎯 优先级规则详解

### 规则1：搜索执行顺序
- ✅ **ArXiv优先搜索**（先执行）
- ✅ **Google Scholar后搜索**（后执行）

### 规则2：去重优先级
当同一篇论文出现在两个来源时：

- ✅ **ArXiv版本优先保留**
  - 原因：合并时 `arxiv_papers + scholar_papers`，ArXiv在前
  - 去重逻辑：保留首次出现的论文（按标题）
  - 结果：ArXiv的元数据被保留

- ⚠️ **Google Scholar版本被丢弃**
  - 如果同一篇论文在Google Scholar中也有，会被丢弃
  - 但Google Scholar独有的论文会保留

### 规则3：最终排序优先级

**排序依据**（按优先级）：
1. **发表时间**（`published_date`）
   - 最新的论文优先
   - 降序排序

2. **引用量**（`citations`）
   - 如果时间相同，引用量高的优先
   - 降序排序

**重要**：排序**不区分来源**，只看时间和引用量！

---

## 📈 实际优先级示例

### 场景1：同一篇论文在两个来源都存在

```
ArXiv: "Paper A" (2024-01-01, 0 citations)
Google Scholar: "Paper A" (2024-01-01, 100 citations)

结果：保留ArXiv版本，使用ArXiv的元数据（可能没有引用量信息）
```

### 场景2：不同论文

```
ArXiv: "Paper B" (2024-01-01, 0 citations)
Google Scholar: "Paper C" (2023-06-01, 50 citations)

最终排序：
1. Paper B (2024-01-01) - 时间更新
2. Paper C (2023-06-01) - 时间较旧
```

### 场景3：时间相同，引用量不同

```
ArXiv: "Paper D" (2024-01-01, 0 citations)
Google Scholar: "Paper E" (2024-01-01, 200 citations)

最终排序：
1. Paper E (2024-01-01, 200 citations) - 引用量高
2. Paper D (2024-01-01, 0 citations) - 引用量低
```

---

## 🎯 当前机制的特点

### ✅ 优点

1. **ArXiv数据质量**
   - ArXiv提供完整的PDF直接下载链接
   - 元数据更规范和完整
   - 预印本更新更快

2. **Google Scholar补充**
   - 提供引用量信息（如果ArXiv中没有）
   - 覆盖更广泛的学术资源
   - 补充ArXiv没有的期刊/会议论文

3. **公平排序**
   - 最终按学术价值排序（时间+引用量）
   - 不偏向任一来源

### ⚠️ 限制

1. **引用量信息可能丢失**
   - 如果论文在ArXiv中，即使Google Scholar有引用量，也会使用ArXiv的元数据
   - ArXiv的Paper对象可能没有引用量字段

2. **去重可能不完美**
   - 仅按标题去重，可能出现误判
   - 不同版本可能被视为不同论文

---

## 🔧 如何修改优先级

如果您想改变优先级，可以修改以下部分：

### 方案1：Google Scholar优先保留

```python
# 修改合并顺序
all_papers = scholar_papers + arxiv_papers  # Google Scholar在前
```

### 方案2：按来源加权排序

```python
# 添加来源权重
def get_priority_score(paper):
    source_weight = 10 if paper.venue == "Google Scholar" else 5
    time_score = datetime.now() - datetime.strptime(paper.published_date, "%Y-%m-%d")
    citation_score = paper.citations * 0.1
    return source_weight + time_score.days + citation_score

sorted_papers = sorted(unique_papers, key=get_priority_score, reverse=True)
```

### 方案3：合并重复论文的信息

```python
# 如果同一篇论文在两个来源，合并它们的信息
# 保留ArXiv的PDF链接，使用Google Scholar的引用量
```

---

## 📊 当前实际优先级总结

**综合优先级**：

1. **去重阶段**：ArXiv优先（保留ArXiv版本的元数据）
2. **排序阶段**：学术价值优先（时间 + 引用量）
3. **最终结果**：最优论文（不区分来源）

**简单来说**：
- 如果论文在ArXiv上，用ArXiv的数据
- 如果论文只在Google Scholar上，用Google Scholar的数据  
- 最终按学术价值（时间+引用量）排序，不偏袒任一来源

---

## 💡 建议

当前机制是合理的：
- ✅ ArXiv提供更可靠的下载链接
- ✅ Google Scholar补充引用量和期刊信息
- ✅ 最终排序公平，按学术价值

如需调整优先级，可以根据具体需求修改代码逻辑。

+ 程序运行步骤

```bash
cd /root/hku/10-27
pip install -r requirements.txt
python run_web.py
```

+ 已经支持的文献搜索引擎

  + https://arxiv.org

  + https://scholar.google.com 不能直接爬虫 使用SerpAPI（每月250次免费搜索）

  + 当前机制：

    + 去重阶段：ArXiv 优先（保留 ArXiv 的元数据）

    + 排序阶段：学术价值优先（时间 + 引用量）

    + 最终结果：最优论文列表（不区分来源）

      

+ 已经支持的数据集搜索引擎
  + https://arxiv.org
  + https://scholar.google.com 不能直接爬虫 使用SerpAPI（每月250次免费搜索）
  + 当前机制：
    + 优先google scholar 其次Arxiv

+ 用户名：admin 密码：123456
+ （个性化推荐模块、研究趋势分析和研究热点预测模块、RAG）、多Agent协作（分析、个性）、对话历史（可调用文件）、上线、数据集下载

+ 实现并行处理，加快运行速度



可以改进的地方：

1.除了支持文献、数据集以外，增加其他的和科研探究所需资料相关的内容、api

2.优化前端页面，增加一些更加人性化的功能

3.丰富功能（如新增可以利用数据集绘制图线的功能）

4.其他一切能体现工作量，增加丰富度的内容

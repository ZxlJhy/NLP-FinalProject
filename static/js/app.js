// LLM-学术资料搜索智能体前端JavaScript

let statusInterval;
let isRunning = false;

// 页面加载完成后初始化
document.addEventListener('DOMContentLoaded', function() {
    initializeApp();
    loadConfig();
    loadFiles();
    checkLoginStatus();  // 这会调用updateUserInterface，进而加载对话和历史
});

// 初始化应用
function initializeApp() {
    // 温度滑块事件
    const temperatureSlider = document.getElementById('temperature');
    const temperatureValue = document.getElementById('temperatureValue');
    
    if (temperatureSlider) {
        temperatureSlider.addEventListener('input', function() {
            temperatureValue.textContent = this.value;
        });
        
        // 初始化温度值显示
        if (temperatureValue) {
            temperatureValue.textContent = temperatureSlider.value;
        }
    }
    
    // 初始化搜索类型
    onSearchTypeChange();
}

// 将Markdown转换为简洁的HTML（用于数据介绍）
function convertMarkdownToSimpleHTML(markdown, maxLength = 400) {
    if (!markdown) return '';
    
    let text = markdown.trim();
    let truncated = false;
    
    // 截断长度（在合适的位置截断，避免截断句子）
    if (text.length > maxLength) {
        const lastPeriod = text.lastIndexOf('。', maxLength);
        const lastPeriodEn = text.lastIndexOf('.', maxLength);
        const cutPoint = Math.max(lastPeriod, lastPeriodEn, maxLength);
        text = text.substring(0, cutPoint);
        truncated = true;
    }
    
    // 移除markdown标题符号（#）
    text = text.replace(/^#{1,6}\s+/gm, '');
    
    // 转换粗体 **text** 或 __text__ -> <strong>text</strong>
    text = text.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    text = text.replace(/__(.+?)__/g, '<strong>$1</strong>');
    
    // 移除链接的markdown格式 [text](url) -> text
    text = text.replace(/\[([^\]]+)\]\([^\)]+\)/g, '$1');
    
    // 移除代码块
    text = text.replace(/```[\s\S]*?```/g, '');
    text = text.replace(/`([^`]+)`/g, '$1');
    
    // 转换列表项 - item -> • item（保留换行）
    const lines = text.split('\n');
    const processedLines = lines.map(line => {
        line = line.trim();
        // 处理无序列表
        if (/^[-*]\s+/.test(line)) {
            return '• ' + line.replace(/^[-*]\s+/, '');
        }
        // 处理有序列表，转换为简单文本
        if (/^\d+\.\s+/.test(line)) {
            return line.replace(/^\d+\.\s+/, '');
        }
        return line;
    });
    text = processedLines.join('\n');
    
    // 将多个连续换行转换为单个换行
    text = text.replace(/\n{3,}/g, '\n\n');
    
    // 转换换行符为 <br>（但保留段落间距）
    text = text.replace(/\n\n/g, '</p><p>');
    text = text.replace(/\n/g, '<br>');
    text = '<p>' + text + '</p>';
    
    // 清理空段落
    text = text.replace(/<p>\s*<\/p>/g, '');
    text = text.replace(/<p>(<br>\s*)+<\/p>/g, '');
    
    // 如果截断了，添加省略号
    if (truncated) {
        text = text.replace(/<\/p>$/, '... </p>');
    }
    
    return text;
}

// 搜索类型切换
function onSearchTypeChange() {
    const searchType = document.getElementById('searchType').value;
    const keywordsLabel = document.getElementById('keywordsLabel');
    const keywordsInput = document.getElementById('keywords');
    const maxPapersLabel = document.getElementById('maxPapersLabel');
    
    // 根据类型更新界面
    switch(searchType) {
        case 'papers':
            keywordsLabel.textContent = '搜索关键词';
            keywordsInput.placeholder = '输入搜索关键词，如：LLM推理优化、transformer optimization等';
            maxPapersLabel.textContent = '论文数量';
            updateMaxPapersOptions('篇', ['3', '5', '10']);
            break;
        case 'datasets':
            keywordsLabel.textContent = '数据集关键词';
            keywordsInput.placeholder = '输入数据集名称或关键词，如：ImageNet、COCO dataset等';
            maxPapersLabel.textContent = '数据集数量';
            updateMaxPapersOptions('个', ['3', '5', '10']);
            break;
    }
}

// 更新数量选项
function updateMaxPapersOptions(suffix, values) {
    const select = document.getElementById('maxPapers');
    const currentValue = select.value;
    select.innerHTML = '';
    
    values.forEach(value => {
        const option = document.createElement('option');
        option.value = value;
        option.textContent = value + suffix;
        if (value === currentValue) {
            option.selected = true;
        }
        select.appendChild(option);
    });
}

// HTML转义函数
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// 开始任务
async function startTask() {
    const keywords = document.getElementById('keywords').value.trim();
    const maxPapers = parseInt(document.getElementById('maxPapers').value);
    const searchType = document.getElementById('searchType').value;
    
    if (!keywords) {
        showError('请输入搜索关键词');
        return;
    }
    
    try {
        const response = await fetch('/api/start', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                keywords: keywords,
                max_papers: maxPapers,
                search_type: searchType
            })
        });
        
        if (response.ok) {
            isRunning = true;
            // 清除Agent状态缓存，准备新任务
            lastAgentsStatus = null;
            // 新任务开始时，默认收起Agent状态面板
            collapseAgentsStatus();
            // 清空之前的搜索结果
            clearResults();
            updateUI();
            startStatusPolling();
            // 刷新历史列表（延迟确保后端已保存）
            setTimeout(() => {
                loadHistory();
            }, 1000);
        } else {
            const error = await response.json();
            showError(error.error || '启动任务失败');
        }
    } catch (error) {
        showError('网络错误: ' + error.message);
    }
}

// 停止任务
async function stopTask() {
    try {
        await fetch('/api/stop', {
            method: 'POST'
        });
        isRunning = false;
        updateUI();
        stopStatusPolling();
        stopAgentsStatusPolling();
        // 不再自动收起，保持用户手动展开的状态
    } catch (error) {
        showError('停止任务失败: ' + error.message);
    }
}

// 开始状态轮询
function startStatusPolling() {
    statusInterval = setInterval(updateStatus, 1000);
}

// 停止状态轮询
function stopStatusPolling() {
    if (statusInterval) {
        clearInterval(statusInterval);
        statusInterval = null;
    }
    stopAgentsStatusPolling(); // 同时停止Agent状态轮询，避免闪烁
}

// 更新状态
async function updateStatus() {
    try {
        const response = await fetch('/api/status');
        const status = await response.json();
        
        updateProgress(status);
        
        // 如果任务完成且结果存在，立即显示结果
        if (!status.running && status.papers && status.papers.length > 0) {
            isRunning = false;
            updateUI();
            stopStatusPolling();
            stopAgentsStatusPolling(); // 停止Agent状态轮询，避免闪烁
            // 不再自动收起，保持用户手动展开的状态
            updatePapersList(status.papers);
            showResults(); // 确保结果显示
            // 保存报告路径（这次搜索结果对应的报告）
            if (status.report_path) {
                window.currentReportPath = status.report_path;
                console.log('当前搜索结果报告路径:', status.report_path);
            }
            // 任务完成后刷新搜索历史，使"查看结果"按钮可用
            // 延迟一下确保后端已经保存了结果
            setTimeout(() => {
                loadHistory();
                // 推荐与趋势功能暂时下线：不再触发
            }, 500);
        } else if (status.error) {
            showError(status.error);
            isRunning = false;
            updateUI();
            stopStatusPolling();
            stopAgentsStatusPolling();
            // 不再自动收起，保持用户手动展开的状态
            // 即使有错误，也刷新一下历史（可能部分结果已保存）
            setTimeout(() => {
                loadHistory();
            }, 300);
        } else if (!status.running && status.progress === 100) {
            // 任务完成但可能没有结果（比如搜索失败），也刷新历史
            isRunning = false;
            updateUI();
            stopStatusPolling();
            stopAgentsStatusPolling();
            setTimeout(() => {
                loadHistory();
            }, 300);
        } else {
            // 任务进行中，更新论文列表（如果有）
            if (status.papers && status.papers.length > 0) {
                updatePapersList(status.papers);
            }
        }
    } catch (error) {
        console.error('状态更新失败:', error);
    }
}

// 更新进度显示
function updateProgress(status) {
    const progressPanel = document.getElementById('progressPanel');
    const progressFill = document.getElementById('progressFill');
    const progressText = document.getElementById('progressText');
    const currentStep = document.getElementById('currentStep');
    const currentMessage = document.getElementById('currentMessage');
    
        if (status.running || status.progress > 0) {
        progressPanel.style.display = 'block';
        progressFill.style.width = status.progress + '%';
        progressText.textContent = status.progress + '%';
        currentStep.textContent = status.current_step || '处理中...';
        currentMessage.textContent = status.message || '正在处理...';
        
        // 如果有Agent状态信息，更新Agent状态显示
        if (status.agents) {
            updateAgentsStatus(status.agents);
            // 如果是运行中，加载详细状态（只在运行中时轮询）
            if (status.running) {
                loadDetailedAgentsStatus();
            } else {
                // 任务完成时，停止轮询，不再加载详细状态（避免闪烁）
                stopAgentsStatusPolling();
            }
        } else {
            // 没有Agent状态信息时，停止轮询
            stopAgentsStatusPolling();
        }
    } else {
        progressPanel.style.display = 'none';
    }
}

// 更新Agent状态显示
function updateAgentsStatus(agents) {
    const agentsStatus = document.getElementById('agentsStatus');
    const agentsGrid = document.getElementById('agentsGrid');
    
    if (!agentsStatus || !agentsGrid) return;
    
    // 显示Agent状态面板（不改变展开/收起状态）
    agentsStatus.style.display = 'block';
    
    // 只在第一次显示时设置默认收起状态（如果还没有设置过）
    const agentsStatusContent = document.getElementById('agentsStatusContent');
    if (agentsStatusContent && !agentsStatusContent.classList.contains('collapsed') && 
        !agentsStatusContent.classList.contains('expanded')) {
        // 如果既没有collapsed也没有expanded标记，说明是第一次显示，设置为收起
        agentsStatusContent.classList.add('collapsed');
        const toggleIcon = document.getElementById('agentsToggleIcon');
        if (toggleIcon) {
            toggleIcon.className = 'fas fa-chevron-right'; // 收起时显示右箭头
        }
    }
    
    // Agent名称映射
    const agentNames = {
        'search': '搜索Agent',
        'download': '下载Agent',
        'analysis': '分析Agent',
        'report': '报告Agent'
    };
    
    // 状态名称映射
    const statusNames = {
        'idle': '空闲',
        'running': '运行中',
        'completed': '已完成',
        'error': '错误'
    };
    
    agentsGrid.innerHTML = Object.entries(agents).map(([key, agent]) => {
        const name = agentNames[key] || key;
        const status = agent.status || 'idle';
        const statusName = statusNames[status] || status;
        const hasResult = agent.has_result || false;
        const hasError = agent.has_error || false;
        
        return `
            <div class="agent-status-card ${status}">
                <div class="agent-status-card-header">
                    <div class="agent-status-card-name">${name}</div>
                    <span class="agent-status-badge ${status}">${statusName}</span>
                </div>
                <div class="agent-status-info">
                    ${hasResult ? '<div class="agent-status-info-item"><span>有结果</span><span>✓</span></div>' : ''}
                    ${hasError ? '<div class="agent-status-info-item"><span>有错误</span><span style="color: #ff6b6b;">✗</span></div>' : ''}
                </div>
            </div>
        `;
    }).join('');
}

// 收起Agent状态面板（不切换，强制收起）- 只在任务开始时调用
function collapseAgentsStatus() {
    const content = document.getElementById('agentsStatusContent');
    const icon = document.getElementById('agentsToggleIcon');
    
    if (!content || !icon) return;
    
    // 强制收起，并清除展开标记
    content.classList.add('collapsed');
    content.classList.remove('expanded');
    icon.className = 'fas fa-chevron-right';
}

// 切换Agent状态面板显示
function toggleAgentsStatus() {
    const content = document.getElementById('agentsStatusContent');
    const icon = document.getElementById('agentsToggleIcon');
    
    if (!content || !icon) return;
    
    if (content.classList.contains('collapsed')) {
        // 展开
        content.classList.remove('collapsed');
        content.classList.add('expanded'); // 标记为已展开
        icon.className = 'fas fa-chevron-down';
    } else {
        // 收起
        content.classList.add('collapsed');
        content.classList.remove('expanded'); // 移除展开标记
        icon.className = 'fas fa-chevron-right';
    }
}

// 获取详细的Agent状态
async function loadDetailedAgentsStatus() {
    try {
        const response = await fetch('/api/agents/status');
        if (response.ok) {
            const data = await response.json();
            if (data.agents && Object.keys(data.agents).length > 0) {
                updateDetailedAgentsStatus(data);
            }
        }
    } catch (error) {
        console.error('加载Agent状态失败:', error);
    }
}

// 全局变量：存储Agent状态轮询的定时器ID
let agentsStatusTimer = null;
// 存储上一次的Agent状态，用于比较避免不必要的DOM更新
let lastAgentsStatus = null;

// 更新详细的Agent状态
function updateDetailedAgentsStatus(data) {
    const agentsGrid = document.getElementById('agentsGrid');
    if (!agentsGrid) return;
    
    // 检查状态是否真正改变，避免不必要的DOM更新
    const currentStatusStr = JSON.stringify(data.agents);
    const workflowStatus = data.workflow_status;
    const isRunning = workflowStatus && workflowStatus.status === 'running';
    
    // 如果状态没有改变且任务不在运行中，停止轮询并返回
    if (lastAgentsStatus === currentStatusStr && !isRunning) {
        stopAgentsStatusPolling();
        return;
    }
    
    // 如果任务不在运行中，停止轮询
    if (!isRunning) {
        stopAgentsStatusPolling();
    }
    
    // 更新缓存的状态
    lastAgentsStatus = currentStatusStr;
    
    const agentNames = {
        'search': '搜索Agent',
        'download': '下载Agent',
        'analysis': '分析Agent',
        'report': '报告Agent'
    };
    
    const statusNames = {
        'idle': '空闲',
        'running': '运行中',
        'completed': '已完成',
        'error': '错误'
    };
    
    agentsGrid.innerHTML = Object.entries(data.agents).map(([key, agent]) => {
        const name = agentNames[key] || key;
        const status = agent.status || 'idle';
        const statusName = statusNames[status] || status;
        const resultSummary = agent.result_summary || {};
        
        return `
            <div class="agent-status-card ${status}">
                <div class="agent-status-card-header">
                    <div class="agent-status-card-name">${name}</div>
                    <span class="agent-status-badge ${status}">${statusName}</span>
                </div>
                <div class="agent-status-info">
                    ${resultSummary.papers_count !== undefined ? 
                        `<div class="agent-status-info-item"><span>找到结果</span><span>${resultSummary.papers_count}个</span></div>` : ''}
                    ${resultSummary.downloaded_count !== undefined ? 
                        `<div class="agent-status-info-item"><span>已下载</span><span>${resultSummary.downloaded_count}个</span></div>` : ''}
                    ${resultSummary.report_path ? 
                        `<div class="agent-status-info-item"><span>报告</span><span style="font-size:10px;">已生成</span></div>` : ''}
                    ${agent.error ? 
                        `<div class="agent-status-error">错误: ${agent.error}</div>` : ''}
                </div>
            </div>
        `;
    }).join('');
    
    // 清除之前的定时器
    if (agentsStatusTimer) {
        clearTimeout(agentsStatusTimer);
        agentsStatusTimer = null;
    }
    
    // 只在任务运行中时继续轮询，避免闪烁
    if (isRunning) {
        agentsStatusTimer = setTimeout(loadDetailedAgentsStatus, 2000);
    }
}

// 停止Agent状态轮询
function stopAgentsStatusPolling() {
    if (agentsStatusTimer) {
        clearTimeout(agentsStatusTimer);
        agentsStatusTimer = null;
    }
    // 清除状态缓存，下次任务开始时可以重新轮询
    lastAgentsStatus = null;
}

// 更新论文列表
// 更新论文列表
function updatePapersList(papers, searchType = null) {
    const papersList = document.getElementById('papersList');
    const currentSearchType = searchType || document.getElementById('searchType').value;
    console.log('=== DEBUG: updatePapersList called ===');
    console.log('Search type:', currentSearchType);
    console.log('Papers data:', papers);

    if (papers && papers.length > 0) {
        console.log('First item structure:', papers[0]);
        console.log('First item keys:', Object.keys(papers[0]));
        console.log('First item pdf_filename:', papers[0].pdf_filename);
    }
    // 根据搜索类型确定显示文本
    const typeNames = {
        'papers': '论文',
        'datasets': '数据集'
    };
    const typeName = typeNames[currentSearchType] || '论文';

    if (!papers || papers.length === 0) {
        papersList.innerHTML = `<p style="text-align: center; color: #666; padding: 20px;">暂无${typeName}数据</p>`;
        return;
    }

    // 更新结果面板标题
    // 更新结果面板标题
    const resultsHeader = document.querySelector('.results-header h3');
    if (resultsHeader) {
        resultsHeader.textContent = `搜索结果 (${papers.length} 个${typeName})`;
    }

    papersList.innerHTML = papers.map((paper, index) => {
        // 论文的显示保持不变
        if (currentSearchType === 'papers') {
            // 根据类型决定是否显示作者
            const authorsHtml = paper.authors && paper.authors.length > 0
                ? `<div class="paper-authors">
                <i class="fas fa-user"></i> ${paper.authors.join(', ')}${paper.authors.length > 3 ? '等' : ''}
               </div>`
                : '';

            // 根据类型决定是否显示PDF下载按钮
            const pdfButton = paper.pdf_filename
                ? `<button class="btn btn-outline" onclick="downloadPDF('${paper.pdf_filename}')">
                <i class="fas fa-download"></i> PDF
               </button>`
                : '';

            return `
        <div class="paper-card">
            <div class="paper-header">
                <div class="paper-title">${paper.title}</div>
                <div class="paper-actions">
                    ${pdfButton}
                    <button class="btn btn-outline" onclick="openPaper('${paper.url}')">
                        <i class="fas fa-external-link-alt"></i> 查看详情
                    </button>
                </div>
            </div>
            <div class="paper-meta">
                ${authorsHtml}
                <div class="paper-date">
                    <i class="fas fa-calendar"></i> ${paper.published_date || '未知'}
                </div>
                <div class="paper-venue">
                    <i class="fas fa-book"></i> ${paper.venue || '未知来源'}
                </div>
            </div>
            <div class="paper-summary">
                ${paper.summary || '暂无摘要'}
            </div>
            ${paper.key_contributions && paper.key_contributions.length > 0 ? `
                <div class="paper-contributions">
                    <h4>关键贡献</h4>
                    <ul>
                        ${paper.key_contributions.map(contribution => `<li>${contribution}</li>`).join('')}
                    </ul>
                </div>
            ` : ''}
        </div>
        `;
        }
        // 数据集的显示
        else {
            // 数据集下载按钮
            const datasetButtons = paper.pdf_filename
                ? `<button class="btn btn-outline" onclick="downloadDataset('${paper.pdf_filename}')">
                <i class="fas fa-download"></i> 下载
               </button>`
                : '';

            // 数据源信息
            const sourceInfo = paper.source
                ? `<div class="dataset-source">
                 <i class="fas fa-database"></i> 数据源: ${paper.source}
                 ${paper.size ? `<span style="margin-left: 10px;"><i class="fas fa-hdd"></i> 大小: ${paper.size}</span>` : ''}
               </div>`
                : '';

            // 清理摘要文本，移除多余的markdown标记
            const cleanSummary = paper.summary
                ? paper.summary
                    .replace(/^###\s*/gm, '')
                    .replace(/^##\s*/gm, '')
                    .replace(/^#\s*/gm, '')
                    .replace(/\*\*(.*?)\*\*/g, '$1')
                    .replace(/\*(.*?)\*/g, '$1')
                    .trim()
                : '';

            // 生成简洁的摘要
            const shortSummary = cleanSummary
                ? (cleanSummary.length > 150 ? cleanSummary.substring(0, 150) + '...' : cleanSummary)
                : '暂无描述';

            return `
        <div class="paper-card dataset-card">
            <div class="paper-header">
                <div class="paper-title">${paper.title}</div>
                <div class="paper-actions">
                    ${datasetButtons}
                    <button class="btn btn-outline" onclick="openItem('${paper.url || (paper.download_urls && paper.download_urls[0]) || ''}')">
                        <i class="fas fa-external-link-alt"></i> 查看详情
                    </button>
                </div>
            </div>
            <div class="paper-meta">
                ${sourceInfo}
            </div>
            <div class="paper-summary">
                ${shortSummary}
            </div>
            ${paper.data_introduction ? `
                <div class="paper-data-intro">
                    <h4>
                        <i class="fas fa-database"></i> 数据介绍
                    </h4>
                    <div>
                        ${convertMarkdownToSimpleHTML(paper.data_introduction, 400)}
                    </div>
                </div>
            ` : ''}
            ${paper.key_contributions && paper.key_contributions.length > 0 ? `
                <div class="paper-contributions">
                    <h4>关键特点</h4>
                    <ul>
                        ${paper.key_contributions.map(contribution => `<li>${contribution}</li>`).join('')}
                    </ul>
                </div>
            ` : ''}
        </div>
        `;
        }
    }).join('');
}
// 新增：打开项目（统一处理论文和数据集）
function openItem(url) {
    if (url) {
        window.open(url, '_blank');
    } else {
        showNotification('暂无可用链接', 'info');
    }
}



// 显示结果面板
// 清空搜索结果
function clearResults() {
    const resultsPanel = document.getElementById('resultsPanel');
    const papersList = document.getElementById('papersList');
    
    if (resultsPanel) {
        resultsPanel.style.display = 'none';
    }
    if (papersList) {
        papersList.innerHTML = '';
    }
    // 清空报告路径
    window.currentReportPath = '';
}

function showResults() {
    const resultsPanel = document.getElementById('resultsPanel');
    resultsPanel.style.display = 'block';
    resultsPanel.scrollIntoView({ behavior: 'smooth' });
}

// 更新UI状态
function updateUI() {
    const startBtn = document.getElementById('startBtn');
    const stopBtn = document.getElementById('stopBtn');
    const keywordsInput = document.getElementById('keywords');
    const maxPapersSelect = document.getElementById('maxPapers');
    const searchTypeSelect = document.getElementById('searchType');
    
    if (isRunning) {
        startBtn.style.display = 'none';
        stopBtn.style.display = 'inline-flex';
        keywordsInput.disabled = true;
        maxPapersSelect.disabled = true;
        if (searchTypeSelect) searchTypeSelect.disabled = true;
    } else {
        startBtn.style.display = 'inline-flex';
        stopBtn.style.display = 'none';
        keywordsInput.disabled = false;
        maxPapersSelect.disabled = false;
        if (searchTypeSelect) searchTypeSelect.disabled = false;
    }
}

// 显示错误
function showError(message) {
    const errorPanel = document.getElementById('errorPanel');
    const errorMessage = document.getElementById('errorMessage');
    
    errorMessage.textContent = message;
    errorPanel.style.display = 'block';
}

// 隐藏错误
function hideError() {
    const errorPanel = document.getElementById('errorPanel');
    errorPanel.style.display = 'none';
}

// 下载PDF
function downloadPDF(filename) {
    window.open(`/api/download/${filename}`, '_blank');
}

//下载数据集
function downloadDataset(filename) {

    window.open(`/api/download/${filename}`, '_blank');
}

// 获取文件名前缀的辅助函数
function getFilenamePrefix() {
    // 这里需要从全局变量或页面中获取用户信息和对话信息
    // 假设这些信息存储在全局变量或可以通过其他方式获取
    let prefix = "";

    // 如果有用户名和对话编号
    if (window.currentUsername && window.currentConversationNumber) {
        prefix = `${window.currentUsername}-对话${window.currentConversationNumber}-`;
    }

    // 如果有搜索编号
    if (window.currentSearchId) {
        prefix = `${prefix}搜索${window.currentSearchId}-`;
    }

    return prefix;
}

// 下载报告
async function downloadReport(reportPath = null) {
    try {
        const pathToUse = reportPath || window.currentReportPath;
        let response = pathToUse ? 
            fetch('/api/report', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ report_path: pathToUse })
            }) :
            fetch('/api/report');
        response = await response;
        if (response.ok) {
            const data = await response.json();
            // 成功时回写当前报告路径
            if (data.report_path) {
                window.currentReportPath = data.report_path;
            }
            const blob = new Blob([data.content], { type: 'text/markdown' });
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `LLM论文报告_${new Date().toISOString().slice(0, 10)}.md`;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            window.URL.revokeObjectURL(url);
            return;
        }
        // 首次失败：清空路径并GET重试（触发后端最新报告兜底）
        try {
            const errData = await response.json().catch(() => ({}));
            if (errData && errData.error) {
                console.warn('下载报告失败(首次):', errData.error);
            }
        } catch {}
        window.currentReportPath = '';
        const retry = await fetch('/api/report');
        if (retry.ok) {
            const data = await retry.json();
            if (data.report_path) {
                window.currentReportPath = data.report_path;
            }
            const blob = new Blob([data.content], { type: 'text/markdown' });
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `LLM论文报告_${new Date().toISOString().slice(0, 10)}.md`;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            window.URL.revokeObjectURL(url);
        } else {
            const err = await retry.json().catch(() => ({}));
            showError(err.error || '报告未生成或下载失败');
        }
    } catch (error) {
        showError('下载报告失败: ' + error.message);
    }
}

// 预览报告
async function previewReport(reportPath = null) {
    try {
        const pathToUse = reportPath || window.currentReportPath;
        let response = pathToUse ? 
            fetch('/api/report', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ report_path: pathToUse })
            }) :
            fetch('/api/report');
        response = await response;
        if (response.ok) {
            const data = await response.json();
            if (data.report_path) {
                window.currentReportPath = data.report_path;
            }
            const reportContent = document.getElementById('reportContent');
            reportContent.innerHTML = formatMarkdown(data.content);
            showReport();
            return;
        }
        // 首次失败：清空路径并GET重试
        try {
            const errData = await response.json().catch(() => ({}));
            if (errData && errData.error) {
                console.warn('预览报告失败(首次):', errData.error);
            }
        } catch {}
        window.currentReportPath = '';
        const retry = await fetch('/api/report');
        if (retry.ok) {
            const data = await retry.json();
            if (data.report_path) {
                window.currentReportPath = data.report_path;
            }
            const reportContent = document.getElementById('reportContent');
            reportContent.innerHTML = formatMarkdown(data.content);
            showReport();
        } else {
            const err = await retry.json().catch(() => ({}));
            showError(err.error || '报告未生成');
        }
    } catch (error) {
        showError('加载报告失败: ' + error.message);
    }
}

// 格式化Markdown内容
function formatMarkdown(content) {
    return content
        .replace(/^# (.*$)/gim, '<h1>$1<\/h1>')
        .replace(/^## (.*$)/gim, '<h2>$1<\/h2>')
        .replace(/^### (.*$)/gim, '<h3>$1<\/h3>')
        .replace(/^#### (.*$)/gim, '<h4>$1<\/h4>')
        .replace(/^##### (.*$)/gim, '<h5>$1<\/h5>')
        .replace(/\*\*(.*?)\*\*/gim, '<strong>$1<\/strong>')
        .replace(/\*(.*?)\*/gim, '<em>$1<\/em>')
        .replace(/^\- (.*$)/gim, '<li>$1<\/li>')
        .replace(/^(\d+)\. (.*$)/gim, '<li>$1. $2<\/li>')
        .replace(/\n\n/gim, '<\/p><p>')
        .replace(/\n/gim, '<br>')
        .replace(/^(.*)$/gim, '<p>$1<\/p>')
        .replace(/<p><h/gim, '<h')
        .replace(/<\/h([1-6])><\/p>/gim, '<\/h$1>')
        .replace(/<p><ul>/gim, '<ul>')
        .replace(/<\/ul><\/p>/gim, '<\/ul>');
}

// ===== 报告预览增强：目录与锚点 =====
function slugify(text) {
    return text.toLowerCase().trim().replace(/[^a-z0-9\u4e00-\u9fa5\s-]/g, '').replace(/\s+/g, '-');
}

function enhanceReportPreview() {
    const reportContent = document.getElementById('reportContent');
    if (!reportContent) return;

    // 若已增强过，避免重复包装
    if (document.getElementById('reportPreviewWrapper')) return;

    // 创建容器：两栏布局
    const wrapper = document.createElement('div');
    wrapper.id = 'reportPreviewWrapper';
    wrapper.style.display = 'flex';
    wrapper.style.gap = '20px';

    const toc = document.createElement('div');
    toc.id = 'reportToc';
    toc.style.width = '240px';
    toc.style.maxHeight = '60vh';
    toc.style.overflowY = 'auto';
    toc.style.position = 'sticky';
    toc.style.top = '0';
    toc.style.borderRight = '1px solid #eee';
    toc.style.paddingRight = '12px';

    const contentWrapper = document.createElement('div');
    contentWrapper.id = 'reportViewport';
    contentWrapper.style.flex = '1';

    // 将 reportContent 移入 contentWrapper
    const parent = reportContent.parentElement;
    contentWrapper.appendChild(reportContent);

    // 构建目录：收集 h2-h5
    const headings = Array.from(reportContent.querySelectorAll('h2, h3, h4, h5'));
    if (headings.length > 0) {
        const tocTitle = document.createElement('div');
        tocTitle.style.fontWeight = '600';
        tocTitle.style.color = '#333';
        tocTitle.style.marginBottom = '8px';
        tocTitle.textContent = '目录';
        toc.appendChild(tocTitle);

        const list = document.createElement('div');
        list.style.display = 'flex';
        list.style.flexDirection = 'column';
        list.style.gap = '6px';

        headings.forEach((h) => {
            const text = h.textContent || '';
            const id = h.id || slugify(text);
            h.id = id;
            const level = parseInt(h.tagName.substring(1), 10); // 2-5
            const item = document.createElement('a');
            item.href = `#${id}`;
            item.textContent = text;
            item.style.textDecoration = 'none';
            item.style.color = '#444';
            item.style.fontSize = level === 2 ? '14px' : level === 3 ? '13px' : '12px';
            item.style.paddingLeft = `${(level - 2) * 12}px`;
            item.onmouseenter = () => (item.style.color = '#667eea');
            item.onmouseleave = () => (item.style.color = '#444');
            list.appendChild(item);
        });
        toc.appendChild(list);
    } else {
        const empty = document.createElement('div');
        empty.textContent = '无可用目录';
        empty.style.color = '#999';
        toc.appendChild(empty);
    }

    // 组合 DOM：将 wrapper 插回 modal-body
    wrapper.appendChild(toc);
    wrapper.appendChild(contentWrapper);
    parent.appendChild(wrapper);
}

// 显示报告模态框
function showReport() {
    const reportModal = document.getElementById('reportModal');
    reportModal.style.display = 'block';
    // 应用预览增强
    enhanceReportPreview();
}

// 隐藏报告模态框
function hideReport() {
    const reportModal = document.getElementById('reportModal');
    reportModal.style.display = 'none';
}

// 显示配置模态框
function showConfig() {
    const configModal = document.getElementById('configModal');
    configModal.style.display = 'block';
}

// 隐藏配置模态框
function hideConfig() {
    const configModal = document.getElementById('configModal');
    configModal.style.display = 'none';
}

// 加载配置
async function loadConfig() {
    try {
        const response = await fetch('/api/config');
        if (response.ok) {
            const config = await response.json();
            document.getElementById('apiKey').value = config.deepseek_api_key || '';
            document.getElementById('maxTokens').value = config.max_tokens || 2000;
            document.getElementById('temperature').value = config.temperature || 0.3;
            document.getElementById('temperatureValue').textContent = config.temperature || 0.3;
        }
    } catch (error) {
        console.error('加载配置失败:', error);
    }
}

// 保存配置
async function saveConfig() {
    const config = {
        deepseek_api_key: document.getElementById('apiKey').value,
        max_tokens: parseInt(document.getElementById('maxTokens').value),
        temperature: parseFloat(document.getElementById('temperature').value)
    };
    
    try {
        const response = await fetch('/api/config', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(config)
        });
        
        if (response.ok) {
            hideConfig();
            showNotification('配置已保存', 'success');
        } else {
            showError('保存配置失败');
        }
    } catch (error) {
        showError('保存配置失败: ' + error.message);
    }
}

// 显示文件管理模态框
async function showFiles() {
    const filesModal = document.getElementById('filesModal');
    filesModal.style.display = 'block';
    // 更新对话筛选器选项
    await updateFilesConversationFilter();
    // 加载文件列表（保持当前筛选状态）
    await loadFiles(currentFilesConversationId);
}

// 隐藏文件管理模态框
function hideFiles() {
    const filesModal = document.getElementById('filesModal');
    filesModal.style.display = 'none';
}

// 当前选择的对话ID（用于文件筛选）
let currentFilesConversationId = '';
// 已选文件集合
let selectedFilesSet = new Set();

// 加载文件列表
async function loadFiles(conversationId = '') {
    try {
        let url = '/api/files';
        if (conversationId) {
            url += `?conversation_id=${encodeURIComponent(conversationId)}`;
        }
        
        const response = await fetch(url);
        if (response.ok) {
            const files = await response.json();
            // 重置已选集合与全选
            selectedFilesSet = new Set();
            const selectAll = document.getElementById('filesSelectAll');
            if (selectAll) selectAll.checked = false;
            updateFilesList(files);
        }
    } catch (error) {
        console.error('加载文件列表失败:', error);
    }
}

// 按对话筛选文件
async function filterFilesByConversation() {
    const filterSelect = document.getElementById('filesConversationFilter');
    const conversationId = filterSelect.value;
    currentFilesConversationId = conversationId;
    await loadFiles(conversationId);
}

// 更新文件管理中的对话筛选器
async function updateFilesConversationFilter() {
    const filterSelect = document.getElementById('filesConversationFilter');
    if (!filterSelect) return;
    
    try {
        // 获取对话列表
        const response = await fetch('/api/conversations');
        if (response.ok) {
            const conversations = await response.json();
            
            // 保存当前选择
            const currentValue = filterSelect.value;
            
            // 清空并重新填充选项
            filterSelect.innerHTML = '<option value="">全部文件</option>';
            
            // 添加对话选项（显示固定编号）
            conversations.forEach((conv, index) => {
                const conversationNumber = (conv && conv.number) ? conv.number : (conversations.length - index);
                const option = document.createElement('option');
                option.value = conv.id;
                option.textContent = `#${conversationNumber} ${conv.title || '未命名对话'}`;
                if (conv.id === currentValue) {
                    option.selected = true;
                }
                filterSelect.appendChild(option);
            });
        }
    } catch (error) {
        console.error('加载对话列表失败:', error);
    }
}

// 删除文件
async function deleteFile(filename) {
    if (!confirm(`确定要删除文件 "${filename}" 吗？删除后无法恢复。`)) {
        return;
    }
    
    try {
        const response = await fetch('/api/files', {
            method: 'DELETE',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                filename: filename
            })
        });
        
        if (response.ok) {
            showNotification('文件已删除', 'success');
            // 重新加载文件列表（保持当前筛选状态）
            loadFiles(currentFilesConversationId);
        } else {
            const error = await response.json();
            showNotification(error.error || '删除文件失败', 'error');
        }
    } catch (error) {
        console.error('删除文件失败:', error);
        showNotification('删除文件失败: ' + error.message, 'error');
    }
}

// 更新文件列表
function updateFilesList(files) {
    const filesList = document.getElementById('filesList');
    
    if (files.length === 0) {
        filesList.innerHTML = '<p style="text-align: center; color: #666; padding: 20px;">暂无文件</p>';
        return;
    }
    
    filesList.innerHTML = files.map(file => `
        <div class="file-item">
            <div class="file-info">
                <div class="file-name">
                    <input type="checkbox" class="file-select" onchange="toggleFileSelect('${file.name}', this.checked)" style="margin-right:10px;">
                    <i class="fas fa-${file.type === 'pdf' ? 'file-pdf' : 'file-alt'}"></i>
                    <span>${file.name}</span>
                </div>
                <div class="file-meta">
                    ${formatFileSize(file.size)} • ${new Date(file.modified).toLocaleString()}
                </div>
            </div>
            <div class="file-actions">
                <button class="btn btn-outline" onclick="downloadFile('${file.name}')">
                    <i class="fas fa-download"></i> 下载
                </button>
                <button class="btn btn-outline btn-danger" onclick="deleteFile('${file.name}')" title="删除文件">
                    <i class="fas fa-trash"></i>
                </button>
            </div>
        </div>
    `).join('');
}

// 下载文件
function downloadFile(filename) {
    window.open(`/api/download/${filename}`, '_blank');
}

// 选择/取消选择单个文件
function toggleFileSelect(filename, checked) {
    if (checked) {
        selectedFilesSet.add(filename);
    } else {
        selectedFilesSet.delete(filename);
        const selectAll = document.getElementById('filesSelectAll');
        if (selectAll) selectAll.checked = false;
    }
}

// 全选/取消全选
function toggleSelectAllFiles(checked) {
    const checkboxes = document.querySelectorAll('#filesList .file-select');
    selectedFilesSet = new Set();
    checkboxes.forEach(cb => {
        cb.checked = checked;
        const name = cb.parentElement && cb.parentElement.querySelector('span') ? cb.parentElement.querySelector('span').textContent : '';
        if (checked && name) selectedFilesSet.add(name);
    });
}

// 批量下载
async function batchDownloadSelected() {
    if (selectedFilesSet.size === 0) {
        showNotification('请先选择要下载的文件', 'info');
        return;
    }
    try {
        const response = await fetch('/api/files/batch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'download', filenames: Array.from(selectedFilesSet) })
        });
        if (!response.ok) {
            const err = await response.json().catch(() => ({}));
            showNotification(err.error || '批量下载失败', 'error');
            return;
        }
        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `files_${Date.now()}.zip`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.URL.revokeObjectURL(url);
        showNotification('开始下载打包文件', 'success');
    } catch (e) {
        console.error('批量下载失败:', e);
        showNotification('批量下载失败: ' + e.message, 'error');
    }
}

// 批量删除
async function batchDeleteSelected() {
    if (selectedFilesSet.size === 0) {
        showNotification('请先选择要删除的文件', 'info');
        return;
    }
    if (!confirm(`确定要删除选中的 ${selectedFilesSet.size} 个文件吗？删除后无法恢复。`)) return;
    try {
        const response = await fetch('/api/files/batch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'delete', filenames: Array.from(selectedFilesSet) })
        });
        const data = await response.json();
        if (response.ok) {
            showNotification(`已删除 ${data.deleted || 0} 个文件`, 'success');
            // 重新加载并清空选择
            selectedFilesSet = new Set();
            const selectAll = document.getElementById('filesSelectAll');
            if (selectAll) selectAll.checked = false;
            loadFiles(currentFilesConversationId);
        } else {
            showNotification(data.error || '批量删除失败', 'error');
        }
    } catch (e) {
        console.error('批量删除失败:', e);
        showNotification('批量删除失败: ' + e.message, 'error');
    }
}

// 格式化文件大小
function formatFileSize(bytes) {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
}

// 存储全部历史记录（用于筛选）
let allHistoryRecords = [];
let currentConversationId = null;

// ========== 对话管理功能 ==========

// 加载对话列表
async function loadConversations() {
    try {
        const response = await fetch('/api/conversations');
        if (response.ok) {
            const conversations = await response.json();
            updateConversationsList(conversations);
            
            // 更新当前对话ID
            const statusResponse = await fetch('/api/user/status');
            if (statusResponse.ok) {
                const status = await statusResponse.json();
                currentConversationId = status.current_conversation_id;
            }
        }
    } catch (error) {
        console.error('加载对话列表失败:', error);
    }
}

// 更新对话列表显示
function updateConversationsList(conversations) {
    const conversationsList = document.getElementById('conversationsList');
    
    if (!conversations || conversations.length === 0) {
        conversationsList.innerHTML = `
            <div class="conversation-empty">
                <i class="fas fa-comments"></i>
                <p>暂无对话</p>
            </div>
        `;
        return;
    }
    
    conversationsList.innerHTML = conversations.map((conv, index) => {
        const isCurrent = conv.is_current || conv.id === currentConversationId;
        const conversationNumber = (conv && conv.number) ? conv.number : (conversations.length - index);
        return `
            <div class="conversation-item ${isCurrent ? 'active' : ''}" onclick="switchConversation('${conv.id}')">
                <div class="conversation-item-header">
                    <div class="conversation-title">
                        <span class="conversation-number">#${conversationNumber}</span> ${conv.title || '未命名对话'}
                    </div>
                    ${isCurrent ? '<span class="conversation-badge">当前</span>' : ''}
                </div>
                <div class="conversation-item-info">
                    <span class="conversation-search-count"><i class="fas fa-search"></i> ${conv.search_count || 0} 次搜索</span>
                    <span class="conversation-time">${formatTime(conv.updated_at)}</span>
                </div>
                <button class="conversation-delete" onclick="event.stopPropagation(); deleteConversation('${conv.id}')" title="删除对话"><i class="fas fa-trash"></i></button>
            </div>
        `;
    }).join('');
}

// 切换对话
async function switchConversation(conversationId) {
    try {
        const response = await fetch('/api/conversations', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                action: 'switch',
                conversation_id: conversationId
            })
        });
        
        if (response.ok) {
            const data = await response.json();
            currentConversationId = conversationId;
            showNotification('已切换对话', 'success');
            
            // 重新加载对话列表和搜索历史（这些是核心功能，必须成功）
            loadConversations();
            loadHistory();
            
            // 切换对话后重新加载推荐和趋势分析（这些是辅助功能，失败不应影响主流程）
            try {
                loadRecommendations();
            } catch (e) {
                console.warn('加载推荐失败:', e);
            }
            try {
                loadTrends();
            } catch (e) {
                console.warn('加载趋势分析失败:', e);
            }
        } else {
            // 尝试解析错误信息
            let errorMessage = '切换对话失败';
            try {
                const errorData = await response.json();
                errorMessage = errorData.error || errorMessage;
                
                // 如果是 session 失效，提示重新登录
                if (errorData.session_expired || response.status === 401) {
                    errorMessage = '登录已过期，请重新登录';
                    showNotification(errorMessage, 'error');
                    // 延迟显示登录框，让用户看到错误提示
                    setTimeout(() => {
                        showLogin();
                    }, 1000);
                    return;
                }
            } catch (e) {
                errorMessage = `网络错误: HTTP ${response.status}`;
            }
            showNotification(errorMessage, 'error');
        }
    } catch (error) {
        console.error('切换对话请求失败:', error);
        showNotification('切换对话失败: ' + (error.message || '无法连接到服务器'), 'error');
    }
}

// 创建新对话
async function createNewConversation() {
    const title = prompt('请输入对话标题（留空使用默认标题）:');
    
    // 如果用户点击取消，title为null，则不创建对话
    if (title === null) {
        return; // 用户取消了，直接返回，不创建对话
    }
    
    try {
        const response = await fetch('/api/conversations', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                action: 'create',
                title: title || null
            })
        });
        
        if (response.ok) {
            const data = await response.json();
            currentConversationId = data.conversation_id;
            showNotification('对话已创建', 'success');
            
            // 重新加载对话列表和搜索历史
            loadConversations();
            loadHistory();
            // 新对话创建后加载推荐和趋势分析（这些是辅助功能，失败不应影响主流程）
            try {
                loadRecommendations();
            } catch (e) {
                console.warn('加载推荐失败:', e);
            }
            try {
                loadTrends();
            } catch (e) {
                console.warn('加载趋势分析失败:', e);
            }
        } else {
            const error = await response.json();
            showNotification(error.error || '创建对话失败', 'error');
        }
    } catch (error) {
        console.error('创建对话失败:', error);
        showNotification('创建对话失败: ' + error.message, 'error');
    }
}

// 删除对话
async function deleteConversation(conversationId) {
    if (!confirm('确定要删除这个对话吗？删除后无法恢复，对话中的文件将被删除，但搜索历史会保留。')) {
        return;
    }
    
    try {
        const response = await fetch('/api/conversations', {
            method: 'DELETE',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                conversation_id: conversationId
            })
        });
        
        if (response.ok) {
            const data = await response.json();
            const deletedCount = data.deleted_files_count || 0;
            const message = deletedCount > 0 
                ? `对话已删除，已删除 ${deletedCount} 个文件` 
                : '对话已删除';
            showNotification(message, 'success');
            
            // 重新加载对话列表、搜索历史和文件列表
            loadConversations();
            loadHistory();
            // 如果文件管理窗口已打开，刷新文件列表
            const filesModal = document.getElementById('filesModal');
            if (filesModal && filesModal.style.display === 'block') {
                loadFiles(currentFilesConversationId);
            }
        } else {
            const error = await response.json();
            showNotification(error.error || '删除对话失败', 'error');
        }
    } catch (error) {
        console.error('删除对话失败:', error);
        showNotification('删除对话失败: ' + error.message, 'error');
    }
}

// 格式化时间
function formatTime(timeStr) {
    if (!timeStr) return '';
    const date = new Date(timeStr);
    const now = new Date();
    const diff = now - date;
    const days = Math.floor(diff / (1000 * 60 * 60 * 24));
    
    if (days === 0) {
        const hours = Math.floor(diff / (1000 * 60 * 60));
        if (hours === 0) {
            const minutes = Math.floor(diff / (1000 * 60));
            return minutes <= 0 ? '刚刚' : `${minutes}分钟前`;
        }
        return `${hours}小时前`;
    } else if (days === 1) {
        return '昨天';
    } else if (days < 7) {
        return `${days}天前`;
    } else {
        return date.toLocaleDateString('zh-CN');
    }
}

// ========== 搜索历史管理功能 ==========

// 加载搜索历史
async function loadHistory() {
    try {
        const response = await fetch('/api/history');
        if (response.ok) {
            const history = await response.json();
            // 确保 history 是数组，即使后端返回空列表或 null
            allHistoryRecords = Array.isArray(history) ? history : [];
            filterHistory();
        } else {
            // 如果请求失败，清空历史记录并显示"暂无"
            allHistoryRecords = [];
            updateHistoryList([]);
        }
    } catch (error) {
        console.error('加载搜索历史失败:', error);
        // 发生错误时，清空历史记录并显示"暂无"
        allHistoryRecords = [];
        updateHistoryList([]);
    }
}

// 过滤历史记录
function filterHistory() {
    const filterValue = document.getElementById('historyFilter').value;
    
    let filteredHistory = allHistoryRecords;
    
    // 根据筛选条件过滤
    if (filterValue !== 'all') {
        filteredHistory = allHistoryRecords.filter(item => item.search_type === filterValue);
    }
    
    updateHistoryList(filteredHistory);
}

// 更新历史列表显示
function updateHistoryList(history) {
    const historyList = document.getElementById('historyList');
    
    // 如果没有记录，显示空状态（确保 history 是数组）
    if (!history || !Array.isArray(history) || history.length === 0) {
        const filterValue = document.getElementById('historyFilter')?.value || 'all';
        const filterText = filterValue === 'all' ? '暂无搜索历史' : 
                          filterValue === 'papers' ? '暂无论文搜索历史' : 
                          '暂无数据集搜索历史';
        
        historyList.innerHTML = `
            <div class="history-empty">
                <i class="fas fa-history"></i>
                <p>${filterText}</p>
            </div>
        `;
        return;
    }
    
    const typeNames = {
        'papers': '论文',
        'datasets': '数据集'
    };
    
    // 使用DocumentFragment提高性能
    historyList.innerHTML = '';
    
    history.forEach(item => {
        const typeName = typeNames[item.search_type] || '论文';
        const typeClass = item.search_type || 'papers';
        const resultCount = item.result_count || 0;
        const hasResults = resultCount > 0 || item.results;
        
        const itemDiv = document.createElement('div');
        itemDiv.className = 'history-item';
        
        const headerDiv = document.createElement('div');
        headerDiv.className = 'history-item-header';
        
        const titleDiv = document.createElement('div');
        titleDiv.className = 'history-item-title';
        titleDiv.textContent = typeName;
        
        const deleteBtn = document.createElement('button');
        deleteBtn.className = 'history-item-delete';
        deleteBtn.title = '删除';
        deleteBtn.innerHTML = '<i class="fas fa-times"></i>';
        deleteBtn.onclick = (e) => {
            e.stopPropagation();
            deleteHistory(item.id);
        };
        
        headerDiv.appendChild(titleDiv);
        headerDiv.appendChild(deleteBtn);
        
        const metaDiv = document.createElement('div');
        metaDiv.className = 'history-item-meta';
        // 显示对话内编号（如果存在），否则显示全局ID
        const displayId = item.conversation_local_id ? `#${item.conversation_local_id}` : `#${item.id || ''}`;
        metaDiv.innerHTML = `
            <span class="history-item-type ${typeClass}">${typeName}</span>
            <span class="history-item-id" style="color: #999; font-size: 11px; margin-right: 8px;">${displayId}</span>
            <span class="history-item-time">${item.time_str || ''}</span>
            ${hasResults ? `<span class="history-item-count" style="color: #667eea; font-weight: 500;">${resultCount}个结果</span>` : ''}
        `;
        
        const keywordsDiv = document.createElement('div');
        keywordsDiv.className = 'history-item-keywords';
        keywordsDiv.textContent = item.keywords || '';
        
        // 操作按钮区域
        const actionsDiv = document.createElement('div');
        actionsDiv.className = 'history-item-actions';
        actionsDiv.style.cssText = 'display: flex; gap: 8px; margin-top: 10px;';
        
        const searchBtn = document.createElement('button');
        searchBtn.className = 'btn btn-outline btn-small';
        searchBtn.style.cssText = 'flex: 1; padding: 6px 12px; font-size: 12px;';
        searchBtn.innerHTML = '<i class="fas fa-redo"></i> 重新搜索';
        searchBtn.onclick = (e) => {
            e.stopPropagation();
            useHistory(item.id, e);
        };
        
        const viewBtn = document.createElement('button');
        viewBtn.className = 'btn btn-primary btn-small';
        viewBtn.style.cssText = 'flex: 1; padding: 6px 12px; font-size: 12px;';
        viewBtn.innerHTML = '<i class="fas fa-eye"></i> 查看结果';
        viewBtn.disabled = !hasResults;
        if (!hasResults) {
            viewBtn.style.opacity = '0.5';
            viewBtn.style.cursor = 'not-allowed';
        }
        viewBtn.onclick = (e) => {
            e.stopPropagation();
            if (hasResults) {
                viewHistoryResults(item.id);
            }
        };
        
        actionsDiv.appendChild(searchBtn);
        actionsDiv.appendChild(viewBtn);
        
        itemDiv.appendChild(headerDiv);
        itemDiv.appendChild(metaDiv);
        itemDiv.appendChild(keywordsDiv);
        itemDiv.appendChild(actionsDiv);
        
        historyList.appendChild(itemDiv);
    });
}

// 使用历史记录进行搜索
async function useHistory(historyId, event) {
    if (event) {
        event.stopPropagation();
    }
    
    try {
        const response = await fetch('/api/history', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ id: historyId })
        });
        
        if (response.ok) {
            const history = await response.json();
            
            // 填充搜索表单
            document.getElementById('keywords').value = history.keywords || '';
            document.getElementById('searchType').value = history.search_type || 'papers';
            document.getElementById('maxPapers').value = history.max_papers || 3;
            
            // 更新界面
            onSearchTypeChange();
            
            // 高亮选中的历史项
            document.querySelectorAll('.history-item').forEach(item => {
                item.classList.remove('active');
            });
            if (event && event.target) {
                // 找到最近的history-item父元素
                let target = event.target;
                while (target && !target.classList.contains('history-item')) {
                    target = target.parentElement;
                }
                if (target) {
                    target.classList.add('active');
                }
            }
        }
    } catch (error) {
        console.error('使用历史记录失败:', error);
    }
}

// 删除历史记录
async function deleteHistory(historyId) {
    if (!confirm('确定要删除这条搜索历史吗？')) {
        return;
    }
    
    try {
        const response = await fetch('/api/history', {
            method: 'DELETE',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ id: historyId })
        });
        
        if (response.ok) {
            const data = await response.json();
            const deletedCount = data.deleted_files_count || 0;
            let message = '已删除历史记录';
            if (deletedCount > 0) {
                message += `，已删除 ${deletedCount} 个文件`;
            }
            // 从本地数组中移除
            allHistoryRecords = allHistoryRecords.filter(item => item.id !== historyId);
            // 重新应用筛选
            filterHistory();
            showNotification(message, 'success');
        }
    } catch (error) {
        console.error('删除历史记录失败:', error);
        showError('删除失败: ' + error.message);
    }
}

// 清空所有历史
async function clearHistory() {
    if (!confirm('确定要清空所有搜索历史吗？')) {
        return;
    }
    
    try {
        const response = await fetch('/api/history', {
            method: 'DELETE',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ id: null })
        });
        
        if (response.ok) {
            const data = await response.json();
            const deletedCount = data.deleted_files_count || 0;
            let message = data.message || '已清空所有历史记录';
            if (deletedCount > 0 && !message.includes('已删除')) {
                message += `，已删除 ${deletedCount} 个文件`;
            }
            // 清空本地数组
            allHistoryRecords = [];
            // 重新应用筛选
            filterHistory();
            showNotification(message, 'success');
        }
    } catch (error) {
        console.error('清空历史失败:', error);
        showError('清空失败: ' + error.message);
    }
}

// ========== 用户登录相关功能 ==========

// 检查登录状态
async function checkLoginStatus() {
    try {
        const response = await fetch('/api/user/status');
        if (response.ok) {
            const data = await response.json();
            if (data.logged_in) {
                updateUserInterface(data.username);
            }
        }
    } catch (error) {
        console.error('检查登录状态失败:', error);
    }
}

// 更新用户界面
function updateUserInterface(username) {
    const loginBtn = document.getElementById('loginBtn');
    const userInfo = document.getElementById('userInfo');
    const userName = document.getElementById('userName');
    
    if (username) {
        loginBtn.style.display = 'none';
        userInfo.style.display = 'flex';
        userName.textContent = username;
        loadConversations();  // 加载该用户的对话列表
        loadHistory();  // 加载该用户的搜索历史
        // 推荐与趋势功能暂时下线：不再自动加载
    } else {
        // 未登录时隐藏推荐和趋势分析模块
        const recommendationPanel = document.getElementById('recommendationPanel');
        const trendAnalysisPanel = document.getElementById('trendAnalysisPanel');
        if (recommendationPanel) recommendationPanel.style.display = 'none';
        if (trendAnalysisPanel) trendAnalysisPanel.style.display = 'none';
        loginBtn.style.display = 'inline-block';
        userInfo.style.display = 'none';
        const conversationsList = document.getElementById('conversationsList');
        const historyList = document.getElementById('historyList');
        if (conversationsList) {
            conversationsList.innerHTML = `
                <div class="conversation-empty">
                    <i class="fas fa-comments"></i>
                    <p>请登录后查看对话历史</p>
                </div>
            `;
        }
        if (historyList) {
            historyList.innerHTML = `
                <div class="history-empty">
                    <i class="fas fa-history"></i>
                    <p>请登录后查看搜索历史</p>
                </div>
            `;
        }
    }
}

// 显示登录模态框
function showLogin() {
    const loginModal = document.getElementById('loginModal');
    loginModal.style.display = 'block';
    document.getElementById('loginError').style.display = 'none';
    
    // 检查是否有保存的登录信息
    try {
        const savedUsername = localStorage.getItem('saved_username');
        const savedPassword = localStorage.getItem('saved_password');
        const rememberMe = localStorage.getItem('remember_me');
        
        if (savedUsername && rememberMe === 'true') {
            document.getElementById('loginUsername').value = savedUsername;
            if (savedPassword) {
                document.getElementById('loginPassword').value = savedPassword;
            }
            document.getElementById('rememberMe').checked = true;
        } else {
            // 清除输入框
            document.getElementById('loginUsername').value = '';
            document.getElementById('loginPassword').value = '';
            document.getElementById('rememberMe').checked = false;
        }
    } catch (e) {
        console.error('读取保存的登录信息失败:', e);
    }
    
    document.getElementById('loginUsername').focus();
}

// 隐藏登录模态框
function hideLogin() {
    const loginModal = document.getElementById('loginModal');
    loginModal.style.display = 'none';
    document.getElementById('loginUsername').value = '';
    document.getElementById('loginPassword').value = '';
    document.getElementById('loginError').style.display = 'none';
}

// 执行登录
async function doLogin() {
    const username = document.getElementById('loginUsername').value.trim();
    const password = document.getElementById('loginPassword').value;
    const rememberMe = document.getElementById('rememberMe').checked;
    const errorDiv = document.getElementById('loginError');
    
    if (!username || !password) {
        errorDiv.textContent = '请输入用户名和密码';
        errorDiv.style.display = 'block';
        return;
    }
    
    try {
        const response = await fetch('/api/user/login', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                username: username,
                password: password,
                remember_me: rememberMe
            })
        });
        
        const data = await response.json();
        
        if (response.ok) {
            updateUserInterface(data.username);
            hideLogin();
            showNotification('登录成功', 'success');
            
            // 如果选择了"记住我"，保存用户名和密码到localStorage
            if (rememberMe) {
                try {
                    localStorage.setItem('saved_username', username);
                    // 注意：实际应用中密码应该加密存储，这里简化处理
                    localStorage.setItem('saved_password', password);
                    localStorage.setItem('remember_me', 'true');
                } catch (e) {
                    console.error('保存登录信息失败:', e);
                }
            } else {
                // 清除保存的登录信息
                localStorage.removeItem('saved_username');
                localStorage.removeItem('saved_password');
                localStorage.removeItem('remember_me');
            }
            
            // 刷新搜索历史（显示当前用户的历史）
            loadHistory();
        } else {
            // 尝试解析错误信息
            let errorMessage = '登录失败';
            try {
                errorMessage = data.error || errorMessage;
            } catch (e) {
                errorMessage = `网络错误: HTTP ${response.status}`;
            }
            errorDiv.textContent = errorMessage;
            errorDiv.style.display = 'block';
        }
    } catch (error) {
        console.error('登录请求失败:', error);
        errorDiv.textContent = '网络错误: ' + (error.message || '无法连接到服务器');
        errorDiv.style.display = 'block';
    }
}

// 显示注册模态框
function showRegister() {
    hideLogin();
    const registerModal = document.getElementById('registerModal');
    registerModal.style.display = 'block';
    document.getElementById('registerError').style.display = 'none';
    document.getElementById('registerUsername').focus();
}

// 隐藏注册模态框
function hideRegister() {
    const registerModal = document.getElementById('registerModal');
    registerModal.style.display = 'none';
    document.getElementById('registerUsername').value = '';
    document.getElementById('registerPassword').value = '';
    document.getElementById('registerPasswordConfirm').value = '';
    document.getElementById('registerEmail').value = '';
    document.getElementById('registerError').style.display = 'none';
}

// 执行注册
async function doRegister() {
    const username = document.getElementById('registerUsername').value.trim();
    const password = document.getElementById('registerPassword').value;
    const passwordConfirm = document.getElementById('registerPasswordConfirm').value;
    const email = document.getElementById('registerEmail').value.trim();
    const errorDiv = document.getElementById('registerError');
    
    // 验证输入
    if (!username || username.length < 3 || username.length > 20) {
        errorDiv.textContent = '用户名长度必须在3-20个字符之间';
        errorDiv.style.display = 'block';
        return;
    }
    
    if (!password || password.length < 6) {
        errorDiv.textContent = '密码长度至少为6个字符';
        errorDiv.style.display = 'block';
        return;
    }
    
    if (password !== passwordConfirm) {
        errorDiv.textContent = '两次输入的密码不一致';
        errorDiv.style.display = 'block';
        return;
    }
    
    try {
        const response = await fetch('/api/user/register', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                username: username,
                password: password,
                email: email || ''
            })
        });
        
        const data = await response.json();
        
        if (response.ok) {
            hideRegister();
            showLogin();
            showNotification('注册成功，请登录', 'success');
            document.getElementById('loginUsername').value = username;
        } else {
            errorDiv.textContent = data.error || '注册失败';
            errorDiv.style.display = 'block';
        }
    } catch (error) {
        errorDiv.textContent = '网络错误: ' + error.message;
        errorDiv.style.display = 'block';
    }
}

// 查看历史搜索结果
async function viewHistoryResults(historyId) {
    try {
        const response = await fetch('/api/history', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ 
                id: historyId,
                action: 'view_results'
            })
        });
        
        if (response.ok) {
            const data = await response.json();
            const results = data.results || [];
            const reportPath = data.report_path || '';
            const history = data.history || {};
            
            if (results.length === 0) {
                showNotification('该搜索没有保存结果', 'info');
                return;
            }
            
            // 显示搜索结果
            showResults();
            updatePapersList(results, history.search_type || 'papers');
            
            // 更新报告路径（存储到全局变量中，用于下载和预览）
            // 如果历史记录中有报告路径，优先使用；否则尝试从任务状态获取
            window.currentReportPath = reportPath || '';
            
            // 如果报告路径为空，尝试从历史记录中获取
            if (!window.currentReportPath && history.report_path) {
                window.currentReportPath = history.report_path;
            }
            
            // 滚动到结果区域
            const resultsPanel = document.getElementById('resultsPanel');
            resultsPanel.scrollIntoView({ behavior: 'smooth' });
            
            const displayId = history.conversation_local_id ? `#${history.conversation_local_id}` : (history.id ? `#${history.id}` : '');
            showNotification(`已加载 ${results.length} 个搜索结果${displayId ? ` (搜索记录 ${displayId})` : ''}`, 'success');
        } else {
            const error = await response.json();
            showError(error.error || '加载搜索结果失败');
        }
    } catch (error) {
        console.error('查看历史结果失败:', error);
        showError('加载失败: ' + error.message);
    }
}

// 退出登录
async function logout() {
    if (!confirm('确定要退出登录吗？')) {
        return;
    }
    
    try {
        const response = await fetch('/api/user/logout', {
            method: 'POST'
        });
        
        if (response.ok) {
            updateUserInterface(null);
            showNotification('已退出登录', 'success');
            // 清空搜索历史显示（因为历史已与用户绑定）
            allHistoryRecords = [];
            filterHistory();
            
            // 根据"记住我"设置决定是否清除保存的登录信息
            // 如果"记住我"为true，则保留；否则清除
            const rememberMe = localStorage.getItem('remember_me');
            if (rememberMe !== 'true') {
                // 清除保存的登录信息
                localStorage.removeItem('saved_username');
                localStorage.removeItem('saved_password');
                localStorage.removeItem('remember_me');
            }
        }
    } catch (error) {
        console.error('退出登录失败:', error);
    }
}

// ========== 个性化推荐和趋势分析功能 ==========

// 加载个性化推荐（暂时下线）
async function loadRecommendations() {
    const panel = document.getElementById('recommendationPanel');
    if (panel) panel.style.display = 'none';
    return; // no-op
}

// 显示个性化推荐
function displayRecommendations(data) {
    const content = document.getElementById('recommendationContent');
    if (!content) return;
    
    const recommendations = data.recommendations || {};
    const historySummary = data.history_summary || {};
    
    let html = '';
    
    if (historySummary.total_searches === 0) {
        html = '<div style="text-align: center; padding: 40px; color: #999;"><i class="fas fa-info-circle"></i> 暂无搜索历史，无法生成推荐。请先进行一些搜索。</div>';
    } else {
        // 研究方向
        if (recommendations.research_directions && recommendations.research_directions.length > 0) {
            html += '<div class="recommendation-item">';
            html += '<h4><i class="fas fa-compass"></i> 推荐研究方向</h4>';
            recommendations.research_directions.forEach(dir => {
                html += `<p><i class="fas fa-arrow-right" style="color: #667eea; margin-right: 8px;"></i>${dir}</p>`;
            });
            html += '</div>';
        }
        
        // 新兴技术
        if (recommendations.emerging_technologies && recommendations.emerging_technologies.length > 0) {
            html += '<div class="recommendation-item">';
            html += '<h4><i class="fas fa-rocket"></i> 值得关注的新兴技术</h4>';
            recommendations.emerging_technologies.forEach(tech => {
                html += `<p><i class="fas fa-lightbulb" style="color: #ffa94d; margin-right: 8px;"></i>${tech}</p>`;
            });
            html += '</div>';
        }
        
        // 推荐关键词
        if (recommendations.recommended_keywords && recommendations.recommended_keywords.length > 0) {
            html += '<div class="recommendation-item">';
            html += '<h4><i class="fas fa-tags"></i> 推荐搜索关键词</h4>';
            html += '<div class="keyword-tags">';
            recommendations.recommended_keywords.forEach(keyword => {
                html += `<span class="keyword-tag" onclick="searchKeyword('${keyword.replace(/'/g, "\\'")}')">${keyword}</span>`;
            });
            html += '</div>';
            html += '</div>';
        }
        
        // 推荐理由
        if (recommendations.reasoning) {
            html += '<div class="reasoning-box">';
            html += '<strong><i class="fas fa-comment-dots"></i> 推荐理由</strong>';
            html += `<p>${recommendations.reasoning}</p>`;
            html += '</div>';
        }
    }
    
    content.innerHTML = html;
}

// 刷新推荐
function refreshRecommendations() {
    loadRecommendations();
}

// 加载研究趋势分析（暂时下线）
async function loadTrends() {
    const panel = document.getElementById('trendAnalysisPanel');
    if (panel) panel.style.display = 'none';
    return; // no-op
}

// 显示研究趋势分析
function displayTrends(data) {
    const content = document.getElementById('trendAnalysisContent');
    if (!content) return;
    
    const trendAnalysis = data.trend_analysis || {};
    const analysisBasis = data.analysis_basis || {};
    
    let html = '';
    
    if (analysisBasis.searches_count === 0) {
        html = '<div style="text-align: center; padding: 40px; color: #999;"><i class="fas fa-info-circle"></i> 暂无搜索历史，无法分析趋势。请先进行一些搜索。</div>';
    } else {
        // 当前研究趋势
        if (trendAnalysis.current_trends && trendAnalysis.current_trends.length > 0) {
            html += '<div class="trend-item">';
            html += '<h4><i class="fas fa-chart-line"></i> 当前研究趋势</h4>';
            trendAnalysis.current_trends.forEach(trend => {
                const impactClass = (trend.impact || '中').toLowerCase();
                html += `<p><strong>${trend.trend}</strong> <span class="trend-badge ${impactClass}">${trend.impact || '中'}</span></p>`;
                html += `<p style="font-size: 13px; color: #666; margin-top: 5px;">${trend.description || ''}</p>`;
            });
            html += '</div>';
        }
        
        // 未来研究热点
        if (trendAnalysis.future_hotspots && trendAnalysis.future_hotspots.length > 0) {
            html += '<div class="trend-item">';
            html += '<h4><i class="fas fa-fire"></i> 未来研究热点预测</h4>';
            trendAnalysis.future_hotspots.forEach(hotspot => {
                html += `<p><strong>${hotspot.hotspot}</strong> <span style="color: #667eea; font-size: 12px; margin-left: 10px;">${hotspot.timeline || ''}</span></p>`;
                html += `<p style="font-size: 13px; color: #666; margin-top: 5px;">${hotspot.description || ''}</p>`;
            });
            html += '</div>';
        }
        
        // 研究机会
        if (trendAnalysis.research_opportunities && trendAnalysis.research_opportunities.length > 0) {
            html += '<div class="trend-item">';
            html += '<h4><i class="fas fa-bullseye"></i> 可能的研究机会</h4>';
            trendAnalysis.research_opportunities.forEach(opp => {
                const potentialClass = (opp.potential || '中').toLowerCase();
                html += `<p><strong>${opp.opportunity}</strong> <span class="trend-badge ${potentialClass}">${opp.potential || '中'}</span></p>`;
                html += `<p style="font-size: 13px; color: #666; margin-top: 5px;">${opp.description || ''}</p>`;
            });
            html += '</div>';
        }
        
        // 总体总结
        if (trendAnalysis.summary) {
            html += '<div class="summary-box">';
            html += '<h4><i class="fas fa-clipboard-list"></i> 趋势总结</h4>';
            html += `<p>${trendAnalysis.summary}</p>`;
            html += '</div>';
        }
    }
    
    content.innerHTML = html;
}

// 刷新趋势分析
function refreshTrends() {
    loadTrends();
}

// 使用推荐关键词搜索
function searchKeyword(keyword) {
    const keywordsInput = document.getElementById('keywords');
    if (keywordsInput) {
        keywordsInput.value = keyword;
        showNotification(`已填入关键词: ${keyword}`, 'success');
    }
}

// 点击模态框外部关闭
window.onclick = function(event) {
    const loginModal = document.getElementById('loginModal');
    const registerModal = document.getElementById('registerModal');
    if (event.target === loginModal) {
        hideLogin();
    }
    if (event.target === registerModal) {
        hideRegister();
    }
}

// 显示通知
function showNotification(message, type = 'info') {
    // 创建通知元素
    const notification = document.createElement('div');
    notification.className = `notification notification-${type}`;
    notification.innerHTML = `
        <i class="fas fa-${type === 'success' ? 'check-circle' : 'info-circle'}"></i>
        <span>${message}</span>
    `;
    
    // 添加样式
    notification.style.cssText = `
        position: fixed;
        top: 20px;
        right: 20px;
        background: ${type === 'success' ? '#4CAF50' : '#2196F3'};
        color: white;
        padding: 15px 20px;
        border-radius: 8px;
        box-shadow: 0 4px 12px rgba(0,0,0,0.15);
        z-index: 10000;
        display: flex;
        align-items: center;
        gap: 10px;
        animation: slideIn 0.3s ease;
    `;
    
    document.body.appendChild(notification);
    
    // 3秒后自动移除
    setTimeout(() => {
        notification.style.animation = 'slideOut 0.3s ease';
        setTimeout(() => {
            if (notification.parentNode) {
                notification.parentNode.removeChild(notification);
            }
        }, 300);
    }, 3000);
}

// 添加CSS动画
const style = document.createElement('style');
style.textContent = `
    @keyframes slideIn {
        from { transform: translateX(100%); opacity: 0; }
        to { transform: translateX(0); opacity: 1; }
    }
    @keyframes slideOut {
        from { transform: translateX(0); opacity: 1; }
        to { transform: translateX(100%); opacity: 0; }
    }
`;
document.head.appendChild(style);

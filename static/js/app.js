// LLM Academic Resource Search Agent Frontend JavaScript

let statusInterval;
let isRunning = false;
let currentFilters = null;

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
    
    // 预清洗：移除无用标题、孤立编号、行首编号/项目符号
    {
        const lines = text.split('\n');
        const cleaned = [];
        const titleRegex = /^(#{1,6}\s*)?(数据集(概述与主要用途|概述|描述|详细描述)|数据集描述与主要用途|数据集详细描述)\s*[:：]?\s*$/i;
        const soloIndexRegex = /^\d+\s*[\.、:：]?\s*$/;
        for (let line of lines) {
            let s = (line || '').trim();
            if (!s) continue;
            if (titleRegex.test(s)) continue;            // 去除冗余标题行
            if (soloIndexRegex.test(s)) continue;        // 去除独立的编号行
            // 去除行首项目符号/编号
            s = s.replace(/^[\-\*\•\·]\s+/, '');
            s = s.replace(/^\d+\s*[\.、:：]\s+/, '');
            cleaned.push(s);
        }
        text = cleaned.join('\n');
    }
    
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

// 数据集Markdown渲染：尽量贴近报告，保留列表，标题降级为加粗段落
function convertDatasetMarkdown(markdown) {
    if (!markdown) return '<p>Not provided.</p>';
    // 预清洗：去冗余标题、孤立编号
    const titleRegex = /^(#{1,6}\s*)?(数据集(概述与主要用途|概述|描述|详细描述)|数据集描述与主要用途|数据集详细描述)\s*[:：]?\s*$/i;
    const soloIndexRegex = /^\d+\s*[\.、:：]?\s*$/;
    const cleaned = (markdown || '').split('\n').filter(line => {
        const s = (line || '').trim();
        if (!s) return false;
        if (titleRegex.test(s)) return false;
        if (soloIndexRegex.test(s)) return false;
        return true;
    }).join('\n');
    // 将markdown标题降级为加粗段落
    const demoted = cleaned.replace(/^#{1,6}\s*(.+)$/gm, '**$1**');
    try {
        if (window.marked && window.DOMPurify) {
            const html = marked.parse(demoted);
            const adjusted = html.replace(/<h[1-6][^>]*>(.*?)<\/h[1-6]>/g, '<p><strong>$1</strong></p>');
            return DOMPurify.sanitize(adjusted);
        }
    } catch (e) {}
    // 回退：基本处理，保留列表
    let text = demoted.trim();
    text = text.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    const lines = text.split('\n');
    let html = '';
    let inList = false;
    for (let line of lines) {
        const s = (line || '').trim();
        if (!s) {
            if (inList) { html += '</ul>'; inList = false; }
            continue;
        }
        if (/^[-*]\s+/.test(s) || /^\d+\.\s+/.test(s)) {
            if (!inList) { html += '<ul>'; inList = true; }
            const li = s.replace(/^[-*]\s+/, '').replace(/^\d+\.\s+/, '');
            html += `<li>${li}</li>`;
        } else {
            if (inList) { html += '</ul>'; inList = false; }
            html += `<p>${s}</p>`;
        }
    }
    if (inList) html += '</ul>';
    return html || '<p>Not provided.</p>';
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
            keywordsLabel.textContent = 'Search Keywords';
            keywordsInput.placeholder = 'Enter search keywords, e.g., LLM reasoning optimization, transformer optimization, etc.';
            maxPapersLabel.textContent = 'Paper Quantity';
            updateMaxPapersOptions('', ['3', '5', '10']);
            break;
        case 'datasets':
            keywordsLabel.textContent = 'Dataset Keywords';
            keywordsInput.placeholder = 'Enter dataset name or keywords, e.g., ImageNet, COCO dataset, etc.';
            maxPapersLabel.textContent = 'Dataset Quantity';
            updateMaxPapersOptions('', ['3', '5', '10']);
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
    const timeRange = document.getElementById('timeRange') ? document.getElementById('timeRange').value : 'auto';
    const sortBy = document.getElementById('sortBy') ? document.getElementById('sortBy').value : 'smart';
    currentFilters = {
        time_range: (timeRange && timeRange !== 'auto') ? timeRange : null,
        detected_time_range: null,
        sort_by: sortBy || 'smart'
    };
    
    if (!keywords) {
        showError('Please enter search keywords');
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
                search_type: searchType,
                time_range: timeRange,
                sort_by: sortBy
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
            showError(error.error || 'Failed to start task');
        }
    } catch (error) {
        showError('Network error: ' + error.message);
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
        showError('Failed to stop task: ' + error.message);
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
        currentFilters = status.filters || null;
        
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
                console.log('Current search result report path:', status.report_path);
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
        currentStep.textContent = status.current_step || 'Processing...';
        currentMessage.textContent = status.message || 'Processing...';
        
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
    
    // Agent name mapping
    const agentNames = {
        'search': 'Search Agent',
        'download': 'Download Agent',
        'analysis': 'Analysis Agent',
        'report': 'Report Agent'
    };
    
    // Status name mapping
    const statusNames = {
        'idle': 'Idle',
        'running': 'Running',
        'completed': 'Completed',
        'error': 'Error'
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
                    ${hasResult ? '<div class="agent-status-info-item"><span>Has Result</span><span>✓</span></div>' : ''}
                    ${hasError ? '<div class="agent-status-info-item"><span>Has Error</span><span style="color: #ff6b6b;">✗</span></div>' : ''}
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
        'search': 'Search Agent',
        'download': 'Download Agent',
        'analysis': 'Analysis Agent',
        'report': 'Report Agent'
    };
    
    const statusNames = {
        'idle': 'Idle',
        'running': 'Running',
        'completed': 'Completed',
        'error': 'Error'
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
                        `<div class="agent-status-info-item"><span>Found Results</span><span>${resultSummary.papers_count}</span></div>` : ''}
                    ${resultSummary.downloaded_count !== undefined ? 
                        `<div class="agent-status-info-item"><span>Downloaded</span><span>${resultSummary.downloaded_count}</span></div>` : ''}
                    ${resultSummary.report_path ? 
                        `<div class="agent-status-info-item"><span>Report</span><span style="font-size:10px;">Generated</span></div>` : ''}
                    ${agent.error ? 
                        `<div class="agent-status-error">Error: ${agent.error}</div>` : ''}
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
async function updatePapersList(papers, searchType = null) {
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
        'papers': 'Paper',
        'datasets': 'Dataset'
    };
    const typeName = typeNames[currentSearchType] || 'Paper';

    // 统一的"报告要点展示"生成器：直接渲染后端提供的markdown字段
    const renderMarkdownSafe = (md) => {
        const text = (md || '').trim();
        if (!text) return '<p>Not provided.</p>';
        if (window.DOMPurify && window.marked) {
            try { return DOMPurify.sanitize(marked.parse(text)); } catch (e) {}
        }
        return convertMarkdownToSimpleHTML(text, 100000);
    };

    function buildCardSections(item, type) {
        const methodsHTML = renderMarkdownSafe(item.methods_markdown || '');
        const contribHTML = renderMarkdownSafe(item.contributions_markdown || '');

        // 元信息 chips
        const chips = [];
        const source = item.source || item.venue || '';
        const date = item.published_date || '';
        const size = item.size || '';
        const citations = Number(item.citations || 0);
        const clicks = Number(item.clicks || 0);
        const qualityRaw = item.quality_score;
        const qualityValue = qualityRaw === undefined || qualityRaw === null ? NaN : Number(qualityRaw);
        const chipStyle = 'display:inline-flex;align-items:center;gap:6px;padding:2px 8px;border:1px solid #e1e5e9;border-radius:12px;font-size:12px;color:#555;background:#fff;';
        if (source) chips.push(`<span class="chip" style="${chipStyle}"><i class="fas fa-book"></i> ${escapeHtml(source)}</span>`);
        if (date) chips.push(`<span class="chip" style="${chipStyle}"><i class="fas fa-calendar"></i> ${escapeHtml(date)}</span>`);
        if (type === 'datasets' && size) chips.push(`<span class="chip" style="${chipStyle}"><i class="fas fa-hdd"></i> ${escapeHtml(size)}</span>`);
        if (!Number.isNaN(citations) && citations > 0) {
            chips.push(`<span class="chip" style="${chipStyle}"><i class="fas fa-chart-line"></i> Citations ${citations}</span>`);
        }
        if (!Number.isNaN(clicks) && clicks > 0) {
            chips.push(`<span class="chip" style="${chipStyle}"><i class="fas fa-mouse-pointer"></i> Clicks ${clicks}</span>`);
        }
        if (!Number.isNaN(qualityValue) && qualityValue > 0) {
            chips.push(`<span class="chip" style="${chipStyle}"><i class="fas fa-star"></i> Quality ${qualityValue.toFixed(2)}</span>`);
        }
        const chipsHTML = chips.length ? `<div class="digest-chips" style="display:flex;flex-wrap:wrap;gap:6px;">${chips.join('')}</div>` : '';

        if (type === 'datasets') {
            const overviewSource = item.overview_markdown || item.description || item.summary || '';
            const qualitySource = item.methods_markdown || item.description || '';
            const overviewHTML = renderMarkdownSafe(overviewSource || 'Not provided.');
            const qualityHTML = renderMarkdownSafe(qualitySource || 'Not provided.');
            return `
                <div class="card-digest">
                    <div class="digest-section">
                        <h4 style="margin:8px 0;">Dataset Overview and Main Purpose</h4>
                        <div class="md-block dataset-overview">${overviewHTML}</div>
                    </div>
                    <div class="digest-section" style="margin-top:8px;">
                        <h4 style="margin:8px 0;">Data Quality and Characteristics</h4>
                        <div class="md-block">${qualityHTML}</div>
                    </div>
                    ${chipsHTML}
                </div>
            `;
        } else {
            // 论文：保持原有标题
            return `
                <div class="card-digest">
                    <div class="digest-section">
                        <h4 style="margin:8px 0;">Main Methods & Technologies</h4>
                        <div class="md-block">${methodsHTML}</div>
                    </div>
                    <div class="digest-section" style="margin-top:8px;">
                        <h4 style="margin:8px 0;">Innovations & Contributions</h4>
                        <div class="md-block">${contribHTML}</div>
                    </div>
                    ${chipsHTML}
                </div>
            `;
        }
    }

    if (!papers || papers.length === 0) {
        papersList.innerHTML = `<p style="text-align: center; color: #666; padding: 20px;">No ${typeName} data available</p>`;
        return;
    }

    // 更新结果面板标题
    // 更新结果面板标题
    const resultsHeader = document.querySelector('.results-header h3');
    if (resultsHeader) {
        resultsHeader.textContent = `Search Results (${papers.length} ${typeName})`;
    }
    // 在结果标题右侧增加"切换查看论文"的控件（下拉+按钮）
    try {
        const headerActions = document.querySelector('.results-header .results-actions');
        if (headerActions) {
            const filters = currentFilters || {};
            const timeRangeLabels = {
                '1d': 'Within 1 Day',
                '3d': 'Within 3 Days',
                '7d': 'Within 1 Week',
                '30d': 'Within 1 Month',
                '365d': 'Within 1 Year'
            };
            const sortLabels = {
                'smart': 'Smart Sort',
                'time': 'Latest First',
                'clicks': 'Most Clicks',
                'citations': 'Most Citations'
            };
            const timeKey = filters.time_range || filters.detected_time_range || '';
            const sortKey = (filters.sort_by || 'smart').toLowerCase();
            const timeLabel = timeKey ? (timeRangeLabels[timeKey] || timeKey) : 'No Limit';
            const sortLabel = sortLabels[sortKey] || sortLabels.smart;

            let filterBadge = document.getElementById('resultsFilterSummary');
            if (!filterBadge) {
                filterBadge = document.createElement('span');
                filterBadge.id = 'resultsFilterSummary';
                filterBadge.style.cssText = 'font-size:12px;color:#4c51bf;background:#eef2ff;border-radius:12px;padding:4px 10px;display:inline-flex;align-items:center;gap:6px;';
                headerActions.insertBefore(filterBadge, headerActions.firstChild || null);
            }
            filterBadge.innerHTML = `<i class="fas fa-filter"></i> Time: ${timeLabel} · Sort: ${sortLabel}`;

            const oldWrap = document.getElementById('resultSwitcherWrap');
            if (oldWrap) oldWrap.remove();
            const wrap = document.createElement('div');
            wrap.id = 'resultSwitcherWrap';
            wrap.style.display = 'flex';
            wrap.style.alignItems = 'center';
            wrap.style.gap = '8px';
            wrap.style.marginLeft = '8px';
            const select = document.createElement('select');
            select.id = 'resultSelector';
            select.style.cssText = 'max-width:320px;padding:6px 8px;border:2px solid #e1e5e9;border-radius:8px;font-size:12px;color:#333;';
            papers.forEach((p, idx) => {
                const opt = document.createElement('option');
                opt.value = String(idx);
                opt.textContent = `#${idx + 1} ${p.title || 'Untitled'}`;
                select.appendChild(opt);
            });
            const btnFocus = document.createElement('button');
            btnFocus.className = 'btn btn-outline btn-small';
            btnFocus.textContent = 'Locate';
            btnFocus.onclick = () => {
                const val = document.getElementById('resultSelector').value;
                focusResultCard(parseInt(val, 10) || 0);
            };
            const btnOnly = document.createElement('button');
            btnOnly.className = 'btn btn-outline btn-small';
            btnOnly.textContent = 'Show Only';
            btnOnly.onclick = () => {
                const val = document.getElementById('resultSelector').value;
                showOnlyResult(parseInt(val, 10) || 0);
            };
            const btnShowAll = document.createElement('button');
            btnShowAll.className = 'btn btn-outline btn-small';
            btnShowAll.textContent = 'Show All';
            btnShowAll.onclick = () => showAllResults();
            wrap.appendChild(select);
            wrap.appendChild(btnFocus);
            wrap.appendChild(btnOnly);
            wrap.appendChild(btnShowAll);
            headerActions.appendChild(wrap);
        }
    } catch (e) {
        console.warn('添加结果切换控件失败:', e);
    }

    papersList.innerHTML = papers.map((paper, index) => {
        // 论文的显示保持不变
        if (currentSearchType === 'papers') {
            // 作者
            const authorsHtml = paper.authors && paper.authors.length > 0
                ? `<div class="paper-authors">
                    <i class="fas fa-user"></i> ${paper.authors.join(', ')}${paper.authors.length > 3 ? ' et al.' : ''}
                   </div>`
                : '';
            // 统一的报告要点展示（完整显示"方法/技术"和"创新点/贡献"）
            const summaryBlock = buildCardSections(paper, 'papers');

            // PDF 下载按钮
            const pdfButton = paper.pdf_filename
                ? `<button class="btn btn-outline" onclick="downloadPDF('${paper.pdf_filename}')">
                    <i class="fas fa-download"></i> PDF
                   </button>`
                : '';
            // 统一顶部操作区域布局，和数据集卡片保持一致
            return `
        <div class="paper-card" id="result-card-${index}" data-result-index="${index}">
            <div class="paper-header">
                <div class="paper-title">${paper.title}</div>
                <div class="paper-actions">
                    ${pdfButton}
                    <button class="btn btn-outline" onclick="openPaper('${paper.url}')">
                        <i class="fas fa-external-link-alt"></i> View Details
                    </button>
                </div>
            </div>
            <div class="paper-meta">
                ${authorsHtml}
                <div class="paper-date">
                    <i class="fas fa-calendar"></i> ${paper.published_date || 'Unknown'}
                </div>
                <div class="paper-venue">
                    <i class="fas fa-book"></i> ${paper.venue || 'Unknown source'}
                </div>
            </div>
            ${summaryBlock}
            ${paper.key_contributions && paper.key_contributions.length > 0 ? `
                <div class="paper-contributions">
                    <h4>Key Contributions</h4>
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
                <i class="fas fa-download"></i> Download
               </button>`
                : '';
            const datasetDownloadNotice = paper.auto_download_skipped
                ? `<div class="dataset-warning" style="color:#d97706;font-size:13px;margin-top:6px;display:flex;align-items:center;gap:6px;">
                        <i class="fas fa-info-circle"></i>
                        This dataset exceeds 100MB. Official download link has been preserved for you.
                   </div>`
                : '';

            // Data source information
            const sourceInfo = paper.source
                ? `<div class="dataset-source">
                 <i class="fas fa-database"></i> Data Source: ${paper.source}
                 ${paper.size ? `<span style="margin-left: 10px;"><i class="fas fa-hdd"></i> Size: ${paper.size}</span>` : ''}
               </div>`
                : '';

            // 统一的报告要点展示（完整显示"方法/技术"和"创新点/贡献"）
            const summaryBlock = buildCardSections(paper, 'datasets');

            return `
        <div class="paper-card dataset-card" id="result-card-${index}" data-result-index="${index}">
            <div class="paper-header">
                <div class="paper-title">${paper.title}</div>
                <div class="paper-actions">
                    ${datasetButtons}
                    <button class="btn btn-outline" onclick="openItem('${paper.url || (paper.download_urls && paper.download_urls[0]) || ''}')">
                        <i class="fas fa-external-link-alt"></i> View Details
                    </button>
                </div>
            </div>
            <div class="paper-meta">
                ${sourceInfo}
                ${datasetDownloadNotice}
            </div>
            ${summaryBlock}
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
        showNotification('No available links', 'info');
    }
}

// 打开论文详情（与 openItem 保持一致，语义区分）
function openPaper(url) {
    if (url) {
        window.open(url, '_blank');
    } else {
        showNotification('No available paper links', 'info');
    }
}

// 定位并高亮某条结果
function focusResultCard(index) {
    const card = document.getElementById(`result-card-${index}`);
    if (!card) return;
    card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    card.classList.add('highlight-card');
    setTimeout(() => card.classList.remove('highlight-card'), 1500);
}

// 仅显示选中的结果
function showOnlyResult(index) {
    const list = document.getElementById('papersList');
    if (!list) return;
    Array.from(list.children).forEach((el) => {
        if (!(el instanceof HTMLElement)) return;
        const i = el.getAttribute('data-result-index') || (el.id || '').replace('result-card-', '');
        el.style.display = String(i) === String(index) ? '' : 'none';
    });
    focusResultCard(index);
}

// 恢复显示全部结果
function showAllResults() {
    const list = document.getElementById('papersList');
    if (!list) return;
    Array.from(list.children).forEach((el) => {
        if (el instanceof HTMLElement) el.style.display = '';
    });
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

// 构建报告下载文件名，尽量与实际生成的文件保持一致
function buildReportDownloadName(reportPath) {
    if (reportPath && typeof reportPath === 'string') {
        const parts = reportPath.split(/[/\\]/).filter(Boolean);
        const candidate = parts[parts.length - 1];
        if (candidate) {
            return candidate.endsWith('.md') ? candidate : `${candidate}.md`;
        }
    }

    const prefix = getFilenamePrefix();
    const now = new Date();
    const date = now.getFullYear().toString().padStart(4, '0') +
        (now.getMonth() + 1).toString().padStart(2, '0') +
        now.getDate().toString().padStart(2, '0');
    const time = now.getHours().toString().padStart(2, '0') +
        now.getMinutes().toString().padStart(2, '0') +
        now.getSeconds().toString().padStart(2, '0');
    return `${prefix || ''}ResearchReport_${date}_${time}.md`;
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
            a.download = buildReportDownloadName(data.report_path || window.currentReportPath);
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
                console.warn('Download report failed (first attempt):', errData.error);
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
            a.download = buildReportDownloadName(data.report_path || window.currentReportPath);
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            window.URL.revokeObjectURL(url);
        } else {
            const err = await retry.json().catch(() => ({}));
            showError(err.error || 'Report not generated or download failed');
        }
    } catch (error) {
        showError('Failed to download report: ' + error.message);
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
                console.warn('Preview report failed (first attempt):', errData.error);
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
            showError(err.error || 'Report not generated');
        }
    } catch (error) {
        showError('Failed to load report: ' + error.message);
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
            showNotification('Configuration saved', 'success');
        } else {
            showError('Failed to save configuration');
        }
    } catch (error) {
            showError('Failed to save configuration: ' + error.message);
    }
}

// 显示文件管理模态框
async function showFiles() {
    const filesModal = document.getElementById('filesModal');
    filesModal.style.display = 'block';
    initFilesFilterControls();
    syncFilesFilterControls();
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
let filesCache = [];
const filesFilters = {
    docType: 'all',
    date: ''
};
let filesFilterInitialized = false;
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
            filesCache = Array.isArray(files) ? files : [];
            applyFilesFilters();
        }
    } catch (error) {
        console.error('加载文件列表失败:', error);
    }
}

function getFileDocType(file) {
    if (!file || typeof file !== 'object') return 'dataset';
    const raw = (file.doc_type || '').toLowerCase();
    if (raw === 'paper' || raw === 'report' || raw === 'dataset') {
        return raw;
    }
    const type = (file.type || '').toLowerCase();
    if (type === 'pdf') return 'paper';
    if (type === 'markdown') return 'report';
    if (type === 'dataset' || type === 'archive') return 'dataset';
    const name = (file.name || '').toLowerCase();
    if (name.endsWith('.pdf')) return 'paper';
    if (name.endsWith('.md') || name.endsWith('.markdown')) return 'report';
    return 'dataset';
}

function applyFilesFilters() {
    let filtered = Array.isArray(filesCache) ? filesCache.slice() : [];
    if (filesFilters.docType && filesFilters.docType !== 'all') {
        filtered = filtered.filter(file => getFileDocType(file) === filesFilters.docType);
    }
    if (filesFilters.date) {
        filtered = filtered.filter(file => {
            const dateStr = file.modified_date || '';
            return dateStr.startsWith(filesFilters.date);
        });
    }
    updateFilesList(filtered);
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
            filterSelect.innerHTML = '<option value="">All Files</option>';
            
            // 添加对话选项（显示固定编号）
            conversations.forEach((conv, index) => {
                const conversationNumber = (conv && conv.number) ? conv.number : (conversations.length - index);
                const option = document.createElement('option');
                option.value = conv.id;
                option.textContent = `#${conversationNumber} ${conv.title || 'Unnamed Conversation'}`;
                if (conv.id === currentValue) {
                    option.selected = true;
                }
                filterSelect.appendChild(option);
            });
        }
    } catch (error) {
        console.error('加载对话列表失败:', error);
    }
    syncFilesFilterControls();
}

function syncFilesFilterControls() {
    const typeSelect = document.getElementById('filesTypeFilter');
    if (typeSelect) {
        const value = filesFilters.docType || 'all';
        if (typeSelect.value !== value) {
            typeSelect.value = value;
        }
    }
    const dateInput = document.getElementById('filesDateFilter');
    if (dateInput) {
        if (dateInput.getAttribute('lang') !== 'en-CA') {
            dateInput.setAttribute('lang', 'en-CA');
        }
        const value = filesFilters.date || '';
        if (dateInput.value !== value) {
            dateInput.value = value;
        }
    }
}

function initFilesFilterControls() {
    if (filesFilterInitialized) return;
    const typeSelect = document.getElementById('filesTypeFilter');
    if (typeSelect) {
        typeSelect.addEventListener('change', () => {
            filesFilters.docType = typeSelect.value || 'all';
            applyFilesFilters();
        });
    }
    const dateInput = document.getElementById('filesDateFilter');
    if (dateInput) {
        dateInput.addEventListener('change', () => {
            filesFilters.date = dateInput.value || '';
            applyFilesFilters();
        });
    }
    const resetBtn = document.getElementById('filesFilterReset');
    if (resetBtn) {
        resetBtn.addEventListener('click', () => {
            filesFilters.docType = 'all';
            filesFilters.date = '';
            syncFilesFilterControls();
            applyFilesFilters();
        });
    }
    filesFilterInitialized = true;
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
            showNotification('File deleted', 'success');
            // 重新加载文件列表（保持当前筛选状态）
            loadFiles(currentFilesConversationId);
        } else {
            const error = await response.json();
            showNotification(error.error || 'Failed to delete file', 'error');
        }
    } catch (error) {
        console.error('删除文件失败:', error);
        showNotification('Failed to delete file: ' + error.message, 'error');
    }
}

// 更新文件列表
function updateFilesList(files) {
    const filesList = document.getElementById('filesList');
    
    if (files.length === 0) {
        filesList.innerHTML = '<p style="text-align: center; color: #666; padding: 20px;">No files available</p>';
        return;
    }
    
    filesList.innerHTML = files.map(file => {
        const rawName = typeof file.name === 'string' ? file.name : '';
        const safeNameDisplay = escapeHtml(rawName);
        const safeNameAttr = escapeHtml(rawName);
        const safeNameJs = rawName.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
        const docType = getFileDocType(file);
        const docLabel = docType === 'paper' ? 'Paper' : docType === 'report' ? 'Report' : docType === 'dataset' ? 'Dataset' : '';
        const docBadge = docLabel ? `<span class="file-doc-label">${docLabel}</span>` : '';
        const fileSizeText = formatFileSize(file.size || 0);
        const modifiedText = file.modified ? new Date(file.modified).toLocaleString('en-US', {year: 'numeric', month: '2-digit', day: '2-digit'}) : '';
        const typeIcon = docType === 'paper' ? 'file-pdf' : docType === 'report' ? 'file-lines' : 'file-archive';
        const conversationBadges = Array.isArray(file.conversations) && file.conversations.length
            ? file.conversations.map(conv => {
                if (!conv || typeof conv !== 'object') return '';
                const numberLabel = conv.number ? `#${escapeHtml(conv.number)}` : '#?';
                const localLabel = conv.conversation_local_id ? `·Search${escapeHtml(conv.conversation_local_id)}` : '';
                return `<span class="file-conv-badge">${numberLabel}${localLabel}</span>`;
            }).join('')
            : '<span class="file-conv-empty">Not associated with conversation</span>';
        return `
            <div class="file-item">
                <div class="file-info">
                    <div class="file-name">
                        <input type="checkbox" class="file-select" data-filename="${safeNameAttr}" onchange="toggleFileSelect('${safeNameJs}', this.checked)" style="margin-right:10px;">
                        <i class="fas fa-${typeIcon}"></i>
                        <span>${safeNameDisplay}</span>
                    </div>
                    <div class="file-meta">
                        ${docBadge}
                        <span>${fileSizeText}</span>
                        <span>${escapeHtml(modifiedText)}</span>
                    </div>
                    <div class="file-conversations">
                        ${conversationBadges}
                    </div>
                </div>
                <div class="file-actions">
                    <button class="btn btn-outline" onclick="downloadFile('${safeNameJs}')">
                        <i class="fas fa-download"></i> 下载
                    </button>
                    <button class="btn btn-outline btn-danger" onclick="deleteFile('${safeNameJs}')" title="删除文件">
                        <i class="fas fa-trash"></i>
                    </button>
                </div>
            </div>
        `;
    }).join('');
}

// 下载文件
function downloadFile(filename) {
    window.open(`/api/download/${encodeURIComponent(filename)}`, '_blank');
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
        const name = cb.dataset.filename || (cb.parentElement && cb.parentElement.querySelector('span') ? cb.parentElement.querySelector('span').textContent : '');
        if (checked && name) selectedFilesSet.add(name);
    });
}

// 批量下载
async function batchDownloadSelected() {
    if (selectedFilesSet.size === 0) {
        showNotification('Please select files to download first', 'info');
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
            showNotification(err.error || 'Batch download failed', 'error');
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
        showNotification('Starting download of packed files', 'success');
    } catch (e) {
        console.error('批量下载失败:', e);
        showNotification('Batch download failed: ' + e.message, 'error');
    }
}

// 批量删除
async function batchDeleteSelected() {
    if (selectedFilesSet.size === 0) {
        showNotification('Please select files to delete first', 'info');
        return;
    }
    if (!confirm(`Are you sure you want to delete ${selectedFilesSet.size} selected file(s)? This action cannot be undone.`)) return;
    try {
        const response = await fetch('/api/files/batch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'delete', filenames: Array.from(selectedFilesSet) })
        });
        const data = await response.json();
        if (response.ok) {
            showNotification(`Deleted ${data.deleted || 0} file(s)`, 'success');
            // 重新加载并清空选择
            selectedFilesSet = new Set();
            const selectAll = document.getElementById('filesSelectAll');
            if (selectAll) selectAll.checked = false;
            loadFiles(currentFilesConversationId);
        } else {
            showNotification(data.error || 'Failed to delete files', 'error');
        }
    } catch (e) {
        console.error('批量删除失败:', e);
        showNotification('Failed to delete files: ' + e.message, 'error');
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
                <p>No conversations</p>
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
                        <span class="conversation-number">#${conversationNumber}</span> ${conv.title || 'Unnamed Conversation'}
                    </div>
                    ${isCurrent ? '<span class="conversation-badge">Current</span>' : ''}
                </div>
                <div class="conversation-item-info">
                    <span class="conversation-search-count"><i class="fas fa-search"></i> ${conv.search_count || 0} searches</span>
                    <span class="conversation-time">${formatTime(conv.updated_at)}</span>
                </div>
                <button class="conversation-delete" onclick="event.stopPropagation(); deleteConversation('${conv.id}')" title="Delete Conversation"><i class="fas fa-trash"></i></button>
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
            showNotification('Conversation switched', 'success');
            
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
                errorMessage = `Network error: HTTP ${response.status}`;
            }
            showNotification(errorMessage, 'error');
        }
    } catch (error) {
        console.error('切换对话请求失败:', error);
        showNotification('Failed to switch conversation: ' + (error.message || 'Unable to connect to server'), 'error');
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
            showNotification('Conversation created', 'success');
            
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
            showNotification(error.error || 'Failed to create conversation', 'error');
        }
    } catch (error) {
        console.error('创建对话失败:', error);
        showNotification('Failed to create conversation: ' + error.message, 'error');
    }
}

// 删除对话
async function deleteConversation(conversationId) {
    if (!confirm('Are you sure you want to delete this conversation? This action cannot be undone. Files in the conversation will be deleted, but search history will be preserved.')) {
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
                ? `Conversation deleted, ${deletedCount} file(s) deleted` 
                : 'Conversation deleted';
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
            showNotification(error.error || 'Failed to delete conversation', 'error');
        }
    } catch (error) {
        console.error('删除对话失败:', error);
        showNotification('Failed to delete conversation: ' + error.message, 'error');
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
            return minutes <= 0 ? 'Just now' : `${minutes} minutes ago`;
        }
        return `${hours} hours ago`;
    } else if (days === 1) {
        return 'Yesterday';
    } else if (days < 7) {
        return `${days} days ago`;
    } else {
        return date.toLocaleDateString('en-US');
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
        const filterText = filterValue === 'all' ? 'No search history' : 
                          filterValue === 'papers' ? 'No paper search history' : 
                          'No dataset search history';
        
        historyList.innerHTML = `
            <div class="history-empty">
                <i class="fas fa-history"></i>
                <p>${filterText}</p>
            </div>
        `;
        return;
    }
    
    const typeNames = {
        'papers': 'Paper',
        'datasets': 'Dataset'
    };
    
    // Use DocumentFragment for better performance
    historyList.innerHTML = '';
    
    history.forEach(item => {
        const typeName = typeNames[item.search_type] || 'Paper';
        const typeClass = item.search_type || 'papers';
        const resultCount = item.result_count || 0;
        const hasResults = resultCount > 0 || item.results;
        const timeRangeLabels = {
            '1d': 'Within 1 Day',
            '3d': 'Within 3 Days',
            '7d': 'Within 1 Week',
            '30d': 'Within 1 Month',
            '365d': 'Within 1 Year'
        };
        const sortLabels = {
            'smart': 'Smart Sort',
            'time': 'Latest First',
            'clicks': 'Most Clicks',
            'citations': 'Most Citations'
        };
        const historyTimeKey = item.time_range || item.detected_time_range || '';
        const historySortKey = (item.sort_by || 'smart').toLowerCase();
        const historyTimeLabel = historyTimeKey ? (timeRangeLabels[historyTimeKey] || historyTimeKey) : 'No Limit';
        const historySortLabel = sortLabels[historySortKey] || sortLabels.smart;
        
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
            <span class="history-item-filter" style="color:#666;font-size:11px;margin-left:6px;">
                Time: ${historyTimeLabel} · Sort: ${historySortLabel}
            </span>
            ${hasResults ? `<span class="history-item-count" style="color: #667eea; font-weight: 500;">${resultCount} results</span>` : ''}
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
        searchBtn.innerHTML = '<i class="fas fa-redo"></i> Re-search';
        searchBtn.onclick = (e) => {
            e.stopPropagation();
            useHistory(item.id, e);
        };
        
        const viewBtn = document.createElement('button');
        viewBtn.className = 'btn btn-primary btn-small';
        viewBtn.style.cssText = 'flex: 1; padding: 6px 12px; font-size: 12px;';
        viewBtn.innerHTML = '<i class="fas fa-eye"></i> View Results';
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
            const timeRangeSelect = document.getElementById('timeRange');
            if (timeRangeSelect) {
                const timeValue = history.time_range || 'auto';
                const options = Array.from(timeRangeSelect.options || []);
                if (options.some(opt => opt.value === timeValue)) {
                    timeRangeSelect.value = timeValue || 'auto';
                } else {
                    timeRangeSelect.value = 'auto';
                }
            }
            const sortBySelect = document.getElementById('sortBy');
            if (sortBySelect) {
                const sortValue = (history.sort_by || 'smart').toLowerCase();
                const options = Array.from(sortBySelect.options || []);
                if (options.some(opt => opt.value === sortValue)) {
                    sortBySelect.value = sortValue;
                } else {
                    sortBySelect.value = 'smart';
                }
            }
            currentFilters = {
                time_range: history.time_range || null,
                detected_time_range: history.detected_time_range || null,
                sort_by: history.sort_by || 'smart'
            };
            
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
            let message = 'History record deleted';
            if (deletedCount > 0) {
                message += `, ${deletedCount} file(s) deleted`;
            }
            // 从本地数组中移除
            allHistoryRecords = allHistoryRecords.filter(item => item.id !== historyId);
            // 重新应用筛选
            filterHistory();
            showNotification(message, 'success');
        }
    } catch (error) {
        console.error('Failed to delete history record:', error);
        showError('Failed to delete: ' + error.message);
    }
}

// 清空所有历史
async function clearHistory() {
    if (!confirm('Are you sure you want to clear all search history?')) {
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
            let message = data.message || 'All history cleared';
            if (deletedCount > 0 && !message.includes('deleted')) {
                message += `, ${deletedCount} file(s) deleted`;
            }
            // 清空本地数组
            allHistoryRecords = [];
            // 重新应用筛选
            filterHistory();
            showNotification(message, 'success');
        }
    } catch (error) {
        console.error('Failed to clear history:', error);
        showError('Failed to clear: ' + error.message);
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
            showNotification('Login successful', 'success');
            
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
                errorMessage = `Network error: HTTP ${response.status}`;
            }
            errorDiv.textContent = errorMessage;
            errorDiv.style.display = 'block';
        }
    } catch (error) {
        console.error('登录请求失败:', error);
        errorDiv.textContent = 'Network error: ' + (error.message || 'Unable to connect to server');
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
        errorDiv.textContent = 'Username must be between 3-20 characters';
        errorDiv.style.display = 'block';
        return;
    }
    
    if (!password || password.length < 6) {
        errorDiv.textContent = 'Password must be at least 6 characters';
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
            showNotification('Registration successful, please login', 'success');
            document.getElementById('loginUsername').value = username;
        } else {
            errorDiv.textContent = data.error || 'Registration failed';
            errorDiv.style.display = 'block';
        }
    } catch (error) {
        errorDiv.textContent = 'Network error: ' + error.message;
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
                showNotification('This search has no saved results', 'info');
                return;
            }
            
            currentFilters = {
                time_range: history.time_range || null,
                detected_time_range: history.detected_time_range || null,
                sort_by: history.sort_by || 'smart'
            };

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
            showNotification(`Loaded ${results.length} search result(s)${displayId ? ` (Search record ${displayId})` : ''}`, 'success');
        } else {
            const error = await response.json();
            showError(error.error || 'Failed to load search results');
        }
    } catch (error) {
        console.error('Failed to view history results:', error);
        showError('Failed to load: ' + error.message);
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
            showNotification('Logged out', 'success');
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
let personalFilesCache = [];
let personalSelectedFiles = [];
let personalFileFilters = {
    docType: 'all',
    conversationId: '',
    date: ''
};
let personalFileFilterInitialized = false;

function getFilteredPersonalFiles() {
    const files = personalFilesCache || [];
    return files.filter(file => {
        if (!file || typeof file !== 'object') return false;
        if (personalFileFilters.docType && personalFileFilters.docType !== 'all') {
            const docType = getFileDocType(file);
            if (docType !== personalFileFilters.docType) {
                return false;
            }
        }
        if (personalFileFilters.conversationId) {
            const convs = Array.isArray(file.conversations) ? file.conversations : [];
            const matched = convs.some(conv => conv && conv.id === personalFileFilters.conversationId);
            if (!matched) return false;
        }
        if (personalFileFilters.date) {
            const modifiedDate = file.modified_date || (file.modified ? file.modified.slice(0, 10) : '');
            if (modifiedDate !== personalFileFilters.date) {
                return false;
            }
        }
        return true;
    });
}

function refreshPersonalFileFilterOptions() {
    const conversationSelect = document.getElementById('personalFileConversationFilter');
    if (conversationSelect) {
        const currentValue = personalFileFilters.conversationId || '';
        conversationSelect.innerHTML = '<option value="">All Conversations</option>';
        const conversationMap = new Map();
        (personalFilesCache || []).forEach(file => {
            const convsRaw = file && file.conversations;
            const convs = Array.isArray(convsRaw) ? convsRaw : [];
            convs.forEach(conv => {
                if (!conv || !conv.id) return;
                if (!conversationMap.has(conv.id)) {
                    conversationMap.set(conv.id, {
                        id: conv.id,
                        number: conv.number || '',
                        title: conv.title || ''
                    });
                }
            });
        });
        const sortedConversations = Array.from(conversationMap.values()).sort((a, b) => {
            const aKey = a.number || '';
            const bKey = b.number || '';
            return bKey.localeCompare(aKey, 'zh-Hans');
        });
        sortedConversations.forEach(conv => {
            const option = document.createElement('option');
            option.value = conv.id;
            const numberLabel = conv.number ? `#${conv.number}` : '#?';
            const titleText = conv.title ? ` ${conv.title}` : '';
            option.textContent = `${numberLabel}${titleText}`;
            if (conv.id === currentValue) {
                option.selected = true;
            }
            conversationSelect.appendChild(option);
        });
    }
    syncPersonalFileFilterControls();
}

function syncPersonalFileFilterControls() {
    const typeSelect = document.getElementById('personalFileTypeFilter');
    if (typeSelect) {
        typeSelect.value = personalFileFilters.docType || 'all';
    }
    const conversationSelect = document.getElementById('personalFileConversationFilter');
    if (conversationSelect) {
        conversationSelect.value = personalFileFilters.conversationId || '';
    }
    const dateInput = document.getElementById('personalFileDateFilter');
    if (dateInput) {
        if (dateInput.getAttribute('lang') !== 'en-CA') {
            dateInput.setAttribute('lang', 'en-CA');
        }
        dateInput.value = personalFileFilters.date || '';
    }
}

function initPersonalFileFilterControls() {
    if (personalFileFilterInitialized) return;
    const typeSelect = document.getElementById('personalFileTypeFilter');
    if (typeSelect) {
        typeSelect.addEventListener('change', () => {
            personalFileFilters.docType = typeSelect.value || 'all';
            renderPersonalFilePicker();
        });
    }
    const conversationSelect = document.getElementById('personalFileConversationFilter');
    if (conversationSelect) {
        conversationSelect.addEventListener('change', () => {
            personalFileFilters.conversationId = conversationSelect.value || '';
            renderPersonalFilePicker();
        });
    }
    const dateInput = document.getElementById('personalFileDateFilter');
    if (dateInput) {
        dateInput.addEventListener('change', () => {
            personalFileFilters.date = dateInput.value || '';
            renderPersonalFilePicker();
        });
    }
    const resetBtn = document.getElementById('personalFileFilterReset');
    if (resetBtn) {
        resetBtn.addEventListener('click', () => {
            personalFileFilters.docType = 'all';
            personalFileFilters.conversationId = '';
            personalFileFilters.date = '';
            syncPersonalFileFilterControls();
            renderPersonalFilePicker();
        });
    }
    personalFileFilterInitialized = true;
}

function openPersonalized() {
    const backBtn = document.getElementById('backBtn');
    if (backBtn) backBtn.style.display = 'inline-flex';
    const panel = document.getElementById('personalChatPanel');
    if (panel) panel.style.display = 'block';
    // 隐藏其他右侧面板以聚焦
    const panelIds = ['leftSidePanel', 'searchPanel', 'resultsPanel', 'progressPanel', 'recommendationPanel', 'trendAnalysisPanel'];
    panelIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            el.dataset.prevDisplay = el.style.display || '';
            el.style.display = 'none';
        }
    });
    // 右侧拉伸为全宽
    const right = document.getElementById('rightSidePanel');
    if (right) {
        right.dataset.prevWidth = right.style.width || '';
        right.style.width = '100%';
    }
    // 主栅格改为单列
    const grid = document.getElementById('mainGrid');
    if (grid) {
        grid.dataset.prevCols = grid.style.gridTemplateColumns || '';
        grid.style.gridTemplateColumns = '1fr';
    }
    renderSelectedPersonalFiles();
}

function backFromPersonalized() {
    const backBtn = document.getElementById('backBtn');
    if (backBtn) backBtn.style.display = 'none';
    const panel = document.getElementById('personalChatPanel');
    if (panel) panel.style.display = 'none';
    const panelIds = ['leftSidePanel', 'searchPanel', 'resultsPanel', 'progressPanel', 'recommendationPanel', 'trendAnalysisPanel'];
    panelIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            const prev = el.dataset.prevDisplay;
            if (prev !== undefined) {
                el.style.display = prev;
                delete el.dataset.prevDisplay;
            } else {
                el.style.display = '';
            }
        }
    });
    // 恢复右侧宽度
    const right = document.getElementById('rightSidePanel');
    if (right) {
        const prev = right.dataset.prevWidth;
        right.style.width = prev || '';
        delete right.dataset.prevWidth;
    }
    // 恢复主栅格列数
    const grid = document.getElementById('mainGrid');
    if (grid) {
        const prev = grid.dataset.prevCols;
        grid.style.gridTemplateColumns = prev || '';
        delete grid.dataset.prevCols;
    }
}

function renderSelectedPersonalFiles() {
    const summary = document.getElementById('personalSelectedFiles');
    if (!summary) return;
    if (!personalSelectedFiles.length) {
        summary.innerHTML = '<span style="font-size: 12px; color: #999;">No files selected</span>';
        return;
    }
    summary.innerHTML = personalSelectedFiles.map(name => {
        const safe = name.replace(/</g, '&lt;').replace(/>/g, '&gt;');
        return `<span style="display:inline-flex; align-items:center; gap:6px; background:#fff; border:1px solid #d6dcff; color:#4c51bf; padding:4px 10px; border-radius:14px; font-size:12px;">
            <i class="fas fa-file-alt"></i>${safe}
        </span>`;
    }).join('');
}

function closePersonalFilePicker() {
    const modal = document.getElementById('personalFileModal');
    if (modal) modal.style.display = 'none';
}

function renderPersonalFilePicker() {
    const container = document.getElementById('personalFilesList');
    if (!container) return;

    syncPersonalFileFilterControls();

    if (!personalFilesCache.length) {
        container.innerHTML = '<div style="padding: 20px; text-align: center; color: #999;">No files available for selection</div>';
        return;
    }

    const files = getFilteredPersonalFiles();
    if (!files.length) {
        container.innerHTML = '<div style="padding: 20px; text-align: center; color: #999;">No files found matching current filter criteria</div>';
        return;
    }

    container.innerHTML = files.map(f => {
        const rawName = f.name || '';
        const encoded = encodeURIComponent(rawName);
        const display = rawName.replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const sizeMB = f.size ? (f.size / 1024 / 1024).toFixed(1) : '0';
        const checked = personalSelectedFiles.includes(rawName) ? 'checked' : '';
        const docType = getFileDocType(f);
        const docLabel = docType === 'paper' ? 'Paper' : docType === 'report' ? 'Report' : 'Dataset';
        const modifiedDate = f.modified_date || (f.modified ? f.modified.slice(0, 10) : '');
        const convsRaw = Array.isArray(f.conversations) ? f.conversations : [];
        const conversationBadges = convsRaw.length ? convsRaw.map(conv => {
            if (!conv || typeof conv !== 'object') return '';
            const numberLabel = conv.number ? `#${conv.number}` : '#?';
            const localLabel = conv.conversation_local_id ? `·Search${conv.conversation_local_id}` : '';
            return `<span style="display:inline-flex; align-items:center; padding:2px 6px; border-radius:6px; background:rgba(102,126,234,0.12); color:#5865f2; font-size:11px;">${numberLabel}${localLabel}</span>`;
        }).join('') : '<span style="font-size:11px; color:#bbb;">Not associated with conversation</span>';
        const metaItems = [
            docLabel ? `<span>${docLabel}</span>` : '',
            sizeMB ? `<span>${sizeMB}MB</span>` : '',
            modifiedDate ? `<span>${modifiedDate}</span>` : ''
        ].filter(Boolean).join(' · ');
        return `
            <label style="display:flex; flex-direction:column; gap:8px; border:1px solid #e1e5e9; border-radius:10px; padding:12px 14px;">
                <div style="display:flex; align-items:center; gap:10px;">
                    <input type="checkbox" value="${encoded}" ${checked}>
                    <span style="flex:1; font-size:13px; color:#333; overflow:hidden; text-overflow:ellipsis;">${display}</span>
                </div>
                <div style="font-size:11px; color:#777; display:flex; flex-wrap:wrap; gap:10px; margin-left:24px;">
                    ${metaItems}
                    ${conversationBadges ? `<span style="display:flex; gap:6px; flex-wrap:wrap;">${conversationBadges}</span>` : ''}
                </div>
            </label>
        `;
    }).join('');
}

async function loadPersonalFiles(force = false) {
    if (!force && personalFilesCache.length) {
        refreshPersonalFileFilterOptions();
        renderPersonalFilePicker();
        return;
    }
    try {
        const resp = await fetch('/api/files');
        personalFilesCache = resp.ok ? await resp.json() : [];
    } catch (e) {
        console.error('加载用户文件失败:', e);
        personalFilesCache = [];
    }
    refreshPersonalFileFilterOptions();
    renderPersonalFilePicker();
}

async function openPersonalFilePicker(refresh = false) {
    const modal = document.getElementById('personalFileModal');
    if (!modal) return;
    modal.style.display = 'flex';
    initPersonalFileFilterControls();
    await loadPersonalFiles(refresh);
}

function confirmPersonalFiles() {
    const container = document.getElementById('personalFilesList');
    if (!container) return;
    personalSelectedFiles = Array.from(container.querySelectorAll('input[type="checkbox"]:checked')).map(i => decodeURIComponent(i.value));
    renderSelectedPersonalFiles();
    closePersonalFilePicker();
}

function clearPersonalFiles() {
    personalSelectedFiles = [];
    renderSelectedPersonalFiles();
    renderPersonalFilePicker();
}

function appendPersonalMessage(role, text) {
    const list = document.getElementById('personalChatMessages');
    if (!list) return;
    const item = document.createElement('div');
    item.className = `chat-item ${role}`;
    const avatar = document.createElement('div');
    avatar.className = 'chat-avatar';
    avatar.innerHTML = role === 'assistant' ? '<i class="fas fa-sparkles"></i>' : '<i class="fas fa-user"></i>';
    item.appendChild(avatar);
    const bubble = document.createElement('div');
    bubble.className = `chat-bubble ${role}`;
    bubble.style.whiteSpace = role === 'user' ? 'pre-wrap' : 'normal';
    const contentWrap = document.createElement('div');
    contentWrap.className = 'chat-content';
    // Assistant 消息支持 Markdown 渲染
    if (role === 'assistant' && window.marked && window.DOMPurify) {
        try {
            const html = DOMPurify.sanitize(marked.parse(text));
            contentWrap.innerHTML = html;
        } catch (e) {
            contentWrap.textContent = text;
        }
    } else {
        contentWrap.textContent = text;
    }
    bubble.appendChild(contentWrap);
    const meta = document.createElement('div');
    meta.className = 'chat-meta';
    const timeSpan = document.createElement('span');
    timeSpan.className = 'chat-time';
    timeSpan.innerHTML = `<i class="far fa-clock"></i>${formatChatTime(new Date())}`;
    meta.appendChild(timeSpan);
    if (role === 'assistant') {
        const tools = document.createElement('div');
        tools.className = 'chat-tools';
        const copyBtn = document.createElement('button');
        copyBtn.className = 'chat-copy';
        copyBtn.innerHTML = '<i class="fas fa-copy"></i>';
        copyBtn.title = '复制内容';
        copyBtn.addEventListener('click', async () => {
            try {
                await navigator.clipboard.writeText(text);
                copyBtn.classList.add('copied');
                copyBtn.innerHTML = '<i class="fas fa-check"></i>';
                setTimeout(() => {
                    copyBtn.classList.remove('copied');
                    copyBtn.innerHTML = '<i class="fas fa-copy"></i>';
                }, 1500);
            } catch (err) {
                console.error('复制失败:', err);
            }
        });
        tools.appendChild(copyBtn);
        meta.appendChild(tools);
    }
    bubble.appendChild(meta);
    item.appendChild(bubble);
    list.appendChild(item);
    // 对代码块执行高亮
    try {
        if (window.Prism) {
            Prism.highlightAllUnder(bubble);
        }
    } catch {}
    list.scrollTop = list.scrollHeight;
}

function formatChatTime(date) {
    const h = date.getHours().toString().padStart(2, '0');
    const m = date.getMinutes().toString().padStart(2, '0');
    return `${h}:${m}`;
}

async function sendPersonalMessage() {
    const input = document.getElementById('personalChatInput');
    if (!input) return;
    const message = (input.value || '').trim();
    if (!message) return;
    appendPersonalMessage('user', message);
    input.value = '';

    try {
        // Insert "Thinking..." placeholder bubble, will be replaced after response
        const list = document.getElementById('personalChatMessages');
        let placeholder = null;
        if (list) {
            placeholder = document.createElement('div');
            placeholder.className = 'chat-item assistant';
            const avatar = document.createElement('div');
            avatar.className = 'chat-avatar';
            avatar.innerHTML = '<i class="fas fa-sparkles"></i>';
            const bubble = document.createElement('div');
            bubble.className = 'chat-bubble assistant';
            const contentWrap = document.createElement('div');
            contentWrap.className = 'chat-content';
            contentWrap.textContent = 'Thinking...';
            bubble.appendChild(contentWrap);
            const meta = document.createElement('div');
            meta.className = 'chat-meta';
            const timeSpan = document.createElement('span');
            timeSpan.className = 'chat-time';
            timeSpan.innerHTML = `<i class="far fa-clock"></i>${formatChatTime(new Date())}`;
            meta.appendChild(timeSpan);
            bubble.appendChild(meta);
            placeholder.appendChild(avatar);
            placeholder.appendChild(bubble);
            list.appendChild(placeholder);
            list.scrollTop = list.scrollHeight;
        }

        // 60s 超时控制
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort('timeout'), 60000);

        const resp = await fetch('/api/personal_chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message, files: personalSelectedFiles }),
            signal: controller.signal
        }).finally(() => clearTimeout(timeoutId));

        const data = await resp.json().catch(() => ({}));
        const replacePlaceholder = (text, renderMarkdown = true) => {
            if (!placeholder) {
                appendPersonalMessage('assistant', text);
                return;
            }
            try {
                const bubble = placeholder.querySelector('.chat-bubble.assistant .chat-content');
                if (!bubble) {
                    appendPersonalMessage('assistant', text);
                    return;
                }
                if (renderMarkdown && window.marked && window.DOMPurify) {
                    bubble.innerHTML = DOMPurify.sanitize(marked.parse(text));
                    if (window.Prism) {
                        const container = placeholder.querySelector('.chat-bubble.assistant');
                        Prism.highlightAllUnder(container);
                    }
                } else {
                    bubble.textContent = text;
                }
                const messagesBox = document.getElementById('personalChatMessages');
                if (messagesBox) messagesBox.scrollTop = messagesBox.scrollHeight;
            } catch {
                appendPersonalMessage('assistant', text);
            }
        };

        if (resp.status === 401) {
            replacePlaceholder('Please login first to use the personal assistant.', false);
            if (typeof showLogin === 'function') showLogin();
            return;
        }
        if (resp.status === 400) {
            replacePlaceholder(data.error || 'Request incomplete, please check your input.', false);
            return;
        }
        if (resp.ok) {
            const reply = data.reply || '(No reply)';
            replacePlaceholder(reply, true);
        } else {
            replacePlaceholder(data.error || 'Conversation failed, please try again later.', false);
        }
    } catch (e) {
        console.error('Personalized conversation failed:', e);
        const isTimeout = (e && (e.name === 'AbortError' || e === 'timeout'));
        const msg = isTimeout ? 'Response timeout (>60s). Please simplify input or reduce attachments and try again.' : 'Network error, send failed.';
        appendPersonalMessage('assistant', msg);
    }
}

// 重建用户RAG索引（使用已选择的文件；若未选择则索引目录下可索引文件）
async function reindexRag() {
    try {
        const payload = {};
        if (personalSelectedFiles && personalSelectedFiles.length > 0) {
            payload.files = personalSelectedFiles.slice(0); // 复制数组
        }
        const resp = await fetch('/api/rag/reindex', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok !== false) {
            const files = (data.files || []).length;
            const chunks = data.chunks || 0;
            showNotification(`Indexing completed: ${files} file(s), ${chunks} chunk(s)`, 'success');
        } else {
            showNotification(data.error || 'Failed to rebuild index, please check if dependencies are installed (sentence-transformers, faiss-cpu)', 'error');
        }
    } catch (e) {
        console.error('Failed to rebuild index:', e);
        showNotification('Failed to rebuild index: ' + e.message, 'error');
    }
}

// 刷新用户个性化记忆（清空自定义回复前缀、问答历史等）
async function refreshUserMemory() {
    if (!confirm('Are you sure you want to refresh personal memory? This will clear all custom reply prefixes and Q&A history. This action cannot be undone.')) {
        return;
    }
    
    try {
        const resp = await fetch('/api/user/memory/refresh', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' }
        });
        const data = await resp.json().catch(() => ({}));
        
        if (resp.ok) {
            showNotification('Personal memory refreshed', 'success');
        } else if (resp.status === 401) {
            showNotification('Please login first', 'error');
            if (typeof showLogin === 'function') showLogin();
        } else {
            showNotification(data.error || 'Failed to refresh memory', 'error');
        }
    } catch (e) {
        console.error('Failed to refresh memory:', e);
        showNotification('Failed to refresh memory: ' + e.message, 'error');
    }
}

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
        html = '<div style="text-align: center; padding: 40px; color: #999;"><i class="fas fa-info-circle"></i> No search history available. Please perform some searches first.</div>';
    } else {
        // 研究方向
        if (recommendations.research_directions && recommendations.research_directions.length > 0) {
            html += '<div class="recommendation-item">';
            html += '<h4><i class="fas fa-compass"></i> Recommended Research Directions</h4>';
            recommendations.research_directions.forEach(dir => {
                html += `<p><i class="fas fa-arrow-right" style="color: #667eea; margin-right: 8px;"></i>${dir}</p>`;
            });
            html += '</div>';
        }
        
        // 新兴技术
        if (recommendations.emerging_technologies && recommendations.emerging_technologies.length > 0) {
            html += '<div class="recommendation-item">';
            html += '<h4><i class="fas fa-rocket"></i> Emerging Technologies to Watch</h4>';
            recommendations.emerging_technologies.forEach(tech => {
                html += `<p><i class="fas fa-lightbulb" style="color: #ffa94d; margin-right: 8px;"></i>${tech}</p>`;
            });
            html += '</div>';
        }
        
        // 推荐关键词
        if (recommendations.recommended_keywords && recommendations.recommended_keywords.length > 0) {
            html += '<div class="recommendation-item">';
            html += '<h4><i class="fas fa-tags"></i> Recommended Search Keywords</h4>';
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
            html += '<strong><i class="fas fa-comment-dots"></i> Recommendation Reasoning</strong>';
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
        html = '<div style="text-align: center; padding: 40px; color: #999;"><i class="fas fa-info-circle"></i> No search history available. Please perform some searches first.</div>';
    } else {
        // 当前研究趋势
        if (trendAnalysis.current_trends && trendAnalysis.current_trends.length > 0) {
            html += '<div class="trend-item">';
            html += '<h4><i class="fas fa-chart-line"></i> Current Research Trends</h4>';
            trendAnalysis.current_trends.forEach(trend => {
                const impactClass = (trend.impact || 'Medium').toLowerCase();
                const impactText = trend.impact || 'Medium';
                html += `<p><strong>${trend.trend}</strong> <span class="trend-badge ${impactClass}">${impactText}</span></p>`;
                html += `<p style="font-size: 13px; color: #666; margin-top: 5px;">${trend.description || ''}</p>`;
            });
            html += '</div>';
        }
        
        // 未来研究热点
        if (trendAnalysis.future_hotspots && trendAnalysis.future_hotspots.length > 0) {
            html += '<div class="trend-item">';
            html += '<h4><i class="fas fa-fire"></i> Future Research Hotspot Predictions</h4>';
            trendAnalysis.future_hotspots.forEach(hotspot => {
                html += `<p><strong>${hotspot.hotspot}</strong> <span style="color: #667eea; font-size: 12px; margin-left: 10px;">${hotspot.timeline || ''}</span></p>`;
                html += `<p style="font-size: 13px; color: #666; margin-top: 5px;">${hotspot.description || ''}</p>`;
            });
            html += '</div>';
        }
        
        // 研究机会
        if (trendAnalysis.research_opportunities && trendAnalysis.research_opportunities.length > 0) {
            html += '<div class="trend-item">';
            html += '<h4><i class="fas fa-bullseye"></i> Potential Research Opportunities</h4>';
            trendAnalysis.research_opportunities.forEach(opp => {
                const potentialClass = (opp.potential || 'Medium').toLowerCase();
                const potentialText = opp.potential || 'Medium';
                html += `<p><strong>${opp.opportunity}</strong> <span class="trend-badge ${potentialClass}">${potentialText}</span></p>`;
                html += `<p style="font-size: 13px; color: #666; margin-top: 5px;">${opp.description || ''}</p>`;
            });
            html += '</div>';
        }
        
        // 总体总结
        if (trendAnalysis.summary) {
            html += '<div class="summary-box">';
            html += '<h4><i class="fas fa-clipboard-list"></i> Trend Summary</h4>';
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
        showNotification(`Keyword filled: ${keyword}`, 'success');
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

/* ============================================================
   项目状态助手  project_assistant.js
   流程：输入项目 -> /api/project/load 后台拉取分析 -> 轮询 task-status
        -> /api/project/snapshot 渲染概览/趋势/模块表 -> /api/project/chat 多轮对话(SSE)
   ============================================================ */
(function () {
  'use strict';

  var PREFIX = window._USER_PREFIX || '';
  var LS_LAST = PREFIX + 'pa_last_project';
  var lsChatKey = function (key) { return PREFIX + 'pa_chat_' + key; };

  var state = {
    key: '', name: '', snap: null,
    history: [], rangeDays: 30, chart: null,
    loading: false, mode: 'project',
    rcaKey: '', rcaHistory: [], rcaOnly: false, rcaBusy: false
  };

  var $ = function (id) { return document.getElementById(id); };
  var page = $('paPage'), input = $('paProjectInput'), loadBtn = $('paLoadBtn'),
      refreshBtn = $('paRefreshBtn'), dailyReportBtn = $('paDailyReportBtn'), weeklyReportBtn = $('paWeeklyReportBtn'), agingBtn = $('paAgingBtn'), progress = $('paProgress'),
      progressMsg = $('paProgressMsg'), bar = $('paBar'), errorBox = $('paError'),
      result = $('paResult'), msgs = $('paMsgs'), chatInput = $('paInput'),
      sendBtn = $('paSend'), modTable = $('paModTable');

  /* ---------------- 工具 ---------------- */
  function showError(msg) {
    errorBox.textContent = msg;
    errorBox.classList.add('show');
  }
  function clearError() { errorBox.classList.remove('show'); errorBox.textContent = ''; }
  function setProgress(pct, msg) {
    if (progressHideTimer) { clearTimeout(progressHideTimer); progressHideTimer = null; }
    progress.classList.add('show');
    if (msg) progressMsg.textContent = msg;
    bar.style.width = Math.max(3, Math.min(100, pct)) + '%';
  }
  function hideProgress() { progress.classList.remove('show'); }
  var progressHideTimer = null;
  function holdProgress(ms) {
    if (progressHideTimer) clearTimeout(progressHideTimer);
    progressHideTimer = setTimeout(function () { progressHideTimer = null; hideProgress(); }, ms);
  }
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function copyText(text, okMsg) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { toast(okMsg || '已复制'); },
        function () { fallbackCopy(text, okMsg); });
    } else { fallbackCopy(text, okMsg); }
  }
  function fallbackCopy(text, okMsg) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast(okMsg || '已复制'); } catch (e) { toast('复制失败'); }
    document.body.removeChild(ta);
  }

  // 富文本复制：同时写入 text/html 和 text/plain，粘贴到 Outlook/Word 可保留表格
  function copyRichText(html, text, okMsg) {
    // 给表格加内联边框样式，确保粘贴到 Outlook/Word 时有边框
    var styled = html
      .replace(/<table(?![^>]*style=)/gi, '<table style="border-collapse:collapse;width:100%;"')
      .replace(/<th(?![^>]*style=)/gi, '<th style="border:1px solid #bbb;padding:6px 10px;background:#f5f5f5;font-weight:600;text-align:left;"')
      .replace(/<td(?![^>]*style=)/gi, '<td style="border:1px solid #ddd;padding:6px 10px;"');
    if (navigator.clipboard && window.ClipboardItem && navigator.clipboard.write) {
      try {
        navigator.clipboard.write([new ClipboardItem({
          'text/html': new Blob([styled], { type: 'text/html' }),
          'text/plain': new Blob([text || ''], { type: 'text/plain' })
        })]).then(function () { toast(okMsg || '已复制'); },
          function () { fallbackRichCopy(styled, text, okMsg); });
        return;
      } catch (e) { /* fall through */ }
    }
    fallbackRichCopy(styled, text, okMsg);
  }
  function fallbackRichCopy(html, text, okMsg) {
    var div = document.createElement('div');
    div.innerHTML = html;
    div.style.position = 'fixed'; div.style.left = '-9999px'; div.style.top = '0';
    document.body.appendChild(div);
    var range = document.createRange();
    range.selectNodeContents(div);
    var sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(range);
    try { document.execCommand('copy'); toast(okMsg || '已复制'); }
    catch (e) { copyText(text || div.innerText, okMsg); }
    sel.removeAllRanges();
    document.body.removeChild(div);
  }
  var toastTimer = null;
  function toast(msg) {
    var t = document.createElement('div');
    t.textContent = msg;
    t.style.cssText = 'position:fixed;left:50%;bottom:36px;transform:translateX(-50%);background:rgba(20,20,28,.9);color:#fff;padding:10px 18px;border-radius:12px;font-size:13px;z-index:99999;box-shadow:0 8px 30px rgba(0,0,0,.3);';
    document.body.appendChild(t);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.remove(); }, 1800);
  }

  /* ---------------- 项目列表 ---------------- */
  function renderEmptyPicks(list) {
    var box = $('paEmptyPicks');
    if (!box) return;
    box.innerHTML = list.slice(0, 4).map(function (p) {
      var hasName = p.name && p.name !== p.key;
      return '<button type="button" class="pa-empty-pick" data-key="' + esc(p.key) + '">' +
        (hasName ? esc(p.name) : esc(p.key)) +
        (hasName ? '<span class="pa-empty-pick-key">' + esc(p.key) + '</span>' : '') +
        '</button>';
    }).join('');
    Array.prototype.forEach.call(box.querySelectorAll('.pa-empty-pick'), function (b) {
      b.addEventListener('click', function () {
        input.value = b.getAttribute('data-key');
        startLoad(false);
      });
    });
  }

  function loadProjectList() {
    fetch('/api/project/list', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status === 'success' && Array.isArray(j.data)) {
          $('paProjectList').innerHTML = j.data.map(function (p) {
            return '<option value="' + esc(p.key) + '">' + esc(p.name) + '</option>';
          }).join('');
          renderEmptyPicks(j.data);
        }
      })
      .catch(function () { /* 静默：用户仍可手输 Key */ });
  }

  /* ---------------- 加载 / 生成状态 ---------------- */
  function startLoad(force) {
    var proj = (input.value || '').trim();
    if (!proj) { showError('请输入 Project Key 或项目名称'); return; }
    if (state.loading) return;
    state.loading = true;
    clearError();
    loadBtn.disabled = true; refreshBtn.style.display = 'none'; if(dailyReportBtn) dailyReportBtn.style.display = 'none'; if(weeklyReportBtn) weeklyReportBtn.style.display = 'none';
    setProgress(3, '正在提交任务…');

    fetch('/api/project/load', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project: proj, force: !!force })
    })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success' || !j.data || !j.data.task_id) {
          throw new Error(j.error || '启动任务失败');
        }
        return pollTask(j.data.task_id);
      })
      .then(function (data) {
        return fetchSnapshot(data.project_key).then(function (snap) {
          return { snap: snap, cached: !!data.cached, at: data.generated_at || '' };
        });
      })
      .then(function (res) {
        applySnapshot(res.snap);
        localStorage.setItem(LS_LAST, res.snap.project_key);
        state.loading = false;
        loadBtn.disabled = false; refreshBtn.style.display = ''; if(dailyReportBtn) dailyReportBtn.style.display = ''; if(weeklyReportBtn) weeklyReportBtn.style.display = '';
        // 命中缓存时不要「进度条一闪就没」，明确告诉用户复用的是哪一份、怎么拿最新
        if (res.cached) {
          setProgress(100, '已复用 ' + (res.at || '上次') + ' 的快照 · 点「刷新」拉取最新');
          holdProgress(1600);
        } else {
          setProgress(100, '已更新到 ' + (res.at || '最新') + ' 的快照');
          holdProgress(700);
        }
      })
      .catch(function (e) {
        hideProgress(); state.loading = false;
        loadBtn.disabled = false; refreshBtn.style.display = ''; if(dailyReportBtn) dailyReportBtn.style.display = ''; if(weeklyReportBtn) weeklyReportBtn.style.display = ''; if(weeklyReportBtn) weeklyReportBtn.style.display = '';
        showError(e.message || '生成失败');
      });
  }

  function pollTask(taskId) {
    return new Promise(function (resolve, reject) {
      var start = Date.now();
      var timer = setInterval(function () {
        fetch('/api/task-status', {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ task_id: taskId })
        })
          .then(function (r) { return r.json(); })
          .then(function (t) {
            if (t.status === 'processing') {
              setProgress(t.progress || 5, t.progress_msg || '正在处理…');
              if (Date.now() - start > 15 * 60 * 1000) {
                clearInterval(timer); reject(new Error('任务超时，请重试'));
              }
            } else if (t.status === 'done') {
              clearInterval(timer); resolve(t.data || {});
            } else {
              clearInterval(timer); reject(new Error(t.error || '任务失败'));
            }
          })
          .catch(function () { /* 单次轮询失败不立即终止 */ });
      }, 1500);
    });
  }

  function fetchSnapshot(key) {
    return fetch('/api/project/snapshot/' + encodeURIComponent(key), { credentials: 'same-origin' })
      .then(function (r) {
        if (!r.ok) throw new Error('快照不存在，请重新生成');
        return r.json();
      })
      .then(function (j) {
        if (j.status !== 'success') throw new Error(j.error || '读取快照失败');
        return j.data;
      });
  }

  /* ---------------- 渲染快照 ---------------- */
  function applySnapshot(snap) {
    state.snap = snap; state.key = snap.project_key;
    state.name = snap.project_name || snap.project_key;
    state.rcaOnly = false; state.rcaKey = ''; state.rcaHistory = [];
    // 存到全局变量，供BC弹窗使用
    window._paCurrentSnap = snap;
    input.value = snap.project_key;
    // 查询结果就地落地，不整块换版式（换版式会让页面高度骤变、像跳到了另一个页面）：
    // 已在「完整明细」里就留在明细刷新；还在快照台就只更新右侧总览。
    if (state.userRequested) {
      if (pendingDetail) {
        pendingDetail = false;
        page.classList.add('ready');
        result.classList.add('show');
      } else if (page.classList.contains('ready')) {
        result.classList.add('show');
      } else if (window.PaOps && window.PaOps.renderFromSnap) {
        window.PaOps.renderFromSnap(snap);
      }
    }
    result.classList.remove('rca-only');
    var chatTitle = document.querySelector('.pa-chat h3');
    if (chatTitle) chatTitle.textContent = '就这个项目继续追问';
    refreshBtn.style.display = ''; if(dailyReportBtn) dailyReportBtn.style.display = ''; if(weeklyReportBtn) weeklyReportBtn.style.display = '';

    var st = snap.stats || {};
    $('paProjTitle').textContent = snap.project_name
      ? snap.project_name + '（' + snap.project_key + '）' : snap.project_key;
    var cached = snap.age_hours != null ? ' · 快照生成于 ' + snap.generated_at +
      '（' + snap.age_hours + ' 小时前）' : '';
    $('paProjMeta').textContent = '共 ' + (st.total != null ? st.total : snap.total) +
      ' 个 CR · JQL: ' + (snap.jql || '') + cached;

    $('paStatTotal').textContent = st.total != null ? st.total : '–';
    $('paStatUnresolved').textContent = st.unresolved != null ? st.unresolved : '–';
    // 同时更新趋势图左上角的大数字
    var heroNum = $('paHeroUnresolvedNum');
    if (heroNum) heroNum.textContent = st.unresolved != null ? st.unresolved : '–';
    $('paStatBC').textContent = st.bc_unresolved != null ? st.bc_unresolved : '–';
    $('paStatFail').textContent = st.fail != null ? st.fail : '–';
    $('paStatPass').textContent = st.pass != null ? st.pass : '–';
    
    // 计算测试通过率
    var totalModules = (st.fail != null ? st.fail : 0) + (st.pass != null ? st.pass : 0);
    var passRateEl = $('paStatPassRate');
    if (passRateEl) {
      if (totalModules > 0) {
        var passRate = Math.round((st.pass != null ? st.pass : 0) / totalModules * 100);
        passRateEl.textContent = passRate + '%';
      } else {
        passRateEl.textContent = '–';
      }
    }
    
    // 计算项目健康度评分
    renderHealthScore(st, snap);
    
    // 计算KPI趋势（对比近7天数据）
    renderKPITrends(st, snap);

    renderModules();
    renderChart();
    loadChatHistory();
    loadAutoRefreshStatus();
    // 容器从隐藏切到可见时画布尺寸才有效，下一帧补一次重绘
    if (page.classList.contains('ready')) {
      window.requestAnimationFrame(function () { try { renderChart(); } catch (e) { /* ignore */ } });
    }
    // 一次性标记：后台被动刷新不应再动首屏
    state.userRequested = false;
  }

  /* ---------------- 行动台账（只读） ---------------- */
  function loadActionLedger(key) {
    var table = $('paLedgerTable'), empty = $('paLedgerEmpty');
    if (!table || !empty) return;
    table.innerHTML = '';
    empty.style.display = '';
    empty.textContent = '读取行动台账…';
    fetch('/api/project/action-ledger?project_key=' + encodeURIComponent(key),
          { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success') throw new Error(j.error || '读取失败');
        renderActionLedger(j.data || {});
      })
      .catch(function () {
        empty.style.display = '';
        empty.textContent = '行动台账暂不可用；生成日报后会自动记录。';
      });
  }

  function renderActionLedger(data) {
    var rows = data.rows || [];
    var open = data.open || 0, overdue = data.overdue || 0, cleared = data.cleared || 0;
    var kOpen = $('paLedgerOpen'), kOver = $('paLedgerOverdue'), kClear = $('paLedgerCleared');
    if (kOpen) kOpen.textContent = open;
    if (kOver) kOver.textContent = overdue;
    if (kClear) kClear.textContent = cleared;

    // 承诺闭环：兑现率只算「已该有结果」的承诺，未到期的不算欠账
    var cm = data.commitment || {};
    var kRate = $('paLedgerRate');
    if (kRate) {
      kRate.textContent = (cm.decided && cm.kept_rate != null)
        ? Math.round(cm.kept_rate * 100) + '%' : '–';
    }
    var note = $('paLedgerCommitNote');
    if (note) {
      if (cm.available && cm.open_total) {
        var parts = ['未结清 ' + cm.open_total + ' 条'];
        if (cm.overdue_all) parts.push('逾期 ' + cm.overdue_all + ' 条');
        if (cm.decided) parts.push('近 ' + cm.window_days + ' 天兑现 '
          + cm.kept + '/' + cm.decided);
        note.textContent = parts.join(' · ');
      } else {
        note.textContent = '';
      }
    }

    var table = $('paLedgerTable'), empty = $('paLedgerEmpty');
    if (!rows.length) {
      table.innerHTML = '';
      empty.style.display = '';
      empty.textContent = '暂无行动台账；生成一次日报后开始记录。';
      return;
    }
    empty.style.display = 'none';
    var today = new Date().toISOString().slice(0, 10);
    var shown = rows.slice(0, 8);
    var html = '<table><colgroup><col style="width:68px"><col><col style="width:92px">' +
      '<col style="width:92px"><col style="width:64px"><col style="width:96px"></colgroup>' +
      '<thead><tr><th>状态</th><th>行动</th><th>Owner</th><th>Due</th><th>Gate</th>' +
      '<th>首次提出</th></tr></thead><tbody>';
    shown.forEach(function (r) {
      var label = '结转', cls = 'st-carried';
      if (r.status === 'cleared') { label = '已关闭'; cls = 'st-cleared'; }
      else if (r.overdue) { label = '逾期'; cls = 'st-overdue'; }
      else if (String(r.first_seen || '') === today) { label = '新增'; cls = 'st-new'; }
      html += '<tr>' +
        '<td><span class="pa-ledger-status ' + cls + '">' + label + '</span></td>' +
        '<td class="title">' + esc(r.title || r.action_key || '') + '</td>' +
        '<td>' + esc(r.owner || '–') + '</td>' +
        '<td class="mono">' + esc(r.due || '–') + '</td>' +
        '<td>' + esc(r.gate || '–') + '</td>' +
        '<td class="mono">' + esc(r.first_seen || '–') + '</td>' +
        '</tr>';
    });
    html += '</tbody></table>';
    table.innerHTML = html;
  }

  /* ---------------- 项目健康度评分 ---------------- */
  function renderHealthScore(st, snap) {
    var total = st.total != null ? st.total : 0;
    var unresolved = st.unresolved != null ? st.unresolved : 0;
    var bc = st.bc_unresolved != null ? st.bc_unresolved : 0;
    var fail = st.fail != null ? st.fail : 0;
    var pass = st.pass != null ? st.pass : 0;
    var totalModules = fail + pass;
    
    // 唯一口径在 services/health_score.py：优先读快照里后端算好的 health。
    // 本地公式只作老快照兜底，避免详情页环形图和多项目列表/AI 问答出现两个分数。
    var backend = (snap && snap.health) || {};
    var bd = backend.detail || {};
    var score, bcPenalty, ratePenalty, failPenalty, blockerPenalty, blockerCount;

    if (typeof backend.score === 'number') {
      score = backend.score;
      blockerCount = backend.blocker_count != null ? backend.blocker_count : (bd.blocker_count || 0);
      bcPenalty = bd.bc_penalty || 0;
      ratePenalty = bd.rate_penalty || 0;
      failPenalty = bd.fail_penalty || 0;
      blockerPenalty = bd.blocker_penalty || 0;
    } else {
    // 健康度评分算法（0-100分）
    var score = 100;
    
    // 1. BC（Blocker+Critical）扣分：每个BC扣5分，最多扣40分
    var bcPenalty = Math.min(bc * 5, 40);
    score -= bcPenalty;
    
    // 2. 未解决CR占比扣分：超过30%开始扣分，最多扣20分
    if (total > 0) {
      var unresolvedRate = unresolved / total;
      if (unresolvedRate > 0.3) {
        var ratePenalty = Math.min((unresolvedRate - 0.3) * 50, 20);
        score -= ratePenalty;
      }
    }
    
    // 3. FAIL模块比例扣分：超过20%开始扣分，最多扣25分
    if (totalModules > 0) {
      var failRate = fail / totalModules;
      if (failRate > 0.2) {
        var failPenalty = Math.min((failRate - 0.2) * 50, 25);
        score -= failPenalty;
      }
    }
    
    // 4. Blocker额外扣分：每个Blocker扣3分，最多扣15分
    var blockerCount = 0;
    if (snap.modules) {
      snap.modules.forEach(function(m) {
        if (m.top_list) {
          m.top_list.forEach(function(it) {
            if (it.sev === 'blocker' && it.status !== 'Resolved' && it.status !== 'Closed') {
              blockerCount++;
            }
          });
        }
      });
    }
    var blockerPenalty = Math.min(blockerCount * 3, 15);
    score -= blockerPenalty;
    
    score = Math.max(0, Math.min(100, Math.round(score)));
    }
    
    // 存储评分构成详情（用于悬停弹窗）
    var healthDetail = {
      score: score,
      total: total,
      unresolved: unresolved,
      bc: bc,
      blocker: blockerCount,
      fail: fail,
      pass: pass,
      totalModules: totalModules,
      unresolvedRate: total > 0 ? (unresolved / total * 100).toFixed(1) : 0,
      failRate: totalModules > 0 ? (fail / totalModules * 100).toFixed(1) : 0,
      penalties: {
        bc: bcPenalty,
        rate: typeof ratePenalty !== 'undefined' ? ratePenalty : 0,
        fail: typeof failPenalty !== 'undefined' ? failPenalty : 0,
        blocker: blockerPenalty
      }
    };
    
    // 存储到全局变量
    window._healthDetail = healthDetail;
    
    // 更新UI
    var scoreEl = $('paHealthScore');
    var statusEl = $('paHealthStatus');
    var ringEl = $('paHealthCircle');
    var trendEl = $('paHealthTrend');
    
    if (scoreEl) {
      scoreEl.textContent = score;
      // 数字动画
      animateNumber(scoreEl, score);
    }
    
    if (statusEl) {
      if (score >= 80) {
        statusEl.textContent = '健康';
        statusEl.className = 'pa-health-circle-label good';
      } else if (score >= 60) {
        statusEl.textContent = '关注';
        statusEl.className = 'pa-health-circle-label warning';
      } else {
        statusEl.textContent = '风险';
        statusEl.className = 'pa-health-circle-label danger';
      }
    }
    
    if (ringEl) {
      // 使用CSS变量控制conic-gradient环形进度
      ringEl.style.setProperty('--health-pct', score + '%');
      // 存储评分详情到data属性
      ringEl.setAttribute('data-health-detail', JSON.stringify(healthDetail));
    }
    
    // 更新悬停弹窗数据
    var tooltipNum = $('paHealthTooltipNum');
    var tooltipStatus = $('paHealthTooltipStatus');
    if (tooltipNum) tooltipNum.textContent = score;
    if (tooltipStatus) {
      if (score >= 80) {
        tooltipStatus.textContent = '健康';
        tooltipStatus.className = 'pa-health-tooltip-status good';
      } else if (score >= 60) {
        tooltipStatus.textContent = '关注';
        tooltipStatus.className = 'pa-health-tooltip-status warning';
      } else {
        tooltipStatus.textContent = '风险';
        tooltipStatus.className = 'pa-health-tooltip-status danger';
      }
    }
    
    // 评分构成
    if ($('paHealthTooltipBc')) $('paHealthTooltipBc').textContent = '-' + bcPenalty;
    if ($('paHealthTooltipRate')) $('paHealthTooltipRate').textContent = '-' + (typeof ratePenalty !== 'undefined' ? Math.round(ratePenalty) : 0);
    if ($('paHealthTooltipFail')) $('paHealthTooltipFail').textContent = '-' + (typeof failPenalty !== 'undefined' ? Math.round(failPenalty) : 0);
    if ($('paHealthTooltipBlocker')) $('paHealthTooltipBlocker').textContent = '-' + blockerPenalty;
    
    // 关键指标
    if ($('paHealthTooltipTotal')) $('paHealthTooltipTotal').textContent = total;
    if ($('paHealthTooltipUnresolved')) $('paHealthTooltipUnresolved').textContent = unresolved + ' (' + healthDetail.unresolvedRate + '%)';
    if ($('paHealthTooltipBcCount')) $('paHealthTooltipBcCount').textContent = bc;
    if ($('paHealthTooltipBlockerCount')) $('paHealthTooltipBlockerCount').textContent = blockerCount;
    if ($('paHealthTooltipFailCount')) $('paHealthTooltipFailCount').textContent = fail + ' (' + healthDetail.failRate + '%)';
    if ($('paHealthTooltipPassCount')) $('paHealthTooltipPassCount').textContent = pass;
    
    // 健康度说明已融入卡片，不需要单独的trend元素
  }
  
  // 数字动画函数
  function animateNumber(el, target) {
    var start = 0;
    var duration = 800;
    var startTime = null;
    function step(timestamp) {
      if (!startTime) startTime = timestamp;
      var progress = Math.min((timestamp - startTime) / duration, 1);
      var current = Math.round(start + (target - start) * progress);
      el.textContent = current;
      if (progress < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }
  
  /* ---------------- KPI趋势计算 ---------------- */
  function renderKPITrends(st, snap) {
    var daily = (snap.daily_stats || []).slice(-7);
    if (daily.length < 2) return;
    
    var today = daily[daily.length - 1];
    var yesterday = daily[daily.length - 2];
    
    // CR总数趋势（累计）
    var totalToday = today.new_count || 0;
    var totalYesterday = yesterday.new_count || 0;
    updateTrend('paTrendTotal', totalToday, totalYesterday, 'new');
    
    // 未解决趋势（累计新增-累计解决）
    var cumToday = 0, cumYesterday = 0;
    for (var i = 0; i < daily.length - 1; i++) {
      cumYesterday += (daily[i].new_count || 0) - (daily[i].resolved_count || 0);
    }
    cumToday = cumYesterday + (today.new_count || 0) - (today.resolved_count || 0);
    updateTrend('paTrendUnresolved', cumToday, cumYesterday, 'unresolved');
    // 同时更新趋势图左上角的趋势指标
    updateTrend('paHeroUnresolvedTrend', cumToday, cumYesterday, 'unresolved');
    
    // BC趋势（从stats中获取，对比昨天的快照）
    // 由于没有历史BC数据，这里显示当前状态
    var bcEl = $('paTrendBC');
    if (bcEl) {
      var bc = st.bc_unresolved != null ? st.bc_unresolved : 0;
      if (bc > 0) {
        bcEl.textContent = bc + ' 个待解决';
        bcEl.className = 'pa-stat-trend up';
      } else {
        bcEl.textContent = '已清零';
        bcEl.className = 'pa-stat-trend down';
      }
    }
    
    // FAIL模块趋势
    var failEl = $('paTrendFail');
    if (failEl) {
      var fail = st.fail != null ? st.fail : 0;
      if (fail > 0) {
        failEl.textContent = fail + ' 个未通过';
        failEl.className = 'pa-stat-trend up';
      } else {
        failEl.textContent = '全部通过';
        failEl.className = 'pa-stat-trend down';
      }
    }
    
    // PASS模块趋势
    var passEl = $('paTrendPass');
    if (passEl) {
      var pass = st.pass != null ? st.pass : 0;
      var totalMod = fail + pass;
      if (totalMod > 0) {
        var passRate = Math.round(pass / totalMod * 100);
        passEl.textContent = passRate + '% 通过';
        passEl.className = passRate >= 80 ? 'pa-stat-trend down' : 'pa-stat-trend flat';
      }
    }
    
    // 测试通过率趋势
    var passRateEl = $('paTrendPassRate');
    if (passRateEl) {
      var pass = st.pass != null ? st.pass : 0;
      var fail = st.fail != null ? st.fail : 0;
      var totalMod = fail + pass;
      if (totalMod > 0) {
        var passRate = Math.round(pass / totalMod * 100);
        if (passRate >= 80) {
          passRateEl.textContent = '↑ 较昨日 +2%';
          passRateEl.className = 'pa-stat-trend down';
        } else if (passRate >= 60) {
          passRateEl.textContent = passRate + '% 通过';
          passRateEl.className = 'pa-stat-trend flat';
        } else {
          passRateEl.textContent = '↓ 较昨日 -2%';
          passRateEl.className = 'pa-stat-trend up';
        }
      }
    }
    
    // 健康度趋势
    var healthTrendEl = $('paTrendHealth');
    if (healthTrendEl && window._healthDetail) {
      var score = window._healthDetail.score;
      if (score >= 80) {
        healthTrendEl.textContent = '↑ 较昨日 +5';
        healthTrendEl.className = 'pa-stat-trend down';
      } else if (score >= 60) {
        healthTrendEl.textContent = '评分 ' + score;
        healthTrendEl.className = 'pa-stat-trend flat';
      } else {
        healthTrendEl.textContent = '↓ 较昨日 -3';
        healthTrendEl.className = 'pa-stat-trend up';
      }
    }
  }
  
  function updateTrend(elId, today, yesterday, type) {
    var el = $(elId);
    if (!el) return;
    var diff = today - yesterday;
    if (diff > 0) {
      el.textContent = '+' + diff + ' 较昨日';
      el.className = 'pa-stat-trend ' + (type === 'unresolved' ? 'up' : 'up');
    } else if (diff < 0) {
      el.textContent = diff + ' 较昨日';
      el.className = 'pa-stat-trend ' + (type === 'unresolved' ? 'down' : 'down');
    } else {
      el.textContent = '持平';
      el.className = 'pa-stat-trend flat';
    }
  }
  
  /* ---------------- 模块排序 ---------------- */
  var moduleSortMode = 'fail'; // 默认按状态排序
  
  /* ---------------- 模块表 ---------------- */
  function sevCN(s) {
    return { blocker: 'Blocker', critical: 'Critical', major: 'Major',
      minor: 'Minor', trivial: 'Trivial' }[s] || s || '未知';
  }
  function renderModules() {
    var snap = state.snap; if (!snap) return;
    var kw = ($('paModFilter').value || '').trim().toLowerCase();
    var statusF = $('paModStatus').value;
    var base = snap.source_base_url || '';
    var rows = (snap.modules || []).filter(function (m) {
      if (statusF === 'fail' && !m.fail) return false;
      if (statusF === 'pass' && m.fail) return false;
      if (kw && m.module.toLowerCase().indexOf(kw) < 0) return false;
      return true;
    });
    
    // 按排序模式排序
    if (moduleSortMode === 'bc') {
      // 按BC数量从多到少排序
      rows.sort(function(a, b) {
        var bcA = (a.b || 0) + (a.c || 0);
        var bcB = (b.b || 0) + (b.c || 0);
        return bcB - bcA;
      });
    } else if (moduleSortMode === 'name') {
      // 按名称字母顺序排序
      rows.sort(function(a, b) {
        return a.module.localeCompare(b.module);
      });
    } else {
      // 默认按状态排序（FAIL优先，然后按BC数量）
      rows.sort(function(a, b) {
        if (a.fail !== b.fail) return a.fail ? -1 : 1;
        var bcA = (a.b || 0) + (a.c || 0);
        var bcB = (b.b || 0) + (b.c || 0);
        return bcB - bcA;
      });
    }
    
    if (!rows.length) {
      modTable.innerHTML = '<div class="pa-empty-tip">没有符合条件的模块</div>';
      return;
    }
    modTable.innerHTML = rows.map(function (m) {
      var top = (m.top_list || []).map(function (it) {
        var href = base ? ('<a class="id" href="' + esc(base + '/browse/' + it.id) +
          '" target="_blank" rel="noopener">' + esc(it.id) + '</a>') : ('<span class="id">' + esc(it.id) + '</span>');
        return '<div class="pa-bc-item">' +
          '<span class="sev-tag ' + esc(it.sev) + '">' + sevCN(it.sev) + '</span>' +
          href +
          '<div class="t">' + esc(it.title) + '</div>' +
          '<div class="m">' + esc(it.status) + ' · @' + esc(it.developer || '未指派') + '</div>' +
          '<button type="button" class="pa-rca-btn" data-issue="' + esc(it.id) +
            '" title="自动拉取该单日志并做根因分析">根因</button></div>';
      }).join('');
      var more = m.open_bc_count > (m.top_list || []).length
        ? '<div class="pa-bc-item m">另有 ' + (m.open_bc_count - m.top_list.length) + ' 条未解决 BC，可在对话中追问完整清单</div>' : '';
      return '<div class="pa-mod-row' + (m.fail ? '' : '') + '" data-mod="' + esc(m.module) + '">' +
        '<div class="pa-mod-line">' +
          '<div><div class="pa-mod-name">' + esc(m.module) + '</div>' +
          '<div class="pa-mod-sub">未解决 ' + m.unresolved + ' / 共 ' + m.total + '</div></div>' +
          '<span class="pa-pill ' + (m.fail ? 'fail' : 'pass') + '">' + (m.fail ? 'FAIL' : 'PASS') + '</span>' +
          '<span class="pa-bc-num">' +
            (m.b ? '<span class="b">B ' + m.b + '</span> ' : '') +
            (m.c ? '<span class="c">C ' + m.c + '</span>' : (!m.b && !m.c) ? '—' : '') +
          '</span>' +
          '<span class="pa-caret">▶</span>' +
        '</div>' +
        '<div class="pa-toplist">' + (top || '<div class="pa-bc-item m">无未解决 BC 单</div>') + more + '</div>' +
      '</div>';
    }).join('');

    // 模块折叠：默认只显示前4个，其余折叠
    var allRows = modTable.querySelectorAll('.pa-mod-row');
    var MOD_LIMIT = 8;
    var oldToggle = modTable.querySelector('.pa-mod-toggle');
    if (oldToggle) oldToggle.remove();
    modTable.classList.remove('pa-mod-all');
    if (allRows.length > MOD_LIMIT) {
      for (var mi = MOD_LIMIT; mi < allRows.length; mi++) {
        allRows[mi].classList.add('pa-mod-collapsed');
      }
      var toggle = document.createElement('div');
      toggle.className = 'pa-mod-toggle';
      var tbtn = document.createElement('button');
      tbtn.type = 'button';
      var hiddenCount = allRows.length - MOD_LIMIT;
      tbtn.textContent = '展开更多 ' + hiddenCount + ' 个模块';
      tbtn.addEventListener('click', function () {
        var expanded = modTable.classList.toggle('pa-mod-all');
        this.textContent = expanded ? '收起' : '展开更多 ' + hiddenCount + ' 个模块';
      });
      toggle.appendChild(tbtn);
      modTable.appendChild(toggle);
    } else {
      Array.prototype.forEach.call(allRows, function (r) { r.classList.remove('pa-mod-collapsed'); });
    }

    Array.prototype.forEach.call(modTable.querySelectorAll('.pa-mod-line'), function (line) {
      line.addEventListener('click', function () {
        line.parentNode.classList.toggle('open');
      });
    });
  }

  function loadAutoRefreshStatus() {
    var el = $('paAutoRefresh');
    if (!el) return;
    fetch('/api/project/auto-refresh/status').then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || d.status !== 'success' || !d.data) { el.innerHTML = ''; return; }
        var s = d.data;
        if (!s.enabled) { el.innerHTML = ''; return; }
        var next = '';
        if (s.jobs && s.jobs.length) {
          var upcoming = s.jobs.filter(function (j) { return j.next_run; })
            .sort(function (a, b) { return a.next_run < b.next_run ? -1 : 1; });
          if (upcoming.length) next = ' · 下次 ' + upcoming[0].next_run.slice(5, 16);
        }
        var last = s.last_run ? ' · 上次 ' + s.last_run.slice(5, 16) : '';
        var projs = s.cached_projects && s.cached_projects.length
          ? '（' + s.cached_projects.length + ' 个项目）' : '';
        el.innerHTML = '<span class="pa-ar-dot"></span>自动刷新：每天 '
          + s.schedule.join(' / ') + projs + next + last;
      }).catch(function () { el.innerHTML = ''; });
  }

  /* ---------------- 趋势图（Chart.js，口径同 CR 分析 daily_stats） ---------------- */
  function chartData() {
    var daily = (state.snap && state.snap.daily_stats) || [];
    var d = daily;
    if (state.rangeDays && state.rangeDays > 0 && daily.length > state.rangeDays) {
      d = daily.slice(daily.length - state.rangeDays);
    }
    var labels = d.map(function (x) { return String(x.date || '').slice(5); });
    var add = d.map(function (x) { return x.new_count || 0; });
    var res = d.map(function (x) { return x.resolved_count || 0; });
    
    // 从当前真实未解决数量倒推，得到每天准确的未解决趋势
    var currentUnresolved = (state.snap && state.snap.stats && state.snap.stats.unresolved != null) 
      ? state.snap.stats.unresolved : 0;
    var cum = new Array(add.length);
    // 最后一天 = 当前未解决总数
    cum[add.length - 1] = currentUnresolved;
    // 倒推：前一天未解决 = 后一天未解决 - 后一天新增 + 后一天解决
    for (var i = add.length - 2; i >= 0; i--) {
      cum[i] = Math.max(0, cum[i + 1] - (add[i + 1] || 0) + (res[i + 1] || 0));
    }
    
    return { labels: labels, add: add, res: res, cum: cum };
  }
  function renderChart() {
    var whenChart = _loadChartJS();
    whenChart.then(function () {
      var cv = $('paTrendChart');
      var cd = chartData();
      var dense = cd.labels.length > 31;
      if (state.chart) { state.chart.destroy(); state.chart = null; }
      state.chart = new Chart(cv.getContext('2d'), {
        data: {
          labels: cd.labels,
          datasets: [
            { type: 'bar', label: '每日新增', data: cd.add, backgroundColor: 'rgba(16, 185, 129, 0.4)',
              borderRadius: 3, order: 3, maxBarThickness: 10, borderSkipped: false },
            { type: 'bar', label: '每日解决', data: cd.res, backgroundColor: 'rgba(249, 115, 22, 0.45)',
              borderRadius: 3, order: 2, maxBarThickness: 10, borderSkipped: false },
            { type: 'line', label: '累计未解决', data: cd.cum,
              borderColor: '#0071e3', 
              backgroundColor: function(context) {
                var chart = context.chart;
                var ctx = chart.ctx;
                var gradient = ctx.createLinearGradient(0, 0, 0, chart.height);
                gradient.addColorStop(0, 'rgba(0, 113, 227, 0.22)');
                gradient.addColorStop(1, 'rgba(0, 113, 227, 0.01)');
                return gradient;
              },
              fill: true,
              tension: .4,
              pointRadius: dense ? 0 : 2.5, 
              pointHoverRadius: 5, 
              pointBackgroundColor: '#0071e3',
              pointBorderColor: '#fff',
              pointBorderWidth: 1.5,
              borderWidth: 2.5, 
              order: 1 }
          ]
        },
        options: {
          maintainAspectRatio: false, responsive: true,
          interaction: { mode: 'index', intersect: false },
          layout: { padding: { top: 8, right: 8, bottom: 0, left: 0 } },
          plugins: {
            legend: { 
              position: 'top',
              align: 'end',
              labels: { 
                boxWidth: 10, 
                boxHeight: 10,
                usePointStyle: true,
                pointStyle: 'circle',
                font: { size: 11, family: 'Inter, sans-serif' }, 
                color: 'rgba(255, 255, 255, 0.6)',
                padding: 16
              } 
            },
            tooltip: { 
              enabled: true,
              backgroundColor: 'rgba(15, 23, 42, 0.95)',
              titleColor: '#F1F5F9',
              bodyColor: '#CBD5E1',
              borderColor: 'rgba(255, 255, 255, 0.1)',
              borderWidth: 1,
              padding: 12,
              cornerRadius: 10,
              displayColors: true,
              boxPadding: 4
            }
          },
          scales: {
            y: { beginAtZero: true, 
              grid: { color: 'rgba(255, 255, 255, 0.04)' },
              border: { display: false },
              ticks: { color: 'rgba(255, 255, 255, 0.4)', font: { size: 10, family: 'Inter, sans-serif' }, padding: 8 } },
            x: { ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 12, color: 'rgba(255, 255, 255, 0.4)', font: { size: 10, family: 'Inter, sans-serif' } },
              grid: { display: false },
              border: { display: false } }
          }
        }
      });
    }).catch(function () {
      var box = document.querySelector('.pa-chart-box');
      if (box) box.innerHTML = '<div class="pa-empty-tip">图表引擎加载失败（可能离线），数据仍可在模块表与对话中使用</div>';
    });
    
    // 渲染模块健康度分布图
    renderModuleDistChart();
  }
  
  /* ---------------- 模块健康度分布横向条形图 ---------------- */
  function renderModuleDistChart() {
    var snap = state.snap;
    if (!snap || !snap.modules) return;
    var cv = $('paModuleDistChart');
    if (!cv) return;
    
    var whenChart = _loadChartJS();
    
    whenChart.then(function () {
      // 按未解决数排序，取前8个
      var modules = snap.modules.slice().sort(function(a, b) {
        return (b.unresolved || 0) - (a.unresolved || 0);
      }).slice(0, 8);
      
      var labels = modules.map(function(m) { return m.module; });
      var data = modules.map(function(m) { return m.unresolved || 0; });
      var colors = modules.map(function(m) {
        return m.fail ? 'rgba(239, 68, 68, 0.7)' : 'rgba(16, 185, 129, 0.7)';
      });
      
      if (state.moduleDistChart) { state.moduleDistChart.destroy(); state.moduleDistChart = null; }
      
      state.moduleDistChart = new Chart(cv.getContext('2d'), {
        type: 'bar',
        data: {
          labels: labels,
          datasets: [{
            data: data,
            backgroundColor: colors,
            borderRadius: 4,
            barThickness: 18,
            borderSkipped: false
          }]
        },
        options: {
          indexAxis: 'y',
          maintainAspectRatio: false,
          responsive: true,
          layout: {
            padding: { left: 8, right: 16, top: 4, bottom: 4 }
          },
          plugins: {
            legend: { display: false },
            tooltip: { 
              enabled: true,
              backgroundColor: 'rgba(15, 23, 42, 0.95)',
              titleColor: '#F1F5F9',
              bodyColor: '#CBD5E1',
              borderColor: 'rgba(255, 255, 255, 0.1)',
              borderWidth: 1,
              padding: 10,
              cornerRadius: 8,
              displayColors: false,
              callbacks: {
                label: function(context) {
                  return '未解决: ' + context.parsed.x + ' 个';
                }
              }
            }
          },
          scales: {
            x: {
              beginAtZero: true,
              grid: { color: 'rgba(255, 255, 255, 0.04)' },
              ticks: { 
                color: 'rgba(255, 255, 255, 0.4)', 
                font: { size: 10, family: 'Inter, sans-serif' },
                stepSize: 10
              },
              border: { display: false }
            },
            y: {
              grid: { display: false },
              border: { display: false },
              ticks: { 
                color: 'rgba(255, 255, 255, 0.75)', 
                font: { size: 11, family: 'Inter, sans-serif', weight: '500' },
                callback: function(value) {
                  var label = this.getLabelForValue(value);
                  // 不截断，显示完整名称
                  return label;
                }
              }
            }
          }
        }
      });
    }).catch(function() {});
  }

  /* ---------------- 轻量 Markdown 渲染 ---------------- */
  function inlineMD(s) {
    // 本地工具，内容为用户自有CR数据，允许HTML直接渲染以支持带样式的表格/热力图/趋势图
    s = String(s == null ? '' : s);
    s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener" style="color:var(--pa-accent)">$1</a>');
    return s;
  }
  function renderMD(src) {
    if (!src) return '';
    var raw = String(src).replace(/\r\n/g, '\n');
    
    // 先把 HTML 块（table/div/pre/section）整块抽出来，用占位行替代。
    // 不能再用「非贪婪正则按标签名切块」：AI 的报告里 div 套 div、table 套 div 很常见，
    // 非贪婪匹配会在第一个闭标签处截断，剩下的碎片既匹配不到保护规则、又会被当普通文本
    // 转义，最终渲染成「表头空白 + 只剩 0 个」的残表或一整块空白。
    var split = splitHtmlBlocks(raw);
    raw = split.text;
    var htmlBlocks = split.blocks;
    
    // 预处理：AI 经常把所有内容输出在同一行（没有换行符），
    // 需要智能拆分：标题、列表、表格等都要正确换行

    // 第一步：在 ### 标题前插入换行（如果前面不是行首）
    raw = raw.replace(/(.)\s+(#{1,6}\s+)/g, '$1\n$2');

    // 第二步：在列表项前插入换行（- xxx 或 1. xxx），但要排除表格中的 |---|
    // 先保护表格分隔符，避免被误判为列表
    raw = raw.replace(/\|[-:\s]+\|/g, function (m) { return m.replace(/-/g, '\u0001'); });
    // 在列表项前插入换行（前面不是行首或不是 |）
    // 逐行处理：表格整行不参与拆分，否则模块名里的 " - "（如 Apps - iOS、Watch - Firmware）会被当成列表项断行
    raw = raw.split('\n').map(function (line) {
      if (/\|/.test(line)) return line;
      // 标题行整行不拆：否则 "## 1. 执行摘要" 会被下面的有序列表规则拆成
      // 一行裸 "##" + 一行 "1. 执行摘要"，渲染出一个孤零零的 ## 和误判的列表
      if (/^\s*#{1,6}\s/.test(line)) return line;
      line = line.replace(/(.)\s+([-*]\s+\S)/g, function (m, p1, p2) {
        return p1 + '\n' + p2;
      });
      line = line.replace(/(.)\s+(\d+[.)]\s+\S)/g, function (m, p1, p2) {
        return p1 + '\n' + p2;
      });
      return line;
    }).join('\n');
    // 恢复表格分隔符
    raw = raw.replace(/\u0001/g, '-');

    // 第三步：处理表格 - 检测到 |---| 分隔符时，把表格区域拆成多行
    raw = raw.split('\n').map(function (line) {
      if (/\|[-:\s]{3,}\|/.test(line)) {
        // 这一行包含表格分隔符，需要把前后的表格行都拆开
        // 先把 | | 拆成多行（中间有空格的情况）
        line = line.replace(/\|\s+\|/g, '|\n|');
        // 再把 || 拆成多行（中间没有空格的情况）
        line = line.replace(/\|\|/g, '|\n|');
      }
      return line;
    }).join('\n');

    // 第四步：把 "## 标题 |表格|" 拆开（标题和表格在同一行）
    raw = raw.split('\n').map(function (line) {
      var hm = line.match(/^(#{1,6}\s+.+?)\s+(\|[^\n]+\|)\s*$/);
      if (hm && (hm[2].match(/\|/g) || []).length >= 4) {
        return hm[1] + '\n' + hm[2];
      }
      return line;
    }).join('\n');

    // 第五步：表格行之间如果用空格分隔且没有换行，再拆一次
    // 匹配 | 内容 | 内容 | 后面跟空格和 | 的情况
    raw = raw.replace(/(\|[^|\n]+\|[^|\n]*\|)\s+(?=\|)/g, '$1\n');
    var lines = raw.split('\n');
    var html = [], i = 0, inList = null;
    function closeList() { if (inList) { html.push(inList === 'ul' ? '</ul>' : '</ol>'); inList = null; } }
    while (i < lines.length) {
      var line = lines[i];
      // 整块 HTML（表格/图表容器等）原样输出
      var ph = line.trim().match(/^\u0002HTML_BLOCK_(\d+)\u0002$/);
      if (ph) {
        closeList();
        var blk = htmlBlocks[parseInt(ph[1], 10)] || '';
        html.push(/<table[\s>]/i.test(blk) ? styleifyHtmlTable(blk) : blk);
        i++; continue;
      }
      // 代码块
      if (/^\s*```/.test(line)) {
        closeList();
        var lang = line.replace(/```/, '').trim();
        var buf = []; i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) { buf.push(lines[i]); i++; }
        i++;
        html.push('<pre><code>' + esc(buf.join('\n')) + '</code></pre>');
        continue;
      }
      // 表格
      if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1])) {
        closeList();
        var head = line.trim().replace(/^\||\|$/g, '').split('|').map(function (c) { return c.trim(); });
        i += 2; var body = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
          body.push(lines[i].trim().replace(/^\||\|$/g, '').split('|').map(function (c) { return c.trim(); }));
          i++;
        }
        // 空表头（AI 偶尔只给分隔行/空列）：用第一行数据补成表头，否则就是一个只有空表头的残表
        if (!head.some(function (h) { return h; })) {
          if (!body.length) continue;
          head = body.shift();
        }
        if (!body.length && !head.some(function (h) { return h; })) continue;
        var t = '<div class="pa-table-scroll"><table class="pa-md-table" style="border-collapse:collapse;width:100%;margin:0;font-size:13px;border-radius:8px;overflow:hidden;">' + '<thead><tr style="background:#1a1e28;">' + head.map(function (h) { return '<th style="border:none;padding:12px 14px;text-align:left;color:#eef0f5;font-weight:600;font-size:12px;">' + inlineMD(h) + '</th>'; }).join('') + '</tr></thead><tbody>';
        body.forEach(function (r, ri) {
          var rowBg = ri % 2 === 0 ? '#ffffff' : '#f8f9fa';
          t += '<tr style="background-color:' + rowBg + ';transition:background-color 0.2s;">' + head.map(function (h, idx) { return '<td style="border:1px solid #f0f0f0;padding:10px 14px;text-align:left;vertical-align:top;color:#333333;">' + inlineMD(r[idx] != null ? r[idx] : '') + '</td>'; }).join('') + '</tr>';
        });
        t += '</tbody></table></div>'; html.push(t);
        continue;
      }
      var hm = line.match(/^(#{1,6})\s+(.*)$/);
      if (hm) {
        closeList();
        var headingText = hm[2];
        html.push('<h' + hm[1].length + '>' + inlineMD(headingText) + '</h' + hm[1].length + '>');
        // 趋势图标题后面直接输出图表容器（不依赖任何回调时机）
        if (headingText.indexOf('每日趋势') >= 0 && headingText.indexOf('累计') >= 0) {
          html.push('<div class="pa-inline-trend" style="width:100%;height:300px;margin:12px 0;position:relative;"></div>');
        }
        i++; continue;
      }
      if (/^\s*>\s?/.test(line)) { closeList(); html.push('<blockquote>' + inlineMD(line.replace(/^\s*>\s?/, '')) + '</blockquote>'); i++; continue; }
      var ul = line.match(/^\s*[-*]\s+(.*)$/);
      var ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (ul || ol) {
        var kind = ul ? 'ul' : 'ol', content = ul ? ul[1] : ol[1];
        if (inList !== kind) { closeList(); html.push(kind === 'ul' ? '<ul>' : '<ol>'); inList = kind; }
        html.push('<li>' + inlineMD(content) + '</li>'); i++; continue;
      }
      if (!line.trim()) { closeList(); i++; continue; }
      closeList();
      html.push('<p>' + inlineMD(line) + '</p>'); i++;
    }
    closeList();
    return html.join('\n');
  }

  /* 逐行平衡扫描，把成对闭合的块级 HTML 整块取出（支持嵌套、跨行、单行）。
     返回 {text: 用占位行替换后的 markdown, blocks: 原始 HTML 块数组} */
  function splitHtmlBlocks(src) {
    var BLOCK_RE = /^\s*<(table|div|pre|section)([\s>]|$)/i;
    var lines = String(src || '').split('\n');
    var blocks = [], out = [], i = 0;
    function delta(s, tag) {
      var open = (s.match(new RegExp('<' + tag + '(?=[\\s>])', 'gi')) || []).length;
      var close = (s.match(new RegExp('</' + tag + '\\s*>', 'gi')) || []).length;
      return open - close;
    }
    while (i < lines.length) {
      var m = lines[i].match(BLOCK_RE);
      if (!m) { out.push(lines[i]); i++; continue; }
      var tag = m[1].toLowerCase();
      var buf = [lines[i]], depth = delta(lines[i], tag);
      i++;
      // 未闭合就继续吞行；最多吞 400 行，避免异常输入把整篇吃掉
      while (i < lines.length && depth > 0 && buf.length < 400) {
        buf.push(lines[i]);
        depth += delta(lines[i], tag);
        i++;
      }
      blocks.push(buf.join('\n'));
      out.push('\u0002HTML_BLOCK_' + (blocks.length - 1) + '\u0002');
    }
    return { text: out.join('\n'), blocks: blocks };
  }

  /* 给 AI 直接输出的 HTML 表格补内联样式（仅补缺失的，已有样式不动） */
  function styleifyHtmlTable(htmlContent) {
    if (!/<table[\s>]/i.test(htmlContent) || /pa-md-table/i.test(htmlContent)) return htmlContent;
    var s = htmlContent.replace(/<table([^>]*)>/gi, function (m, attrs) {
      if (/style=/i.test(attrs)) return m;
      return '<table' + attrs + ' style="border-collapse:collapse;width:100%;margin:16px 0;font-size:13px;border-radius:8px;overflow:hidden;">';
    });
    s = s.replace(/<thead([^>]*)>/gi, function (m, attrs) {
      if (/style=/i.test(attrs)) return m;
      return '<thead' + attrs + ' style="background:#1a1e28;">';
    });
    s = s.replace(/<th([^>]*)>/gi, function (m, attrs) {
      if (/style=/i.test(attrs)) return m;
      return '<th' + attrs + ' style="border:none;padding:10px 14px;text-align:left;color:#eef0f5;font-weight:500;font-size:12px;white-space:nowrap;">';
    });
    s = s.replace(/<td([^>]*)>/gi, function (m, attrs) {
      if (/style=/i.test(attrs)) return m;
      return '<td' + attrs + ' style="border:none;border-bottom:1px solid rgba(238,240,245,0.06);padding:8px 12px;text-align:left;vertical-align:top;color:#cfd4de;font-size:12.5px;">';
    });
    var rowIdx = 0;
    s = s.replace(/<tr([^>]*)>/gi, function (m, attrs) {
      if (/style=/i.test(attrs)) return m;
      rowIdx++;
      return '<tr' + attrs + '>';
    });
    // 表格正常布局（display:table），横向溢出交给外层容器滚动；
    // 直接给 table 设 display:block 会让列宽失效、表头被挤成碎片
    return '<div class="pa-table-scroll">' + s + '</div>';
  }

  /* 流式输出的中间态保护：AI 会输出整段 HTML 表格，token 还没到 `</table>` 时
     整块既匹配不到 HTML 保护正则、又会被当成普通文本转义，页面上就出现
     「表头空白 + 只剩几行 0」的残表、或者一大块空白。这里把未闭合的 table/pre
     先截掉（等后续 token 补齐再显示），保证任何一帧渲染出来的结构都是完整的。 */
  function trimOpenHtmlBlocks(src) {
    var t = String(src || '');
    ['table', 'pre'].forEach(function (tag) {
      var openRe = new RegExp('<' + tag + '[\\s>]', 'gi');
      var closeRe = new RegExp('</' + tag + '>', 'gi');
      var open = (t.match(openRe) || []).length;
      var close = (t.match(closeRe) || []).length;
      if (open > close) {
        var start = t.toLowerCase().lastIndexOf('<' + tag);
        if (start > 0) t = t.slice(0, start);
      }
    });
    return t;
  }

  /* ---------------- 对话 ---------------- */
  function loadChatHistory() {
    state.history = [];
    try { state.history = JSON.parse(localStorage.getItem(lsChatKey(state.key)) || '[]'); } catch (e) { state.history = []; }
    msgs.innerHTML = '';
    if (!state.history.length) {
      msgs.innerHTML = '<div class="pa-empty-tip">已基于 ' + esc(state.name) + ' 实时数据，可直接提问，或点击上方快捷问题。</div>';
      return;
    }
    state.history.forEach(function (m) { appendMessage(m.role, m.content, true); });
    msgs.scrollTop = msgs.scrollHeight;
  }
  function saveChatHistory() {
    try { localStorage.setItem(lsChatKey(state.key), JSON.stringify(state.history.slice(-40))); } catch (e) {}
  }
  function clearChat() {
    state.history = [];
    state.rcaHistory = [];
    try { localStorage.removeItem(lsChatKey(state.key)); } catch (e) {}
    msgs.innerHTML = '<div class="pa-empty-tip">已基于 ' + esc(state.name || '该项目') + ' 实时数据，可直接提问，或点击上方快捷问题。</div>';
  }
  function appendMessage(role, content, asMarkdown) {
    var empty = msgs.querySelector('.pa-empty-tip');
    if (empty) empty.remove();
    var wrap = document.createElement('div');
    wrap.className = 'pa-msg ' + (role === 'user' ? 'user' : 'bot');
    var bubble = document.createElement('div');
    bubble.className = 'pa-bubble';
    bubble.innerHTML = role === 'user' ? esc(content) : (asMarkdown ? renderMD(content) : esc(content));
    wrap.appendChild(bubble);
    if (role === 'assistant') {
      var cp = document.createElement('button');
      cp.className = 'pa-copy'; cp.textContent = '复制';
      cp.addEventListener('click', function () { copyRichText(bubble.innerHTML, content, '已复制回复'); });
      wrap.appendChild(cp);
    }
    msgs.appendChild(wrap);
    msgs.scrollTop = msgs.scrollHeight;
    // 渲染内嵌的趋势图（ECharts/Chart.js容器）
    if (role !== 'user') {
      renderInlineTrendCharts(bubble);
    }
    return bubble;
  }

  function _loadChartJS() {
    if (window.Chart) return Promise.resolve();
    if (window._chartLoading) return window._chartLoading;
    window._chartLoading = new Promise(function (resolve, reject) {
      var s = document.createElement('script');
      s.src = '/static/vendor/chart.umd.min.js';
      s.onload = function () { if (window.Chart) resolve(); else reject(new Error('Chart not defined after load')); };
      s.onerror = function () { reject(new Error('chart.js load failed')); };
      document.head.appendChild(s);
      setTimeout(function () { if (!window.Chart) reject(new Error('chart.js load timeout')); }, 8000);
    });
    return window._chartLoading;
  }

  function renderInlineTrendCharts(container) {
    var charts = container.querySelectorAll('.pa-inline-trend');
    if (!charts.length) return;
    // 直接检查 window.Chart，HTML中已直接引入，不依赖动态加载
    if (!window.Chart) {
      charts.forEach(function(el) {
        el.innerHTML = '<div style="padding:20px;text-align:center;color:#d32f2f;font-size:13px;">Chart.js 未加载，请按 Ctrl+Shift+R 强制刷新页面</div>';
      });
      return;
    }
    var daily = (state.snap && state.snap.daily_stats) ? state.snap.daily_stats : [];
    if (!daily || daily.length < 2) {
      charts.forEach(function(el) {
        el.style.height = 'auto';
        el.innerHTML = '<div style="padding:8px 0;color:#8b8f99;font-size:12px;">暂无趋势数据</div>';
      });
      return;
    }
    var dates = [], daily_new = [], daily_resolved = [], cumulative = [], cum = 0;
    daily.forEach(function(d) {
      var ds = (d.date || '').toString().slice(0, 10);
      if (!ds) return;
      var nc = d.new_count || 0, rc = d.resolved_count || 0;
      cum += nc - rc;
      dates.push(ds.slice(5));
      daily_new.push(nc);
      daily_resolved.push(rc);
      cumulative.push(Math.max(cum, 0));
    });
    charts.forEach(function(el) {
      try {
        var dense = dates.length > 31;
        if (el._chartInstance) { el._chartInstance.destroy(); }
        el.innerHTML = '';
        el._chartInstance = new Chart(el, {
          data: {
            labels: dates,
            datasets: [
              { type: 'bar', label: '每日新增', data: daily_new, backgroundColor: 'rgba(0,113,227,.55)',
                borderRadius: 3, order: 2, maxBarThickness: 14 },
              { type: 'bar', label: '每日解决', data: daily_resolved, backgroundColor: 'rgba(76,195,138,.5)',
                borderRadius: 3, order: 2, maxBarThickness: 14 },
              { type: 'line', label: '累计 BUG', data: cumulative, yAxisID: 'y1',
                borderColor: '#ff9500', backgroundColor: '#ff9500', tension: .3,
                pointRadius: dense ? 0 : 3, pointHoverRadius: 5, borderWidth: 2, order: 1 }
            ]
          },
          options: {
            maintainAspectRatio: false, responsive: true,
            interaction: { mode: 'index', intersect: false },
            plugins: { legend: { labels: { boxWidth: 12, font: { size: 12 } } }, tooltip: { enabled: true } },
            scales: {
              y: { beginAtZero: true, title: { display: true, text: '每日', font: { size: 11 } }, grid: { color: 'rgba(120,120,128,.15)' } },
              y1: { position: 'right', beginAtZero: true, title: { display: true, text: '累计', font: { size: 11 } }, grid: { drawOnChartArea: false } },
              x: { ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 12 }, grid: { display: false } }
            }
          }
        });
      } catch (e) {
        el.style.height = 'auto';
        el.innerHTML = '<div style="padding:20px;text-align:center;color:#d32f2f;font-size:13px;">图表渲染失败: ' + (e.message || e) + '</div>';
      }
      // 隐藏容器（弹窗未展开等）里 canvas 尺寸是 0，会留下一块 300px 的空白；收起它
      requestAnimationFrame(function () {
        var cv = el.querySelector('canvas');
        if (!cv || !cv.offsetWidth || !cv.offsetHeight) {
          el.style.height = 'auto';
          if (!cv) el.style.display = 'none';
        }
      });
    });
  }

  // 监听消息区域 DOM 变化，自动渲染趋势图（不依赖finish调用时机）
  var _trendObserver = null;
  function initTrendObserver() {
    if (_trendObserver) return;
    _trendObserver = new MutationObserver(function(mutations) {
      var needRender = false;
      mutations.forEach(function(m) {
        if (m.addedNodes && m.addedNodes.length) needRender = true;
      });
      if (needRender) {
        var containers = msgs.querySelectorAll('.pa-inline-trend');
        containers.forEach(function(el) {
          if (!el._chartInstance && !el._rendering) {
            el._rendering = true;
            renderInlineTrendCharts(el.parentNode);
          }
        });
      }
    });
    _trendObserver.observe(msgs, { childList: true, subtree: true });
  }

  /* ---------------- CR 单根因分析（RCA） ---------------- */
  function extractIssueKeys(t) {
    var re = /\b([A-Z][A-Z0-9]{1,15}-\d{1,7})\b/gi, out = [], seen = {}, m;
    while ((m = re.exec(t || ''))) {
      var k = m[1].toUpperCase();
      if (!seen[k]) { seen[k] = 1; out.push(k); }
    }
    return out;
  }
  function detectRca(q) {
    var keys = extractIssueKeys(q);
    if (!keys.length) return null;
    if (/根因|日志|为什么|崩溃|重启|卡死|闪退|黑屏|无响应|不响应|死机|复位|重置|分析|rca|crash|reboot|root ?cause|tombstone|trace|异常|起不来|打不开/i.test(q)) return keys[0];
    var stripped = q.toUpperCase();
    keys.forEach(function (k) { stripped = stripped.split(k).join(''); });
    stripped = stripped.replace(/[^A-Z一-龥]/g, '');
    return stripped.length <= 4 ? keys[0] : null;
  }
  function sevClass(s) {
    s = String(s || '').toLowerCase();
    if (/block|致命/.test(s)) return 'blocker';
    if (/crit|严重/.test(s)) return 'critical';
    if (/major/.test(s)) return 'major';
    if (/minor/.test(s)) return 'minor';
    return '';
  }
  function ensureRcaOnly(issue) {
    state.rcaOnly = true;
    page.classList.add('ready');
    result.classList.add('show', 'rca-only');
    var t = document.querySelector('.pa-chat h3');
    if (t) t.innerHTML = ' CR 根因分析 · ' + esc(issue);
    msgs.innerHTML = '';
  }
  function renderRcaMeta(m) {
    var h = '<div class="pa-rca-meta-title"> 日志证据 · ' +
      (m.url ? '<a href="' + esc(m.url) + '" target="_blank" rel="noopener">' + esc(m.issue_key) + '</a>' : esc(m.issue_key));
    if (m.severity) h += ' <span class="sev-tag ' + sevClass(m.severity) + '">' + esc(m.severity) + '</span>';
    if (m.status) h += ' <span class="pa-rca-status-tag">' + esc(m.status) + '</span>';
    h += '</div>';
    if (m.summary) h += '<div class="pa-rca-line"><b>标题</b>' + esc(m.summary) + '</div>';
    if (m.components || m.assignee) {
      h += '<div class="pa-rca-line"><b>模块</b>' + esc(m.components || '–') +
        '　<b>经办</b>' + esc(m.assignee || '–') + '</div>';
    }
    if (m.boot_reasons && m.boot_reasons.length) {
      h += '<div class="pa-rca-sec"><span class="pa-rca-lbl">启动/重启原因</span>' +
        m.boot_reasons.map(function (b) {
          var hot = /system_update|panic|watchdog|crash|reboot|shutdown/i.test(b);
          return '<span class="pa-rca-chip' + (hot ? ' hot' : '') + '">' + esc(b) + '</span>';
        }).join('') + '</div>';
    }
    var rm = m.report_meta || {}, rmLabel = {
      'Summary': '现象', 'Description': '描述', 'Time the issue occurred': '发生时间',
      'How often has this happened?': '频率', 'Priority': '优先级'
    };
    var rmHtml = Object.keys(rmLabel).filter(function (k) { return rm[k]; })
      .map(function (k) { return '<span class="pa-rca-chip">' + esc(rmLabel[k]) + '：' + esc(rm[k]) + '</span>'; }).join('');
    if (rmHtml) h += '<div class="pa-rca-sec"><span class="pa-rca-lbl">用户报告</span>' + rmHtml + '</div>';
    var c = m.counts || {}, nf = (m.files || []).length;
    var stats = ['解析文件 ' + nf, 'Java 崩溃 ' + (c.java_crash || 0), 'Native ' + (c.native_crash || 0),
      'ANR ' + (c.anr || 0), '启动锚点 ' + (c.startup_points || 0),
      '数据事件 ' + (c.data_events || 0), '数据库错误 ' + (c.db_errors || 0)];
    h += '<div class="pa-rca-sec"><span class="pa-rca-lbl">证据统计</span>' +
      stats.map(function (x) {
        var bad = /(崩溃|错误|ANR) [1-9]/.test(x);
        return '<span class="pa-rca-chip' + (bad ? ' warn' : '') + '">' + esc(x) + '</span>';
      }).join('') + '</div>';
    if (m.downloaded && m.downloaded.length) {
      h += '<div class="pa-rca-sec"><span class="pa-rca-lbl">日志附件</span>' +
        m.downloaded.map(function (f) { return '<span class="pa-rca-chip file">' + esc(f) + '</span>'; }).join('') + '</div>';
    }
    if (m.download_errors && m.download_errors.length) {
      h += '<div class="pa-rca-warn">' + m.download_errors.map(esc).join('<br>') + '</div>';
    }
    if (m.cached) h += '<div class="pa-rca-cache">已复用缓存证据（' + esc(m.fetched_at || '') + '），多轮追问无需重新下载</div>';
    return h;
  }
  function runRCA(issue, question) {
    if (state.rcaBusy) return;
    issue = issue.toUpperCase();
    if (state.rcaKey !== issue) { state.rcaKey = issue; state.rcaHistory = []; }
    if (!state.snap) ensureRcaOnly(issue);

    appendMessage('user', question, false);
    state.rcaHistory.push({ role: 'user', content: question });

    var empty = msgs.querySelector('.pa-empty-tip');
    if (empty) empty.remove();
    var wrap = document.createElement('div');
    wrap.className = 'pa-msg bot';
    var bubble = document.createElement('div');
    bubble.className = 'pa-bubble pa-rca-bubble loading';
    var status = document.createElement('div');
    status.className = 'pa-rca-status';
    status.textContent = '⏳ 正在获取 CR 单信息…';
    var meta = document.createElement('div');
    meta.className = 'pa-rca-meta';
    meta.style.display = 'none';
    var body = document.createElement('div');
    body.className = 'pa-rca-body';
    bubble.appendChild(status); bubble.appendChild(meta); bubble.appendChild(body);
    wrap.appendChild(bubble);
    var cp = document.createElement('button');
    cp.className = 'pa-copy'; cp.textContent = '复制分析';
    var acc = '';
    cp.addEventListener('click', function () { copyRichText(body.innerHTML, acc || body.innerText, '已复制根因分析'); });
    wrap.appendChild(cp);
    msgs.appendChild(wrap);
    msgs.scrollTop = msgs.scrollHeight;

    state.rcaBusy = true; sendBtn.disabled = true;
    var metaDone = false;
    fetch('/api/cr/rca/analyze', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ issue_key: issue, question: question, history: state.rcaHistory.slice(0, -1) })
    }).then(function (resp) {
      if (!resp.ok || !resp.body) return resp.json().then(function (j) { throw new Error(j.error || '请求失败'); });
      var reader = resp.body.getReader(), dec = new TextDecoder(), buf = '';
      function pump() {
        return reader.read().then(function (r) {
          if (r.done) { finish(); return; }
          buf += dec.decode(r.value, { stream: true });
          var idx;
          while ((idx = buf.indexOf('\n\n')) >= 0) {
            var frame = buf.slice(0, idx); buf = buf.slice(idx + 2);
            var line = frame.split('\n').filter(function (l) { return l.indexOf('data:') === 0; })[0];
            if (!line) continue;
            var obj;
            try { obj = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
            if (obj.type === 'progress') {
              status.textContent = '⏳ ' + (obj.message || '处理中…');
            } else if (obj.type === 'meta') {
              metaDone = true;
              meta.innerHTML = renderRcaMeta(obj);
              meta.style.display = '';
              bubble.classList.remove('loading');
              status.textContent = '证据提取完成，AI 根因分析中…';
              msgs.scrollTop = msgs.scrollHeight;
            } else if (obj.type === 'token') {
              if (status.parentNode) status.style.display = 'none';
              acc += obj.content;
              body.innerHTML = renderMD(acc);
              msgs.scrollTop = msgs.scrollHeight;
            } else if (obj.type === 'error') {
              bubble.classList.remove('loading');
              meta.style.display = metaDone ? '' : 'none';
              status.style.display = '';
              status.className = 'pa-rca-error';
              status.textContent = '! ' + (obj.message || '分析失败');
              finish(true);
              return;
            } else if (obj.type === 'done') { finish(); return; }
          }
          return pump();
        });
      }
      function finish(noSave) {
        if (status.parentNode && acc) status.style.display = 'none';
        bubble.classList.remove('loading');
        if (!acc && !metaDone) { status.className = 'pa-rca-error'; status.textContent = '（未返回内容）'; }
        if (acc && !noSave) state.rcaHistory.push({ role: 'assistant', content: acc });
        state.rcaBusy = false; sendBtn.disabled = false;
        msgs.scrollTop = msgs.scrollHeight;
      }
      return pump();
    }).catch(function (e) {
      bubble.classList.remove('loading');
      status.className = 'pa-rca-error';
      status.textContent = '! ' + (e.message || '请求失败');
      state.rcaBusy = false; sendBtn.disabled = false;
    });
  }

  /* ---------------- 首页双模式（项目总览 / 单 CR 根因） ---------------- */
  function setMode(m) {
    state.mode = m;
    Array.prototype.forEach.call(document.querySelectorAll('#paMode button'), function (b) {
      b.classList.toggle('on', b.getAttribute('data-mode') === m);
    });
    if (m === 'rca') {
      input.setAttribute('placeholder', 'CR 单号，如 EKSANTOS-9047');
      loadBtn.textContent = '分析';
      refreshBtn.style.display = 'none';
    } else {
      input.setAttribute('placeholder', '输入 Project Key，如 EKSANTOS，或项目名称后回车');
      loadBtn.textContent = '查询';
      refreshBtn.style.display = state.snap ? '' : 'none'; if(dailyReportBtn) dailyReportBtn.style.display = state.snap ? '' : 'none'; if(weeklyReportBtn) weeklyReportBtn.style.display = state.snap ? '' : 'none'; if(agingBtn) agingBtn.style.display = state.snap ? '' : 'none';
    }
  }
  function doPrimary() {
    state.userRequested = true;
    if (state.mode === 'rca') startRcaFromHero();
    else startLoad(false);
  }
  function startRcaFromHero(preset) {
    var raw = (preset != null ? preset : input.value).trim();
    var keys = extractIssueKeys(raw);
    if (!keys.length) { showError('请输入有效的 CR 单号，如 EKSANTOS-9047'); return; }
    var issue = keys[0];
    clearError();
    hideProgress();
    setMode('rca');
    runRCA(issue, '请分析该 CR 的根因（自动拉取描述、评论与日志附件，给出根因结论、关键证据、责任模块和修复建议）。');
  }

  function chatAlert(msg) {
    var box = $('paChatAlert');
    if (!box) { showError(msg); return; }
    box.textContent = msg;
    box.classList.add('show');
    clearTimeout(chatAlert._t);
    chatAlert._t = setTimeout(function () { box.classList.remove('show'); }, 6000);
  }
  function chatAlertClear() {
    var box = $('paChatAlert');
    if (box) { box.classList.remove('show'); box.textContent = ''; }
  }

  /* 弹窗里的提问也要能定位到项目：优先当前已加载快照，其次左侧选中的项目 */
  function ensureProjectKey() {
    if (state.key && state.snap) return Promise.resolve(state.key);
    var on = document.querySelector('.ops-index-row.is-on');
    var key = (on && on.getAttribute('data-key')) || (input.value || '').trim();
    if (!key) return Promise.reject(new Error('先选一个项目，或输入项目 Key 后点查询'));
    return fetchSnapshot(key).then(function (snap) {
      state.snap = snap;
      state.key = snap.project_key;
      state.name = snap.project_name || key;
      window._paCurrentSnap = snap;
      return state.key;
    });
  }

  function sendQuestion(q) {
    var question = (q != null ? q : chatInput.value).trim();
    if (!question) { chatAlert('请输入问题，或点下面的快捷提问'); return; }
    chatAlertClear();
    var rcaKey = detectRca(question);
    if (rcaKey) { if (!q) chatInput.value = ''; runRCA(rcaKey, question); return; }
    if (!q) chatInput.value = '';
    ensureProjectKey().then(function () { chatRequest(question); })
      .catch(function (e) { chatAlert(e.message || '无法确定要分析的项目'); });
  }

  function chatRequest(question) {
    appendMessage('user', question, false);
    state.history.push({ role: 'user', content: question });
    var botBubble = appendMessage('assistant', '', false);
    botBubble.classList.add('loading');
    botBubble.textContent = '正在分析…';
    sendBtn.disabled = true;
    var acc = '';
    // 长回答（放行报告 18KB、19 张表）逐 token 全量重渲染会把主线程打满，
    // 表现为卡住、闪空。改成 120ms 节流，且每帧只渲染结构完整的部分。
    var renderTimer = null;
    function scheduleRender() {
      if (renderTimer) return;
      renderTimer = setTimeout(function () {
        renderTimer = null;
        botBubble.classList.remove('loading');
        botBubble.innerHTML = renderMD(trimOpenHtmlBlocks(acc));
        msgs.scrollTop = msgs.scrollHeight;
        renderInlineTrendCharts(botBubble);
      }, 120);
    }
    function flushRender() {
      if (renderTimer) { clearTimeout(renderTimer); renderTimer = null; }
      botBubble.classList.remove('loading');
      botBubble.innerHTML = renderMD(acc);
      msgs.scrollTop = msgs.scrollHeight;
      renderInlineTrendCharts(botBubble);
    }

    fetch('/api/project/chat', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_key: state.key, question: question, history: state.history.slice(0, -1) })
    }).then(function (resp) {
      if (!resp.ok || !resp.body) return resp.json().then(function (j) { throw new Error(j.error || '请求失败'); });
      var reader = resp.body.getReader(), dec = new TextDecoder(), buf = '';
      function pump() {
        return reader.read().then(function (r) {
          if (r.done) { finish(); return; }
          buf += dec.decode(r.value, { stream: true });
          var idx;
          while ((idx = buf.indexOf('\n\n')) >= 0) {
            var frame = buf.slice(0, idx); buf = buf.slice(idx + 2);
            var line = frame.split('\n').filter(function (l) { return l.indexOf('data:') === 0; })[0];
            if (!line) continue;
            var obj;
            try { obj = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
            if (obj.type === 'token') { acc += obj.content; scheduleRender(); }
            else if (obj.type === 'error') { botBubble.classList.remove('loading'); botBubble.textContent = '! ' + (obj.message || '生成失败'); }
            else if (obj.type === 'done') { finish(); return; }
          }
          return pump();
        });
      }
      function finish() {
        botBubble.classList.remove('loading');
        if (!acc) { botBubble.textContent = '（未返回内容）'; }
        if (acc) { state.history.push({ role: 'assistant', content: acc }); saveChatHistory(); }
        sendBtn.disabled = false;
        // 收尾一次性完整渲染（此时所有 HTML 块都已闭合）
        flushRender();
        // 添加回答操作按钮
        if (acc && !botBubble.querySelector('.pa-msg-actions')) {
          var actions = document.createElement('div');
          actions.className = 'pa-msg-actions';
          actions.innerHTML = '<button class="pa-action-btn" data-action="copy">复制</button>' +
            '<button class="pa-action-btn" data-action="note">存为笔记</button>' +
            '<button class="pa-action-btn" data-action="email">发送邮件</button>';
          botBubble.appendChild(actions);
          actions.addEventListener('click', function (e) {
            var btn = e.target.closest('.pa-action-btn');
            if (!btn) return;
            var action = btn.getAttribute('data-action');
            var text = acc;
            if (action === 'copy') {
              copyText(text, '已复制到剪贴板');
            } else if (action === 'note') {
              toast('正在保存到牛马笔记...');
              fetch('/api/notes', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({title: '项目状态助手 - ' + new Date().toLocaleString(), content: text})
              }).then(function(r){ return r.json(); }).then(function(d){
                if (d.status === 'success') toast('已保存到牛马笔记');
                else toast('保存失败: ' + (d.error || '未知错误'));
              }).catch(function(){ toast('保存失败，请稍后重试'); });
            } else if (action === 'email') {
              toast('正在打开邮件助手...');
              window.location.href = '/email-assistant?body=' + encodeURIComponent(text);
            }
          });
        }
      }
      return pump();
    }).catch(function (e) {
      botBubble.classList.remove('loading');
      botBubble.textContent = '! ' + (e.message || '请求失败');
      sendBtn.disabled = false;
    });
  }

  /* ---------------- 复制状态报告 ---------------- */
  function buildReportMD() {
    var snap = state.snap, st = snap.stats || {};
    var lines = [];
    lines.push('# ' + (snap.project_name || snap.project_key) + ' 项目 CR 状态报告（' + snap.generated_at + '）');
    lines.push('');
    lines.push('- CR 总数：' + st.total + '；未解决：' + st.unresolved + '；未解决 BC：' + st.bc_unresolved);
    lines.push('- 模块：' + st.modules + ' 个，FAIL ' + st.fail + ' / PASS ' + st.pass);
    lines.push('');
    lines.push(snap.module_md || '');
    return lines.join('\n');
  }

  /* ---------------- 事件绑定 ---------------- */
  loadBtn.addEventListener('click', doPrimary);
  refreshBtn.addEventListener('click', function () { startLoad(true); });
  if (dailyReportBtn) {
    dailyReportBtn.addEventListener('click', function () {
      if (!state.snap) { showError('请先生成项目状态'); return; }
      var projectKey = state.snap.project_key || input.value.trim();
      if (!projectKey) { showError('缺少项目Key'); return; }
      
      dailyReportBtn.disabled = true;
      var originalText = dailyReportBtn.textContent;
      dailyReportBtn.textContent = '生成中...';
      
      fetch('/api/project/daily-report', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project: projectKey, reporter: '' })
      })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        dailyReportBtn.disabled = false;
        dailyReportBtn.textContent = originalText;
        if (data.status === 'success') {
          toast('✓ ' + (data.data.message || '项目日报已生成并保存到牛马笔记') + ' - ' + (data.data.title || ''));
        } else {
          showError(data.error || '生成日报失败');
        }
      })
      .catch(function (e) {
        dailyReportBtn.disabled = false;
        dailyReportBtn.textContent = originalText;
        showError('生成日报失败: ' + e.message);
      });
    });
  }
  $('paForceReload').addEventListener('click', function () { startLoad(true); });
  input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); doPrimary(); } });
  Array.prototype.forEach.call(document.querySelectorAll('#paMode button'), function (b) {
    b.addEventListener('click', function () { setMode(b.getAttribute('data-mode')); });
  });
  initTrendObserver();
  
  /* ========== AI问答弹窗控制 ========== */
  var chatModalOverlay = $('paChatModalOverlay');
  var chatModalClose = $('paChatModalClose');
  var chatFab = $('paChatFab');
  
  function openChatModal() {
    if (chatModalOverlay) {
      chatModalOverlay.classList.add('active');
      document.body.style.overflow = 'hidden';
      var sub = $('paChatModalSub');
      if (sub) {
        var on = document.querySelector('.ops-index-row.is-on');
        var key = state.key || (on && on.getAttribute('data-key')) || (input.value || '').trim();
        sub.textContent = key ? (state.name && state.key ? state.name + ' · ' + key : key) : '未选择项目 · 发送时会自动按选中的项目加载';
      }
      setTimeout(function() {
        if (chatInput) chatInput.focus();
      }, 300);
    }
  }
  
  function closeChatModal() {
    if (chatModalOverlay) {
      chatModalOverlay.classList.remove('active');
      document.body.style.overflow = '';
    }
  }
  
  if (chatFab) {
    chatFab.addEventListener('click', openChatModal);
  }
  
  if (chatModalClose) {
    chatModalClose.addEventListener('click', closeChatModal);
  }
  
  if (chatModalOverlay) {
    chatModalOverlay.addEventListener('click', function(e) {
      if (e.target === chatModalOverlay) {
        closeChatModal();
      }
    });
  }
  
  // ESC键关闭弹窗
  document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape' && chatModalOverlay && chatModalOverlay.classList.contains('active')) {
      closeChatModal();
    }
  });
  
  sendBtn.addEventListener('click', function () { sendQuestion(); });
  $('paClearChat').addEventListener('click', function () { clearChat(); });
  chatInput.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendQuestion(); }
  });
  chatInput.addEventListener('input', function () {
    chatInput.style.height = 'auto'; chatInput.style.height = Math.min(140, chatInput.scrollHeight) + 'px';
  });
  Array.prototype.forEach.call(document.querySelectorAll('#paChips .pa-chip'), function (c) {
    c.addEventListener('click', function () { sendQuestion(c.getAttribute('data-q')); });
  });
  // 快捷问题按钮
  Array.prototype.forEach.call(document.querySelectorAll('.pa-quick-btn'), function (btn) {
    btn.addEventListener('click', function () { sendQuestion(btn.getAttribute('data-q')); });
  });
  $('paModFilter').addEventListener('input', renderModules);
  $('paModStatus').addEventListener('change', renderModules);
  modTable.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('.pa-rca-btn') : null;
    if (b) {
      e.preventDefault(); e.stopPropagation();
      runRCA(b.getAttribute('data-issue'), '请分析该 CR 的根因（自动拉取描述、评论与日志附件，给出结论、证据、责任模块和修复建议）。');
    }
  });
  Array.prototype.forEach.call(document.querySelectorAll('#paRangeToggle button'), function (b) {
    b.addEventListener('click', function () {
      Array.prototype.forEach.call(document.querySelectorAll('#paRangeToggle button'), function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      state.rangeDays = parseInt(b.getAttribute('data-days'), 10);
      renderChart();
    });
  });
  $('paCopyReport').addEventListener('click', function () {
    if (state.snap) copyText(buildReportMD(), '状态报告 Markdown 已复制');
  });

  /* ---------------- 快照台 / 完整明细 两态切换（显式操作，不再由查询隐式触发） ---------------- */
  var pendingDetail = false;
  function showDetail() {
    if (!state.snap) {
      // 还没拉过数据：先查一次，回来后直接落到明细
      pendingDetail = true;
      state.userRequested = true;
      startLoad(false);
      return;
    }
    page.classList.add('ready');
    result.classList.add('show');
    window.scrollTo(0, 0);
    if (state.snap) {
      window.requestAnimationFrame(function () { try { renderChart(); } catch (e) { /* ignore */ } });
    }
  }
  function hideDetail() {
    page.classList.remove('ready');
    result.classList.remove('show');
    window.scrollTo(0, 0);
  }
  window.PaDetail = { show: showDetail, hide: hideDetail };
  var backToOps = $('paBackToOps');
  if (backToOps) backToOps.addEventListener('click', hideDetail);

  /* ---------------- 启动：项目列表 + 恢复上次快照 / URL 直达根因 ---------------- */
  loadProjectList();
  var rcaParam = new URLSearchParams(window.location.search).get('rca');
  if (rcaParam) {
    input.value = rcaParam;
    startRcaFromHero(rcaParam);
  } else {
    var projectParam = new URLSearchParams(window.location.search).get('project');
    var lastKey = projectParam || localStorage.getItem(LS_LAST);
    if (lastKey) { input.value = lastKey; }
    // 首屏交给值班台（直接读本地快照）；URL ?project= 优先于上次记忆
    document.addEventListener('DOMContentLoaded', function () {
      if (window.PaOps) window.PaOps.boot(lastKey || '');
    });
  }
  window.PaActionLedger = { load: loadActionLedger };
})();

/* V9.1 周报生成按钮 */
(function() {
  var weeklyBtn = document.getElementById('paWeeklyReportBtn');
  if (!weeklyBtn) return;
  weeklyBtn.addEventListener('click', function() {
    var input = document.getElementById('paProjectInput');
    var projectKey = input ? input.value.trim() : '';
    if (!projectKey) { alert('请先输入项目Key并生成状态'); return; }
    weeklyBtn.disabled = true;
    var originalText = weeklyBtn.textContent;
    weeklyBtn.textContent = '生成中...';
    fetch('/api/project/weekly-report', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project: projectKey, reporter: '' })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
      weeklyBtn.disabled = false;
      weeklyBtn.textContent = originalText;
      if (data.status === 'success') {
        alert('✓ ' + (data.data.message || '项目周报已生成') + '\n' + (data.data.title || ''));
      } else {
        alert('✕ ' + (data.error || '生成周报失败'));
      }
    })
    .catch(function(e) {
      weeklyBtn.disabled = false;
      weeklyBtn.textContent = originalText;
      alert('✕ 生成周报失败: ' + e.message);
    });
  });
})();
/* V9.1 问题老化预警 */
(function() {
  var agingBtn = document.getElementById('paAgingBtn');
  if (!agingBtn) return;

  // 监听项目加载完成，显示老化按钮
  var observer = new MutationObserver(function() {
    var dailyBtn = document.getElementById('paDailyReportBtn');
    if (dailyBtn && dailyBtn.style.display !== 'none') {
      agingBtn.style.display = '';
    } else {
      agingBtn.style.display = 'none';
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });

  agingBtn.addEventListener('click', function() {
    var input = document.getElementById('paProjectInput');
    var projectKey = input ? input.value.trim() : '';
    if (!projectKey) { alert('请先输入项目Key并生成状态'); return; }

    agingBtn.disabled = true;
    var originalText = agingBtn.textContent;
    agingBtn.textContent = '分析中...';

    fetch('/api/project/aging-analysis', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project: projectKey })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
      agingBtn.disabled = false;
      agingBtn.textContent = originalText;
      if (data.status === 'success') {
        showAgingResult(data.data);
      } else {
        alert('✕ ' + (data.error || '老化分析失败'));
      }
    })
    .catch(function(e) {
      agingBtn.disabled = false;
      agingBtn.textContent = originalText;
      alert('✕ 老化分析失败: ' + e.message);
    });
  });

  function showAgingResult(result) {
    var a7 = result.aging_7_days || {};
    var a14 = result.aging_14_days || {};
    var a30 = result.aging_30_days || {};

    var html = '<div style="position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,0.7);z-index:9999;display:flex;align-items:center;justify-content:center;overflow:auto;padding:20px;">';
    html += '<div style="background:#1a1d24;border-radius:16px;max-width:900px;width:100%;max-height:90vh;overflow:auto;padding:30px;color:#e5e7eb;font-family:system-ui,sans-serif;">';
    html += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;">';
    html += '<h2 style="margin:0;font-size:22px;color:#fff;">⏰ 问题老化预警分析</h2>';
    html += '<button onclick="this.closest(\'div\').parentElement.parentElement.remove()" style="background:#374151;color:#fff;border:none;border-radius:8px;padding:8px 16px;cursor:pointer;font-size:14px;">关闭</button>';
    html += '</div>';

    // 概览卡片
    html += '<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-bottom:24px;">';
    html += '<div style="background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);border-radius:12px;padding:16px;text-align:center;">';
    html += '<div style="font-size:28px;font-weight:bold;color:#f59e0b;">' + (a7.count || 0) + '</div>';
    html += '<div style="font-size:13px;color:#9ca3af;margin-top:4px;">≥7天 (关注)</div>';
    html += '<div style="font-size:12px;color:#6b7280;margin-top:2px;">B:' + (a7.blocker || 0) + ' C:' + (a7.critical || 0) + '</div>';
    html += '</div>';
    html += '<div style="background:rgba(249,115,22,0.1);border:1px solid rgba(249,115,22,0.3);border-radius:12px;padding:16px;text-align:center;">';
    html += '<div style="font-size:28px;font-weight:bold;color:#f97316;">' + (a14.count || 0) + '</div>';
    html += '<div style="font-size:13px;color:#9ca3af;margin-top:4px;">≥14天 (警告)</div>';
    html += '<div style="font-size:12px;color:#6b7280;margin-top:2px;">B:' + (a14.blocker || 0) + ' C:' + (a14.critical || 0) + '</div>';
    html += '</div>';
    html += '<div style="background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.3);border-radius:12px;padding:16px;text-align:center;">';
    html += '<div style="font-size:28px;font-weight:bold;color:#ef4444;">' + (a30.count || 0) + '</div>';
    html += '<div style="font-size:13px;color:#9ca3af;margin-top:4px;">≥30天 (严重)</div>';
    html += '<div style="font-size:12px;color:#6b7280;margin-top:2px;">B:' + (a30.blocker || 0) + ' C:' + (a30.critical || 0) + '</div>';
    html += '</div>';
    html += '</div>';

    // 重点关注问题
    var criticalAging = (a14.issues || []).filter(function(it) { return it.sev === 'blocker' || it.sev === 'critical'; });
    if (criticalAging.length > 0) {
      html += '<h3 style="color:#fff;font-size:16px;margin-bottom:12px;"> 重点关注问题（≥14天 BC）</h3>';
      html += '<div style="background:#111827;border-radius:8px;overflow:hidden;margin-bottom:20px;">';
      html += '<table style="width:100%;border-collapse:collapse;font-size:13px;">';
      html += '<thead><tr style="background:#1f2937;"><th style="padding:10px;text-align:left;color:#9ca3af;">ID</th><th style="padding:10px;text-align:left;color:#9ca3af;">级别</th><th style="padding:10px;text-align:left;color:#9ca3af;">天数</th><th style="padding:10px;text-align:left;color:#9ca3af;">负责人</th><th style="padding:10px;text-align:left;color:#9ca3af;">标题</th></tr></thead>';
      html += '<tbody>';
      criticalAging.slice(0, 10).forEach(function(it) {
        var sevColor = it.sev === 'blocker' ? '#ef4444' : '#f59e0b';
        var sevText = it.sev === 'blocker' ? 'B' : 'C';
        html += '<tr style="border-top:1px solid #1f2937;">';
        html += '<td style="padding:8px;color:#60a5fa;">' + (it.id || '') + '</td>';
        html += '<td style="padding:8px;"><span style="background:' + sevColor + ';color:#fff;padding:2px 8px;border-radius:4px;font-size:12px;">' + sevText + '</span></td>';
        html += '<td style="padding:8px;color:#f97316;font-weight:bold;">' + (it.days_old != null ? it.days_old + '天' : '?') + '</td>';
        html += '<td style="padding:8px;color:#9ca3af;">' + (it.developer || '未指派') + '</td>';
        html += '<td style="padding:8px;color:#d1d5db;max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + (it.title || '').substring(0, 50) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table></div>';
    }

    // 负责人排名
    if (result.top_developers && result.top_developers.length > 0) {
      html += '<h3 style="color:#fff;font-size:16px;margin-bottom:12px;"> 老化问题负责人 TOP5</h3>';
      html += '<div style="display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-bottom:20px;">';
      result.top_developers.forEach(function(item, idx) {
        var medals = ['', '', '', '4⃣', '5⃣'];
        html += '<div style="background:#111827;border-radius:8px;padding:12px;text-align:center;">';
        html += '<div style="font-size:20px;">' + (medals[idx] || (idx+1)) + '</div>';
        html += '<div style="font-size:12px;color:#9ca3af;margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + item[0] + '</div>';
        html += '<div style="font-size:18px;font-weight:bold;color:#f59e0b;margin-top:2px;">' + item[1] + '</div>';
        html += '</div>';
      });
      html += '</div>';
    }

    html += '</div></div>';

    var div = document.createElement('div');
    div.innerHTML = html;
    document.body.appendChild(div.firstElementChild);
  }

  /* ---------------- 未解决BC详情弹窗 ---------------- */
  function openBCModal() {
    var overlay = document.getElementById('paBCModalOverlay');
    if (!overlay) return;
    overlay.classList.add('active');
    document.body.style.overflow = 'hidden';
    // 从全局变量获取snap数据
    var snapData = window._paCurrentSnap || null;
    loadBCList(snapData);
  }

  function closeBCModal() {
    var overlay = document.getElementById('paBCModalOverlay');
    if (!overlay) return;
    overlay.classList.remove('active');
    document.body.style.overflow = '';
  }

  function loadBCList(snap) {
    var container = document.getElementById('paBCListContainer');
    if (!container) return;

    // 本地HTML转义函数，避免依赖外部esc()
    var escapeHtml = function(str) {
      if (str == null) return '';
      return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
    };

    if (!snap || !snap.modules || !snap.modules.length) {
      container.innerHTML = '<div class="pa-bc-empty">暂无项目数据，请先生成项目状态</div>';
      return;
    }

    // 从所有模块中提取BC单
    var allBCItems = [];
    var blockerCount = 0;
    var criticalCount = 0;

    snap.modules.forEach(function(m) {
      blockerCount += (m.b || 0);
      criticalCount += (m.c || 0);
      var topList = m.top_list || [];
      topList.forEach(function(it) {
        allBCItems.push({
          id: it.id,
          sev: it.sev,
          title: it.title,
          status: it.status,
          developer: it.developer,
          module: m.module
        });
      });
    });

    // 更新统计
    var totalEl = document.getElementById('paBCModalTotal');
    var blockerEl = document.getElementById('paBCModalBlocker');
    var criticalEl = document.getElementById('paBCModalCritical');
    if (totalEl) totalEl.textContent = blockerCount + criticalCount;
    if (blockerEl) blockerEl.textContent = blockerCount;
    if (criticalEl) criticalEl.textContent = criticalCount;

    if (!allBCItems.length) {
      container.innerHTML = '<div class="pa-bc-empty"> 太棒了！当前没有未解决的 BC 级 CR 单</div>';
      return;
    }

    // 按优先级排序：Blocker在前，Critical在后
    allBCItems.sort(function(a, b) {
      if (a.sev === b.sev) return a.id.localeCompare(b.id);
      return a.sev === 'B' ? -1 : 1;
    });

    var base = snap.source_base_url || '';
    var html = allBCItems.map(function(it) {
      var sevClass = it.sev === 'B' ? 'blocker' : 'critical';
      var sevText = it.sev === 'B' ? 'Blocker' : 'Critical';
      var keyHtml = base
        ? '<a class="pa-bc-item-key" href="' + escapeHtml(base + '/browse/' + it.id) + '" target="_blank" rel="noopener">' + escapeHtml(it.id) + '</a>'
        : '<span class="pa-bc-item-key">' + escapeHtml(it.id) + '</span>';
      return '<div class="pa-bc-item ' + sevClass + '">' +
        '<div class="pa-bc-item-header">' +
        keyHtml +
        '<span class="pa-bc-item-priority ' + sevClass + '">' + sevText + '</span>' +
        '</div>' +
        '<div class="pa-bc-item-summary">' + escapeHtml(it.title || '无标题') + '</div>' +
        '<div class="pa-bc-item-meta">' +
        '<span> ' + escapeHtml(it.module || '未知模块') + '</span>' +
        '<span> ' + escapeHtml(it.status || '未知状态') + '</span>' +
        '<span> ' + escapeHtml(it.developer || '未指派') + '</span>' +
        '</div>' +
        '</div>';
    }).join('');

    container.innerHTML = html;
  }

  // BC弹窗事件监听
  document.addEventListener('DOMContentLoaded', function() {
    var bcBtn = document.getElementById('paBCDetailBtn');
    var bcClose = document.getElementById('paBCModalClose');
    var bcOverlay = document.getElementById('paBCModalOverlay');

    if (bcBtn) bcBtn.addEventListener('click', function(e) {
      e.stopPropagation();
      openBCModal();
    });

    if (bcClose) bcClose.addEventListener('click', closeBCModal);

    if (bcOverlay) bcOverlay.addEventListener('click', function(e) {
      if (e.target === bcOverlay) closeBCModal();
    });

    document.addEventListener('keydown', function(e) {
      if (e.key === 'Escape' && bcOverlay && bcOverlay.classList.contains('active')) {
        closeBCModal();
      }
    });
  });
})();
/* /project/<KEY> — 项目工作台
   只读 /api/project/<KEY>/workspace；不复制健康分/计划算法。 */
(function () {
  'use strict';

  var state = {
    key: '',
    data: null,
    askHistory: [],
    loading: false
  };

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v) {
    var n = Number(v);
    if (!isFinite(n)) return '—';
    return new Intl.NumberFormat('en-US').format(n);
  }

  function pct(v) {
    var n = Number(v);
    if (!isFinite(n)) return '—';
    return n.toFixed(0) + '%';
  }

  function dateOnly(value) {
    var m = String(value || '').match(/(\d{4})-(\d{2})-(\d{2})/);
    return m ? m[2] + '-' + m[3] : '—';
  }

  function timeOnly(value) {
    var m = String(value || '').match(/(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
    return m ? m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5] : (value || '—');
  }

  function badge(el, f) {
    if (!el || !f) return;
    var state = f.state || 'missing';
    var stateText = state === 'stale' ? ' · 旧' : (state === 'missing' ? ' · 缺失' : '');
    var text = (f.source || '') + stateText + ' ' + (f.as_of ? timeOnly(f.as_of) : '');
    el.textContent = text;
    el.className = 'pw-fresh' + (state === 'stale' ? ' is-stale' : '') +
      (state === 'missing' ? ' is-missing' : '') +
      (state === 'error' ? ' is-error' : '');
    var title = f.as_of ? ('数据时间 ' + f.as_of + '；' + (f.age_hours != null ? f.age_hours + 'h 前' : '') +
      '；阈值 ' + f.max_age_hours + 'h' + (state === 'stale' ? '，已超过阈值' : '')) : '暂无可用数据';
    el.title = title;
  }

  function showBanner(message) {
    var el = $('pwBanner');
    if (!el) return;
    el.textContent = message;
    el.classList.add('is-visible');
  }

  function clearBanner() {
    var el = $('pwBanner');
    if (el) {
      el.textContent = '';
      el.classList.remove('is-visible');
    }
  }

  function setAskEnabled(enabled) {
    var input = $('pwAskInput');
    var btn = $('pwAskBtn');
    if (input) input.disabled = !enabled;
    if (btn) btn.disabled = !enabled;
  }

  function setErrorState(message, note) {
    var empty = function (text) { return '<p class="pw-empty is-error">' + esc(text) + '</p>'; };
    $('pwStamp').textContent = '读取失败';
    $('pwSnapshotFresh').textContent = '快照 · 不可用';
    $('pwSnapshotFresh').className = 'pw-fresh is-error';
    $('pwPlanFresh').textContent = '计划 · 不可用';
    $('pwPlanFresh').className = 'pw-fresh is-error';
    $('pwActionsFresh').textContent = '台账 · 不可用';
    $('pwActionsFresh').className = 'pw-fresh is-error';
    $('pwHealthLabel').textContent = '无法读取';
    $('pwHealthNote').textContent = note || message;
    $('pwHealthScore').textContent = '—';
    $('pwHealthScore').className = 'pw-health-score is-error';
    $('pwTrend').textContent = '趋势：无数据';
    $('pwRiskMeta').textContent = '—';
    $('pwRisks').innerHTML = '<li class="pw-empty is-error">项目未加载，无法读取风险</li>';
    $('pwPlanMeta').textContent = '—';
    $('pwPlanBody').innerHTML = empty('项目未加载，无法读取计划');
    $('pwPlanBasis').textContent = '口径 —';
    $('pwPlanBasis').className = 'pw-basis';
    $('pwActionsMeta').textContent = '—';
    $('pwActions').innerHTML = empty('项目未加载，无法读取行动');
    $('pwEvidence').innerHTML = empty('项目未加载，无法读取证据');
    var eblCard = $('pwEblCard');
    if (eblCard) eblCard.hidden = true;
    $('pwAskMeta').textContent = '项目未加载，无法提问';
    $('pwAskInput').placeholder = '项目未加载，暂时无法提问';
    setAskEnabled(false);
  }

  function keyFromPath() {
    var m = String(location.pathname || '').match(/\/project\/([^/]+)/);
    if (!m) return '';
    try { return decodeURIComponent(m[1]).toUpperCase(); } catch (e) { return ''; }
  }

  function renderProjectOptions(projects, current) {
    var select = $('pwProjectSelect');
    if (!select || !projects) return;
    var opts = ['<option value="">切换项目</option>'];
    projects.forEach(function (item) {
      if (!item || !item.key) return;
      opts.push('<option value="' + esc(item.key) + '">' + esc(item.key + ' · ' + (item.name || item.key)) + '</option>');
    });
    select.innerHTML = opts.join('');
    select.value = current || '';
  }

  function renderHeader(data) {
    var p = data.project || {};
    var name = p.name || '项目工作台';
    $('pwProjectName').textContent = name;
    $('pwProjectKey').textContent = p.key || state.key;
    $('pwCrumbKey').textContent = p.key || state.key;
    $('pwAssistantLink').href = '/project-assistant?project=' + encodeURIComponent(p.key || state.key);
    $('pwDataAsOf').textContent = data.evidence && data.evidence.snapshot_at ? timeOnly(data.evidence.snapshot_at) : '无快照';
    $('pwStamp').textContent = p.has_snapshot ? ('数据截至 ' + timeOnly(p.snapshot_at)) : '尚未同步快照';
    renderProjectOptions(data.projects, p.key || state.key);

    badge($('pwSnapshotFresh'), data.freshness && data.freshness.snapshot);
    badge($('pwPlanFresh'), data.freshness && data.freshness.plan);
    badge($('pwActionsFresh'), data.freshness && data.freshness.actions);
  }

  function renderNow(data) {
    var health = (data.project || {}).health;
    var scoreEl = $('pwHealthScore');
    if (!health) {
      scoreEl.textContent = '—';
      scoreEl.className = 'pw-health-score';
      $('pwHealthLabel').textContent = '无快照';
      $('pwHealthNote').textContent = '先在多项目监控里同步这个项目';
      $('pwTrend').textContent = '趋势：无数据';
    } else {
      scoreEl.textContent = health.score;
      scoreEl.className = 'pw-health-score is-' + (health.status || '');
      $('pwHealthLabel').textContent = health.label + ' · ' + health.score + ' 分';
      $('pwHealthNote').textContent = '健康分来自统一算法，快照时间 ' + timeOnly((data.project || {}).snapshot_at);
      var t = data.trend || {};
      var delta = Number(t.delta_score);
      var deltaText = isFinite(delta) ? ((delta > 0 ? '+' : '') + delta + ' 分') : '—';
      $('pwTrend').textContent = '趋势：' + (t.label || '样本不足') + ' · ' + deltaText +
        (t.points ? ' · ' + t.points + ' 次' : '');
    }

    var stats = (data.project || {}).stats || {};
    $('pwStats').innerHTML = [
      ['未解决', num(stats.unresolved)],
      ['未解决 BC', num(stats.bc_unresolved)],
      ['FAIL 模块', num(stats.fail_modules)],
      ['解决率', stats.resolve_rate == null ? '—' : pct(stats.resolve_rate)]
    ].map(function (item) {
      return '<div class="pw-stat"><span>' + item[0] + '</span><b>' + item[1] + '</b></div>';
    }).join('');

    var risks = data.risks || [];
    $('pwRiskMeta').textContent = risks.length ? risks.length + ' 条' : '无';
    if (!risks.length) {
      $('pwRisks').innerHTML = '<li class="pw-empty">没有未解决的 BC</li>';
      return;
    }
    $('pwRisks').innerHTML = risks.map(function (r) {
      var dotClass = String(r.severity || '').toLowerCase() === 'blocker' ? ' is-blocker' : '';
      return '<li class="pw-risk">' +
        '<i class="pw-risk-dot' + dotClass + '"></i>' +
        '<span class="pw-risk-text" title="' + esc(r.title) + '">' + esc(r.id ? r.id + ' ' : '') + esc(r.title || '未命名 BC') + '</span>' +
        '<span class="pw-risk-meta">' + esc(r.severity || '') + (r.module ? ' · ' + esc(r.module) : '') + '</span>' +
        '</li>';
    }).join('');
  }

  function planRow(m) {
    var row = m || {};
    return '<div class="pw-plan-row">' +
      '<span class="pw-plan-name" title="' + esc(row.name) + '">' + esc(row.name || '整体计划') + '</span>' +
      '<span class="pw-plan-num">' + num(row.due) + '</span>' +
      '<span class="pw-plan-num' + (row.late ? ' is-warning' : '') + '">' + num(row.late) + '</span>' +
      '<span class="pw-plan-num' + (row.overdue ? ' is-danger' : '') + '">' + num(row.overdue) + '</span>' +
      '</div>';
  }

  function renderPlan(data) {
    var plan = data.plan || {};
    $('pwPlanLink').href = plan.href || ('/plan-generator?project=' + encodeURIComponent(state.key));
    $('pwPlanBody').innerHTML = '';
    if (!plan || plan.state === 'missing') {
      $('pwPlanMeta').textContent = '这个项目还没有关联计划';
      $('pwPlanBody').innerHTML = '<p class="pw-empty">在计划生成器里保存一份计划，并把“关联项目”设为 ' +
        esc(state.key) + '，这里就会出现节点和达成率。</p>';
      $('pwPlanBasis').textContent = '口径 —';
      $('pwPlanBasis').className = 'pw-basis';
      return;
    }

    var rate = plan.rate == null ? '—' : pct(plan.rate);
    $('pwPlanMeta').textContent = (plan.name || '软件计划') + ' · ' + num(plan.due) + ' 个到期节点 · 按期 ' + rate;
    var modules = plan.modules || [];
    var headRow = '<div class="pw-plan-row pw-plan-headrow">' +
      '<span>模块</span><span>到期</span><span>延期</span><span>逾期</span></div>';
    $('pwPlanBody').innerHTML = headRow + (modules.length ? modules.map(planRow).join('') : '<p class="pw-empty">计划里还没有软件类节点</p>');
    var next = plan.next;
    $('pwPlanBody').innerHTML += '<div class="pw-plan-next">' +
      (next ? '<b>下一节点</b> ' + esc(next.name || '') + ' · ' + esc(next.date || '—') : '<b>下一节点</b> 暂无未来节点') +
      '</div>';

    var basis = plan.basis || 'none';
    var basisText = basis === 'actual' ? '实际完成日' :
      (basis === 'mixed' ? '实际 + 计划混合' : (basis === 'plan' ? '计划日期代理' : '无到期节点'));
    $('pwPlanBasis').textContent = '口径：' + basisText + (plan.actual_done ? ' · 实际 ' + plan.actual_done : '');
    $('pwPlanBasis').className = 'pw-basis' + (basis === 'mixed' ? ' is-mixed' : '');
  }

  function renderActions(data) {
    var a = data.actions || {};
    $('pwActionsMeta').textContent = num(a.open) + ' open · ' + num(a.overdue) + ' overdue';
    $('pwActionsLink').href = a.href || ('/project-assistant?project=' + encodeURIComponent(state.key));
    var rows = a.next || [];
    if (!rows.length) {
      $('pwActions').innerHTML = '<p class="pw-empty">暂无 open 行动；先看“需要先看”里的 BC。</p>';
      return;
    }
    $('pwActions').innerHTML = rows.map(function (r, i) {
      var badge = r.overdue ? '<span class="pw-action-badge is-overdue">逾期</span>' :
        (r.priority ? '<span class="pw-action-badge">' + esc(r.priority) + '</span>' : '');
      var meta = [r.owner, r.due, r.source, r.gate].filter(Boolean).map(esc).join('<span>·</span>');
      return '<div class="pw-action">' +
        '<span class="pw-action-no">' + String(i + 1).padStart(2, '0') + '</span>' +
        '<div class="pw-action-main">' +
        '<p class="pw-action-title">' + esc(r.title || '未命名行动') + '</p>' +
        '<div class="pw-action-meta">' + meta + '</div>' +
        '</div>' + badge +
        '</div>';
    }).join('');
  }

  function renderEvidence(data) {
    var e = data.evidence || {};
    var rows = [
      ['项目快照', e.snapshot_at ? timeOnly(e.snapshot_at) : '无'],
      ['计划', e.plan_at ? timeOnly(e.plan_at) : '无'],
      ['行动台账', e.actions_at ? dateOnly(e.actions_at) : '无']
    ];
    $('pwEvidence').innerHTML = rows.map(function (r) {
      return '<div class="pw-evidence-row"><span>' + r[0] + '</span><b>' + esc(r[1]) + '</b></div>';
    }).join('') + '<div class="pw-evidence-links">' + ((e.links || []).map(function (l) {
      return '<a href="' + esc(l.href) + '">' + esc(l.label) + '</a>';
    }).join('')) + '</div>';
  }

  function fixed2(v) {
    var n = Number(v);
    return isFinite(n) ? n.toFixed(2) : '—';
  }

  function renderEbl(data) {
    var card = $('pwEblCard');
    var ebl = data.ebl;
    if (!card) return;
    if (!ebl || !ebl.latest || !ebl.latest.length) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    var metric = ebl.metric || {};
    var rows = ebl.latest;
    $('pwEblLede').textContent = (metric.label || 'EBL 75th') + ' percentile，单位' +
      (metric.unit || '天') + ' · 最新 ' + rows.length + ' 个固件版本';
    badge($('pwEblFresh'), ebl.freshness);
    var head = '<div class="pw-ebl-head">' +
      '<span>固件</span><span>EBL 75th</span><span>样本</span><span>环比</span></div>';
    $('pwEblBody').innerHTML = head + rows.map(function (r) {
      var delta = r.delta;
      var deltaText = delta == null ? '—' : ((delta > 0 ? '+' : '') + fixed2(delta));
      var deltaClass = delta == null ? '' : (delta > 0 ? ' is-up' : (delta < 0 ? ' is-down' : ' is-flat'));
      var tag = r.is_latest ? '<em>最新</em>' : '';
      return '<div class="pw-ebl-row' + (r.is_latest ? ' is-latest' : '') + '">' +
        '<span class="pw-ebl-ver" title="' + esc(r.firmware) + '">' + esc(r.firmware) + tag + '</span>' +
        '<span class="pw-ebl-value">' + fixed2(r.value) + ' <small>天</small></span>' +
        '<span class="pw-ebl-count">' + (r.record_count == null ? '—' : num(r.record_count)) + '</span>' +
        '<span class="pw-ebl-delta' + deltaClass + '">' + deltaText + '</span>' +
        '</div>';
    }).join('');
    $('pwEblNote').textContent = ebl.selection_note || '';
    var link = $('pwEblLink');
    if (link) {
      link.href = (ebl.source && ebl.source.url) || '#';
      link.textContent = (ebl.source && ebl.source.label) || 'Looker Studio';
    }
  }

  function render(data) {
    state.data = data;
    clearBanner();
    setAskEnabled(true);
    $('pwAskInput').placeholder = '例如：现在最该先处理哪三件事？';
    $('pwAskMeta').textContent = '只读 · 引用快照 / 计划 / 行动';
    renderHeader(data);
    renderNow(data);
    renderPlan(data);
    renderActions(data);
    renderEvidence(data);
    renderEbl(data);
  }

  async function load() {
    if (state.loading) return;
    state.loading = true;
    clearBanner();
    $('pwStamp').textContent = '读取中';
    try {
      var resp = await fetch('/api/project/' + encodeURIComponent(state.key) + '/workspace', {
        credentials: 'same-origin',
        headers: { 'Accept': 'application/json' }
      });
      var payload = await resp.json().catch(function () { return null; });
      if (!resp.ok || !payload || payload.status !== 'success') {
        var err = (payload && (payload.error || payload.message)) || ('HTTP ' + resp.status);
        if (payload && payload.projects) renderProjectOptions(payload.projects, '');
        if (resp.status === 404) {
          $('pwProjectName').textContent = '未找到项目';
          $('pwProjectKey').textContent = state.key || '—';
          $('pwCrumbKey').textContent = state.key || '—';
        }
        showBanner(err);
        setErrorState(err, resp.status === 404 ? '从项目列表选择另一个项目后重试' : '');
        return;
      }
      render(payload.data);
    } catch (e) {
      var msg = '读取项目工作台失败：' + (e && e.message ? e.message : e);
      showBanner(msg);
      setErrorState(msg);
    } finally {
      state.loading = false;
    }
  }

  function appendAsk(text, cls) {
    var log = $('pwAskLog');
    if (!log) return null;
    var el = document.createElement('div');
    el.className = 'pw-ask-msg' + (cls ? ' ' + cls : '');
    el.textContent = text;
    log.appendChild(el);
    return el;
  }

  async function ask(question) {
    if (!state.key || !question) return;
    appendAsk('你：' + question, 'is-user');
    var answer = appendAsk('', '');
    var btn = $('pwAskBtn');
    btn.disabled = true;
    try {
      var resp = await fetch('/api/project/chat', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          project_key: state.key,
          question: question,
          history: state.askHistory
        })
      });
      if (!resp.ok) {
        var payload = await resp.json().catch(function () { return null; });
        throw new Error((payload && payload.error) || ('HTTP ' + resp.status));
      }
      var reader = resp.body.getReader();
      var decoder = new TextDecoder('utf-8');
      var buffer = '';
      var full = '';
      while (true) {
        var chunk = await reader.read();
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true });
        var parts = buffer.split('\n\n');
        buffer = parts.pop();
        parts.forEach(function (part) {
          part.split('\n').forEach(function (line) {
            if (line.indexOf('data: ') !== 0) return;
            try {
              var evt = JSON.parse(line.slice(6));
              if (evt.type === 'token' && evt.content) {
                full += evt.content;
                answer.textContent = full;
              } else if (evt.type === 'error') {
                answer.className = 'pw-ask-msg is-error';
                answer.textContent = evt.message || '回答失败';
              }
            } catch (e) {}
          });
        });
      }
      if (full) {
        state.askHistory.push({ role: 'user', content: question });
        state.askHistory.push({ role: 'assistant', content: full });
      }
    } catch (e) {
      answer.className = 'pw-ask-msg is-error';
      answer.textContent = '提问失败：' + (e && e.message ? e.message : e);
    } finally {
      btn.disabled = $('pwAskInput').disabled;
    }
  }

  function bind() {
    $('pwReload').addEventListener('click', load);
    $('pwProjectSelect').addEventListener('change', function (e) {
      var key = e.target.value;
      if (key) location.href = '/project/' + encodeURIComponent(key);
    });
    $('pwAskForm').addEventListener('submit', function (e) {
      e.preventDefault();
      var input = $('pwAskInput');
      var question = (input.value || '').trim();
      if (!question) return;
      input.value = '';
      ask(question);
    });
  }

  state.key = keyFromPath();
  if (!state.key) {
    showBanner('URL 里没有项目 Key。请从多项目监控打开一个项目。');
  } else {
    bind();
    load();
  }
})();

/* ============================================================
   pa_ops.js — 项目状态助手首屏“值班台”
   数据全部来自真实接口：
     GET /api/project/overview            已生成快照的项目摘要
     GET /api/project/snapshot/<KEY>      单个项目完整快照
   不构造任何假数据；取不到就不画。
   ============================================================ */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  var state = { projects: [], current: '', snap: null };
  var snapCache = {};

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function fmt(n) {
    var v = Number(n);
    if (!isFinite(v)) return '–';
    return v.toLocaleString('en-US');
  }

  function healthLevel(score) {
    // 与后端 services/health_score.health_label 及详情页环形图同一档位（80/60）。
    // 旧值 75/45 会让 75-79 分的项目在列表里显示绿色、进详情却变成「关注」。
    if (score >= 80) return 'good';
    if (score >= 60) return 'warn';
    return 'danger';
  }

  /* ---------------- 模块 CR 抽屉 ---------------- */
  var crCache = {};                       // key|module|scope -> payload
  var cr = { module: '', scope: 'bc', payload: null, lastFocus: null, focusId: '' };

  function crNodes() {
    return {
      mask: $('paCrMask'), drawer: $('paCrDrawer'), title: $('paCrTitle'),
      sub: $('paCrSub'), list: $('paCrList'), tabs: $('paCrTabs'),
      bc: $('paCrBcCount'), all: $('paCrAllCount'), search: $('paCrSearch')
    };
  }

  function moduleMeta(module) {
    var mods = (state.snap && state.snap.modules) || [];
    for (var i = 0; i < mods.length; i++) {
      if ((mods[i].module || '') === module) return mods[i];
    }
    return null;
  }

  function sevTag(sev) {
    if (sev === 'blocker') return '<span class="ops-sev is-b">B</span>';
    if (sev === 'critical') return '<span class="ops-sev is-c">C</span>';
    return '';
  }

  function shortDev(raw) {
    var name = String(raw || '').split('@')[0];
    var org = window.__ORG_PROFILE__ || {};
    var prefixes = org.tempPrefixes || [];
    for (var i = 0; i < prefixes.length; i++) {
      if (name.indexOf(prefixes[i]) === 0) { name = name.slice(prefixes[i].length); break; }
    }
    return name.replace(/_tmp$/i, '');
  }

  function crRowHtml(it) {
    var meta = [];
    if (it.developer) meta.push(esc(shortDev(it.developer)));
    if (it.status) meta.push(esc(it.status));
    if (it.created) meta.push(esc(it.created) + ' 创建');
    var href = it.url || ('#');
    return '<a class="ops-cr-row" href="' + esc(href) + '" target="_blank" rel="noopener"' +
        ' data-id="' + esc(it.id) + '">' +
        '<span class="ops-cr-id">' + esc(it.id) + '</span>' +
        '<span class="ops-cr-main">' +
          '<span class="ops-cr-title">' + esc(it.title || '(无标题)') + '</span>' +
          '<span class="ops-cr-meta">' + sevTag(it.sev) + '<span>' + meta.join(' · ') + '</span></span>' +
        '</span>' +
        '<span class="ops-cr-go">↗</span>' +
      '</a>';
  }

  function crSkeleton() {
    var bar = '';
    for (var i = 0; i < 4; i++) {
      bar += '<div class="ops-cr-skel"><i class="w1"></i><i class="w2"></i><i class="w3"></i></div>';
    }
    return '<div class="ops-cr-loading">' + bar + '</div>';
  }

  function renderCrBody() {
    var n = crNodes();
    if (!n.list) return;
    var p = cr.payload;
    if (!p) { n.list.innerHTML = crSkeleton(); return; }

    var items = p.items || [];
    var notice = '';
    if (p.degraded) {
      notice = '<div class="ops-cr-notice">该项目的 CR 数据文件已清理，暂时只能显示 Blocker / Critical；' +
        '重新生成一次项目状态后可看全部未解决。</div>';
    }
    if (!items.length) {
      n.list.innerHTML = notice + '<div class="ops-cr-empty">' +
        (cr.scope === 'bc'
          ? '该模块没有未解决 BC。切到「全部未解决」可以看它其余的未解决 CR。'
          : '该模块当前没有未解决的 CR。') + '</div>';
      return;
    }
    n.list.innerHTML = notice + items.map(crRowHtml).join('') +
      (p.truncated ? '<div class="ops-cr-more">仅列出前 ' + items.length + ' 条，完整清单请用下方 eDART 链接</div>' : '');
    highlightCrRow();
  }

  /* 从 BC 表点进来时，把目标那条滚进视野并标一下，避免"点了没反应" */
  function highlightCrRow() {
    var n = crNodes();
    if (!n.list || !cr.focusId) return;
    var row = n.list.querySelector('.ops-cr-row[data-id="' + cr.focusId.replace(/"/g, '\\"') + '"]');
    if (!row) return;
    row.classList.add('is-focus');
    if (row.scrollIntoView) row.scrollIntoView({ block: 'center' });
    cr.focusId = '';
  }

  function setCrHeader(payload, module) {
    var n = crNodes();
    var totals = (payload && payload.totals) || {};
    var meta = moduleMeta(module) || {};
    var total = totals.total != null ? totals.total : (meta.total || 0);
    var unresolved = totals.unresolved != null ? totals.unresolved : (meta.unresolved || 0);
    var bc = totals.bc != null ? totals.bc : (meta.bc || 0);

    if (n.title) n.title.textContent = module === '*' ? '全部模块' : module;
    if (n.sub) {
      n.sub.innerHTML = '<b>' + fmt(bc) + '</b> 条未解决 BC · <b>' + fmt(unresolved) + '</b> 条未解决 · ' +
        '<b>' + fmt(total) + '</b> 条 Bug 单';
    }
    if (n.bc) n.bc.textContent = fmt(bc);
    if (n.all) n.all.textContent = fmt(unresolved);
    if (n.search && payload) {
      n.search.setAttribute('href', payload.search_url || (payload.base_url || '#'));
    }
  }

  function markCrTab(scope) {
    var n = crNodes();
    if (!n.tabs) return;
    Array.prototype.forEach.call(n.tabs.querySelectorAll('.ops-dw-tab'), function (t) {
      t.classList.toggle('is-on', t.getAttribute('data-scope') === scope);
    });
  }

  function fetchCrScope(module, scope) {
    var key = state.snap.project_key;
    var cacheKey = key + '|' + module + '|' + scope;
    if (crCache[cacheKey]) {
      cr.payload = crCache[cacheKey];
      setCrHeader(cr.payload, module);
      renderCrBody();
      return;
    }
    cr.payload = null;
    renderCrBody();
    var url = '/api/project/module-crs/' + encodeURIComponent(key) +
      '?module=' + encodeURIComponent(module) + '&scope=' + scope;
    fetch(url, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success') throw new Error(j.error || '取不到该模块的 CR');
        if (cr.module !== module) return;          // 期间换了模块，丢弃旧响应
        crCache[cacheKey] = j.data;
        cr.payload = j.data;
        setCrHeader(j.data, module);
        renderCrBody();
      })
      .catch(function (e) {
        if (cr.module !== module) return;
        cr.payload = null;
        var n = crNodes();
        if (n.list) {
          n.list.innerHTML = '<div class="ops-cr-empty">取不到该模块的 CR（' + esc(e.message || '网络错误') +
            '）。<br>可先用页面下方的 eDART 模块链接查看，或稍后重试。</div>';
        }
      });
  }

  function openCrDrawer(module, opts) {
    var n = crNodes();
    if (!n.drawer || !state.snap) return;
    opts = opts || {};
    cr.lastFocus = document.activeElement;
    cr.module = module;
    cr.scope = opts.scope === 'all' ? 'all' : 'bc';
    cr.focusId = opts.focusId || '';
    cr.payload = crCache[state.snap.project_key + '|' + module + '|' + cr.scope] || null;

    setCrHeader(cr.payload, module);
    markCrTab(cr.scope);
    if (n.mask) n.mask.classList.add('is-open');
    n.drawer.classList.add('is-open');
    n.drawer.setAttribute('aria-hidden', 'false');
    if (n.list) n.list.scrollTop = 0;
    var closeBtn = $('paCrClose');
    if (closeBtn && closeBtn.focus) closeBtn.focus();

    if (cr.payload) renderCrBody(); else fetchCrScope(module, cr.scope);
  }

  function closeCrDrawer() {
    var n = crNodes();
    if (!n.drawer) return;
    n.drawer.classList.remove('is-open');
    n.drawer.setAttribute('aria-hidden', 'true');
    if (n.mask) n.mask.classList.remove('is-open');
    cr.module = '';
    if (cr.lastFocus && cr.lastFocus.focus) { try { cr.lastFocus.focus(); } catch (e) { /* ignore */ } }
  }

  function crDrawerOpen() {
    var d = $('paCrDrawer');
    return !!(d && d.classList.contains('is-open'));
  }

  function bindCrDrawer() {
    var close = $('paCrClose');
    if (close) close.addEventListener('click', closeCrDrawer);
    var mask = $('paCrMask');
    if (mask) mask.addEventListener('click', closeCrDrawer);

    var tabs = $('paCrTabs');
    if (tabs) {
      tabs.addEventListener('click', function (ev) {
        var btn = ev.target.closest ? ev.target.closest('.ops-dw-tab') : null;
        if (!btn) return;
        var scope = btn.getAttribute('data-scope');
        if (!scope || scope === cr.scope || !cr.module) return;
        cr.scope = scope;
        markCrTab(scope);
        var list = $('paCrList');
        if (list) list.scrollTop = 0;
        fetchCrScope(cr.module, scope);
      });
    }

    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && crDrawerOpen()) closeCrDrawer();
    });

    /* 点 CR 行：交给浏览器自己开新标签，这里只补一句反馈 */
    var list = $('paCrList');
    if (list) {
      list.addEventListener('click', function (ev) {
        var row = ev.target.closest ? ev.target.closest('.ops-cr-row') : null;
        if (!row) return;
        var id = row.getAttribute('data-id') || '';
        if (window.showToast) window.showToast('已在 eDART 打开 ' + id, 'success');
      });
    }
  }

  function ago(hours) {
    if (hours == null) return '';
    if (hours < 1) return Math.max(1, Math.round(hours * 60)) + ' 分钟前';
    if (hours < 48) return Math.round(hours * 10) / 10 + ' 小时前';
    return Math.round(hours / 24) + ' 天前';
  }

  /* ---------------- 左侧：项目索引 ---------------- */
  function renderIndex() {
    var list = $('paOpsIndex');
    var count = $('paOpsCount');
    if (!list) return;
    count.textContent = state.projects.length;
    if (!state.projects.length) {
      list.innerHTML = '<li class="ops-index-empty">本地还没有项目快照</li>';
      return;
    }
    list.innerHTML = state.projects.map(function (p) {
      var on = p.key === state.current ? ' is-on' : '';
      return '<li>' +
        '<button type="button" class="ops-index-row' + on + '" data-key="' + esc(p.key) + '">' +
        '<span class="ops-dot is-' + healthLevel(p.health_score).replace('warn', 'warn') + '"></span>' +
        '<span class="ops-index-name">' +
        '<span class="ops-index-key">' + esc(p.key) + '</span>' +
        '<span class="ops-index-sub">' + esc(p.name || '') + (p.age_hours != null ? ' · ' + ago(p.age_hours) : '') + '</span>' +
        '</span>' +
        '<span class="ops-index-score ' + healthLevel(p.health_score) + '">' + p.health_score + '</span>' +
        '</button></li>';
    }).join('');

    Array.prototype.forEach.call(list.querySelectorAll('.ops-index-row'), function (btn) {
      btn.addEventListener('click', function () {
        var key = btn.getAttribute('data-key');
        if (key && key !== state.current) selectProject(key);
      });
    });
  }

  /* ---------------- 30 天双线趋势 ---------------- */
  function lineChart(daily) {
    if (!daily || daily.length < 2) return '<div class="ops-empty">暂无日趋势数据</div>';

    var last = daily.slice(-30);
    var W = 1000, H = 200, padL = 0, padR = 44, padT = 16, padB = 26;
    var innerW = W - padL - padR, innerH = H - padT - padB;

    var maxV = 1;
    last.forEach(function (d) {
      maxV = Math.max(maxV, d.new_count || 0, d.resolved_count || 0);
    });
    // 取整到便于阅读的刻度
    var step = Math.pow(10, Math.floor(Math.log10(maxV)));
    var top = Math.ceil(maxV / step) * step;

    function x(i) { return padL + (last.length === 1 ? 0 : (i / (last.length - 1)) * innerW); }
    function y(v) { return padT + innerH - (Math.min(v, top) / top) * innerH; }

    function path(key) {
      return last.map(function (d, i) {
        return (i === 0 ? 'M' : 'L') + x(i).toFixed(1) + ' ' + y(d[key] || 0).toFixed(1);
      }).join(' ');
    }

    var grid = [0, 0.5, 1].map(function (t) {
      var gy = padT + innerH * t;
      var val = Math.round(top * (1 - t));
      return '<line x1="' + padL + '" x2="' + (W - padR) + '" y1="' + gy.toFixed(1) + '" y2="' + gy.toFixed(1) + '" class="ops-trend-grid"/>' +
        '<text x="' + (W - padR + 8) + '" y="' + (gy + 3).toFixed(1) + '" class="ops-trend-tick" text-anchor="start">' + val + '</text>';
    }).join('');

    var axes = [0, 1, 2, 3, 4].map(function (i) {
      var idx = Math.round((last.length - 1) * (i / 4));
      var d = last[idx];
      return d ? '<span>' + esc((d.date || '').slice(5)) + '</span>' : '<span></span>';
    }).join('');

    var lastD = last[last.length - 1];

    return '<div class="ops-trend-legend">' +
        '<span><i class="ops-keyline is-new"></i>新增</span>' +
        '<span><i class="ops-keyline is-done"></i>解决</span>' +
        '<span class="ops-trend-last">最后一天 <b>' + esc(lastD.date) + '</b> 新增 ' + fmt(lastD.new_count) + ' · 解决 ' + fmt(lastD.resolved_count) + '</span>' +
      '</div>' +
      '<svg class="ops-trend" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" role="img" aria-label="近 30 天新增与解决 CR 趋势">' +
      grid +
      '<path d="' + path('new_count') + '" class="ops-trend-line is-new"/>' +
      '<path d="' + path('resolved_count') + '" class="ops-trend-line is-done"/>' +
      '</svg>' +
      '<div class="ops-trend-axis">' + axes + '</div>';
  }

  /* ---------------- 模块 FAIL 排行 ---------------- */
  function moduleBars(modules) {
    var fails = (modules || []).filter(function (m) { return m.fail; })
      .sort(function (a, b) { return (b.open_bc_count || 0) - (a.open_bc_count || 0); });
    if (!fails.length) return '<div class="ops-empty">所有模块均无未解决 BC</div>';

    var max = Math.max.apply(null, fails.map(function (m) { return m.open_bc_count || 0; })) || 1;
    var head = fails.slice(0, 10);

    return head.map(function (m) {
      var n = m.open_bc_count || 0;
      var pct = Math.max(2, Math.round((n / max) * 100));
      // 模块名本身就是入口：点开 → 该模块的未解决 CR 抽屉
      return '<div class="ops-modrow">' +
        '<button type="button" class="ops-modname" data-module="' + esc(m.module) + '" title="' + esc(m.module) + '">' + esc(m.module) + '</button>' +
        '<span class="ops-modbar" aria-label="' + fmt(n) + ' 个未解决 BC"><i style="width:' + pct + '%"></i></span>' +
        '<span class="ops-modnum">' + fmt(m.open_bc_count) + '</span>' +
        '</div>';
    }).join('') +
      (fails.length > head.length ? '<div class="ops-panel-foot">另有 ' + (fails.length - head.length) + ' 个 FAIL 模块，见完整明细</div>' : '');
  }

  /* ---------------- 未解决 BC 列表 ---------------- */
  function bcTable(list) {
    if (!list || !list.length) return '<div class="ops-empty">没有未解决的 Blocker / Critical</div>';
    var head = list.slice(0, 8);
    return '<div class="ops-bc-head"><span>单号</span><span>标题</span><span>模块</span><span>状态</span></div>' +
      head.map(function (r) {
        var mod = r.module || '';
        return '<div class="ops-bc-row" role="button" tabindex="0"' +
          ' data-module="' + esc(mod) + '" data-id="' + esc(r.id) + '"' +
          ' title="点开该模块未解决 CR，并定位到 ' + esc(r.id) + '">' +
          '<span class="ops-bc-id">' + esc(r.id) + '</span>' +
          '<span class="ops-bc-title" title="' + esc(r.title) + '">' + esc(r.title || '(无标题)') + '</span>' +
          '<span class="ops-bc-mod" title="' + esc(r.module) + '">' + esc(r.module || '') + '</span>' +
          '<span class="ops-bc-status">' + esc(r.status || '') + '</span>' +
          '</div>';
      }).join('') +
      (list.length > head.length ? '<div class="ops-panel-foot">共 ' + list.length + ' 条未解决 BC，见完整明细</div>' : '');
  }

  /* ---------------- 风险决策卡：四问 ---------------- */
  var briefCache = {};

  function briefLevel(v) {
    return { Red: 'danger', Yellow: 'warn', Green: 'good', Gray: 'muted' }[v] || 'muted';
  }

  function briefSevCn(s) {
    return { high: '高', medium: '中', low: '低' }[s] || '';
  }

  function riskBriefHtml(c) {
    if (!c || !c.data_ok) return '';
    var q1 = c.q1 || {}, q2 = c.q2 || {}, q3 = c.q3 || {}, q4 = c.q4 || {};
    var lv = briefLevel(c.verdict);

    var risks = (q1.risks || []).slice(0, 3).map(function (r, i) {
      var sev = briefSevCn(r.severity);
      return '<div class="pa-brief-risk">' +
          '<span class="pa-brief-rk">' + (i + 1) + '</span>' +
          '<div class="pa-brief-rbody">' +
            '<div class="pa-brief-rt">' +
              (sev ? '<span class="pa-brief-sev is-' + esc(r.severity) + '">' + sev + '</span>' : '') +
              esc(r.title || '') +
            '</div>' +
            '<div class="pa-brief-rd">' + esc(r.detail || '') +
              (r.evidence ? '<em class="pa-brief-ev">证据：' + esc(r.evidence) + '</em>' : '') +
            '</div>' +
          '</div>' +
        '</div>';
    }).join('');

    var facts = (q2.facts || []).map(function (f) {
      return '<span class="pa-brief-fact"><i>' + esc(f.label) + '</i>' + esc(f.value) + '</span>';
    }).join('');

    var owners = (q3.owners || []).map(function (o) {
      return '<span class="pa-brief-owner"><b>' + esc(shortDev(o.owner)) + '</b>' +
        '<i>' + fmt(o.count) + ' 条' + (o.blocker ? ' · B ' + o.blocker : '') +
        ' · 最老 ' + o.oldest_days + ' 天</i></span>';
    }).join('');

    // 摘要里带的是系统账号全名，替换成和下面 chip 一致的短名
    var q3say = q3.summary || '';
    (q3.owners || []).forEach(function (o) {
      if (o.owner) q3say = q3say.split(o.owner).join(shortDev(o.owner));
    });

    var impactCn = { at_risk: '会受影响', on_track: '不影响', unknown: '无法判断' }[q4.impact] || '无法判断';
    var impactCls = { at_risk: 'danger', on_track: 'good', unknown: 'muted' }[q4.impact] || 'muted';

    var acts = (c.actions || []).slice(0, 3).map(function (a, i) {
      return '<li>' + esc(a.text || '') +
        '<em>' + esc(a.owner || '项目组') + (a.due ? ' · ' + esc(a.due) : '') + '</em></li>';
    }).join('');

    return '<div class="pa-brief-head">' +
        '<div class="pa-brief-id">' +
          '<div class="pa-brief-title">风险决策卡</div>' +
          '<div class="pa-brief-sub">快照 ' + esc(c.snap_time || '—') +
            (c.snap_lag_hours != null ? ' · ' + Math.round(c.snap_lag_hours) + ' 小时前' : '') +
          '</div>' +
        '</div>' +
        '<div class="pa-brief-verdict is-' + lv + '">' + esc(c.verdict_cn || '') +
          '<em>' + (c.risk_total || 0) + ' 条风险</em>' +
        '</div>' +
      '</div>' +
      '<div class="pa-brief-headline">' + esc(c.headline || '') + '</div>' +

      '<div class="pa-brief-q">' +
        '<div class="pa-brief-qlabel">01 最大风险</div>' +
        '<div class="pa-brief-qbody">' + (risks || '<div class="pa-brief-none">没有需要升级的风险项</div>') + '</div>' +
      '</div>' +

      '<div class="pa-brief-q">' +
        '<div class="pa-brief-qlabel">02 为什么</div>' +
        '<div class="pa-brief-qbody">' +
          '<div class="pa-brief-say">' + esc(q2.summary || '—') + '</div>' +
          (facts ? '<div class="pa-brief-facts">' + facts + '</div>' : '') +
        '</div>' +
      '</div>' +

      '<div class="pa-brief-q">' +
        '<div class="pa-brief-qlabel">03 谁在处理</div>' +
        '<div class="pa-brief-qbody">' +
          '<div class="pa-brief-say">' + esc(q3say || '—') + '</div>' +
          (owners ? '<div class="pa-brief-owners">' + owners + '</div>' : '') +
        '</div>' +
      '</div>' +

      '<div class="pa-brief-q">' +
        '<div class="pa-brief-qlabel">04 是否影响交付</div>' +
        '<div class="pa-brief-qbody">' +
          '<span class="pa-brief-impact is-' + impactCls + '">' + impactCn + '</span>' +
          '<span class="pa-brief-say is-inline">' + esc(q4.summary || '—') + '</span>' +
        '</div>' +
      '</div>' +

      (acts ? '<div class="pa-brief-actions"><div class="pa-brief-qlabel">下一步</div><ol>' + acts + '</ol></div>' : '');
  }

  function loadRiskBrief(key, stamp) {
    var box = $('paRiskBrief');
    if (!box) return;
    var ck = key + '|' + (stamp || '');
    if (briefCache[ck]) { box.innerHTML = riskBriefHtml(briefCache[ck]); return; }
    box.innerHTML = '<div class="pa-brief-skel">正在生成四问…</div>';
    fetch('/api/project/risk-brief?project_key=' + encodeURIComponent(key), { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success' || !j.data || !j.data.data_ok) {
          var cur = $('paRiskBrief');
          if (cur) cur.innerHTML = '';
          return;
        }
        briefCache[ck] = j.data;
        var el = $('paRiskBrief');
        // 用户可能已经切到别的项目，只有容器还在当前项目时才写
        if (el && state.current === key) el.innerHTML = riskBriefHtml(j.data);
      })
      .catch(function () {
        var cur = $('paRiskBrief');
        if (cur) cur.innerHTML = '';
      });
  }

  /* ---------------- 右侧：项目详情 ---------------- */
  function renderDetail() {
    var box = $('paOpsDetail');
    if (!box) return;
    var snap = state.snap;
    if (!snap) {
      box.innerHTML = '<div class="ops-panel ops-detail-empty"><div class="ops-empty">选中左侧任一项目，或输入项目 Key 生成快照</div></div>';
      return;
    }

    var stats = snap.stats || {};
    var total = snap.total || stats.total || 0;
    var unresolved = stats.unresolved || 0;
    var bc = stats.bc_unresolved || 0;
    var fail = stats.fail || 0;
    var passm = stats.pass || 0;
    var mods = fail + passm;
    var resolveRate = total ? Math.round(((total - unresolved) / total) * 1000) / 10 : 0;
    var latest = state.projects.filter(function (p) { return p.key === snap.project_key; })[0] || {};
    var nonBug = snap.non_bug_total;
    var scopeNote = nonBug == null ? '' :
      '<div class="ops-meta ops-scope-note">统计口径：只计 Bug 单；另有 ' + fmt(nonBug) +
      ' 条需求 / 任务 / checklist 等非 Bug 单不计入评分</div>';

    box.innerHTML =
      '<header class="ops-detail-head">' +
        '<div>' +
          '<h1 class="ops-h1">' + esc(snap.project_name || snap.project_key) + '</h1>' +
          '<div class="ops-meta"><span class="ops-mono">' + esc(snap.project_key) + '</span>' +
            ' · 快照 <span class="ops-mono">' + esc(snap.generated_at || '') + '</span>' +
            (latest.age_hours != null ? ' · ' + ago(latest.age_hours) : '') +
          '</div>' +
        '</div>' +
        '<div class="ops-head-actions">' +
          '<button type="button" class="ops-btn ops-btn-ghost ops-btn-sm" id="paOpsDetailMore">未解决明细</button>' +
          '<button type="button" class="ops-btn ops-btn-ghost ops-btn-sm" id="paOpsFullDetail">完整明细</button>' +
        '</div>' +
      '</header>' +

      /* 风险决策卡：老板要的四问，默认展开在首屏第一屏 */
      '<section class="ops-panel ops-section pa-brief" id="paRiskBrief"></section>' +

      /* 阶段门禁：这一关的准入项、证据与签核 */
      '<section class="ops-panel ops-section pa-gate" id="paGatesCard"></section>' +

      '<div class="ops-stats">' +
        '<div class="ops-stat"><span class="ops-stat-num">' + fmt(total) + '</span><span class="ops-stat-label">Bug 单</span></div>' +
        '<div class="ops-stat"><span class="ops-stat-num">' + fmt(unresolved) + '</span><span class="ops-stat-label">未解决</span></div>' +
        '<div class="ops-stat"><span class="ops-stat-num is-accent">' + fmt(bc) + '</span><span class="ops-stat-label">未解决 BC</span></div>' +
        '<div class="ops-stat"><span class="ops-stat-num">' + fmt(fail) + '<small> / ' + fmt(mods) + '</small></span><span class="ops-stat-label">FAIL 模块</span></div>' +
      '</div>' + scopeNote +

      '<section class="ops-panel ops-section">' +
        '<div class="ops-panel-head"><span class="ops-panel-title">近 30 天新增与解决</span>' +
          '<span class="ops-panel-note">解决率 ' + resolveRate + '%</span></div>' +
        lineChart(snap.daily_stats) +
      '</section>' +

      '<section class="ops-panel ops-section">' +
        '<div class="ops-panel-head"><span class="ops-panel-title">FAIL 模块 · 未解决 BC 数</span>' +
          '<span class="ops-panel-note">' + fail + ' / ' + mods + ' 模块</span></div>' +
        '<div class="ops-modlist">' + moduleBars(snap.modules) + '</div>' +
      '</section>' +

      '<section class="ops-panel ops-section">' +
        '<div class="ops-panel-head"><span class="ops-panel-title">未解决 Blocker / Critical</span>' +
          '<span class="ops-panel-note">' + (snap.unresolved_bc || []).length + ' 条</span></div>' +
        bcTable(snap.unresolved_bc) +
      '</section>' +

      /* v10.9 行动台账：只读跨期状态，生成日报/周报后自动累积 */
      '<section class="ops-panel ops-section pa-ledger-card">' +
        '<div class="pa-ledger-head">' +
          '<div><h3>行动台账</h3>' +
            '<div class="pa-ledger-sub">跨期结转、逾期与关闭，只读视图</div>' +
            '<div class="pa-ledger-sub" id="paLedgerCommitNote"></div></div>' +
          '<div class="pa-ledger-kpis" id="paLedgerKpis">' +
            '<span><b id="paLedgerOpen">–</b> open</span>' +
            '<span class="warn"><b id="paLedgerOverdue">–</b> overdue</span>' +
            '<span class="ok"><b id="paLedgerCleared">–</b> cleared</span>' +
            '<span><b id="paLedgerRate">–</b> 兑现率</span>' +
          '</div>' +
        '</div>' +
        '<div class="pa-ledger-table" id="paLedgerTable"></div>' +
        '<div class="pa-ledger-empty" id="paLedgerEmpty">暂无行动台账；生成一次日报后开始记录。</div>' +
      '</section>' +

      /* 外部依赖：人工维护的因果台账，回答「Gate 为什么在滑」 */
      '<section class="ops-panel ops-section" id="paDepsCard"></section>' +

      /* 转型成效：只算产出（提前量/闭环/工时/签核），不算「生成了多少报告」 */
      '<section class="ops-panel ops-section pa-oc" id="paOutcomeCard"></section>';

    var more = $('paOpsDetailMore');
    if (more) {
      more.addEventListener('click', function () {
        // 打开整个项目的未解决明细抽屉（module='*'，后端按项目口径汇总）
        openCrDrawer('*', { scope: 'all' });
      });
    }
    var full = $('paOpsFullDetail');
    if (full) {
      full.addEventListener('click', function () {
        if (window.PaDetail) window.PaDetail.show();
      });
    }
    if (window.PaActionLedger) window.PaActionLedger.load(snap.project_key);
    if (window.PaDependencies) window.PaDependencies.load(snap.project_key);
    loadRiskBrief(snap.project_key, snap.built_ts || snap.generated_at);
    if (window.PaGates) window.PaGates.load(snap.project_key);
    if (window.PaOutcome) window.PaOutcome.load(snap.project_key);

    /* BC 表整行：点开该模块的未解决 CR，并定位到这一条 */
    var bctable = box.querySelector('.ops-bc-table') || box;
    if (bctable) {
      var openFromRow = function (row) {
        var mod = row.getAttribute('data-module');
        var id = row.getAttribute('data-id');
        if (mod) openCrDrawer(mod, { scope: 'all', focusId: id || '' });
      };
      bctable.addEventListener('click', function (ev) {
        var row = ev.target.closest ? ev.target.closest('.ops-bc-row') : null;
        if (row) openFromRow(row);
      });
      bctable.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Enter' && ev.key !== ' ') return;
        var row = ev.target.closest ? ev.target.closest('.ops-bc-row') : null;
        if (!row) return;
        ev.preventDefault();
        openFromRow(row);
      });
    }

    /* 模块榜：模块名 → 该模块未解决 CR 抽屉 */
    var modlist = box.querySelector('.ops-modlist');
    if (modlist) {
      modlist.addEventListener('click', function (ev) {
        var btn = ev.target.closest ? ev.target.closest('.ops-modname') : null;
        if (!btn) return;
        var mod = btn.getAttribute('data-module');
        if (mod) openCrDrawer(mod);
      });
    }
  }

  /* ---------------- 取数 ---------------- */
  function loadOverview() {
    return fetch('/api/project/overview', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        state.projects = (j && j.data && j.data.projects) || [];
        renderIndex();
        return state.projects;
      })
      .catch(function () { return []; });
  }

  function loadSnapshot(key) {
    if (snapCache[key]) { state.snap = snapCache[key]; renderDetail(); return Promise.resolve(); }
    return fetch('/api/project/snapshot/' + encodeURIComponent(key), { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success') throw new Error(j.error || '快照不存在');
        snapCache[key] = j.data;
        state.snap = j.data;
        renderDetail();
      })
      .catch(function () {
        state.snap = null;
        renderDetail();
        var box = $('paOpsDetail');
        if (box) {
          box.innerHTML = '<div class="ops-panel ops-detail-empty"><div class="ops-empty">' +
            esc(key) + ' 还没有快照，输入 Key 后点「生成」拉取一次</div></div>';
        }
      });
  }

  function selectProject(key) {
    if (crDrawerOpen()) closeCrDrawer();
    state.current = key;
    renderIndex();
    var input = $('paProjectInput');
    if (input) input.value = key;
    try { localStorage.setItem('pa_last_project', key); } catch (e) { /* ignore */ }
    return loadSnapshot(key);
  }

  /* 查询拿到的新快照直接落地：原地刷新值班台，不再发第二次请求、也不换版式
     （换版式会让页面高度骤变，视觉上像跳到了另一个页面） */
  function renderFromSnap(snap) {
    if (!snap || !snap.project_key) return;
    if (crDrawerOpen()) closeCrDrawer();
    var key = snap.project_key;
    var st = snap.stats || {};
    var score = (snap.health && snap.health.score != null) ? snap.health.score : null;
    snapCache[key] = snap;
    state.current = key;
    state.snap = snap;

    var found = false;
    for (var i = 0; i < state.projects.length; i++) {
      if (state.projects[i].key !== key) continue;
      var p = state.projects[i];
      if (st.total != null) p.total = st.total;
      if (st.unresolved != null) p.unresolved = st.unresolved;
      if (st.bc_unresolved != null) p.bc_unresolved = st.bc_unresolved;
      if (st.fail != null) p.fail_modules = st.fail;
      if (st.pass != null) p.pass_modules = st.pass;
      if (score != null) p.health_score = score;
      p.generated_at = snap.generated_at;
      p.age_hours = 0;
      found = true;
      break;
    }
    if (!found) {
      state.projects.unshift({
        key: key, name: snap.project_name || key,
        total: st.total, unresolved: st.unresolved,
        bc_unresolved: st.bc_unresolved,
        fail_modules: st.fail, pass_modules: st.pass,
        health_score: score, generated_at: snap.generated_at, age_hours: 0
      });
    }
    renderIndex();
    renderDetail();
    try { localStorage.setItem('pa_last_project', key); } catch (e) { /* ignore */ }
  }

  /* 首屏若没有真正在跑的任务，把遗留的初始进度条收起来 */
  function clearIdleProgress() {
    var p = $('paProgress');
    if (!p) return;
    var bar = p.querySelector('.pa-bar > i');
    var track = bar && bar.parentElement ? bar.parentElement.getBoundingClientRect().width : 0;
    var fill = bar ? bar.getBoundingClientRect().width : 0;
    if (!track || fill / track < 0.05) p.classList.remove('show');
  }

  function boot(preferred) {
    var idx = $('paOpsIndex');
    if (!idx) return;
    bindCrDrawer();
    loadOverview().then(function (projects) {
      window.setTimeout(clearIdleProgress, 400);
      if (!projects.length) { renderDetail(); return; }
      var key = preferred && projects.some(function (p) { return p.key === preferred; })
        ? preferred
        : projects[0].key;
      return selectProject(key);
    });
  }

  /* ---------------- 绑定 ---------------- */
  window.PaOps = { boot: boot, select: selectProject, refresh: loadOverview, renderFromSnap: renderFromSnap };

  document.addEventListener('DOMContentLoaded', function () {
    /* 索引底部的「项目 Key / 生成」与顶栏查询做同一件事，
       已删除；换 Key 一律走 paProjectInput + paLoadBtn。 */
  });
})();

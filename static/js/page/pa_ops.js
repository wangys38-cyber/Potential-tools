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
    if (score >= 75) return 'good';
    if (score >= 45) return 'warn';
    return 'danger';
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
      return '<line x1="' + padL + '" x2="' + (W - padR) + '" y1="' + gy.toFixed(1) + '" y2="' + gy.toFixed(1) + '" class="ops-trend-grid"/>';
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
      var w = Math.max(2, Math.round(((m.open_bc_count || 0) / max) * 100));
      return '<div class="ops-modrow">' +
        '<span class="ops-modname" title="' + esc(m.module) + '">' + esc(m.module) + '</span>' +
        '<span class="ops-modbar"><i style="width:' + w + '%"></i></span>' +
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
        return '<div class="ops-bc-row">' +
          '<span class="ops-bc-id">' + esc(r.id) + '</span>' +
          '<span class="ops-bc-title" title="' + esc(r.title) + '">' + esc(r.title || '(无标题)') + '</span>' +
          '<span class="ops-bc-mod" title="' + esc(r.module) + '">' + esc(r.module || '') + '</span>' +
          '<span class="ops-bc-status">' + esc(r.status || '') + '</span>' +
          '</div>';
      }).join('') +
      (list.length > head.length ? '<div class="ops-panel-foot">共 ' + list.length + ' 条未解决 BC，见完整明细</div>' : '');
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
          '<button type="button" class="ops-btn ops-btn-ghost ops-btn-sm" id="paOpsDetailMore">完整明细</button>' +
        '</div>' +
      '</header>' +

      '<div class="ops-stats">' +
        '<div class="ops-stat"><span class="ops-stat-num">' + fmt(total) + '</span><span class="ops-stat-label">CR 总数</span></div>' +
        '<div class="ops-stat"><span class="ops-stat-num">' + fmt(unresolved) + '</span><span class="ops-stat-label">未解决</span></div>' +
        '<div class="ops-stat"><span class="ops-stat-num is-accent">' + fmt(bc) + '</span><span class="ops-stat-label">未解决 BC</span></div>' +
        '<div class="ops-stat"><span class="ops-stat-num">' + fmt(fail) + '<small> / ' + fmt(mods) + '</small></span><span class="ops-stat-label">FAIL 模块</span></div>' +
      '</div>' +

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
      '</section>';

    var more = $('paOpsDetailMore');
    if (more) {
      more.addEventListener('click', function () {
        var input = $('paProjectInput');
        var btn = $('paLoadBtn');
        if (input) input.value = snap.project_key;
        if (btn) btn.click();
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
    state.current = key;
    renderIndex();
    var input = $('paProjectInput');
    if (input) input.value = key;
    try { localStorage.setItem('pa_last_project', key); } catch (e) { /* ignore */ }
    return loadSnapshot(key);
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
  window.PaOps = { boot: boot, select: selectProject, refresh: loadOverview };

  document.addEventListener('DOMContentLoaded', function () {
    var go = $('paOpsGo');
    var keyInput = $('paOpsKey');
    if (go && keyInput) {
      var submit = function () {
        var key = keyInput.value.trim().toUpperCase();
        if (!key) return;
        keyInput.value = '';
        var exists = state.projects.some(function (p) { return p.key === key; });
        if (exists) { selectProject(key); return; }
        // 没有快照：交给原有“查询”流程去拉取
        var input = $('paProjectInput');
        var btn = $('paLoadBtn');
        if (input) input.value = key;
        if (btn) btn.click();
      };
      go.addEventListener('click', submit);
      keyInput.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); submit(); }
      });
    }
  });
})();

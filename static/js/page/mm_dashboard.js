/* /multi-monitor — 项目组合值班台
   只读 /api/project/overview 的真实快照；同步动作走 /api/project/multi-monitor。 */
(function () {
  'use strict';

  var state = {
    projects: [],
    selectedKey: '',
    loading: false,
    syncing: false,
    insights: { trends: {}, plans: {}, coverage: null, plan_count: 0, project_count: 0 },
    insightsError: false,
    projectInfo: null,
    infoFetched: false
  };

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v) {
    var n = Number(v);
    if (!isFinite(n)) return '–';
    return new Intl.NumberFormat('en-US').format(n);
  }

  function pct(v) {
    var n = Number(v);
    if (!isFinite(n)) return '–';
    return n.toFixed(1) + '%';
  }

  function age(v) {
    var n = Number(v);
    if (!isFinite(n)) return '–';
    return n.toFixed(1) + 'h';
  }

  function healthClass(score) {
    var n = Number(score);
    if (!isFinite(n)) return '';
    if (n < 60) return 'negative';
    if (n < 80) return 'warning';
    return 'positive';
  }

  function trendInfo(p) {
    var t = p && p.trend;
    if (!t || !t.direction || t.direction === 'unknown') {
      return {
        dir: 'unknown',
        glyph: '–',
        label: '无历史',
        note: '仅 1 次快照',
        title: '趋势需要至少 2 次快照'
      };
    }
    var delta = Number(t.delta_score);
    if (!isFinite(delta)) delta = 0;
    var sign = delta > 0 ? '+' + delta : String(delta);
    var glyph = t.direction === 'up' ? '↗' : (t.direction === 'down' ? '↘' : '→');
    var note = sign + ' 分 · ' + (t.points || 0) + ' 次';
    var title = (t.points || 0) + ' 次快照 ' + (t.first || '') + ' → ' + (t.last || '') +
      '；健康 ' + (t.first_health != null ? t.first_health : '–') + ' → ' +
      (t.last_health != null ? t.last_health : '–') +
      '；未解决 ' + num(t.first_unresolved) + ' → ' + num(t.last_unresolved) +
      '；预判 ' + (t.outlook || '');
    return {
      dir: t.direction,
      glyph: glyph,
      label: t.label || '持平',
      note: note,
      title: title
    };
  }

  function trendMarkup(p) {
    var t = trendInfo(p);
    return '<span class="mmp-trend ' + t.dir + '" title="' + esc(t.title) + '" aria-label="趋势预判：' + esc(t.label) + '，' + esc(t.note) + '">' +
      '<b><i>' + t.glyph + '</i>' + esc(t.label) + '</b>' +
      '<small>' + esc(t.note) + '</small>' +
    '</span>';
  }

  function shortDate(value) {
    var m = String(value || '').match(/(\d{4})-(\d{2})-(\d{2})/);
    return m ? m[2] + '-' + m[3] : '';
  }

  function timeLabel(value) {
    var m = String(value || '').match(/(\d{4})-(\d{2})-(\d{2})\s+(\d{2}):(\d{2})/);
    if (!m) return value ? String(value) : '';
    return m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5];
  }

  function projectHref(key) {
    return '/project/' + encodeURIComponent(key || '').toUpperCase();
  }

  function showToast(message) {
    var el = $('mmpToast');
    if (!el) return;
    el.textContent = message;
    el.classList.add('is-visible');
    clearTimeout(showToast.timer);
    showToast.timer = setTimeout(function () { el.classList.remove('is-visible'); }, 2200);
  }

  function showBanner(message) {
    var el = $('mmpBanner');
    if (!el) return;
    el.textContent = message;
    el.classList.add('is-visible');
  }

  function clearBanner() {
    var el = $('mmpBanner');
    if (!el) return;
    el.textContent = '';
    el.classList.remove('is-visible');
  }

  function renderKpis(projects) {
    var total = projects.length;
    var open = 0, bc = 0, fail = 0, modules = 0, scoreSum = 0, riskCount = 0;
    projects.forEach(function (p) {
      open += Number(p.unresolved) || 0;
      bc += Number(p.bc_unresolved) || 0;
      fail += Number(p.fail_modules) || 0;
      modules += Number(p.modules) || 0;
      scoreSum += Number(p.health_score) || 0;
      if (Number(p.health_score) < 60) riskCount += 1;
    });

    var avg = total ? Math.round(scoreSum / total) : 0;
    $('mmpKpiHealth').textContent = total ? String(avg) : '–';
    $('mmpKpiOpen').textContent = num(open);
    $('mmpKpiBc').textContent = num(bc);
    $('mmpKpiFail').textContent = num(fail);

    var healthNote = $('mmpKpiHealthNote');
    if (total) {
      healthNote.textContent = riskCount
        ? riskCount + ' 个项目低于 60'
        : '没有项目低于 60';
      healthNote.classList.toggle('is-negative', riskCount > 0);
    } else {
      healthNote.textContent = '等待快照';
      healthNote.classList.remove('is-negative');
    }

    $('mmpKpiOpenNote').textContent = total ? '跨 ' + total + ' 个项目' : '跨项目合计';
    $('mmpKpiBcNote').textContent = open ? '占未解决 ' + pct(bc / open * 100) : '按严重度统计';
    $('mmpKpiFailNote').textContent = modules ? num(fail) + ' / ' + num(modules) + ' 个模块' : '模块状态';

    var planned = projects.filter(function (p) { return p.plan; });
    var planDue = 0, planOn = 0, planOverdue = 0;
    planned.forEach(function (p) {
      planDue += Number(p.plan.due) || 0;
      planOn += Number(p.plan.on_time) || 0;
      planOverdue += Number(p.plan.overdue) || 0;
    });
    var coverage = state.insights.coverage || null;
    var planRate = planDue ? Math.round(planOn / planDue * 100) : null;
    $('mmpKpiPlan').textContent = planRate === null ? '–' : planRate + '%';
    var planNote = $('mmpKpiPlanNote');
    var planCard = $('mmpKpiPlanCard');
    if (planned.length) {
      var coverageText = coverage
        ? coverage.linked_count + '/' + coverage.project_count + ' 项目 · '
        : '';
      var lead = coverageText + (planDue
        ? planOn + '/' + planDue + ' 节点'
        : '暂无到期节点');
      planNote.innerHTML = esc(lead) + (planDue
        ? (planOverdue
          ? ' · <span class="mmp-kpi-note-alert">' + planOverdue + ' 逾期</span>'
          : ' · 0 逾期')
        : '');
      planNote.classList.remove('is-negative');
      if (planCard) {
        planCard.classList.remove('is-empty');
        planCard.setAttribute('aria-label', '查看软件计划达成明细：' +
          (coverage ? coverage.linked_count + '/' + coverage.project_count + ' 个项目已关联，' : '') +
          (planDue ? planOn + '/' + planDue + ' 节点按期，' + planOverdue + ' 个逾期' : '暂无到期节点'));
      }
    } else {
      planNote.textContent = state.insightsError ? '计划读取失败' : '尚无关联计划';
      planNote.classList.remove('is-negative');
      if (planCard) {
        planCard.classList.add('is-empty');
        planCard.setAttribute('aria-label', '查看软件计划达成明细');
      }
    }
  }

  function chartRow(p, index) {
    var score = Number(p.health_score);
    var width = isFinite(score) ? Math.max(0, Math.min(100, score)) : 0;
    var status = healthClass(score);
    var key = p.key || '';
    return '<button class="mmp-row" type="button" data-key="' + esc(key) + '" aria-label="打开 ' + esc(p.name || key) + '">' +
      '<span class="mmp-rank">' + String(index + 1).padStart(2, '0') + '</span>' +
      '<span class="mmp-project"><b>' + esc(p.name || key) + '</b><small>' + esc(key) + '</small></span>' +
      '<span class="mmp-bullet" aria-hidden="true">' +
        '<span class="mmp-bullet-fill ' + status + '" style="width:' + width + '%"></span>' +
        '<i class="tick tick-60"></i><i class="tick tick-80"></i>' +
      '</span>' +
      '<span class="mmp-score ' + status + '">' + (isFinite(score) ? score : '–') + '</span>' +
      '<span class="mmp-row-meta">' +
        '<span class="mmp-metric"><b>' + num(p.bc_unresolved) + '</b><small>BC</small></span>' +
        '<span class="mmp-metric"><b>' + num(p.fail_modules) + '/' + num(p.modules) + '</b><small>FAIL</small></span>' +
        trendMarkup(p) +
        '<span class="mmp-age">' + age(p.age_hours) + '</span>' +
      '</span>' +
    '</button>';
  }

  function watchItem(p, index) {
    var key = p.key || '';
    var t = trendInfo(p);
    var reason = num(p.bc_unresolved) + ' 个未解决 BC · ' +
      num(p.fail_modules) + '/' + num(p.modules) + ' 个模块 FAIL';
    return '<li>' +
      '<button class="mmp-watch-item" type="button" data-watch-key="' + esc(key) + '">' +
        '<span class="mmp-watch-name"><b><i class="mmp-watch-rank">' + String(index + 1).padStart(2, '0') + '</i>' + esc(p.name || key) + '</b><small>' + esc(key) + '</small></span>' +
        '<span class="mmp-watch-score">' + esc(p.health_score) + '</span>' +
        '<span class="mmp-watch-reason">' + reason +
          '<i class="mmp-watch-trend ' + t.dir + '">' + t.glyph + ' ' + esc(t.label) + '</i>' +
        '</span>' +
      '</button>' +
    '</li>';
  }

  function detailRow(p, index) {
    var key = p.key || '';
    var status = healthClass(p.health_score);
    var gateHtml = '';
    if (p.next_gate) {
      var gd = Number(p.next_gate.days_left);
      var gTail = gd < 0 ? ('已过 ' + Math.abs(gd) + ' 天') : ('剩 ' + gd + ' 天');
      gateHtml = '<span' + (gd <= 5 ? ' class="mmp-d-alert"' : '') +
        '><i class="mmp-d-label">Gate</i>' + esc(p.next_gate.name) + ' ' + gTail + '</span>';
    }
    var commitHtml = '';
    if (p.commitment && p.commitment.overdue) {
      commitHtml = '<span class="mmp-d-alert"><i class="mmp-d-label">承诺逾期</i>' +
        p.commitment.overdue +
        (p.commitment.worst_overdue_days ? (' · 最久 ' + p.commitment.worst_overdue_days + ' 天') : '') +
        '</span>';
    }
    var depHtml = '';
    if (p.dependencies && p.dependencies.short) {
      depHtml = '<span' + (p.dependencies.breached > 0 ? ' class="mmp-d-alert"' : '') +
        '><i class="mmp-d-label">依赖</i>' + esc(p.dependencies.short) + '</span>';
    }
    var fcHtml = '';
    if (p.forecast && p.forecast.short) {
      var fcBad = (p.forecast.verdict === 'slip' || p.forecast.verdict === 'impossible');
      fcHtml = '<span' + (fcBad ? ' class="mmp-d-alert"' : '') +
        '><i class="mmp-d-label">外推</i>' + esc(p.forecast.short) + '</span>';
    }
    return '<div class="mmp-d-row" role="button" tabindex="0" data-key="' + esc(key) + '" aria-label="打开 ' + esc(p.name || key) + '">' +
      '<div class="mmp-d-project"><i class="mmp-d-rank">' + String(index + 1).padStart(2, '0') + '</i><b>' + esc(p.name || key) + '</b><small>' + esc(key) + '</small></div>' +
      '<div class="mmp-d-metrics">' +
        '<span class="mmp-d-health"><i class="mmp-d-label">健康</i><i class="mmp-dot ' + status + '"></i>' + esc(p.health_score) + '</span>' +
        '<span class="mmp-d-muted"><i class="mmp-d-label">CR</i>' + num(p.total) + '</span>' +
        '<span><i class="mmp-d-label">未解决</i>' + num(p.unresolved) + '</span>' +
        '<span><i class="mmp-d-label">BC</i>' + num(p.bc_unresolved) + '</span>' +
        '<span><i class="mmp-d-label">FAIL</i>' + num(p.fail_modules) + '/' + num(p.modules) + '</span>' +
        '<span><i class="mmp-d-label">解决率</i>' + pct(p.resolve_rate) + '</span>' +
        '<span><i class="mmp-d-label">通过率</i>' + pct(p.pass_rate) + '</span>' +
        gateHtml +
        commitHtml +
        depHtml +
        fcHtml +
        '<span class="mmp-d-muted"><i class="mmp-d-label">快照</i>' + age(p.age_hours) + '</span>' +
      '</div>' +
    '</div>';
  }

  function planRow(p) {
    var plan = p && p.plan;
    if (!plan) return '';
    var modules = (plan.modules || []).map(function (m) {
      var dotClass = m.state === 'danger' ? 'negative' : (m.state === 'warning' ? 'warning' : (m.state === 'good' ? 'positive' : ''));
      var value = m.due ? m.on_time + '/' + m.due : '—';
      return '<span class="mmp-plan-cat"><i class="mmp-dot ' + dotClass + '"></i>' +
        esc(m.name) + ' <b>' + value + '</b></span>';
    }).join('');

    var gaps = [];
    if (plan.overdue) gaps.push('<b class="negative">' + plan.overdue + ' 逾期</b>');
    if (plan.late) gaps.push('<b class="warning">' + plan.late + ' 延期</b>');
    if (!gaps.length) gaps.push('<b class="positive">无缺口</b>');

    var scoreValue = plan.due ? plan.on_time + '/' + plan.due : '—';
    var scoreNote = plan.due ? '按期 ' + plan.rate + '%' : '尚未到期';
    var nextText = plan.next ? (plan.next.name + (plan.next.date ? ' · ' + shortDate(plan.next.date) : '')) : '暂无';
    var key = p.key || '';
    var projectHref = key ? '/project/' + encodeURIComponent(key.toUpperCase()) : '';
    var links = projectHref
      ? '<span class="mmp-plan-actions">' +
          '<a href="' + esc(projectHref) + '" title="打开项目工作台">项目工作台</a>' +
          '<span aria-hidden="true">·</span>' +
          '<a href="/plan-generator?project=' + esc(encodeURIComponent(key.toUpperCase())) + '" title="打开计划生成器">计划生成器</a>' +
        '</span>'
      : '';

    return '<div class="mmp-plan-row" data-plan-key="' + esc(key) + '">' +
      '<div class="mmp-plan-project">' +
        '<div class="mmp-plan-head"><b>' + esc(p.name || key) + '</b>' + links + '</div>' +
        '<small class="mmp-plan-id">' + esc(key) + ' · ' + esc(plan.name) + '</small>' +
      '</div>' +
      '<div class="mmp-plan-cats">' + modules + '</div>' +
      '<div class="mmp-plan-figures">' +
        '<div class="mmp-plan-score"><b>' + scoreValue + '</b><small>' + scoreNote + '</small></div>' +
        '<div class="mmp-plan-gap">' + gaps.join(' · ') + '<small>' + (plan.due ? plan.due + ' 个节点已到期' : '尚无到期节点') + '</small></div>' +
      '</div>' +
      '<div class="mmp-plan-next" title="' + esc(nextText) + '"><small>下一节点</small><b>' + esc(nextText) + '</b></div>' +
    '</div>';
  }

  function renderPlans(projects) {
    var list = $('mmpPlans');
    var meta = $('mmpPlansMeta');
    var unlinked = $('mmpPlansUnlinked');
    if (!list || !meta) return;

    var coverage = state.insights.coverage || null;
    var planned = projects.filter(function (p) { return p.plan; });
    meta.textContent = coverage
      ? coverage.linked_count + ' / ' + coverage.project_count + ' 个项目已关联计划'
      : planned.length + ' / ' + projects.length + ' 个项目已关联计划';

    if (!planned.length) {
      list.innerHTML = '<div class="mmp-plans-empty">' +
        (state.insightsError
          ? '计划数据读取失败，趋势与健康数据不受影响。'
          : '还没有关联到项目计划。在计划生成器里选择关联项目后，这里会显示计划。') +
        '</div>';
      unlinked.textContent = state.insightsError ? '' : coverageNote(coverage, projects);
      return;
    }

    list.innerHTML = planned.map(planRow).join('');
    unlinked.textContent = coverageNote(coverage, projects);
  }

  function coverageNote(coverage, projects) {
    if (!coverage) {
      var missing = projects.filter(function (p) { return !p.plan; }).map(function (p) { return p.name || p.key; });
      return missing.length ? '无计划：' + missing.join('、') : '';
    }
    var parts = [];
    if (coverage.no_plan_projects && coverage.no_plan_projects.length) {
      parts.push('无计划：' + coverage.no_plan_projects.join('、'));
    }
    if (coverage.unlinked_projects && coverage.unlinked_projects.length) {
      parts.push('计划未关联：' + coverage.unlinked_projects.join('、'));
    }
    if (coverage.unlinked_plans && coverage.unlinked_plans.length) {
      parts.push('未匹配计划：' + coverage.unlinked_plans.map(function (p) { return p.plan_name || p.plan_id; }).join('、'));
    }
    if (coverage.invalid_links && coverage.invalid_links.length) {
      parts.push('显式关联失效：' + coverage.invalid_links.map(function (p) {
        return (p.plan_name || p.plan_id) + ' → ' + p.project_key;
      }).join('、'));
    }
    return parts.join('；');
  }

  function jumpToPlans() {
    var title = $('mmpPlansTitle');
    if (!title) return;
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    title.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    title.setAttribute('tabindex', '-1');
    try { title.focus({ preventScroll: true }); } catch (e) { title.focus(); }
  }

  function emptyMarkup() {
    return '<div class="mmp-empty">' +
      '还没有本地快照。先同步一个项目，刻度才会出现。' +
      '<div class="mmp-empty-action"><button class="mmp-btn mmp-btn-primary" type="button" data-open-sync>同步项目</button></div>' +
    '</div>';
  }

  function sparkSvg(values) {
    if (!values || values.length < 2) return '<span>—</span>';
    var w = 120, h = 22;
    var lo = Math.min.apply(null, values);
    var hi = Math.max.apply(null, values);
    var range = hi - lo || 1;
    var points = values.map(function (v, i) {
      var x = 2 + i * (w - 4) / (values.length - 1);
      var y = h - 3 - (Number(v) - lo) * (h - 6) / range;
      return x.toFixed(1) + ',' + y.toFixed(1);
    }).join(' ');
    return '<svg viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none" aria-hidden="true">' +
      '<polyline points="' + points + '" fill="none" stroke="rgba(111,155,181,.6)" stroke-width="1.4" vector-effect="non-scaling-stroke"/>' +
      '</svg>';
  }

  function eblRow(p) {
    var ebl = p.ebl || {};
    var key = p.key || '';
    var has = ebl.available && ebl.latest_value != null;
    var unit = ebl.unit || '天';
    var value = has ? Number(ebl.latest_value).toFixed(2) : '—';
    var delta = ebl.latest_delta == null ? '—'
      : (Number(ebl.latest_delta) > 0 ? '+' : '') + Number(ebl.latest_delta).toFixed(2) + ' ' + unit;
    var deltaClass = ebl.latest_delta == null ? '' : (Number(ebl.latest_delta) > 0 ? 'is-up' : (Number(ebl.latest_delta) < 0 ? 'is-down' : ''));
    var statusMap = { ok: '正常', running: '同步中', auth_required: '需登录', error: '失败', never: '未同步', not_configured: '未配置' };
    var status = statusMap[ebl.sync_status] || ebl.sync_status || '未同步';
    var statusClass = ebl.sync_status === 'ok' ? 'is-ok'
      : ((ebl.sync_status === 'auth_required' || ebl.sync_status === 'running') ? 'is-warn'
      : (ebl.sync_status === 'error' ? 'is-error' : ''));
    var linkText = ebl.configured ? '查看' : '配置';
    var unset = !ebl.configured && !has;
    var valueHtml = has
      ? value + '<small>' + esc(unit) + '</small><small class="mmp-ebl-ver">' + esc(ebl.latest_firmware || '') + '</small>'
      : (unset ? '未配置' : '—<small class="mmp-ebl-ver">无固件数据</small>');
    return '<div class="mmp-ebl-row' + (unset ? ' is-unset' : '') + '">' +
      '<div class="mmp-ebl-project"><b>' + esc(p.name || key) + '</b><small>' + esc(key) + '</small></div>' +
      '<div class="mmp-ebl-value' + (has ? '' : ' is-empty') + '">' + valueHtml + '</div>' +
      '<div class="mmp-ebl-delta ' + deltaClass + '">' + esc(delta) + '</div>' +
      '<div class="mmp-ebl-spark">' + (has ? sparkSvg(ebl.spark || []) : '') + '</div>' +
      '<div class="mmp-ebl-time">' + esc(ebl.source_as_of || '—') + '</div>' +
      '<div class="mmp-ebl-side"><span class="mmp-ebl-state ' + statusClass + '" title="' + esc(ebl.sync_message || '') + '">' + esc(status) + '</span>' +
        '<a class="mmp-ebl-link" href="/ebl?project=' + encodeURIComponent(key) + '">' + linkText + '</a></div>' +
    '</div>';
  }

  function renderEbl(projects) {
    var list = $('mmpEbl');
    var meta = $('mmpEblMeta');
    if (!list || !meta) return;
    if (!projects.length) {
      list.innerHTML = '<div class="mmp-plans-empty">还没有项目快照，EBL 数据暂不可用。</div>';
      meta.textContent = '—';
      return;
    }
    var withData = projects.filter(function (p) { return p.ebl && p.ebl.available; }).length;
    meta.textContent = withData + ' / ' + projects.length + ' 个项目有数据';
    list.innerHTML = projects.map(eblRow).join('');
  }

  function readProjectInfo() {
    var prefix = window._USER_PREFIX || '';
    var keys = [];
    if (prefix) keys.push(prefix + 'projectInfoData');
    keys.push('projectInfoData');
    var i, raw, arr;
    for (i = 0; i < keys.length; i++) {
      try {
        raw = localStorage.getItem(keys[i]);
        if (!raw) continue;
        arr = JSON.parse(raw);
        if (arr && arr.length) return arr;
      } catch (e) {}
    }
    if (state.projectInfo && state.projectInfo.length) return state.projectInfo;
    // 兼容前缀不一致（换设备/游客态）时，扫描所有以 projectInfoData 结尾的键
    try {
      for (i = 0; i < localStorage.length; i++) {
        var k = localStorage.key(i);
        if (!k || k.slice(-15) !== 'projectInfoData') continue;
        raw = localStorage.getItem(k);
        arr = JSON.parse(raw);
        if (arr && arr.length) return arr;
      }
    } catch (e) {}
    return state.projectInfo || [];
  }

  function ensureProjectInfo() {
    if (state.infoFetched || readProjectInfo().length) return;
    state.infoFetched = true;
    fetch('/api/sync/pull', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        var bag = j && j.data && j.data.projects && j.data.projects.data;
        if (!bag || typeof bag !== 'object') return;
        var arr = null;
        Object.keys(bag).forEach(function (k) {
          if (arr || k.indexOf('projectInfoData') < 0) return;
          try {
            var v = typeof bag[k] === 'string' ? JSON.parse(bag[k]) : bag[k];
            if (v && v.length) arr = v;
          } catch (e) {}
        });
        if (arr && arr.length) {
          state.projectInfo = arr;
          renderCompare(state.projects);
        }
      })
      .catch(function () {});
  }

  function projectInfoStorageKey() {
    var prefix = window._USER_PREFIX || '';
    if (prefix) return prefix + 'projectInfoData';
    try {
      for (var i = 0; i < localStorage.length; i++) {
        var k = localStorage.key(i);
        if (k && k.slice(-15) === 'projectInfoData' && localStorage.getItem(k)) return k;
      }
    } catch (e) {}
    return 'projectInfoData';
  }

  function saveProjectInfo(infos) {
    state.projectInfo = infos;
    try {
      localStorage.setItem(projectInfoStorageKey(), JSON.stringify(infos));
    } catch (e) {
      showToast('本地存储写入失败');
      return false;
    }
    // 复用项目信息页的云端同步通道
    window.dispatchEvent(new CustomEvent('v5-data-changed'));
    return true;
  }

  function newProjectInfo(p) {
    var now = new Date().toISOString();
    return {
      id: String(Date.now()),
      name: p.name || p.key,
      code: p.key || '',
      type: '',
      watchFaceCount: '',
      screenHours: '',
      dou: '',
      featureCount: '',
      cycleWeeks: '',
      kickoffDate: '',
      launchDate: '',
      features: [],
      testData: [],
      supportIOS: false,
      supportAndroid: false,
      createdAt: now,
      updatedAt: now
    };
  }

  function normKey(s) {
    return String(s == null ? '' : s).toUpperCase().replace(/[\s_\-]/g, '');
  }

  function matchInfo(p, infos) {
    var key = normKey(p.key);
    var base = key.replace(/^EK/, '');
    var aliases = [key, base];
    var extra = {
      EKSANTOS: ['SANTOS'], EKANDES: ['ANDES'], EKARCEAULT: ['ARCEAU', 'ARCEAULT'],
      EKATLAS: ['ATLAS'], EKHARMONY: ['HARMONY'], EKPASHA: ['PASHA']
    };
    if (extra[p.key]) aliases = aliases.concat(extra[p.key]);
    for (var i = 0; i < infos.length; i++) {
      var it = infos[i] || {};
      var code = normKey(it.code);
      var name = normKey(it.name);
      for (var j = 0; j < aliases.length; j++) {
        var a = aliases[j];
        if (a.length < 4) continue;
        if ((code && (code === a || code.indexOf(a) >= 0)) || (name && name.indexOf(a) >= 0)) return it;
      }
    }
    return null;
  }

  function cycleWeeks(info) {
    if (!info || !info.kickoffDate || !info.launchDate) return null;
    var a = new Date(info.kickoffDate + 'T00:00:00');
    var b = new Date(info.launchDate + 'T00:00:00');
    if (isNaN(a.getTime()) || isNaN(b.getTime())) return null;
    var w = (b - a) / 604800000;
    return w >= 0 ? w : null;
  }

  var COMPARE_DEFS = [
    { key: 'screenHours', label: '抬腕亮屏时长', unit: 'h/天', digits: 2, step: 0.01 },
    { key: 'dou', label: 'DOU', unit: '万', digits: 1, step: 0.1 },
    { key: 'watchFaceCount', label: '表盘数量', unit: '个', digits: 0, step: 1 },
    { key: 'featureCount', label: 'Feature 数量', unit: '个', digits: 0, step: 1 },
    { key: 'cycleWeeks', label: '项目周期', unit: '周', digits: 1, step: 0.1 }
  ];

  function compareRaw(info, key) {
    if (!info) return null;
    if (key === 'cycleWeeks') {
      var w = info.cycleWeeks;
      if (w !== '' && w != null && isFinite(Number(w))) return Number(w);
      return cycleWeeks(info);
    }
    var v = info[key];
    if (v === '' || v == null) return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }

  function compareText(v, def) {
    if (v == null) return '—';
    return Number(v).toFixed(def.digits);
  }

  function compareCellHtml(def, v, max) {
    if (v == null) return '<span class="mmp-compare-miss">—</span>';
    var w = max > 0 ? Math.max(6, Math.round(v / max * 100)) : 0;
    return '<div class="mmp-compare-cell"><span class="mmp-compare-val">' + compareText(v, def) +
      '<small>' + esc(def.unit) + '</small></span><span class="mmp-compare-bar"><i style="width:' + w + '%"></i></span></div>';
  }

  function updateCompareMeta(projects, pairs) {
    var meta = $('mmpCompareMeta');
    if (!meta) return;
    var matched = pairs.filter(function (x) { return x.info; }).length;
    var filled = 0;
    COMPARE_DEFS.forEach(function (def) {
      var any = pairs.some(function (x) { return compareRaw(x.info, def.key) != null; });
      if (any) filled++;
    });
    meta.textContent = '已填 ' + filled + ' / ' + COMPARE_DEFS.length + ' 项 · ' +
      matched + ' / ' + projects.length + ' 个项目有数据 · 点单元格直接填写';
  }

  function renderCompare(projects) {
    var head = $('mmpCompareHead');
    var body = $('mmpCompareBody');
    var meta = $('mmpCompareMeta');
    if (!head || !body || !meta) return;
    if (!projects.length) {
      head.innerHTML = '';
      body.innerHTML = '<tr><td class="mmp-loading">还没有项目快照</td></tr>';
      meta.textContent = '—';
      return;
    }
    var infos = readProjectInfo();
    var pairs = projects.map(function (p) { return { p: p, info: matchInfo(p, infos) }; });
    updateCompareMeta(projects, pairs);

    head.innerHTML = '<tr><th class="mmp-compare-label">指标</th>' + pairs.map(function (x) {
      return '<th><b>' + esc(x.p.name || x.p.key) + '</b><small>' + esc(x.p.key) + '</small></th>';
    }).join('') + '</tr>';

    body.innerHTML = COMPARE_DEFS.map(function (def) {
      var vals = pairs.map(function (x) { return compareRaw(x.info, def.key); });
      var max = 0;
      vals.forEach(function (v) { if (v != null && v > max) max = v; });
      var cells = pairs.map(function (x, i) {
        var attrs = ' class="mmp-compare-edit" data-field="' + esc(def.key) +
          '" data-pk="' + esc(x.p.key) + '" tabindex="0" role="button" title="点击填写 ' + esc(def.label) + '"';
        return '<td' + attrs + '>' + compareCellHtml(def, vals[i], max) + '</td>';
      }).join('');
      return '<tr><th class="mmp-compare-label">' + esc(def.label) + '<small>' + esc(def.unit) + '</small></th>' + cells + '</tr>';
    }).join('');
  }

  function startCompareEdit(td) {
    if (td.querySelector('input')) return;
    var field = td.getAttribute('data-field');
    var pk = td.getAttribute('data-pk');
    var def = COMPARE_DEFS.filter(function (d) { return d.key === field; })[0];
    var project = (state.projects || []).filter(function (p) { return p.key === pk; })[0];
    if (!def || !project) return;
    var infos = readProjectInfo();
    var info = matchInfo(project, infos);
    var raw = compareRaw(info, field);
    td.innerHTML = '<input type="number" class="mmp-compare-input" min="0" step="' + def.step +
      '" value="' + (raw == null ? '' : raw) + '" aria-label="' + esc(def.label) + '">' +
      '<small class="mmp-compare-unit">' + esc(def.unit) + '</small>';
    var input = td.querySelector('input');
    var done = false;
    function commit(fromBlur) {
      if (done) return;
      done = true;
      var text = input.value.trim();
      var num = text === '' ? null : Number(text);
      if (text !== '' && (!isFinite(num) || num < 0)) {
        showToast('请输入不小于 0 的数字');
        done = false;
        input.focus();
        return;
      }
      var all = readProjectInfo();
      var target = matchInfo(project, all);
      if (!target) {
        target = newProjectInfo(project);
        all.push(target);
      }
      target[field] = text === '' ? '' : String(num);
      target.updatedAt = new Date().toISOString();
      var saved = saveProjectInfo(all);
      if (saved) {
        showToast(project.name + ' · ' + def.label + ' 已保存');
      }
      if (fromBlur && saved) {
        // 失焦保存时只刷新当前单元格，不重建表格，避免吞掉用户紧接着的一次点击
        var pairs = (state.projects || []).map(function (p) { return { p: p, info: matchInfo(p, all) }; });
        var max = 0;
        pairs.forEach(function (x) {
          var v = compareRaw(x.info, field);
          if (v != null && v > max) max = v;
        });
        td.innerHTML = compareCellHtml(def, compareRaw(target, field), max);
        updateCompareMeta(state.projects || [], pairs);
      } else {
        renderCompare(state.projects);
      }
    }
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        e.preventDefault();
        commit(false);
      } else if (e.key === 'Escape') {
        done = true;
        renderCompare(state.projects);
      }
    });
    input.addEventListener('blur', function () { commit(true); });
    input.focus();
    input.select();
  }

  function onCompareKeydown(e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    var td = e.target;
    if (!td || !td.getAttribute || !td.getAttribute('data-field')) return;
    e.preventDefault();
    startCompareEdit(td);
  }

  function render(projects) {
    var rows = $('mmpRows');
    var watch = $('mmpWatch');
    var table = $('mmpTable');
    if (!projects.length) {
      rows.innerHTML = emptyMarkup();
      watch.innerHTML = '<li class="mmp-loading">没有可关注的项目</li>';
      table.innerHTML = emptyMarkup();
      $('mmpWatchMeta').textContent = '0 / 0';
      $('mmpDetailMeta').textContent = '无快照';
      $('mmpStamp').textContent = '无快照';
      renderKpis([]);
      renderPlans([]);
      renderEbl([]);
      renderCompare([]);
      return;
    }

    var sorted = projects.slice().sort(function (a, b) {
      return Number(a.health_score) - Number(b.health_score);
    });

    rows.innerHTML = sorted.map(chartRow).join('');
    watch.innerHTML = sorted.slice(0, 3).map(watchItem).join('');
    table.innerHTML = sorted.map(detailRow).join('');
    renderPlans(sorted);
    renderEbl(sorted);
    renderCompare(sorted);

    var riskCount = sorted.filter(function (p) { return Number(p.health_score) < 60; }).length;
    $('mmpWatchMeta').textContent = Math.min(3, sorted.length) + ' / ' + sorted.length;
    $('mmpDetailMeta').textContent = sorted.length + ' 个项目 · 按健康分升序';

    var latest = '';
    projects.forEach(function (p) {
      if (!latest || String(p.generated_at || '') > latest) latest = String(p.generated_at || '');
    });
    $('mmpStamp').textContent = latest ? '本地快照 ' + timeLabel(latest) : '本地快照 未知';
    $('mmpWatchMeta').setAttribute('title', riskCount + ' 个项目低于 60');
    renderKpis(projects);

    if (state.selectedKey && sorted.some(function (p) { return p.key === state.selectedKey; })) {
      selectProject(state.selectedKey, false);
    } else {
      state.selectedKey = sorted[0].key;
      selectProject(state.selectedKey, false);
    }
  }

  function selectProject(key, scroll) {
    if (!key) return;
    state.selectedKey = key;
    Array.prototype.forEach.call(document.querySelectorAll('.mmp-row'), function (el) {
      el.classList.toggle('is-selected', el.getAttribute('data-key') === key);
    });
    Array.prototype.forEach.call(document.querySelectorAll('.mmp-watch-item'), function (el) {
      el.classList.toggle('is-selected', el.getAttribute('data-watch-key') === key);
    });
    if (scroll) {
      var row = document.querySelector('.mmp-row[data-key="' + window.CSS.escape(key) + '"]');
      if (row) {
        row.scrollIntoView({ behavior: 'smooth', block: 'center' });
        row.focus({ preventScroll: true });
      }
    }
  }

  function openProject(key) {
    if (key) window.location.href = projectHref(key);
  }

  function setRefreshBusy(busy) {
    var btn = $('mmpRefresh');
    if (!btn) return;
    btn.disabled = busy;
    btn.setAttribute('aria-busy', busy ? 'true' : 'false');
  }

  function fetchJson(url) {
    return fetch(url, { credentials: 'same-origin' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (json) {
        if (!json || json.status !== 'success') throw new Error((json && json.error) || '接口读取失败');
        return json;
      });
  }

  function attachInsights(project) {
    var out = {};
    Object.keys(project || {}).forEach(function (k) { out[k] = project[k]; });
    var trends = state.insights.trends || {};
    var plans = state.insights.plans || {};
    out.trend = trends[project.key] || null;
    out.plan = plans[project.key] || null;
    return out;
  }

  function renderCollisions(collisions) {
    var box = $('mmpCollide');
    var list = $('mmpCollideList');
    var meta = $('mmpCollideMeta');
    if (!box || !list) return;
    var items = collisions || [];
    if (!items.length) {
      box.hidden = true;
      list.innerHTML = '';
      if (meta) meta.textContent = '—';
      return;
    }
    box.hidden = false;
    if (meta) meta.textContent = items.length + ' 条';
    list.innerHTML = items.map(function (c) {
      return '<div class="mmp-collide-item">' +
        '<div class="mmp-collide-t">' + esc(c.title) + '</div>' +
        '<div class="mmp-collide-d">' + esc(c.detail) + '</div>' +
      '</div>';
    }).join('');
  }

  function load(force) {
    if (state.loading) return;
    state.loading = true;
    setRefreshBusy(true);
    clearBanner();
    state.insightsError = false;

    var overviewUrl = '/api/project/overview' + (force ? '?force=1' : '');
    var overviewPromise = fetchJson(overviewUrl);
    var insightsPromise = fetchJson('/api/project/insights').catch(function () {
      state.insightsError = true;
      return { status: 'error', data: {} };
    });

    Promise.all([overviewPromise, insightsPromise])
      .then(function (results) {
        var json = results[0];
        var insights = results[1];
        var insightsData = (insights && insights.data) || {};
        state.insights = {
          trends: insightsData.trends || {},
          plans: insightsData.plans || {},
          coverage: insightsData.coverage || null,
          plan_count: insightsData.plan_count || 0,
          project_count: insightsData.project_count || 0
        };
        var projects = ((json.data || {}).projects || []);
        state.projects = projects.map(attachInsights);
        render(state.projects);
        renderCollisions((json.data || {}).collisions || []);
        ensureProjectInfo();
      })
      .catch(function (err) {
        showBanner('读取本地快照失败：' + (err.message || err));
        $('mmpStamp').textContent = '读取失败';
        $('mmpRows').innerHTML = emptyMarkup();
        $('mmpWatch').innerHTML = '<li class="mmp-loading">读取失败</li>';
        $('mmpTable').innerHTML = emptyMarkup();
        $('mmpPlans').innerHTML = '<div class="mmp-plans-empty">计划数据读取失败</div>';
        $('mmpPlansMeta').textContent = '—';
        $('mmpPlansUnlinked').textContent = '';
        $('mmpEbl').innerHTML = '<div class="mmp-plans-empty">EBL 数据读取失败</div>';
        $('mmpEblMeta').textContent = '—';
        renderCompare([]);
        renderKpis([]);
        renderCollisions([]);
      })
      .finally(function () {
        state.loading = false;
        setRefreshBusy(false);
      });
  }

  function syncChips() {
    var keys = state.projects.map(function (p) { return p.key; }).filter(Boolean);
    var input = $('mmpKeys');
    var current = parseKeys(input ? input.value : '');
    $('mmpChips').innerHTML = keys.map(function (key) {
      return '<button class="mmp-chip' + (current.indexOf(key) >= 0 ? ' is-in' : '') +
        '" type="button" data-chip="' + esc(key) + '">' + esc(key) + '</button>';
    }).join('');
  }

  function parseKeys(raw) {
    return String(raw || '').split(/[,，;；\s]+/).map(function (s) {
      return s.trim().toUpperCase();
    }).filter(function (s, i, arr) {
      return s && arr.indexOf(s) === i;
    });
  }

  function openSync() {
    var modal = $('mmpSyncModal');
    var input = $('mmpKeys');
    if (!modal) return;
    if (input && !input.value.trim() && state.projects.length) {
      input.value = state.projects.map(function (p) { return p.key; }).filter(Boolean).join(', ');
    }
    $('mmpSyncProgress').classList.remove('is-visible');
    $('mmpSyncErrors').classList.remove('is-visible');
    $('mmpSyncErrors').innerHTML = '';
    modal.classList.add('is-open');
    modal.setAttribute('aria-hidden', 'false');
    syncChips();
    setTimeout(function () {
      if (input) {
        input.focus();
        input.setSelectionRange(0, 0);
        input.scrollLeft = 0;
      }
    }, 80);
  }

  function closeSync() {
    var modal = $('mmpSyncModal');
    if (!modal) return;
    modal.classList.remove('is-open');
    modal.setAttribute('aria-hidden', 'true');
  }

  function setSyncEnabled(enabled) {
    state.syncing = !enabled;
    var btn = $('mmpSyncStart');
    if (btn) {
      btn.disabled = !enabled;
      btn.textContent = enabled ? '开始同步' : '正在同步';
    }
  }

  function syncProgress(text, percent) {
    var box = $('mmpSyncProgress');
    var fill = $('mmpSyncFill');
    var label = $('mmpSyncText');
    if (!box || !fill || !label) return;
    box.classList.add('is-visible');
    label.textContent = text || '正在同步';
    fill.style.width = Math.max(0, Math.min(100, Number(percent) || 0)) + '%';
  }

  function syncErrors(errors) {
    var box = $('mmpSyncErrors');
    if (!box) return;
    if (!errors || !errors.length) {
      box.classList.remove('is-visible');
      box.innerHTML = '';
      return;
    }
    box.innerHTML = errors.map(function (e) {
      return '<p><b>' + esc(e.project_key || '未命名') + '</b> ' + esc(e.error || '加载失败') + '</p>';
    }).join('');
    box.classList.add('is-visible');
  }

  function startSync() {
    if (state.syncing) return;
    var keys = parseKeys($('mmpKeys').value);
    if (!keys.length) {
      syncErrors([{ project_key: '输入', error: '请至少填写一个 Project Key' }]);
      return;
    }
    clearBanner();
    syncErrors([]);
    setSyncEnabled(false);
    syncProgress('正在提交同步任务', 4);

    fetch('/api/project/multi-monitor', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ projects: keys.join(', '), force: !!$('mmpForce').checked })
    })
      .then(function (r) { return r.json(); })
      .then(function (json) {
        if (!json || json.status !== 'success' || !json.data || !json.data.task_id) {
          throw new Error((json && json.error) || '提交失败');
        }
        pollTask(json.data.task_id);
      })
      .catch(function (err) {
        setSyncEnabled(true);
        syncProgress('同步失败', 0);
        syncErrors([{ project_key: '请求', error: err.message || String(err) }]);
      });
  }

  function pollTask(taskId) {
    var started = Date.now();
    function check() {
      if (Date.now() - started > 10 * 60 * 1000) {
        setSyncEnabled(true);
        syncProgress('同步超时', 0);
        syncErrors([{ project_key: '任务', error: '超过 10 分钟未完成，请稍后重试' }]);
        return;
      }
      fetch('/api/task-status', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: taskId })
      })
        .then(function (r) { return r.json(); })
        .then(function (json) {
          if (!json) throw new Error('状态读取失败');
          if (json.status === 'processing') {
            syncProgress(json.progress_msg || '正在同步', json.progress || 0);
            setTimeout(check, 1500);
            return;
          }
          if (json.status === 'done') {
            var result = json.data || {};
            var errors = result.errors || [];
            var summary = result.summary || {};
            syncProgress(summary.success_count != null
              ? '已同步 ' + summary.success_count + ' 个项目'
              : '同步完成', 100);
            syncErrors(errors);
            setSyncEnabled(true);
            if (errors.length) {
              showBanner('有 ' + errors.length + ' 个项目同步失败，当前仍显示旧快照。');
            } else {
              showToast('项目快照已更新');
              setTimeout(closeSync, 500);
            }
            load(true);
            return;
          }
          setSyncEnabled(true);
          syncProgress('同步失败', 0);
          syncErrors([{ project_key: '任务', error: json.error || '处理失败' }]);
        })
        .catch(function () {
          setTimeout(check, 2000);
        });
    }
    check();
  }

  function copyText(text) {
    if (navigator.clipboard) {
      navigator.clipboard.writeText(text).then(function () {
        showToast('Markdown 已复制');
      }).catch(function () { fallbackCopy(text); });
    } else {
      fallbackCopy(text);
    }
  }

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); showToast('Markdown 已复制'); }
    catch (e) { showToast('复制失败，请手动选择'); }
    document.body.removeChild(ta);
  }

  function exportWeekly() {
    var btn = $('mmpWeekly');
    if (btn) btn.disabled = true;
    fetch('/api/portfolio/weekly', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (json) {
        var md = ((json || {}).data || {}).markdown || '';
        if (!md) { showToast('组合周报暂无内容'); return; }
        copyText(md);
      })
      .catch(function () { showToast('组合周报生成失败'); })
      .then(function () { if (btn) btn.disabled = false; });
  }

  function exportMarkdown() {
    if (!state.projects.length) {
      showToast('暂无数据可导出');
      return;
    }
    var text = '# AIW&IOT SW Dashboard\n\n';
    text += '生成时间：' + new Date().toLocaleString('zh-CN') + '\n\n';
    text += '| 项目 | Key | 健康 | 趋势 | CR 总量 | 未解决 | 未解决 BC | FAIL 模块 | 解决率 | 通过率 | 软件计划 | EBL 75th | EBL 数据时间 | 快照 |\n';
    text += '|---|---|---:|---|---:|---:|---:|---:|---:|---:|---|---:|---|---:|\n';
    state.projects.slice().sort(function (a, b) {
      return Number(a.health_score) - Number(b.health_score);
    }).forEach(function (p) {
      var trend = trendInfo(p);
      var ebl = p.ebl || {};
      var eblText = ebl.available
        ? (ebl.latest_firmware || '') + ' ' + Number(ebl.latest_value).toFixed(2) + ' ' + (ebl.unit || '天')
        : (ebl.sync_status === 'not_configured' ? '未配置' : '无数据');
      var planText = p.plan
        ? (p.plan.due ? p.plan.on_time + '/' + p.plan.due + ' 按期' : '未到期') +
          (p.plan.overdue ? '，' + p.plan.overdue + ' 逾期' : '') +
          (p.plan.late ? '，' + p.plan.late + ' 延期' : '')
        : '未关联计划';
      text += '| ' + (p.name || p.key) + ' | ' + p.key + ' | ' + p.health_score + ' | ' +
        trend.label + ' ' + trend.note + ' | ' +
        num(p.total) + ' | ' + num(p.unresolved) + ' | ' + num(p.bc_unresolved) + ' | ' +
        num(p.fail_modules) + '/' + num(p.modules) + ' | ' + pct(p.resolve_rate) + ' | ' +
        pct(p.pass_rate) + ' | ' + planText + ' | ' + eblText + ' | ' +
        (ebl.source_as_of || '—') + ' | ' + age(p.age_hours) + ' |\n';
    });
    var infos = readProjectInfo();
    if (infos.length) {
      text += '\n## 项目横向对比\n\n';
      text += '| 项目 | 抬腕亮屏时长 (h/天) | DOU (万) | 表盘数量 | Feature 数量 | 项目周期 (周) |\n';
      text += '|---|---:|---:|---:|---:|---:|\n';
      state.projects.slice().sort(function (a, b) {
        return Number(a.health_score) - Number(b.health_score);
      }).forEach(function (p) {
        var info = matchInfo(p, infos);
        var cells = COMPARE_DEFS.map(function (def) {
          var v = compareRaw(info, def.key);
          return v == null ? '—' : Number(v).toFixed(def.digits);
        });
        text += '| ' + (p.name || p.key) + ' | ' + cells.join(' | ') + ' |\n';
      });
      text += '\n数据取自项目信息收集页，项目周期按立项日期到计划上市日期折算。\n';
    }
    copyText(text);
  }

  function handleKey(e, fn) {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fn();
    }
  }

  function bind() {
    $('mmpRefresh').addEventListener('click', function () { load(true); });
    $('mmpSyncOpen').addEventListener('click', openSync);
    $('mmpSyncStart').addEventListener('click', startSync);
    $('mmpExport').addEventListener('click', exportMarkdown);
  if ($('mmpWeekly')) $('mmpWeekly').addEventListener('click', exportWeekly);

    var planCard = $('mmpKpiPlanCard');
    if (planCard) {
      planCard.addEventListener('click', jumpToPlans);
      planCard.addEventListener('keydown', function (e) { handleKey(e, jumpToPlans); });
    }

    document.addEventListener('click', function (e) {
      var close = e.target.closest('[data-close-sync]');
      if (close) { closeSync(); return; }
      var open = e.target.closest('[data-open-sync]');
      if (open) { openSync(); return; }
      var chip = e.target.closest('[data-chip]');
      if (chip) {
        var key = chip.getAttribute('data-chip');
        var input = $('mmpKeys');
        var keys = parseKeys(input.value);
        keys = keys.indexOf(key) >= 0
          ? keys.filter(function (k) { return k !== key; })
          : keys.concat(key);
        input.value = keys.join(', ');
        syncChips();
      }
    });

    $('mmpKeys').addEventListener('input', syncChips);

    $('mmpRows').addEventListener('click', function (e) {
      var row = e.target.closest('.mmp-row');
      if (row) openProject(row.getAttribute('data-key'));
    });
    $('mmpRows').addEventListener('keydown', function (e) {
      var row = e.target.closest('.mmp-row');
      if (row) handleKey(e, function () { openProject(row.getAttribute('data-key')); });
    });

    $('mmpWatch').addEventListener('click', function (e) {
      var item = e.target.closest('.mmp-watch-item');
      if (item) selectProject(item.getAttribute('data-watch-key'), true);
    });
    $('mmpWatch').addEventListener('keydown', function (e) {
      var item = e.target.closest('.mmp-watch-item');
      if (item) handleKey(e, function () { selectProject(item.getAttribute('data-watch-key'), true); });
    });

    $('mmpTable').addEventListener('click', function (e) {
      var row = e.target.closest('.mmp-d-row');
      if (row) openProject(row.getAttribute('data-key'));
    });
    $('mmpTable').addEventListener('keydown', function (e) {
      var row = e.target.closest('.mmp-d-row');
      if (row) handleKey(e, function () { openProject(row.getAttribute('data-key')); });
    });

    // 项目对比：点击/回车直接编辑单元格并写入项目信息数据
    $('mmpCompareBody').addEventListener('click', function (e) {
      var td = e.target.closest('td[data-field]');
      if (td) startCompareEdit(td);
    });
    $('mmpCompareBody').addEventListener('keydown', onCompareKeydown);

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && $('mmpSyncModal').classList.contains('is-open')) closeSync();
    });
  }

  function boot() {
    bind();
    window.addEventListener('storage', function (e) {
      if (e.key && e.key.indexOf('projectInfoData') >= 0) {
        state.infoFetched = false;
        renderCompare(state.projects);
      }
    });
    window.addEventListener('v5-synced', function () {
      state.infoFetched = false;
      renderCompare(state.projects);
    });
    load(false);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();

/* ============================================================
   pa_outcome.js — 转型成效（Outcome Before Activity）
   度量的不是「生成了多少报告」，而是提前量、闭环率、替代工时、签核次数。
     GET /api/project/outcome?project_key=&weeks=8
   ============================================================ */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var state = { key: '', data: null, loading: false };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function pct(v) {
    return (v == null) ? '—' : Math.round(v * 100) + '%';
  }

  function num(v, suffix) {
    if (v == null) return '—';
    return String(v) + (suffix || '');
  }

  function deltaText(v, suffix) {
    if (v == null || v === 0) return '';
    var sign = v > 0 ? '+' : '';
    return sign + v + (suffix || '');
  }

  function statHtml(label, value, unit, delta, hint) {
    return '<div class="pa-oc-stat">' +
        '<div class="pa-oc-label">' + esc(label) + '</div>' +
        '<div class="pa-oc-value">' + esc(String(value)) +
          (unit ? '<span class="pa-oc-unit">' + esc(unit) + '</span>' : '') + '</div>' +
        '<div class="pa-oc-sub">' +
          (delta ? '<span class="pa-oc-delta">较上周 ' + esc(delta) + '</span>' : '') +
          (delta && hint ? ' · ' : '') +
          (hint ? esc(hint) : '') +
        '</div>' +
      '</div>';
  }

  function render() {
    var box = $('paOutcomeCard');
    if (!box) return;
    var d = state.data;
    if (!d || !d.current) {
      box.innerHTML = '<div class="pa-oc-empty">还没有可统计的产出</div>';
      return;
    }
    var c = d.current || {};
    var dl = d.delta || {};

    var stats =
      statHtml('提前摆出', c.new_actions || 0, '项',
               deltaText(dl.new_actions, ' 项'),
               c.lead_days == null ? '尚未形成提前量' : '平均提前 ' + c.lead_days + ' 天') +
      statHtml('本周关闭', c.closed || 0, '项',
               deltaText(dl.closed, ' 项'),
               '闭环率 ' + pct(c.closure_rate)) +
      statHtml('替代整编', c.hours == null ? 0 : c.hours, '小时',
               deltaText(dl.hours, ' 小时'),
               (c.reports || 0) + ' 次日报') +
      statHtml('门禁签核', c.signoffs || 0, '次',
               deltaText(dl.signoffs, ' 次'),
               '治理动作留痕');

    var rows = (d.series || []).slice().reverse().map(function (b) {
      return '<tr>' +
          '<td class="pa-oc-w">' + esc(b.week) + '</td>' +
          '<td>' + (b.new_actions || 0) + '</td>' +
          '<td>' + (b.closed || 0) + '</td>' +
          '<td>' + pct(b.closure_rate) + '</td>' +
          '<td>' + (b.lead_days == null ? '—' : b.lead_days) + '</td>' +
          '<td>' + (b.hours || 0) + '</td>' +
          '<td>' + (b.signoffs || 0) + '</td>' +
        '</tr>';
    }).join('');

    box.innerHTML =
      '<div class="pa-oc-head">' +
        '<div>' +
          '<div class="pa-oc-title">转型成效</div>' +
          '<div class="pa-oc-meta">' + esc(d.week || '') + ' · 近 ' + esc(d.weeks || 0) + ' 周' +
            (d.project_key ? ' · ' + esc(d.project_key) : ' · 全部项目') +
            (d.in_progress ? ' · 本周进行中，环比仅供参考' : '') + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="pa-oc-summary">' + esc(d.text || '') + '</div>' +
      '<div class="pa-oc-stats">' + stats + '</div>' +
      '<details class="pa-oc-more">' +
        '<summary>周明细</summary>' +
        '<div class="pa-oc-table-wrap">' +
          '<table class="pa-oc-table">' +
            '<thead><tr><th>周</th><th>新增</th><th>关闭</th><th>闭环率</th>' +
              '<th>提前(天)</th><th>工时</th><th>签核</th></tr></thead>' +
            '<tbody>' + rows + '</tbody>' +
          '</table>' +
        '</div>' +
        '<ul class="pa-oc-basis">' +
          (d.basis || []).map(function (t) { return '<li>' + esc(t) + '</li>'; }).join('') +
        '</ul>' +
      '</details>';
  }

  function load(key) {
    if (!key) return;
    state.key = key;
    var box = $('paOutcomeCard');
    if (box && !state.data) box.innerHTML = '<div class="pa-oc-empty">正在统计…</div>';
    fetch('/api/project/outcome?project_key=' + encodeURIComponent(key) + '&weeks=8',
          { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success' || !j.data) return;
        if (state.key !== key) return;
        state.data = j.data;
        render();
      })
      .catch(function () { /* 静默：不影响主视图 */ });
  }

  window.PaOutcome = {
    load: function (key) {
      state.data = null;
      load(key);
    }
  };
})();
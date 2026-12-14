/* 外部依赖台账卡片：读取 / 录入 / 标记交付 / 删除
 * 数据口径见 services/dependencies.py；这里只负责展示与提交。 */
(function () {
  'use strict';

  var API = '/api/project/dependencies';
  var state = { key: '', data: null, busy: false };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function q(id) { return document.getElementById(id); }

  var STATE_CN = { breached: '已越线', late: '承诺日已过', due_soon: '临近', ok: '正常', done: '已交付' };

  function rowHtml(r) {
    var st = r.state || 'ok';
    var slip = r.slip_days ? ('已滑 ' + r.slip_days + ' 天') : '';
    return '<tr>' +
      '<td>' + esc(r.name) + '</td>' +
      '<td class="num">' + esc(r.provider || '—') + '</td>' +
      '<td class="num">' + esc(r.promised || '—') + '</td>' +
      '<td class="num">' + esc(r.needed_by || '—') + '</td>' +
      '<td><span class="pa-dep-state ' + st + '">' + esc(STATE_CN[st] || st) + '</span>' +
        (slip ? ' <span class="num">' + esc(slip) + '</span>' : '') + '</td>' +
      '<td class="num">' + esc(r.blocks_gate || '—') + '</td>' +
      '<td class="num">' + esc(r.owner || '—') + '</td>' +
      '<td style="white-space:nowrap">' +
        '<button class="pa-dep-act" data-act="deliver" data-id="' + esc(r.id) + '" data-name="' + esc(r.name) + '">已交付</button>' +
        '<button class="pa-dep-act danger" data-act="delete" data-id="' + esc(r.id) + '">删除</button>' +
      '</td>' +
    '</tr>';
  }

  function render() {
    var box = q('paDepsCard');
    if (!box) return;
    var d = state.data || {};
    var items = d.items || [];
    var kpis = '<span><b>' + (d.total || 0) + '</b> 未交付</span>' +
      '<span class="warn"><b>' + (d.breached || 0) + '</b> 越线</span>' +
      '<span><b>' + (d.late || 0) + '</b> 迟到</span>';

    var form = '<div class="pa-dep-form">' +
      '<input id="paDepName" placeholder="依赖项，如 Fidesmo SDK v2.1" autocomplete="off"/>' +
      '<input id="paDepProvider" placeholder="提供方" autocomplete="off"/>' +
      '<input id="paDepPromised" type="date" title="对方承诺交付日"/>' +
      '<input id="paDepNeeded" type="date" title="我最晚必须拿到它的日期"/>' +
      '<input id="paDepGate" placeholder="压哪个 Gate，如 CP1" autocomplete="off"/>' +
      '<button class="ops-btn ops-btn-primary" id="paDepAdd" type="button">添加</button>' +
      '</div>';

    var table = items.length
      ? '<table class="pa-dep-table"><thead><tr>' +
        '<th>依赖项</th><th>提供方</th><th>承诺日</th><th>最晚需要</th>' +
        '<th>状态</th><th>压 Gate</th><th>对接人</th><th></th>' +
        '</tr></thead><tbody>' + items.map(rowHtml).join('') + '</tbody></table>'
      : '<div class="pa-dep-empty">还没有记录。把 Cloud IDP、SDK、认证工具这类外部交付录进来，日报就能说清 Gate 为什么在滑。</div>';

    box.innerHTML =
      '<div class="pa-ledger-head">' +
        '<div><h3>外部依赖</h3>' +
          '<div class="pa-ledger-sub">谁没交付、已经压着哪个 Gate；越过「最晚需要日」即视为 Gate 已滑</div>' +
          '<div class="pa-ledger-sub">' + esc(d.text || '') + '</div></div>' +
        '<div class="pa-ledger-kpis">' + kpis + '</div>' +
      '</div>' + form + table;

    var addBtn = q('paDepAdd');
    if (addBtn) addBtn.addEventListener('click', submit);
    var nameInput = q('paDepName');
    if (nameInput) {
      nameInput.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); submit(); }
      });
    }
    box.querySelectorAll('.pa-dep-act').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var act = btn.getAttribute('data-act');
        var id = btn.getAttribute('data-id');
        if (act === 'deliver') {
          save({ name: btn.getAttribute('data-name'), status: 'delivered' });
        } else if (act === 'delete') {
          remove(id);
        }
      });
    });
  }

  function submit() {
    var name = (q('paDepName') || {}).value || '';
    if (!name.trim()) { (q('paDepName') || {}).focus && q('paDepName').focus(); return; }
    save({
      name: name.trim(),
      provider: (q('paDepProvider') || {}).value || '',
      promised: (q('paDepPromised') || {}).value || '',
      needed_by: (q('paDepNeeded') || {}).value || '',
      blocks_gate: (q('paDepGate') || {}).value || '',
      status: 'pending'
    });
  }

  function save(payload) {
    if (state.busy || !state.key) return;
    state.busy = true;
    payload.project_key = state.key;
    fetch(API, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); })
      .then(function (j) {
        if (j && j.status === 'success') load(state.key);
      })
      .catch(function () { /* 失败保持原样，下一次刷新可见 */ })
      .then(function () { state.busy = false; });
  }

  function remove(id) {
    if (!id) return;
    fetch(API + '/' + encodeURIComponent(id) + '?project_key=' + encodeURIComponent(state.key), {
      method: 'DELETE', credentials: 'same-origin'
    }).then(function (r) { return r.json(); })
      .then(function (j) { if (j && j.status === 'success') load(state.key); })
      .catch(function () {});
  }

  function load(projectKey) {
    if (!projectKey) return;
    state.key = projectKey;
    fetch(API + '?project_key=' + encodeURIComponent(projectKey), { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        state.data = (j && j.data) || { items: [] };
        render();
      })
      .catch(function () { state.data = { items: [] }; render(); });
  }

  window.PaDependencies = { load: load, refresh: function () { load(state.key); } };
})();
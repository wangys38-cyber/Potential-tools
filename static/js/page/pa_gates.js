/* ============================================================
   pa_gates.js — 阶段门禁（Gate）
   Standardize Before Automate：每个 NPI 阶段的准入项、证据与签核。
     GET  /api/project/gates?project_key=&phase=
     POST /api/project/gates/sign
   自动项（Blocker=0 / FAIL=0 / 外协交付）由后端按快照算，前端不重复判断。
   ============================================================ */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var state = { key: '', data: null, phase: '', signing: '', signStatus: 'met', err: '' };

  var PICK = [
    { st: 'met', label: '通过' },
    { st: 'waived', label: '放宽' },
    { st: 'rejected', label: '驳回' }
  ];

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function statusDot(st) {
    var cls = { met: 'is-met', waived: 'is-waived', at_risk: 'is-risk',
                rejected: 'is-risk', pending: 'is-pending', unknown: 'is-unknown' }[st] || 'is-unknown';
    return '<span class="pa-gate-dot ' + cls + '"></span>';
  }

  function itemHtml(it) {
    var right = '';
    var signed = it.status === 'met' || it.status === 'waived' || it.status === 'rejected';
    if (it.auto) {
      right = '<span class="pa-gate-st is-' + esc(it.status) + '">' + esc(it.status_cn) + '</span>';
    } else if (signed) {
      right = '<span class="pa-gate-st is-' + esc(it.status) + '">' + esc(it.status_cn) + '</span>' +
        '<button type="button" class="pa-gate-btn" data-sign="' + esc(it.item_key) + '">重签</button>';
    } else {
      right = '<button type="button" class="pa-gate-btn is-primary" data-sign="' + esc(it.item_key) + '">签核</button>';
    }

    var evText = it.evidence || '';
    if (!it.auto && it.status === 'pending') evText = '';

    var form = '';
    if (state.signing === it.item_key) {
      var picks = PICK.map(function (p) {
        return '<button type="button" class="pa-gate-pick' + (state.signStatus === p.st ? ' is-active' : '') +
          '" data-st="' + p.st + '">' + p.label + '</button>';
      }).join('');
      form = '<div class="pa-gate-form">' +
          '<input type="text" class="pa-gate-input" id="paGateEvidence" ' +
            'placeholder="依据（必填）：评审结论 / 文档链接 / 测试报告编号">' +
          '<div class="pa-gate-picks">' + picks + '</div>' +
          '<button type="button" class="pa-gate-btn is-primary" data-confirm="' + esc(it.item_key) + '">确认</button>' +
          '<button type="button" class="pa-gate-btn" data-cancel="1">取消</button>' +
          (state.err ? '<span class="pa-gate-err">' + esc(state.err) + '</span>' : '') +
        '</div>';
    }

    return '<div class="pa-gate-item" data-item="' + esc(it.item_key) + '">' +
        '<div class="pa-gate-main">' +
          statusDot(it.status) +
          '<span class="pa-gate-title">' + esc(it.title) + '</span>' +
          (it.owner_role ? '<span class="pa-gate-role">' + esc(it.owner_role) + '</span>' : '') +
          (evText ? '<span class="pa-gate-ev">' + esc(evText) + '</span>' : '') +
        '</div>' +
        '<div class="pa-gate-actions">' + right + '</div>' +
        form +
      '</div>';
  }

  function render() {
    var box = $('paGatesCard');
    if (!box) return;
    var d = state.data;
    if (!d || !d.items || !d.items.length) {
      box.innerHTML = '<div class="pa-gate-empty">还没有准入项</div>';
      return;
    }
    var tabs = (d.phases || []).map(function (p) {
      var active = p.code === d.phase ? ' is-active' : '';
      return '<button type="button" class="pa-gate-tab' + active + '" data-phase="' +
        esc(p.code) + '" title="' + esc(p.name || p.code) + '">' + esc(p.code) + '</button>';
    }).join('');

    var passed = (d.items || []).filter(function (i) {
      return i.required && (i.status === 'met' || i.status === 'waived');
    }).length;
    var total = (d.items || []).filter(function (i) { return i.required; }).length;

    box.innerHTML =
      '<div class="pa-gate-head">' +
        '<div>' +
          '<div class="pa-gate-name">阶段门禁 · ' + esc(d.phase_name || '') + '</div>' +
          '<div class="pa-gate-sub">' + passed + ' / ' + total + ' 项已满足' +
            (d.snap_time ? ' · 快照 ' + esc(d.snap_time) : '') + '</div>' +
        '</div>' +
        '<div class="pa-gate-tabs">' + tabs + '</div>' +
      '</div>' +
      '<div class="pa-gate-verdict is-' + esc(d.verdict) + '">' + esc(d.verdict_cn || '') + '</div>' +
      '<div class="pa-gate-summary">' + esc(d.summary || '') + '</div>' +
      '<div class="pa-gate-list">' + d.items.map(itemHtml).join('') + '</div>';
  }

  function load(key, phase) {
    if (!key) return;
    state.key = key;
    state.phase = phase || '';
    var box = $('paGatesCard');
    if (box && !state.data) box.innerHTML = '<div class="pa-gate-empty">正在核对准入项…</div>';
    var url = '/api/project/gates?project_key=' + encodeURIComponent(key) +
      (phase ? '&phase=' + encodeURIComponent(phase) : '');
    fetch(url, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success' || !j.data) return;
        if (state.key !== key) return;      // 用户已经切走
        state.data = j.data;
        render();
      })
      .catch(function () { /* 静默：这块不影响主视图 */ });
  }

  function submit(itemKey) {
    var input = $('paGateEvidence');
    var evidence = input ? input.value.trim() : '';
    state.err = '';
    if (!evidence) {
      state.err = state.signStatus === 'met' ? '通过必须写依据' : '放宽或驳回也要写理由';
      render();
      var again = $('paGateEvidence');
      if (again) again.focus();
      return;
    }
    fetch('/api/project/gates/sign', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        project_key: state.key,
        phase: (state.data && state.data.phase) || state.phase,
        item_key: itemKey,
        status: state.signStatus || 'met',
        evidence_text: evidence
      })
    })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.status !== 'success') {
          state.err = (j && j.message) ? String(j.message).slice(0, 60) : '提交失败，请重试';
          render();
          return;
        }
        state.signing = '';
        state.signStatus = 'met';
        state.err = '';
        if (j.data && j.data.evaluate) {
          state.data = j.data.evaluate;
          render();
        } else {
          load(state.key, state.phase);
        }
      })
      .catch(function () {
        state.err = '网络异常，未提交成功';
        render();
      });
  }

  function bind() {
    var box = $('paGatesCard');
    if (!box || box._bound) return;
    box._bound = true;
    box.addEventListener('click', function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      var ph = t.getAttribute('data-phase');
      if (ph) {
        state.data = null;
        state.signing = '';
        state.signStatus = 'met';
        state.err = '';
        load(state.key, ph);
        return;
      }
      var st = t.getAttribute('data-st');
      if (st) { state.signStatus = st; state.err = ''; render(); return; }
      var sg = t.getAttribute('data-sign');
      if (sg) {
        state.signing = (state.signing === sg ? '' : sg);
        state.signStatus = 'met';
        state.err = '';
        render();
        var inp = $('paGateEvidence');
        if (inp) inp.focus();
        return;
      }
      var cf = t.getAttribute('data-confirm');
      if (cf) { submit(cf); return; }
      if (t.getAttribute('data-cancel')) { state.signing = ''; state.signStatus = 'met'; state.err = ''; render(); }
    });
    box.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Enter') return;
      if (ev.target && ev.target.id === 'paGateEvidence') {
        var item = box.querySelector('.pa-gate-form');
        var btn = item && item.querySelector('[data-confirm]');
        if (btn) submit(btn.getAttribute('data-confirm'));
      }
    });
  }

  window.PaGates = {
    load: function (key) {
      bind();
      state.data = null;
      state.signing = '';
      state.signStatus = 'met';
      state.err = '';
      load(key);
    }
  };
})();
/* /multi-monitor 首屏「本地快照」对比表：只读 /api/project/overview 的真实字段 */
(function () {
  'use strict';

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v, dash) {
    if (v == null || v === '') return dash === undefined ? '–' : dash;
    var n = Number(v);
    if (isNaN(n)) return '–';
    return Number.isInteger(n) ? String(n) : String(Math.round(n * 10) / 10);
  }

  function scoreCls(s) {
    if (s == null) return '';
    if (s < 40) return 'danger';
    if (s < 70) return 'warn';
    return 'good';
  }

  function row(p) {
    var rate = p.resolve_rate == null ? '–' : Math.round(p.resolve_rate) + '%';
    var width = p.resolve_rate == null ? 0 : Math.max(0, Math.min(100, p.resolve_rate));
    var unresolved = p.unresolved == null ? '–' : num(p.unresolved);
    var bc = p.bc_unresolved == null ? '–' : num(p.bc_unresolved);
    return '<div class="mm-live-row" data-key="' + esc(p.key) + '">' +
      '<div class="c1">' +
        '<span class="key">' + esc(p.key) + '</span>' +
        '<span class="name">' + esc(p.name || '') + '</span>' +
      '</div>' +
      '<div class="c2"><span class="num' + (p.total ? '' : ' zero') + '">' + num(p.total) + '</span></div>' +
      '<div class="c2"><span class="num' + (p.unresolved ? '' : ' zero') + '">' + unresolved + '</span></div>' +
      '<div class="c2"><span class="num' + (p.bc_unresolved ? '' : ' zero') + '">' + bc + '</span></div>' +
      '<div class="c2"><span class="num' + (p.fail_modules ? '' : ' zero') + '">' +
        num(p.fail_modules) + ' / ' + num(p.modules) + '</span></div>' +
      '<div class="c3"><div class="rate"><i><b style="width:' + width + '%"></b></i>' +
        '<span class="num">' + rate + '</span></div></div>' +
      '<div class="c3"><span class="score ' + scoreCls(p.health_score) + '">' +
        num(p.health_score) + '</span></div>' +
      '</div>';
  }

  function render(list) {
    var body = $('mmLiveBody');
    if (!body) return;
    if (!list || !list.length) {
      body.innerHTML = '<div class="mm-live-empty">本地还没有快照，先在项目助手里生成一次</div>';
      return;
    }
    body.innerHTML = list.map(row).join('');
    Array.prototype.forEach.call(body.querySelectorAll('.mm-live-row'), function (el) {
      el.addEventListener('click', function () {
        var key = el.getAttribute('data-key');
        var box = $('mmProjectInput');
        if (box && key) box.value = key;
      });
    });
  }

  function load() {
    var meta = $('mmLiveMeta');
    if (meta) meta.textContent = '读取中';
    fetch('/api/project/overview', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error('overview ' + r.status)); })
      .then(function (j) {
        var list = ((j && j.data) || {}).projects || [];
        render(list);
        var newest = null;
        var freshest = '';
        list.forEach(function (p) {
          if (p.age_hours != null && (newest == null || p.age_hours < newest)) {
            newest = p.age_hours;
            freshest = p.generated_at || '';
          }
        });
        if (meta) {
          meta.textContent = list.length
            ? String(list.length) + ' 个项目 · 最新快照 ' + (freshest || '–')
            : '无快照';
        }
        var stamp = $('mmStamp');
        if (stamp) stamp.textContent = freshest ? '快照 ' + freshest : '无快照';
      })
      .catch(function () {
        render([]);
        if (meta) meta.textContent = '读取失败';
        var stamp = $('mmStamp');
        if (stamp) stamp.textContent = '读取失败';
      });
  }

  function boot() {
    if (!$('mmLive')) return;
    load();
    var btn = $('mmLiveReload');
    if (btn) btn.addEventListener('click', load);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();

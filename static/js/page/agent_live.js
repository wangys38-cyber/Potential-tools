/* /ai-agent 首屏右侧「当前快照」：直接读 /api/project/overview，只用真实字段 */
(function () {
  'use strict';

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function ago(h) {
    if (h == null || isNaN(h)) return '';
    if (h < 1) return Math.round(h * 60) + ' 分钟前';
    if (h < 24) return Math.round(h * 10) / 10 + ' 小时前';
    return Math.round(h / 24) + ' 天前';
  }

  function render(projects, stamp) {
    var box = $('agLiveList');
    if (!box) return;
    if (!projects || !projects.length) {
      box.innerHTML = '<div class="ag-live-foot">还没有本地快照</div>';
      return;
    }
    box.innerHTML = projects.slice(0, 7).map(function (p) {
      var good = (p.health_status || '') === 'good';
      return '<div class="ag-live-row">' +
        '<i class="' + (good ? 'good' : '') + '"></i>' +
        '<span class="k" title="' + esc(p.key) + '">' + esc(p.key) + '</span>' +
        '<span class="n">' + esc(p.name || '') + '</span>' +
        '<span class="s">' + esc(p.health_score != null ? p.health_score : '–') + '</span>' +
        '</div>';
    }).join('');
    var s = $('agLiveStamp');
    if (s) s.textContent = stamp;
  }

  function boot() {
    if (!$('agLiveList')) return;
    fetch('/api/project/overview', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error('overview ' + r.status)); })
      .then(function (j) {
        var d = (j && j.data) || {};
        var list = d.projects || [];
        var newest = null;
        list.forEach(function (p) {
          if (p.age_hours != null && (newest == null || p.age_hours < newest)) newest = p.age_hours;
        });
        var stamp = list.length
          ? String(list.length) + ' 个项目 · 最新 ' + ago(newest)
          : '无快照';
        render(list, stamp);
      })
      .catch(function () {
        var box = $('agLiveList');
        if (box) box.innerHTML = '<div class="ag-live-foot">快照读取失败</div>';
        var s = $('agLiveStamp');
        if (s) s.textContent = '不可用';
      });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();

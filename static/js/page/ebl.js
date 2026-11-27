(function () {
  'use strict';

  var API = '/api/ebl';
  var params = new URLSearchParams(window.location.search);
  var projectKey = (params.get('project') || 'EKSANTOS').toUpperCase();
  var overview = null;
  var pollTimer = null;
  var authPollTimer = null;
  var modalShown = false;
  var metricUnit = '天';

  function $(id) { return document.getElementById(id); }
  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function shortVer(value) {
    var v = String(value == null ? '' : value);
    return /^bw[^.]*\./i.test(v) ? v.slice(v.indexOf('.') + 1) : v;
  }
  function num(value, digits) {
    var n = Number(value);
    return isFinite(n) ? n.toFixed(digits == null ? 2 : digits) : '—';
  }
  function signed(value) {
    var n = Number(value);
    if (!isFinite(n)) return '—';
    return (n > 0 ? '+' : '') + n.toFixed(2);
  }
  function deltaClass(value) {
    var n = Number(value);
    if (!isFinite(n) || n === 0) return 'is-flat';
    return n > 0 ? 'is-up' : 'is-down';
  }
  function deltaText(value) {
    var n = Number(value);
    if (!isFinite(n)) return '—';
    return signed(n) + ' ' + metricUnit;
  }
  function statusText(status) {
    return ({
      running: '同步中', ok: '正常', auth_required: '需登录', error: '失败',
      never: '未同步', not_configured: '未配置'
    })[status] || (status || '未同步');
  }
  function statusClass(status) {
    if (status === 'ok') return 'is-ok';
    if (status === 'auth_required' || status === 'running') return 'is-warn';
    if (status === 'error') return 'is-error';
    return '';
  }

  function showBanner(text, kind, actionLabel) {
    var banner = $('eblBanner');
    var action = $('eblBannerAction');
    banner.className = 'ebl-banner' + (kind ? ' is-' + kind : '');
    $('eblBannerText').textContent = text;
    if (actionLabel) {
      action.classList.remove('ebl-hidden');
      action.textContent = actionLabel;
    } else {
      action.classList.add('ebl-hidden');
    }
    banner.classList.remove('ebl-hidden');
  }
  function hideBanner() { $('eblBanner').classList.add('ebl-hidden'); }

  function setChart(series, latestLimit, latest) {
    var host = $('eblChart');
    var empty = $('eblChartEmpty');
    if (!series || !series.length) {
      host.innerHTML = '';
      host.classList.add('ebl-hidden');
      empty.classList.remove('ebl-hidden');
      $('eblChartMeta').textContent = '—';
      return;
    }
    host.classList.remove('ebl-hidden');
    empty.classList.add('ebl-hidden');
    $('eblChartMeta').textContent = series.length + ' 个固件 · 标记最新 ' + latest.length;

    var W = 1000, H = 460, L = 64, R = 28, T = 28, B = 62;
    var plotW = W - L - R;
    var plotH = H - T - B;
    var values = series.map(function (row) { return Number(row.value); });
    var lo = Math.min.apply(null, values);
    var hi = Math.max.apply(null, values);
    var pad = Math.max(0.6, (hi - lo) * 0.12);
    var min = lo - pad, max = hi + pad;
    var range = max - min || 1;
    var start = Math.max(0, series.length - latestLimit);

    function xAt(i) { return L + (series.length === 1 ? plotW / 2 : i * plotW / (series.length - 1)); }
    function yAt(v) { return T + (max - v) * plotH / range; }

    var parts = [];
    parts.push('<svg viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" aria-hidden="true">');
    parts.push('<rect x="' + xAt(start) + '" y="' + T + '" width="' + (W - R - xAt(start)) + '" height="' + plotH + '" fill="rgba(111,155,181,.05)"/>');
    for (var g = 0; g <= 4; g++) {
      var gv = max - range * g / 4;
      var gy = yAt(gv);
      parts.push('<line x1="' + L + '" y1="' + gy + '" x2="' + (W - R) + '" y2="' + gy + '" stroke="rgba(238,240,245,.07)" stroke-width="1" vector-effect="non-scaling-stroke"/>');
      parts.push('<text x="' + (L - 12) + '" y="' + (gy + 5) + '" text-anchor="end" fill="#7a8296" font-size="15" font-family="\'Cascadia Mono\',Consolas,monospace">' + num(gv, 1) + '</text>');
    }
    parts.push('<line x1="' + L + '" y1="' + (T + plotH) + '" x2="' + (W - R) + '" y2="' + (T + plotH) + '" stroke="rgba(238,240,245,.12)" stroke-width="1" vector-effect="non-scaling-stroke"/>');

    var step = Math.max(1, Math.ceil(series.length / 6));
    var labelIndexes = [];
    for (var i = 0; i < series.length; i += step) labelIndexes.push(i);
    if (labelIndexes[labelIndexes.length - 1] !== series.length - 1) {
      if (series.length - 1 - labelIndexes[labelIndexes.length - 1] < step) labelIndexes.pop();
      labelIndexes.push(series.length - 1);
    }
    labelIndexes.forEach(function (idx) {
      var lx = xAt(idx);
      parts.push('<text x="' + lx + '" y="' + (H - 24) + '" text-anchor="end" transform="rotate(-32 ' + lx + ' ' + (H - 24) + ')" fill="#7a8296" font-size="15" font-family="\'Cascadia Mono\',Consolas,monospace">' + esc(shortVer(series[idx].firmware)) + '</text>');
    });

    var allPoints = series.map(function (row, idx) { return xAt(idx) + ',' + yAt(values[idx]); }).join(' ');
    parts.push('<polyline points="' + allPoints + '" fill="none" stroke="rgba(163,169,184,.42)" stroke-width="1.8" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>');
    series.forEach(function (row, idx) {
      parts.push('<circle cx="' + xAt(idx) + '" cy="' + yAt(values[idx]) + '" r="2.4" fill="rgba(163,169,184,.5)" vector-effect="non-scaling-stroke"/>');
    });

    var recentPoints = series.slice(start).map(function (row, offset) {
      var idx = start + offset;
      return xAt(idx) + ',' + yAt(values[idx]);
    }).join(' ');
    parts.push('<polyline points="' + recentPoints + '" fill="none" stroke="#6f9bb5" stroke-width="2.8" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>');
    series.forEach(function (row, idx) {
      if (idx < start) return;
      var isLast = idx === series.length - 1;
      parts.push('<circle cx="' + xAt(idx) + '" cy="' + yAt(values[idx]) + '" r="' + (isLast ? 5 : 3.6) + '" fill="' + (isLast ? '#84b6cf' : 'rgba(111,155,181,.72)') + '" stroke="rgba(111,155,181,.30)" stroke-width="1.2" vector-effect="non-scaling-stroke"/>');
    });
    var lastX = xAt(series.length - 1);
    var lastY = yAt(values[series.length - 1]);
    parts.push('<text x="' + lastX + '" y="' + (lastY - 16) + '" text-anchor="end" fill="#a8c8dc" font-size="17" font-weight="500" font-family="\'Cascadia Mono\',Consolas,monospace">' + num(values[series.length - 1]) + ' ' + metricUnit + '</text>');
    parts.push('</svg>');
    host.innerHTML = parts.join('');
  }

  function renderLatest(latest) {
    var body = $('eblLatestBody');
    if (!latest || !latest.length) {
      body.innerHTML = '<p class="ebl-empty">暂无 EBL 数据</p>';
      $('eblLatestMeta').textContent = '—';
      return;
    }
    $('eblLatestMeta').textContent = latest.length + ' 个';
    body.innerHTML = latest.map(function (row) {
      var count = row.record_count == null ? '—' : row.record_count;
      var delta = row.delta == null ? '—' : signed(row.delta);
      return '<div class="ebl-latest-row' + (row.is_latest ? ' is-latest' : '') + '">' +
        '<span class="ebl-latest-ver">' + esc(row.firmware) + (row.is_latest ? '<em>最新</em>' : '') + '</span>' +
        '<span class="ebl-latest-value">' + num(row.value) + ' <small>' + esc(metricUnit) + '</small></span>' +
        '<span class="ebl-latest-count">' + esc(count) + '</span>' +
        '<span class="ebl-latest-delta ' + deltaClass(row.delta) + '">' + esc(delta) + '</span>' +
        '</div>';
    }).join('');
  }

  function renderSeries(payload) {
    var body = $('eblSeriesBody');
    var series = payload.series || [];
    var latest = payload.latest || [];
    if (!series.length) {
      body.innerHTML = '<tr><td colspan="6" class="ebl-empty">暂无 EBL 数据</td></tr>';
      $('eblSeriesMeta').textContent = '0 个固件';
      return;
    }
    $('eblSeriesMeta').textContent = series.length + ' 个固件';
    var latestNames = {};
    latest.forEach(function (row) { latestNames[row.firmware] = true; });
    body.innerHTML = series.map(function (row, index) {
      var isLatest = row.is_latest || index === series.length - 1;
      var isRecent = latestNames[row.firmware];
      var count = row.record_count == null ? '—' : row.record_count;
      var delta = row.delta == null ? '—' : signed(row.delta);
      var tag = isLatest ? '<span class="ebl-tag">最新</span>' : (isRecent ? '<span class="ebl-tag">近 3 版</span>' : '');
      var state = isLatest ? '最新' : (isRecent ? '最新 3 版' : '历史');
      return '<tr class="' + (isLatest ? 'is-latest' : '') + '">' +
        '<td>' + String(index + 1).padStart(2, '0') + '</td>' +
        '<td class="ebl-ver">' + esc(row.firmware) + tag + '</td>' +
        '<td class="is-num is-strong">' + num(row.value) + '</td>' +
        '<td class="is-num">' + esc(count) + '</td>' +
        '<td class="is-num ' + (row.delta > 0 ? 'ebl-delta-up' : (row.delta < 0 ? 'ebl-delta-down' : '')) + '">' + esc(delta) + '</td>' +
        '<td>' + state + '</td>' +
        '</tr>';
    }).join('');
  }

  function renderHistory(history) {
    var body = $('eblHistoryBody');
    if (!history || !history.length) {
      body.innerHTML = '<tr><td colspan="4" class="ebl-empty">尚无同步记录</td></tr>';
      return;
    }
    body.innerHTML = history.map(function (row) {
      var latest = (row.latest || []).map(function (item) {
        return esc(item.firmware) + ' ' + num(item.value);
      }).join(' · ');
      return '<tr>' +
        '<td class="ebl-ver">' + esc(row.captured_at || '—') + '</td>' +
        '<td>' + esc(row.source_as_of || '—') + '</td>' +
        '<td class="is-num">' + esc(row.series_count == null ? '—' : row.series_count) + '</td>' +
        '<td>' + (latest || '—') + '</td>' +
        '</tr>';
    }).join('');
  }

  function renderSync(payload) {
    var sync = payload.sync || {};
    var auth = payload.auth || {};
    var schedule = payload.schedule || {};
    var status = sync.status || 'never';
    var badge = $('eblSyncStatus');
    badge.textContent = statusText(status);
    badge.className = 'ebl-status ' + statusClass(status);
    $('eblLastSuccess').textContent = sync.last_success_at || '—';
    $('eblLastAttempt').textContent = sync.last_attempt_at || sync.updated_at || '—';
    $('eblSyncMessage').textContent = sync.message || '—';
    $('eblScheduleState').textContent = schedule.configured
      ? ('已配置 ' + schedule.count + ' 个 · ' + (schedule.next_run || '待计算'))
      : '未配置';
    $('eblSourceState').textContent = (payload.source && payload.source.label) || 'Looker Studio';
    $('eblLoginBtn').classList.toggle('ebl-hidden', !(status === 'auth_required' || auth.required));

    if (status === 'not_configured') {
      return;
    }
    if (sync.status === 'auth_required' || auth.required) {
      showBanner('Looker Studio 登录失效，无法拉取最新 EBL 数据。请打开登录窗口完成 Google 登录。',
        'warn', '打开登录窗口');
      maybeOpenAuthModal();
    } else if (sync.status === 'error') {
      showBanner(sync.message || 'EBL 数据拉取失败，当前展示上次成功的数据。', 'error', null);
    } else if (sync.status === 'running') {
      showBanner('正在从 Looker Studio 拉取 EBL 数据，页面会自动刷新。', '', null);
    } else if (auth.pending) {
      showBanner('登录窗口已打开，请在 Chrome 中完成 Google 登录。完成后页面会自动同步。', 'warn', null);
    } else {
      hideBanner();
    }
  }

  function render(payload) {
    overview = payload;
    metricUnit = (payload.metric && payload.metric.unit) || '天';
    var unitNodes = ['eblLatestUnit', 'eblAvg3Unit'];
    unitNodes.forEach(function (id) { if ($(id)) $(id).textContent = metricUnit; });
    if ($('eblSeriesValueHead')) $('eblSeriesValueHead').textContent = 'EBL 75th（' + metricUnit + '）';
    var project = payload.project || {};
    projectKey = (project.key || projectKey).toUpperCase();
    var configured = payload.configured !== false;
    $('eblProjectBadge').textContent = project.key || projectKey;
    $('eblProjectCrumb').textContent = project.name || project.key || projectKey;
    $('eblProjectCrumb').href = '/project/' + encodeURIComponent(projectKey);
    $('eblScheduleLink').href = '/scheduler?type=ebl_sync&project=' + encodeURIComponent(projectKey);
    $('eblSyncBtn').disabled = !configured;
    $('eblSourceBtn').textContent = configured ? '数据源' : '配置数据源';

    if (!configured) {
      showBanner('「' + (project.name || projectKey) + '」还没有绑定 EBL 报表页。点右上角「配置数据源」粘贴 Looker 当前页链接，保存后即可同步。',
        'warn', null);
    }
    $('eblChartEmpty').textContent = configured ? '暂无 EBL 数据' : '尚未配置数据源';
    document.body.classList.toggle('ebl-is-unconfigured', !configured);

    var summary = payload.summary || {};
    var latestValue = summary.latest_value;
    $('eblLatestValue').textContent = latestValue == null ? '—' : num(latestValue);
    $('eblLatestFirmware').textContent = summary.latest_firmware || '—';
    var latestDelta = $('eblLatestDelta');
    latestDelta.textContent = summary.latest_delta == null ? '—' : deltaText(summary.latest_delta);
    latestDelta.className = 'ebl-kpi-delta ' + deltaClass(summary.latest_delta);
    $('eblAvg3').textContent = summary.avg_latest_3 == null ? '—' : num(summary.avg_latest_3);
    $('eblAvg3Note').textContent = summary.series_count
      ? ('取最新 ' + Math.min(payload.latest_limit || 3, summary.series_count) + ' / ' + summary.series_count + ' 个固件')
      : '—';
    var sample = summary.sample_total;
    $('eblSample').textContent = sample ? sample : (summary.sample_known ? '0' : '—');
    $('eblSampleNote').textContent = summary.sample_known
      ? ('已知 ' + summary.sample_known + ' 个版本的样本数')
      : '样本数未采集';
    $('eblDataTime').textContent = (payload.source && payload.source.as_of) || payload.captured_at || '—';
    $('eblFreshness').textContent = (payload.freshness && payload.freshness.label) || '—';

    renderLatest(payload.latest);
    renderSeries(payload);
    renderHistory(payload.history);
    renderSync(payload);
    setChart(payload.series || [], payload.latest_limit || 3, payload.latest || []);
    $('eblChartNote').textContent = '横轴由旧到新；纵轴单位' + metricUnit;
    var source = payload.source || {};
    var note = '来源：' + (source.label || 'Looker Studio') + ' · 数据时间 ' + (source.as_of || payload.captured_at || '—');
    if (payload.selection_note) note += ' · ' + payload.selection_note;
    $('eblSourceNote').innerHTML = esc(note) +
      (source.url ? ' · <a href="' + esc(source.url) + '" target="_blank" rel="noopener">打开 Looker Studio</a>' : '');
  }

  function showError(message) {
    showBanner(message || 'EBL 数据读取失败', 'error', null);
  }

  async function load() {
    try {
      var res = await fetch(API + '/overview?project=' + encodeURIComponent(projectKey), { cache: 'no-store' });
      var json = await res.json();
      if (!json || json.status !== 'success') {
        showError((json && json.error) || 'EBL 数据读取失败');
        return;
      }
      render(json.data);
    } catch (err) {
      showError('EBL 数据读取失败：' + err.message);
    }
  }

  function clearPoll() {
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  }
  function pollSync(delay) {
    clearPoll();
    pollTimer = setTimeout(async function () {
      await load();
      if (overview && overview.sync && overview.sync.status === 'running') {
        pollSync(1600);
      } else {
        $('eblSyncBtn').disabled = false;
      }
    }, delay || 1400);
  }

  async function syncNow() {
    var btn = $('eblSyncBtn');
    btn.disabled = true;
    sessionStorage.removeItem('ebl-auth-dismissed');
    modalShown = false;
    hideBanner();
    showBanner('正在启动 EBL 同步…', '', null);
    try {
      var res = await fetch(API + '/sync', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project: projectKey })
      });
      var json = await res.json();
      if (!json || (json.status !== 'success' && json.status !== 'pending')) {
        btn.disabled = false;
        showError((json && json.error) || '同步启动失败');
        return;
      }
      showBanner(json.data && json.data.message || '同步已启动', '', null);
      pollSync(1200);
    } catch (err) {
      btn.disabled = false;
      showError('同步启动失败：' + err.message);
    }
  }

  function openAuthModal() {
    $('eblAuthModal').hidden = false;
    document.body.style.overflow = 'hidden';
  }
  function closeAuthModal() {
    $('eblAuthModal').hidden = true;
    document.body.style.overflow = '';
    sessionStorage.setItem('ebl-auth-dismissed', '1');
  }
  function maybeOpenAuthModal() {
    if (modalShown) return;
    if (sessionStorage.getItem('ebl-auth-dismissed') === '1') return;
    modalShown = true;
    openAuthModal();
  }

  function setAuthPending(text) {
    $('eblAuthText').textContent = text;
    $('eblAuthStart').disabled = true;
    $('eblAuthHint').textContent = '登录窗口已打开。完成 Google 登录后，页面会自动检测并同步；也可以关闭窗口后回来重试。';
  }

  async function startLogin() {
    openAuthModal();
    $('eblAuthStart').disabled = true;
    $('eblAuthText').textContent = '正在打开 Chrome 登录窗口…';
    try {
      var res = await fetch(API + '/auth/start', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project: projectKey })
      });
      var json = await res.json();
      if (!json || (json.status !== 'success' && json.status !== 'pending')) {
        $('eblAuthStart').disabled = false;
        $('eblAuthText').textContent = (json && (json.error || (json.data && json.data.message))) || '打开登录窗口失败';
        return;
      }
      setAuthPending('登录窗口已打开。请在 Chrome 中完成 Google 登录。');
      showBanner('登录窗口已打开，请在 Chrome 中完成 Google 登录。', 'warn', null);
      pollAuth();
    } catch (err) {
      $('eblAuthStart').disabled = false;
      $('eblAuthText').textContent = '打开登录窗口失败：' + err.message;
    }
  }

  function pollAuth() {
    if (authPollTimer) clearTimeout(authPollTimer);
    authPollTimer = setTimeout(async function () {
      try {
        var res = await fetch(API + '/auth/status?project=' + encodeURIComponent(projectKey), { cache: 'no-store' });
        var json = await res.json();
        var state = (json && json.data) || {};
        if (state.pending) {
          pollAuth();
          return;
        }
        if (state.logged_in) {
          $('eblAuthStart').disabled = false;
          $('eblAuthText').textContent = 'Google 登录已确认，正在同步最新 EBL 数据。';
          $('eblAuthHint').textContent = state.message || '登录成功。';
          setTimeout(function () { closeAuthModal(); syncNow(); }, 600);
          return;
        }
        $('eblAuthStart').disabled = false;
        $('eblAuthText').textContent = state.message || '登录尚未完成，请重新打开登录窗口。';
        $('eblAuthHint').textContent = '若 Chrome 登录被拦截，请确认已选择正确的 Google 账号后重试。';
      } catch (err) {
        $('eblAuthStart').disabled = false;
        $('eblAuthText').textContent = '检查登录状态失败：' + err.message;
      }
    }, 2200);
  }

  function openSourceModal() {
    var project = (overview && overview.project) || {};
    $('eblSourceTitle').textContent = (project.name || projectKey) + ' · 数据源';
    $('eblSourceInput').value = project.report_url || '';
    $('eblSourceMsg').textContent = '';
    $('eblSourceModal').hidden = false;
    document.body.style.overflow = 'hidden';
    setTimeout(function () { $('eblSourceInput').focus(); }, 60);
  }
  function closeSourceModal() {
    $('eblSourceModal').hidden = true;
    document.body.style.overflow = '';
  }

  async function saveSource() {
    var input = $('eblSourceInput');
    var msg = $('eblSourceMsg');
    var save = $('eblSourceSave');
    var url = (input.value || '').trim();
    save.disabled = true;
    msg.textContent = '正在保存…';
    try {
      var res = await fetch(API + '/source', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project: projectKey, report_url: url })
      });
      var json = await res.json();
      if (!json || json.status !== 'success') {
        msg.textContent = (json && json.error) || '保存失败';
        save.disabled = false;
        return;
      }
      closeSourceModal();
      await load();
      if (overview) initProjects(overview);
      var warning = (json.data && json.data.warning) || '';
      if (!url) {
        showBanner('已清除数据源。', '', null);
      } else if (warning) {
        showBanner('数据源已保存。' + warning, 'warn', null);
      } else {
        showBanner('数据源已保存，可以点「立即同步」拉取该项目 EBL 数据。', '', null);
      }
    } catch (err) {
      msg.textContent = '保存失败：' + err.message;
    }
    save.disabled = false;
  }

  function pollAll() {
    setTimeout(async function () {
      try {
        var res = await fetch(API + '/sync-all/status', { cache: 'no-store' });
        var json = await res.json();
        var data = (json && json.data) || {};
        if (data.running) {
          var current = '';
          (data.projects || []).forEach(function (p) {
            if (p.key === data.current) current = p.name || p.key;
          });
          var configured = (data.projects || []).filter(function (p) { return p.configured; });
          var finished = configured.filter(function (p) { return p.status !== 'running'; }).length;
          showBanner('全部同步进行中 ' + finished + '/' + configured.length +
            (current ? ' · 正在同步 ' + current : ''), '', null);
          pollAll();
          return;
        }
        var ok = (data.projects || []).filter(function (p) { return p.status === 'ok'; }).length;
        var failed = (data.projects || []).filter(function (p) {
          return p.status === 'error' || p.status === 'auth_required';
        }).length;
        showBanner('全部同步已结束：成功 ' + ok + ' 个' + (failed ? '，失败 ' + failed + ' 个' : '') +
          '。多项目监控已更新。', failed ? 'warn' : '', null);
        $('eblSyncAllBtn').disabled = false;
        await load();
      } catch (err) {
        $('eblSyncAllBtn').disabled = false;
        showError('查询批量同步状态失败：' + err.message);
      }
    }, 2500);
  }

  async function syncAll() {
    var btn = $('eblSyncAllBtn');
    btn.disabled = true;
    showBanner('正在启动全部项目同步…', '', null);
    try {
      var res = await fetch(API + '/sync-all', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
      });
      var json = await res.json();
      if (!json || json.status !== 'success') {
        btn.disabled = false;
        showError((json && json.error) || '批量同步启动失败');
        return;
      }
      showBanner((json.data && json.data.message) || '批量同步已启动', '', null);
      pollAll();
    } catch (err) {
      btn.disabled = false;
      showError('批量同步启动失败：' + err.message);
    }
  }

  function bind() {
    $('eblSyncBtn').addEventListener('click', syncNow);
    $('eblSyncAllBtn').addEventListener('click', syncAll);
    $('eblSourceBtn').addEventListener('click', openSourceModal);
    $('eblSourceSave').addEventListener('click', saveSource);
    $('eblSourceCancel').addEventListener('click', closeSourceModal);
    $('eblSourceModal').addEventListener('click', function (event) {
      if (event.target && event.target.hasAttribute('data-ebl-source-close')) closeSourceModal();
    });
    $('eblLoginBtn').addEventListener('click', function () {
      sessionStorage.removeItem('ebl-auth-dismissed');
      modalShown = false;
      openAuthModal();
    });
    $('eblBannerAction').addEventListener('click', startLogin);
    $('eblAuthStart').addEventListener('click', startLogin);
    $('eblAuthRetry').addEventListener('click', function () {
      closeAuthModal();
      syncNow();
    });
    $('eblAuthLater').addEventListener('click', closeAuthModal);
    $('eblAuthModal').addEventListener('click', function (event) {
      if (event.target && event.target.hasAttribute('data-ebl-close')) closeAuthModal();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape') return;
      if (!$('eblSourceModal').hidden) { closeSourceModal(); return; }
      if (!$('eblAuthModal').hidden) closeAuthModal();
    });
    $('eblProjectSelect').addEventListener('change', function () {
      projectKey = this.value || 'EKSANTOS';
      var url = new URL(window.location.href);
      url.searchParams.set('project', projectKey);
      window.history.replaceState({}, '', url.toString());
      load();
    });
  }

  function initProjects(payload) {
    var select = $('eblProjectSelect');
    if (!select) return;
    var projects = payload.projects || [];
    select.innerHTML = projects.map(function (item) {
      var suffix = item.configured === false ? '（未配置）' : '';
      return '<option value="' + esc(item.key) + '">' + esc(item.name) + ' · ' + esc(item.key) + suffix + '</option>';
    }).join('');
    select.value = projectKey;
  }

  async function boot() {
    bind();
    await load();
    if (overview) initProjects(overview);
  }

  boot();
})();

(function () {
  'use strict';

  var API = '/api/cr-reminder';
  var SEV_LABEL = { blocker: 'Blocker', critical: 'Critical', major: 'Major' };
  var SEV_RANK = { blocker: 0, critical: 1, major: 2 };
  var MODE_LABEL = { blocker: 'Blocker', critical: 'Critical', major: 'Major', custom: '自定义' };
  var state = {
    project: (new URLSearchParams(window.location.search)).get('project') || 'EKSANTOS',
    overview: null,
    mode: 'blocker',
    selected: new Set(),
    customQuery: '',
    customSeverity: 'all',
    smtp: null,
    preview: null,
    sending: false
  };

  function $(id) { return document.getElementById(id); }
  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function text(value, fallback) {
    var v = value == null ? '' : String(value);
    return v || (fallback || '—');
  }

  async function fetchJSON(url, options) {
    var res = await fetch(url, options || { cache: 'no-store' });
    var json = null;
    try { json = await res.json(); } catch (e) { json = null; }
    if (!res.ok || !json || json.status === 'error') {
      var message = (json && (json.error || json.message)) || ('请求失败（HTTP ' + res.status + '）');
      throw new Error(message);
    }
    return json;
  }

  function setBanner(message, kind, meta) {
    var banner = $('crrBanner');
    banner.className = 'crr-banner' + (kind ? ' is-' + kind : '');
    $('crrBannerText').textContent = message || '';
    $('crrBannerMeta').textContent = meta || '';
  }

  function sevBadge(item) {
    var span = document.createElement('span');
    span.className = 'crr-level is-' + (SEV_RANK[item.severity] != null ? item.severity : 'other');
    span.textContent = item.severity_label || SEV_LABEL[item.severity] || item.severity || '—';
    return span;
  }

  function selectedItems() {
    if (!state.overview) return [];
    var items = state.overview.items || [];
    if (state.mode === 'custom') {
      return items.filter(function (item) { return state.selected.has(item.id); });
    }
    return items.filter(function (item) { return item.severity === state.mode; });
  }

  function buildGroups(items) {
    var groups = {};
    items.forEach(function (item) {
      var key = item.owner_key || '__unassigned__';
      if (!groups[key]) {
        groups[key] = {
          key: key,
          name: item.owner_name || key,
          email: item.owner_email || '',
          bound: item.email_bound === true,
          items: [],
          counts: { blocker: 0, critical: 0, major: 0 }
        };
      }
      groups[key].items.push(item);
      if (groups[key].counts[item.severity] != null) groups[key].counts[item.severity] += 1;
      if (!groups[key].email && item.owner_email) groups[key].email = item.owner_email;
      if (item.email_bound === true) groups[key].bound = true;
    });
    return Object.keys(groups).map(function (key) { return groups[key]; }).sort(function (a, b) {
      return (b.counts.blocker - a.counts.blocker) ||
        (b.counts.critical - a.counts.critical) ||
        (b.items.length - a.items.length);
    });
  }

  function selectedCounts(items) {
    var counts = { blocker: 0, critical: 0, major: 0 };
    items.forEach(function (item) { if (counts[item.severity] != null) counts[item.severity] += 1; });
    return counts;
  }

  function levelTags(counts) {
    var wrap = document.createElement('div');
    wrap.className = 'crr-levels';
    ['blocker', 'critical', 'major'].forEach(function (sev) {
      if (!counts[sev]) return;
      var tag = document.createElement('span');
      tag.className = 'crr-level is-' + sev;
      tag.textContent = SEV_LABEL[sev] + ' ' + counts[sev];
      wrap.appendChild(tag);
    });
    if (!wrap.childElementCount) {
      var dash = document.createElement('span');
      dash.textContent = '—';
      wrap.appendChild(dash);
    }
    return wrap;
  }

  function renderKpis() {
    var data = state.overview;
    var counts = data.severity_counts || {};
    $('crrTotal').textContent = data.unresolved_total || 0;
    $('crrBlocker').textContent = counts.blocker || 0;
    $('crrCritical').textContent = counts.critical || 0;
    $('crrMajor').textContent = counts.major || 0;
    $('crrTotalFoot').textContent = data.owner_count + ' 位 owner · ' + text(data.generated_at);
    $('crrBlockerFoot').textContent = counts.blocker ? '最高优先级，建议今天处理' : '当前无 Blocker';
    $('crrCriticalFoot').textContent = counts.critical ? '影响主流程，需尽快收敛' : '当前无 Critical';
    $('crrMajorFoot').textContent = counts.major ? '常规缺陷，按计划推进' : '当前无 Major';
  }

  function renderScopeCounts() {
    var counts = (state.overview && state.overview.severity_counts) || {};
    $('crrScopeBlocker').textContent = counts.blocker || 0;
    $('crrScopeCritical').textContent = counts.critical || 0;
    $('crrScopeMajor').textContent = counts.major || 0;
    $('crrScopeCustom').textContent = state.selected.size;
    $('crrScopeState').textContent = MODE_LABEL[state.mode] || state.mode;
    $('crrSummaryScope').textContent = MODE_LABEL[state.mode] || state.mode;
    Array.prototype.forEach.call(document.querySelectorAll('#crrScopeGrid .crr-scope'), function (btn) {
      btn.classList.toggle('is-active', btn.getAttribute('data-mode') === state.mode);
    });
    $('crrCustomPanel').hidden = state.mode !== 'custom';
  }

  function matchesCustom(item) {
    if (state.customSeverity !== 'all' && item.severity !== state.customSeverity) return false;
    var q = state.customQuery.trim().toLowerCase();
    if (!q) return true;
    return [item.id, item.title, item.module, item.owner_name, item.owner_key]
      .join(' ').toLowerCase().indexOf(q) >= 0;
  }

  function renderCustomRows() {
    if (!state.overview) return;
    var tbody = $('crrCustomRows');
    tbody.innerHTML = '';
    var visible = (state.overview.items || []).filter(matchesCustom);
    visible.forEach(function (item) {
      var tr = document.createElement('tr');

      var checkCell = document.createElement('td');
      var box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = state.selected.has(item.id);
      box.setAttribute('aria-label', '选择 ' + item.id);
      box.addEventListener('change', function () {
        if (box.checked) state.selected.add(item.id);
        else state.selected.delete(item.id);
        renderScopeCounts();
        renderSummary();
        renderRecipients();
        renderCustomAllBox(visible);
      });
      checkCell.appendChild(box);
      tr.appendChild(checkCell);

      var idCell = document.createElement('td');
      var idText = document.createElement('span');
      idText.className = 'crr-cr-id';
      idText.textContent = item.id || '—';
      idCell.appendChild(idText);
      tr.appendChild(idCell);

      var sevCell = document.createElement('td');
      sevCell.appendChild(sevBadge(item));
      tr.appendChild(sevCell);

      var titleCell = document.createElement('td');
      var title = document.createElement('span');
      title.className = 'crr-cr-title';
      title.textContent = item.title || '—';
      title.title = item.title || '';
      titleCell.appendChild(title);
      var mod = document.createElement('span');
      mod.className = 'crr-cr-module';
      mod.textContent = item.module || '—';
      titleCell.appendChild(mod);
      tr.appendChild(titleCell);

      var ownerCell = document.createElement('td');
      var owner = document.createElement('span');
      owner.className = 'crr-cr-owner';
      owner.textContent = item.owner_name || '未指派';
      owner.title = item.owner_key || '';
      ownerCell.appendChild(owner);
      tr.appendChild(ownerCell);

      var statusCell = document.createElement('td');
      statusCell.textContent = item.status || '—';
      tr.appendChild(statusCell);

      var ageCell = document.createElement('td');
      ageCell.className = 'crr-num-col';
      ageCell.textContent = item.age_days == null ? '—' : item.age_days + ' 天';
      tr.appendChild(ageCell);

      tbody.appendChild(tr);
    });
    $('crrCustomEmpty').hidden = visible.length > 0;
    renderCustomAllBox(visible);
  }

  function renderCustomAllBox(visible) {
    var box = $('crrCustomAllBox');
    if (!box) return;
    var selectedVisible = visible.length && visible.every(function (item) { return state.selected.has(item.id); });
    box.checked = !!selectedVisible;
    box.indeterminate = !selectedVisible && visible.some(function (item) { return state.selected.has(item.id); });
  }

  function renderRecipients() {
    if (!state.overview) return;
    var items = selectedItems();
    var groups = buildGroups(items);
    var tbody = $('crrRecipientRows');
    tbody.innerHTML = '';
    groups.forEach(function (group) {
      var tr = document.createElement('tr');

      var ownerCell = document.createElement('td');
      var owner = document.createElement('span');
      owner.className = 'crr-owner';
      owner.textContent = group.name || '未指派';
      ownerCell.appendChild(owner);
      var key = document.createElement('span');
      key.className = 'crr-owner-key';
      key.textContent = group.key || '';
      key.title = group.key || '';
      ownerCell.appendChild(key);
      tr.appendChild(ownerCell);

      var emailCell = document.createElement('td');
      var email = document.createElement('span');
      var ready = group.bound && group.email;
      email.className = 'crr-email' + (ready ? '' : ' is-missing');
      email.textContent = group.email ? (ready ? group.email : group.email + '（未匹配）') : '未绑定';
      emailCell.appendChild(email);
      tr.appendChild(emailCell);

      var countCell = document.createElement('td');
      countCell.className = 'crr-num';
      countCell.textContent = group.items.length;
      tr.appendChild(countCell);

      var levelCell = document.createElement('td');
      levelCell.appendChild(levelTags(group.counts));
      tr.appendChild(levelCell);

      var bindCell = document.createElement('td');
      var bind = document.createElement('span');
      bind.className = 'crr-bind-state' + (ready ? '' : ' is-missing');
      bind.textContent = ready ? '可发送' : '待绑定';
      bindCell.appendChild(bind);
      tr.appendChild(bindCell);

      tbody.appendChild(tr);
    });
    $('crrRecipientPill').textContent = groups.length + ' 位 owner';
    $('crrRecipientEmpty').hidden = groups.length > 0;
  }

  function renderSummary() {
    if (!state.overview) return;
    var items = selectedItems();
    var groups = buildGroups(items);
    var missing = groups.filter(function (group) { return !group.bound || !group.email; }).length;
    var smtp = state.smtp || state.overview.smtp || {};
    var cc = (state.overview.bindings && state.overview.bindings.cc) || [];
    $('crrSummaryTotal').textContent = items.length;
    $('crrSummaryOwners').textContent = groups.length + ' 位';
    $('crrSummaryMails').textContent = groups.length + ' 封';
    $('crrSummaryCc').textContent = cc.length ? cc.join('、') : '未设置';
    $('crrSummarySender').textContent = smtp.configured ? (smtp.username || '已配置') : '未绑定';
    var warning = $('crrSummaryWarning');
    var messages = [];
    if (!items.length) messages.push('当前范围没有 CR。');
    if (missing) messages.push(missing + ' 位 owner 邮箱未匹配，发送前请在绑定中补全。');
    if (!smtp.configured) messages.push('发件邮箱尚未绑定，发送前需要配置 SMTP。');
    if (messages.length) {
      warning.hidden = false;
      warning.textContent = messages.join(' ');
    } else {
      warning.hidden = true;
      warning.textContent = '';
    }
    var button = $('crrSendBtn');
    button.disabled = state.sending || !items.length;
    if (!items.length) button.textContent = '发送催办';
    else if (missing) button.textContent = '先绑定收件邮箱';
    else if (!smtp.configured) button.textContent = '先配置发件邮箱';
    else button.textContent = state.sending ? '发送中…' : '发送催办';
  }

  function renderHistory() {
    var list = (state.overview && state.overview.history) || [];
    var wrap = $('crrHistory');
    wrap.innerHTML = '';
    list.forEach(function (record) {
      var item = document.createElement('div');
      item.className = 'crr-history-item';
      var top = document.createElement('div');
      top.className = 'crr-history-top';
      var title = document.createElement('span');
      title.className = 'crr-history-title';
      title.textContent = (record.cr_count || 0) + ' CR · ' + (record.recipient_count || 0) + ' 位';
      var time = document.createElement('span');
      time.className = 'crr-history-time';
      time.textContent = record.sent_at || '';
      top.appendChild(title);
      top.appendChild(time);
      item.appendChild(top);
      var meta = document.createElement('p');
      meta.className = 'crr-history-meta' + (record.failed ? ' is-failed' : '');
      meta.textContent = '成功 ' + (record.sent || 0) + ' / 失败 ' + (record.failed || 0) + ' · ' + (record.selection_label || '');
      item.appendChild(meta);
      wrap.appendChild(item);
    });
    $('crrHistoryEmpty').hidden = list.length > 0;
  }

  function renderAll() {
    if (!state.overview) return;
    renderKpis();
    renderScopeCounts();
    renderCustomRows();
    renderRecipients();
    renderSummary();
    renderHistory();
  }

  function initProjectSelect() {
    var select = $('crrProjectSelect');
    if (select.options.length) return;
    var projects = state.overview.projects || [];
    select.innerHTML = '';
    projects.forEach(function (project) {
      var opt = document.createElement('option');
      opt.value = project.key;
      opt.textContent = (project.name || project.key) + ' · ' + project.key;
      select.appendChild(opt);
    });
    if (!projects.some(function (p) { return p.key === state.project; })) {
      state.project = projects.length ? projects[0].key : state.project;
    }
    select.value = state.project;
  }

  async function loadOverview(silent) {
    if (!silent) setBanner('正在读取 CR 快照…', '', '');
    try {
      var json = await fetchJSON(API + '/overview?project=' + encodeURIComponent(state.project));
      state.overview = json.data;
      state.project = json.data.project.key;
      state.smtp = json.data.smtp;
      initProjectSelect();
      $('crrProjectSelect').value = state.project;
      $('crrProjectBadge').textContent = state.project;
      $('crrProjectCrumb').textContent = json.data.project.name || state.project;
      $('crrProjectCrumb').href = '/project/' + encodeURIComponent(state.project);
      $('crrEblLink').href = '/ebl?project=' + encodeURIComponent(state.project);
      var url = new URL(window.location.href);
      url.searchParams.set('project', state.project);
      window.history.replaceState({}, '', url.toString());
      var ids = new Set((json.data.items || []).map(function (item) { return item.id; }));
      state.selected = new Set(Array.from(state.selected).filter(function (id) { return ids.has(id); }));
      renderAll();
      if (!silent) {
        setBanner(
          '已读取 ' + (json.data.project.name || state.project) + ' 的 CR 快照：' + (json.data.unresolved_total || 0) + ' 条未解决，' + (json.data.owner_count || 0) + ' 位 owner。',
          '', text(json.data.generated_at)
        );
      }
    } catch (err) {
      setBanner('读取失败：' + err.message, 'error', '');
    }
  }

  function setMode(mode) {
    state.mode = mode;
    renderScopeCounts();
    renderRecipients();
    renderSummary();
    if (mode === 'custom') {
      $('crrCustomSearch').focus();
      renderCustomRows();
    }
  }

  function fillSmtpForm(cfg) {
    state.smtp = cfg || {};
    $('crrSmtpHost').value = cfg.smtp_host || '';
    $('crrSmtpPort').value = cfg.smtp_port || 587;
    $('crrSmtpUser').value = cfg.username || '';
    $('crrSmtpFrom').value = cfg.from_name || '';
    $('crrSmtpPass').value = '';
    $('crrSmtpTls').checked = cfg.use_tls !== false;
    var hint = $('crrSmtpHint');
    hint.className = 'crr-form-hint' + (cfg.configured ? '' : ' is-error');
    hint.textContent = cfg.configured
      ? ('已绑定：' + (cfg.username || '') + (cfg.password_set ? '' : '（未保存密码）'))
      : '尚未配置发件邮箱';
    renderSummary();
  }

  async function openBindModal() {
    $('crrBindModal').hidden = false;
    try {
      var json = await fetchJSON(API + '/smtp');
      fillSmtpForm(json.data);
    } catch (err) {
      fillSmtpForm(state.overview ? state.overview.smtp : {});
      $('crrSmtpHint').className = 'crr-form-hint is-error';
      $('crrSmtpHint').textContent = '读取发件配置失败：' + err.message;
    }
    renderBindRows();
    var bindings = (state.overview && state.overview.bindings) || {};
    $('crrBindCc').value = (bindings.cc || []).join(', ');
    $('crrBindSignature').value = bindings.signature || '';
    $('crrBindHint').textContent = '';
    $('crrBindHint').className = 'crr-form-hint';
  }

  function renderBindRows() {
    var tbody = $('crrBindRows');
    tbody.innerHTML = '';
    var owners = (state.overview && state.overview.owners) || [];
    owners.forEach(function (owner) {
      var tr = document.createElement('tr');
      var ownerCell = document.createElement('td');
      var name = document.createElement('div');
      name.className = 'crr-bind-owner';
      name.textContent = owner.name || owner.key;
      var key = document.createElement('div');
      key.className = 'crr-owner-key';
      key.textContent = owner.key || '';
      ownerCell.appendChild(name);
      ownerCell.appendChild(key);
      tr.appendChild(ownerCell);

      var countCell = document.createElement('td');
      countCell.className = 'crr-bind-count';
      countCell.textContent = owner.count || 0;
      tr.appendChild(countCell);

      var emailCell = document.createElement('td');
      var email = document.createElement('input');
      email.className = 'crr-input';
      email.type = 'email';
      email.value = owner.email || '';
      email.placeholder = 'owner@company.com';
      email.setAttribute('data-bind-email', owner.key || '');
      emailCell.appendChild(email);
      tr.appendChild(emailCell);

      var nameCell = document.createElement('td');
      var display = document.createElement('input');
      display.className = 'crr-input';
      display.type = 'text';
      display.value = owner.name || '';
      display.placeholder = '显示名';
      display.setAttribute('data-bind-name', owner.key || '');
      nameCell.appendChild(display);
      tr.appendChild(nameCell);

      tbody.appendChild(tr);
    });
  }

  async function saveSmtp() {
    var button = $('crrSmtpSave');
    button.disabled = true;
    var hint = $('crrSmtpHint');
    hint.className = 'crr-form-hint';
    hint.textContent = '保存中…';
    try {
      var json = await fetchJSON(API + '/smtp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          smtp_host: $('crrSmtpHost').value.trim(),
          smtp_port: Number($('crrSmtpPort').value || 587),
          username: $('crrSmtpUser').value.trim(),
          from_name: $('crrSmtpFrom').value.trim(),
          password: $('crrSmtpPass').value,
          use_tls: $('crrSmtpTls').checked
        })
      });
      fillSmtpForm(json.data);
      if (state.overview) state.overview.smtp = json.data;
      hint.className = 'crr-form-hint';
      hint.textContent = '发件邮箱已保存';
      setBanner('发件邮箱已保存，可以测试连接或直接发送。', 'success', '');
    } catch (err) {
      hint.className = 'crr-form-hint is-error';
      hint.textContent = '保存失败：' + err.message;
    } finally {
      button.disabled = false;
    }
  }

  async function testSmtp() {
    var button = $('crrSmtpTest');
    button.disabled = true;
    var hint = $('crrSmtpHint');
    hint.className = 'crr-form-hint';
    hint.textContent = '正在连接 SMTP…';
    try {
      await fetchJSON(API + '/smtp/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      hint.className = 'crr-form-hint';
      hint.textContent = 'SMTP 连接测试成功';
    } catch (err) {
      hint.className = 'crr-form-hint is-error';
      hint.textContent = '连接失败：' + err.message;
    } finally {
      button.disabled = false;
    }
  }

  async function saveBindings() {
    if (!state.overview) return;
    var button = $('crrBindSave');
    button.disabled = true;
    var hint = $('crrBindHint');
    hint.className = 'crr-form-hint';
    hint.textContent = '保存中…';
    var owners = {};
    Array.prototype.forEach.call(document.querySelectorAll('#crrBindRows input[data-bind-email]'), function (input) {
      var key = input.getAttribute('data-bind-email');
      var email = input.value.trim();
      var nameInput = document.querySelector('#crrBindRows input[data-bind-name="' + key.replace(/"/g, '\\"') + '"]');
      var name = nameInput ? nameInput.value.trim() : '';
      if (!email && !name) return;
      owners[key] = { email: email, name: name };
    });
    try {
      await fetchJSON(API + '/bindings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          project: state.project,
          owners: owners,
          cc: $('crrBindCc').value.trim(),
          signature: $('crrBindSignature').value.trim()
        })
      });
      hint.textContent = '收件人绑定已保存';
      $('crrBindModal').hidden = true;
      await loadOverview(true);
      setBanner('收件人绑定已保存。', 'success', '');
    } catch (err) {
      hint.className = 'crr-form-hint is-error';
      hint.textContent = '保存失败：' + err.message;
    } finally {
      button.disabled = false;
    }
  }

  function buildSelectionPayload(includeConfirm) {
    var payload = { project: state.project, mode: state.mode };
    if (state.mode === 'custom') {
      payload.cr_ids = Array.from(state.selected);
    } else {
      payload.severities = [state.mode];
    }
    if (includeConfirm) payload.confirm = true;
    return payload;
  }

  async function startSend() {
    if (!state.overview) return;
    var items = selectedItems();
    if (!items.length) { setBanner('当前范围没有可发送的 CR。', 'warn', ''); return; }
    var groups = buildGroups(items);
    var missing = groups.filter(function (group) { return !group.bound || !group.email; });
    var smtp = state.smtp || state.overview.smtp || {};
    if (missing.length) {
      setBanner('有 ' + missing.length + ' 位 owner 邮箱未匹配，请先补全。', 'warn', '');
      openBindModal();
      return;
    }
    if (!smtp.configured) {
      setBanner('发件邮箱尚未绑定，请先配置 SMTP。', 'warn', '');
      openBindModal();
      return;
    }
    var button = $('crrSendBtn');
    button.disabled = true;
    button.textContent = '生成预览…';
    try {
      var json = await fetchJSON(API + '/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildSelectionPayload(false))
      });
      state.preview = json.data;
      showConfirm(json.data);
    } catch (err) {
      setBanner('生成预览失败：' + err.message, 'error', '');
    } finally {
      button.disabled = false;
      renderSummary();
    }
  }

  function showConfirm(preview) {
    var body = $('crrConfirmBody');
    var cc = (preview.cc || []).join('、') || '未设置';
    var head = '<p>将向 <strong>' + preview.recipient_count + '</strong> 位 owner 发送 <strong>' + preview.recipient_count + '</strong> 封邮件，共 <strong>' + preview.total + '</strong> 个未解决 CR。</p>' +
      '<p>范围：<strong>' + esc(preview.selection_label || MODE_LABEL[state.mode]) + '</strong>；固定抄送：<strong>' + esc(cc) + '</strong>。</p>';
    var list = document.createElement('ul');
    list.className = 'crr-confirm-list';
    (preview.groups || []).slice(0, 12).forEach(function (group) {
      var li = document.createElement('li');
      var left = document.createElement('span');
      left.textContent = group.owner_name + ' · ' + group.email;
      var right = document.createElement('span');
      right.textContent = group.count + ' 个 CR';
      li.appendChild(left);
      li.appendChild(right);
      list.appendChild(li);
    });
    if (preview.groups && preview.groups.length > 12) {
      var more = document.createElement('li');
      more.textContent = '还有 ' + (preview.groups.length - 12) + ' 位 owner…';
      list.appendChild(more);
    }
    body.innerHTML = head;
    body.appendChild(list);
    if (preview.sample) {
      var details = document.createElement('details');
      details.className = 'crr-mail-preview';
      var summary = document.createElement('summary');
      summary.textContent = '查看邮件正文示例 · ' + preview.sample.owner_name;
      var subject = document.createElement('p');
      subject.className = 'crr-mail-subject';
      subject.textContent = '主题：' + preview.sample.subject;
      var pre = document.createElement('pre');
      pre.textContent = preview.sample.text || '';
      details.appendChild(summary);
      details.appendChild(subject);
      details.appendChild(pre);
      body.appendChild(details);
    }
    $('crrConfirmModal').hidden = false;
  }

  async function confirmSend() {
    if (state.sending) return;
    state.sending = true;
    var button = $('crrConfirmSend');
    button.disabled = true;
    button.textContent = '发送中…';
    renderSummary();
    try {
      var json = await fetchJSON(API + '/send', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildSelectionPayload(true))
      });
      var data = json.data || {};
      var kind = data.status === 'success' ? 'success' : (data.status === 'partial' ? 'warn' : 'error');
      var message = data.status === 'success'
        ? ('催办邮件已发送：' + (data.sent || 0) + ' 封，覆盖 ' + (data.recipient_count || 0) + ' 位 owner。')
        : ('发送完成：成功 ' + (data.sent || 0) + ' 封，失败 ' + (data.failed || 0) + ' 封。');
      if (data.record && data.record.results) {
        var failed = data.record.results.filter(function (r) { return r.status === 'failed'; });
        if (failed.length) message += ' 失败示例：' + failed[0].owner_name + '（' + (failed[0].error || '未知错误') + '）';
      }
      setBanner(message, kind, data.record ? data.record.sent_at : '');
      $('crrConfirmModal').hidden = true;
      await loadOverview(true);
    } catch (err) {
      setBanner('发送失败：' + err.message, 'error', '');
      $('crrConfirmModal').hidden = true;
    } finally {
      state.sending = false;
      button.disabled = false;
      button.textContent = '确认并发送';
      renderSummary();
    }
  }

  function bind() {
    $('crrProjectSelect').addEventListener('change', function () {
      state.project = this.value || 'EKSANTOS';
      state.selected.clear();
      loadOverview(false);
    });
    $('crrRefreshBtn').addEventListener('click', function () { loadOverview(false); });
    $('crrBindBtn').addEventListener('click', openBindModal);
    Array.prototype.forEach.call(document.querySelectorAll('#crrScopeGrid .crr-scope'), function (button) {
      button.addEventListener('click', function () { setMode(button.getAttribute('data-mode')); });
    });
    var searchTimer = null;
    $('crrCustomSearch').addEventListener('input', function () {
      var value = this.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () {
        state.customQuery = value;
        renderCustomRows();
      }, 120);
    });
    $('crrCustomSeverity').addEventListener('change', function () {
      state.customSeverity = this.value;
      renderCustomRows();
    });
    $('crrCustomAll').addEventListener('click', toggleAllVisible);
    $('crrCustomAllBox').addEventListener('change', toggleAllVisible);
    $('crrSendBtn').addEventListener('click', startSend);
    $('crrConfirmSend').addEventListener('click', confirmSend);
    $('crrSmtpSave').addEventListener('click', saveSmtp);
    $('crrSmtpTest').addEventListener('click', testSmtp);
    $('crrBindSave').addEventListener('click', saveBindings);
    Array.prototype.forEach.call(document.querySelectorAll('[data-crr-close]'), function (node) {
      node.addEventListener('click', function () { $('crrBindModal').hidden = true; });
    });
    Array.prototype.forEach.call(document.querySelectorAll('[data-crr-confirm-close]'), function (node) {
      node.addEventListener('click', function () { $('crrConfirmModal').hidden = true; });
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        $('crrBindModal').hidden = true;
        $('crrConfirmModal').hidden = true;
      }
    });
  }

  function toggleAllVisible() {
    var visible = ((state.overview && state.overview.items) || []).filter(matchesCustom);
    var all = visible.length && visible.every(function (item) { return state.selected.has(item.id); });
    visible.forEach(function (item) {
      if (all) state.selected.delete(item.id);
      else state.selected.add(item.id);
    });
    renderScopeCounts();
    renderSummary();
    renderRecipients();
    renderCustomRows();
  }

  bind();
  loadOverview(false);
})();

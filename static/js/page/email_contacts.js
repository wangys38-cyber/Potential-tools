/* 邮件通讯录（设置页 · v13.3.28）
 * 维护本地 email_contacts.json：新增 / 搜索 / 设为自己 / 收藏 / 删除 / 批量导入 / 从 Outlook 导入。
 * 发邮件时（智能体语音指令 / 邮件发送接口）会按姓名、别名、拼音同音字自动解析成邮箱。
 */
(function () {
    'use strict';

    var _ecSelfEmail = '';

    function _esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function _state(msg, ok) {
        var el = document.getElementById('ecState');
        if (!el) return;
        el.textContent = msg || '';
        el.style.color = ok === false ? 'var(--pt-negative, #e5484d)' : (ok ? 'var(--pt-positive, #4cc38a)' : '');
    }

    function _toast(msg, kind) {
        if (typeof showToast === 'function') showToast(msg, kind);
    }

    window.ecReload = function () {
        var list = document.getElementById('ecList');
        if (!list) return;
        var q = (document.getElementById('ecSearch') && document.getElementById('ecSearch').value || '').trim();
        var url = '/api/email/contacts' + (q ? '?q=' + encodeURIComponent(q) : '');
        list.textContent = '加载中…';
        fetch(url).then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
            .then(function (res) {
                if (!res.ok || res.body.status !== 'success') {
                    list.textContent = '加载失败：' + (res.body.error || '请先登录');
                    return;
                }
                var items = res.body.contacts || [];
                _ecSelfEmail = res.body.self_email || '';
                var cnt = document.getElementById('ecCount');
                if (cnt) cnt.textContent = '共 ' + items.length + ' 位联系人';
                var hint = document.getElementById('ecSelfHint');
                if (hint) {
                    hint.textContent = _ecSelfEmail
                        ? '「我 / 发我邮箱」当前指向：' + _ecSelfEmail
                        : '尚未设置本人邮箱：勾选「这是我的邮箱」添加，或在「邮件发送」里配置发件邮箱';
                }
                if (!items.length) {
                    list.innerHTML = '<div style="color:var(--pt-text-3);font-size:13px;padding:10px 0;">'
                        + (q ? '没有匹配「' + _esc(q) + '」的联系人' : '通讯录还是空的：先添加常用收件人，或点「从本机 Outlook 导入」。')
                        + '</div>';
                    return;
                }
                var rows = items.map(function (c) {
                    var tags = [];
                    if (c.is_self) tags.push('<span class="status-badge info"><span class="status-dot"></span>我</span>');
                    if (c.favorite) tags.push('<span class="status-badge ok"><span class="status-dot"></span>常用</span>');
                    var aliases = (c.aliases || []).length
                        ? '<div style="font-size:12px;color:var(--pt-text-3);">别名：' + _esc((c.aliases || []).join('、')) + '</div>' : '';
                    var note = c.note ? '<div style="font-size:12px;color:var(--pt-text-3);">' + _esc(c.note) + '</div>' : '';
                    return '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 0;border-top:1px solid var(--pt-border);">'
                        + '<div style="min-width:0;">'
                        + '<div style="font-weight:600;font-size:14px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;">' + _esc(c.name || '未命名') + ' ' + tags.join(' ') + '</div>'
                        + '<div style="font-size:13px;color:var(--pt-text-2);word-break:break-all;">' + _esc(c.email) + '</div>'
                        + aliases + note
                        + '</div>'
                        + '<div style="display:flex;gap:6px;flex-shrink:0;">'
                        + '<button class="btn btn-ghost" title="常用" onclick="ecToggleFav(\'' + _esc(c.id) + '\',' + (c.favorite ? 'false' : 'true') + ')">' + (c.favorite ? '取消常用' : '设为常用') + '</button>'
                        + (c.is_self ? '' : '<button class="btn btn-ghost" title="发给我时用这个邮箱" onclick="ecSetSelf(\'' + _esc(c.id) + '\')">设为我的</button>')
                        + '<button class="btn btn-ghost" onclick="ecDelete(\'' + _esc(c.id) + '\',\'' + _esc(c.name || c.email) + '\')">删除</button>'
                        + '</div></div>';
                }).join('');
                list.innerHTML = rows;
            })
            .catch(function (e) { list.textContent = '加载失败：' + e.message; });
    };

    window.ecSave = function () {
        var name = (document.getElementById('ecName').value || '').trim();
        var email = (document.getElementById('ecEmail').value || '').trim();
        var aliases = (document.getElementById('ecAliases').value || '').trim();
        var note = (document.getElementById('ecNote').value || '').trim();
        var isSelf = !!document.getElementById('ecIsSelf').checked;
        if (!email) { _state('请填写邮箱地址', false); return; }
        _state('保存中…');
        fetch('/api/email/contacts', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name, email: email, aliases: aliases, note: note, is_self: isSelf })
        }).then(function (r) { return r.json(); }).then(function (b) {
            if (b.status === 'success') {
                _state('已添加：' + (b.contact && b.contact.name || email), true);
                document.getElementById('ecName').value = '';
                document.getElementById('ecEmail').value = '';
                document.getElementById('ecAliases').value = '';
                document.getElementById('ecNote').value = '';
                document.getElementById('ecIsSelf').checked = false;
                ecReload();
            } else {
                _state(b.error || '保存失败', false);
            }
        }).catch(function (e) { _state('网络错误：' + e.message, false); });
    };

    window.ecDelete = function (id, label) {
        if (!confirm('确认从邮件通讯录删除「' + label + '」？')) return;
        fetch('/api/email/contacts/' + encodeURIComponent(id), { method: 'DELETE' })
            .then(function (r) { return r.json(); }).then(function (b) {
                if (b.status === 'success') { _toast('已删除'); ecReload(); }
                else { _toast(b.error || '删除失败', 'error'); }
            }).catch(function (e) { _toast('网络错误：' + e.message, 'error'); });
    };

    window.ecToggleFav = function (id, fav) {
        fetch('/api/email/contacts/' + encodeURIComponent(id), {
            method: 'PUT', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ favorite: !!fav })
        }).then(function (r) { return r.json(); }).then(function (b) {
            if (b.status === 'success') ecReload(); else _toast(b.error || '操作失败', 'error');
        }).catch(function (e) { _toast('网络错误：' + e.message, 'error'); });
    };

    window.ecSetSelf = function (id) {
        fetch('/api/email/contacts/' + encodeURIComponent(id), {
            method: 'PUT', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ is_self: true })
        }).then(function (r) { return r.json(); }).then(function (b) {
            if (b.status === 'success') { _toast('已设为「我」的邮箱'); ecReload(); }
            else { _toast(b.error || '操作失败', 'error'); }
        }).catch(function (e) { _toast('网络错误：' + e.message, 'error'); });
    };

    window.ecImportOutlook = function () {
        _state('正在读取本机 Outlook 联系人（最多约 25 秒）…');
        fetch('/api/email/contacts/import-outlook', { method: 'POST' })
            .then(function (r) { return r.json(); }).then(function (b) {
                if (b.status === 'success') {
                    _state('已从 Outlook 导入：新增 ' + (b.added || 0) + '，更新 ' + (b.updated || 0) + '，跳过 ' + (b.skipped || 0), true);
                    ecReload();
                } else {
                    _state(b.error || '导入失败（可先用下方批量导入）', false);
                }
            }).catch(function (e) { _state('网络错误：' + e.message, false); });
    };

    window.ecImportBulk = function () {
        var text = (document.getElementById('ecBulk').value || '').trim();
        if (!text) { _state('请先粘贴要导入的联系人（每行：姓名, 邮箱）', false); return; }
        _state('导入中…');
        fetch('/api/email/contacts/import', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: text })
        }).then(function (r) { return r.json(); }).then(function (b) {
            if (b.status === 'success') {
                _state('导入完成：新增 ' + (b.added || 0) + '，更新 ' + (b.updated || 0) + '，跳过 ' + (b.skipped || 0), true);
                document.getElementById('ecBulk').value = '';
                ecReload();
            } else {
                _state(b.error || '导入失败', false);
            }
        }).catch(function (e) { _state('网络错误：' + e.message, false); });
    };

    document.addEventListener('DOMContentLoaded', function () {
        if (!document.getElementById('sec-contacts')) return;
        var search = document.getElementById('ecSearch');
        if (search) {
            search.addEventListener('keydown', function (ev) {
                if (ev.key === 'Enter') { ev.preventDefault(); ecReload(); }
            });
        }
        ecReload();
    });
})();
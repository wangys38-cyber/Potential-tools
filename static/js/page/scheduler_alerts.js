/* 系统预警：规则开关 + 近 7 天推送记录。挂在 /scheduler 的第 4 个视图上。 */
(function () {
    'use strict';

    var STATE_CN = {
        sent: '已发送',
        failed: '发送失败',
        skipped_no_webhook: '无 Webhook',
        dry_run: '试运行'
    };
    var SEV_CN = { high: '高', medium: '中', low: '低' };

    function $(id) { return document.getElementById(id); }

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function renderRules(rules) {
        var box = $('alertRules');
        if (!box) return;
        box.innerHTML = (rules || []).map(function (r) {
            return '<div class="al-rule" data-rule="' + esc(r.id) + '">'
                + '<div class="al-rule-main">'
                + '<div class="al-rule-name">' + esc(r.name)
                + '<span class="al-sev">' + esc(SEV_CN[r.severity] || r.severity || '') + '</span>'
                + '</div>'
                + '<div class="al-rule-desc">' + esc(r.desc) + '</div>'
                + '</div>'
                + '<button class="al-switch" role="switch" aria-checked="' + (r.enabled ? 'true' : 'false')
                + '" aria-label="' + esc(r.name) + '" data-rule-id="' + esc(r.id) + '"></button>'
                + '</div>';
        }).join('');

        Array.prototype.forEach.call(box.querySelectorAll('.al-switch'), function (btn) {
            btn.addEventListener('click', function () {
                var next = btn.getAttribute('aria-checked') !== 'true';
                setRule(btn.getAttribute('data-rule-id'), next, btn);
            });
        });
    }

    function renderEvents(events) {
        var box = $('alertEvents');
        var empty = $('alertEmpty');
        if (!box) return;
        var rows = events || [];
        empty.hidden = rows.length > 0;
        box.innerHTML = rows.map(function (e) {
            var st = e.state || '';
            var cls = st === 'failed' ? ' is-failed' : (st === 'sent' ? ' is-sent' : '');
            return '<div class="al-row">'
                + '<span class="al-time">' + esc(e.time || '—') + '</span>'
                + '<span class="al-proj">' + esc(e.project_key || '全局') + '</span>'
                + '<span class="al-title">' + esc(e.title || e.rule || '') + '</span>'
                + '<span class="al-state' + cls + '">' + esc(STATE_CN[st] || st) + '</span>'
                + (e.error ? '<span class="al-err">' + esc(e.error) + '</span>' : '')
                + '</div>';
        }).join('');
    }

    function renderSummary(d) {
        var sum = $('alertSum');
        if (sum) {
            sum.textContent = '近 ' + (d.days || 7) + ' 天 · 发送 ' + (d.sent || 0)
                + ' · 失败 ' + (d.failed || 0);
        }
        var tab = $('tabAlertCount');
        if (tab) {
            var n = (d.failed || 0);
            tab.textContent = n ? String(n) : '';
            tab.hidden = !n;
        }
    }

    async function load() {
        try {
            var resp = await fetch('/api/system/alerts?days=7', { credentials: 'same-origin' });
            var json = await resp.json();
            if (!json || json.status !== 'success') throw new Error((json && json.message) || '接口返回异常');
            var d = json.data || {};
            renderRules(d.rules);
            renderEvents(d.events);
            renderSummary(d);
        } catch (err) {
            var box = $('alertEvents');
            if (box) box.innerHTML = '<div class="al-row"><span class="al-title">预警数据加载失败：' + esc(err.message) + '</span></div>';
        }
    }

    async function setRule(ruleId, enabled, btn) {
        btn.disabled = true;
        try {
            var resp = await fetch('/api/system/alerts/rules', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ rule_id: ruleId, enabled: enabled })
            });
            var json = await resp.json();
            if (!json || json.status !== 'success') throw new Error((json && json.message) || '保存失败');
            btn.setAttribute('aria-checked', enabled ? 'true' : 'false');
        } catch (err) {
            window.alert('规则保存失败：' + err.message);
        } finally {
            btn.disabled = false;
        }
    }

    async function runCheck() {
        var btn = $('alertCheckBtn');
        if (!btn) return;
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = '巡检中…';
        try {
            var resp = await fetch('/api/system/alerts/check', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            var json = await resp.json();
            if (!json || json.status !== 'success') throw new Error((json && json.message) || '巡检失败');
            var d = json.data || {};
            btn.textContent = '命中 ' + (d.alerts || []).length + ' 条';
            await load();
            setTimeout(function () { btn.textContent = old; btn.disabled = false; }, 2200);
            return;
        } catch (err) {
            window.alert('巡检失败：' + err.message);
            btn.textContent = old;
            btn.disabled = false;
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        var btn = $('alertCheckBtn');
        if (btn) btn.addEventListener('click', runCheck);
    });

    window.SchedAlerts = { load: load, runCheck: runCheck, setRule: setRule };
})();
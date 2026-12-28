# -*- coding: utf-8 -*-
"""本机 Outlook COM 发信通道（仅 Windows）——邮件默认主通道（v13.3.19 起）。

来源：IOT 周报邮件发送教学包（outlook_mail.py），适配到 Potential-tools。

为什么用它
----------
公司网络里经常出现 SMTP 出不去的情况（内网中继不在白名单、租户关闭 SMTP 基本认证 535、
防火墙只放行 443 等），但这台 Windows 上的 Outlook 客户端已经登录了公司邮箱。
于是「借用已登录的 Outlook 客户端发信」：现代认证（OAuth）由 Outlook 自己完成，
邮件真实投递到收件人邮箱；本工具只负责把已经组装好的 RFC5322（MIME）邮件交给 Outlook。
所有邮件默认优先走这里；Outlook 不可用或发送失败时才改用设置页里配置的公共邮箱 SMTP 兜底。
非 Windows / 没装 pywin32 的机器不受影响（只有真正调用才会 import win32com）。
"""

import logging
import os
import re
import shutil
import tempfile
import time
from email.header import decode_header, make_header
from email.utils import getaddresses

logger = logging.getLogger(__name__)

# Outlook 对象模型常量
OL_MAIL_ITEM = 0
OL_BY_VALUE = 1
OL_NO_LINK = 0
# olFormatHTML：在建正文之前就把正文格式声明成 HTML（否则 Outlook 会先建纯文本正文）
OL_FORMAT_HTML = 2
# PR_ATTACH_CONTENT_ID：让附件变成正文里的 cid 内嵌图，而不是附件栏里的图片
PR_ATTACH_CONTENT_ID = 'http://schemas.microsoft.com/mapi/proptag/0x3712001F'
# PR_ATTACH_MIME_TAG：必须一并写明 image/png、image/jpeg，否则 Exchange 会把内嵌图
# 标成 application/octet-stream，收件人 Outlook 直接不渲染（正文里只剩空白/破图）。
PR_ATTACH_MIME_TAG = 'http://schemas.microsoft.com/mapi/proptag/0x370E001E'
# PR_INTERNET_CPID：邮件「按什么编码上网」。中文 Windows 上 Outlook 默认会猜成
# GBK(936) 或 US-ASCII(20127)，跨租户 / 网页邮箱 / 手机邮箱按 UTF-8 解码就会看到乱码。
# 统一钉成 UTF-8(65001) 后，中文正文一律按 UTF-8 传输。
PR_INTERNET_CPID = 'http://schemas.microsoft.com/mapi/proptag/0x3FDE0003'
UTF8_CODE_PAGE = 65001

# 常见附件的 MIME 类型（普通附件也补上，收件人端才不会显示 octet-stream）
_MIME_BY_EXT = {
    '.pdf': 'application/pdf',
    '.html': 'text/html',
    '.htm': 'text/html',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.gif': 'image/gif',
    '.zip': 'application/zip',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
}


def _guess_mime(name):
    _, ext = os.path.splitext(str(name or '').lower())
    return _MIME_BY_EXT.get(ext, '')


class OutlookMailError(RuntimeError):
    """Outlook 发信失败（消息面向页面使用方，已翻译成人话）"""


def _decode(value):
    if not value:
        return ''
    try:
        return str(make_header(decode_header(str(value))))
    except Exception:
        return str(value)


def _iter_leaf_parts(msg):
    if msg.is_multipart():
        for part in msg.get_payload():
            for leaf in _iter_leaf_parts(part):
                yield leaf
    else:
        yield msg


def _disposition(part):
    return (part.get_content_disposition() or '').lower()


def _filename(part):
    raw = part.get_filename()
    return _decode(raw) if raw else ''


def _safe_name(name, fallback):
    name = os.path.basename(str(name or '').replace('\\', '/')).strip()
    cleaned = ''.join(ch for ch in name if ch not in '<>:"/\\|?*' and ord(ch) >= 32)
    return cleaned or fallback


def _collect(mime_msg):
    """把 MIME 邮件拆成 Outlook 需要的四类内容：html / plain / 内嵌图 / 附件"""
    html_body, text_body = '', ''
    inline_images, attachments = [], []
    for part in _iter_leaf_parts(mime_msg):
        ctype = part.get_content_type()
        disp = _disposition(part)
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        if ctype == 'text/html' and disp != 'attachment' and not html_body:
            html_body = payload.decode(part.get_content_charset() or 'utf-8', 'replace')
        elif ctype == 'text/plain' and disp != 'attachment' and not text_body:
            text_body = payload.decode(part.get_content_charset() or 'utf-8', 'replace')
        elif ctype.startswith('image/') and part.get('Content-ID'):
            cid = str(part.get('Content-ID')).strip().strip('<>')
            filename = _filename(part) or ('inline_%02d.%s' % (len(inline_images), ctype.split('/', 1)[1] or 'png'))
            inline_images.append((cid, ctype.split('/', 1)[1] or 'png', payload, filename))
        elif disp in ('attachment', 'inline') or _filename(part):
            attachments.append((_filename(part), ctype, payload))
    return html_body, text_body, inline_images, attachments


def _find_outlook_exe():
    """定位经典 Outlook（OUTLOOK.EXE）的安装路径；找不到返回空串。

    注意：Windows 11 的「新版 Outlook」（olk.exe）不支持 COM 自动化，
    只有 Office 自带的经典 Outlook 才能被 Dispatch 借用发信。
    """
    if os.name != 'nt':
        return ''
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = winreg.OpenKey(
                    root, r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\OUTLOOK.EXE')
                try:
                    path = winreg.QueryValue(key, None)
                finally:
                    key.Close()
                if path:
                    path = str(path).strip('"')
                    if path and os.path.exists(path):
                        return path
            except OSError:
                continue
    except Exception:
        logger.debug('读取 Outlook 安装路径失败', exc_info=True)
    for path in (
        r'C:\Program Files\Microsoft Office\root\Office16\OUTLOOK.EXE',
        r'C:\Program Files (x86)\Microsoft Office\root\Office16\OUTLOOK.EXE',
        r'C:\Program Files\Microsoft Office\Office16\OUTLOOK.EXE',
        r'C:\Program Files (x86)\Microsoft Office\Office16\OUTLOOK.EXE',
    ):
        if os.path.exists(path):
            return path
    return ''


def _launch_outlook():
    """后台拉起经典 Outlook（不抢焦点）。返回 (是否已发出启动命令, 说明)。"""
    exe = _find_outlook_exe()
    if not exe:
        return False, '本机没有经典 Outlook（OUTLOOK.EXE）；新版 Outlook 不支持 COM 发信'
    try:
        import subprocess
        flags = 0
        if hasattr(subprocess, 'DETACHED_PROCESS'):
            flags = subprocess.DETACHED_PROCESS | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        subprocess.Popen([exe, '/recycle'], close_fds=True, creationflags=flags)
        logger.info('经典 Outlook 未运行，已自动启动：%s', exe)
        return True, exe
    except Exception as exc:
        logger.warning('自动启动经典 Outlook 失败：%s', exc)
        return False, str(exc)


def _outlook_running():
    """经典 Outlook 进程是否还活着（优先 psutil 毫秒级，兜底 tasklist）。"""
    try:
        import psutil
        return any('outlook' in str(p.info.get('name') or '').lower()
                   for p in psutil.process_iter(['name']))
    except Exception as e:
        logger.debug('psutil 检测 Outlook 进程失败，改用 tasklist: %s', e)
    try:
        import subprocess
        tasklist = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'tasklist.exe')
        out = subprocess.run([tasklist, '/FI', 'IMAGENAME eq OUTLOOK.EXE', '/NH'],
                             capture_output=True, text=True, errors='ignore', timeout=5,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout or ''
        return 'OUTLOOK.EXE' in out.upper()
    except Exception:
        return True  # 查不到就当活着，避免误判触发重复拉起


def _connect_outlook(wait=90):
    """拿到 Outlook COM 应用；未运行则自动拉起经典客户端并轮询重连。

    :raises OutlookMailError: 连不上时给出可直接展示的中文原因
    """
    import win32com.client
    try:
        return win32com.client.Dispatch('Outlook.Application')
    except Exception as first_exc:
        launched, info = _launch_outlook()
        if not launched:
            raise OutlookMailError(
                '无法连接本机 Outlook 客户端（%s）。%s，请手动打开 Outlook 并确认账号已登录' % (first_exc, info))
        wait = max(5, int(wait))
        deadline = time.time() + wait
        last_exc = first_exc
        relaunched = False
        t0 = time.time()
        while time.time() < deadline:
            time.sleep(2)
            try:
                return win32com.client.Dispatch('Outlook.Application')
            except Exception as exc:
                last_exc = exc
            # 启动后十几秒进程还没了（被杀/启动即退），再拉起一次
            if not relaunched and time.time() - t0 > 15 and not _outlook_running():
                logger.warning('自动启动的经典 Outlook 未存活，重新拉起一次')
                _launch_outlook()
                relaunched = True
        raise OutlookMailError(
            '已尝试自动启动经典 Outlook，但 %d 秒内仍未连上（%s）。请手动打开 Outlook 并确认账号已登录'
            % (wait, last_exc))


def available():
    """本机是否具备 Outlook COM 通道（Windows + pywin32）"""
    if os.name != 'nt':
        return False
    try:
        import win32com.client  # noqa: F401
    except Exception:
        return False
    return True


def list_accounts():
    """列出本机 Outlook 已登录账号的邮箱地址（诊断/设置页展示用，失败返回 []）。"""
    if not available():
        return []
    try:
        import pythoncom
        import win32com.client
        co_initialized = False
        try:
            pythoncom.CoInitialize()
            co_initialized = True
        except Exception:
            co_initialized = False
        try:
            outlook = _connect_outlook()
            accounts = outlook.GetNamespace('MAPI').Accounts
            out = []
            for idx in range(1, accounts.Count + 1):
                acc = accounts.Item(idx)
                addr = getattr(acc, 'SmtpAddress', '') or ''
                if addr:
                    out.append(addr)
            return out
        finally:
            try:
                del outlook
            except NameError:
                pass
            if co_initialized:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    logger.debug('Outlook 线程 COM 反初始化失败（忽略）', exc_info=True)
    except Exception:
        logger.debug('列出 Outlook 账号失败', exc_info=True)
        return []


def list_contacts(limit=800):
    """读取本机 Outlook「联系人」文件夹（olFolderContacts=10），返回 [{name, email, company, title}]。

    Outlook 不可用 / 未登录时返回 []，绝不抛异常拖垮调用方。
    """
    if not available():
        return []
    try:
        import pythoncom
        import win32com.client
        co_initialized = False
        try:
            pythoncom.CoInitialize()
            co_initialized = True
        except Exception:
            co_initialized = False
        outlook = None
        try:
            outlook = _connect_outlook(wait=30)
            ns = outlook.GetNamespace('MAPI')
            folder = ns.GetDefaultFolder(10)
            items = folder.Items
            try:
                items.Sort('[FullName]')
            except Exception:
                logger.debug('Outlook 联系人排序失败（忽略）', exc_info=True)
            try:
                total = int(items.Count)
            except Exception:
                total = 0
            out, seen = [], set()
            email_re = re.compile(r'^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$')
            for idx in range(1, total + 1):
                if len(out) >= limit:
                    break
                try:
                    it = items.Item(idx)
                    name = str(getattr(it, 'FullName', '') or '').strip()
                    company = str(getattr(it, 'CompanyName', '') or '').strip()
                    title = str(getattr(it, 'JobTitle', '') or '').strip()
                    raw_emails = [str(getattr(it, a, '') or '').strip() for a in
                                  ('Email1Address', 'Email2Address', 'Email3Address')]
                except Exception:
                    logger.debug('读取 Outlook 联系人第 %s 条失败，跳过', idx, exc_info=True)
                    continue
                for em in raw_emails:
                    if em.upper().startswith('SMTP:'):
                        em = em[5:]
                    if not email_re.match(em):
                        continue
                    key = em.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({'name': name or em.split('@', 1)[0], 'email': em,
                                'company': company, 'title': title})
                    break
            return out
        finally:
            try:
                del outlook
            except NameError:
                pass
            if co_initialized:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    logger.debug('Outlook 联系人线程 COM 反初始化失败（忽略）', exc_info=True)
    except Exception:
        logger.debug('读取 Outlook 联系人失败', exc_info=True)
        return []


def send_mime_via_outlook(mime_msg):
    """
    把已组装好的 MIME 邮件交给本机 Outlook 客户端发送。

    :return: 'outlook'（表示已交给 Outlook，真实 Message-ID 由 Exchange 生成）
    :raises OutlookMailError: 任何环节失败，消息可直接展示给用户
    """
    if os.name != 'nt':
        raise OutlookMailError('当前系统不是 Windows，无法使用 Outlook 通道发信')
    try:
        import win32com.client
    except Exception:
        raise OutlookMailError('本机未安装 pywin32（win32com），无法调用 Outlook 发信')

    html_body, text_body, inline_images, attachments = _collect(mime_msg)
    if not html_body and not text_body:
        raise OutlookMailError('邮件正文为空，无法发送')

    to_pairs = getaddresses([_decode(mime_msg.get('To'))])
    cc_pairs = getaddresses([_decode(mime_msg.get('Cc'))])
    to_addr = ';'.join(a for _, a in to_pairs if a)
    cc_addr = ';'.join(a for _, a in cc_pairs if a)
    subject = _decode(mime_msg.get('Subject'))

    tmpdir = tempfile.mkdtemp(prefix='pt_outlook_')
    co_initialized = False
    try:
        # Flask 请求线程默认没有初始化 COM 空间，直接 Dispatch 会报
        # (-2147221008, '尚未调用 CoInitialize。')，所以必须先 CoInitialize。
        try:
            import pythoncom
        except Exception:
            raise OutlookMailError('本机未安装 pywin32（pythoncom），无法调用 Outlook 发信')
        try:
            pythoncom.CoInitialize()
            co_initialized = True
        except Exception:
            # 该线程已初始化过，沿用即可
            co_initialized = False

        try:
            outlook = _connect_outlook()
        except OutlookMailError:
            raise
        except Exception as exc:
            raise OutlookMailError(
                '无法连接本机 Outlook 客户端（%s）。请先打开 Outlook 并确认账号已登录' % exc
            )
        try:
            mail = outlook.CreateItem(OL_MAIL_ITEM)
        except Exception as exc:
            raise OutlookMailError('本机 Outlook 无法新建邮件（%s）' % exc)

        # 发件人：Outlook 只允许用「已配置在客户端里的账号」发信。
        # 若邮件头里的 From 正好是某个已登录账号，就用 SendUsingAccount 指定它；否则沿用默认账号。
        from_pairs = getaddresses([_decode(mime_msg.get('From'))])
        want_from = from_pairs[0][1].lower() if from_pairs and from_pairs[0][1] else ''
        if want_from:
            try:
                accounts = outlook.GetNamespace('MAPI').Accounts
                for idx in range(1, accounts.Count + 1):
                    account = accounts.Item(idx)
                    if (getattr(account, 'SmtpAddress', '') or '').lower() == want_from:
                        mail.SendUsingAccount = account
                        break
            except Exception:
                # 选不到账号不影响发信，保持 Outlook 默认账号即可
                logger.debug('按 From 匹配 Outlook 账号失败，沿用默认账号', exc_info=True)

        # 收件人可以为空（只填抄送也能发）：空字符串赋值会让 Outlook 留一个空白收件人
        if to_addr:
            mail.To = to_addr
        if cc_addr:
            mail.CC = cc_addr
        mail.Subject = subject

        # ▼ 顺序很重要：**先**把「本封邮件的 Internet 编码」钉成 UTF-8，**再**写 HTMLBody。
        #   Outlook 在 `mail.HTMLBody = ...` 赋值的那一刻就会按当前 InternetCodepage
        #   决定内部怎么存这段 HTML，先写正文后设 codepage 中文会变乱码。
        try:
            mail.InternetCodepage = UTF8_CODE_PAGE
        except Exception:
            try:
                mail.PropertyAccessor.SetProperty(PR_INTERNET_CPID, UTF8_CODE_PAGE)
            except Exception:
                # 属性设不上不影响发信，只是编码由 Outlook 自己决定
                logger.debug('设置 PR_INTERNET_CPID 失败，沿用 Outlook 默认编码', exc_info=True)

        # 正文没有 charset 声明时补一个，避免有的客户端把中文解成乱码
        if html_body and 'charset' not in html_body[:3000].lower():
            html_body = (
                '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
                + html_body
            )
        if html_body:
            # olFormatHTML = 2：显式声明正文格式，避免 Outlook 先按纯文本建正文再被覆盖
            try:
                mail.BodyFormat = OL_FORMAT_HTML
            except Exception:
                logger.debug('设置 BodyFormat 失败，按默认格式写入正文', exc_info=True)
            mail.HTMLBody = html_body
        else:  # 没有 HTML 时退回纯文本，避免正文空白
            mail.Body = text_body

        # 内嵌图：按值附加后再设置 Content-ID，Outlook 才会渲染 <img src="cid:xxx">
        for index, (cid, subtype, payload, filename) in enumerate(inline_images):
            path = os.path.join(
                tmpdir, _safe_name(filename, 'inline_%02d.%s' % (index, subtype))
            )
            with open(path, 'wb') as fp:
                fp.write(payload)
            try:
                att = mail.Attachments.Add(path, OL_BY_VALUE, OL_NO_LINK)
                att.PropertyAccessor.SetProperty(PR_ATTACH_CONTENT_ID, cid)
                # 不写 MIME tag，Exchange 会把图片标成 octet-stream，收件人 Outlook 不渲染
                mime = 'image/%s' % ('jpeg' if subtype in ('jpg', 'jpeg') else subtype)
                try:
                    att.PropertyAccessor.SetProperty(PR_ATTACH_MIME_TAG, mime)
                except Exception:
                    logger.debug('设置内嵌图 MIME 类型失败：%s', filename, exc_info=True)
            except Exception as exc:
                raise OutlookMailError('添加内嵌图片失败：%s' % exc)

        # 普通附件
        for name, _ctype, payload in attachments:
            path = os.path.join(tmpdir, _safe_name(name, 'attachment.bin'))
            with open(path, 'wb') as fp:
                fp.write(payload)
            try:
                att = mail.Attachments.Add(path, OL_BY_VALUE, OL_NO_LINK)
                mime = _guess_mime(name) or str(_ctype or '')
                if mime:
                    try:
                        att.PropertyAccessor.SetProperty(PR_ATTACH_MIME_TAG, mime)
                    except Exception:
                        logger.debug('设置附件 MIME 类型失败：%s', name, exc_info=True)
            except Exception as exc:
                raise OutlookMailError('添加附件「%s」失败：%s' % (name, exc))

        try:
            mail.Send()
        except Exception as exc:
            raise OutlookMailError('Outlook 拒绝发送：%s' % exc)
    finally:
        # Outlook 收到的是「按值复制」的附件，发送后即可清理临时文件
        for _ in range(4):
            if not os.path.isdir(tmpdir):
                break
            try:
                shutil.rmtree(tmpdir)
                break
            except OSError:
                time.sleep(0.4)
        # 先释放 COM 引用，再反初始化本线程的 COM（引用计数必须归零，否则 Outlook 可能不退出）
        try:
            del mail
        except NameError:
            pass
        try:
            del outlook
        except NameError:
            pass
        if co_initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                logger.debug('Outlook 线程 COM 反初始化失败（忽略）', exc_info=True)

    return 'outlook'

# ==================== 收件箱读取（v13.7.0：邮件即指令） ====================
OL_FOLDER_INBOX = 6


def fetch_recent_inbox(limit=30):
    """读取本机 Outlook 收件箱最近的未读邮件（按接收时间倒序）。

    返回 ``[{entry_id, subject, body, sender, sender_name, received_time}]``；
    Outlook 不可用 / 未登录时返回 []，绝不抛异常拖垮调用方。
    """
    if not available():
        return []
    # 邮件即指令轮询不主动拉起 Outlook：Outlook 没开说明本机没在收信，等它开着再扫
    try:
        if not _outlook_running():
            return []
    except Exception:
        logger.debug('检查 Outlook 进程失败，继续尝试连接', exc_info=True)
    try:
        import pythoncom
        co_initialized = False
        try:
            pythoncom.CoInitialize()
            co_initialized = True
        except Exception:
            co_initialized = False
        outlook = None
        try:
            outlook = _connect_outlook(wait=30)
            ns = outlook.GetNamespace('MAPI')
            folder = ns.GetDefaultFolder(OL_FOLDER_INBOX)
            items = folder.Items
            try:
                items.Sort('[ReceivedTime]', True)
            except Exception:
                logger.debug('收件箱排序失败，按默认顺序读取', exc_info=True)
            out = []
            total = int(items.Count or 0)
            scan = min(total, max(int(limit) * 4, 60))
            for idx in range(1, scan + 1):
                try:
                    item = items.Item(idx)
                    if not bool(getattr(item, 'UnRead', False)):
                        continue
                    received = getattr(item, 'ReceivedTime', None)
                    try:
                        received_txt = received.strftime('%Y-%m-%d %H:%M:%S') if received else ''
                    except Exception:
                        received_txt = str(received or '')
                    sender = ''
                    try:
                        sender = str(getattr(item, 'SenderEmailAddress', '') or '')
                    except Exception:
                        sender = ''
                    if not sender or '@' not in sender:
                        try:
                            sender = str(getattr(item, 'SenderName', '') or '')
                        except Exception:
                            logger.debug('读取 SenderName 失败 idx=%s', idx, exc_info=True)
                    out.append({
                        'entry_id': str(getattr(item, 'EntryID', '') or ''),
                        'subject': str(getattr(item, 'Subject', '') or ''),
                        'body': str(getattr(item, 'Body', '') or ''),
                        'sender': sender,
                        'sender_name': str(getattr(item, 'SenderName', '') or ''),
                        'received_time': received_txt,
                    })
                    if len(out) >= int(limit):
                        break
                except Exception:
                    logger.debug('读取单封邮件失败 idx=%s', idx, exc_info=True)
            return out
        finally:
            try:
                del outlook
            except NameError:
                pass
            if co_initialized:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    logger.debug('收件箱线程 COM 反初始化失败（忽略）', exc_info=True)
    except Exception:
        logger.debug('读取 Outlook 收件箱失败', exc_info=True)
        return []


# ==================== 已发送 / 会话索引（v13.10.0：等待回复雷达） ====================
OL_FOLDER_SENT = 5


def _fmt_dt(value):
    try:
        return value.strftime('%Y-%m-%d %H:%M:%S') if value else ''
    except Exception:
        return str(value or '')


def _open_outlook_folder(folder_id):
    """（内部）初始化 COM 并返回 (outlook, folder)；调用方负责调用 _close_outlook。"""
    import pythoncom
    co_initialized = False
    try:
        pythoncom.CoInitialize()
        co_initialized = True
    except Exception:
        co_initialized = False
    outlook = None
    try:
        outlook = _connect_outlook(wait=30)
        ns = outlook.GetNamespace('MAPI')
        folder = ns.GetDefaultFolder(folder_id)
        return outlook, folder, co_initialized, pythoncom
    except Exception:
        if outlook is not None:
            try:
                del outlook
            except Exception:
                logger.debug('释放 Outlook COM 对象失败（忽略）', exc_info=True)
        if co_initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                logger.debug('Outlook 线程 COM 反初始化失败（忽略）', exc_info=True)
        raise


def _close_outlook(outlook, co_initialized, pythoncom):
    try:
        del outlook
    except Exception:
        logger.debug('释放 Outlook COM 对象失败（忽略）', exc_info=True)
    if co_initialized:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            logger.debug('Outlook 线程 COM 反初始化失败（忽略）', exc_info=True)


def fetch_inbox_messages(days=30, limit=200, body_limit=2600):
    """读取本机 Outlook 收件箱近 days 天邮件（含已读，按接收时间倒序，供邮箱项目情报使用，v13.12.0）。

    与 ``fetch_recent_inbox``（只读未读、给「邮件即指令」用）不同，这里包含已读邮件并截断正文。
    返回 ``[{entry_id, subject, body, sender, sender_name, received_time, to,
    conversation_id, unread}]``；Outlook 不可用 / 未运行 / 失败时返回 []。
    """
    if not available():
        return []
    try:
        if not _outlook_running():
            return []
    except Exception:
        logger.debug('检查 Outlook 进程失败，继续尝试读取收件箱', exc_info=True)
    try:
        import datetime
        outlook, folder, co_init, pythoncom = _open_outlook_folder(OL_FOLDER_INBOX)
    except Exception:
        logger.debug('打开 Outlook 收件箱失败', exc_info=True)
        return []
    try:
        items = folder.Items
        try:
            items.Sort('[ReceivedTime]', True)
        except Exception:
            logger.debug('收件箱排序失败，按默认顺序读取', exc_info=True)
        cutoff = datetime.datetime.now() - datetime.timedelta(days=max(1, int(days or 30)))
        out = []
        total = int(items.Count or 0)
        scan = min(total, max(int(limit) * 4, 300))
        keep = max(200, min(int(body_limit or 2600), 6000))
        for idx in range(1, scan + 1):
            if len(out) >= int(limit):
                break
            try:
                item = items.Item(idx)
                received = getattr(item, 'ReceivedTime', None)
                try:
                    recv_dt = datetime.datetime(received.year, received.month, received.day,
                                                received.hour, received.minute, received.second) if received else None
                except Exception:
                    recv_dt = None
                if recv_dt is not None and recv_dt < cutoff:
                    break  # 已按时间倒序，后面的更旧
                sender = ''
                try:
                    sender = str(getattr(item, 'SenderEmailAddress', '') or '')
                except Exception:
                    sender = ''
                if sender.upper().startswith('SMTP:'):
                    sender = sender[5:]
                if not sender or '@' not in sender:
                    try:
                        sender = str(getattr(item, 'SenderName', '') or '')
                    except Exception:
                        logger.debug('读取 SenderName 失败 idx=%s', idx, exc_info=True)
                conv = ''
                try:
                    conv = str(getattr(item, 'ConversationID', '') or '')
                except Exception:
                    conv = ''
                body = ''
                try:
                    body = str(getattr(item, 'Body', '') or '')
                except Exception:
                    body = ''
                to_txt = ''
                try:
                    to_txt = str(getattr(item, 'To', '') or '')
                except Exception:
                    to_txt = ''
                out.append({
                    'entry_id': str(getattr(item, 'EntryID', '') or ''),
                    'subject': str(getattr(item, 'Subject', '') or ''),
                    'body': body[:keep],
                    'sender': sender,
                    'sender_name': str(getattr(item, 'SenderName', '') or ''),
                    'received_time': _fmt_dt(received),
                    'to': to_txt,
                    'conversation_id': conv,
                    'unread': bool(getattr(item, 'UnRead', False)),
                })
            except Exception:
                logger.debug('读取收件箱单封邮件失败 idx=%s', idx, exc_info=True)
        return out
    except Exception:
        logger.debug('读取 Outlook 收件箱邮件失败', exc_info=True)
        return []
    finally:
        _close_outlook(outlook, co_init, pythoncom)


def fetch_sent_items(days=14, limit=80):
    """读取本机 Outlook「已发送邮件」近 days 天（按发送时间倒序）。

    返回 ``[{entry_id, subject, body, sent_time, conversation_id, recipients:[{name,email}], to}]``；
    Outlook 不可用 / 未运行 / 读取失败时返回 []，不抛异常。
    """
    if not available():
        return []
    try:
        if not _outlook_running():
            return []
    except Exception:
        logger.debug('检查 Outlook 进程失败，继续尝试读取已发送', exc_info=True)
    try:
        import datetime
        outlook, folder, co_init, pythoncom = _open_outlook_folder(OL_FOLDER_SENT)
    except Exception:
        logger.debug('打开 Outlook 已发送文件夹失败', exc_info=True)
        return []
    try:
        items = folder.Items
        try:
            items.Sort('[SentOn]', True)
        except Exception:
            logger.debug('已发送邮件排序失败，按默认顺序读取', exc_info=True)
        cutoff = datetime.datetime.now() - datetime.timedelta(days=max(1, int(days or 14)))
        out = []
        total = int(items.Count or 0)
        scan = min(total, max(int(limit) * 5, 200))
        for idx in range(1, scan + 1):
            if len(out) >= int(limit):
                break
            try:
                item = items.Item(idx)
                sent = getattr(item, 'SentOn', None)
                try:
                    sent_dt = datetime.datetime(sent.year, sent.month, sent.day,
                                                sent.hour, sent.minute, sent.second) if sent else None
                except Exception:
                    sent_dt = None
                if sent_dt is not None and sent_dt < cutoff:
                    break  # 已按时间倒序，后面的更旧
                recips = []
                try:
                    rs = item.Recipients
                    for j in range(1, int(rs.Count or 0) + 1):
                        r = rs.Item(j)
                        addr = str(getattr(r, 'Address', '') or '').strip()
                        name = str(getattr(r, 'Name', '') or '').strip()
                        if addr.upper().startswith('SMTP:'):
                            addr = addr[5:]
                        recips.append({'name': name, 'email': addr if '@' in addr else ''})
                except Exception:
                    logger.debug('读取已发送收件人失败 idx=%s', idx, exc_info=True)
                to_txt = ''
                try:
                    to_txt = str(getattr(item, 'To', '') or '')
                except Exception:
                    to_txt = ''
                conv = ''
                try:
                    conv = str(getattr(item, 'ConversationID', '') or '')
                except Exception:
                    conv = ''
                out.append({
                    'entry_id': str(getattr(item, 'EntryID', '') or ''),
                    'subject': str(getattr(item, 'Subject', '') or ''),
                    'body': str(getattr(item, 'Body', '') or ''),
                    'sent_time': _fmt_dt(sent),
                    'conversation_id': conv,
                    'recipients': recips,
                    'to': to_txt or ', '.join((x.get('name') or x.get('email') or '') for x in recips),
                })
            except Exception:
                logger.debug('读取单封已发送邮件失败 idx=%s', idx, exc_info=True)
        return out
    except Exception:
        logger.debug('读取 Outlook 已发送邮件失败', exc_info=True)
        return []
    finally:
        _close_outlook(outlook, co_init, pythoncom)


def fetch_mail_index(limit=300):
    """读取收件箱最近 limit 封（含已读）的轻量索引，用于判断「已发送是否收到回复」。

    返回 ``[{entry_id, subject, sender, sender_name, received_time, conversation_id, unread}]``；
    Outlook 不可用 / 未运行 / 读取失败时返回 []。
    """
    if not available():
        return []
    try:
        if not _outlook_running():
            return []
    except Exception:
        logger.debug('检查 Outlook 进程失败，继续尝试读取收件箱索引', exc_info=True)
    try:
        outlook, folder, co_init, pythoncom = _open_outlook_folder(OL_FOLDER_INBOX)
    except Exception:
        logger.debug('打开 Outlook 收件箱失败', exc_info=True)
        return []
    try:
        items = folder.Items
        try:
            items.Sort('[ReceivedTime]', True)
        except Exception:
            logger.debug('收件箱排序失败，按默认顺序读取', exc_info=True)
        out = []
        total = int(items.Count or 0)
        scan = min(total, max(int(limit), 0))
        for idx in range(1, scan + 1):
            try:
                item = items.Item(idx)
                sender = ''
                try:
                    sender = str(getattr(item, 'SenderEmailAddress', '') or '')
                except Exception:
                    sender = ''
                if sender.upper().startswith('SMTP:'):
                    sender = sender[5:]
                conv = ''
                try:
                    conv = str(getattr(item, 'ConversationID', '') or '')
                except Exception:
                    conv = ''
                out.append({
                    'entry_id': str(getattr(item, 'EntryID', '') or ''),
                    'subject': str(getattr(item, 'Subject', '') or ''),
                    'sender': sender if '@' in sender else sender,
                    'sender_name': str(getattr(item, 'SenderName', '') or ''),
                    'received_time': _fmt_dt(getattr(item, 'ReceivedTime', None)),
                    'conversation_id': conv,
                    'unread': bool(getattr(item, 'UnRead', False)),
                })
            except Exception:
                logger.debug('读取收件箱索引第 %s 封失败', idx, exc_info=True)
        return out
    except Exception:
        logger.debug('读取 Outlook 收件箱索引失败', exc_info=True)
        return []
    finally:
        _close_outlook(outlook, co_init, pythoncom)


def mark_mail_read(entry_id):
    """把指定 EntryID 的邮件标记为已读；失败返回 False。"""
    eid = str(entry_id or '').strip()
    if not eid or not available():
        return False
    try:
        import pythoncom
        co_initialized = False
        try:
            pythoncom.CoInitialize()
            co_initialized = True
        except Exception:
            co_initialized = False
        outlook = None
        try:
            outlook = _connect_outlook(wait=30)
            ns = outlook.GetNamespace('MAPI')
            item = ns.GetItemFromID(eid)
            item.UnRead = False
            try:
                item.Save()
            except Exception:
                logger.debug('保存邮件已读状态失败', exc_info=True)
            return True
        finally:
            try:
                del outlook
            except NameError:
                pass
            if co_initialized:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    logger.debug('标记已读线程 COM 反初始化失败（忽略）', exc_info=True)
    except Exception:
        logger.debug('标记邮件已读失败', exc_info=True)
        return False

NB.openVersionHistory=function(){var e=NB.currentNote||NB.state&&NB.state.currentNote;if(e){var t=e.id||e.note_uid||e.uid;t?VersionHistory.open("note",String(t),function(e){var t=document.getElementById("nbContentInput")||document.querySelector(".nb-content-input")||document.querySelector("[contenteditable]");t&&("TEXTAREA"===t.tagName||"INPUT"===t.tagName?t.value=e:t.innerHTML=e,"function"==typeof NB.onContentInput&&NB.onContentInput(e)),alert("已回滚到该版本，请点击保存同步")}):alert("无法获取笔记ID")}else alert("请先选择一篇笔记")},function(){var e=NB.toggleComplete;NB.toggleComplete=function(){e(),n()};var t=NB.openNote;function n(){var e=NB.state&&NB.state.currentNoteId?NB.state.notes.find(function(e){return e.id===NB.state.currentNoteId}):null,t=document.getElementById("nbCompleteBtn");t&&e&&(e.completed?(t.classList.add("completed"),t.title="标记为未完成"):(t.classList.remove("completed"),t.title="标记完成"));var n=document.querySelector(".nb-content-preview")||document.querySelector(".nb-preview-content");n&&e&&(e.completed?n.classList.add("completed"):n.classList.remove("completed"))}NB.openNote=function(e){t(e),setTimeout(n,50)},"loading"===document.readyState?document.addEventListener("DOMContentLoaded",function(){setTimeout(n,100)}):setTimeout(n,100)}(),NB.takePhoto=function(){var e=document.getElementById("nbCameraInput");e&&e.click()},document.addEventListener("DOMContentLoaded",function(){var e=document.getElementById("nbCameraInput");e&&e.addEventListener("change",function(t){var n=t.target.files[0];if(n){var o=new FileReader;o.onload=function(e){var t=new Image;t.onload=function(){var e=document.createElement("canvas"),n=Math.min(1,1920/t.width);e.width=t.width*n,e.height=t.height*n,e.getContext("2d").drawImage(t,0,0,e.width,e.height);var o=e.toDataURL("image/jpeg",.8);NB.insertImageFromDataUrl(o)},t.src=e.target.result},o.readAsDataURL(n)}e.value=""})}),NB.insertImageFromDataUrl=function(e){var t=document.querySelector(".nb-content-textarea");if(t){var n=t.selectionStart,o=t.value,a="\n![图片]("+e+")\n";t.value=o.substring(0,n)+a+o.substring(n),t.selectionStart=t.selectionEnd=n+a.length,NB.onContentInput(),window.showToast&&showToast("图片已插入")}};

;(function(){
  function getCurrentContent(){
    var ta=document.getElementById('nbContentTextarea');
    if(ta&&ta.value) return ta.value;
    var n=NB.currentNote||(NB.state&&NB.state.currentNote)||null;
    if(!n&&NB.state&&NB.state.notes&&NB.state.currentNoteId){n=NB.state.notes.find(function(x){return x.id===NB.state.currentNoteId;});}
    return (n&&(n.content||n.body))||'';
  }
  function toast(msg){ if(window.showToast) showToast(msg); else alert(msg); }
  function extractTables(md){
    var lines=md.split(/\r?\n/),blocks=[],cur=[];
    function flush(){ if(cur.length>=2) blocks.push(cur.join('\n')); cur=[]; }
    for(var i=0;i<lines.length;i++){
      var l=lines[i].trim();
      if(l.charAt(0)==='|'&&l.charAt(l.length-1)==='|'&&l.length>1) cur.push(lines[i]);
      else flush();
    }
    flush();
    return blocks;
  }
  function splitRow(line){ return line.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(function(x){return x.trim();}); }
  function isSep(cells){ return cells.length>0&&cells.every(function(c){return /^:?-{2,}:?$/.test(c.replace(/\s/g,''));}); }
  function esc(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
  function inline(s){ s=esc(s); s=s.replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>'); s=s.replace(/`([^`]+)`/g,'<code>$1</code>'); s=s.replace(/\*([^*]+)\*/g,'<em>$1</em>'); return s; }
  function tablesToHtml(blocks){
    var tb='border-collapse:collapse;margin:8px 0;font-family:Arial,"Microsoft YaHei",sans-serif;font-size:13px;color:#1d1d1f;';
    var cs='border:1px solid #d2d2d7;padding:6px 10px;text-align:left;vertical-align:top;';
    var hs=cs+'background:#f2f3f5;font-weight:600;';
    var html='';
    blocks.forEach(function(b){
      var rows=b.split(/\r?\n/).map(splitRow),head=false;
      html+='<table style="'+tb+'">';
      rows.forEach(function(cells){
        if(isSep(cells)) return;
        if(!head){ html+='<thead><tr>'+cells.map(function(c){return '<th style="'+hs+'">'+inline(c)+'</th>';}).join('')+'</tr></thead><tbody>'; head=true; }
        else html+='<tr>'+cells.map(function(c){return '<td style="'+cs+'">'+inline(c)+'</td>';}).join('')+'</tr>';
      });
      html+='</tbody></table><br>';
    });
    return html;
  }
  async function writeRich(html,text){
    try{
      if(navigator.clipboard&&window.ClipboardItem){
        await navigator.clipboard.write([new ClipboardItem({
          'text/html':new Blob([html],{type:'text/html'}),
          'text/plain':new Blob([text],{type:'text/plain'})
        })]);
        return 'rich';
      }
    }catch(e){ console.warn('富文本复制失败',e); }
    try{ await navigator.clipboard.writeText(text); return 'text'; }catch(e){}
    try{
      var ta=document.createElement('textarea');ta.value=text;ta.style.position='fixed';ta.style.opacity='0';
      document.body.appendChild(ta);ta.select();var ok=document.execCommand('copy');document.body.removeChild(ta);
      return ok?'text':'fail';
    }catch(e){ return 'fail'; }
  }
  NB.copyTables=async function(){
    var md=getCurrentContent(),blocks=extractTables(md);
    if(!blocks.length){ toast('当前笔记没有表格'); return; }
    var html=tablesToHtml(blocks),text=blocks.join('\n\n');
    var r=await writeRich(html,text);
    if(r==='fail') alert('复制失败，请手动选择文本复制');
    else toast('已复制 '+blocks.length+' 个表格，可直接粘贴到邮件 / Word / 飞书');
  };
  NB.copyChart=async function(){
    try{
      var resp=await fetch('/api/cr/status-note-chart');
      if(!resp.ok){ alert('该笔记暂无关联的 CR 趋势图。\n请在 CR 分析页生成趋势图后，再点「同步状态笔记」。'); return; }
      var blob=await resp.blob();
      if(!blob||blob.size<100){ alert('趋势图为空，请先在 CR 分析页生成趋势图'); return; }
      await navigator.clipboard.write([new ClipboardItem({'image/png':blob})]);
      toast('CR 趋势图已复制，可直接粘贴到邮件 / 文档');
    }catch(e){
      alert('复制图片失败：'+e.message+'\n（需在 localhost/HTTPS 下使用，且浏览器支持剪贴板图片）');
    }
  };

  /* ---------- 导出为独立 HTML 文件 ---------- */
  function escText(s){
    return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  }
  function sanitizeHtml(html){
    return String(html||'')
      .replace(/<script[\s\S]*?<\/script>/gi,'')
      .replace(/<iframe[\s\S]*?<\/iframe>/gi,'')
      .replace(/<(object|embed|link|meta|base)[^>]*>/gi,'')
      .replace(/\son\w+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi,'')
      .replace(/(href|src)\s*=\s*(["'])\s*javascript:[^"']*\2/gi,'$1="#"');
  }
  function safeFileName(name){
    var s=String(name||'笔记').replace(/[\\/:*?"<>|\r\n\t]/g,'_').replace(/^\.+/,'').trim();
    if(!s) s='笔记';
    return s.slice(0,80);
  }
  function docStyle(){
    return [
      ':root{color-scheme:light dark;}',
      '*{box-sizing:border-box;}',
      'body{margin:0;background:#f5f5f7;color:#1d1d1f;',
      'font:16px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;',
      '-webkit-font-smoothing:antialiased;}',
      '.page{max-width:780px;margin:0 auto;min-height:100vh;background:#fff;padding:64px 56px 40px;}',
      '.doc-title{margin:0 0 10px;font-size:32px;font-weight:600;letter-spacing:-.4px;line-height:1.3;}',
      '.doc-meta{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12px;color:#86868b;',
      'border-bottom:1px solid #e5e5ea;padding-bottom:18px;margin-bottom:32px;}',
      '.doc-meta span{white-space:nowrap;}',
      '.doc-body{font-size:16px;}',
      '.doc-body h1,.doc-body h2,.doc-body h3,.doc-body h4,.doc-body h5,.doc-body h6',
      '{margin:1.9em 0 .6em;font-weight:600;letter-spacing:-.2px;line-height:1.35;}',
      '.doc-body h1{font-size:26px;}.doc-body h2{font-size:21px;}.doc-body h3{font-size:17px;}',
      '.doc-body h4{font-size:15px;}.doc-body h5,.doc-body h6{font-size:14px;color:#515154;}',
      '.doc-body > *:first-child{margin-top:0;}',
      '.doc-body p{margin:0 0 1em;}',
      '.doc-body ul,.doc-body ol{margin:0 0 1em;padding-left:1.35em;}',
      '.doc-body li{margin:.28em 0;}',
      '.doc-body li > input[type=checkbox]{margin:0 7px 0 0;vertical-align:-2px;',
      '-webkit-appearance:none;appearance:none;width:14px;height:14px;',
      'border:1px solid #c7c7cc;border-radius:3px;background:#fff;position:relative;}',
      '.doc-body li > input[type=checkbox]:checked{background:#1d1d1f;border-color:#1d1d1f;}',
      '.doc-body li > input[type=checkbox]:checked::after{content:"";position:absolute;',
      'left:4px;top:1px;width:4px;height:8px;border:solid #fff;border-width:0 1.5px 1.5px 0;',
      'transform:rotate(45deg);}',
      '.doc-body a{color:inherit;text-decoration:underline;text-decoration-thickness:1px;',
      'text-underline-offset:2px;text-decoration-color:#a1a1a6;}',
      '.doc-body hr{border:0;border-top:1px solid #e5e5ea;margin:2em 0;}',
      '.doc-body blockquote{margin:1.2em 0;padding:2px 0 2px 16px;border-left:2px solid #d2d2d7;color:#515154;}',
      '.doc-body code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.88em;',
      'background:#f5f5f7;padding:.16em .38em;border-radius:4px;}',
      '.doc-body pre{background:#f5f5f7;border-radius:8px;padding:16px 18px;overflow:auto;',
      'font-size:13px;line-height:1.62;}',
      '.doc-body pre code{background:none;padding:0;font-size:inherit;}',
      '.doc-body table{width:100%;border-collapse:collapse;margin:1.3em 0;font-size:14px;}',
      '.doc-body th,.doc-body td{text-align:left;padding:9px 12px;border-bottom:1px solid #e5e5ea;vertical-align:top;}',
      '.doc-body th{font-weight:600;color:#515154;font-size:12px;letter-spacing:.02em;}',
      '.doc-body tr:last-child td{border-bottom:0;}',
      '.doc-body img{max-width:100%;height:auto;border-radius:6px;}',
      '.doc-foot{margin:56px auto 0;padding:16px 56px 40px;max-width:780px;',
      'font-size:11px;color:#86868b;text-align:center;letter-spacing:.02em;}',
      '@media (prefers-color-scheme:dark){',
      'body{background:#0b0d14;color:#eef0f5;}',
      '.page{background:#11141c;}',
      '.doc-meta{border-color:rgba(238,240,245,.1);color:#7a8296;}',
      '.doc-body h5,.doc-body h6{color:#a3a9b8;}',
      '.doc-body hr{border-color:rgba(238,240,245,.1);}',
      '.doc-body blockquote{border-left-color:rgba(238,240,245,.2);color:#a3a9b8;}',
      '.doc-body li > input[type=checkbox]{background:#11141c;border-color:rgba(238,240,245,.24);}',
      '.doc-body li > input[type=checkbox]:checked{background:#eef0f5;border-color:#eef0f5;}',
      '.doc-body li > input[type=checkbox]:checked::after{border-color:#0b0d14;}',
      '.doc-body code,.doc-body pre{background:#1a1e28;}',
      '.doc-body th,.doc-body td{border-color:rgba(238,240,245,.1);}',
      '.doc-body th{color:#a3a9b8;}',
      '.doc-body a{text-decoration-color:#6b7280;}',
      '}',
      '@media (max-width:640px){.page{padding:40px 20px 28px;}.doc-title{font-size:26px;}.doc-foot{padding:16px 20px 32px;}}',
      '@media print{body{background:#fff;color:#000;}.page{max-width:none;padding:0;min-height:auto;}',
      '.doc-foot{max-width:none;padding:16px 0 0;}pre,table,blockquote{page-break-inside:avoid;}}'
    ].join('');
  }
  function buildDocument(opts){
    var metaBits=[];
    if(opts.category) metaBits.push('<span>分类 · '+escText(opts.category)+'</span>');
    if(opts.tags&&opts.tags.length) metaBits.push('<span>标签 · '+escText(opts.tags.join(' / '))+'</span>');
    metaBits.push('<span>'+escText(opts.words)+' 字</span>');
    metaBits.push('<span>导出 '+escText(opts.exportedAt)+'</span>');
    return '<!DOCTYPE html>\n'
      +'<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
      +'<meta name="viewport" content="width=device-width,initial-scale=1">\n'
      +'<title>'+escText(opts.title)+'</title>\n'
      +'<style>'+docStyle()+'</style>\n</head>\n<body>\n'
      +'<main class="page">\n'
      +'<h1 class="doc-title">'+escText(opts.title)+'</h1>\n'
      +'<div class="doc-meta">'+metaBits.join('')+'</div>\n'
      +'<article class="doc-body">\n'+opts.bodyHtml+'\n</article>\n'
      +'</main>\n'
      +'<footer class="doc-foot">牛马笔记 · '+escText(opts.exportedAt)+'</footer>\n'
      +'</body>\n</html>\n';
  }
  NB.exportHTML=function(){
    var md=getCurrentContent();
    if(!md||!md.trim()){ toast('这篇笔记还是空的，没有可导出的内容'); return; }
    var titleEl=document.getElementById('nbTitleInput');
    var title=(titleEl&&titleEl.value.trim())||'无标题';
    var catEl=document.getElementById('nbCategoryInput');
    var tagEl=document.getElementById('nbTagsInput');
    var category=catEl?catEl.value.trim():'';
    var tags=tagEl?tagEl.value.split(/[,，]/).map(function(x){return x.trim();}).filter(Boolean):[];
    var bodyHtml;
    if(window.marked&&typeof marked.parse==='function'){
      try{ bodyHtml=sanitizeHtml(marked.parse(md)); }
      catch(e){ bodyHtml='<pre><code>'+escText(md)+'</code></pre>'; }
    }else{
      bodyHtml='<pre><code>'+escText(md)+'</code></pre>';
    }
    var now=new Date();
    function pad(n){ return n<10?'0'+n:''+n; }
    var exportedAt=now.getFullYear()+'-'+pad(now.getMonth()+1)+'-'+pad(now.getDate())+' '+pad(now.getHours())+':'+pad(now.getMinutes());
    var html=buildDocument({
      title:title,
      category:category,
      tags:tags,
      words:md.replace(/\s/g,'').length,
      exportedAt:exportedAt,
      bodyHtml:bodyHtml
    });
    try{
      var blob=new Blob([html],{type:'text/html;charset=utf-8'});
      var url=URL.createObjectURL(blob);
      var a=document.createElement('a');
      a.href=url;
      a.download=safeFileName(title)+'.html';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function(){ URL.revokeObjectURL(url); },1000);
      toast('已下载 '+safeFileName(title)+'.html');
    }catch(e){
      alert('导出 HTML 失败：'+e.message);
    }
  };
})();

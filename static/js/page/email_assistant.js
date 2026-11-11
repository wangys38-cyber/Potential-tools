const TEMPLATES=[{id:"ai-reply",icon:"ai",name:"AI 智能回复",fields:["emailContent","tone"],desc:"AI generate email reply"},{id:"bug",icon:"bug",name:"Bug 报告",fields:["recipient","subject","bugTitle","severity","steps","expected","actual","version"],desc:"Report a bug with steps to reproduce"},{id:"status",icon:"chart",name:"进度同步",fields:["recipient","subject","project","progress","blockers","nextSteps"],desc:"Weekly/daily status update"},{id:"request",icon:"request",name:"资源请求",fields:["recipient","subject","requestItem","reason","deadline","impact"],desc:"Request resources or support"},{id:"escalation",icon:"alert",name:"问题升级",fields:["recipient","subject","issue","impact","previousAttempts","needAction"],desc:"Escalate a critical issue"},{id:"followup",icon:"pin",name:"跟进提醒",fields:["recipient","subject","topic","previousDate","actionNeeded","deadline"],desc:"Follow up on pending items"},{id:"apology",icon:"apology",name:"问题致歉",fields:["recipient","subject","issue","apology","solution","preventMeasure"],desc:"Apologize for an issue"},{id:"release",icon:"release",name:"版本发布",fields:["recipient","subject","version","highlights","changes","knownIssues","download"],desc:"Announce a new release"},{id:"meeting",icon:"calendar",name:"会议邀请",fields:["recipient","subject","meetingTitle","time","location","agenda","prep"],desc:"Schedule a meeting"}],ICONS={ai:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a4 4 0 0 1 4 4v1a4 4 0 0 1 4 4v1a4 4 0 0 1-4 4h-1v2a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2v-2H8a4 4 0 0 1-4-4v-1a4 4 0 0 1 4-4V6a4 4 0 0 1 4-4z"/></svg>',bug:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="8" y="6" width="8" height="14" rx="4"/><path d="M12 6V4M9 3l3 3 3-3M5 12H3M21 12h-2M5 18H3M21 18h-2"/></svg>',chart:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>',request:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',alert:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',pin:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>',apology:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>',release:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="M12 15l-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0"/><path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/></svg>',calendar:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>'},FIELD_LABELS={recipient:"收件人 (Recipient)",subject:"主题 (Subject)",bugTitle:"Bug 标题",severity:"严重程度 (Critical/Major/Minor)",steps:"复现步骤 (Steps to reproduce)",expected:"预期结果 (Expected)",actual:"实际结果 (Actual)",version:"固件版本 (Version)",project:"项目名称 (Project)",progress:"当前进度 (Progress %)",blockers:"阻塞项 (Blockers)",nextSteps:"下一步计划 (Next steps)",requestItem:"请求内容 (Request)",reason:"请求原因 (Reason)",deadline:"截止日期 (Deadline)",impact:"影响范围 (Impact)",issue:"问题描述 (Issue)",previousAttempts:"已尝试方案 (Previous attempts)",needAction:"需要的支持 (Action needed)",topic:"跟进主题 (Topic)",previousDate:"上次沟通日期",actionNeeded:"需要的行动",apology:"致歉内容 (Apology)",solution:"解决方案 (Solution)",preventMeasure:"预防措施 (Prevention)",highlights:"重点更新 (Highlights)",changes:"变更内容 (Changes)",knownIssues:"已知问题 (Known issues)",download:"下载链接 (Download link)",meetingTitle:"会议主题 (Title)",time:"会议时间 (Time)",location:"会议地点 (Location/Link)",agenda:"议程 (Agenda)",prep:"会前准备 (Preparation)",emailContent:"收到的邮件内容（英文）",tone:"回复语气"};let currentTemplate=TEMPLATES[0],currentLang="en",generatedEN="",generatedZH="",isHtmlEmail=false,emailSubject="",emailBodyText="";function renderTemplateList(){document.getElementById("templateList").innerHTML=TEMPLATES.map(e=>`<div class="template-item ${e.id===currentTemplate.id?"active":""}" onclick="selectTemplate('${e.id}')">\n                    <span class="template-icon">${ICONS[e.icon]||""}</span>${e.name}\n                </div>`).join("")}function selectTemplate(e){currentTemplate=TEMPLATES.find(t=>t.id===e),renderTemplateList(),renderFormFields(),document.getElementById("previewCard").style.display="none"}function renderFormFields(){document.getElementById("formTitle").textContent=currentTemplate.name+" - 填写信息","ai-reply"!==currentTemplate.id?document.getElementById("formFields").innerHTML=currentTemplate.fields.map((e,t)=>{const n=["steps","expected","actual","progress","blockers","nextSteps","reason","impact","issue","previousAttempts","needAction","apology","solution","preventMeasure","highlights","changes","knownIssues","agenda","prep"].includes(e),o=FIELD_LABELS[e]||e;return 0===t||1===t?`<div class="form-group"><label>${o}</label><input type="text" id="field_${e}" placeholder="${o}"></div>`:`<div class="form-group"><label>${o}</label>${n?`<textarea id="field_${e}" placeholder="${o}"></textarea>`:`<input type="text" id="field_${e}" placeholder="${o}">`}</div>`}).join(""):document.getElementById("formFields").innerHTML='\n                    <div class="form-group">\n                        <label>收到的邮件内容（英文）</label>\n                        <textarea id="field_emailContent" placeholder="Paste the email you received here..." style="min-height:160px;"></textarea>\n                    </div>\n                    <div class="form-group">\n                        <label>回复语气</label>\n                        <div class="tone-group" id="toneGroup">\n                            <button type="button" class="btn tone-btn active" data-tone="formal" onclick="selectTone(\'formal\')">正式</button>\n                            <button type="button" class="btn tone-btn" data-tone="concise" onclick="selectTone(\'concise\')">简洁</button>\n                            <button type="button" class="btn tone-btn" data-tone="friendly" onclick="selectTone(\'friendly\')">友好</button>\n                        </div>\n                    </div>\n                    <input type="hidden" id="field_tone" value="formal">\n                '}function selectTone(e){document.getElementById("field_tone").value=e,document.querySelectorAll(".tone-btn").forEach(t=>{t.classList.toggle("active",t.dataset.tone===e)})}function getVal(e){return document.getElementById("field_"+e)?.value||""}function generateEmail(){if("ai-reply"===currentTemplate.id){const e=getVal("emailContent").trim(),t=getVal("tone")||"formal";if(!e)return void showToast("请先粘贴收到的邮件内容");const n=document.querySelector(".btn-primary"),o=n.innerHTML;return n.innerHTML="AI 生成中...",n.disabled=!0,void fetch("/api/email-reply",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({email_content:e,tone:t})}).then(e=>e.json()).then(e=>{e.error?showToast("错误: "+e.error):(generatedEN=e.reply||"",generatedZH=translateToZH(generatedEN),currentLang="en",renderPreview(),document.getElementById("previewCard").style.display="block",showToast("AI 回复已生成"))}).catch(e=>showToast("生成失败: "+e.message)).finally(()=>{n.innerHTML=o,n.disabled=!1})}const e=getVal("recipient")||"[Recipient]",t=getVal("subject")||"[Subject]";let n="";switch(currentTemplate.id){case"bug":n=`Hi ${e},\n\nI would like to report a bug found in ${getVal("version")||"the current version"}.\n\n**Bug Title:** ${getVal("bugTitle")||"[Bug Title]"}\n**Severity:** ${getVal("severity")||"[Severity]"}\n\n**Steps to Reproduce:**\n${getVal("steps")||"[Steps]"}\n\n**Expected Result:**\n${getVal("expected")||"[Expected]"}\n\n**Actual Result:**\n${getVal("actual")||"[Actual]"}\n\nPlease let me know if you need any additional information or logs.\n\nBest regards`;break;case"status":n=`Hi ${e},\n\nHere is the status update for ${getVal("project")||"[Project]"}.\n\n**Progress:** ${getVal("progress")||"[Progress]"}\n\n**Blockers:**\n${getVal("blockers")||"None"}\n\n**Next Steps:**\n${getVal("nextSteps")||"[Next steps]"}\n\nPlease let me know if you have any questions.\n\nBest regards`;break;case"request":n=`Hi ${e},\n\nI am writing to request your support on the following:\n\n**Request:** ${getVal("requestItem")||"[Request]"}\n\n**Reason:**\n${getVal("reason")||"[Reason]"}\n\n**Impact:** ${getVal("impact")||"[Impact]"}\n\n**Deadline:** ${getVal("deadline")||"[Deadline]"}\n\nYour support would be greatly appreciated.\n\nBest regards`;break;case"escalation":n=`Hi ${e},\n\nI am escalating the following issue as it requires urgent attention.\n\n**Issue:** ${getVal("issue")||"[Issue]"}\n\n**Impact:**\n${getVal("impact")||"[Impact]"}\n\n**Previous Attempts:**\n${getVal("previousAttempts")||"[Attempts]"}\n\n**Action Needed:**\n${getVal("needAction")||"[Action needed]"}\n\nPlease advise on the next steps at your earliest convenience.\n\nBest regards`;break;case"followup":n=`Hi ${e},\n\nFollowing up on our previous discussion about ${getVal("topic")||"[Topic]"} (dated ${getVal("previousDate")||"[Date]"}).\n\n**Action Needed:**\n${getVal("actionNeeded")||"[Action]"}\n\n**Deadline:** ${getVal("deadline")||"[Deadline]"}\n\nPlease let me know the current status.\n\nBest regards`;break;case"apology":n=`Hi ${e},\n\nI sincerely apologize for ${getVal("issue")||"the issue"}.\n\n${getVal("apology")||""}\n\n**Solution:**\n${getVal("solution")||"[Solution]"}\n\n**Prevention:**\n${getVal("preventMeasure")||"[Prevention]"}\n\nThank you for your understanding and patience.\n\nBest regards`;break;case"release":n=`Hi ${e},\n\nWe are pleased to announce the release of ${getVal("version")||"[Version]"}.\n\n**Highlights:**\n${getVal("highlights")||"[Highlights]"}\n\n**Changes:**\n${getVal("changes")||"[Changes]"}\n\n**Known Issues:**\n${getVal("knownIssues")||"None"}\n\n**Download:** ${getVal("download")||"[Link]"}\n\nBest regards`;break;case"meeting":n=`Hi ${e},\n\nI would like to schedule a meeting:\n\n**Title:** ${getVal("meetingTitle")||"[Title]"}\n**Time:** ${getVal("time")||"[Time]"}\n**Location:** ${getVal("location")||"[Location]"}\n\n**Agenda:**\n${getVal("agenda")||"[Agenda]"}\n\n**Preparation:**\n${getVal("prep")||"None required"}\n\nPlease let me know if this time works for you.\n\nBest regards`}generatedEN=`Subject: ${t}\n\n${n}`,generatedZH=translateToZH(generatedEN),currentLang="en",renderPreview(),document.getElementById("previewCard").style.display="block",showToast("邮件已生成")}function translateToZH(e){let t=e;return Object.entries({"Hi ":"你好，","Best regards":"此致敬礼","I would like to report":"我想报告","I am writing to request":"我写信请求","I am escalating":"我在此升级","Following up on":"跟进","I sincerely apologize":"我诚挚致歉","We are pleased to announce":"我们很高兴地宣布","I would like to schedule":"我想安排","Bug Title:":"Bug 标题：","Severity:":"严重程度：","Steps to Reproduce:":"复现步骤：","Expected Result:":"预期结果：","Actual Result:":"实际结果：","Progress:":"进度：","Blockers:":"阻塞项：","Next Steps:":"下一步：","Request:":"请求：","Reason:":"原因：","Impact:":"影响：","Deadline:":"截止日期：","Issue:":"问题：","Previous Attempts:":"已尝试方案：","Action Needed:":"需要的支持：","Solution:":"解决方案：","Prevention:":"预防措施：","Highlights:":"重点更新：","Changes:":"变更内容：","Known Issues:":"已知问题：","Download:":"下载：","Title:":"主题：","Time:":"时间：","Location:":"地点：","Agenda:":"议程：","Preparation:":"会前准备：","Please let me know":"请告知","Thank you":"感谢","Subject:":"主题：",None:"无"}).forEach(([e,n])=>{t=t.split(e).join(n)}),t+"\n\n---\n（注：完整翻译建议复制后使用 AI 翻译工具润色）"}function switchLang(e){currentLang=e,document.querySelectorAll(".lang-btn").forEach(t=>t.classList.toggle("active",t.dataset.lang===e)),renderPreview()}function renderPreview(){const e="en"===currentLang?generatedEN:generatedZH;if(isHtmlEmail){document.getElementById("previewBody").innerHTML=e;return}const t=e.split("\n")[0],n=e.substring(e.indexOf("\n")+1);document.getElementById("previewBody").innerHTML=`<div class="preview-meta"><div><strong>${t}</strong></div></div>`+n.replace(/\n/g,"<br>")}function copyEmail(){
    const e="en"===currentLang?generatedEN:generatedZH;
    if(isHtmlEmail&&e.indexOf("<")>=0){
      // HTML邮件：尝试复制富文本格式
      try{
        if(window.ClipboardItem&&navigator.clipboard&&navigator.clipboard.write){
          var _htmlBlob=new Blob([e],{type:"text/html"});
          var _textBlob=new Blob([emailBodyText||e.replace(/<[^>]+>/g,"")],{type:"text/plain"});
          navigator.clipboard.write([new ClipboardItem({"text/html":_htmlBlob,"text/plain":_textBlob})])
            .then(()=>showToast("已复制（富文本格式，可直接粘贴到邮件）"))
            .catch(function(){navigator.clipboard.writeText(emailBodyText||e.replace(/<[^>]+>/g,"")).then(()=>showToast("已复制纯文本内容"))});
        }else{
          navigator.clipboard.writeText(emailBodyText||e.replace(/<[^>]+>/g,"")).then(()=>showToast("已复制纯文本内容"));
        }
      }catch(err){
        navigator.clipboard.writeText(emailBodyText||e.replace(/<[^>]+>/g,"")).then(()=>showToast("已复制纯文本内容"));
      }
    }else{
      navigator.clipboard.writeText(e).then(()=>showToast("已复制到剪贴板"));
    }
  }function clearForm(){currentTemplate.fields.forEach(e=>{const t=document.getElementById("field_"+e);t&&(t.value="")}),document.getElementById("previewCard").style.display="none",showToast("已清空")}function showToast(e){const t=document.getElementById("toast");t.textContent=e,t.classList.add("show"),setTimeout(()=>t.classList.remove("show"),2e3)}renderTemplateList(),renderFormFields();
// 从 CR 分析导入邮件草稿
(function(){
  function _applyDraft(_o){
    if(_o&&_o.subject&&_o.body){
      generatedEN=_o.body;
      generatedZH=_o.body;
      isHtmlEmail=!!_o.is_html;
      emailSubject=_o.subject||"";
      emailBodyText=_o.body_text||"";
      var _subjInput=document.getElementById("emailSubjectInput");
      if(_subjInput)_subjInput.value=_o.subject||"";
      document.getElementById("previewCard").style.display="block";
      renderPreview();
      // 自动滚动到预览区域
      setTimeout(function(){
        var _preview=document.getElementById("previewCard");
        if(_preview)_preview.scrollIntoView({behavior:"smooth",block:"start"});
      },100);
      var hasAI = _o.source_data && _o.source_data.has_ai_analysis;
      showToast("已从 CR 分析导入邮件" + (hasAI ? "（含 AI 智能分析）" : ""));
    }
  }
  try{
    var _params=new URLSearchParams(window.location.search);
    // 项目助手「发送邮件」带 body 参数跳转：直接预填正文，不再落到空表单
    var _prefillBody=_params.get("body");
    if(_prefillBody){
      generatedEN=_prefillBody;
      generatedZH=_prefillBody;
      isHtmlEmail=false;
      emailSubject="项目状态报告";
      emailBodyText="";
      var _pfSubj=document.getElementById("emailSubjectInput");
      if(_pfSubj)_pfSubj.value=emailSubject;
      document.getElementById("previewCard").style.display="block";
      renderPreview();
      showToast("已预填项目状态正文，可直接发送或继续编辑");
      return;
    }
    // 如果带 import=1 参数，自动从管道消费数据
    if(_params.get("import")==="1"){
      fetch("/api/ai/pipeline/consume",{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({target_tool:"email-assistant"})
      })
      .then(function(r){return r.json();})
      .then(function(result){
        var data=result.data||[];
        if(data.length>0){
          var item=data[0];
          var content=item.data_content||item.data||{};
          if(typeof content==="string"){try{content=JSON.parse(content);}catch(e){}}
          _applyDraft(content);
        }else{
          showToast("没有待导入的邮件数据，请先在 CR 分析页面生成邮件");
        }
      })
      .catch(function(e){console.warn("Consume pipeline error:",e);showToast("邮件导入失败，请重试","error");});
      return;
    }
    // 兼容旧的 draft_id 方式
    var _draftId=_params.get("draft_id");
    if(_draftId){
      fetch("/api/ai/pipeline/peek?target_tool=email-assistant")
        .then(function(r){return r.json();})
        .then(function(result){
          var data=result.data||[];
          if(data.length>0){_applyDraft(data[0].data_content||{});}
        })
        .catch(function(e){console.warn("Fetch draft error:",e);});
      return;
    }
  }catch(e){console.warn("Import email draft error:",e);}
})();
// 接收管道推送的 CR 邮件数据
window.onPipelineDataImport = function(dataList) {
  try {
    var item = dataList && dataList[0];
    if (!item) return;
    var data = item.data_content || item.data || {};
    if (typeof data === "string") { try { data = JSON.parse(data); } catch (e) {} }
    if (data && data.subject && data.body) {
      generatedEN = data.body;
      generatedZH = data.body;
      isHtmlEmail = !!data.is_html;
      emailSubject = data.subject || "";
      emailBodyText = data.body_text || "";
      var _subjInput = document.getElementById("emailSubjectInput");
      if (_subjInput) _subjInput.value = data.subject || "";
      document.getElementById("previewCard").style.display = "block";
      renderPreview();
      var hasAI = data.source_data && data.source_data.has_ai_analysis;
      showToast("已从 CR 分析导入邮件" + (hasAI ? "（含 AI 智能分析）" : ""));
    }
  } catch (e) {
    console.warn("Pipeline import error:", e);
  }
};
function sendEmail(){
    var recipient = document.getElementById("emailRecipient").value.trim();
    if(!recipient) return showToast("请输入收件人邮箱","error");
    var emailText = "en"===currentLang?generatedEN:generatedZH;
    if(!emailText) return showToast("请先生成邮件内容","error");
    var subject, body;
    // 优先使用主题输入框的值
    var _subjInput=document.getElementById("emailSubjectInput");
    var _inputSubject=_subjInput?_subjInput.value.trim():"";
    if(isHtmlEmail){
      subject = _inputSubject || emailSubject || "CR分析报告";
      body = emailText;
    }else{
      var lines = emailText.split("\n");
      subject = _inputSubject || lines[0] || "无主题";
      body = lines.slice(1).join("\n").trim();
    }
    var btn = document.getElementById("sendEmailBtn");
    var result = document.getElementById("sendEmailResult");
    btn.disabled = true;
    btn.textContent = "发送中...";
    result.textContent = "";
    result.style.color = "";
    fetch("/api/email/send",{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({to:recipient, subject:subject, body:body, is_html:isHtmlEmail})
    }).then(function(e){return e.json()}).then(function(e){
        if("success"===e.status){
            result.textContent = "✓ " + (e.message||"邮件发送成功");
            result.style.color = "#4cc38a";
            showToast("邮件发送成功","success");
        }else{
            result.textContent = "✗ " + (e.error||"发送失败");
            result.style.color = "#e5484d";
            showToast(e.error||"发送失败","error");
        }
    }).catch(function(){
        result.textContent = "✗ 网络错误，请检查SMTP配置";
        result.style.color = "#e5484d";
        showToast("网络错误","error");
    }).finally(function(){
        btn.disabled = false;
        btn.textContent = "发送邮件";
    });
}

# ruff: noqa: E501
"""Self-contained HTML for the local TE Coding Agent settings window."""

HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TE Coding Agent 配置</title>
<style>
*{box-sizing:border-box}html,body{margin:0;min-height:100%;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display","PingFang SC","Segoe UI",sans-serif;color:#e8f1ff;background:#06101d}
body{position:relative;overflow-x:hidden;padding:28px 20px 60px}
.aurora{position:fixed;inset:-20%;z-index:-2;background:
 radial-gradient(42% 40% at 18% 18%,rgba(48,211,197,.28),transparent 65%),
 radial-gradient(38% 42% at 82% 12%,rgba(129,105,255,.3),transparent 65%),
 radial-gradient(45% 45% at 52% 94%,rgba(46,139,255,.24),transparent 70%);
 filter:blur(18px)}
body::after{content:"";position:fixed;inset:0;z-index:-1;background:linear-gradient(180deg,rgba(5,12,23,.15),rgba(5,12,23,.72))}
.shell{max-width:1180px;margin:0 auto}
.glass{background:linear-gradient(145deg,rgba(22,38,62,.72),rgba(12,23,40,.58));border:1px solid rgba(154,198,255,.16);box-shadow:0 24px 70px rgba(0,0,0,.34),inset 0 1px 0 rgba(255,255,255,.07);backdrop-filter:blur(22px) saturate(140%);-webkit-backdrop-filter:blur(22px) saturate(140%);border-radius:22px}
.topbar{display:flex;align-items:center;gap:12px;padding:16px 20px;margin-bottom:18px}
.logo{width:34px;height:34px;border-radius:11px;display:grid;place-items:center;background:linear-gradient(135deg,#40e0d0,#6c8cff);color:#06111f;font-weight:800;letter-spacing:-.5px}
.brand{font-size:17px;font-weight:700;letter-spacing:.2px}.brand small{font-weight:500;color:#8ea6c6;margin-left:8px;font-size:12px}
.spacer{flex:1}.chip{font-size:12px;padding:6px 10px;border-radius:999px;border:1px solid rgba(154,198,255,.2);background:rgba(11,25,44,.55);color:#bad2f2;white-space:nowrap}
.chip.ok{color:#7af0d4;border-color:rgba(62,220,186,.35);background:rgba(18,80,73,.3)}.chip.warn{color:#ffd089;border-color:rgba(255,190,90,.35);background:rgba(95,62,15,.3)}
.layout{display:grid;grid-template-columns:minmax(0,1fr) 350px;gap:18px;align-items:start}
.main-col{display:grid;gap:16px}.side-col{display:grid;gap:16px;position:sticky;top:18px}
.card{padding:20px}.card h2{margin:0 0 4px;font-size:15px;font-weight:650;letter-spacing:.2px}.card .sub,.hint{margin:4px 0 14px;font-size:12px;line-height:1.6;color:#91a8c8}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:13px}
label.field{display:grid;gap:6px;font-size:12px;color:#a9bedb}
input[type=text],input[type=password]{width:100%;border:1px solid rgba(151,196,255,.18);background:rgba(5,15,30,.62);color:#f0f7ff;border-radius:12px;padding:11px 12px;font-size:13px;outline:none;transition:.2s}
input:focus{border-color:rgba(75,219,208,.65);box-shadow:0 0 0 3px rgba(61,211,198,.12)}
.runtime-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:11px;margin-top:10px}
.runtime-card{position:relative;display:flex;gap:10px;align-items:flex-start;padding:13px;border-radius:15px;border:1px solid rgba(151,196,255,.15);background:rgba(7,18,34,.45);cursor:pointer;transition:.2s}
.runtime-card:hover{border-color:rgba(126,180,255,.4);transform:translateY(-1px)}
.runtime-card.selected{border-color:rgba(64,222,202,.65);background:linear-gradient(145deg,rgba(25,77,82,.55),rgba(15,35,59,.62));box-shadow:0 0 0 3px rgba(54,213,193,.09)}
.runtime-card input{margin-top:2px;accent-color:#39d8c8}
.runtime-logo{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;flex:none;box-shadow:inset 0 1px 0 rgba(255,255,255,.2),0 6px 16px rgba(0,0,0,.18)}
.runtime-logo svg{width:20px;height:20px;display:block}
.runtime-name{font-size:13px;font-weight:650}.runtime-meta{font-size:11px;color:#8ea8c8;margin-top:4px;line-height:1.5;word-break:break-all}
.seg{display:flex;gap:7px;flex-wrap:wrap;margin-top:8px}
.seg button{border:1px solid rgba(151,196,255,.16);background:rgba(8,19,35,.5);color:#b6cbe8;border-radius:11px;padding:9px 12px;font-size:12px;cursor:pointer;transition:.18s}
.seg button:hover{border-color:rgba(132,180,255,.4)}
.seg button.active{border-color:rgba(64,222,202,.7);background:linear-gradient(135deg,rgba(38,135,130,.55),rgba(53,79,151,.5));color:#f2ffff;box-shadow:inset 0 1px 0 rgba(255,255,255,.08)}
.seg button:disabled{opacity:.4;cursor:not-allowed}
.dest-row{display:grid;grid-template-columns:110px minmax(0,1fr);gap:10px;align-items:center;margin-top:9px;font-size:12px;color:#a9bedb}
.check{display:flex;align-items:center;gap:8px;font-size:12px;color:#a9bedb;margin-top:12px}
.check input{accent-color:#39d8c8}
.summary .sum-row{display:flex;justify-content:space-between;gap:10px;padding:8px 0;border-bottom:1px dashed rgba(141,178,230,.14);font-size:12px}
.summary .sum-row span:first-child{color:#8da5c5}.summary .sum-row span:last-child{text-align:right;color:#eaf5ff;word-break:break-word}
.primary,.ghost{width:100%;border-radius:13px;padding:12px 14px;font-size:13px;font-weight:650;cursor:pointer;margin-top:12px;transition:.2s}
.primary{border:0;background:linear-gradient(135deg,#42e0cd,#5b9cff);color:#041120;box-shadow:0 10px 28px rgba(50,195,215,.22)}
.primary:hover{filter:brightness(1.07);transform:translateY(-1px)}.primary:disabled{opacity:.55;cursor:wait;transform:none}
.ghost{border:1px solid rgba(145,190,250,.22);background:rgba(8,19,35,.45);color:#c5d8f2}
.msg{margin-top:10px;padding:10px 12px;border-radius:11px;font-size:12px;line-height:1.55;display:none}
.msg.show{display:block}.msg.error{color:#ffc8c8;border:1px solid rgba(255,108,108,.35);background:rgba(93,24,30,.45)}.msg.success{color:#9df4df;border:1px solid rgba(62,220,186,.35);background:rgba(16,69,62,.45)}
.manage .item{padding:9px 0;border-bottom:1px dashed rgba(141,178,230,.14);font-size:12px;line-height:1.55;color:#c6d9f3}.manage .item:last-child{border-bottom:0}.manage .k{color:#8da5c5}
.result-line{font-size:11px;color:#9db6d5;margin-top:8px;line-height:1.55}
code{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:11px;background:rgba(3,12,24,.55);padding:1px 5px;border-radius:5px;color:#bde9ff}
@media(max-width:900px){.layout{grid-template-columns:1fr}.side-col{position:static}.grid2{grid-template-columns:1fr}.runtime-grid{grid-template-columns:1fr}}
</style>
</head>
<body>
<div class="aurora"></div>
<main class="shell">
  <header class="topbar glass">
    <div class="logo">TE</div>
    <div class="brand">Coding Agent 配置<small id="profileText">profile</small></div>
    <div class="spacer"></div>
    <span class="chip" id="connectionChip">等待加载</span>
  </header>
  <div class="layout">
    <div class="main-col">
      <section class="card glass">
        <h2>连接信息</h2>
        <p class="sub">从 TE 控制台的 Agent 接入面板复制明文字段。租户 Key 只提交给本机 TE 客户端并保存到本地私有文件，不会出现在页面回显或日志中。</p>
        <div class="grid2">
          <label class="field">TE 地址<input type="text" id="fieldUrl" placeholder="https://te.example.com:52010"></label>
          <label class="field">租户 ID<input type="text" id="fieldTenant" placeholder="例如 my-team"></label>
          <label class="field">Agent 用户 ID<input type="text" id="fieldUser" placeholder="默认使用本机用户名"></label>
          <label class="field">租户 Key<input type="password" id="fieldKey" autocomplete="off" placeholder="粘贴 tevt_ Key"></label>
          <label class="field">TE 控制台登录密码（可选）<input type="password" id="fieldRegisterPassword" autocomplete="new-password" placeholder="8 位以上；仅首次注册该用户时设置"></label>
        </div>
        <p class="hint" id="keyHint"></p>
        <p class="hint" id="registerHint">填写正确的租户 ID 和租户 Key 后，保存时会用当前租户 Key 自动在 TE 注册或关联该用户并加入租户，无需管理员预先在控制台创建。</p>
      </section>

      <section class="card glass">
        <h2>选择 Coding Agent Runtime <span class="chip" style="margin-left:6px">支持多选</span></h2>
        <p class="sub">Codex、Claude Code 使用本地 Hook；Trae、DeepSeek Harness、WorkBuddy、豆包工作通过 te-connect Skill 上报。</p>
        <div class="runtime-grid" id="runtimeCards"></div>
        <p class="hint" id="runtimeHint"></p>
      </section>

      <section class="card glass">
        <h2>会话上报</h2>
        <p class="sub">自动上报只覆盖本次授权范围之后的新会话，不补传历史消息；Trae 等由 te-connect Skill 在任务完成或用户确认后自主上报。工具内容默认完整上报（参数与结果经本地规则脱敏）。</p>
        <div class="seg" id="captureMode">
          <button data-value="off">关闭自动上报</button>
          <button data-value="manual">仅手动上报</button>
          <button data-value="auto">自动上报新会话</button>
        </div>
        <div id="captureScopeWrap" style="margin-top:12px">
          <div class="seg" id="captureScope">
            <button data-value="project">仅当前项目</button>
            <button data-value="global">本机所有项目</button>
          </div>
          <div class="grid2" style="margin-top:11px">
            <label class="field">当前项目目录<input type="text" id="fieldProject" placeholder="/absolute/path/to/repo"></label>
            <div class="field" style="font-size:12px;color:#91a8c8;align-self:end;line-height:1.6" id="projectHint"></div>
          </div>
        </div>
        <div style="margin-top:14px">
          <p class="sub" style="margin:0 0 8px">工具内容</p>
          <div class="seg" id="toolContent">
            <button data-value="text">完整上报（参数与结果，脱敏后）</button>
            <button data-value="omit">仅工具名（不发送参数与结果）</button>
          </div>
          <p class="hint">完整上报包含工具调用参数与结果正文，客户端先做本地规则脱敏，服务端入库前还会做安全审核。</p>
        </div>
      </section>

      <section class="card glass">
        <h2>团队 Skill 同步</h2>
        <p class="sub">把 TE 上已发布的团队 Skill 安装到各个 Runtime 的 Skills 目录；不会覆盖你手写或本地修改的 Skill。</p>
        <div class="seg" id="teamMode">
          <button data-value="off">不同步</button>
          <button data-value="manual">按需手动同步</button>
          <button data-value="auto">自动同步已发布 Skill</button>
        </div>
        <div id="destList"></div>
        <label class="check"><input type="checkbox" id="pullSkills" checked> 保存后立即拉取一次已发布的团队 Skill</label>
      </section>

      <section class="card glass">
        <h2>团队 Skill 自进化</h2>
        <p class="sub">选择参与后，符合条件的会话会作为团队 Skill 进化证据；是否真正开启自动进化仍由 TE 租户配置决定。</p>
        <div class="seg" id="evolutionScope">
          <button data-value="none">不参与</button>
          <button data-value="project">仅当前项目会话</button>
          <button data-value="global">本机所有项目会话</button>
        </div>
      </section>
    </div>

    <aside class="side-col">
      <div class="card glass summary">
        <h2>配置预览</h2>
        <div id="summary"></div>
        <button class="primary" id="applyBtn">保存并应用</button>
        <button class="ghost" id="closeBtn">完成并返回 Agent</button>
        <div class="msg" id="msg"></div>
      </div>
      <div class="card glass manage">
        <h2>当前已保存信息</h2>
        <div id="savedInfo"></div>
      </div>
    </aside>
  </div>
</main>
<script>
const TOKEN = "__TE_TOKEN__";
let S = null;
let FORM = {runtimes:new Set(), capture:{mode:"off",scope:"project"}, toolContent:"text", team:{mode:"off",dests:{}}, evolution:"none", applied:false};
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(path, body) {
  const res = await fetch("/api/" + path, {
    method: body ? "POST" : "GET",
    headers: {"Content-Type":"application/json", "X-TE-Token":TOKEN},
    body: body ? JSON.stringify(body) : undefined
  });
  let data = {};
  try { data = await res.json(); } catch (e) {}
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}
function normalizeFeatures(features) {
  const f = features || {};
  const cap = f.capture || {};
  const team = f.team_skills || {};
  const evo = f.evolution || {};
  let dests = team.dests && typeof team.dests === "object" ? team.dests : {};
  if (!Object.keys(dests).length && team.dest) {
    const first = (S.runtimes && S.runtimes[0]) || "codex";
    dests = {[first]: team.dest};
  }
  return {capture:{mode:cap.mode || "off", scope:cap.scope || "project"},
          team:{mode:team.mode || "off", dests:dests},
          evolution: evo.contribute ? (evo.scope || "global") : "none"};
}
function hydrate() {
  const c = S.connection || {};
  $("fieldUrl").value = c.url || "";
  $("fieldTenant").value = c.tenant || "";
  $("fieldUser").value = c.user_id || "";
  $("fieldKey").value = "";
  $("fieldRegisterPassword").value = "";
  $("keyHint").textContent = c.has_key ? "该 profile 已保存租户 Key；留空表示继续使用，或粘贴新的 Key 覆盖。身份或 TE 地址变化时必须重新粘贴 Key。" : "首次配置请从 TE 控制台粘贴当前 tevt_ Key。";
  $("fieldProject").value = S.project || "";
  const features = normalizeFeatures(S.features);
  FORM.capture = {...features.capture};
  FORM.toolContent = S.tool_content === "omit" ? "omit" : "text";
  FORM.team = {mode:features.team.mode, dests:{...features.team.dests}};
  FORM.evolution = features.evolution;
  let selected = Array.isArray(S.runtimes) && S.runtimes.length ? S.runtimes : S.detected;
  FORM.runtimes = new Set(selected);
  FORM.applied = false;
  document.querySelectorAll("#captureMode button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.capture.mode));
  document.querySelectorAll("#captureScope button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.capture.scope));
  document.querySelectorAll("#toolContent button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.toolContent));
  document.querySelectorAll("#teamMode button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.team.mode));
  document.querySelectorAll("#evolutionScope button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.evolution));
  render();
}
function runtimeOption(key) { return (S.runtime_options || []).find(o => o.key === key) || {key, label:key, dest:"", hook_installed:false}; }
const RUNTIME_BRAND = {
  codex: {bg:"linear-gradient(135deg,#1c2534,#44536b)", svg:'<svg viewBox="0 0 24 24" fill="none"><path d="M4 7.5A2.5 2.5 0 0 1 6.5 5h11A2.5 2.5 0 0 1 20 7.5v9a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 16.5v-9Z" stroke="#dbeafe" stroke-width="1.6"/><path d="M8 9.5 10.5 12 8 14.5M12.5 14.5H16" stroke="#7dd3fc" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>', short:"Codex"},
  "claude-code": {bg:"linear-gradient(135deg,#c86445,#e9a58c)", svg:'<svg viewBox="0 0 24 24" fill="none"><path d="M12 3v18M4.2 7.5l15.6 9M19.8 7.5l-15.6 9" stroke="#fff7ed" stroke-width="1.9" stroke-linecap="round"/><circle cx="12" cy="12" r="3" fill="#fff7ed"/></svg>', short:"Claude Code"},
  "deepseek-harness": {bg:"linear-gradient(135deg,#4058e8,#7d96ff)", svg:'<svg viewBox="0 0 24 24" fill="none"><path d="M4 12.5c2.3-4.5 5.4-6.5 8.7-6.5 3.2 0 5.8 1.6 7.3 4.1-2 .3-3.6 1.2-4.8 2.8-.7-1.4-2-2.2-3.8-2.2-2.5 0-4.4 1.2-5.8 3.6L4 12.5Z" fill="#fff"/><circle cx="13.2" cy="10.8" r="1" fill="#4058e8"/></svg>', short:"DeepSeek"},
  trae: {bg:"linear-gradient(135deg,#10d9c1,#6e5bff)", svg:'<svg viewBox="0 0 24 24" fill="none"><path d="M5 6.2h14M12 6.2v12.6" stroke="#fff" stroke-width="2.1" stroke-linecap="round"/><path d="M6.5 17.2c2.5-3.2 5.4-6 8.6-8.3" stroke="#d9fff8" stroke-width="1.5" stroke-linecap="round"/></svg>', short:"Trae"},
};
function runtimeLogo(key) {
  const brand = RUNTIME_BRAND[key] || {bg:"linear-gradient(135deg,#3b4a63,#677b99)", svg:'<svg viewBox="0 0 24 24" fill="none"><rect x="5" y="7" width="14" height="11" rx="3" stroke="#e2e8f0" stroke-width="1.6"/><circle cx="9.5" cy="12.5" r="1" fill="#e2e8f0"/><circle cx="14.5" cy="12.5" r="1" fill="#e2e8f0"/></svg>', short:key};
  return `<span class="runtime-logo" style="background:${brand.bg}" aria-hidden="true">${brand.svg}</span>`;
}
function renderRuntimes() {
  const box = $("runtimeCards");
  box.innerHTML = (S.runtime_options || []).map(o => {
    const on = FORM.runtimes.has(o.key);
    const skillBadge = o.manual_import ? '<span class="chip">在客户端导入</span>'
      : (o.skill_installed ? '<span class="chip ok">Skill 已安装</span>' : '<span class="chip warn">Skill 未安装</span>');
    const badge = o.reporting === "skill"
      ? '<span class="chip ok">Skill 自主上报</span>'
      : (o.hook_installed ? '<span class="chip ok">采集配置已写入</span>' : '<span class="chip">采集未配置</span>');
    return `<label class="runtime-card ${on ? "selected" : ""}">
      <input type="checkbox" data-runtime="${esc(o.key)}" ${on ? "checked" : ""}>
      ${runtimeLogo(o.key)}
      <div><div class="runtime-name">${esc(o.label)}</div><div class="runtime-meta">${badge} ${skillBadge}<br>${esc(o.manual_import ? "在可访问本机的任务中调用" : (o.dest || "需要指定团队 Skill 目录"))}</div></div>
    </label>`;
  }).join("");
  box.querySelectorAll("input[data-runtime]").forEach(input => input.addEventListener("change", () => {
    if (input.checked) FORM.runtimes.add(input.dataset.runtime); else FORM.runtimes.delete(input.dataset.runtime);
    renderRuntimes(); renderDests(); renderSummary();
  }));
  const selected = [...FORM.runtimes];
  let hint = selected.length ? "已选择：" + selected.map(k => runtimeOption(k).label).join("、") : "请至少选择一个 Runtime。";
  if (FORM.capture.mode === "auto") {
    const skillRuntimes = selected.filter(k => runtimeOption(k).reporting === "skill");
    if (skillRuntimes.length) hint += " " + skillRuntimes.map(k => runtimeOption(k).label).join("、") + "：从已加载 te-connect 的会话上报。";
  }
  $("runtimeHint").textContent = hint;
}
function renderDests() {
  const box = $("destList");
  if (FORM.team.mode === "off") { box.innerHTML = '<p class="hint" style="margin:12px 0 0">未启用团队 Skill 同步。</p>'; return; }
  if (!FORM.runtimes.size) { box.innerHTML = '<p class="hint" style="margin:12px 0 0">先选择至少一个 Runtime。</p>'; return; }
  box.innerHTML = [...FORM.runtimes].map(rt => {
    const o = runtimeOption(rt);
    const val = FORM.team.dests[rt] ?? o.dest ?? "";
    const placeholder = o.manual_import ? "本地同步目录（可留空）" : "/path/to/skills";
    return `<label class="dest-row"><span>${esc(o.label)} 目录</span><input type="text" data-dest="${esc(rt)}" value="${esc(val)}" placeholder="${placeholder}"></label>`;
  }).join("");
  box.querySelectorAll("input[data-dest]").forEach(input => input.addEventListener("input", () => {
    FORM.team.dests[input.dataset.dest] = input.value; renderSummary();
  }));
}
function renderControls() {
  document.querySelectorAll("#captureMode button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.capture.mode));
  document.querySelectorAll("#captureScope button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.capture.scope));
  document.querySelectorAll("#toolContent button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.toolContent));
  document.querySelectorAll("#teamMode button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.team.mode));
  document.querySelectorAll("#evolutionScope button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.evolution));
  $("captureScopeWrap").style.display = FORM.capture.mode === "auto" ? "block" : "none";
  $("closeBtn").textContent = FORM.applied ? "完成并关闭窗口" : "完成并返回 Agent";
  renderRuntimes(); renderDests();
}
function renderSummary() {
  const selected = [...FORM.runtimes].map(k => runtimeOption(k).label);
  const dests = FORM.team.mode === "off" ? "未启用" : [...FORM.runtimes].map(k => {
    const o = runtimeOption(k);
    return esc(o.label + " → " + ((FORM.team.dests[k] ?? o.dest) || (o.manual_import ? "不同步" : "未填写")));
  }).join("<br>");
  const capScope = FORM.capture.mode === "auto" ? (FORM.capture.scope === "project" ? "仅当前项目" : "本机所有项目") : "—";
  const evo = {none:"不参与", project:"仅当前项目会话", global:"本机所有项目会话"}[FORM.evolution] || FORM.evolution;
  const toolLabel = FORM.toolContent === "omit" ? "仅工具名" : "完整（脱敏后）";
  $("summary").innerHTML = [
    ["PROFILE", esc(S.profile)], ["TE 地址", esc($("fieldUrl").value || "未填写")],
    ["租户 / 用户", esc(($("fieldTenant").value || "—") + " / " + ($("fieldUser").value || "—"))],
    ["Runtime", esc(selected.join("、") || "未选择")], ["会话上报", esc(FORM.capture.mode) + (FORM.capture.mode === "auto" ? " · " + esc(capScope) : "") + " · " + esc(toolLabel)],
    ["团队 Skill", esc(FORM.team.mode) + "<br>" + dests], ["参与自进化", esc(evo)]
  ].map(([k, v]) => `<div class="sum-row"><span>${k}</span><span>${v}</span></div>`).join("");
  const keyEmpty = !$("fieldKey").value.trim();
  $("connectionChip").className = "chip " + (S.connection.url ? "ok" : "warn");
  $("connectionChip").textContent = S.configured ? "已配置 · " + S.connection.tenant + " / " + S.connection.user_id : "尚未配置";
  $("profileText").textContent = "profile · " + S.profile;
  const info = [];
  info.push(`<div class="item"><div class="k">连接</div>${esc(S.connection.url || "未保存")}${S.connection.user_id ? " · " + esc(S.connection.tenant) + " / " + esc(S.connection.user_id) : ""}</div>`);
  const reg = S.registration || {};
  let regText = "尚未注册";
  if (reg.registered) regText = reg.created ? ("已自动注册并加入租户" + (reg.password_set ? "（已设置控制台密码）" : "（未设置控制台密码）")) : (reg.membership_created ? "用户已存在，已加入当前租户" : "用户已存在，已关联当前租户");
  else if (reg.skipped) regText = "当前 TE 未启用自助注册";
  info.push(`<div class="item"><div class="k">TE 用户注册</div>${esc(regText)}${S.connection.user_id ? " · " + esc(S.connection.user_id) : ""}</div>`);
  const projects = Object.keys(S.authorized_projects || {});
  info.push(`<div class="item"><div class="k">已授权项目（自动上报）</div>${projects.length ? projects.map(esc).join("<br>") : "无"}</div>`);
  const globalRuntimes = Object.keys(S.global_capture || {});
  info.push(`<div class="item"><div class="k">全局自动上报 Runtime</div>${globalRuntimes.length ? globalRuntimes.map(esc).join("、") : "无"}</div>`);
  const poll = S.capture_status || {};
  info.push(`<div class="item"><div class="k">最近后台轮询</div>${poll.last_poll ? new Date(poll.last_poll * 1000).toLocaleString() : "尚未运行"}</div>`);
  const sync = S.skills_sync || {};
  info.push(`<div class="item"><div class="k">团队 Skill 最近同步</div>${sync.last_success ? new Date(sync.last_success * 1000).toLocaleString() : "尚未同步"}${sync.error ? " · " + esc(sync.error) : ""}</div>`);
  $("savedInfo").innerHTML = info.join("");
  return keyEmpty;
}
function render() { renderControls(); renderSummary(); }
function collect() {
  const runtimes = [...FORM.runtimes];
  const payload = {
    url:$("fieldUrl").value.trim(), tenant:$("fieldTenant").value.trim(), user_id:$("fieldUser").value.trim(),
    key:$("fieldKey").value.trim(), register_password:$("fieldRegisterPassword").value, runtimes,
    capture:{mode:FORM.capture.mode, scope:FORM.capture.mode === "auto" ? FORM.capture.scope : "project"},
    tool_content:FORM.toolContent,
    team_skills:{mode:FORM.team.mode, dests:{...FORM.team.dests}},
    evolution:{scope:FORM.evolution},
    project:$("fieldProject").value.trim() || null,
    pull_skills:$("pullSkills").checked
  };
  return payload;
}
function showMsg(text, kind) {
  const el = $("msg"); el.className = "msg show " + (kind || ""); el.textContent = text;
}
async function apply() {
  const payload = collect();
  if (!payload.runtimes.length) return showMsg("请至少选择一个 Coding Agent Runtime。", "error");
  if (!payload.url || !payload.tenant) return showMsg("请填写 TE 地址和租户 ID。", "error");
  if (payload.team_skills.mode !== "off") {
    for (const rt of payload.runtimes) {
      const val = (payload.team_skills.dests[rt] ?? runtimeOption(rt).dest ?? "").trim();
      if (!val && runtimeOption(rt).manual_import) continue;
      if (!val) return showMsg("请填写 " + runtimeOption(rt).label + " 的团队 Skill 安装目录。", "error");
      payload.team_skills.dests[rt] = val;
    }
  }
  $("applyBtn").disabled = true; showMsg("正在校验并应用配置…", "");
  try {
    const res = await api("apply", payload);
    if (!res.ok) { showMsg(res.error || "配置失败", "error"); return; }
    S = res.state; FORM.applied = true;
    $("fieldKey").value = "";
    $("fieldRegisterPassword").value = "";
    const result = res.result || {};
    const warn = (result.warnings || []).join("；");
    const reg = result.registration || {};
    let regMsg = "";
    if (reg.registered) regMsg = reg.created ? ("已自动注册 TE 用户并加入当前租户" + (reg.password_set ? "，可用该用户 ID 和密码登录 TE 控制台。" : "（未设置控制台登录密码）。")) : (reg.membership_created ? "TE 用户已存在，已加入当前租户。" : "TE 用户已存在，已关联当前租户。");
    else if (reg.skipped && reg.warning) regMsg = reg.warning;
    const full = "配置已保存并应用。" + (regMsg ? " " + regMsg : "") + (warn ? " 提示：" + warn : "") + ((result.next_steps || []).length ? " " + result.next_steps.join(" ") : "");
    showMsg(full, "success");
    hydrate(); FORM.applied = true; $("closeBtn").textContent = "完成并关闭窗口";
  } catch (e) { showMsg(e.message || "配置失败", "error"); }
  finally { $("applyBtn").disabled = false; renderSummary(); }
}
async function closeWindow() {
  try { await api("close", {applied:FORM.applied}); } catch (e) {}
  showMsg(FORM.applied ? "配置已生效，可以关闭此窗口并开始使用 Agent。" : "未保存配置，已返回 Agent。", FORM.applied ? "success" : "");
  setTimeout(() => { try { window.close(); } catch (e) {} }, 180);
}
document.querySelectorAll("#captureMode button").forEach(b => b.addEventListener("click", () => {
  FORM.capture.mode = b.dataset.value; renderControls(); renderSummary();
}));
document.querySelectorAll("#captureScope button").forEach(b => b.addEventListener("click", () => {
  FORM.capture.scope = b.dataset.value; renderControls(); renderSummary();
}));
document.querySelectorAll("#toolContent button").forEach(b => b.addEventListener("click", () => {
  FORM.toolContent = b.dataset.value; renderControls(); renderSummary();
}));
document.querySelectorAll("#teamMode button").forEach(b => b.addEventListener("click", () => {
  FORM.team.mode = b.dataset.value; renderControls(); renderSummary();
}));
document.querySelectorAll("#evolutionScope button").forEach(b => b.addEventListener("click", () => {
  FORM.evolution = b.dataset.value; renderControls(); renderSummary();
}));
$("fieldUrl").addEventListener("input", renderSummary);
$("fieldTenant").addEventListener("input", renderSummary);
$("fieldUser").addEventListener("input", renderSummary);
$("fieldKey").addEventListener("input", renderSummary);
$("applyBtn").addEventListener("click", apply);
$("closeBtn").addEventListener("click", closeWindow);
window.addEventListener("beforeunload", () => {
  if (!S) return;
  try { navigator.sendBeacon("/api/close?token=" + encodeURIComponent(TOKEN) + "&applied=" + (FORM.applied ? "1" : "0")); } catch (e) {}
});
(async () => {
  try {
    const res = await api("state");
    S = res; hydrate();
  } catch (e) {
    $("msg").className = "msg show error"; $("msg").textContent = "无法读取本机配置：" + e.message;
  }
})();
</script>
</body>
</html>
"""

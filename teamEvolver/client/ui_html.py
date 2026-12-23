# ruff: noqa: E501
"""Self-contained HTML for the local TE Coding Agent settings window."""

HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TE · 连接你的 Agent</title>
<style>
:root{color-scheme:light;--ink:#252428;--sub:#6d6775;--edge:#e8e5eb;--accent:#5a4877;--accent-bg:#f0ebf7;--error:#aa2429;--good:#146447}
*{box-sizing:border-box}[hidden]{display:none!important}
html,body{margin:0;min-height:100%;font:14px/1.5 "PingFang SC","Noto Sans SC","Microsoft YaHei",system-ui,sans-serif;color:var(--ink)}
body{padding:22px 22px 48px;background:radial-gradient(ellipse at 15% 0%,#eeebf2,transparent 52%),linear-gradient(145deg,#f8f7f9,#efedf1) fixed}
button,input,select{font:inherit}button,summary{cursor:pointer}
:focus-visible{outline:2px solid #78649b;outline-offset:3px}
.shell{max-width:1080px;margin:auto}
.topbar{display:flex;align-items:center;gap:10px;padding:4px 0 18px;border-bottom:1px solid #dfdbe4}
.logo{width:32px;height:32px;border-radius:10px;display:grid;place-items:center;background:#262529;color:#fff;font-weight:750;letter-spacing:-.5px}
.brand{font-size:15px;font-weight:700}.spacer{flex:1}
.hero{padding:23px 0 19px}.hero h1{margin:0 0 3px;font-size:clamp(24px,4vw,34px);font-weight:730;letter-spacing:-.045em;line-height:1.25}
.hero p{margin:6px 0 0;color:var(--sub)}
.glass{background:rgba(255,255,255,.91);border:1px solid var(--edge);box-shadow:0 10px 30px rgba(15,23,42,.045);border-radius:17px}
.layout{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:16px;align-items:start}
.main-col,.side-col{display:grid;gap:12px;min-width:0}.side-col{position:sticky;top:16px}
.card{padding:18px}.card h2{display:flex;align-items:center;gap:8px;margin:0 0 4px;font-size:16px;font-weight:700}
.step{display:inline-grid;place-items:center;width:25px;height:25px;border-radius:8px;background:var(--accent-bg);color:var(--accent);font-size:12px;font-weight:750}
.sub,.hint{margin:5px 0 12px;font-size:13px;line-height:1.6;color:var(--sub)}.hint{font-size:12px}
.chip{font-size:12px;padding:4px 9px;border-radius:999px;border:1px solid var(--edge);background:#f7f6f8;color:#554e60;overflow-wrap:anywhere}
.chip.ok{color:var(--good);border-color:#cae5da;background:#eef8f3}.chip.warn{color:#685347;border-color:#eddccf;background:#fbf5f0}
.grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.field{display:grid;gap:5px;font-size:13px;font-weight:600;min-width:0}
.required{color:var(--error);margin-left:4px;font-size:11px;font-weight:600}
input[type=text],input[type=password],select{width:100%;border:1px solid #dcd7e1;background:#fff;color:var(--ink);border-radius:9px;padding:9px 11px;font-size:14px;transition:border-color .16s}
input::placeholder{color:#79727f} input[readonly]{background:#f7f6f8}
input[aria-invalid=true]{border-color:var(--error)}.field-error{font-size:12px;color:var(--error);margin:4px 0}
#userField{max-width:440px}#userHint{margin:0}
.connection-tools{display:flex;align-items:end;flex-wrap:wrap;gap:8px;margin-top:8px}
.connection-tools select{width:auto;max-width:100%;min-width:150px}
details>summary{font-weight:650;color:#4b4553}
details[open]>summary{margin-bottom:10px}.detail-note{font-size:12px;font-weight:400;color:var(--sub);margin-left:5px}
.option-body{display:grid;gap:10px}.option-body section+section{border-top:1px solid var(--edge);padding-top:12px}
.runtime-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}
.runtime-card{display:flex;align-items:center;gap:8px;min-height:49px;min-width:0;padding:6px 8px;border-radius:10px;border:1px solid var(--edge);background:#fcfbfd;cursor:pointer;transition:background .15s,border-color .15s}
.runtime-card:hover{border-color:#bcb1cb}.runtime-card.selected{border-color:#a995c1;background:var(--accent-bg)}
.runtime-card input{margin:0 0 0 auto;order:3;accent-color:var(--accent);flex:none}
.runtime-logo{width:30px;height:30px;border-radius:8px;display:grid;place-items:center;flex:none;box-shadow:inset 0 0 0 1px rgba(92,80,114,.12)}
.runtime-logo img{display:block;width:20px;height:20px;object-fit:contain}
.runtime-name{font-size:12px;font-weight:680;line-height:1.2;overflow-wrap:anywhere}.runtime-meta{font-size:10px;color:var(--good);margin-top:3px}
.seg{display:flex;gap:6px;flex-wrap:wrap;margin-top:7px}.connection-tools .seg{margin:0}
.seg button,.ghost{border:1px solid var(--edge);background:#faf9fb;color:#514958;border-radius:9px;padding:8px 10px;font-size:13px}
.seg button:hover,.ghost:hover{border-color:#bcb1cb}.seg button.active{border-color:#ad9bc0;background:var(--accent-bg);color:#463462}
button:disabled{opacity:.55;cursor:wait}
.dest-row{display:grid;grid-template-columns:115px minmax(0,1fr);gap:9px;align-items:center;margin-top:8px;font-size:13px;color:var(--sub)}
.check{display:flex;align-items:center;gap:7px;font-size:13px;color:var(--sub);margin-top:10px}.check input{accent-color:var(--accent)}
.sum-row,.manage .item{padding:7px 0;border-bottom:1px solid #efedf1;font-size:12px;color:var(--ink);overflow-wrap:anywhere}
.sum-row{display:flex;justify-content:space-between;gap:8px}.sum-row span:last-child{text-align:right}.sum-row span:first-child,.manage .k{color:var(--sub)}
.primary,.ghost{width:100%;margin-top:9px;padding:10px 12px;font-size:13px;font-weight:650}
.primary{border:0;border-radius:9px;background:#262529;color:#fff;box-shadow:0 6px 14px #26252924}.primary:hover{background:#3d3842}
.msg{display:none;margin-top:9px;padding:9px;border-radius:8px;background:#f1eff3;font-size:12px;line-height:1.55}
.msg.show{display:block}.msg.error{color:var(--error);background:#fceff0}.msg.success{color:var(--good);background:#edf7f2}
@media(max-width:860px){.layout{grid-template-columns:minmax(0,1fr) 245px}.runtime-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:640px){body{padding:14px 12px 28px}.layout,.grid2{grid-template-columns:1fr}.side-col{position:static}.card{padding:14px}.topbar{padding-bottom:12px}.hero{padding:16px 0 13px}}
@media(max-width:350px){.runtime-grid{grid-template-columns:1fr}.detail-note{display:block}}
</style>
</head>
<body>
<main class="shell">
  <header class="topbar">
    <div class="logo">TE</div>
    <div class="brand">TeamEvolver</div>
    <div class="spacer"></div>
  </header>
  <div class="hero">
    <h1>连接你的 Agent</h1>
    <p id="intro">填写你的账号，选好你使用的工具，然后保存。</p>
    <p id="startupError" role="alert" hidden></p>
  </div>
  <div class="layout" id="workspace" hidden>
    <div class="main-col">
      <section class="card glass">
        <h2><span class="step" aria-hidden="true">1</span> 填写你的账号</h2>
        <p class="sub" id="connectionHint">已有账号时，请填写管理员提供的连接信息。</p>
        <div class="seg" id="accountMode" aria-label="接入方式" hidden>
          <button type="button" data-value="existing">使用已有账号</button>
          <button type="button" data-value="signup">注册新账号</button>
        </div>
        <label class="field" id="userField">
          <span>Agent 用户 ID<span class="required">必填</span></span>
          <input type="text" id="fieldUser" placeholder="例如 zhangsan-design" autocomplete="off" spellcheck="false" maxlength="160" required aria-describedby="userHint userError">
        </label>
        <p class="field-error" id="userError" role="alert" hidden></p>
        <p class="hint" id="userHint">这是 TE 用来识别你的账号。</p>
        <label class="field" id="accountPasswordWrap" hidden>
          <span><span id="accountPasswordLabel">账号密码</span><span class="required">必填</span></span>
          <input type="password" id="fieldAccountPassword" autocomplete="current-password"
                 maxlength="1024" placeholder="填写已有账号的密码" aria-describedby="accountError">
        </label>
        <label class="field" id="confirmPasswordWrap" hidden>
          <span>确认密码<span class="required">必填</span></span>
          <input type="password" id="fieldConfirmPassword" autocomplete="new-password"
                 maxlength="256" placeholder="再输入一次密码" aria-describedby="accountError">
        </label>
        <p class="field-error" id="accountError" role="alert" hidden></p>
      </section>

      <section class="card glass">
        <h2><span class="step" aria-hidden="true">2</span> 选择你使用的工具</h2>
        <p class="sub">选中你想连接到这个团队的 Agent，可以多选。</p>
        <div class="runtime-grid" id="runtimeCards"></div>
        <p class="hint" id="runtimeHint"></p>
      </section>

      <details class="card glass" id="featureDetails">
        <summary>可选设置</summary>
        <div class="option-body">
      <p class="hint" id="optionalFeedback" hidden></p>
      <section id="manualConnection" hidden>
        <h2>手动接入</h2>
        <div class="grid2">
          <label class="field">TE 地址<input type="text" id="fieldUrl" placeholder="http://te.example.com:52010"></label>
          <label class="field">团队 ID<input type="text" id="fieldTenant" placeholder="例如 my-team"></label>
          <label class="field">接入 Key<input type="password" id="fieldKey" autocomplete="off" placeholder="粘贴个人或租户 Key"></label>
          <label class="field">TE 控制台登录密码（可选）<input type="password" id="fieldRegisterPassword" autocomplete="new-password" placeholder="8 位以上；仅首次注册该用户时设置"></label>
        </div>
        <p class="hint" id="keyHint"></p>
      </section>
      <section>
        <h2>会话上报</h2>
        <p class="sub">自动上报只覆盖授权后产生的新会话。项目专用连接优先于全局连接；同等范围命中多个连接时暂停上报，直到范围明确。</p>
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
        </div>
        <div id="projectPathWrap" style="margin-top:11px" hidden>
          <label class="field">当前项目目录<input type="text" id="fieldProject" placeholder="填写这台电脑上的项目文件夹"></label>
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

      <section>
        <h2>团队 Skill 同步</h2>
        <p class="sub">自动下载团队已发布的 Skill。目录以运行本向导的电脑为准，<code>~</code> 代表当前用户的个人目录。</p>
        <div class="seg" id="teamMode">
          <button data-value="off">不同步</button>
          <button data-value="manual">按需手动同步</button>
          <button data-value="auto">自动同步已发布 Skill</button>
        </div>
        <div id="destList"></div>
        <label class="check"><input type="checkbox" id="pullSkills" checked> 保存后立即拉取一次已发布的团队 Skill</label>
      </section>

      <section>
        <h2>团队 Skill 自进化</h2>
        <p class="sub">选择参与后，符合条件的会话会作为团队 Skill 进化证据；是否真正开启自动进化仍由 TE 租户配置决定。</p>
        <div class="seg" id="evolutionScope">
          <button data-value="none">不参与</button>
          <button data-value="project">仅当前项目会话</button>
          <button data-value="global">本机所有项目会话</button>
        </div>
      </section>
      <section id="profileTools">
        <h2>管理本机连接</h2>
        <p class="hint">一台电脑接入多个团队时，可以在这里切换或新增连接。</p>
        <div class="connection-tools">
          <select id="profileSelect" aria-label="选择已保存的团队连接"></select>
          <div class="seg"><button type="button" id="addProfile">新增连接</button></div>
        </div>
        <div class="connection-tools" id="newProfile" hidden>
          <label class="field">给这条连接起个名字<input type="text" id="newProfileName" maxlength="40" placeholder="例如 design-team"></label>
          <div class="seg"><button type="button" id="openProfile">继续配置</button></div>
        </div>
        <details class="manage" id="savedPanel" hidden>
          <summary>已保存的连接详情</summary>
          <div id="savedInfo"></div>
        </details>
        <details id="credentialEditor" hidden>
          <summary>更新接入 Key</summary>
          <label class="field">新接入 Key<input type="password" id="newKey" autocomplete="off"></label>
        </details>
      </section>
        </div>
      </details>
    </div>

    <aside class="side-col">
      <div class="card glass summary">
        <h2><span class="step" aria-hidden="true">3</span> 连接状态</h2>
        <p><span class="chip" id="connectionChip" aria-live="polite">等待加载</span></p>
        <div id="summary"></div>
        <button class="primary" id="applyBtn">确认并连接</button>
        <button class="ghost" id="closeBtn">暂不连接</button>
        <div class="msg" id="msg" role="status"></div>
      </div>
    </aside>
  </div>
</main>
<script>
const PERSISTENT = __TE_PERSISTENT__;
let TOKEN = "__TE_TOKEN__";
let LOCAL_PAGE = null;
let S = null;
let CONNECTION_STATUS = "unconfigured";
if (PERSISTENT) {
  const access = new URLSearchParams(window.location.hash.slice(1)).get("access");
  try {
    if (access && /^[A-Za-z0-9_-]{43}$/.test(access)) localStorage.setItem("te-settings-access", access);
    TOKEN = localStorage.getItem("te-settings-access") || "";
  } catch (_) { TOKEN = access || ""; }
  if (window.location.hash) history.replaceState(null, "", window.location.pathname + window.location.search);
}
let ACCOUNT_MODE = "signup";
let FORM = {runtimes:new Set(), capture:{mode:"off",scope:"project"}, toolContent:"text", team:{mode:"off",dests:{}}, evolution:"none"};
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
  const profiles = [...(S.profiles || [])];
  if (!profiles.some(p => p.profile === S.profile)) profiles.push({profile:S.profile});
  $("profileSelect").replaceChildren(...profiles.map(p =>
    new Option(p.tenant ? `${p.profile} · ${p.tenant}` : p.profile, p.profile, false, p.profile === S.profile)));
  $("fieldUrl").value = c.url || "";
  $("fieldTenant").value = c.tenant || "";
  $("fieldUser").value = c.user_id || "";
  $("fieldKey").value = "";
  $("newKey").value = "";
  $("credentialEditor").open = false;
  $("fieldRegisterPassword").value = "";
  $("fieldAccountPassword").value = "";
  $("fieldConfirmPassword").value = "";
  const bundled = Boolean(S.bundled_tenant);
  $("credentialEditor").hidden = !S.configured || bundled;
  $("accountMode").hidden = !bundled || S.configured;
  ACCOUNT_MODE = "signup";
  $("manualConnection").hidden = bundled || S.configured;
  $("fieldUser").readOnly = S.configured;
  const teamName = S.bundled_tenant || c.tenant_name;
  $("intro").textContent = teamName ? `当前团队：${teamName}` : "填写你的账号，选好你使用的工具，然后保存。";
  $("connectionHint").textContent = S.configured ? "这里显示这台电脑已连接的账号。"
    : bundled ? "管理员已填好团队信息。有账号就用原账号，没有再注册。"
      : "用接入包加入团队，或展开「可选设置」手动接入。";
  $("userHint").textContent = S.configured ? "可继续调整已连接的工具和选项。" : "使用个人 Key 时，填写该 Key 对应的用户 ID。";
  renderAccountMode();
  $("keyHint").textContent = c.has_key ? "接入 Key 已保存，留空会继续使用。更换账号或地址时，需要填写新的 Key。"
    : "使用个人 Key 时，请把控制台登录密码留空。";
  $("savedPanel").hidden = !S.configured;
  $("closeBtn").hidden = PERSISTENT;
  $("closeBtn").textContent = LOCAL_PAGE ? "打开本机设置" : S.configured ? "关闭窗口" : "暂不连接";
  userError("");
  $("fieldProject").value = S.project || "";
  const features = normalizeFeatures(S.features);
  FORM.capture = {...features.capture};
  FORM.toolContent = S.tool_content === "omit" ? "omit" : "text";
  FORM.team = {mode:features.team.mode, dests:{...features.team.dests}};
  FORM.evolution = features.evolution;
  let selected = Array.isArray(S.runtimes) && S.runtimes.length ? S.runtimes : S.detected;
  FORM.runtimes = new Set(selected);
  document.querySelectorAll("#captureMode button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.capture.mode));
  document.querySelectorAll("#captureScope button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.capture.scope));
  document.querySelectorAll("#toolContent button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.toolContent));
  document.querySelectorAll("#teamMode button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.team.mode));
  document.querySelectorAll("#evolutionScope button").forEach(b => b.classList.toggle("active", b.dataset.value === FORM.evolution));
  render();
  $("workspace").hidden = false;
  if (PERSISTENT) void refreshConnection(true);
}
function runtimeOption(key) { return (S.runtime_options || []).find(o => o.key === key) || {key, label:key, dest:"", hook_installed:false}; }
const RUNTIME_BRAND = __TE_RUNTIME_LOGOS__;
function runtimeLogo(key) {
  const brand = RUNTIME_BRAND[key];
  return brand ? `<span class="runtime-logo" style="background:${brand.tile}" aria-hidden="true"><img src="${brand.url}" alt=""></span>` : "";
}
function renderRuntimes() {
  const box = $("runtimeCards");
  box.innerHTML = (S.runtime_options || []).map(o => {
    const on = FORM.runtimes.has(o.key);
    const status = o.manual_import ? "需在工具里导入" : (S.detected || []).includes(o.key) ? "本机已检测到" : "";
    return `<label class="runtime-card ${on ? "selected" : ""}">
      <input type="checkbox" data-runtime="${esc(o.key)}" ${on ? "checked" : ""}>
      ${runtimeLogo(o.key)}
      <div><div class="runtime-name">${esc(o.label)}</div>${status ? `<div class="runtime-meta">${status}</div>` : ""}</div>
    </label>`;
  }).join("");
  box.querySelectorAll("input[data-runtime]").forEach(input => input.addEventListener("change", () => {
    if (input.checked) FORM.runtimes.add(input.dataset.runtime); else FORM.runtimes.delete(input.dataset.runtime);
    input.closest(".runtime-card").classList.toggle("selected", input.checked);
    renderRuntimeHint(); renderDests(); renderSummary();
  }));
  renderRuntimeHint();
}
function renderRuntimeHint() {
  const count = FORM.runtimes.size;
  $("runtimeHint").textContent = count ? `已选 ${count} 个工具。` : "请选择至少一个工具。";
}
function renderDests() {
  const box = $("destList");
  if (FORM.team.mode === "off") { box.innerHTML = '<p class="hint" style="margin:12px 0 0">未启用团队 Skill 同步。</p>'; return; }
  if (!FORM.runtimes.size) { box.innerHTML = '<p class="hint" style="margin:12px 0 0">先选择至少一个 Runtime。</p>'; return; }
  box.innerHTML = [...FORM.runtimes].map(rt => {
    const o = runtimeOption(rt);
    const val = FORM.team.dests[rt] ?? o.dest ?? "";
    const placeholder = o.manual_import ? "可留空；在工具内手动导入 Skill" : "填写这台电脑上的 Skills 目录";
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
  $("projectPathWrap").hidden = FORM.evolution !== "project" &&
    !(FORM.capture.mode === "auto" && FORM.capture.scope === "project");
  renderRuntimes(); renderDests();
}
function renderSummary() {
  $("summary").innerHTML = [
    ["团队", esc(S.bundled_tenant || S.connection.tenant_name || $("fieldTenant").value || "未选择")],
  ].map(([k, v]) => `<div class="sum-row"><span>${k}</span><span>${v}</span></div>`).join("");
  if (!PERSISTENT) CONNECTION_STATUS = S.configured ? "connected" : "unconfigured";
  renderConnection();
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
  const routes = Object.entries(S.routes || {});
  if (routes.length) info.push(`<div class="item"><div class="k">当前项目的自动上报目标</div>${routes.map(([rt, r]) =>
    esc(runtimeOption(rt).label + "： " + (r.conflicts.length ? "范围冲突（" + r.conflicts.join("、") + "）" : r.profile || "未启用"))).join("<br>")}</div>`);
  const poll = S.capture_status || {};
  info.push(`<div class="item"><div class="k">最近后台轮询</div>${poll.last_poll ? new Date(poll.last_poll * 1000).toLocaleString() : "尚未运行"}</div>`);
  const sync = S.skills_sync || {};
  info.push(`<div class="item"><div class="k">团队 Skill 最近同步</div>${sync.last_success ? new Date(sync.last_success * 1000).toLocaleString() : "尚未同步"}${sync.error ? " · " + esc(sync.error) : ""}</div>`);
  const aliases = (sync.result || []).filter(item => item.local_name && ["installed", "unchanged"].includes(item.state));
  if (aliases.length) info.push(`<div class="item"><div class="k">同名 Skill 的本地名称</div>${aliases.map(item =>
    esc(`${item.name} → ${item.local_name}（${runtimeOption(item.runtime).label}）`)).join("<br>")}</div>`);
  $("savedInfo").innerHTML = info.join("");
}
function renderConnection() {
  const label = {connected:"已连接", checking:"正在检查…", unauthorized:"连接凭据无效",
                 unreachable:"暂时无法连接", unconfigured:"尚未连接"}[CONNECTION_STATUS];
  $("connectionChip").className = "chip" + (CONNECTION_STATUS === "connected" ? " ok" :
    ["unauthorized","unreachable"].includes(CONNECTION_STATUS) ? " warn" : "");
  $("connectionChip").textContent = label;
}
let STATUS_REQUEST = null;
async function refreshConnection(showPending = false) {
  const state = S;
  if (!state || STATUS_REQUEST === state) return;
  if (showPending || !state.configured) {
    CONNECTION_STATUS = state.configured ? "checking" : "unconfigured";
    renderConnection();
  }
  if (!state.configured) return;
  STATUS_REQUEST = state;
  try {
    const result = await api("connection?profile=" + encodeURIComponent(state.profile));
    if (S === state) CONNECTION_STATUS = result.status;
  } catch (_) {
    if (S === state) CONNECTION_STATUS = "unreachable";
  } finally {
    if (STATUS_REQUEST === state) STATUS_REQUEST = null;
  }
  if (S === state) renderConnection();
}
function render() { renderControls(); renderSummary(); }
function collect() {
  const runtimes = [...FORM.runtimes];
  const payload = {
    profile:S.profile,
    url:$("fieldUrl").value.trim(), tenant:$("fieldTenant").value.trim(), user_id:$("fieldUser").value.trim(),
    key:($("credentialEditor").open ? $("newKey").value : $("fieldKey").value).trim(),
    register_password:$("fieldRegisterPassword").value, runtimes,
    account_mode:ACCOUNT_MODE,
    capture:{mode:FORM.capture.mode, scope:FORM.capture.mode === "auto" ? FORM.capture.scope : "project"},
    tool_content:FORM.toolContent,
    team_skills:{mode:FORM.team.mode, dests:{...FORM.team.dests}},
    evolution:{scope:FORM.evolution},
    project:$("fieldProject").value.trim() || null,
    pull_skills:$("pullSkills").checked
  };
  if (!$("accountMode").hidden) {
    payload.account_password = $("fieldAccountPassword").value;
    if (ACCOUNT_MODE === "signup") payload.confirm_password = $("fieldConfirmPassword").value;
  }
  return payload;
}
function showMsg(text, kind) {
  const el = $("msg"); el.className = "msg show " + (kind || ""); el.textContent = text;
}
function userError(text) {
  $("userError").textContent = text;
  $("userError").hidden = !text;
  $("fieldUser").setAttribute("aria-invalid", String(Boolean(text)));
  if (text) $("fieldUser").focus();
}
function accountError(text, field = "fieldAccountPassword") {
  $("accountError").textContent = text;
  $("accountError").hidden = !text;
  for (const id of ["fieldAccountPassword", "fieldConfirmPassword"])
    $(id).setAttribute("aria-invalid", String(Boolean(text) && id === field));
  if (text) $(field).focus();
}
function renderAccountMode() {
  const firstSetup = !$("accountMode").hidden;
  const existing = firstSetup && ACCOUNT_MODE === "existing";
  const signup = firstSetup && !existing;
  $("accountPasswordWrap").hidden = !firstSetup;
  $("confirmPasswordWrap").hidden = !signup;
  $("fieldAccountPassword").required = firstSetup;
  $("fieldConfirmPassword").required = signup;
  $("accountPasswordLabel").textContent = existing ? "已有 TE 账号密码" : "设置账号密码";
  $("fieldAccountPassword").autocomplete = existing ? "current-password" : "new-password";
  $("fieldAccountPassword").placeholder = existing ? "填写已有账号的密码" : "8 到 128 个字符";
  $("fieldUser").autocomplete = firstSetup ? "username" : "off";
  $("fieldUser").placeholder = existing ? "填写已有的 Agent 用户 ID" : "例如 zhangsan-design";
  if (!$("accountMode").hidden) $("userHint").textContent = existing
    ? "用已有账号验证身份，不会重复注册。"
    : "取一个未使用的 ID 并设置密码。换电脑时用这组账号和密码接入。";
  $("accountMode").querySelectorAll("button").forEach(button => {
    const active = ACCOUNT_MODE === button.dataset.value;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  accountError("");
}
async function apply() {
  if (!S) return;
  const payload = collect();
  $("msg").className = "msg";
  if (!payload.user_id) return userError("请填写 Agent 用户 ID。");
  userError("");
  if (!$("accountMode").hidden) {
    if (payload.account_mode === "existing") {
      if (!payload.account_password) return accountError("请填写已有 TE 账号的密码。");
    } else {
      const length = Array.from(payload.account_password).length;
      if (!payload.account_password.trim() || length < 8 || length > 128)
        return accountError("请设置 8 到 128 个字符的密码，不能全是空格。");
      if (payload.account_password !== payload.confirm_password)
        return accountError("两次输入的密码不同。", "fieldConfirmPassword");
    }
  }
  accountError("");
  if (!payload.runtimes.length) return showMsg("请选择至少一个工具。", "error");
  if (!payload.url || !payload.tenant) {
    $("featureDetails").open = true;
    return showMsg("请在「可选设置」中填写 TE 地址和团队 ID。", "error");
  }
  if (payload.team_skills.mode !== "off") {
    for (const rt of payload.runtimes) {
      const val = (payload.team_skills.dests[rt] ?? runtimeOption(rt).dest ?? "").trim();
      if (!val && runtimeOption(rt).manual_import) continue;
      if (!val) return showMsg("请填写 " + runtimeOption(rt).label + " 的团队 Skill 安装目录。", "error");
      payload.team_skills.dests[rt] = val;
    }
  }
  profileBusy(true); showMsg("正在检查账号并连接工具…", "");
  try {
    const res = await api("apply", payload);
    if (!res.ok) {
      if (res.field === "user_id") {
        $("msg").className = "msg";
        userError(res.error);
      } else if (res.field === "account_password") {
        $("msg").className = "msg";
        $("fieldAccountPassword").value = "";
        $("fieldConfirmPassword").value = "";
        accountError(res.error);
      } else showMsg(res.error || "连接失败", "error");
      return;
    }
    S = res.state;
    LOCAL_PAGE = res.local_page;
    $("fieldKey").value = "";
    $("fieldRegisterPassword").value = "";
    const result = res.result || {};
    const warn = (result.warnings || []).join("；");
    const reg = result.registration || {};
    let regMsg = "";
    if (reg.registered && reg.created && reg.password_set) regMsg = S.bundled_tenant
      ? "换电脑时，请使用这次设置的账号和密码接入。" : "可以用该用户 ID 和密码登录 TE 控制台。";
    else if (reg.skipped && reg.warning) regMsg = reg.warning;
    const full = ["已保存并连接到团队。", regMsg, ...(result.skill_aliases || []), warn && "提示：" + warn,
      ...(result.next_steps || [])].filter(Boolean).join(" ");
    $("optionalFeedback").textContent = full;
    $("optionalFeedback").hidden = !PERSISTENT;
    showMsg(PERSISTENT ? (warn ? "已保存。部分设置需要查看「可选设置」。": "已保存。") : full, "success");
    hydrate();
  } catch (e) { showMsg(e.message || "配置失败", "error"); }
  finally { profileBusy(false); renderSummary(); }
}
function profileBusy(value) {
  for (const id of ["profileSelect", "addProfile", "openProfile", "applyBtn"]) $(id).disabled = value;
}
async function switchProfile(name) {
  if (!/^[a-zA-Z0-9_-]{1,40}$/.test(name)) return showMsg("连接名称仅支持 1–40 位字母、数字、短横线或下划线。", "error");
  profileBusy(true);
  try {
    S = await api("state?profile=" + encodeURIComponent(name));
    LOCAL_PAGE = null;
    const url = new URL(window.location.href);
    url.searchParams.set("profile", S.profile);
    history.replaceState(null, "", url);
    $("newProfile").hidden = true;
    $("newProfileName").value = "";
    $("msg").className = "msg";
    $("optionalFeedback").hidden = true;
    hydrate();
  } catch (e) {
    $("profileSelect").value = S.profile;
    showMsg(e.message || "无法切换连接", "error");
  } finally { profileBusy(false); }
}
async function closeWindow() {
  try { await api("close", {}); } catch (e) {}
  if (LOCAL_PAGE) {
    window.location.replace(LOCAL_PAGE);
    return;
  }
  showMsg(S?.configured ? "可以关闭此窗口并开始使用 Agent。" : "未保存配置，已返回 Agent。", S?.configured ? "success" : "");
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
$("fieldUser").addEventListener("input", () => { userError(""); renderSummary(); });
$("fieldAccountPassword").addEventListener("input", () => accountError(""));
$("fieldConfirmPassword").addEventListener("input", () => accountError(""));
$("accountMode").querySelectorAll("button").forEach(button => button.addEventListener("click", () => {
  ACCOUNT_MODE = button.dataset.value;
  $("fieldAccountPassword").value = "";
  $("fieldConfirmPassword").value = "";
  userError("");
  renderAccountMode();
}));
$("fieldKey").addEventListener("input", renderSummary);
$("applyBtn").addEventListener("click", apply);
$("profileSelect").addEventListener("change", e => switchProfile(e.target.value));
$("addProfile").addEventListener("click", () => {
  $("newProfile").hidden = !$("newProfile").hidden;
  if (!$("newProfile").hidden) $("newProfileName").focus();
});
$("openProfile").addEventListener("click", () => {
  const name = $("newProfileName").value.trim();
  if (name === S.profile || (S.profiles || []).some(p => p.profile === name)) {
    showMsg("连接名称已存在，请直接从列表切换。", "error");
  } else void switchProfile(name);
});
$("closeBtn").addEventListener("click", closeWindow);
if (PERSISTENT) setInterval(() => { if (!document.hidden) void refreshConnection(); }, 30000);
(async () => {
  try {
    const profile = new URLSearchParams(window.location.search).get("profile");
    const res = await api(profile ? "state?profile=" + encodeURIComponent(profile) : "state");
    S = res; hydrate();
  } catch (e) {
    $("startupError").hidden = false;
    $("startupError").textContent = PERSISTENT ? "请在终端运行 te ui，以打开这台电脑的设置。" : "无法读取本机配置：" + e.message;
  }
})();
</script>
</body>
</html>
"""

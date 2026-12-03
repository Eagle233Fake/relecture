const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    if (r.status === 401) loadSession();
    throw new Error(msg);
  }
  return r.json();
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 3000);
}

const fmtTs = (s) => {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return (h ? h + ":" : "") + String(m).padStart(2, "0") + ":" + String(sec).padStart(2, "0");
};
const fmtDate = (s) => (s ? s.slice(5, 16) : "");

// ---------- session ----------

let session = { logged_in: false, logging_in: false };

async function loadSession() {
  session = await api("/session");
  const el = $("#session");
  $("#sync").hidden = !session.logged_in;
  if (session.logged_in) {
    el.innerHTML = `已登录 <a href="#" id="logout">退出</a>`;
    $("#logout").onclick = async (e) => {
      e.preventDefault();
      await api("/logout", { method: "POST" });
      loadSession();
    };
  } else if (session.logging_in) {
    el.textContent = "等待登录…";
    setTimeout(loadSession, 2000);
  } else {
    el.innerHTML = `<button id="login">登录</button>`;
    $("#login").onclick = async () => {
      await api("/login", { method: "POST" });
      loadSession();
    };
  }
  if (session.logged_in && !loadSession.wasIn) {
    loadSession.wasIn = true;
    if (!courses.length) syncCourses();
  }
}

async function syncCourses() {
  const btn = $("#sync");
  btn.disabled = true;
  btn.textContent = "同步中…";
  try {
    const r = await api("/sync", { method: "POST" });
    await loadCourses();
    toast(`已同步 ${r.courses} 门课`);
    route();
  } catch (e) {
    toast(e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "同步课程";
  }
}
$("#sync").onclick = syncCourses;

// ---------- courses ----------

let courses = [];

async function loadCourses() {
  courses = await api("/courses");
  renderCourses();
}

function renderCourses(activeId) {
  $("#courses").innerHTML = courses.length
    ? courses
        .map(
          (c) => `<a class="course ${c.id === activeId ? "active" : ""}" href="#/course/${c.id}">
            ${esc(c.name)}<small>${esc(c.teachers)} · ${c.transcribed || 0}/${c.lessons}</small></a>`
        )
        .join("")
    : "";
}

// ---------- views ----------

const STATUS = {
  new: "",
  queued: "排队中",
  audio: "下载音频",
  transcribing: "转写中",
  done: "已完成",
  error: "失败",
};

function statusCell(l) {
  if (l.status === "error") return `<span class="status-error" title="${esc(l.error)}">失败：${esc(l.error)}</span>`;
  if (l.status === "done") return `<span class="status-done">已完成</span>`;
  if (["queued", "audio", "transcribing"].includes(l.status)) {
    const pct = l.progress != null && l.status !== "queued" ? ` ${Math.round(l.progress * 100)}%` : "";
    return `<span class="status-run">${STATUS[l.status]}${pct}</span>`;
  }
  return l.has_video ? "" : `<span class="sub">无回放</span>`;
}

let pollTimer;

async function viewCourse(id) {
  renderCourses(id);
  const course = courses.find((c) => c.id === id);
  const lessons = await api(`/courses/${id}/lessons`);
  const ready = lessons.filter((l) => l.has_video && ["new", "error"].includes(l.status));
  $("#main").innerHTML = `
    <h1>${esc(course?.name || "")}</h1>
    <p class="sub">${esc(course?.teachers || "")}</p>
    <div class="toolbar">
      <button id="all" class="ghost" ${ready.length ? "" : "disabled"}>全部转写（${ready.length}）</button>
    </div>
    <table>
      <thead><tr><th></th><th>时间</th><th>状态</th><th></th></tr></thead>
      <tbody>${lessons
        .map(
          (l, i) => `<tr class="row">
            <td class="num">${i + 1}</td>
            <td>${l.week ? `第 ${l.week} 周 · ` : ""}${fmtDate(l.begin_time)}</td>
            <td>${statusCell(l)}</td>
            <td class="act">${
              l.status === "done"
                ? `<a href="#/lesson/${l.id}"><button class="ghost">查看</button></a>`
                : l.has_video && ["new", "error"].includes(l.status)
                ? `<button class="ghost" data-go="${l.id}">${l.status === "error" ? "重试" : "转写"}</button>`
                : ""
            }</td></tr>`
        )
        .join("")}</tbody>
    </table>`;
  $("#main").querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => queue([+b.dataset.go], id)));
  $("#all").onclick = () => queue(ready.map((l) => l.id), id);

  clearTimeout(pollTimer);
  if (lessons.some((l) => ["queued", "audio", "transcribing"].includes(l.status))) {
    pollTimer = setTimeout(() => location.hash === `#/course/${id}` && viewCourse(id), 2000);
  } else {
    loadCourses().then(() => renderCourses(id));
  }
}

async function queue(ids, courseId) {
  await api("/transcribe", { method: "POST", body: { ids } });
  viewCourse(courseId);
}

async function viewLesson(id, tab = "text") {
  const l = await api(`/lessons/${id}`);
  renderCourses(l.course_id);
  const segs = l.transcript || [];
  const slides = l.slides || [];
  const body =
    tab === "slides"
      ? slides.length
        ? slides
            .map(
              (s) => `<div class="slide"><a href="${esc(s.image)}" target="_blank" rel="noreferrer"><img loading="lazy" src="${esc(s.image)}" alt=""></a>
                <div><time class="sub">${fmtTs(s.t)}</time><p>${esc(s.text)}</p></div></div>`
            )
            .join("")
        : `<p class="empty">这节课没有幻灯片</p>`
      : segs.map((s) => `<div class="seg"><time>${fmtTs(s.start)}</time><div>${esc(s.text)}</div></div>`).join("");
  $("#main").innerHTML = `
    <h1>${esc(l.course_name)}</h1>
    <p class="sub">${l.week ? `第 ${l.week} 周 · ` : ""}${esc(fmtDate(l.begin_time))} · <a href="/api/lessons/${id}/transcript.txt" download="${esc(l.course_name)}-${esc((l.begin_time || "").slice(0, 10))}.txt">下载文字稿</a></p>
    <div class="tabs">
      <a href="#/lesson/${id}" class="${tab === "text" ? "on" : ""}">文字稿</a>
      <a href="#/lesson/${id}/slides" class="${tab === "slides" ? "on" : ""}">幻灯片 ${slides.length || ""}</a>
    </div>
    ${body}`;
}

async function viewSettings() {
  renderCourses();
  const s = await api("/settings");
  const keyPh = (has) => (has ? "已保存" : "");
  $("#main").innerHTML = `
    <h1>设置</h1>
    <form class="settings" id="f">
      <section>
        <h2>转写</h2>
        <div class="field"><label>方式</label>
          <div class="radio">
            <label><input type="radio" name="asr.mode" value="local" ${s.asr.mode === "local" ? "checked" : ""}>本机 Whisper</label>
            <label><input type="radio" name="asr.mode" value="api" ${s.asr.mode === "api" ? "checked" : ""}>在线接口</label>
          </div></div>
        <div data-asr="local">
          <div class="field"><label>模型</label><input name="asr.local_model" value="${esc(s.asr.local_model)}"></div>
        </div>
        <div data-asr="api">
          <div class="field"><label>Base URL</label><input name="asr.base_url" value="${esc(s.asr.base_url)}" placeholder="https://api.openai.com/v1"></div>
          <div class="field"><label>API Key</label><input name="asr.api_key" type="password" autocomplete="off" placeholder="${keyPh(s.asr.has_key)}"></div>
          <div class="field"><label>模型</label><input name="asr.model" value="${esc(s.asr.model)}"></div>
        </div>
      </section>
      <section>
        <h2>大模型</h2>
        <div class="field"><label>服务</label>
          <select id="preset">
            <option value="https://chat.ecnu.edu.cn/open/api/v1|ecnu-plus">ChatECNU</option>
            <option value="https://api.openai.com/v1|gpt-4o-mini">OpenAI</option>
            <option value="https://api.deepseek.com/v1|deepseek-chat">DeepSeek</option>
            <option value="">自定义</option>
          </select></div>
        <div class="field"><label>Base URL</label><input name="llm.base_url" value="${esc(s.llm.base_url)}"></div>
        <div class="field"><label>API Key</label><input name="llm.api_key" type="password" autocomplete="off" placeholder="${keyPh(s.llm.has_key)}"></div>
        <div class="field"><label>模型</label><input name="llm.model" value="${esc(s.llm.model)}"></div>
        <div class="field"><span></span><div><button type="button" class="ghost" id="test">测试连接</button></div></div>
      </section>
      <button type="submit">保存</button>
    </form>`;

  const f = $("#f");
  const syncAsr = () => {
    const mode = f.querySelector('[name="asr.mode"]:checked').value;
    f.querySelectorAll("[data-asr]").forEach((el) => (el.hidden = el.dataset.asr !== mode));
  };
  f.querySelectorAll('[name="asr.mode"]').forEach((r) => (r.onchange = syncAsr));
  syncAsr();

  const preset = $("#preset");
  const matchPreset = () => {
    const cur = f["llm.base_url"].value;
    const opt = [...preset.options].find((o) => o.value && o.value.split("|")[0] === cur);
    preset.value = opt ? opt.value : "";
  };
  matchPreset();
  preset.onchange = () => {
    if (!preset.value) return;
    const [url, model] = preset.value.split("|");
    f["llm.base_url"].value = url;
    f["llm.model"].value = model;
  };
  f["llm.base_url"].oninput = matchPreset;

  const collect = () => {
    const out = { asr: {}, llm: {} };
    new FormData(f).forEach((v, k) => {
      const [sec, key] = k.split(".");
      out[sec][key] = v;
    });
    return out;
  };
  f.onsubmit = async (e) => {
    e.preventDefault();
    await api("/settings", { method: "PUT", body: collect() });
    toast("已保存");
    viewSettings();
  };
  $("#test").onclick = async () => {
    const b = $("#test");
    b.disabled = true;
    try {
      await api("/settings", { method: "PUT", body: collect() });
      await api("/settings/test-llm", { method: "POST" });
      toast("连接正常");
    } catch (e) {
      toast(e.message);
    } finally {
      b.disabled = false;
    }
  };
}

function viewHome() {
  renderCourses();
  if (!session.logged_in && !courses.length) {
    $("#main").innerHTML = `<p class="empty">登录学校账号后同步课程。</p>`;
  } else if (!courses.length) {
    $("#main").innerHTML = `<p class="empty">还没有课程。</p>`;
  } else {
    location.hash = `#/course/${courses[0].id}`;
  }
}

function route() {
  clearTimeout(pollTimer);
  const h = location.hash.slice(1) || "/";
  let m;
  const fail = (e) => ($("#main").innerHTML = `<p class="empty status-error">${esc(e.message)}</p>`);
  if ((m = h.match(/^\/course\/(\d+)$/))) viewCourse(+m[1]).catch(fail);
  else if ((m = h.match(/^\/lesson\/(\d+)(\/slides)?$/))) viewLesson(+m[1], m[2] ? "slides" : "text").catch(fail);
  else if (h === "/settings") viewSettings().catch(fail);
  else viewHome();
}

window.addEventListener("hashchange", route);
(async () => {
  await loadCourses();
  await loadSession();
  route();
})();

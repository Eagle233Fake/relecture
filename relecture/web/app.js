// In the desktop app the page's top bar is the window's title bar (relecture/titlebar.py).
if (new URLSearchParams(location.search).has("mac")) document.documentElement.classList.add("mac-window");

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    // Plain objects go as JSON; strings and file bytes as they are.
    body: opts.body && Object.getPrototypeOf(opts.body) === Object.prototype ? JSON.stringify(opts.body) : opts.body,
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    if (r.status === 401) loadSession();
    throw new Error(msg);
  }
  return r.json();
}

mdui.setColorScheme("#2E5E4E");

const toast = (message) => mdui.snackbar({ message, placement: "bottom", closeOnOutsideClick: true });

const fmtTs = (s) => {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return (h ? h + ":" : "") + String(m).padStart(2, "0") + ":" + String(sec).padStart(2, "0");
};
const fmtDate = (s) => (s ? s.slice(5, 16) : "");

// ---------- session ----------

let session = { logged_in: false, logging_in: false };

async function loadSession() {
  clearTimeout(loadSession.timer);
  const el = $("#session");
  try {
    session = await api("/session");
  } catch {
    session = { logged_in: false, logging_in: false, offline: true };
  }
  $("#sync").hidden = !session.logged_in;
  if (session.logged_in) {
    el.innerHTML = `<mdui-button variant="text" id="logout">退出登录</mdui-button>`;
    $("#logout").onclick = async () => {
      await api("/logout", { method: "POST" });
      loadSession();
    };
  } else if (session.logging_in) {
    el.textContent = "等待登录…";
    loadSession.timer = setTimeout(loadSession, 2000);
  } else if (session.offline) {
    el.innerHTML = `连不上课程平台 <mdui-button variant="text" id="retry">重试</mdui-button>`;
    $("#retry").onclick = loadSession;
    loadSession.timer = setTimeout(loadSession, 15000);
  } else {
    el.innerHTML = `<mdui-button id="login">登录</mdui-button>`;
    $("#login").onclick = async () => {
      await api("/login", { method: "POST" });
      loadSession();
    };
  }
  if (session.logged_in && !loadSession.wasIn) {
    loadSession.wasIn = true;
    if (!termCourses().length) syncCourses();
  }
}

// Header: how many lectures are left to transcribe and roughly how long that takes.
async function loadQueue() {
  let q = { lessons: 0 };
  try {
    q = await api("/queue");
  } catch {}
  const el = $("#queue");
  el.hidden = !q.lessons;
  if (q.lessons) el.textContent = `还有 ${q.lessons} 节待转写，${fmtLeft(q.seconds)}`;
  setTimeout(loadQueue, q.lessons ? 5000 : 15000);
}

let syncing = false;
// Past terms synced with nothing to show: "none" (no classes in the timetable) or "deleted"
// (the platform has deleted every recording).
const emptyTerms = new Map();

async function syncCourses() {
  const btn = $("#sync");
  btn.loading = syncing = true;
  if (!termCourses().length) route();
  try {
    const r = await api("/sync", { method: "POST", body: JSON.stringify(term ? { term } : {}) });
    if (!r.courses) emptyTerms.set(r.term, r.listed ? "deleted" : "none");
    await loadCourses();
    loadTerms();
    toast(`已同步 ${r.courses} 门课`);
  } catch (e) {
    toast(e.message);
  } finally {
    btn.loading = syncing = false;
    route();
  }
}
$("#sync").onclick = syncCourses;

// ---------- courses ----------

let courses = [];

async function loadCourses() {
  courses = await api("/courses");
  if (!term && courses.length) term = courses.map((c) => c.term || "").sort().at(-1);
  renderCourses();
}

// ---------- terms ----------

let terms = [];
let term = localStorage.getItem("term") || "";

function termCourses() {
  return courses.filter((c) => !term || c.term === term);
}

async function loadTerms() {
  try {
    terms = await api("/terms");
  } catch {
    return;
  }
  const current = terms.find((t) => t.current)?.code;
  if (!terms.some((t) => t.code === term) || (!localStorage.getItem("term") && current)) {
    term = current || terms[0]?.code || term;
  }
  renderTerms();
  renderCourses();
}

function renderTerms() {
  const sel = $("#term");
  sel.hidden = terms.length < 2;
  sel.innerHTML = terms.map((t) => `<mdui-menu-item value="${esc(t.code)}">${esc(t.name)}</mdui-menu-item>`).join("");
  sel.value = term;
}

$("#term").addEventListener("change", (e) => {
  const code = e.target.value;
  if (!code) return (e.target.value = term); // picking the chosen term again clears the select
  if (code === term) return;
  term = code;
  localStorage.setItem("term", code);
  renderCourses();
  const mine = termCourses();
  if (mine.length) location.hash = `#/course/${mine[0].id}`;
  else {
    location.hash = "#/";
    if (session.logged_in && !emptyTerms.has(code)) syncCourses();
  }
});

function renderCourses(activeId) {
  const active = courses.find((c) => c.id === activeId);
  if (active?.term && active.term !== term) {
    term = active.term; // opened from a link into another term
    $("#term").value = term;
  }
  $("#courses").innerHTML = termCourses()
    .map(
      (c) => `<mdui-list-item rounded href="#/course/${c.id}" ${c.id === activeId ? "active" : ""}
        headline="${esc(c.name)}" description="${esc(c.teachers)}">
        <span slot="end-icon" class="fresh">${c.fresh ? `<mdui-badge title="有 ${c.fresh} 节新获取的课还没看"></mdui-badge>` : ""}<span class="count" title="已获取的课 / 全部课">${c.classes_done}/${c.classes}</span></span></mdui-list-item>`
    )
    .join("");
  renderTermFetch();
}

// "获取这学期全部": every course of the chosen term, as "全部获取" does for one course.
function renderTermFetch() {
  const n = termCourses().reduce((sum, c) => sum + c.to_get, 0);
  const btn = $("#term-fetch");
  btn.hidden = !n || termCourses().length < 2;
  btn.textContent = `获取这学期全部（${n} 节）`;
  btn.onclick = async () => {
    if (!(await confirmBox(`把这学期 ${n} 节还没获取的课排进队列？没有线上文字稿的要在本机转写，每节约 6 到 11 分钟。`, "获取"))) return;
    try {
      const r = await api(`/terms/${encodeURIComponent(term)}/fetch`, { method: "POST" });
      toast(`已排进队列 ${r.queued} 节`);
    } catch (e) {
      toast(e.message);
    }
    await loadCourses();
    route();
  };
}

// ---------- views ----------

const STATUS = {
  new: "",
  queued: "排队中",
  audio: "下载音频",
  downloaded: "等待转写",
  model: "下载语音模型",
  transcribing: "转写中",
  done: "已完成",
  error: "失败",
};

// "约 8 分钟", "约 1 小时 20 分钟"
function fmtLeft(sec) {
  const m = Math.max(1, Math.round(sec / 60));
  if (m < 60) return `约 ${m} 分钟`;
  return `约 ${Math.floor(m / 60)} 小时${m % 60 ? ` ${m % 60} 分钟` : ""}`;
}

const RUNNING = ["queued", "login", "audio", "downloaded", "model", "transcribing"];

function doneLabel(l) {
  if (l.source === "platform") return "平台已转写";
  if (l.span_end == null) return "本机已转写";
  return l.span_start > 0 ? "本机已转写（只含上课时间）" : "本机已转写（不含下课后）";
}

const AI_BUSY = ["queued", "polishing", "summarizing", "digesting"];

function aiNote(l) {
  if (l.ai_status === "queued") return `<span class="sub">，等待整理</span>`;
  if (l.ai_status === "polishing") return `<span class="sub">，正在润色</span>`;
  if (l.ai_status === "summarizing") return `<span class="sub">，正在生成概要</span>`;
  if (l.ai_status === "digesting") return `<span class="sub">，正在提取课程事项</span>`;
  if (l.ai_status === "error") return `<span class="state-error">，整理失败</span>`;
  if (l.has_points) return `<span class="sub">，已整理</span>`;
  return l.has_polished ? `<span class="sub">，已润色</span>` : "";
}

function statusCell(l) {
  if (l.status === "error") return `<span class="state-error">${esc(l.error)}</span>`;
  if (l.status === "silent") return `<span class="sub">${esc(l.error || "录像没有声音")}</span>`;
  if (l.status === "done") return `<span class="state-done">${doneLabel(l)}</span>${aiNote(l)}`;
  if (RUNNING.includes(l.status)) {
    if (l.status === "login") return `<span class="state-run">等待登录</span>`;
    const p = ["queued", "downloaded"].includes(l.status) || l.progress == null ? 0 : l.progress;
    const pct = ["queued", "downloaded", "model"].includes(l.status) ? "" : ` ${Math.round(p * 100)}%`;
    const left = l.remaining != null ? `，还剩${fmtLeft(l.remaining)}` : "";
    const bar = l.status === "queued" || l.status === "model" ? `<mdui-linear-progress></mdui-linear-progress>` : `<mdui-linear-progress value="${p}"></mdui-linear-progress>`;
    return `<span class="state-run">${STATUS[l.status]}${pct}${left}${bar}</span>`;
  }
  return l.has_video ? "" : `<span class="sub">没有回放</span>`;
}

// A class: the lessons (45-minute periods) of a course taught back to back on one day.
const fmtWhen = (ls) => {
  const t = ls[0].begin_time || "";
  const end = ls.length > 1 ? `–${(ls[ls.length - 1].end_time || "").slice(11, 16)}` : "";
  const date = t ? `${+t.slice(5, 7)}月${+t.slice(8, 10)}日 ${t.slice(11, 16)}${end}` : "";
  return ls[0].week ? `第 ${ls[0].week} 周，${date}` : date;
};

function byClass(lessons) {
  const out = [];
  for (const l of lessons) {
    const last = out[out.length - 1];
    if (last && last[0].cls === l.cls) last.push(l);
    else out.push([l]);
  }
  return out;
}

// Whisper segments are a few seconds long; group them into readable paragraphs.
function paragraphs(segs) {
  const out = [];
  for (const s of segs) {
    const last = out[out.length - 1];
    if (last && s.start - last.start < 60 && last.text.length < 220 && s.start - last.end < 3) {
      // Whisper rarely ends a short segment with punctuation; join with a comma.
      last.text += (/[，。？！、；：,.?!]$/.test(last.text) ? "" : "，") + s.text;
      last.end = s.end;
    } else {
      out.push({ ...s });
    }
  }
  for (const p of out) if (!/[。？！.?!]$/.test(p.text)) p.text = p.text.replace(/[，,]?$/, "。");
  return out;
}

let pollTimer;
let refreshed = new Set(); // courses whose platform transcripts were re-checked this session

// "获取" gets each period of a class that has no text yet: the platform's transcript when it
// has one, otherwise our own. Switching a period to the other version is done in the class.
const canGet = (l) => l.has_video && !l.has_text && ["new", "error"].includes(l.status);

function actions(ls) {
  if (!ls.some((l) => l.has_video && l.status !== "silent")) return "";
  const shown = ls.find((l) => l.has_text);
  const view = shown ? `<mdui-button variant="tonal" href="#/lesson/${shown.id}">查看</mdui-button>` : "";
  const get = ls.filter(canGet);
  return `${view}<mdui-button variant="${get.length && !shown ? "filled" : "outlined"}" data-go="${get.map((l) => l.id)}" ${get.length ? "" : "disabled"}>获取</mdui-button>`;
}

// One line per period when a class has several and they differ.
function classState(ls) {
  const cells = ls.map((l) => statusCell(l));
  if (new Set(cells).size === 1) return cells[0];
  return cells.map((c, i) => `<div class="part-state"><span class="part">第${i + 1}节</span><span>${c || `<span class="sub">未转写</span>`}</span></div>`).join("");
}

let introChecked = false;
const INTRO_VERSION = 12; // bump when the explainer gains something worth showing again

async function maybeShowIntro() {
  if (introChecked) return;
  introChecked = true;
  const s = await api("/settings");
  if (s.ui?.seen_intro !== INTRO_VERSION) $("#intro").open = true;
}

$("#intro-link").onclick = () => ($("#intro").open = true);
$("#intro-ok").onclick = () => ($("#intro").open = false);
$("#intro").addEventListener("closed", () => {
  api("/settings", { method: "PUT", body: { ui: { seen_intro: INTRO_VERSION } } }).catch(() => {});
});

async function viewCourse(id) {
  renderCourses(id);
  maybeShowIntro().catch(() => {});
  const course = courses.find((c) => c.id === id);
  const [lessons, ov] = await Promise.all([api(`/courses/${id}/lessons`), api(`/courses/${id}/overview`)]);
  const classes = byClass(lessons);
  const ready = lessons.filter(canGet);
  const classes0 = byClass(lessons);
  // Classes with text, none of it still coming in or being organized, and not organized yet.
  const toOrganize = classes0
    .filter((ls) => ls.some((l) => l.has_text) && !ls.some((l) => RUNNING.includes(l.status) || AI_BUSY.includes(l.ai_status)))
    .filter((ls) => ls.some((l) => l.has_text && (!l.has_points || !l.has_polished)))
    .flat();
  // The toolbar counts classes, like the table rows; course items are extracted per class.
  const nClasses = (ls) => new Set(ls.map((l) => l.cls)).size;
  $("#page").innerHTML = `
    <h1>${esc(course?.name || "")}</h1>
    <p class="sub">${esc(course?.teachers || "")}</p>
    <div class="toolbar">
      <mdui-button id="all" ${ready.length ? "" : "disabled"}>全部获取（${nClasses(ready)}）</mdui-button>
      <mdui-button id="org" variant="tonal" ${toOrganize.length ? "" : "disabled"}>整理（${nClasses(toOrganize)}）</mdui-button>
      <mdui-button variant="outlined" href="#/course/${id}/points" ${lessons.some((l) => l.has_points) ? "" : "disabled"}>课程事项汇总</mdui-button>
      <mdui-button id="ov" variant="outlined" ${ov.ready && ov.status !== "busy" ? "" : "disabled"}>${ov.overview ? "重新生成课程概况" : "生成课程概况"}</mdui-button>
      <label class="check" title="不转下课后多录的几分钟，以及当天第一节课前的几分钟。">只转写上课时间<mdui-switch id="trim" ${course?.trim ? "checked" : ""}></mdui-switch></label>
    </div>
    ${lessons.some((l) => l.status === "login") ? `<mdui-card variant="filled" class="notice"><span>ECNU 登录已过期，登录后接着获取。</span><mdui-button variant="text" id="relogin">登录</mdui-button></mdui-card>` : ""}
    <mdui-card variant="filled" class="notice" id="redo" hidden></mdui-card>
    ${overviewBlock(ov)}
    <mdui-card variant="outlined" class="classes"><mdui-list>${classes
      .map(
        (ls, i) => `<mdui-list-item nonclickable>
          <span slot="icon" class="num">${i + 1}</span>
          <span class="when">${fmtWhen(ls)}${ls.some((l) => l.fresh && l.status === "done") ? `<mdui-badge class="new">新</mdui-badge>` : ""}</span>
          <div slot="description" class="state">${classState(ls)}</div>
          <span slot="end-icon" class="act">${actions(ls)}</span></mdui-list-item>`
      )
      .join("<mdui-divider></mdui-divider>")}</mdui-list></mdui-card>`;
  $("#main").querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => queue(b.dataset.go.split(",").map(Number), id)));
  $("#all").onclick = () => queue(ready.map((l) => l.id), id);
  if ($("#relogin")) {
    $("#relogin").disabled = session.logging_in;
    $("#relogin").onclick = async () => {
      await api("/login", { method: "POST" });
      loadSession();
      viewCourse(id);
    };
  }
  $("#ov").onclick = async () => {
    await api(`/courses/${id}/overview`, { method: "POST" });
    viewCourse(id);
  };
  $("#org").onclick = async () => {
    await api("/organize", { method: "POST", body: { ids: toOrganize.map((l) => l.id) } });
    viewCourse(id);
  };
  $("#trim").addEventListener("change", async (e) => {
    const trim = e.target.checked;
    await api(`/courses/${id}`, { method: "PUT", body: { trim } });
    if (course) course.trim = trim;
    // Lessons we transcribed the other way (or before the span was recorded).
    const stale = lessons.filter((l) => l.status === "done" && l.source === "local" && (l.span_end != null) !== trim);
    const bar = $("#redo");
    if (!stale.length) return (bar.hidden = true);
    bar.hidden = false;
    bar.innerHTML = `<span>${stale.length} 节课是按之前的设置转写的，要重新转写吗？</span>
      <mdui-button variant="text" id="redo-no">不用</mdui-button><mdui-button variant="text" id="redo-yes">重新转写</mdui-button>`;
    $("#redo-yes").onclick = async () => {
      await api("/transcribe", { method: "POST", body: { ids: stale.map((l) => l.id), local: true } });
      viewCourse(id);
    };
    $("#redo-no").onclick = () => (bar.hidden = true);
  });

  if (!refreshed.has(id) && session.logged_in) {
    refreshed.add(id);
    api(`/courses/${id}/refresh`, { method: "POST" })
      .then((r) => r.changed && location.hash === `#/course/${id}` && viewCourse(id))
      .catch(() => {});
  }

  clearTimeout(pollTimer);
  if (session.logged_in && lessons.some((l) => l.status === "login")) loadSession();
  if (ov.status === "busy" || lessons.some((l) => RUNNING.includes(l.status) || AI_BUSY.includes(l.ai_status))) {
    pollTimer = setTimeout(() => location.hash === `#/course/${id}` && viewCourse(id), 2000);
  } else {
    loadCourses().then(() => renderCourses(id));
  }
}

const OVERVIEW = [["grading", "成绩构成"], ["regular", "平时分"], ["exam", "考试"], ["attendance", "考勤"],
  ["interaction", "课堂互动"], ["homework", "作业"], ["habits", "老师的要求和习惯"]];

function overviewBlock(ov) {
  let note = "";
  if (ov.status === "busy") note = `<p class="sub">正在生成课程概况…</p>`;
  else if (ov.status === "error") note = `<p class="state-error">生成课程概况失败：${esc(ov.error || "")}</p>`;
  else if (ov.stale) note = `<mdui-card variant="filled" class="notice"><span>${ov.missing ? `有 ${ov.missing} 次课还没整理，` : "课程事项有变化，"}课程概况可能过时了。</span></mdui-card>`;
  if (!ov.overview) return note;
  const ref = (r) => `<a href="#/lesson/${r.lesson}?t=${Math.floor(r.start)}"><time>${fmtDay(r)} ${fmtTs(r.start)}</time></a>`;
  return `<mdui-card variant="outlined" class="course-overview"><mdui-collapse accordion value="ov">
    <mdui-collapse-item value="ov"><div slot="header" class="ov-head">课程概况</div>
    <div class="ov-body">${note}<dl>${OVERVIEW.map(([k, title]) => `
    <dt>${title}</dt><dd>${(ov.overview[k] || []).length
      ? `<ul>${ov.overview[k].map((it) => `<li>${esc(it.text)} ${it.refs.map(ref).join(" ")}</li>`).join("")}</ul>`
      : `<span class="sub">没有提到</span>`}</dd>`).join("")}</dl></div></mdui-collapse-item></mdui-collapse></mdui-card>`;
}

const confirmBox = (description, confirmText) =>
  mdui.confirm({ description, confirmText, cancelText: "取消", closeOnEsc: true, closeOnOverlayClick: true }).then(() => true, () => false);

// What switching a period to the other version will do, said before it happens.
function switchText(l, to, auto) {
  const rest = auto ? "，这次课的课程事项和概括会重新生成。" : "。点“整理”可以重新生成这次课的课程事项和概括。";
  if (to === "local" && !l.has_local) {
    const then = auto ? "转写完会自动润色、写概要，再重新生成这次课的课程事项和概括。" : "转写完点“整理”，润色、写概要并提取课程事项。";
    return [`这一节还没有本机转写，要先转写，需要几分钟。${then}`, "开始转写"];
  }
  const which = to === "platform" ? "线上文字稿和平台的概要" : "本机转写的文字稿和概要";
  const what = auto ? `这一节显示润色后的${which}，还没润色的会先润色` : `这一节显示${which}`;
  return [`切换后，${what}${rest}`, "切换"];
}

async function queue(ids, courseId) {
  await api("/transcribe", { method: "POST", body: { ids } });
  viewCourse(courseId);
}

// Show the polished transcript when there is one, unless the reader switched to the original.
let showOriginal = false;

const partName = (l, i) => `第${i + 1}节 ${(l.begin_time || "").slice(11, 16)}`;

// A recording runs about 55 minutes but the next period starts 50 minutes later, and its
// recording begins with the same last minutes. With the next period here, they are shown
// there only: `cut` is where this period's own part ends, in seconds.
const secs = (t) => Date.parse((t || "").replace(" ", "T")) / 1000;

// One period's text, with slides beside the paragraphs and summary sections as headings.
function partBody(l, original, cut = Infinity) {
  const own = (x) => x < cut;
  const paras = paragraphs(((original || !l.polished ? l.transcript : l.polished) || []).filter((s) => own(s.start)));
  const slides = [...(l.slides || [])].filter((x) => own(x.t)).sort((a, b) => a.t - b.t);
  const sections = [...(l.summary?.sections || [])].filter((x) => own(x.start)).sort((a, b) => a.start - b.start);
  const pin = (s) => `<a class="pin" href="${esc(s.image)}" target="_blank" rel="noreferrer">
      <img loading="lazy" src="${esc(s.image)}" alt="${esc(s.text.slice(0, 80))}"><time>${fmtTs(s.t)}</time></a>`;
  let body = "", si = 0, ci = 0;
  paras.forEach((p, i) => {
    let pins = "";
    const until = i === paras.length - 1 ? Infinity : paras[i + 1].start;
    while (si < slides.length && slides[si].t < until) pins += pin(slides[si++]);
    while (ci < sections.length && sections[ci].start < until) {
      const sec = sections[ci++];
      body += `<section class="chapter"><h2><time>${fmtTs(sec.start)}</time>${esc(sec.title)}</h2><p>${esc(sec.content)}</p></section>`;
    }
    body += `<div class="row" data-l="${l.id}" data-t="${p.start}"><div class="para"><time>${fmtTs(p.start)}</time><p>${esc(p.text)}</p></div><div class="pins">${pins}</div></div>`;
  });
  return body;
}

// The version switch for one period: 线上 (the platform's transcript) or 本机 (our own).
function versionSwitch(l) {
  if (!l.has_video) return "";
  const fetching = RUNNING.includes(l.status);
  const busy = fetching || AI_BUSY.includes(l.ai_status);
  const btn = (src, label, ok) => `<mdui-segmented-button value="${src}" ${ok && !busy ? "" : "disabled"}>${label}</mdui-segmented-button>`;
  const note = fetching ? `<span class="sub">${statusCell(l).replace(/<[^>]+>/g, "")}</span>` : "";
  const cur = l.transcript ? l.source : "";
  return `<span class="versions"><mdui-segmented-button-group selects="single" data-use="${l.id}" value="${cur}">${btn("platform", "线上", l.platform_text)}${btn("local", "本机", true)}</mdui-segmented-button-group>${note}</span>`;
}

const versionName = (l) => `${l.source === "platform" ? "线上文字稿" : "本机转写"}${l.polished ? "，已润色" : ""}`;

async function viewLesson(id, jumpTo = null) {
  const [ls, s] = await Promise.all([api(`/lessons/${id}/class`), api("/settings")]);
  showOriginal = !!s.ui?.original;
  const auto = s.llm?.auto !== false;
  const l0 = ls[0];
  renderCourses(l0.course_id);
  // Opening the class marked its new lessons seen: drop the course's dot.
  if (courses.find((c) => c.id === l0.course_id)?.fresh) loadCourses().then(() => renderCourses(l0.course_id));
  const done = ls.filter((l) => l.transcript);
  const anyPolished = done.some((l) => l.polished);
  const original = showOriginal || !anyPolished;
  const several = ls.length > 1;
  let body = "";
  ls.forEach((l, i) => {
    const ready = done.includes(l);
    if (several) {
      body += `<h2 class="part-head" data-part="${l.id}">${partName(l, i)}<span class="sub">${ready ? versionName(l) : "没有文字稿"}</span>${versionSwitch(l)}</h2>`;
      if (ready && l.summary?.overview) body += `<p class="overview">${esc(l.summary.overview)}</p>`;
    }
    if (ready) {
      const next = done[done.indexOf(l) + 1];
      body += partBody(l, original, next ? secs(next.begin_time) - secs(l.begin_time) || Infinity : Infinity);
    }
  });
  const points = done.some((l) => l.points)
    ? done.flatMap((l) => (l.points || []).map((p) => ({ ...p, l, label: several ? `第${ls.indexOf(l) + 1}节 ` : "" })))
    : null;
  const file = `${l0.course_name}-${(l0.begin_time || "").slice(0, 10)}.txt`;
  const busy = ls.some((l) => AI_BUSY.includes(l.ai_status));
  const fetching = ls.some((l) => RUNNING.includes(l.status));
  const organized = done.length && done.every((l) => l.points && l.polished) && (!several || done[0].class_summary);
  const orgLabel = busy ? "正在整理…" : organized ? "重新整理" : "整理";
  const toggle = anyPolished
    ? `<mdui-segmented-button-group selects="single" id="original" value="${original ? "1" : "0"}"><mdui-segmented-button value="0">润色后</mdui-segmented-button><mdui-segmented-button value="1">原始</mdui-segmented-button></mdui-segmented-button-group>`
    : "";
  const failed = ls.find((l) => l.ai_status === "error");
  const overview = several ? done[0]?.class_summary?.overview : l0.summary?.overview;
  const sub = several ? fmtWhen(ls) : `${fmtWhen(ls)}${l0.transcript ? `，${versionName(l0)}` : ""}`;
  const ids = done.map((l) => l.id);
  $("#page").innerHTML = `
    <div class="reader">
      <div class="head">
        <h1>${esc(l0.course_name)}</h1>
        <p class="sub">${sub}${several ? "" : versionSwitch(l0)}</p>
        ${overview ? `<p class="overview">${esc(overview)}</p>` : ""}
        <div class="toolbar"><mdui-button variant="outlined" href="/api/lessons/${l0.id}/transcript.txt${original ? "?original=1" : ""}" download="${esc(file)}">下载文字稿</mdui-button>
          <mdui-button variant="tonal" id="org" ${busy || fetching || !ids.length ? "disabled" : ""}>${orgLabel}</mdui-button>
          ${ls.some((l) => l.slides?.length) ? `<mdui-button variant="outlined" href="#/lesson/${l0.id}/slides">课件</mdui-button>` : ""}${toggle}</div>
        ${failed ? `<p class="state-error">整理失败：${esc(failed.ai_error)}${/Key/.test(failed.ai_error || "") ? ` <a href="#/settings">去设置</a>` : ""}</p>` : ""}
        ${points ? pointsBlock(points) : ""}
      </div>
      ${body}
    </div>`;
  $("#org").onclick = async () => {
    if (organized && !(await confirmBox("重新生成这次课的概要、课程事项和概括，润色过的文字稿不变。", "重新整理"))) return;
    await api("/organize", { method: "POST", body: { ids, redo: !!organized } });
    viewLesson(id);
  };
  $("#main").querySelectorAll("[data-use]").forEach((g) => g.addEventListener("change", async () => {
    const l = ls.find((x) => x.id === +g.dataset.use);
    const was = l.transcript ? l.source : "";
    const to = g.value;
    if (!to || to === was) return (g.value = was);
    const [text, ok] = switchText(l, to, auto);
    if (!(await confirmBox(text, ok))) return (g.value = was);
    try {
      await api(`/lessons/${l.id}/use`, { method: "POST", body: { source: to } });
    } catch (e) {
      toast(e.message);
    }
    viewLesson(id);
  }));
  $("#original")?.addEventListener("change", async (e) => {
    if (!e.target.value) return (e.target.value = original ? "1" : "0");
    const want = e.target.value === "1";
    if (want === original) return;
    // Keep the paragraph at the top of the screen in view: the two texts differ in length.
    const rowsBefore = [...$("#main").querySelectorAll(".row[data-t]")];
    const top = rowsBefore[0]?.getBoundingClientRect().top < 0 ? rowsBefore.find((r) => r.getBoundingClientRect().bottom > 0) : null;
    await api("/settings", { method: "PUT", body: { ui: { original: want } } });
    await viewLesson(id);
    if (top) jump(+top.dataset.l, +top.dataset.t, false);
  });
  $("#main").querySelectorAll("[data-jump]").forEach((a) => (a.onclick = (e) => {
    e.preventDefault();
    jump(+a.dataset.l, +a.dataset.jump);
  }));
  if (jumpTo != null) jump(id, jumpTo);
  else if (id !== l0.id) $(`[data-part="${id}"]`)?.scrollIntoView({ block: "start" });
  clearTimeout(pollTimer);
  if (busy || fetching) pollTimer = setTimeout(() => location.hash.startsWith(`#/lesson/${id}`) && viewLesson(id), 3000);
}

// Scroll to the paragraph of lesson `lid` being spoken at `t` seconds and flash it.
function jump(lid, t, flash = true) {
  const rows = [...$("#main").querySelectorAll(`.row[data-l="${lid}"]`)];
  const row = rows.filter((r) => +r.dataset.t <= t + 1).pop() || rows[0];
  if (!row) return;
  // A row can be taller than the screen when many slides sit beside it, so align its top.
  row.scrollIntoView({ block: "start" });
  if (!flash) return;
  row.classList.remove("flash");
  void row.offsetWidth;
  row.classList.add("flash");
}

// Every slide of a class once, in the order it first came up; each opens the text at that moment.
async function viewSlides(id) {
  const ls = await api(`/lessons/${id}/class`);
  const l0 = ls[0];
  renderCourses(l0.course_id);
  const head = `<h1>${esc(l0.course_name)}</h1><p class="sub">${fmtWhen(ls)}</p>`;
  $("#page").innerHTML = `${head}<p class="sub">正在下载课件截图…</p><mdui-linear-progress></mdui-linear-progress>`;
  const items = await api(`/lessons/${id}/slides`);
  if (!location.hash.startsWith(`#/lesson/${id}/slides`)) return;
  const file = `${l0.course_name}-${(l0.begin_time || "").slice(0, 10)}-课件.pdf`;
  const several = ls.length > 1;
  $("#page").innerHTML = `${head}
    <div class="toolbar">
      <mdui-button variant="outlined" href="#/lesson/${l0.id}">返回文字稿</mdui-button>
      <mdui-button href="/api/lessons/${l0.id}/slides.pdf" download="${esc(file)}" ${items.length ? "" : "disabled"}>下载 PDF（${items.length} 页）</mdui-button>
    </div>
    ${items.length ? `<div class="gallery">${items.map((s) => `
      <mdui-card variant="outlined" clickable href="#/lesson/${s.lesson}?t=${Math.floor(s.t)}">
        <img loading="lazy" src="${s.image}" alt="${esc(s.text.slice(0, 80))}">
        <time>${several ? `第${s.part + 1}节 ` : ""}${fmtTs(s.t)}</time></mdui-card>`).join("")}</div>`
      : `<p class="empty">平台没有给这次课生成课件截图。</p>`}`;
}

const fmtDay = (l) => {
  const t = l.begin_time || "";
  return t ? `${+t.slice(5, 7)}月${+t.slice(8, 10)}日` : "";
};

const KIND_ORDER = ["作业", "考试", "考勤", "互动", "通知"];
const KINDS = [["考勤", "考勤点名"], ["互动", "课堂互动"], ["作业", "作业要求"], ["考试", "考试"], ["通知", "课程通知"]];
const ICON_STYLES = [["macos", "macOS"], ["fluent", "Windows"], ["m1", "Material 1"], ["m2", "Material 2"], ["m3", "Material 3"]];

function pointsBlock(points) {
  if (!points.length) return `<p class="sub">这次课没有提到考勤、作业、考试等事项。</p>`;
  return `<ul class="points">${points
    .map((p) => `<li><span class="kind">${esc(p.kind)}</span><a href="#" data-l="${p.l.id}" data-jump="${p.start}"><time>${p.label}${fmtTs(p.start)}</time></a><span>${esc(p.text)}</span></li>`)
    .join("")}</ul>`;
}

async function viewPoints(id) {
  renderCourses(id);
  const course = courses.find((c) => c.id === id);
  const lessons = await api(`/courses/${id}/points`);
  const groups = KIND_ORDER.map((kind) => ({
    kind,
    items: lessons.flatMap((l) => l.points.filter((p) => p.kind === kind).map((p) => ({ ...p, l }))),
  })).filter((g) => g.items.length);
  $("#page").innerHTML = `
    <h1>${esc(course?.name || "")}</h1>
    <p class="sub"><a href="#/course/${id}">返回课程</a></p>
    ${groups.length ? groups.map((g) => `
      <section class="kind-group"><h2>${g.kind}</h2>
        <ul class="points">${g.items.map((p) => `
          <li><a href="#/lesson/${p.l.id}?t=${Math.floor(p.start)}"><time>${fmtDay(p.l)}</time><time>${p.l.parts > 1 ? `第${p.l.part + 1}节 ` : ""}${fmtTs(p.start)}</time></a><span>${esc(p.text)}</span></li>`).join("")}
        </ul></section>`).join("") : `<p class="empty">已提取的课里没有提到考勤、作业、考试等事项。</p>`}`;
}

async function viewSettings() {
  renderCourses();
  // ChatECNU's chat models and what each runs on, read from its docs; empty if unreachable.
  const [s, ecnuModels] = await Promise.all([api("/settings"), api("/settings/ecnu-models").catch(() => [])]);
  const baseNote = (m) => (m.recommended ? `${m.base}（推荐）` : m.base);
  const keyPh = (has) => (has ? "已保存" : "");
  const presets = [
    ["https://chat.ecnu.edu.cn/open/api/v1|ecnu-plus", "ChatECNU"],
    ["https://api.openai.com/v1|gpt-4o-mini", "OpenAI"],
    ["https://api.deepseek.com/v1|deepseek-chat", "DeepSeek"],
    ["custom", "自定义"],
  ];
  $("#page").innerHTML = `
    <h1>设置</h1>
    <form class="settings" id="f">
      <section>
        <h2>转写</h2>
        <mdui-radio-group id="asr-mode" value="${esc(s.asr.mode)}">
          <mdui-radio value="local">本机 Whisper</mdui-radio>
          <mdui-radio value="api">在线接口</mdui-radio>
        </mdui-radio-group>
        <div data-asr="local">
          <mdui-text-field variant="outlined" label="模型" data-k="asr.local_model" value="${esc(s.asr.local_model)}"></mdui-text-field>
        </div>
        <div data-asr="api">
          <mdui-text-field variant="outlined" label="Base URL" data-k="asr.base_url" value="${esc(s.asr.base_url)}" placeholder="https://api.openai.com/v1"></mdui-text-field>
          <mdui-text-field variant="outlined" label="API Key" data-k="asr.api_key" type="password" toggle-password autocomplete="off" helper="${keyPh(s.asr.has_key)}"></mdui-text-field>
          <mdui-text-field variant="outlined" label="模型" data-k="asr.model" value="${esc(s.asr.model)}"></mdui-text-field>
        </div>
        <label class="switch-row">只转写上课时间<mdui-switch id="trim-default" ${s.asr.trim_to_class ? "checked" : ""}></mdui-switch></label>
        <p class="sub">不转下课后多录的几分钟，以及当天第一节课前的几分钟。</p>
        <label class="switch-row">自动获取新回放<mdui-switch id="auto-fetch" ${s.asr.auto_fetch !== false ? "checked" : ""}></mdui-switch></label>
        <p class="sub">App 开着时，每两小时检查一次本学期有没有新回放，有就获取。</p>
      </section>
      <section>
        <h2>大模型</h2>
        <mdui-select variant="outlined" label="服务" id="preset">
          ${presets.map(([v, label]) => `<mdui-menu-item value="${v}">${label}</mdui-menu-item>`).join("")}
        </mdui-select>
        <mdui-text-field variant="outlined" label="Base URL" data-k="llm.base_url" value="${esc(s.llm.base_url)}"></mdui-text-field>
        <mdui-text-field variant="outlined" label="API Key" data-k="llm.api_key" type="password" toggle-password autocomplete="off" helper="${keyPh(s.llm.has_key)}"></mdui-text-field>
        <p class="hint" id="ecnu-key" hidden>在 <a href="https://chat.ecnu.edu.cn" target="_blank">chat.ecnu.edu.cn</a> 用学校账号登录，点左下角头像，选“我的令牌”，把 API Key 复制到上面。</p>
        <mdui-select variant="outlined" label="模型" id="ecnu-model" hidden>
          ${ecnuModels.map((m) => `<mdui-menu-item value="${esc(m.id)}" end-text="${esc(baseNote(m))}">${esc(m.id)}</mdui-menu-item>`).join("")}
          <mdui-menu-item value="custom">其他模型</mdui-menu-item>
        </mdui-select>
        <mdui-text-field variant="outlined" label="模型" data-k="llm.model" value="${esc(s.llm.model)}"></mdui-text-field>
        <label class="switch-row">获取文字稿后自动整理<mdui-switch id="auto" ${s.llm.auto !== false ? "checked" : ""}></mdui-switch></label>
        <h3>课程事项</h3>
        <div class="kinds">${KINDS.map(([k, label]) => `<mdui-checkbox value="${k}" ${(s.llm.kinds || []).includes(k) ? "checked" : ""}>${label}</mdui-checkbox>`).join("")}</div>
        <div class="actions"><mdui-button variant="outlined" id="test">测试连接</mdui-button></div>
      </section>
      <mdui-button type="submit" id="save">保存</mdui-button>
    </form>
    <section class="settings">
      <h2>图标</h2>
      <div class="icons" id="icons">${ICON_STYLES.map(([k, label]) => `
        <button type="button" class="icon-pick" data-icon="${k}" aria-pressed="${(s.ui?.icon || "macos") === k}">
          <img src="/static/icons/${k}.png" alt=""><span>${label}</span></button>`).join("")}</div>
    </section>
    ${s.glass_available ? `<section class="settings">
      <h2>界面</h2>
      <mdui-segmented-button-group selects="single" value="${s.ui?.shell || "web"}" id="shell">
        <mdui-segmented-button value="web">Material</mdui-segmented-button>
        <mdui-segmented-button value="glass">Liquid Glass</mdui-segmented-button>
      </mdui-segmented-button-group>
    </section>` : ""}
    <section class="settings danger">
      <h2>数据</h2>
      <div class="toolbar">
        <mdui-button variant="outlined" href="/api/export" download="Relecture-${new Date().toISOString().slice(0, 10)}.relecture">导出到文件</mdui-button>
        <mdui-button variant="outlined" id="import">从文件导入</mdui-button>
        <input type="file" id="import-file" accept=".relecture" hidden>
        <mdui-button variant="outlined" id="clear">清除所有数据</mdui-button>
      </div>
    </section>`;

  const f = $("#f");
  const field = (k) => f.querySelector(`[data-k="${k}"]`);
  const mode = $("#asr-mode");
  const syncAsr = () => f.querySelectorAll("[data-asr]").forEach((el) => (el.hidden = el.dataset.asr !== mode.value));
  mode.addEventListener("change", syncAsr);
  syncAsr();

  const preset = $("#preset");
  const ecnuModel = $("#ecnu-model");
  // With ChatECNU the model is picked from its two; "其他模型" opens the name field.
  const matchModel = () => {
    const cur = field("llm.base_url").value;
    const ecnu = cur.startsWith("https://chat.ecnu.edu.cn/") && ecnuModels.length > 0;
    const known = ecnuModels.find((m) => m.id === field("llm.model").value);
    if (ecnu && ecnuModel.value !== "custom") ecnuModel.value = known ? known.id : "custom";
    ecnuModel.helper = ecnuModel.value !== "custom" && known ? baseNote(known) : "";
    ecnuModel.hidden = !ecnu;
    field("llm.model").hidden = ecnu && ecnuModel.value !== "custom";
  };
  const matchPreset = () => {
    const cur = field("llm.base_url").value;
    const hit = presets.find(([v]) => v !== "custom" && v.split("|")[0] === cur);
    preset.value = hit ? hit[0] : "custom";
    $("#ecnu-key").hidden = !cur.startsWith("https://chat.ecnu.edu.cn/");
    matchModel();
  };
  ecnuModel.addEventListener("change", () => {
    if (!ecnuModel.value) return matchModel();
    if (ecnuModel.value !== "custom") field("llm.model").value = ecnuModel.value;
    else if (ecnuModels.some((m) => m.id === field("llm.model").value)) field("llm.model").value = "";
    matchModel();
  });
  // Wait for the fields to render before reading their values.
  await customElements.whenDefined("mdui-text-field");
  matchPreset();
  preset.addEventListener("change", () => {
    if (!preset.value || preset.value === "custom") return;
    const [url, model] = preset.value.split("|");
    field("llm.base_url").value = url;
    field("llm.model").value = model;
    ecnuModel.value = "";
    matchPreset();
  });
  field("llm.base_url").addEventListener("input", matchPreset);

  const collect = () => {
    const out = { asr: { mode: mode.value }, llm: {} };
    f.querySelectorAll("[data-k]").forEach((el) => {
      const [sec, key] = el.dataset.k.split(".");
      if (el.type === "password" && !el.value) return; // a blank key field keeps the saved key
      out[sec][key] = el.value;
    });
    out.asr.trim_to_class = $("#trim-default").checked;
    out.asr.auto_fetch = $("#auto-fetch").checked;
    out.llm.auto = $("#auto").checked;
    out.llm.kinds = [...f.querySelectorAll(".kinds mdui-checkbox")].filter((c) => c.checked).map((c) => c.value);
    return out;
  };
  f.onsubmit = async (e) => {
    e.preventDefault();
    await api("/settings", { method: "PUT", body: collect() });
    toast("已保存");
    viewSettings();
  };
  $("#save").onclick = () => f.requestSubmit();
  $("#icons").onclick = async (e) => {
    const pick = e.target.closest("[data-icon]");
    if (!pick) return;
    $("#icons").querySelectorAll("[data-icon]").forEach((b) => b.setAttribute("aria-pressed", b === pick));
    await api("/settings", { method: "PUT", body: { ui: { icon: pick.dataset.icon } } });
  };
  if ($("#shell")) {
    $("#shell").addEventListener("change", async (e) => {
      if (!e.target.value) return (e.target.value = "web");
      await api("/settings", { method: "PUT", body: { ui: { shell: e.target.value } } });
    });
  }
  $("#import").onclick = () => $("#import-file").click();
  $("#import-file").onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const ok = await confirmBox(
      "用文件里的课程、文字稿和整理结果替换这台 Mac 上现有的内容，设置也换成文件里的。文件里没有 API Key 和学校登录，导入后要重新填 Key、重新登录。",
      "导入"
    );
    if (!ok) return;
    $("#import").loading = true;
    try {
      await api("/import", { method: "POST", body: await file.arrayBuffer(), headers: { "Content-Type": "application/octet-stream" } });
    } catch (err) {
      $("#import").loading = false;
      return toast(err.message);
    }
    location.hash = "";
    location.reload();
  };
  $("#clear").onclick = async () => {
    const ok = await confirmBox("删除所有课程、文字稿、整理结果和下载的录音，并退出登录。设置、Key 和语音模型保留。删除后无法恢复。", "清除");
    if (!ok) return;
    try {
      await api("/clear", { method: "POST" });
    } catch (e) {
      return toast(e.message);
    }
    location.hash = "";
    location.reload();
  };
  $("#test").onclick = async () => {
    const b = $("#test");
    b.loading = true;
    try {
      await api("/settings", { method: "PUT", body: collect() });
      await api("/settings/test-llm", { method: "POST" });
      toast("连接正常");
    } catch (e) {
      toast(e.message);
    } finally {
      b.loading = false;
    }
  };
}

// ---------- search ----------

$("#search-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("#search").value.trim();
  if (q) location.hash = `#/search?q=${encodeURIComponent(q)}`;
});
$("#search").addEventListener("clear", () => location.hash.startsWith("#/search") && history.back());

function mark(text, words) {
  const re = new RegExp(words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "gi");
  return esc(text).replace(re, (m) => `<mark>${m}</mark>`);
}

async function viewSearch(q) {
  renderCourses();
  $("#search").value = q;
  const words = q.split(/\s+/).filter(Boolean).map(esc);
  const r = await api(`/search?q=${encodeURIComponent(q)}`);
  const shown = r.lessons.reduce((n, l) => n + l.hits.length, 0);
  $("#page").innerHTML = `
    <h1>搜索“${esc(q)}”</h1>
    <p class="sub">${r.total ? `${r.lessons.length} 节课里找到 ${r.total} 处${shown < r.total ? "，每节列出前几处" : ""}` : "没有找到。几个词用空格隔开时，要在同一段话里都出现。"}</p>
    <div class="results">${r.lessons.map((l) => `
      <mdui-card variant="outlined" class="result">
        <h2>${esc(l.course)}</h2>
        <p class="sub">${esc(fmtWhen([l]))}${l.count > l.hits.length ? `，共 ${l.count} 处` : ""}</p>
        <ol>${l.hits.map((h) => `<li><a href="#/lesson/${l.lesson}?t=${Math.floor(h.start)}"><time>${fmtTs(h.start)}</time></a><span>${mark(h.text, words)}</span></li>`).join("")}</ol>
      </mdui-card>`).join("")}</div>`;
}

function viewHome() {
  renderCourses();
  const mine = termCourses();
  if (mine.length) location.hash = `#/course/${mine[0].id}`;
  else if (syncing) $("#page").innerHTML = `<p class="empty">正在获取这学期的课程…</p>`;
  else if (!session.logged_in) $("#page").innerHTML = `<p class="empty">登录学校账号后同步课程。</p>`;
  else if (emptyTerms.get(term) === "deleted") $("#page").innerHTML = `<p class="empty">这学期的课在平台上已经没有回放了。</p>`;
  else if (emptyTerms.get(term) === "none") $("#page").innerHTML = `<p class="empty">这学期的课表里没有课。</p>`;
  else $("#page").innerHTML = `<p class="empty">还没有课程。</p>`;
}

function route() {
  clearTimeout(pollTimer);
  $("#main").scrollTop = 0;
  const h = location.hash.slice(1) || "/";
  let m;
  const fail = (e) => ($("#page").innerHTML = `<p class="empty status-error">${esc(e.message)}</p>`);
  if ((m = h.match(/^\/course\/(\d+)$/))) viewCourse(+m[1]).catch(fail);
  else if ((m = h.match(/^\/course\/(\d+)\/points$/))) viewPoints(+m[1]).catch(fail);
  else if ((m = h.match(/^\/lesson\/(\d+)\/slides$/))) viewSlides(+m[1]).catch(fail);
  else if ((m = h.match(/^\/lesson\/(\d+)(?:\?t=(\d+))?$/))) viewLesson(+m[1], m[2] != null ? +m[2] : null).catch(fail);
  else if (h === "/settings") viewSettings().catch(fail);
  else if ((m = h.match(/^\/search\?q=(.*)$/))) viewSearch(decodeURIComponent(m[1])).catch(fail);
  else viewHome();
}

window.addEventListener("hashchange", route);
// The drawer stays open beside the content in a wide window and slides over it in a narrow one.
const drawer = $("#drawer");
const fitDrawer = () => {
  const narrow = innerWidth < 840;
  if (narrow !== drawer.modal) drawer.open = !narrow;
  drawer.modal = narrow;
};
fitDrawer();
addEventListener("resize", fitDrawer);
$("#menu").onclick = () => (drawer.open = !drawer.open);
window.addEventListener("hashchange", () => drawer.modal && (drawer.open = false));

(async () => {
  await loadCourses();
  loadTerms();
  // Not awaited: when the saved login has expired, the check first tries a silent renewal,
  // which can take a while. The page shouldn't wait for it.
  loadSession();
  route();
  loadQueue();
})();

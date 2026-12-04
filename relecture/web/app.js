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
  clearTimeout(loadSession.timer);
  const el = $("#session");
  try {
    session = await api("/session");
  } catch {
    session = { logged_in: false, logging_in: false, offline: true };
  }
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
    loadSession.timer = setTimeout(loadSession, 2000);
  } else if (session.offline) {
    el.innerHTML = `连不上课程平台 <button class="ghost" id="retry">重试</button>`;
    $("#retry").onclick = loadSession;
    loadSession.timer = setTimeout(loadSession, 15000);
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
            <span>${esc(c.name)}</span><span class="count" title="已转写 / 总节数">${c.transcribed || 0}/${c.lessons}</span>
            <span class="teachers">${esc(c.teachers)}</span></a>`
        )
        .join("")
    : "";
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

const RUNNING = ["queued", "audio", "downloaded", "model", "transcribing"];

function doneLabel(l) {
  if (l.source === "platform") return "平台已转写";
  if (l.span_end == null) return "本机已转写";
  return l.span_start > 0 ? "本机已转写（只含上课时间）" : "本机已转写（不含下课后）";
}

const AI_BUSY = ["queued", "polishing", "digesting"];
const AI_JOB = { polish: "润色", digest: "提取课程事项" };

function aiNote(l) {
  const job = AI_JOB[l.ai_job] || AI_JOB.digest;
  if (l.ai_status === "queued") return `<span class="sub">，等待${job}</span>`;
  if (l.ai_status === "polishing") return `<span class="sub">，正在润色</span>`;
  if (l.ai_status === "digesting") return `<span class="sub">，正在提取课程事项</span>`;
  if (l.ai_status === "error") return `<span class="state-error">，${job}失败</span>`;
  return l.has_polished ? `<span class="sub">，已润色</span>` : "";
}

function statusCell(l) {
  if (l.status === "error") return `<span class="state-error">${esc(l.error)}</span>`;
  if (l.status === "done") return `<span class="state-done">${doneLabel(l)}</span>${aiNote(l)}`;
  if (RUNNING.includes(l.status)) {
    const p = ["queued", "downloaded"].includes(l.status) || l.progress == null ? 0 : l.progress;
    const pct = ["queued", "downloaded", "model"].includes(l.status) ? "" : ` ${Math.round(p * 100)}%`;
    const left = l.remaining != null ? `，还剩${fmtLeft(l.remaining)}` : "";
    return `<span class="state-run">${STATUS[l.status]}${pct}${left}<span class="bar"><i style="width:${p * 100}%"></i></span></span>`;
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

// Each class gets both buttons, acting on its lessons with a recording; each is greyed out
// when it can't do anything new (the platform has no transcript, or that version is here).
const canImport = (l) => l.has_video && ["new", "error", "done"].includes(l.status) && l.platform_text && !(l.status === "done" && l.source === "platform");
const canLocal = (l) => l.has_video && ["new", "error", "done"].includes(l.status) && !(l.status === "done" && (l.source || "local") === "local");

function actions(ls) {
  if (!ls.some((l) => l.has_video)) return "";
  const done = ls.find((l) => l.status === "done");
  const off = (b) => (b ? "" : "disabled");
  const view = done ? `<a href="#/lesson/${done.id}"><button class="ghost">查看</button></a>` : "";
  const imp = ls.filter(canImport), local = ls.filter(canLocal);
  // Importing is the quick way when the platform has a transcript, so it's the filled button.
  const suggest = imp.some((l) => l.status !== "done") ? "" : "ghost";
  return `${view}<button class="${suggest}" data-go="${imp.map((l) => l.id)}" ${off(imp.length)}>导入</button><button class="ghost" data-local="${local.map((l) => l.id)}" ${off(local.length)}>本机转写</button>`;
}

// One line per period when a class has several and they differ.
function classState(ls) {
  const cells = ls.map((l) => statusCell(l));
  if (new Set(cells).size === 1) return cells[0];
  return cells.map((c, i) => `<div class="part-state"><span class="part">第${i + 1}节</span><span>${c || `<span class="sub">未转写</span>`}</span></div>`).join("");
}

let introChecked = false;
const INTRO_VERSION = 5; // bump when the explainer gains something worth showing again

async function maybeShowIntro() {
  if (introChecked) return;
  introChecked = true;
  const s = await api("/settings");
  if (s.ui?.seen_intro !== INTRO_VERSION) $("#intro").showModal();
}

$("#intro-link").onclick = (e) => {
  e.preventDefault();
  $("#intro").showModal();
};
$("#intro").addEventListener("close", () => {
  api("/settings", { method: "PUT", body: { ui: { seen_intro: INTRO_VERSION } } }).catch(() => {});
});

async function viewCourse(id) {
  renderCourses(id);
  maybeShowIntro().catch(() => {});
  const course = courses.find((c) => c.id === id);
  const lessons = await api(`/courses/${id}/lessons`);
  const classes = byClass(lessons);
  const ready = lessons.filter((l) => l.has_video && ["new", "error"].includes(l.status));
  const idleDone = lessons.filter((l) => l.status === "done" && !AI_BUSY.includes(l.ai_status));
  const unpolished = idleDone.filter((l) => !l.has_polished);
  const unpointed = idleDone.filter((l) => !l.has_points);
  // The toolbar counts classes, like the table rows; course items are extracted per class.
  const nClasses = (ls) => new Set(ls.map((l) => l.cls)).size;
  $("#main").innerHTML = `
    <h1>${esc(course?.name || "")}</h1>
    <p class="sub">${esc(course?.teachers || "")}</p>
    <div class="toolbar">
      <button id="all" class="ghost" ${ready.length ? "" : "disabled"}>全部获取（${nClasses(ready)}）</button>
      <button id="pol" class="ghost" ${unpolished.length ? "" : "disabled"}>润色（${nClasses(unpolished)}）</button>
      <button id="pts" class="ghost" ${unpointed.length ? "" : "disabled"}>提取课程事项（${nClasses(unpointed)}）</button>
      <a href="#/course/${id}/points"><button class="ghost" ${lessons.some((l) => l.has_points) ? "" : "disabled"}>课程事项汇总</button></a>
      <label class="check"><input type="checkbox" id="trim" ${course?.trim ? "checked" : ""}>只转写上课时间</label>
    </div>
    <div class="notice" id="redo" hidden></div>
    <table>
      <thead><tr><th></th><th>上课时间</th><th>状态</th><th></th></tr></thead>
      <tbody>${classes
        .map(
          (ls, i) => `<tr>
            <td class="num">${i + 1}</td>
            <td class="when">${fmtWhen(ls)}</td>
            <td class="state">${classState(ls)}</td>
            <td class="act">${actions(ls)}</td></tr>`
        )
        .join("")}</tbody>
    </table>`;
  const byId = Object.fromEntries(lessons.map((l) => [l.id, l]));
  const ids = (b, key) => b.dataset[key].split(",").map(Number);
  $("#main").querySelectorAll("[data-go]").forEach((b) => (b.onclick = async () => {
    const todo = ids(b, "go");
    if (await replaceOk(todo.map((i) => byId[i]), false)) queue(todo, id);
  }));
  $("#main").querySelectorAll("[data-local]").forEach((b) => (b.onclick = async () => {
    const todo = ids(b, "local");
    if (await replaceOk(todo.map((i) => byId[i]), true)) queue(todo, id, true);
  }));
  $("#all").onclick = () => queue(ready.map((l) => l.id), id);
  $("#pol").onclick = async () => {
    await api("/polish", { method: "POST", body: { ids: unpolished.map((l) => l.id) } });
    viewCourse(id);
  };
  $("#pts").onclick = async () => {
    await api("/points", { method: "POST", body: { ids: unpointed.map((l) => l.id) } });
    viewCourse(id);
  };
  $("#trim").onchange = async (e) => {
    const trim = e.target.checked;
    await api(`/courses/${id}`, { method: "PUT", body: { trim } });
    if (course) course.trim = trim;
    // Lessons we transcribed the other way (or before the span was recorded).
    const stale = lessons.filter((l) => l.status === "done" && l.source === "local" && (l.span_end != null) !== trim);
    const bar = $("#redo");
    if (!stale.length) return (bar.hidden = true);
    bar.hidden = false;
    bar.innerHTML = `<span>${stale.length} 节课是按之前的设置转写的，要重新转写吗？</span>
      <button class="ghost" id="redo-yes">重新转写</button><button class="ghost" id="redo-no">不用</button>`;
    $("#redo-yes").onclick = () => queue(stale.map((l) => l.id), id, true);
    $("#redo-no").onclick = () => (bar.hidden = true);
  };

  if (!refreshed.has(id) && session.logged_in) {
    refreshed.add(id);
    api(`/courses/${id}/refresh`, { method: "POST" })
      .then((r) => r.changed && location.hash === `#/course/${id}` && viewCourse(id))
      .catch(() => {});
  }

  clearTimeout(pollTimer);
  if (lessons.some((l) => RUNNING.includes(l.status) || AI_BUSY.includes(l.ai_status))) {
    pollTimer = setTimeout(() => location.hash === `#/course/${id}` && viewCourse(id), 2000);
  } else {
    loadCourses().then(() => renderCourses(id));
  }
}

// Each lesson keeps one transcript. Getting the other kind replaces it, so ask first.
function replaceOk(ls, local) {
  const done = ls.filter((l) => l.status === "done");
  if (!done.length) return Promise.resolve(true);
  const d = $("#confirm");
  const redo = done.some((l) => l.has_points) ? "，这次课的课程事项要重新提取" : "";
  d.querySelector("p").textContent = local
    ? `每节课只保留一份文字稿。本机转写完成后会替换平台文字稿${redo}。平台文字稿之后可以再导入。`
    : `每节课只保留一份文字稿。导入后会替换本机转写的文字稿${redo}。本机文字稿要重新转写才能找回。`;
  d.querySelector("[value=ok]").textContent = local ? "本机转写" : "导入";
  d.returnValue = "";
  d.showModal();
  return new Promise((done) => d.addEventListener("close", () => done(d.returnValue === "ok"), { once: true }));
}

async function queue(ids, courseId, local = false) {
  await api("/transcribe", { method: "POST", body: { ids, local } });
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

async function viewLesson(id, jumpTo = null) {
  const [ls, s] = await Promise.all([api(`/lessons/${id}/class`), api("/settings")]);
  showOriginal = !!s.ui?.original;
  const l0 = ls[0];
  renderCourses(l0.course_id);
  const done = ls.filter((l) => l.status === "done" && l.transcript);
  const anyPolished = done.some((l) => l.polished);
  const original = showOriginal || !anyPolished;
  const several = ls.length > 1;
  // A class summary written for all its periods shares one overview; platform summaries are
  // per period, so then each period shows its own.
  const overviews = [...new Set(done.map((l) => l.summary?.overview).filter(Boolean))];
  const shared = overviews.length === 1 && done.every((l) => l.summary?.overview === overviews[0]) ? overviews[0] : null;
  let body = "";
  ls.forEach((l, i) => {
    const ready = done.includes(l);
    if (several) {
      const how = ready ? `${l.source === "platform" ? "平台转写" : "本机转写"}${l.polished ? "，已润色" : ""}` : "没有文字稿";
      body += `<h2 class="part-head" data-part="${l.id}">${partName(l, i)}<span class="sub">${how}</span></h2>`;
      if (!shared && ready && l.summary?.overview) body += `<p class="overview">${esc(l.summary.overview)}</p>`;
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
  const polishLabel = ls.some((l) => l.ai_status === "polishing") ? "正在润色…" : done.every((l) => l.polished) ? "重新润色" : "润色";
  const ptsLabel = ls.some((l) => l.ai_status === "digesting") ? "正在提取…" : done.every((l) => l.points) ? "重新提取课程事项" : "提取课程事项";
  const toggle = anyPolished
    ? `<div class="seg" role="group"><button type="button" data-original="0" class="${original ? "" : "on"}">润色后</button><button type="button" data-original="1" class="${original ? "on" : ""}">原始</button></div>`
    : "";
  const failed = ls.find((l) => l.ai_status === "error");
  const sub = several ? fmtWhen(ls) : `${fmtWhen(ls)}，${l0.source === "platform" ? "平台转写" : "本机转写"}${l0.polished ? "，已润色" : ""}`;
  const ids = done.map((l) => l.id);
  $("#main").innerHTML = `
    <div class="reader">
      <div class="head">
        <h1>${esc(l0.course_name)}</h1>
        <p class="sub">${sub}</p>
        ${shared || (!several && l0.summary?.overview) ? `<p class="overview">${esc(shared || l0.summary.overview)}</p>` : ""}
        <div class="toolbar"><a href="/api/lessons/${l0.id}/transcript.txt${original ? "?original=1" : ""}" download="${esc(file)}"><button class="ghost">下载文字稿</button></a>
          <button class="ghost" id="pol" ${busy || !ids.length ? "disabled" : ""}>${polishLabel}</button>
          <button class="ghost" id="pts" ${busy || !ids.length ? "disabled" : ""}>${ptsLabel}</button>${toggle}</div>
        ${failed ? `<p class="state-error">${esc(failed.ai_error)}${/Key/.test(failed.ai_error || "") ? `，<a href="#/settings">去设置</a>` : ""}</p>` : ""}
        ${points ? pointsBlock(points) : ""}
      </div>
      ${body}
    </div>`;
  $("#pol").onclick = async () => {
    await api("/polish", { method: "POST", body: { ids } });
    viewLesson(id);
  };
  $("#pts").onclick = async () => {
    await api("/points", { method: "POST", body: { ids } });
    viewLesson(id);
  };
  $("#main").querySelectorAll("[data-original]").forEach((b) => (b.onclick = async () => {
    const want = b.dataset.original === "1";
    if (want === original) return;
    // Keep the paragraph at the top of the screen in view: the two texts differ in length.
    const rowsBefore = [...$("#main").querySelectorAll(".row[data-t]")];
    const top = rowsBefore[0]?.getBoundingClientRect().top < 0 ? rowsBefore.find((r) => r.getBoundingClientRect().bottom > 0) : null;
    await api("/settings", { method: "PUT", body: { ui: { original: want } } });
    await viewLesson(id);
    if (top) jump(+top.dataset.l, +top.dataset.t, false);
  }));
  $("#main").querySelectorAll("[data-jump]").forEach((a) => (a.onclick = (e) => {
    e.preventDefault();
    jump(+a.dataset.l, +a.dataset.jump);
  }));
  if (jumpTo != null) jump(id, jumpTo);
  else if (id !== l0.id) $(`[data-part="${id}"]`)?.scrollIntoView({ block: "start" });
  clearTimeout(pollTimer);
  if (busy) pollTimer = setTimeout(() => location.hash.startsWith(`#/lesson/${id}`) && viewLesson(id), 3000);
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

const fmtDay = (l) => {
  const t = l.begin_time || "";
  return t ? `${+t.slice(5, 7)}月${+t.slice(8, 10)}日` : "";
};

const KIND_ORDER = ["作业", "考试", "考勤", "互动", "通知"];
const KINDS = [["考勤", "考勤点名"], ["互动", "课堂互动"], ["作业", "作业要求"], ["考试", "考试"], ["通知", "课程通知"]];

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
  $("#main").innerHTML = `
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
        <div class="field"><label>范围</label>
          <div class="radio"><label><input type="checkbox" name="asr.trim_to_class" ${s.asr.trim_to_class ? "checked" : ""}>只转写上课时间</label></div></div>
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
        <div class="field" id="ecnu-key" hidden><span></span><p class="hint">在 <a href="https://chat.ecnu.edu.cn" target="_blank">chat.ecnu.edu.cn</a> 用学校账号登录，点左下角头像，选“我的令牌”，把 API Key 复制到上面。</p></div>
        <div class="field"><label>模型</label><input name="llm.model" value="${esc(s.llm.model)}"></div>
        <div class="field"><label>概要</label>
          <div class="radio"><label><input type="checkbox" name="llm.summary" ${s.llm.summary ? "checked" : ""}>提取课程事项时一起生成</label></div></div>
        <div class="field"><label>课程事项</label>
          <div class="radio">${KINDS.map(([k, label]) => `<label><input type="checkbox" name="llm.kind" value="${k}" ${(s.llm.kinds || []).includes(k) ? "checked" : ""}>${label}</label>`).join("")}</div></div>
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
    $("#ecnu-key").hidden = !cur.startsWith("https://chat.ecnu.edu.cn/");
  };
  matchPreset();
  preset.onchange = () => {
    if (!preset.value) return;
    const [url, model] = preset.value.split("|");
    f["llm.base_url"].value = url;
    f["llm.model"].value = model;
    matchPreset();
  };
  f["llm.base_url"].oninput = matchPreset;

  const collect = () => {
    const out = { asr: {}, llm: {} };
    new FormData(f).forEach((v, k) => {
      const [sec, key] = k.split(".");
      out[sec][key] = v;
    });
    out.asr.trim_to_class = f["asr.trim_to_class"].checked; // unchecked boxes are left out of FormData
    out.llm.summary = f["llm.summary"].checked;
    out.llm.kinds = [...f.querySelectorAll('[name="llm.kind"]:checked')].map((c) => c.value);
    delete out.llm.kind;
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
  else if ((m = h.match(/^\/course\/(\d+)\/points$/))) viewPoints(+m[1]).catch(fail);
  else if ((m = h.match(/^\/lesson\/(\d+)(?:\?t=(\d+))?$/))) viewLesson(+m[1], m[2] != null ? +m[2] : null).catch(fail);
  else if (h === "/settings") viewSettings().catch(fail);
  else viewHome();
}

window.addEventListener("hashchange", route);
(async () => {
  await loadCourses();
  // Not awaited: when the saved login has expired, the check first tries a silent renewal,
  // which can take a while. The page shouldn't wait for it.
  loadSession();
  route();
  loadQueue();
})();

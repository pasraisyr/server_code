// Meeting page: job status, minutes editor, transcript editor (with audio),
// meeting details. Each tab keeps its own unsaved-changes flag.
"use strict";

const root = document.getElementById("meeting");
const ID = root.dataset.id;
const S = {
  meeting: null,
  wasActive: false,
  minutes: null,          // the minutes object being edited
  segments: [],           // [{start, end, text, speaker}]
  names: {},              // speaker label -> display name
  dirty: { minutes: false, transcript: false, info: false },
};
const $ = id => document.getElementById(id);
const jobActive = () => ["queued", "running"].includes(S.meeting?.job?.state);

function setDirty(tab, value = true) {
  S.dirty[tab] = value;
  document.querySelector(`.tabs [data-tab=${tab}] .dot`).classList.toggle("hidden", !value);
  const button = { minutes: "save-minutes", transcript: "save-transcript", info: "save-info" }[tab];
  $(button).disabled = !value || (tab !== "info" && jobActive());
}
window.addEventListener("beforeunload", e => {
  if (Object.values(S.dirty).some(Boolean)) { e.preventDefault(); e.returnValue = ""; }
});

// --- tabs --------------------------------------------------------------------
document.querySelectorAll(".tabs button").forEach(btn => btn.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach(b => b.setAttribute("aria-selected", b === btn));
  document.querySelectorAll("[role=tabpanel]").forEach(p => p.classList.toggle("hidden", p.id !== `tab-${btn.dataset.tab}`));
  if (btn.dataset.tab === "transcript") document.querySelectorAll(".seg textarea").forEach(autosize);
  if (btn.dataset.tab === "minutes") document.querySelectorAll("#minutes-body textarea").forEach(autosize);
}));

// --- status --------------------------------------------------------------------
const KIND = { process: "Transkripsi & minit", minutes: "Jana minit" };

function renderStatus() {
  const m = S.meeting, job = m.job, box = $("status");
  box.replaceChildren();
  const meta = [m.info.date, m.duration ? `${Math.round(m.duration / 60)} minit rakaman` : null, `oleh ${m.owner}`];
  $("m-meta").textContent = meta.filter(Boolean).join(" · ");
  $("m-title").textContent = m.title;
  document.title = `${m.title} · PTPTN`;
  $("dl-docx").classList.toggle("hidden", !m.has_minutes);
  $("dl-txt").classList.toggle("hidden", !m.has_transcript);
  $("audio").classList.toggle("hidden", !m.has_media);

  if (!m.has_media) {
    const input = el("input", { type: "file", accept: "audio/*,video/*" });
    const bar = el("progress", { max: 100, value: 0, class: "hidden", style: "max-width:240px" });
    box.append(el("span", { class: "badge queued" }, "Tiada rakaman"), input, bar,
      el("button", { class: "primary", onclick: async () => {
        if (!input.files[0]) return toast("Pilih fail dahulu.", true);
        bar.classList.remove("hidden");
        try {
          await uploadMedia(ID, input.files[0], (a, b) => (bar.value = (100 * a) / b));
          await refresh();
        } catch (err) { toast(err.message, true); }
      } }, "Muat naik"));
  } else if (job?.state === "queued") {
    box.append(el("span", { class: "badge queued" }, "Dalam giliran"), el("span", { class: "muted small" }, KIND[job.kind]));
  } else if (job?.state === "running") {
    box.append(el("span", { class: "badge running" }, el("span", { class: "spin" }), " ", job.stage),
      el("span", { class: "muted small" }, `${KIND[job.kind]} · bermula ${job.started.slice(11, 16)}`));
  } else if (job?.state === "failed") {
    box.append(el("span", { class: "badge failed" }, "Gagal"), el("span", { class: "small" }, job.error));
  } else if (job?.state === "done") {
    box.append(el("span", { class: "badge done" }, "Siap untuk semakan"),
      el("span", { class: "muted small" }, "Draf dijana secara automatik. Semak dan betulkan sebelum diedarkan."));
  }
  for (const id of ["regen", "reprocess", "delete"]) $(id).disabled = jobActive();
  for (const tab of ["minutes", "transcript"]) setDirty(tab, S.dirty[tab]);
}

async function refresh() {
  try {
    S.meeting = await api("GET", `/api/meetings/${ID}`);
  } catch (err) {
    toast(err.message, true);
    return setTimeout(refresh, 10000);
  }
  renderStatus();
  const active = jobActive();
  if (S.wasActive && !active) {
    // A job just finished: load what it produced, unless the user is mid-edit.
    if (S.dirty.minutes || S.dirty.transcript) toast("Kerja selesai. Muat semula halaman untuk melihat hasil baharu.");
    else await loadAll();
  }
  S.wasActive = active;
  if (active) setTimeout(refresh, 3000);
}

async function loadAll() {
  fillInfo($("info-form"), S.meeting.info);
  setDirty("info", false);
  if (S.meeting.has_transcript) await loadTranscript();
  if (S.meeting.has_minutes) await loadMinutes();
}

// --- minutes editor --------------------------------------------------------------
const lines = ta => ta.value.split("\n").map(s => s.trim()).filter(Boolean);

function field(label, value, oninput, rows = 2, hint) {
  const ta = el("textarea", { rows, oninput: e => { autosize(e.target); oninput(e.target); setDirty("minutes"); } });
  ta.value = value;
  return el("div", { class: "field" }, el("label", {}, label, hint ? el("span", { class: "hint" }, " ", hint) : null), ta);
}

function renderMinutes() {
  const m = S.minutes, body = $("minutes-body");
  body.replaceChildren();
  body.append(field("Ringkasan", m.ringkasan, t => (m.ringkasan = t.value), 3));

  m.agenda.forEach((item, idx) => {
    const move = d => () => {
      const j = idx + d;
      if (j < 0 || j >= m.agenda.length) return;
      [m.agenda[idx], m.agenda[j]] = [m.agenda[j], m.agenda[idx]];
      setDirty("minutes"); renderMinutes();
    };
    const title = el("input", { value: item.tajuk, oninput: e => { item.tajuk = e.target.value; setDirty("minutes"); } });
    const actions = el("tbody");
    const addAction = (t) => {
      const cell = (key, rows = 1) => {
        const ta = el("textarea", { rows, oninput: e => { t[key] = e.target.value; autosize(e.target); setDirty("minutes"); } });
        ta.value = t[key];
        return el("td", {}, ta);
      };
      const tr = el("tr", {}, cell("perkara", 2), cell("oleh"), cell("tarikh"),
        el("td", {}, el("button", { title: "Buang tindakan", onclick: () => {
          item.tindakan.splice(item.tindakan.indexOf(t), 1); tr.remove(); setDirty("minutes");
        } }, "✕")));
      actions.append(tr);
    };
    item.tindakan.forEach(addAction);

    body.append(el("div", { class: "item" },
      el("div", { class: "item-head" },
        el("span", { class: "num" }, `${idx + 1}.`), title,
        el("button", { title: "Naik", onclick: move(-1), disabled: idx === 0 }, "↑"),
        el("button", { title: "Turun", onclick: move(1), disabled: idx === m.agenda.length - 1 }, "↓"),
        el("button", { class: "danger", title: "Buang item agenda", onclick: () => {
          if (!confirm(`Buang item "${item.tajuk}"?`)) return;
          m.agenda.splice(idx, 1); setDirty("minutes"); renderMinutes();
        } }, "Buang")),
      field("Perbincangan", item.perbincangan.join("\n"), t => (item.perbincangan = lines(t)), 3, "satu perenggan setiap baris"),
      field("Keputusan", item.keputusan.join("\n"), t => (item.keputusan = lines(t)), 1, "satu keputusan setiap baris"),
      el("div", { class: "field" }, el("label", {}, "Tindakan"),
        el("table", { class: "actions-t" },
          el("thead", {}, el("tr", {}, el("th", {}, "Perkara"), el("th", { style: "width:22%" }, "Oleh"),
            el("th", { style: "width:16%" }, "Tarikh"), el("th"))),
          actions),
        el("button", { style: "margin-top:.4rem", onclick: () => {
          const t = { perkara: "", oleh: "", tarikh: "" };
          item.tindakan.push(t); addAction(t); setDirty("minutes");
        } }, "+ Tindakan"))));
  });
  body.append(el("div", { class: "actions", style: "margin-bottom:1rem" }, el("button", { onclick: () => {
    m.agenda.push({ tajuk: "Item baharu", perbincangan: [], keputusan: [], tindakan: [] });
    setDirty("minutes"); renderMinutes();
  } }, "+ Item agenda")));
  body.append(field("Hal-hal lain", m.hal_lain.join("\n"), t => (m.hal_lain = lines(t)), 2, "satu perkara setiap baris"));
  requestAnimationFrame(() => body.querySelectorAll("textarea").forEach(autosize));
}

function renderSemakan(semakan) {
  const box = $("semakan");
  box.replaceChildren();
  const show = (hits, title) => hits?.length && box.append(el("div", { class: "notice warn" }, el("strong", {}, title),
    hits.map(h => `${h.word} → ${h.suggestion} (${h.count}×)`).join(", "), ". Betulkan sebelum diedarkan."));
  show(semakan?.perkataan_indonesia, "Perkataan Indonesia dikesan: ");
  show(semakan?.istilah_diterjemah, "Istilah teknikal yang diterjemah (kekalkan bahasa Inggeris): ");
}

async function loadMinutes() {
  const rec = await api("GET", `/api/meetings/${ID}/minutes`);
  S.minutes = rec.minutes;
  renderMinutes();
  renderSemakan(rec.semakan);
  $("minutes-meta").textContent = [rec.model && `model ${rec.model}`, rec.edited && `disunting ${rec.edited.slice(0, 16).replace("T", " ")}`]
    .filter(Boolean).join(" · ");
  setDirty("minutes", false);
}

$("save-minutes").addEventListener("click", async () => {
  try {
    const res = await api("PUT", `/api/meetings/${ID}/minutes`, { minutes: S.minutes });
    renderSemakan(res.semakan);
    setDirty("minutes", false);
    toast("Minit disimpan.");
  } catch (err) { toast(err.message, true); }
});

$("regen").addEventListener("click", async () => {
  if (S.dirty.transcript) return toast("Simpan transkrip dahulu supaya minit dijana daripada versi terkini.", true);
  if (!confirm("Jana semula minit daripada transkrip semasa? Suntingan pada minit akan diganti.")) return;
  try {
    await api("POST", `/api/meetings/${ID}/jobs`, { kind: "minutes" });
    setDirty("minutes", false);
    await refresh();
  } catch (err) { toast(err.message, true); }
});

// --- transcript editor --------------------------------------------------------------
const labels = () => [...new Set([...Object.keys(S.names), ...S.segments.map(s => s.speaker).filter(Boolean)])]
  .sort((a, b) => a.localeCompare(b, "ms", { numeric: true }));
const display = label => S.names[label] || label || "—";

function renderSpeakers() {
  const box = $("speakers");
  box.replaceChildren();
  for (const label of labels()) {
    box.append(el("div", { class: "sp" }, el("span", {}, label),
      el("input", { value: S.names[label] || "", placeholder: "Nama / jawatan", oninput: e => {
        const v = e.target.value.trim();
        if (v) S.names[label] = v; else delete S.names[label];
        document.querySelectorAll(`.seg select option[value="${CSS.escape(label)}"]`).forEach(o => (o.textContent = display(label)));
        setDirty("transcript");
      } })));
  }
  box.append(el("div", { class: "sp" }, el("button", { onclick: () => {
    const n = labels().filter(l => /^Penutur \d+$/.test(l)).map(l => +l.split(" ")[1]);
    const label = `Penutur ${Math.max(0, ...n) + 1}`;
    S.names[label] = "";
    renderTranscript();
  } }, "+ Penutur")));
}

function speakerSelect(seg) {
  const sel = el("select", { onchange: e => { seg.speaker = e.target.value; setDirty("transcript"); } },
    el("option", { value: "" }, "—"), labels().map(l => el("option", { value: l }, display(l))));
  sel.value = seg.speaker;
  return sel;
}

function renderTranscript() {
  renderSpeakers();
  const box = $("segments");
  box.replaceChildren();
  if (!S.segments.length) return box.append(el("p", { class: "muted" }, "Transkrip kosong."));
  const frag = document.createDocumentFragment();
  S.segments.forEach((seg, i) => {
    const ta = el("textarea", { rows: Math.max(1, Math.ceil(seg.text.length / 95)), oninput: e => {
      seg.text = e.target.value; autosize(e.target); setDirty("transcript");
    } });
    ta.value = seg.text;
    frag.append(el("div", { class: "seg", "data-i": i },
      el("button", { class: "ts", title: "Main dari sini", onclick: () => play(seg.start) }, fmtTime(seg.start)),
      speakerSelect(seg), ta));
  });
  box.append(frag);
}

async function loadTranscript() {
  const data = await api("GET", `/api/meetings/${ID}/transcript`);
  S.segments = data.segments;
  S.names = { ...data.speaker_names };
  renderTranscript();
  setDirty("transcript", false);
}

$("save-transcript").addEventListener("click", async () => {
  try {
    const names = Object.fromEntries(Object.entries(S.names).filter(([, v]) => v));
    const res = await api("PUT", `/api/meetings/${ID}/transcript`, { segments: S.segments, speaker_names: names });
    S.segments = S.segments.filter(s => s.text.trim());
    setDirty("transcript", false);
    toast(`Transkrip disimpan (${res.segments} segmen). Jana semula minit untuk menggunakan perubahan ini.`);
  } catch (err) { toast(err.message, true); }
});

$("replace-all").addEventListener("click", () => {
  const find = $("find").value, repl = $("replace").value;
  if (!find) return;
  const re = new RegExp(find.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
  let n = 0;
  for (const seg of S.segments) {
    const next = seg.text.replace(re, () => (n++, repl));
    seg.text = next;
  }
  if (!n) return toast(`"${find}" tidak dijumpai.`);
  renderTranscript();
  setDirty("transcript");
  toast(`${n} padanan diganti.`);
});

// Audio: click a timestamp to play from there; the current line follows playback.
const audio = $("audio");
function play(t) {
  audio.currentTime = t;
  audio.play().catch(() => {});
}
let current = -1;
audio.addEventListener("timeupdate", () => {
  const t = audio.currentTime;
  let lo = 0, hi = S.segments.length - 1, idx = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (S.segments[mid].start <= t) { idx = mid; lo = mid + 1; } else hi = mid - 1;
  }
  if (idx === current) return;
  document.querySelector(`.seg[data-i="${current}"]`)?.classList.remove("now");
  current = idx;
  const row = document.querySelector(`.seg[data-i="${idx}"]`);
  if (!row) return;
  row.classList.add("now");
  if ($("follow").checked && !row.contains(document.activeElement)) row.scrollIntoView({ block: "center", behavior: "smooth" });
});

// --- meeting details -------------------------------------------------------------------
$("info-form").addEventListener("input", () => setDirty("info"));
$("info-form").addEventListener("submit", async e => {
  e.preventDefault();
  try {
    const { info } = await api("PUT", `/api/meetings/${ID}/info`, readInfo($("info-form")));
    S.meeting.info = info;
    S.meeting.title = info.title;
    renderStatus();
    setDirty("info", false);
    toast("Butiran disimpan.");
  } catch (err) { toast(err.message, true); }
});

$("reprocess").addEventListener("click", async () => {
  if (S.dirty.info) return toast("Simpan butiran dahulu.", true);
  if (!confirm("Proses semula rakaman dari awal? Transkrip dan minit (termasuk suntingan) akan diganti.")) return;
  try {
    await api("POST", `/api/meetings/${ID}/jobs`, { kind: "process" });
    setDirty("transcript", false); setDirty("minutes", false);
    await refresh();
  } catch (err) { toast(err.message, true); }
});

$("delete").addEventListener("click", async () => {
  if (!confirm("Padam mesyuarat ini berserta rakaman, transkrip dan minit? Tindakan ini tidak boleh dibatalkan.")) return;
  try {
    await api("DELETE", `/api/meetings/${ID}`);
    Object.keys(S.dirty).forEach(k => (S.dirty[k] = false));
    location.href = `${BASE}/`;
  } catch (err) { toast(err.message, true); }
});

// --- start ------------------------------------------------------------------------------
(async () => {
  await refresh();
  if (!jobActive()) await loadAll();
  else fillInfo($("info-form"), S.meeting.info);
})();

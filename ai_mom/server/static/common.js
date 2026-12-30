// Shared helpers. Every page builds DOM with el(); user text is never put
// through innerHTML.
"use strict";

const BASE = window.MOM_BASE || "";

async function api(method, path, body) {
  const opts = { method, headers: { "X-MoM": "1" } };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(BASE + path, opts);
  if (res.status === 401) {
    location.href = BASE + "/login";
    throw new Error("Sila log masuk semula.");
  }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error((data && data.detail) || `Ralat ${res.status}`);
  return data;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "value") node.value = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

let toastTimer;
function toast(message, isError = false) {
  document.querySelector(".toast")?.remove();
  const t = el("div", { class: "toast" + (isError ? " error" : ""), role: "status" }, message);
  document.body.append(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.remove(), isError ? 7000 : 3000);
}

function fmtTime(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(r).padStart(2, "0")}`;
}

// Textareas that grow with their content.
function autosize(ta) {
  ta.style.height = "auto";
  ta.style.height = ta.scrollHeight + 2 + "px";
}

const MONTHS = ["Januari", "Februari", "Mac", "April", "Mei", "Jun", "Julai", "Ogos",
                "September", "Oktober", "November", "Disember"];
function malayDate(d = new Date()) {
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
}

// Meeting-details form (templates/_info_fields.html) <-> info object.
const LIST_FIELDS = ["present", "guests", "absent", "agenda"];
function readInfo(form) {
  const info = {};
  for (const input of form.querySelectorAll("[name]")) {
    const k = input.name;
    if (input.type === "checkbox") info[k] = input.checked;
    else if (LIST_FIELDS.includes(k)) info[k] = input.value.split("\n").map(s => s.trim()).filter(Boolean);
    else info[k] = input.value.trim();
  }
  return info;
}
function fillInfo(form, info) {
  for (const input of form.querySelectorAll("[name]")) {
    const v = info[input.name];
    if (input.type === "checkbox") input.checked = !!v;
    else if (Array.isArray(v)) input.value = v.join("\n");
    else input.value = v ?? "";
  }
}

// Stream a recording as the raw request body. XHR, not fetch, because only
// XHR reports upload progress.
function uploadMedia(id, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", `${BASE}/api/meetings/${id}/media?name=${encodeURIComponent(file.name)}`);
    xhr.setRequestHeader("X-MoM", "1");
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = ev => ev.lengthComputable && onProgress(ev.loaded, ev.total);
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) return resolve();
      let msg = `Ralat ${xhr.status}`;
      try { msg = JSON.parse(xhr.responseText).detail || msg; } catch (_) { /* not JSON */ }
      reject(new Error(msg));
    };
    xhr.onerror = () => reject(new Error("Sambungan terputus semasa muat naik."));
    xhr.send(file);
  });
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("logout")?.addEventListener("click", async () => {
    try { await api("POST", "/api/logout"); } finally { location.href = BASE + "/login"; }
  });
});

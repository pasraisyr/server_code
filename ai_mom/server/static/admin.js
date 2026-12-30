// Admin page: users, Teams organisers, glossary, audit log.
"use strict";

const $ = id => document.getElementById(id);
let USERS = [];

async function loadUsers() {
  const users = USERS = await api("GET", "/api/users");
  const active = users.filter(u => u.active);
  $("nt-owner").replaceChildren(...active.map(u => el("option", { value: u.id }, `${u.name} (${u.username})`)));
  const body = $("users").querySelector("tbody");
  body.replaceChildren(...users.map(u => {
    const update = async (change, done) => {
      try { await api("PUT", `/api/users/${u.id}`, change); toast(done); await loadUsers(); await loadAudit(); }
      catch (err) { toast(err.message, true); }
    };
    return el("tr", {},
      el("td", {}, u.username),
      el("td", {}, u.name),
      el("td", {}, u.role === "admin" ? "Pentadbir" : "Pengguna"),
      el("td", {}, u.active ? el("span", { class: "badge done" }, "Aktif") : el("span", { class: "badge failed" }, "Dinyahaktif")),
      el("td", { class: "actions" },
        el("button", { onclick: () => {
          const pw = prompt(`Kata laluan baharu untuk ${u.username} (min. 10 aksara):`);
          if (pw) update({ password: pw }, "Kata laluan ditukar.");
        } }, "Tukar kata laluan"),
        el("button", { onclick: () => update({ role: u.role === "admin" ? "user" : "admin" }, "Peranan dikemas kini.") },
          u.role === "admin" ? "Jadikan pengguna" : "Jadikan pentadbir"),
        el("button", { class: u.active ? "danger" : "", onclick: () => update({ active: !u.active }, "Status dikemas kini.") },
          u.active ? "Nyahaktif" : "Aktifkan")));
  }));
}

function ownerSelect(src, onChange) {
  const sel = el("select", { onchange: () => onChange(Number(sel.value)) },
    USERS.filter(u => u.active || u.id === src.owner).map(u => el("option", { value: u.id }, u.name)));
  sel.value = src.owner;
  return sel;
}

async function loadTeams() {
  const rows = await api("GET", "/api/teams-sources");
  const body = $("teams").querySelector("tbody");
  if (!rows.length) {
    body.replaceChildren(el("tr", {}, el("td", { colspan: 6, class: "muted" }, "Belum ada penganjur. Tambah di bawah.")));
    return;
  }
  body.replaceChildren(...rows.map(src => {
    const update = async (change, done) => {
      try { await api("PUT", `/api/teams-sources/${src.id}`, change); toast(done); await loadTeams(); await loadAudit(); }
      catch (err) { toast(err.message, true); }
    };
    const status = !src.active ? el("span", { class: "badge queued" }, "Dihentikan")
      : src.error ? el("span", { class: "badge failed", title: src.error }, "Ralat")
      : src.checked ? el("span", { class: "badge done" }, "Aktif")
      : el("span", { class: "badge queued" }, "Menunggu semakan pertama");
    return el("tr", {},
      el("td", {}, src.upn),
      el("td", {}, ownerSelect(src, owner => update({ owner }, "Pemilik dikemas kini."))),
      el("td", {}, String(src.imported)),
      el("td", {}, src.checked ? src.checked.slice(0, 16).replace("T", " ") : "–"),
      el("td", {}, status, src.error ? el("div", { class: "small muted" }, src.error) : null),
      el("td", { class: "actions" },
        el("button", { onclick: () => update({ active: !src.active }, "Status dikemas kini.") },
          src.active ? "Hentikan" : "Aktifkan"),
        el("button", { class: "danger", onclick: async () => {
          if (!confirm(`Buang ${src.upn}? Mesyuarat yang sudah diimport kekal.`)) return;
          try { await api("DELETE", `/api/teams-sources/${src.id}`); toast("Penganjur dibuang."); await loadTeams(); await loadAudit(); }
          catch (err) { toast(err.message, true); }
        } }, "Buang")));
  }));
}

async function loadAudit() {
  const rows = await api("GET", "/api/audit?limit=300");
  $("audit").querySelector("tbody").replaceChildren(...rows.map(r => el("tr", {},
    el("td", {}, r.ts.slice(0, 19).replace("T", " ")),
    el("td", {}, r.user),
    el("td", {}, r.action),
    el("td", {}, r.meeting ? el("a", { href: `${BASE}/meetings/${r.meeting}` }, r.title || `#${r.meeting}`) : ""),
    el("td", {}, r.detail))));
}

document.addEventListener("DOMContentLoaded", async () => {
  $("new-user").addEventListener("submit", async e => {
    e.preventDefault();
    try {
      await api("POST", "/api/users", {
        username: $("nu-username").value.trim().toLowerCase(),
        name: $("nu-name").value.trim(),
        password: $("nu-password").value,
        role: $("nu-role").value,
      });
      e.target.reset();
      toast("Pengguna ditambah.");
      await loadUsers(); await loadAudit();
    } catch (err) { toast(err.message, true); }
  });

  $("new-teams").addEventListener("submit", async e => {
    e.preventDefault();
    try {
      await api("POST", "/api/teams-sources", { upn: $("nt-upn").value.trim(), owner: Number($("nt-owner").value) });
      $("nt-upn").value = "";
      toast("Penganjur ditambah. Rakaman akan disemak dalam masa 5 minit.");
      await loadTeams(); await loadAudit();
    } catch (err) { toast(err.message, true); }
  });

  $("save-glossary").addEventListener("click", async () => {
    try {
      const res = await api("PUT", "/api/glossary", { text: $("glossary").value });
      toast(`Glosari disimpan (${res.entries} istilah).`);
      await loadAudit();
    } catch (err) { toast(err.message, true); }
  });

  try {
    $("glossary").value = (await api("GET", "/api/glossary")).text;
    await loadUsers();
    await loadTeams();
    await loadAudit();
  } catch (err) { toast(err.message, true); }
});

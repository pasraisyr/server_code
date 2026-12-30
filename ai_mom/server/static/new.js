// Upload page: create the meeting, stream the recording, open the meeting.
"use strict";

document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("new-form");
  const file = document.getElementById("file");
  const drop = document.getElementById("drop");
  const info = document.getElementById("file-info");
  const maxBytes = Number(form.dataset.maxMb) * 2 ** 20;
  form.querySelector("[name=date]").value = malayDate();

  const showFile = () => {
    const f = file.files[0];
    if (!f) return;
    info.textContent = `${f.name} · ${(f.size / 2 ** 20).toFixed(0)} MB`;
    const title = form.querySelector("[name=title]");
    if (!title.value) title.value = f.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
  };
  file.addEventListener("change", showFile);
  drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", e => {
    e.preventDefault();
    drop.classList.remove("over");
    if (e.dataTransfer.files.length) { file.files = e.dataTransfer.files; showFile(); }
  });

  form.addEventListener("submit", async e => {
    e.preventDefault();
    const f = file.files[0];
    if (!f) return toast("Pilih fail rakaman dahulu.", true);
    if (f.size > maxBytes) return toast(`Fail melebihi had ${form.dataset.maxMb} MB.`, true);
    const submit = document.getElementById("submit");
    submit.disabled = true;
    let id;
    try {
      ({ id } = await api("POST", "/api/meetings", readInfo(form)));
    } catch (err) {
      submit.disabled = false;
      return toast(err.message, true);
    }
    document.getElementById("upload").classList.remove("hidden");
    const bar = document.getElementById("bar"), text = document.getElementById("bar-text");
    try {
      await uploadMedia(id, f, (loaded, total) => {
        bar.value = (100 * loaded) / total;
        text.textContent = `Memuat naik… ${(loaded / 2 ** 20).toFixed(0)} / ${(total / 2 ** 20).toFixed(0)} MB`;
      });
    } catch (err) {
      toast(`Muat naik gagal: ${err.message} Mesyuarat disimpan; cuba lagi dari halaman mesyuarat.`, true);
      await new Promise(r => setTimeout(r, 3000));
    }
    location.href = `${BASE}/meetings/${id}`;
  });
});

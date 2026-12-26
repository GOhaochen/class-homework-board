/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Copyright (C) 2026 BD1BWG */
(function () {
  "use strict";

  const boot = window.__BOOT__ || {};
  const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];
  const MAX_FONT_SCALE = 1.6;
  const MIN_FONT_SCALE = 0.8;

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function icon(name) {
    return '<svg class="icon" aria-hidden="true"><use href="#icon-' + esc(name) + '"></use></svg>';
  }

  function pad2(value) {
    return String(value).padStart(2, "0");
  }

  function formatBytes(bytes) {
    const size = Number(bytes) || 0;
    if (size < 1024) return size + " B";
    if (size < 1024 * 1024) return (size / 1024).toFixed(0) + " KB";
    return (size / 1024 / 1024).toFixed(1) + " MB";
  }

  function isValidDateValue(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ""));
    if (!match) return false;
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    if (year < 2000 || year > 2100 || month < 1 || month > 12 || day < 1 || day > 31) return false;
    const check = new Date(year, month - 1, day);
    return check.getFullYear() === year && check.getMonth() === month - 1 && check.getDate() === day;
  }

  function isValidTimeValue(value) {
    return /^([01]\d|2[0-3]):[0-5]\d$/.test(String(value || ""));
  }

  function extensionOf(name) {
    const match = /\.([^.]+)$/.exec(String(name || ""));
    return match ? "." + match[1].toLowerCase() : "";
  }

  const state = {
    ready: false,
    data: null,
    subjects: [],
    levels: [],
    subjectMap: {},
    levelMap: {},
    presets: [],
    scope: "subject",
    subject: "chinese",
    level: "AB",
    presetId: null,
    files: [],
    submitting: false,
    success: false,
    class_name: "",
    defaultDueDate: "",
    defaultDueTime: "07:50",
    allowed: new Set(),
    maxFiles: 8,
    maxFileSize: 40 * 1024 * 1024,
    dateKey: "",
  };

  let el = {};

  function cacheElements() {
    el = {
      form: $("#uploadForm"),
      className: $("#uploadClassName"),
      date: $("#uploadDate"),
      intro: $(".upload-intro"),
      scope: $("#uploadScope"),
      scopeHelp: $("#uploadScopeHelp"),
      subjectField: $("#uploadSubjectField"),
      subjects: $("#uploadSubjects"),
      levelField: $("#uploadLevelField"),
      level: $("#uploadLevel"),
      presets: $("#uploadPresets"),
      title: $("#uploadTitle"),
      content: $("#uploadContent"),
      due: $("#uploadDue"),
      dueTime: $("#uploadDueTime"),
      dueTimeLabel: $("#uploadDueTimeLabel"),
      dueHint: $("#uploadDueHint"),
      photoPickBtn: $("#photoPickBtn"),
      filePickBtn: $("#filePickBtn"),
      photoInput: $("#photoInput"),
      fileInput: $("#fileInput"),
      fileList: $("#uploadFileList"),
      fileHint: $("#uploadFileHint"),
      error: $("#uploadError"),
      target: $("#uploadTarget"),
      submit: $("#uploadSubmit"),
      success: $("#uploadSuccess"),
      successSummary: $("#uploadSuccessSummary"),
      againBtn: $("#uploadAgainBtn"),
    };
  }

  function showError(message) {
    if (!el.error) return;
    el.error.textContent = message;
    el.error.hidden = false;
    if (typeof el.error.scrollIntoView === "function") {
      el.error.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }

  function hideError() {
    if (!el.error) return;
    el.error.hidden = true;
    el.error.textContent = "";
  }

  function updateClock() {
    const now = new Date();
    if (el.date) {
      el.date.textContent =
        now.getFullYear() + "年" + (now.getMonth() + 1) + "月" + now.getDate() + "日 " +
        WEEKDAYS[now.getDay()];
    }
  }

  function currentSubject() {
    return state.subjectMap[state.subject] || state.subjects[0] || null;
  }

  function hasLevels(subjectKey) {
    const meta = state.subjectMap[subjectKey];
    return Boolean(meta && meta.has_levels);
  }

  function levelLabel(key) {
    const found = state.levelMap[key];
    return found ? found.name : key;
  }

  function currentTargetLabel() {
    if (state.scope === "all") return "全科";
    const subject = currentSubject();
    if (!subject) return "";
    let label = subject.name;
    if (subject.has_levels) label += " · " + levelLabel(state.level);
    return label;
  }

  function updateTarget() {
    if (!el.target) return;
    const target = currentTargetLabel();
    el.target.textContent = target || "尚未选择";
  }

  function applyFontScale() {
    const scale = Math.min(MAX_FONT_SCALE, Math.max(MIN_FONT_SCALE, Number(boot.font_scale) || 1));
    document.documentElement.style.setProperty("--font-scale", String(scale));
  }

  async function loadPublicData() {
    state.ready = false;
    if (el.submit) el.submit.disabled = true;
    try {
      const response = await fetch("/api/public", { cache: "no-store" });
      if (!response.ok) throw new Error("读取上传信息失败。");
      const data = await response.json();
      state.data = data;
      state.subjects = data.subjects || [];
      state.levels = data.levels || [];
      state.subjectMap = Object.fromEntries(state.subjects.map((item) => [item.key, item]));
      state.levelMap = Object.fromEntries(state.levels.map((item) => [item.key, item]));
      state.presets = data.presets || [];
      state.class_name = data.class_name || "";
      state.defaultDueDate = data.default_due_date || "";
      state.defaultDueTime = data.default_due_time || "07:50";
      state.allowed = new Set((data.allowed_extensions || []).map((ext) => String(ext).toLowerCase()));
      state.maxFiles = Number(data.max_files) || 8;
      state.maxFileSize = Number(data.max_file_size) || 40 * 1024 * 1024;
      if (el.fileInput) {
        el.fileInput.accept = Array.from(state.allowed).join(",");
      }
      state.ready = true;
      if (el.className) el.className.textContent = state.class_name || "班级作业板";
      applyDueDefaults();
      if (!state.subjectMap[state.subject]) {
        state.subject = state.subjects.length ? state.subjects[0].key : "chinese";
      }
      if (!state.subjectMap[state.subject]) {
        throw new Error("白板还没有配置科目。");
      }
      if (el.submit) el.submit.disabled = false;
      updateFileHint();
      renderAll();
    } catch (error) {
      state.ready = false;
      if (el.submit) el.submit.disabled = true;
      showError("无法连接班级作业板。请确认手机和电脑连接的是同一个 Wi-Fi，然后刷新页面重试。");
    }
  }

  function renderAll() {
    renderSubjectPicker();
    renderLevelPicker();
    renderPresetChips();
    renderScope();
    renderFileList();
    updateTarget();
  }

  function renderScope() {
    $$("button", el.scope).forEach((button) => {
      const active = button.dataset.scope === state.scope;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    el.subjectField.hidden = state.scope === "all";
    el.levelField.hidden = state.scope === "all" || !hasLevels(state.subject);
    el.scopeHelp.textContent = state.scope === "all"
      ? "全科作业会显示在每一个科目里，不用逐个添加。"
      : "只发布到所选的一个科目。";
  }

  function renderSubjectPicker() {
    el.subjects.innerHTML = state.subjects.map((subject) => {
      const active = state.subject === subject.key;
      return (
        '<button class="subject-option' + (active ? " is-active" : "") + '" type="button"' +
        ' data-subject="' + esc(subject.key) + '" aria-pressed="' + (active ? "true" : "false") + '"' +
        ' style="--subject-color:' + esc(subject.color) + ';--subject-soft:' + esc(subject.soft) + '">' +
        '<span class="mini-tile">' + esc(subject.short) + '</span><span>' + esc(subject.name) + "</span>" +
        "</button>"
      );
    }).join("");
  }

  function renderLevelPicker() {
    $$("button", el.level).forEach((button) => {
      const active = button.dataset.level === state.level;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function renderPresetChips() {
    if (!state.presets.length) {
      el.presets.innerHTML = '<span class="field-hint">还没有快捷预设，直接填写下面的内容就好。</span>';
      return;
    }
    el.presets.innerHTML = state.presets.map((preset) => {
      const active = state.presetId === preset.id;
      let scopeLabel = "全科";
      if (preset.scope === "subject") {
        scopeLabel = preset.subject_name || "单科";
        if (preset.level_name) scopeLabel += " · " + preset.level_name;
      }
      return (
        '<button class="preset-chip' + (active ? " is-active" : "") + '" type="button"' +
        ' data-preset-id="' + preset.id + '">' +
        "<span>" + esc(preset.name) + '</span><span class="chip-scope">' + esc(scopeLabel) + "</span>" +
        "</button>"
      );
    }).join("");
  }

  function renderFileList() {
    if (!state.files.length) {
      el.fileList.innerHTML = "";
      el.fileList.hidden = true;
      return;
    }
    el.fileList.hidden = false;
    el.fileList.innerHTML = state.files.map((entry, index) => {
      const file = entry.file;
      const thumb = entry.previewUrl
        ? '<img src="' + esc(entry.previewUrl) + '" alt="">'
        : icon("file");
      return (
        '<div class="upload-file-item">' +
        '<span class="upload-file-thumb">' + thumb + "</span>" +
        '<span class="upload-file-info">' +
        '<span class="upload-file-name">' + esc(file.name) + "</span>" +
        '<span class="upload-file-size">' + formatBytes(file.size) + "</span>" +
        "</span>" +
        '<button class="upload-file-remove" type="button" data-remove-file="' + index + '" aria-label="移除 ' + esc(file.name) + '">' +
        icon("x") +
        "</button>" +
        "</div>"
      );
    }).join("");
    updateFileHint();
  }

  function updateFileHint() {
    if (!el.fileHint) return;
    const count = state.files.length;
    const base = "单个文件不超过 " + Math.round(state.maxFileSize / 1024 / 1024) + " MB，每次最多 " + state.maxFiles + " 个文件。";
    el.fileHint.textContent = count ? "已选择 " + count + " 个文件 · " + base : base;
  }

  function resetFiles() {
    state.files.forEach((entry) => {
      if (entry.previewUrl) URL.revokeObjectURL(entry.previewUrl);
    });
    state.files = [];
    if (el.photoInput) el.photoInput.value = "";
    if (el.fileInput) el.fileInput.value = "";
    renderFileList();
  }

  function addFiles(fileList) {
    const incoming = Array.from(fileList || []);
    if (!incoming.length) return;
    hideError();
    let error = "";
    incoming.forEach((file) => {
      if (state.files.length >= state.maxFiles) {
        error = "每次最多上传 " + state.maxFiles + " 个文件。";
        return;
      }
      const ext = extensionOf(file.name);
      if (state.allowed.size && !state.allowed.has(ext)) {
        error = "「" + file.name + "」的类型不支持。";
        return;
      }
      if (file.size <= 0) {
        error = "「" + file.name + "」是空文件。";
        return;
      }
      if (file.size > state.maxFileSize) {
        error = "「" + file.name + "」超过 " + Math.round(state.maxFileSize / 1024 / 1024) + " MB。";
        return;
      }
      const duplicate = state.files.some((entry) => (
        entry.file.name === file.name &&
        entry.file.size === file.size &&
        entry.file.lastModified === file.lastModified
      ));
      if (duplicate) return;
      const isImage = file.type && file.type.startsWith("image/") && !/[.](heic|heif)$/i.test(file.name);
      state.files.push({ file, previewUrl: isImage ? URL.createObjectURL(file) : null });
    });
    if (error) showError(error);
    renderFileList();
    updateFileHint();
  }

  function selectScope(scope) {
    state.scope = scope;
    state.presetId = null;
    hideError();
    renderScope();
    renderPresetChips();
    updateTarget();
  }

  function selectSubject(subjectKey) {
    if (!state.subjectMap[subjectKey]) return;
    state.subject = subjectKey;
    state.presetId = null;
    if (!hasLevels(subjectKey)) state.level = "AB";
    else if (!["A", "B", "AB"].includes(state.level)) state.level = "AB";
    hideError();
    renderSubjectPicker();
    renderScope();
    renderLevelPicker();
    renderPresetChips();
    updateTarget();
  }

  function selectLevel(level) {
    if (!["A", "B", "AB"].includes(level)) return;
    state.level = level;
    state.presetId = null;
    hideError();
    renderLevelPicker();
    renderPresetChips();
    updateTarget();
  }

  function applyPreset(preset) {
    if (!preset) return;
    state.presetId = preset.id;
    state.scope = preset.scope;
    if (preset.scope === "subject") {
      if (preset.subject && state.subjectMap[preset.subject]) state.subject = preset.subject;
      state.level = preset.level || "AB";
    } else if (!state.subjectMap[state.subject] && state.subjects.length) {
      state.subject = state.subjects[0].key;
    }
    if (el.title) el.title.value = preset.name;
    hideError();
    renderScope();
    renderSubjectPicker();
    renderLevelPicker();
    renderPresetChips();
    updateTarget();
    if (el.title) {
      el.title.focus();
      el.title.setSelectionRange(el.title.value.length, el.title.value.length);
    }
  }

  function applyDueDefaults() {
    const time = state.defaultDueTime || "07:50";
    if (el.due) {
      el.due.value = state.defaultDueDate || "";
      el.due.dataset.lastValid = el.due.value;
    }
    if (el.dueTime) {
      el.dueTime.value = time;
      el.dueTime.dataset.lastValid = time;
    }
    if (el.dueTimeLabel) el.dueTimeLabel.textContent = "默认 " + time;
    if (el.dueHint) {
      el.dueHint.textContent =
        "截止日期默认取下一个工作日，并按设置中的默认时间（" + time + "）截止；周末和法定节假日自动顺延。";
    }
  }

  function validateForm() {
    if (!state.ready) {
      showError("页面还没有准备好，请刷新后重试。");
      return false;
    }
    if (state.scope === "subject" && !state.subjectMap[state.subject]) {
      showError("请选择科目。");
      return false;
    }
    if (state.scope === "subject" && hasLevels(state.subject) && !["A", "B", "AB"].includes(state.level)) {
      showError("请选择 A 层、B 层或 A/B 通用。");
      return false;
    }
    if (!el.title.value.trim()) {
      showError("请填写作业标题。");
      el.title.focus();
      return false;
    }
    if (el.due && el.due.value && !isValidDateValue(el.due.value)) {
      showError("截止日期无效：年份需为 4 位数（2000–2100），且日期需真实存在。");
      el.due.focus();
      return false;
    }
    if (el.dueTime && el.dueTime.value && !isValidTimeValue(el.dueTime.value)) {
      showError("截止时间无效：请输入 24 小时制 HH:MM（00:00–23:59）。");
      el.dueTime.focus();
      return false;
    }
    return true;
  }

  async function submitForm(event) {
    if (event) event.preventDefault();
    if (state.submitting) return;
    hideError();
    if (!validateForm()) return;
    const formData = new FormData();
    formData.append("title", el.title.value.trim());
    formData.append("content", el.content.value.trim());
    formData.append("scope", state.scope);
    if (state.scope === "subject") {
      formData.append("subject", state.subject);
      if (hasLevels(state.subject)) formData.append("level", state.level);
    }
    formData.append("due_date", el.due.value || "");
    formData.append("due_time", el.dueTime ? el.dueTime.value || "" : "");
    state.files.forEach((entry) => formData.append("files", entry.file, entry.file.name));

    state.submitting = true;
    const originalLabel = el.submit.innerHTML;
    el.submit.disabled = true;
    el.submit.classList.add("is-busy");
    el.submit.innerHTML = icon("upload") + "<span>上传中…</span>";
    if (el.photoPickBtn) el.photoPickBtn.disabled = true;
    if (el.filePickBtn) el.filePickBtn.disabled = true;
    try {
      const response = await fetch("/api/assignments", {
        method: "POST",
        headers: { "X-Homework-Board": "1" },
        body: formData,
      });
      let data = null;
      const text = await response.text();
      if (text) {
        try {
          data = JSON.parse(text);
        } catch (error) {
          data = null;
        }
      }
      if (!response.ok) {
        throw new Error((data && data.error) || "上传失败，请稍后重试。");
      }
      const target = currentTargetLabel();
      const count = state.files.length;
      if (el.successSummary) {
        el.successSummary.textContent =
          "「" + target + "」《" + el.title.value.trim() + "》已经显示在教室白板上" +
          (count ? "，共 " + count + " 个附件。" : "。");
      }
      state.success = true;
      resetAfterSuccess();
      if (el.form) el.form.hidden = true;
      if (el.intro) el.intro.hidden = true;
      if (el.success) el.success.hidden = false;
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (error) {
      showError(error.message || "上传失败，请稍后重试。");
    } finally {
      state.submitting = false;
      el.submit.disabled = false;
      el.submit.classList.remove("is-busy");
      el.submit.innerHTML = originalLabel;
      if (el.photoPickBtn) el.photoPickBtn.disabled = false;
      if (el.filePickBtn) el.filePickBtn.disabled = false;
      updateFileHint();
    }
  }

  function resetAfterSuccess() {
    state.presetId = null;
    resetFiles();
    if (el.title) el.title.value = "";
    if (el.content) el.content.value = "";
    applyDueDefaults();
    renderPresetChips();
  }

  function resetForNext() {
    state.success = false;
    state.presetId = null;
    resetFiles();
    if (el.title) el.title.value = "";
    if (el.content) el.content.value = "";
    applyDueDefaults();
    hideError();
    renderAll();
    if (el.success) el.success.hidden = true;
    if (el.form) el.form.hidden = false;
    if (el.intro) el.intro.hidden = false;
    window.scrollTo({ top: 0, behavior: "smooth" });
    if (el.title) el.title.focus();
  }

  function wireEvents() {
    el.scope.addEventListener("click", (event) => {
      const button = event.target.closest("[data-scope]");
      if (button) selectScope(button.dataset.scope);
    });
    el.subjects.addEventListener("click", (event) => {
      const button = event.target.closest("[data-subject]");
      if (button) selectSubject(button.dataset.subject);
    });
    el.level.addEventListener("click", (event) => {
      const button = event.target.closest("[data-level]");
      if (button) selectLevel(button.dataset.level);
    });
    el.presets.addEventListener("click", (event) => {
      const button = event.target.closest("[data-preset-id]");
      if (!button) return;
      const preset = state.presets.find((item) => item.id === Number(button.dataset.presetId));
      if (preset) applyPreset(preset);
    });
    el.filePickBtn.addEventListener("click", () => el.fileInput.click());
    el.photoPickBtn.addEventListener("click", () => el.photoInput.click());
    el.photoInput.addEventListener("change", () => {
      addFiles(el.photoInput.files);
      el.photoInput.value = "";
    });
    el.fileInput.addEventListener("change", () => {
      addFiles(el.fileInput.files);
      el.fileInput.value = "";
    });
    el.fileList.addEventListener("click", (event) => {
      const button = event.target.closest("[data-remove-file]");
      if (!button) return;
      const index = Number(button.dataset.removeFile);
      const entry = state.files[index];
      if (!entry) return;
      if (entry.previewUrl) URL.revokeObjectURL(entry.previewUrl);
      state.files.splice(index, 1);
      hideError();
      renderFileList();
    });
    const normalizeDue = (input, kind) => {
      if (!input) return;
      const badInput = Boolean(input.validity && input.validity.badInput);
      const valid = kind === "date" ? isValidDateValue(input.value) : isValidTimeValue(input.value);
      if (badInput || (input.value && !valid)) {
        input.value = input.dataset.lastValid || (kind === "date" ? state.defaultDueDate : state.defaultDueTime) || "";
        showError(
          kind === "date"
            ? "截止日期无效：年份需为 4 位数（2000–2100），且日期需真实存在；已恢复上一次有效日期。"
            : "截止时间无效：请输入 00:00–23:59；已恢复上一次有效时间。"
        );
      } else if (!input.value) {
        input.dataset.lastValid = "";
        hideError();
      } else {
        input.dataset.lastValid = input.value;
        hideError();
      }
    };
    [el.due, el.dueTime].forEach((input, index) => {
      if (!input) return;
      const kind = index === 0 ? "date" : "time";
      input.addEventListener("change", () => normalizeDue(input, kind));
      input.addEventListener("blur", () => normalizeDue(input, kind));
      input.addEventListener("input", () => {
        if (input.value && (kind === "date" ? isValidDateValue(input.value) : isValidTimeValue(input.value))) {
          input.dataset.lastValid = input.value;
          hideError();
        }
      });
    });
    el.form.addEventListener("submit", submitForm);
    el.form.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.target.tagName !== "INPUT") return;
      if (event.target.type === "file" || event.target.type === "date") return;
      event.preventDefault();
      if (event.target === el.title) el.content.focus();
    });
    el.againBtn.addEventListener("click", resetForNext);
  }

  function init() {
    cacheElements();
    applyFontScale();
    updateClock();
    window.setInterval(updateClock, 1000);
    wireEvents();
    loadPublicData();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

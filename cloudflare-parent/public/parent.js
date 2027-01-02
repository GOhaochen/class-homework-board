/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Copyright (C) 2026 BD1BWG */
(function () {
  "use strict";

  const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];
  const CACHE_PREFIX = "class-homework-parent:snapshot:";
  const REFRESH_MS = 60000;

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

  function pad2(value) {
    return String(value).padStart(2, "0");
  }

  function icon(name) {
    return '<svg viewBox="0 0 24 24" aria-hidden="true">' + SVG_PATHS[name] + "</svg>";
  }

  const SVG_PATHS = {
    file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6"/>',
    lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="M21 15l-5-5L5 20"/>',
  };

  const state = {
    token: "",
    snapshot: null,
    loading: false,
    loadedOnce: false,
    invalid: false,
    notSynced: false,
    error: "",
    refreshTimer: null,
    dueTimer: null,
    lightbox: { images: [], index: 0, open: false },
    pointer: null,
  };

  function tokenFromLocation() {
    const parts = window.location.pathname.split("/").filter(Boolean);
    if (parts.length >= 2 && parts[0] === "p") {
      try {
        return decodeURIComponent(parts[1]);
      } catch (error) {
        return "";
      }
    }
    // Fallback for direct /parent.html?token=... links.
    const queryToken = new URLSearchParams(window.location.search).get("token");
    if (queryToken) return queryToken;
    return "";
  }

  function cacheKey() {
    return CACHE_PREFIX + state.token;
  }

  function readCache() {
    if (!state.token) return null;
    try {
      const raw = window.localStorage.getItem(cacheKey());
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed && parsed.data && Array.isArray(parsed.data.assignments)) return parsed;
    } catch (error) {
      /* localStorage 不可用时视为无缓存 */
    }
    return null;
  }

  function writeCache(data) {
    try {
      window.localStorage.setItem(cacheKey(), JSON.stringify({ savedAt: Date.now(), data }));
    } catch (error) {
      /* 忽略无痕模式/配额错误 */
    }
  }

  function clearCache() {
    try {
      window.localStorage.removeItem(cacheKey());
    } catch (error) {
      /* ignore */
    }
  }

  // ------------------------------------------------------------------
  // Date helpers (parent's local time; target users are in China)
  // ------------------------------------------------------------------
  function parseDateOnly(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ""));
    if (!match) return null;
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    if (year < 2000 || year > 2100 || month < 1 || month > 12 || day < 1 || day > 31) return null;
    const date = new Date(year, month - 1, day);
    if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return null;
    return date;
  }

  function dateKey(date) {
    const value = date || new Date();
    return [value.getFullYear(), pad2(value.getMonth() + 1), pad2(value.getDate())].join("-");
  }

  function isValidTime(value) {
    return /^([01]\d|2[0-3]):[0-5]\d$/.test(String(value || ""));
  }

  function formatFullDate(value) {
    const date = value instanceof Date ? value : parseDateOnly(value);
    if (!date) return "";
    return date.getFullYear() + "年" + (date.getMonth() + 1) + "月" + date.getDate() + "日 " + WEEKDAYS[date.getDay()];
  }

  function formatMonthDay(value) {
    const date = value instanceof Date ? value : parseDateOnly(value);
    if (!date) return "";
    return (date.getMonth() + 1) + "月" + date.getDate() + "日";
  }

  function formatClock(value) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return pad2(date.getHours()) + ":" + pad2(date.getMinutes());
  }

  function formatSyncTime(value) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    const today = dateKey(new Date());
    if (dateKey(date) === today) return "今天 " + formatClock(date);
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    if (dateKey(date) === dateKey(yesterday)) return "昨天 " + formatClock(date);
    if (date.getFullYear() === new Date().getFullYear()) {
      return (date.getMonth() + 1) + "月" + date.getDate() + "日 " + formatClock(date);
    }
    return date.getFullYear() + "年" + (date.getMonth() + 1) + "月" + date.getDate() + "日 " + formatClock(date);
  }

  function dueTimestamp(assignment) {
    const day = parseDateOnly(assignment.due_date);
    if (!day) return null;
    if (isValidTime(assignment.due_time)) {
      const parts = String(assignment.due_time).split(":").map(Number);
      return new Date(day.getFullYear(), day.getMonth(), day.getDate(), parts[0], parts[1], 0, 0).getTime();
    }
    return new Date(day.getFullYear(), day.getMonth(), day.getDate(), 23, 59, 59, 999).getTime();
  }

  function isOverdue(assignment, nowMs) {
    const at = dueTimestamp(assignment);
    if (at === null) return false;
    return (nowMs || Date.now()) >= at;
  }

  function dueInfo(assignment, nowMs) {
    const date = parseDateOnly(assignment.due_date);
    if (!date) return null;
    if (isOverdue(assignment, nowMs)) {
      const clock = isValidTime(assignment.due_time) ? " " + assignment.due_time : "";
      return { text: "已截止 " + formatMonthDay(assignment.due_date) + clock, cls: "is-overdue", overdue: true };
    }
    const now = new Date(nowMs || Date.now());
    const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const diff = Math.round((date.getTime() - todayStart.getTime()) / 86400000);
    const clock = isValidTime(assignment.due_time) ? " " + assignment.due_time : "";
    if (diff === 0) return { text: "今天" + clock + " 截止", cls: "is-today", overdue: false };
    if (diff === 1) return { text: "明天" + clock + " 截止", cls: "is-soon", overdue: false };
    return { text: formatMonthDay(assignment.due_date) + clock + " 截止", cls: "", overdue: false };
  }

  // ------------------------------------------------------------------
  // Rendering
  // ------------------------------------------------------------------
  // The parent portal deliberately shows only active (unexpired) homework.
  // Expired assignments stay on the teacher's board; the Cloudflare API and
  // the snapshot builder also filter them out, so this is a third safety net
  // for cached/legacy snapshots and for deadlines that pass while the page is
  // open.
  function sortedAssignments(assignments) {
    const now = Date.now();
    return assignments
      .filter((item) => !isOverdue(item, now))
      .sort((a, b) => {
        const at = dueTimestamp(a);
        const bt = dueTimestamp(b);
        if (at === null && bt === null) return Number(b.id) - Number(a.id);
        if (at === null) return 1;
        if (bt === null) return -1;
        if (at !== bt) return at - bt;
        return Number(b.id) - Number(a.id);
      });
  }

  function attachmentImages(item) {
    return (item.attachments || []).filter((att) => att && att.is_image && att.image_url);
  }

  function attachmentFiles(item) {
    return (item.attachments || []).filter((att) => att && !att.is_image);
  }

  function safeColor(value, fallback) {
    return /^#[0-9a-fA-F]{6}$/.test(String(value || "")) ? value : fallback;
  }

  // Subject tags keep the real category soft/accent colours, but the accent
  // text is darkened just enough to clear WCAG AA on its own soft background
  // (chemistry/biology/geography/history/politics accents are otherwise 3.3–4.4:1).
  function hexToRgb(value) {
    const hex = String(value || "").replace("#", "");
    return [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)];
  }

  function channelLuminance(channel) {
    const c = channel / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  }

  function colorLuminance(rgb) {
    return 0.2126 * channelLuminance(rgb[0]) + 0.7152 * channelLuminance(rgb[1]) + 0.0722 * channelLuminance(rgb[2]);
  }

  function contrastRatio(a, b) {
    const high = Math.max(colorLuminance(a), colorLuminance(b));
    const low = Math.min(colorLuminance(a), colorLuminance(b));
    return (high + 0.05) / (low + 0.05);
  }

  function rgbHex(rgb) {
    return "#" + rgb.map((part) => Math.max(0, Math.min(255, Math.round(part))).toString(16).padStart(2, "0")).join("");
  }

  function readableSubjectInk(color, soft) {
    const base = hexToRgb(safeColor(color, "#1B4D3F"));
    const bg = hexToRgb(safeColor(soft, "#E4EFEA"));
    let ink = base;
    for (let step = 0; step <= 12; step += 1) {
      const factor = 1 - step * 0.025;
      ink = base.map((channel) => channel * factor);
      if (contrastRatio(ink, bg) >= 4.5) break;
    }
    return rgbHex(ink);
  }

  function cardHtml(item, index) {
    const due = dueInfo(item);
    const subjectColor = safeColor(item.subject_color, "#1B4D3F");
    const subjectSoft = safeColor(item.subject_soft, "#E4EFEA");
    const subjectInk = readableSubjectInk(subjectColor, subjectSoft);
    const tags = [];
    tags.push('<span class="tag tag-subject">' + esc(item.scope === "all" ? "全科" : (item.subject_name || "作业")) + "</span>");
    if (item.level_name) tags.push('<span class="tag tag-level">' + esc(item.level_name) + "</span>");
    if (item.locked) tags.push('<span class="tag tag-locked">' + icon("lock") + "已锁定</span>");
    const images = attachmentImages(item);
    const files = attachmentFiles(item);
    const shownImages = images.slice(0, 3);
    const more = images.length - shownImages.length;
    const imagesClass = images.length === 1 ? " single" : (images.length === 2 ? " double" : "");
    const imageHtml = shownImages.length
      ? '<div class="card-images' + imagesClass + '">' + shownImages.map((att, imageIndex) => (
          '<button class="card-image-btn" type="button" data-image-open="' + esc(item.id) + '" data-image-index="' + imageIndex + '"' +
          ' aria-label="查看图片 ' + esc(att.name || "作业图片") + '">' +
          '<img loading="lazy" decoding="async" src="' + esc(att.image_url) + '" alt="' + esc(att.name || "作业图片") + '">' +
          (more > 0 && imageIndex === shownImages.length - 1 ? '<span class="card-image-more">+' + more + "</span>" : "") +
          "</button>"
        )).join("") + "</div>"
      : "";
    const contentHtml = item.content
      ? '<p class="card-content">' + esc(item.content) + "</p>"
      : "";
    const filesLine = files.length
      ? '<span class="card-files">' + icon("file") + "<span>另有 " + files.length + " 个文件（仅在校内查看）</span></span>"
      : "";
    return (
      '<article class="card" style="--subject-color:' + esc(subjectColor) +
      ";--subject-soft:" + esc(subjectSoft) + ";--subject-ink:" + esc(subjectInk) + '">' +
      '<div class="card-head"><div class="tags">' + tags.join("") + "</div>" +
      (due ? '<span class="due-time ' + esc(due.cls) + '">' + esc(due.text) + "</span>" : "") +
      "</div>" +
      '<h3 class="card-title">' + esc(item.title || "作业") + "</h3>" +
      contentHtml +
      imageHtml +
      (filesLine ? '<div class="card-foot">' + filesLine + "</div>" : "") +
      "</article>"
    );
  }

  function updateSyncText(snapshot, cached) {
    const syncChip = $("#syncChip");
    const syncText = $("#syncText");
    if (!snapshot) return;
    const stamp = snapshot.synced_at || snapshot.generated_at;
    const label = stamp ? formatSyncTime(stamp) : "";
    const shortLabel = label.replace(/^今天\s+/, "");
    if (cached) {
      if (syncChip) syncChip.classList.add("is-stale");
      if (syncText) syncText.textContent = label ? "上次缓存 " + label : "显示上次缓存";
    } else {
      if (syncChip) syncChip.classList.remove("is-stale");
      if (syncText) syncText.textContent = label ? "同步于 " + shortLabel : "已同步";
    }
  }

  function hideStateSections() {
    ["loadingSection", "errorSection", "emptySection"].forEach((id) => {
      const node = document.getElementById(id);
      if (node) node.hidden = true;
    });
  }

  function render() {
    const snapshot = state.snapshot;
    if (!snapshot) return;
    hideStateSections();
    const className = snapshot.class_name || "作业查看";
    const title = $("#className");
    if (title) title.textContent = className;
    document.title = className + " · 作业";
    const active = sortedAssignments(snapshot.assignments || []);
    const activeCount = $("#activeCount");
    const activeStat = $("#activeStat");
    if (activeCount) activeCount.textContent = String(active.length);
    if (activeStat) activeStat.hidden = false;
    const activeSection = $("#activeSection");
    const activeList = $("#activeList");
    if (activeList) activeList.innerHTML = active.map((item, index) => cardHtml(item, index)).join("");
    if (activeSection) activeSection.hidden = active.length === 0;
    if (active.length === 0) {
      const emptySection = $("#emptySection");
      const emptyTitle = $("#emptyTitle");
      const emptyMessage = $("#emptyMessage");
      const emptyRetry = $("#emptyRetryBtn");
      if (emptyTitle) emptyTitle.textContent = "暂无待完成作业";
      if (emptyMessage) emptyMessage.textContent = "已截止的作业不会显示；有新作业时会自动更新。";
      if (emptyRetry) emptyRetry.hidden = true;
      if (emptySection) emptySection.hidden = false;
    }
    updateSyncText(snapshot, false);
    const notice = $("#notice");
    if (notice) notice.hidden = true;
    scheduleDueRefresh();
    scheduleAutoRefresh();
  }

  function showError(message, options) {
    const opts = options || {};
    hideStateSections();
    const activeSection = $("#activeSection");
    if (activeSection) activeSection.hidden = true;
    if (state.dueTimer) {
      window.clearTimeout(state.dueTimer);
      state.dueTimer = null;
    }
    const errorSection = $("#errorSection");
    const errorTitle = $("#errorTitle");
    const errorMessage = $("#errorMessage");
    // The count is unknown when the first load fails; don't show a fake 0.
    const activeStat = $("#activeStat");
    if (activeStat) activeStat.hidden = true;
    if (errorTitle) errorTitle.textContent = opts.title || "暂时无法读取作业";
    if (errorMessage) errorMessage.textContent = message || "请检查网络后重试。";
    if (errorSection) errorSection.hidden = false;
    const syncText = $("#syncText");
    if (syncText) syncText.textContent = "连接失败";
    const syncChip = $("#syncChip");
    if (syncChip) syncChip.classList.add("is-stale");
    const notice = $("#notice");
    if (notice) notice.hidden = true;
  }

  function showEmptySynced() {
    hideStateSections();
    const activeSection = $("#activeSection");
    if (activeSection) activeSection.hidden = true;
    const emptySection = $("#emptySection");
    const emptyTitle = $("#emptyTitle");
    const emptyMessage = $("#emptyMessage");
    const emptyRetry = $("#emptyRetryBtn");
    if (emptyTitle) emptyTitle.textContent = "老师还没有同步作业";
    if (emptyMessage) emptyMessage.textContent = "同步后这里会自动显示；页面会定时刷新，也可以点右上角“刷新”。";
    if (emptyRetry) emptyRetry.hidden = false;
    if (emptySection) emptySection.hidden = false;
    const activeCount = $("#activeCount");
    const activeStat = $("#activeStat");
    if (activeCount) activeCount.textContent = "0";
    if (activeStat) activeStat.hidden = false;
    const notice = $("#notice");
    if (notice) notice.hidden = true;
    const syncText = $("#syncText");
    if (syncText) syncText.textContent = "尚未同步";
    const className = $("#className");
    if (className) className.textContent = "作业查看";
    scheduleAutoRefresh();
  }

  function showInvalidLink() {
    clearCache();
    state.invalid = true;
    state.snapshot = null;
    showError("链接无效或已更新，请联系老师获取新的链接。", { title: "链接已失效" });
    const retry = $("#retryBtn");
    if (retry) retry.hidden = true;
    const syncText = $("#syncText");
    if (syncText) syncText.textContent = "链接已失效";
  }

  // ------------------------------------------------------------------
  // Data loading
  // ------------------------------------------------------------------
  function cacheSnapshot() {
    const cached = readCache();
    if (!cached || !cached.data) return false;
    state.snapshot = cached.data;
    state.notSynced = false;
    state.invalid = false;
    state.error = "";
    hideStateSections();
    render();
    updateSyncText(cached.data, true);
    const notice = $("#notice");
    if (notice) {
      notice.hidden = false;
      notice.classList.remove("is-error");
      notice.textContent = "网络不太稳定，当前显示的是上次缓存内容；恢复连接后会自动更新。";
    }
    const syncText = $("#syncText");
    if (syncText) syncText.textContent = "上次缓存 " + (cached.data.synced_at ? formatSyncTime(cached.data.synced_at) : "内容");
    return true;
  }

  async function loadSnapshot(options) {
    const opts = options || {};
    if (state.loading) return;
    if (state.invalid && !opts.manual) return;
    if (!state.token) {
      showInvalidLink();
      return;
    }
    state.loading = true;
    state.invalid = false;
    const refreshBtn = $("#refreshBtn");
    if (refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.classList.add("is-loading");
    }
    if (!state.loadedOnce && !state.snapshot) {
      hideStateSections();
      const loading = $("#loadingSection");
      if (loading) loading.hidden = false;
    }
    try {
      const response = await fetch("/api/parent/" + encodeURIComponent(state.token), {
        cache: "no-store",
        headers: { Accept: "application/json" },
        credentials: "omit",
        referrerPolicy: "no-referrer",
      });
      if (response.status === 401 || response.status === 403) {
        showInvalidLink();
        return;
      }
      if (response.status === 404) {
        state.snapshot = null;
        state.notSynced = true;
        state.loadedOnce = true;
        clearCache();
        showEmptySynced();
        return;
      }
      if (!response.ok) throw new Error("作业读取失败（" + response.status + "）");
      const data = await response.json();
      if (!data || !Array.isArray(data.assignments)) throw new Error("作业数据格式不正确。");
      state.snapshot = data;
      state.loadedOnce = true;
      state.notSynced = false;
      state.error = "";
      writeCache(data);
      hideStateSections();
      render();
      const notice = $("#notice");
      if (notice) notice.hidden = true;
    } catch (error) {
      const message = error && error.message ? error.message : "网络连接失败。";
      state.error = message;
      if (state.snapshot) {
        updateSyncText(state.snapshot, true);
        const notice = $("#notice");
        if (notice) {
          notice.hidden = false;
          notice.classList.remove("is-error");
          notice.textContent = "网络不太稳定，未能刷新；当前显示上次内容，稍后会自动重试。";
        }
      } else if (cacheSnapshot()) {
        /* rendered cached content */
      } else {
        showError("请检查手机网络后重试；如果一直无法打开，请联系老师。", { title: "暂时无法读取作业" });
      }
    } finally {
      state.loading = false;
      if (refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.classList.remove("is-loading");
      }
    }
  }

  // Re-render locally when the nearest deadline passes so an assignment
  // disappears immediately even if the school computer is already off and the
  // cloud snapshot has not been updated yet.
  function scheduleDueRefresh() {
    if (state.dueTimer) {
      window.clearTimeout(state.dueTimer);
      state.dueTimer = null;
    }
    if (!state.snapshot) return;
    const now = Date.now();
    let next = null;
    (state.snapshot.assignments || []).forEach((item) => {
      if (isOverdue(item, now)) return;
      const at = dueTimestamp(item);
      if (at !== null && at > now && (next === null || at < next)) next = at;
    });
    if (next === null) return;
    const delay = Math.max(200, Math.min(next - now + 60, 24 * 3600 * 1000));
    state.dueTimer = window.setTimeout(() => {
      state.dueTimer = null;
      if (state.snapshot) render();
    }, delay);
  }

  function scheduleAutoRefresh() {
    if (state.refreshTimer) window.clearInterval(state.refreshTimer);
    state.refreshTimer = window.setInterval(() => {
      if (document.hidden || state.lightbox.open) return;
      loadSnapshot({ auto: true });
    }, REFRESH_MS);
  }

  // ------------------------------------------------------------------
  // Lightbox
  // ------------------------------------------------------------------
  function assignmentById(id) {
    return (state.snapshot && state.snapshot.assignments || []).find((item) => String(item.id) === String(id));
  }

  function openLightbox(assignmentId, index) {
    const assignment = assignmentById(assignmentId);
    if (!assignment) return;
    const images = attachmentImages(assignment);
    if (!images.length) return;
    state.lightbox.images = images;
    state.lightbox.index = Math.max(0, Math.min(images.length - 1, Number(index) || 0));
    state.lightbox.open = true;
    state.lightbox.assignmentTitle = assignment.title || "作业图片";
    renderLightbox();
    const box = $("#lightbox");
    if (box) box.hidden = false;
    document.body.style.overflow = "hidden";
    const close = $("#lightboxClose");
    if (close) close.focus();
  }

  function renderLightbox() {
    const { images, index, assignmentTitle } = state.lightbox;
    const image = images[index];
    if (!image) return;
    const img = $("#lightboxImage");
    if (img) {
      img.src = image.image_url;
      img.alt = image.name || "作业图片";
    }
    const caption = $("#lightboxCaption");
    if (caption) caption.textContent = (assignmentTitle ? assignmentTitle + "：" : "") + (image.name || "图片") + "（" + (index + 1) + "/" + images.length + "）";
    const prev = $("#lightboxPrev");
    const next = $("#lightboxNext");
    if (prev) prev.hidden = images.length <= 1;
    if (next) next.hidden = images.length <= 1;
    const hint = $("#lightboxHint");
    if (hint) hint.hidden = images.length <= 1;
  }

  function closeLightbox() {
    state.lightbox.open = false;
    state.lightbox.images = [];
    const box = $("#lightbox");
    if (box) box.hidden = true;
    const img = $("#lightboxImage");
    if (img) img.removeAttribute("src");
    document.body.style.overflow = "";
  }

  function stepLightbox(delta) {
    const total = state.lightbox.images.length;
    if (!state.lightbox.open || total <= 1) return;
    state.lightbox.index = (state.lightbox.index + delta + total) % total;
    renderLightbox();
  }

  // ------------------------------------------------------------------
  // Events / init
  // ------------------------------------------------------------------
  function updateDateLine() {
    const node = $("#heroDate");
    if (node) node.textContent = formatFullDate(new Date());
  }

  function wireEvents() {
    const refreshBtn = $("#refreshBtn");
    if (refreshBtn) refreshBtn.addEventListener("click", () => loadSnapshot({ manual: true }));
    const retryBtn = $("#retryBtn");
    if (retryBtn) retryBtn.addEventListener("click", () => loadSnapshot({ manual: true }));
    const emptyRetry = $("#emptyRetryBtn");
    if (emptyRetry) emptyRetry.addEventListener("click", () => loadSnapshot({ manual: true }));

    const main = $("#main");
    if (main) {
      main.addEventListener("click", (event) => {
        const trigger = event.target.closest("[data-image-open]");
        if (!trigger) return;
        event.preventDefault();
        openLightbox(trigger.dataset.imageOpen, Number(trigger.dataset.imageIndex));
      });
    }

    const lightbox = $("#lightbox");
    if (lightbox) {
      lightbox.addEventListener("click", (event) => {
        if (event.target.closest("[data-lightbox-close]")) closeLightbox();
      });
      const close = $("#lightboxClose");
      if (close) close.addEventListener("click", closeLightbox);
      const prev = $("#lightboxPrev");
      if (prev) prev.addEventListener("click", (event) => { event.stopPropagation(); stepLightbox(-1); });
      const next = $("#lightboxNext");
      if (next) next.addEventListener("click", (event) => { event.stopPropagation(); stepLightbox(1); });
      lightbox.addEventListener("pointerdown", (event) => {
        if (event.pointerType === "mouse") return;
        if (event.target.closest("button")) return;
        state.pointer = { x: event.clientX, y: event.clientY };
      });
      lightbox.addEventListener("pointerup", (event) => {
        const start = state.pointer;
        state.pointer = null;
        if (!start) return;
        const dx = event.clientX - start.x;
        const dy = event.clientY - start.y;
        if (Math.abs(dx) < 44 || Math.abs(dx) < Math.abs(dy) * 1.3) return;
        stepLightbox(dx < 0 ? 1 : -1);
      });
      lightbox.addEventListener("pointercancel", () => { state.pointer = null; });
    }

    document.addEventListener("keydown", (event) => {
      if (!state.lightbox.open) return;
      if (event.key === "Escape") { event.preventDefault(); closeLightbox(); }
      else if (event.key === "ArrowLeft") { event.preventDefault(); stepLightbox(-1); }
      else if (event.key === "ArrowRight") { event.preventDefault(); stepLightbox(1); }
    });

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && state.loadedOnce && !state.invalid && !state.notSynced && !state.lightbox.open) {
        loadSnapshot({ auto: true });
      }
    });
    window.addEventListener("focus", () => {
      if (state.loadedOnce && !state.invalid && !state.notSynced && !state.lightbox.open) {
        loadSnapshot({ auto: true });
      }
    });
    window.addEventListener("online", () => {
      if (!state.invalid) loadSnapshot({ auto: true });
    });
  }

  function init() {
    state.token = tokenFromLocation();
    updateDateLine();
    window.setInterval(updateDateLine, 60000);
    wireEvents();
    if (!state.token) {
      showInvalidLink();
      return;
    }
    const cached = readCache();
    if (cached && cached.data) {
      state.snapshot = cached.data;
      state.loadedOnce = true;
      hideStateSections();
      render();
      updateSyncText(cached.data, true);
    }
    loadSnapshot({ manual: true });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();

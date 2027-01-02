/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Copyright (C) 2026 BD1BWG */
(function () {
  "use strict";

  const boot = window.__BOOT__ || {};
  const APP_NAME = "班级作业板";
  const IS_DESKTOP = Boolean(boot.desktop);
  const ALL_NAV = { key: "all", name: "全部", short: "全", color: "#1B4D3F", soft: "#E4EFEA" };
  const ALL_CARD = { key: "all", name: "全科", short: "全", color: "#33443F", soft: "#E7ECE8" };
  const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];
  const MAX_FONT_SCALE = 1.6;
  const MIN_FONT_SCALE = 0.8;
  const MAX_WINDOW_WIDTH = 1600;
  const MAX_WINDOW_HEIGHT = 900;
  const MIN_WINDOW_WIDTH = 900;
  const MIN_WINDOW_HEIGHT = 620;
  const MIN_NOTE_WINDOW_WIDTH = 480;
  const MIN_NOTE_WINDOW_HEIGHT = 300;
  const DEFAULT_PARENT_SYNC_URL = "https://homework.fire-tnt.cn";
  const PARENT_SYNC_POLL_MS = 2000;
  const PARENT_SYNC_RUN_TIMEOUT = 45000;
  // The small/medium/large/xlarge scale now describes a SINGLE homework
  // sticky note, not the window: 1U = date-time bar height; note cards
  // automatically pick 2U (中) / 3U (大) / 4U (超大), growing past 4U when
  // needed so their full title and content are never truncated.
  const NOTE_CARD_TIER_MIN = 2;
  const NOTE_CARD_TIER_MAX = 4;
  // Allow only sub-pixel float noise when comparing natural height to a tier;
  // a card never gets a tier shorter than its measured content.
  const NOTE_CARD_TIER_TOLERANCE = 0.05;
  const NOTE_BOTTOM_MARGIN = 8;
  const NOTE_LAYOUT_DELAY = 50;
  const COUNTDOWN_DATE_ERROR = "请输入有效日期，格式 YYYY/MM/DD（如 2026/12/31）。";
  const DUE_DATE_ERROR = "截止日期无效：请按 YYYY/MM/DD 填写真实日期（年份 2000–2100，如 2027/01/15）。";
  const DUE_DATE_RESTORED_ERROR = DUE_DATE_ERROR + "已恢复上一次有效日期。";
  const CHANGELOG_TIMEOUT = 10000;
  const SIDEBAR_CACHE_KEY = "homework-board.classic-sidebar-hidden";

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

  function icon(name, className) {
    return '<svg class="icon' + (className ? " " + className : "") + '" aria-hidden="true"><use href="#icon-' + esc(name) + '"></use></svg>';
  }

  function pad2(value) {
    return String(value).padStart(2, "0");
  }

  function sleep(ms) {
    return new Promise((resolve) => window.setTimeout(resolve, ms));
  }

  function localDateKey(date) {
    const d = date || new Date();
    return [d.getFullYear(), pad2(d.getMonth() + 1), pad2(d.getDate())].join("-");
  }

  function parseDateOnly(text) {
    const parts = String(text || "").split("-").map(Number);
    if (parts.length !== 3 || parts.some((n) => !Number.isFinite(n))) return null;
    return new Date(parts[0], parts[1] - 1, parts[2]);
  }

  function diffDays(fromKey, toKey) {
    const from = parseDateOnly(fromKey);
    const to = parseDateOnly(toKey);
    if (!from || !to) return 0;
    return Math.round((to.getTime() - from.getTime()) / 86400000);
  }

  const DUE_YEAR_MIN = 2000;
  const DUE_YEAR_MAX = 2100;

  function isValidDateValue(value) {
    const text = String(value || "");
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
    if (!match) return false;
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    if (year < DUE_YEAR_MIN || year > DUE_YEAR_MAX) return false;
    if (month < 1 || month > 12 || day < 1 || day > 31) return false;
    const check = new Date(year, month - 1, day);
    return check.getFullYear() === year && check.getMonth() === month - 1 && check.getDate() === day;
  }

  function isValidTimeValue(value) {
    return /^([01]\d|2[0-3]):[0-5]\d$/.test(String(value || ""));
  }

  // Countdown dates are typed as YYYY/MM/DD (text + numeric input mask) while
  // the API keeps using ISO YYYY-MM-DD internally.
  function isoToCountdownDisplay(value) {
    const text = String(value || "").trim();
    if (!isValidDateValue(text)) return "";
    return text.replace(/-/g, "/");
  }

  function maskCountdownDigits(raw) {
    const digits = String(raw || "").replace(/\D/g, "").slice(0, 8);
    if (digits.length <= 4) return digits;
    if (digits.length <= 6) return digits.slice(0, 4) + "/" + digits.slice(4);
    return digits.slice(0, 4) + "/" + digits.slice(4, 6) + "/" + digits.slice(6);
  }

  function formatCountdownInput(raw) {
    const text = String(raw == null ? "" : raw).trim();
    if (!text) return "";
    // Keep a slash the user just typed so the year/month parts stay visible
    // while they are still filling in the remaining digits.
    const yearSep = /^(\d{4})[\/\-.]$/.exec(text);
    if (yearSep) return yearSep[1] + "/";
    const monthSep = /^(\d{4})[\/\-.](\d{1,2})[\/\-.]$/.exec(text);
    if (monthSep) return monthSep[1] + "/" + monthSep[2] + "/";
    // Pasting 2026-12-31 / 2026/12/31 (or 2026/1/5) keeps the intended parts
    // instead of collapsing into an ambiguous digit stream.
    const separated = /^(\d{4})\s*[\/\-.]\s*(\d{1,2})\s*[\/\-.]\s*(\d{1,2})$/.exec(text);
    if (separated) {
      return separated[1] + "/" + separated[2] + "/" + separated[3];
    }
    return maskCountdownDigits(text);
  }

  function parseCountdownInput(raw) {
    const text = String(raw == null ? "" : raw).trim();
    if (!text) return { error: COUNTDOWN_DATE_ERROR };
    const match = /^(\d{4})[\/\-.](\d{1,2})[\/\-.](\d{1,2})$/.exec(text);
    if (!match) return { error: COUNTDOWN_DATE_ERROR };
    const iso = match[1] + "-" + pad2(match[2]) + "-" + pad2(match[3]);
    if (!isValidDateValue(iso)) return { error: COUNTDOWN_DATE_ERROR };
    return { iso };
  }

  function dueTimestamp(assignment) {
    if (!assignment || !isValidDateValue(assignment.due_date)) return null;
    const day = parseDateOnly(assignment.due_date);
    if (!day) return null;
    let hours = 23;
    let minutes = 59;
    let seconds = 59;
    let millis = 999;
    if (isValidTimeValue(assignment.due_time)) {
      const parts = String(assignment.due_time).split(":").map(Number);
      hours = parts[0];
      minutes = parts[1];
      seconds = 0;
      millis = 0;
    }
    return new Date(day.getFullYear(), day.getMonth(), day.getDate(), hours, minutes, seconds, millis).getTime();
  }

  function isExpiredAssignment(assignment) {
    const at = dueTimestamp(assignment);
    return at !== null && Date.now() >= at;
  }

  function historyAssignments() {
    return state.assignments
      .filter(isExpiredAssignment)
      .slice()
      .sort((a, b) => {
        const delta = (dueTimestamp(b) || 0) - (dueTimestamp(a) || 0);
        return delta !== 0 ? delta : (b.id || 0) - (a.id || 0);
      });
  }

  // The main board (desktop note and classic window) only shows homework that
  // is still pending; expired items live in the History timeline only.
  function activeAssignments() {
    return state.assignments.filter((item) => !isExpiredAssignment(item));
  }

  function dueStatusSignature() {
    return state.assignments
      .map((item) => {
        const info = dueInfo(item.due_date, item.due_time);
        return item.id + ":" + (info ? info.text + ":" + info.cls : "");
      })
      .join("|");
  }

  function formatFullDate(value) {
    const d = value instanceof Date ? value : parseDateOnly(value);
    if (!d) return "";
    return d.getFullYear() + "年" + (d.getMonth() + 1) + "月" + d.getDate() + "日 " + WEEKDAYS[d.getDay()];
  }

  function formatMonthDay(value) {
    const d = value instanceof Date ? value : parseDateOnly(value);
    if (!d) return "";
    return (d.getMonth() + 1) + "月" + d.getDate() + "日";
  }

  function formatTime(value) {
    const d = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(d.getTime())) return "";
    return pad2(d.getHours()) + ":" + pad2(d.getMinutes());
  }

  function formatDateTime(value) {
    const d = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(d.getTime())) return "";
    return (
      d.getFullYear() + "年" + (d.getMonth() + 1) + "月" + d.getDate() + "日 " +
      WEEKDAYS[d.getDay()] + " " + formatTime(d)
    );
  }

  function formatRelativeDateTime(value) {
    const d = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(d.getTime())) return "";
    const today = new Date();
    const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    const key = localDateKey(d);
    if (key === localDateKey(today)) return "今天 " + formatTime(d);
    if (key === localDateKey(yesterday)) return "昨天 " + formatTime(d);
    if (d.getFullYear() === today.getFullYear()) return (d.getMonth() + 1) + "月" + d.getDate() + "日";
    return d.getFullYear() + "年" + (d.getMonth() + 1) + "月" + d.getDate() + "日";
  }

  function formatBytes(bytes) {
    const size = Number(bytes) || 0;
    if (size < 1024) return size + " B";
    if (size < 1024 * 1024) return (size / 1024).toFixed(0) + " KB";
    return (size / 1024 / 1024).toFixed(1) + " MB";
  }

  function formatApproxBytes(bytes) {
    const size = Number(bytes) || 0;
    if (size <= 0) return "";
    const kb = Math.max(1, Math.round(size / 1024));
    if (kb >= 1024) return "约 " + (kb / 1024).toFixed(1) + " MB";
    return "约 " + kb + " KB";
  }

  function extensionOf(name) {
    const match = /\.([^.]+)$/.exec(String(name || ""));
    return match ? "." + match[1].toLowerCase() : "";
  }

  const state = {
    app: { name: APP_NAME, version: boot.version || "1.0.0" },
    subjects: [],
    levels: [],
    subjectMap: {},
    levelMap: {},
    assignments: [],
    presets: [],
    countdowns: [],
    settings: {},
    network: {},
    features: {},
    files: {},
    storagePath: "",
    filter: { subject: "all", layer: "all" },
    loaded: false,
    offline: false,
    dateKey: localDateKey(new Date()),
    boardSignature: "",
    qrSignature: "",
    fetchedAt: 0,
    lastFetchDuration: 0,
    fetchInFlight: false,
    weather: null,
    weatherRequestId: 0,
    defaultDueDate: "",
    defaultDueTime: "07:50",
    dueSignature: "",
    native: null,
    nativeDetected: false,
    nativeFullscreen: false,
    fontScale: Number(boot.font_scale) || 1,
    fontSaveTimer: null,
    settingsTab: "display",
    parentSync: null,
    parentSyncLoaded: false,
    parentSyncBusy: null,
    parentSyncPollTimer: null,
    parentSyncStatusSeq: 0,
    parentSyncStatusError: "",
    presetEditingId: null,
    countdownEditingId: null,
    countdownEditScroll: 0,
    assignment: {
      mode: "create",
      id: null,
      scope: "subject",
      subject: "",
      level: "AB",
      presetId: null,
      files: [],
      removed: new Set(),
      existing: [],
      saving: false,
      locked: false,
    },
    confirmResolver: null,
    lightboxAttachmentId: null,
    onboardingChecked: false,
    guideStep: 0,
    guidePointer: null,
    exporting: false,
    pollStarted: false,
    desktopRegionSignature: "",
    desktopRegionScheduled: false,
    desktopLayoutTimer: null,
    desktopLayoutBusy: false,
    desktopLayoutPending: false,
    desktopLayoutChain: 0,
    desktopObservedKey: "",
    desktopScrollbarGutter: 0,
    desktopLayoutInfo: null,
    desktopCardLayout: null,
    desktopBalanceKey: "",
    desktopForceBalance: false,
    desktopResizeObserver: null,
    exportDirBusy: false,
    exportDirDirty: false,
    almanacRequestSeq: 0,
    almanacReturnFocus: null,
    almanacData: null,
    almanacForecastSignature: "",
    historySignature: "",
    sidebarHidden: false,
    sidebarSaving: false,
    changelog: null,
    changelogLoading: false,
    changelogRequestSeq: 0,
    changelogExpanded: false,
    changelogExpandedOlder: false,
  };

  // ---------------------------------------------------------------------
  // Element references
  // ---------------------------------------------------------------------
  let el = {};

  function cacheElements() {
    el = {
      subjectNav: $("#subjectNav"),
      totalCountBadge: $("#totalCountBadge"),
      brandSub: $("#brandSub"),
      brandBlock: $("#brandBlock"),
      brandTitle: $("#brandTitle"),
      clockClassName: $("#clockClassName"),
      dateText: $("#dateText"),
      timeText: $("#timeText"),
      clockWeather: $("#clockWeather"),
      desktopWeather: $("#desktopWeather"),
      clockBox: $("#clockBox"),
      sidebarToggleBtn: $("#sidebarToggleBtn"),
      boardSidebar: $("#boardSidebar"),
      addAssignmentBtn: $("#addAssignmentBtn"),
      historyBtn: $("#historyBtn"),
      countdownBtn: $("#countdownBtn"),
      settingsBtn: $("#settingsBtn"),
      fullscreenBtn: $("#fullscreenBtn"),
      fullscreenIcon: $("#fullscreenIcon"),
      emptyAddBtn: $("#emptyAddBtn"),
      emptyGuideBtn: $("#emptyGuideBtn"),
      emptyHistoryBtn: $("#emptyHistoryBtn"),
      emptyState: $("#emptyState"),
      emptyTitle: $("#emptyTitle"),
      emptyText: $("#emptyText"),
      assignmentGrid: $("#assignmentGrid"),
      boardTitle: $("#boardTitle"),
      boardSubtitle: $("#boardSubtitle"),
      layerFilter: $("#layerFilter"),
      countdownStrip: $("#countdownStrip"),
      offlineBanner: $("#offlineBanner"),
      contentMain: $("#contentMain"),
      uploadCard: $("#uploadCard"),
      uploadQrWrap: $("#uploadQrWrap"),
      uploadOffline: $("#uploadOffline"),
      sidebarQr: $("#sidebarQr"),
      sidebarUploadUrl: $("#sidebarUploadUrl"),
      desktopQr: $("#desktopQr"),
      desktopQrCard: $("#desktopQrCard"),
      desktopQrImage: $("#desktopQrImage"),
      desktopQrOffline: $("#desktopQrOffline"),
      desktopUploadUrl: $("#desktopUploadUrl"),
      desktopClock: $("#desktopClock"),
      desktopDock: $("#desktopDock"),
      desktopAddBtn: $("#desktopAddBtn"),
      desktopQrBtn: $("#desktopQrBtn"),
      desktopHistoryBtn: $("#desktopHistoryBtn"),
      desktopCountdownBtn: $("#desktopCountdownBtn"),
      desktopSettingsBtn: $("#desktopSettingsBtn"),
      desktopQuitBtn: $("#desktopQuitBtn"),
      desktopDateText: $("#desktopDateText"),
      desktopTimeText: $("#desktopTimeText"),
      desktopClassName: $("#desktopClassName"),
      windowModeControl: $("#windowModeControl"),
      toastStack: $("#toastStack"),
      assignmentDialog: $("#assignmentDialog"),
      assignmentForm: $("#assignmentForm"),
      assignmentBody: $("#assignmentBody"),
      assignmentLockNotice: $("#assignmentLockNotice"),
      assignmentLockBtn: $("#assignmentLockBtn"),
      assignmentLockBtnText: $("#assignmentLockBtnText"),
      assignmentDueTimeLabel: $("#assignmentDueTimeLabel"),
      assignmentDefaultTimeChip: $("#assignmentDefaultTimeChip"),
      assignmentDuePreview: $("#assignmentDuePreview"),
      assignmentDueNote: $("#assignmentDueNote"),
      assignmentDialogTitle: $("#assignmentDialogTitle"),
      assignmentDialogSub: $("#assignmentDialogSub"),
      assignmentPresetPanel: $("#assignmentPresetPanel"),
      assignmentPresets: $("#assignmentPresets"),
      assignmentScope: $("#assignmentScope"),
      assignmentLevelField: $("#assignmentLevelField"),
      assignmentLevel: $("#assignmentLevel"),
      assignmentSubjectField: $("#assignmentSubjectField"),
      assignmentSubjectHint: $("#assignmentSubjectHint"),
      assignmentSubjects: $("#assignmentSubjects"),
      assignmentTitle: $("#assignmentTitle"),
      assignmentContent: $("#assignmentContent"),
      assignmentDue: $("#assignmentDue"),
      assignmentDueTime: $("#assignmentDueTime"),
      assignmentDropzone: $("#assignmentDropzone"),
      assignmentFilesInput: $("#assignmentFilesInput"),
      assignmentExistingFiles: $("#assignmentExistingFiles"),
      assignmentNewFiles: $("#assignmentNewFiles"),
      formError: $("#formError"),
      assignmentSaveBtn: $("#assignmentSaveBtn"),
      assignmentDeleteBtn: $("#assignmentDeleteBtn"),
      historyDialog: $("#historyDialog"),
      historyBody: $("#historyBody"),
      historyCount: $("#historyCount"),
      historyExportBtn: $("#historyExportBtn"),
      guideDialog: $("#guideDialog"),
      guideDots: $$("#guideDots .guide-dot"),
      guideProgress: $("#guideProgress"),
      guidePrevBtn: $("#guidePrevBtn"),
      guideNextBtn: $("#guideNextBtn"),
      guideDoneBtn: $("#guideDoneBtn"),
      qrDialog: $("#qrDialog"),
      qrFrame: $("#qrFrame"),
      qrDialogImage: $("#qrDialogImage"),
      qrDialogUrl: $("#qrDialogUrl"),
      qrOffline: $("#qrOffline"),
      qrLinkRow: $("#qrLinkRow"),
      copyQrUrlBtn: $("#copyQrUrlBtn"),
      qrGoNetworkBtn: $("#qrGoNetworkBtn"),
      countdownDialog: $("#countdownDialog"),
      countdownTitleInput: $("#countdownTitleInput"),
      countdownDateInput: $("#countdownDateInput"),
      countdownSaveBtn: $("#countdownSaveBtn"),
      countdownCancelEditBtn: $("#countdownCancelEditBtn"),
      countdownError: $("#countdownError"),
      countdownList: $("#countdownList"),
      settingsDialog: $("#settingsDialog"),
      settingsTabs: $$(".settings-tab[data-settings-tab]"),
      settingsPanels: $$(".settings-panel"),
      fontDecreaseBtn: $("#fontDecreaseBtn"),
      fontIncreaseBtn: $("#fontIncreaseBtn"),
      fontScaleRange: $("#fontScaleRange"),
      fontScaleReadout: $("#fontScaleReadout"),
      fontPresets: $("#fontPresets"),
      windowSmallBtn: $("#windowSmallBtn"),
      windowLargeBtn: $("#windowLargeBtn"),
      windowFullscreenBtn: $("#windowFullscreenBtn"),
      browserModeNote: $("#browserModeNote"),
      noteHeightHint: $("#noteHeightHint"),
      topmostSwitch: $("#topmostSwitch"),
      autostartSwitch: $("#autostartSwitch"),
      autostartNote: $("#autostartNote"),
      classNameInput: $("#classNameInput"),
      weatherCityInput: $("#weatherCityInput"),
      defaultDueTimeInput: $("#defaultDueTimeInput"),
      saveDefaultDueTimeBtn: $("#saveDefaultDueTimeBtn"),
      defaultDueTimeHint: $("#defaultDueTimeHint"),
      defaultDueTimeError: $("#defaultDueTimeError"),
      settingsGuideBtn: $("#settingsGuideBtn"),
      exportImageBtn: $("#exportImageBtn"),
      exportDirInput: $("#exportDirInput"),
      exportChooseFolderBtn: $("#exportChooseFolderBtn"),
      exportDefaultDirHint: $("#exportDefaultDirHint"),
      exportEffectivePath: $("#exportEffectivePath"),
      exportBrowserNote: $("#exportBrowserNote"),
      exportSaveDirBtn: $("#exportSaveDirBtn"),
      exportResetDirBtn: $("#exportResetDirBtn"),
      exportOpenDirBtn: $("#exportOpenDirBtn"),
      exportDirError: $("#exportDirError"),
      saveClassInfoBtn: $("#saveClassInfoBtn"),
      classInfoError: $("#classInfoError"),
      presetNameInput: $("#presetNameInput"),
      presetScopeSelect: $("#presetScopeSelect"),
      presetSubjectField: $("#presetSubjectField"),
      presetSubjectSelect: $("#presetSubjectSelect"),
      presetLevelField: $("#presetLevelField"),
      presetLevelSelect: $("#presetLevelSelect"),
      presetSaveBtn: $("#presetSaveBtn"),
      presetCancelEditBtn: $("#presetCancelEditBtn"),
      presetError: $("#presetError"),
      presetList: $("#presetList"),
      settingsQrBtn: $("#settingsQrBtn"),
      settingsQr: $("#settingsQr"),
      settingsUploadUrl: $("#settingsUploadUrl"),
      settingsNetworkState: $("#settingsNetworkState"),
      parentSyncEnabledSwitch: $("#parentSyncEnabledSwitch"),
      parentSyncHourlySwitch: $("#parentSyncHourlySwitch"),
      parentSyncUrlInput: $("#parentSyncUrlInput"),
      parentOpenPageBtn: $("#parentOpenPageBtn"),
      parentCopyUrlBtn: $("#parentCopyUrlBtn"),
      parentSyncTokenInput: $("#parentSyncTokenInput"),
      parentSyncTokenToggleBtn: $("#parentSyncTokenToggleBtn"),
      parentSyncTokenState: $("#parentSyncTokenState"),
      parentSyncSaveBtn: $("#parentSyncSaveBtn"),
      parentSyncSaveBtnText: $("#parentSyncSaveBtnText"),
      parentSyncRunBtn: $("#parentSyncRunBtn"),
      parentSyncRunBtnText: $("#parentSyncRunBtnText"),
      parentSyncError: $("#parentSyncError"),
      parentSyncStatus: $("#parentSyncStatus"),
      parentSyncStatusDot: $("#parentSyncStatusDot"),
      parentSyncStatusTitle: $("#parentSyncStatusTitle"),
      parentSyncStatusBadge: $("#parentSyncStatusBadge"),
      parentSyncStatusBadgeText: $("#parentSyncStatusBadgeText"),
      parentSyncStatusTime: $("#parentSyncStatusTime"),
      parentSyncMessageRow: $("#parentSyncMessageRow"),
      parentSyncStatusMessage: $("#parentSyncStatusMessage"),
      parentSyncStatusMeta: $("#parentSyncStatusMeta"),
      parentSyncStatusNote: $("#parentSyncStatusNote"),
      lanIpSelect: $("#lanIpSelect"),
      refreshNetworkBtn: $("#refreshNetworkBtn"),
      firewallBtn: $("#firewallBtn"),
      dataPath: $("#dataPath"),
      openDataFolderBtn: $("#openDataFolderBtn"),
      quitBtn: $("#quitBtn"),
      aboutVersion: $("#aboutVersion"),
      aboutVersionInline: $("#aboutVersionInline"),
      aboutChangelogBtn: $("#aboutChangelogBtn"),
      aboutChangelogBtnText: $("#aboutChangelogBtnText"),
      changelogInline: $("#changelogInline"),
      changelogBody: $("#changelogBody"),
      changelogFootnote: $("#changelogFootnote"),
      confirmDialog: $("#confirmDialog"),
      confirmTitle: $("#confirmTitle"),
      confirmMessage: $("#confirmMessage"),
      confirmIcon: $("#confirmIcon"),
      confirmOkBtn: $("#confirmOkBtn"),
      confirmCancelBtn: $("#confirmCancelBtn"),
      almanacDialog: $("#almanacDialog"),
      almanacBody: $("#almanacBody"),
      almanacDateLine: $("#almanacDateLine"),
      imageLightbox: $("#imageLightbox"),
      lightboxImage: $("#lightboxImage"),
      lightboxName: $("#lightboxName"),
      lightboxOpenBtn: $("#lightboxOpenBtn"),
    };
  }

  // ---------------------------------------------------------------------
  // Generic helpers
  // ---------------------------------------------------------------------
  function showError(element, message) {
    if (!element) return;
    element.textContent = message;
    element.hidden = false;
  }

  function hideError(element) {
    if (!element) return;
    element.hidden = true;
    element.textContent = "";
  }

  function nativeApi() {
    if (window.pywebview && window.pywebview.api) return window.pywebview.api;
    return null;
  }

  function subjectHasLevels(key) {
    const meta = state.subjectMap[key];
    return Boolean(meta && meta.has_levels);
  }

  function levelName(key) {
    const found = state.levelMap[key];
    return found ? found.name : "";
  }

  function subjectCount(key) {
    const visible = activeAssignments();
    if (key === "all") return visible.length;
    return visible.filter((item) => item.scope === "all" || item.subject === key).length;
  }

  function layerCount(subject, layer) {
    if (!subjectHasLevels(subject) || layer === "all") return subjectCount(subject);
    return activeAssignments().filter((item) => {
      if (item.scope === "all") return true;
      return item.subject === subject && (item.level === layer || item.level === "AB");
    }).length;
  }

  function matchesFilter(item) {
    if (state.filter.subject === "all") return true;
    if (item.scope === "all") return true;
    if (item.subject !== state.filter.subject) return false;
    if (subjectHasLevels(state.filter.subject) && state.filter.layer !== "all") {
      return item.level === state.filter.layer || item.level === "AB";
    }
    return true;
  }

  function cardColors(item) {
    if (item.scope === "all") {
      return { soft: ALL_CARD.soft, accent: ALL_CARD.color };
    }
    const meta = state.subjectMap[item.subject] || {};
    return {
      soft: meta.soft || "#E7ECE8",
      accent: meta.color || item.subject_color || "#33443F",
    };
  }

  function ensureFilterValid() {
    if (state.filter.subject !== "all" && !state.subjectMap[state.filter.subject]) {
      state.filter = { subject: "all", layer: "all" };
      return;
    }
    if (!subjectHasLevels(state.filter.subject)) {
      state.filter.layer = "all";
    } else if (!["all", "A", "B"].includes(state.filter.layer)) {
      state.filter.layer = "all";
    }
  }

  function dueInfo(value, time) {
    if (!value) return null;
    const diff = diffDays(state.dateKey, value);
    const clock = time ? " " + time : "";
    if (diff < 0) return { text: "已截止", cls: "is-overdue" };
    if (diff === 0) {
      if (time) {
        const dueDate = parseDateOnly(value);
        const parts = String(time).split(":").map(Number);
        if (dueDate && parts.length === 2 && Number.isFinite(parts[0]) && Number.isFinite(parts[1])) {
          const dueAt = new Date(
            dueDate.getFullYear(),
            dueDate.getMonth(),
            dueDate.getDate(),
            parts[0],
            parts[1],
            0
          );
          if (new Date().getTime() >= dueAt.getTime()) {
            return { text: "已截止", cls: "is-overdue" };
          }
        }
      }
      return { text: "今天" + clock + " 截止", cls: "is-today" };
    }
    if (diff === 1) return { text: "明天" + clock + " 截止", cls: "is-soon" };
    return { text: formatMonthDay(value) + clock + " 截止", cls: "" };
  }

  // ---------------------------------------------------------------------
  // Toast / confirm / dialog
  // ---------------------------------------------------------------------
  function toastSupportsPopover() {
    return Boolean(el.toastStack) && typeof el.toastStack.showPopover === "function";
  }

  function presentToastStack() {
    if (!toastSupportsPopover()) return;
    try {
      if (el.toastStack.matches(":popover-open")) {
        el.toastStack.hidePopover();
      }
      el.toastStack.showPopover();
    } catch (error) {
      try {
        el.toastStack.showPopover();
      } catch (ignored) {
        /* older browser fallback */
      }
    }
  }

  function toast(message, options) {
    const opts = options || {};
    if (!el.toastStack) return;
    while (el.toastStack.children.length >= 4) {
      el.toastStack.firstElementChild.remove();
    }
    const node = document.createElement("div");
    node.className = "toast" + (opts.error ? " is-error" : "");
    node.setAttribute("role", opts.error ? "alert" : "status");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#icon-" + (opts.error ? "alert" : "check"));
    svg.appendChild(use);
    const text = document.createElement("span");
    text.textContent = message;
    node.appendChild(svg);
    node.appendChild(text);
    el.toastStack.appendChild(node);
    presentToastStack();
    scheduleDesktopRegion();
    const duration = opts.duration || (opts.error ? 4600 : 2800);
    window.setTimeout(() => {
      node.classList.add("is-leaving");
      window.setTimeout(() => {
        node.remove();
        if (!el.toastStack.children.length && toastSupportsPopover()) {
          try {
            if (el.toastStack.matches(":popover-open")) el.toastStack.hidePopover();
          } catch (ignored) {
            /* noop */
          }
        }
      }, 230);
    }, duration);
  }

  function askConfirm(options) {
    const opts = options || {};
    if (!el.confirmDialog) return Promise.resolve(false);
    if (el.confirmDialog.open) {
      if (state.confirmResolver) state.confirmResolver(false);
      el.confirmDialog.close();
    }
    el.confirmTitle.textContent = opts.title || "确认操作？";
    el.confirmMessage.textContent = opts.message || "";
    el.confirmOkBtn.textContent = opts.okLabel || "确认";
    el.confirmOkBtn.className = "btn " + (opts.danger === false ? "btn-primary" : "btn-danger");
    return new Promise((resolve) => {
      state.confirmResolver = resolve;
      el.confirmDialog.showModal();
    });
  }

  function resolveConfirm(result) {
    const resolver = state.confirmResolver;
    state.confirmResolver = null;
    if (el.confirmDialog && el.confirmDialog.open) el.confirmDialog.close();
    if (resolver) resolver(result);
  }

  function closeOtherDialogs(except) {
    [el.assignmentDialog, el.qrDialog, el.countdownDialog, el.settingsDialog, el.almanacDialog].forEach((dialog) => {
      if (dialog && dialog !== except && dialog.open) dialog.close();
    });
  }

  // ---------------------------------------------------------------------
  // Network / API helpers
  // ---------------------------------------------------------------------
  async function apiRequest(path, options) {
    const opts = options || {};
    const method = (opts.method || "GET").toUpperCase();
    const headers = {};
    if (method !== "GET") headers["X-Homework-Board"] = "1";
    let body;
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(opts.json);
    } else if (opts.body !== undefined) {
      body = opts.body;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), opts.timeout || 12000);
    try {
      const response = await fetch(path, { method, headers, body, signal: controller.signal });
      const text = await response.text();
      let data = null;
      if (text) {
        try {
          data = JSON.parse(text);
        } catch (error) {
          data = { error: text };
        }
      }
      if (!response.ok) {
        const error = new Error((data && data.error) || "请求失败（" + response.status + "）");
        error.status = response.status;
        error.code = data && data.code;
        throw error;
      }
      return data;
    } catch (error) {
      if (error && error.name === "AbortError") {
        throw new Error("请求超时，请检查网络连接后重试。");
      }
      throw error;
    } finally {
      window.clearTimeout(timer);
    }
  }

  function findAssignment(id) {
    return state.assignments.find((item) => item.id === id) || null;
  }

  function findAttachment(id) {
    for (const assignment of state.assignments) {
      for (const attachment of assignment.attachments || []) {
        if (attachment.id === id) return { attachment, assignment };
      }
    }
    return null;
  }

  function networkIsUsable() {
    return Boolean(state.network && state.network.upload_url);
  }

  // ---------------------------------------------------------------------
  // Clock
  // ---------------------------------------------------------------------
  function tickClock() {
    const now = new Date();
    if (el.dateText) {
      el.dateText.textContent =
        now.getFullYear() + "年" + (now.getMonth() + 1) + "月" + now.getDate() + "日 " +
        WEEKDAYS[now.getDay()];
    }
    if (el.timeText) {
      el.timeText.textContent = pad2(now.getHours()) + ":" + pad2(now.getMinutes()) + ":" + pad2(now.getSeconds());
    }
    if (el.desktopDateText) {
      el.desktopDateText.textContent =
        now.getFullYear() + "年" + (now.getMonth() + 1) + "月" + now.getDate() + "日 " +
        WEEKDAYS[now.getDay()];
    }
    if (el.desktopTimeText) {
      el.desktopTimeText.textContent = pad2(now.getHours()) + ":" + pad2(now.getMinutes()) + ":" + pad2(now.getSeconds());
    }
    const key = localDateKey(now);
    let rerendered = false;
    if (key !== state.dateKey) {
      state.dateKey = key;
      if (state.loaded) {
        renderSubjectNav();
        renderCountdownStrip();
        renderBoardContent();
        rerendered = true;
        if (el.countdownDialog && el.countdownDialog.open) renderCountdownList();
      }
      if (el.almanacDialog && el.almanacDialog.open) loadAlmanac();
    }
    if (state.loaded) {
      const nextDue = dueStatusSignature();
      if (nextDue !== state.dueSignature) {
        state.dueSignature = nextDue;
        if (!rerendered) {
          renderSubjectNav();
          renderBoardContent();
        }
        maybeRenderHistoryTimeline();
      }
    }
    // Relative "最后同步" label: updated on the same 500ms clock tick without
    // issuing extra requests.
    updateParentSyncRelativeTime(now);
  }

  function weatherSummary(data) {
    if (!data || !data.available || data.temperature == null) return "";
    const parts = [];
    if (data.city) parts.push(String(data.city));
    if (data.condition) parts.push(String(data.condition));
    const temp = Number(data.temperature);
    if (Number.isFinite(temp)) parts.push(Math.round(temp) + "°C");
    return parts.join(" ");
  }

  function weatherTooltip(data) {
    if (!data || !data.available) return "";
    const bits = [];
    if (data.city) bits.push(data.city);
    if (data.condition) bits.push(data.condition);
    if (data.temperature != null) bits.push("当前 " + data.temperature + "°C");
    if (data.high != null || data.low != null) {
      bits.push("最高 " + (data.high != null ? data.high : "--") + "°C / 最低 " + (data.low != null ? data.low : "--") + "°C");
    }
    if (data.stale) bits.push("缓存数据");
    return bits.join("，");
  }

  function renderWeather() {
    const summary = weatherSummary(state.weather);
    const tip = weatherTooltip(state.weather);
    if (el.desktopWeather) {
      el.desktopWeather.hidden = !summary;
      el.desktopWeather.textContent = summary;
      el.desktopWeather.title = tip;
    }
    if (el.clockWeather) {
      el.clockWeather.hidden = !summary;
      el.clockWeather.textContent = summary;
      el.clockWeather.title = tip;
    }
    if (el.almanacDialog && el.almanacDialog.open && state.almanacData) {
      if (almanacForecastSignature() !== state.almanacForecastSignature) {
        renderAlmanacContent(state.almanacData);
      }
    }
    scheduleDesktopRegion();
  }

  async function loadWeather(force) {
    const requestId = ++state.weatherRequestId;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 9000);
    try {
      const response = await fetch("/api/weather" + (force ? "?refresh=1" : ""), {
        cache: "no-store",
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("weather unavailable");
      const data = await response.json();
      if (requestId !== state.weatherRequestId) return;
      if (data && data.available) {
        state.weather = data;
        renderWeather();
      } else {
        // A successful response without weather means the current city /
        // network cannot supply it; don't keep showing a previous city.
        state.weather = null;
        renderWeather();
      }
    } catch (error) {
      // Weather is optional. Keep the last good value, otherwise stay hidden.
      if (requestId !== state.weatherRequestId) return;
      if (!state.weather) renderWeather();
    } finally {
      window.clearTimeout(timer);
    }
  }

  // ---------------------------------------------------------------------
  // "今日天时" card: local /api/almanac only, nothing is stored
  // ---------------------------------------------------------------------
  function almanacQueryString() {
    const params = new URLSearchParams();
    params.set("date", localDateKey(new Date()));
    const weather = state.weather;
    if (weather && weather.available !== false) {
      const lat = Number(weather.latitude);
      const lon = Number(weather.longitude);
      if (Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180) {
        params.set("lat", String(lat));
        params.set("lon", String(lon));
        const place = String(weather.city || "").trim();
        if (place) params.set("place", place);
      }
    }
    return params.toString();
  }

  function formatAlmanacCoord(lat, lon) {
    const latNum = Number(lat);
    const lonNum = Number(lon);
    const parts = [];
    if (Number.isFinite(latNum)) {
      parts.push((latNum >= 0 ? "北纬 " : "南纬 ") + Math.abs(latNum).toFixed(2) + "°");
    }
    if (Number.isFinite(lonNum)) {
      parts.push((lonNum >= 0 ? "东经 " : "西经 ") + Math.abs(lonNum).toFixed(2) + "°");
    }
    return parts.join("，");
  }

  function compassDirection(deg) {
    const value = Number(deg);
    if (!Number.isFinite(value)) return "";
    const names = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"];
    const index = Math.round((((value % 360) + 360) % 360) / 45) % 8;
    return names[index];
  }

  function formatAlmanacAltitude(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "—";
    if (num < 0) return "地平线下 " + Math.abs(num).toFixed(1) + "°（夜间）";
    return num.toFixed(1) + "°";
  }

  function formatAlmanacAzimuth(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "—";
    const rounded = Math.round(((num % 360) + 360) % 360);
    const dir = compassDirection(num);
    return rounded + "°" + (dir ? "（" + dir + "）" : "");
  }

  function formatAlmanacDegrees(value) {
    const num = Number(value);
    return Number.isFinite(num) ? num.toFixed(1) + "°" : "—";
  }

  function almanacCountdownLabel(dateKey, targetDate) {
    if (!targetDate) return "";
    const days = diffDays(dateKey, targetDate);
    if (!Number.isFinite(days)) return "";
    if (days <= 0) return "就是今天";
    if (days === 1) return "明天";
    return "还有 " + days + " 天";
  }

  function almanacFactItem(label, value) {
    return '<div class="almanac-fact-item"><dt>' + esc(label) + "</dt><dd>" + esc(value || "—") + "</dd></div>";
  }

  // Metadata pieces are separate flex items instead of hand-typed “·” separators.
  function metaRowHtml(parts, className) {
    const list = (parts || []).map((part) => String(part == null ? "" : part).trim()).filter(Boolean);
    if (!list.length) return "";
    return '<span class="meta-row' + (className ? " " + className : "") + '">' +
      list.map((part) => '<span class="meta-item">' + esc(part) + "</span>").join("") +
      "</span>";
  }

  function renderAlmanacLoading() {
    if (!el.almanacBody) return;
    if (el.almanacDateLine) el.almanacDateLine.textContent = "正在读取日期…";
    el.almanacBody.innerHTML =
      '<div class="almanac-loading" role="status">' +
      '<span class="almanac-spinner" aria-hidden="true"></span>' +
      "<span>正在读取今日天时…</span>" +
      "</div>";
  }

  function renderAlmanacError(error) {
    if (!el.almanacBody) return;
    const message = error && error.status === 404
      ? "当前版本暂不支持今日天时，请更新软件后再试。"
      : ((error && error.message) || "无法读取今日天时，请稍后重试。");
    el.almanacBody.innerHTML =
      '<div class="almanac-error" role="alert">' +
      '<span class="almanac-error-icon" aria-hidden="true">' + icon("alert") + "</span>" +
      "<strong>暂时看不到今日天时</strong>" +
      "<p>" + esc(message) + "</p>" +
      '<button class="btn btn-soft" type="button" data-almanac-retry="1">' + icon("rotate") + "<span>重试</span></button>" +
      "</div>";
  }

  // ---------------------------------------------------------------------
  // Forecast helpers for the “未来天气” block inside 今日天时
  // ---------------------------------------------------------------------
  function formatForecastNumber(value) {
    if (value == null || value === "") return null;
    const num = Number(value);
    return Number.isFinite(num) ? Math.round(num) : null;
  }

  function forecastDayName(dateKey, fallbackWeekday) {
    const today = state.dateKey || localDateKey(new Date());
    if (dateKey) {
      const diff = diffDays(today, dateKey);
      if (diff === 0) return "今天";
      if (diff === 1) return "明天";
      if (diff === 2) return "后天";
      const parsed = parseDateOnly(dateKey);
      if (parsed) return WEEKDAYS[parsed.getDay()];
    }
    return String(fallbackWeekday || "").trim() || "未来";
  }

  function forecastIconMeta(item) {
    const raw = String((item && (item.category || item.condition)) || "").toLowerCase();
    if (/thunder|storm|lightning/.test(raw)) return { icon: "storm", tone: "is-wet" };
    if (/sleet|rain|shower|drizzle/.test(raw)) return { icon: "rain", tone: "is-wet" };
    if (/snow|hail/.test(raw)) return { icon: "snow", tone: "is-cool" };
    if (/fog|mist|haze|sand|dust/.test(raw)) return { icon: "fog", tone: "is-cool" };
    if (/cloud|overcast/.test(raw)) return { icon: "cloud", tone: "is-cool" };
    if (/moon|night/.test(raw)) return { icon: "moon", tone: "is-cool" };
    if (/sun|clear|day/.test(raw)) return { icon: "sun", tone: "" };
    const condition = String((item && item.condition) || "");
    if (/雷/.test(condition)) return { icon: "storm", tone: "is-wet" };
    if (/雨/.test(condition)) return { icon: "rain", tone: "is-wet" };
    if (/雪|冰雹/.test(condition)) return { icon: "snow", tone: "is-cool" };
    if (/雾|霾|沙|尘/.test(condition)) return { icon: "fog", tone: "is-cool" };
    if (/云|阴/.test(condition)) return { icon: "cloud", tone: "is-cool" };
    if (/月/.test(condition)) return { icon: "moon", tone: "is-cool" };
    return { icon: "sun", tone: "" };
  }

  function weatherForecastDays() {
    const forecast = state.weather && Array.isArray(state.weather.forecast) ? state.weather.forecast : [];
    return forecast.filter((item) => item && typeof item === "object").slice(0, 3);
  }

  function almanacForecastSignature() {
    return JSON.stringify(weatherForecastDays());
  }

  function renderAlmanacForecastHtml() {
    const days = weatherForecastDays();
    if (!days.length) return "";
    const cards = days.map((item) => {
      const dateKey = isValidDateValue(item.date) ? item.date : "";
      const dayName = forecastDayName(dateKey, item.weekday);
      const dateLabel = dateKey ? formatMonthDay(dateKey) : String(item.weekday || "").trim();
      const meta = forecastIconMeta(item);
      const condition = String(item.condition || "").trim() || "—";
      const high = formatForecastNumber(item.high);
      const low = formatForecastNumber(item.low);
      const precip = formatForecastNumber(item.precipitation_probability);
      const tempParts = [];
      if (high !== null || low !== null) {
        tempParts.push("最高 " + (high !== null ? high + "°" : "--°"));
        tempParts.push("最低 " + (low !== null ? low + "°" : "--°"));
      }
      const tempHtml = tempParts.length
        ? '<span class="almanac-forecast-temp">' + esc(tempParts.join(" / ")) + "</span>"
        : "";
      const precipHtml = precip !== null
        ? '<span class="almanac-forecast-precip">' + icon("rain") + "<span>降水 " + precip + "%</span></span>"
        : "";
      return (
        '<div class="almanac-forecast-day">' +
          '<div class="almanac-forecast-head">' +
            '<span class="almanac-forecast-daylabel">' + esc(dayName) + "</span>" +
            (dateLabel ? '<span class="almanac-forecast-date">' + esc(dateLabel) + "</span>" : "") +
          "</div>" +
          '<div class="almanac-forecast-condition-row">' +
            '<span class="almanac-forecast-icon' + (meta.tone ? " " + meta.tone : "") + '" aria-hidden="true">' + icon(meta.icon) + "</span>" +
            '<span class="almanac-forecast-condition">' + esc(condition) + "</span>" +
          "</div>" +
          tempHtml +
          precipHtml +
        "</div>"
      );
    }).join("");
    return (
      '<section class="almanac-block almanac-forecast" aria-label="未来天气">' +
        '<div class="almanac-block-head">' +
          '<span class="almanac-block-label">' + icon("cloud") + "<span>未来天气</span></span>" +
          '<span class="almanac-place">' + icon("location") + "<span>未来 " + days.length + " 天</span></span>" +
        "</div>" +
        '<div class="almanac-forecast-grid">' + cards + "</div>" +
      "</section>"
    );
  }

  function renderAlmanacContent(data) {
    if (!el.almanacBody) return;
    state.almanacData = data;
    state.almanacForecastSignature = almanacForecastSignature();
    const lunar = data.lunar || {};
    const term = data.solar_term || {};
    const sun = data.sun || {};
    const current = term.current || null;
    const next = term.next || null;
    const dateText = formatFullDate(data.date) || String(data.date || "");
    if (el.almanacDateLine) el.almanacDateLine.textContent = dateText;

    const lunarMain = [lunar.month_name, lunar.day_name].filter(Boolean).join("") || (lunar.text || "—");
    const lunarSub = metaRowHtml([
      lunar.year_ganzhi ? lunar.year_ganzhi + "年" : "",
      lunar.zodiac ? "生肖" + lunar.zodiac : "",
      lunar.leap ? "闰月" : "",
    ]);
    const termCurrent = current ? (current.name || "—") : "—";
    const termCurrentSub = current && current.date
      ? metaRowHtml(["当前节气", current.date + (current.time ? " " + current.time : "")])
      : "";
    let termNextText = "";
    if (next && next.name) {
      const countdown = almanacCountdownLabel(data.date, next.date);
      termNextText = "下一节气：" + next.name +
        (next.date ? " " + next.date : "") +
        (next.time ? " " + next.time : "") +
        (countdown ? "（" + countdown + "）" : "");
    }
    const termToday = term.today || (term.is_term_day && current ? current : null);
    const termTodayHtml = termToday
      ? '<span class="almanac-badge is-term">今日交节' + (termToday.name ? "：" + esc(termToday.name) : "") + "</span>"
      : "";

    const placeText = data.location_source || sun.place || "北京（默认）";
    const coords = formatAlmanacCoord(sun.latitude, sun.longitude);
    const currentAlt = formatAlmanacAltitude(sun.current_altitude);
    const currentAz = formatAlmanacAzimuth(sun.current_azimuth);
    let dayNote = "";
    if (sun.is_day === false) {
      dayNote = '<p class="almanac-day-note">' + icon("moon") + "<span>当前太阳在地平线下（夜间）。</span></p>";
    } else if (sun.is_day === true) {
      dayNote = '<p class="almanac-day-note">' + icon("sun") + "<span>当前太阳位于地平线上（白天）。</span></p>";
    }
    const directPoint = String(sun.direct_point || "—") +
      (Number.isFinite(Number(sun.declination)) ? "（赤纬 " + Number(sun.declination).toFixed(1) + "°）" : "");
    const factHtml = data.fact
      ? '<section class="almanac-block almanac-fact">' +
        '<div class="almanac-block-head"><span class="almanac-block-label">' + icon("book") + "<span>地理小知识</span></span></div>" +
        "<p>" + esc(data.fact) + "</p>" +
        "</section>"
      : "";

    el.almanacBody.innerHTML =
      '<div class="almanac-grid">' +
        '<section class="almanac-block">' +
          '<div class="almanac-block-head"><span class="almanac-block-label">' + icon("calendar") + "<span>农历</span></span></div>" +
          '<strong class="almanac-big">' + esc(lunarMain) + "</strong>" +
          '<p class="almanac-block-sub">' + (lunarSub || "—") + "</p>" +
        "</section>" +
        '<section class="almanac-block">' +
          '<div class="almanac-block-head"><span class="almanac-block-label">' + icon("clock") + "<span>节气</span></span>" + termTodayHtml + "</div>" +
          '<strong class="almanac-big">' + esc(termCurrent) + "</strong>" +
          (termCurrentSub ? '<p class="almanac-block-sub">' + termCurrentSub + "</p>" : "") +
          (termNextText ? '<p class="almanac-block-sub is-next">' + esc(termNextText) + "</p>" : "") +
        "</section>" +
      "</div>" +
      renderAlmanacForecastHtml() +
      '<section class="almanac-block almanac-sun">' +
        '<div class="almanac-block-head almanac-sun-head">' +
          '<span class="almanac-block-label">' + icon("sun") + "<span>太阳位置</span></span>" +
          '<span class="almanac-place">' + icon("location") + metaRowHtml(["观测点：" + placeText, coords]) + "</span>" +
        "</div>" +
        '<div class="almanac-sun-now">' +
          '<div class="almanac-now"><span>当前高度角</span><strong>' + esc(currentAlt) + "</strong></div>" +
          '<div class="almanac-now"><span>当前方位角</span><strong>' + esc(currentAz) + "</strong></div>" +
        "</div>" +
        dayNote +
        '<dl class="almanac-facts">' +
          almanacFactItem("正午太阳高度", formatAlmanacDegrees(sun.noon_altitude)) +
          almanacFactItem("日出", sun.sunrise || "—") +
          almanacFactItem("日落", sun.sunset || "—") +
          almanacFactItem("太阳正午", sun.solar_noon || "—") +
          almanacFactItem("昼长", sun.day_length || "—") +
          almanacFactItem("太阳直射点", directPoint) +
          almanacFactItem("季节", data.season || "—") +
          almanacFactItem("观测时刻", sun.observed_at || "—") +
        "</dl>" +
      "</section>" +
      factHtml;
  }

  async function loadAlmanac() {
    if (!el.almanacDialog || !el.almanacBody) return;
    const seq = ++state.almanacRequestSeq;
    renderAlmanacLoading();
    try {
      const data = await apiRequest("/api/almanac?" + almanacQueryString(), { timeout: 10000 });
      if (seq !== state.almanacRequestSeq) return;
      if (!el.almanacDialog.open) return;
      if (!data || typeof data !== "object" || !data.date) throw new Error("返回数据不完整，请稍后重试。");
      state.almanacData = data;
      state.almanacForecastSignature = almanacForecastSignature();
      renderAlmanacContent(data);
    } catch (error) {
      if (seq !== state.almanacRequestSeq) return;
      if (!el.almanacDialog.open) return;
      renderAlmanacError(error);
    }
  }

  function openAlmanac() {
    if (!el.almanacDialog) return;
    if (el.almanacDialog.open) return;
    closeOtherDialogs(el.almanacDialog);
    const active = document.activeElement;
    state.almanacReturnFocus = active && typeof active.focus === "function" ? active : null;
    state.almanacData = null;
    state.almanacForecastSignature = "";
    el.almanacBody.innerHTML = "";
    el.almanacDialog.showModal();
    // Weather (including the 3-day forecast) is optional and may not have
    // arrived yet; refresh it once when the card opens without data.
    if (!state.weather) loadWeather(false);
    loadAlmanac();
  }

  function closeAlmanac() {
    if (el.almanacDialog && el.almanacDialog.open) el.almanacDialog.close();
  }

  // ---------------------------------------------------------------------
  // 更新日志 dialog (GET /api/changelog, cached after the first success)
  // ---------------------------------------------------------------------
  function compareChangelogVersions(a, b) {
    const left = String(a || "").split(/[^0-9]+/).filter(Boolean).map(Number);
    const right = String(b || "").split(/[^0-9]+/).filter(Boolean).map(Number);
    const length = Math.max(left.length, right.length);
    for (let index = 0; index < length; index += 1) {
      const l = left[index] || 0;
      const r = right[index] || 0;
      if (l !== r) return l - r;
    }
    return String(a || "").localeCompare(String(b || ""));
  }

  function normalizeChangelogVersions(rawVersions) {
    const list = (Array.isArray(rawVersions) ? rawVersions : [])
      .filter((item) => item && typeof item === "object")
      .map((item) => {
        const sections = (Array.isArray(item.sections) ? item.sections : [])
          .filter((section) => section && typeof section === "object")
          .map((section) => ({
            heading: String(section.heading == null ? "" : section.heading).trim(),
            items: (Array.isArray(section.items) ? section.items : [])
              .map((entry) => String(entry == null ? "" : entry).trim())
              .filter(Boolean),
          }))
          .filter((section) => section.heading || section.items.length);
        return {
          version: String(item.version == null ? "" : item.version).trim(),
          date: String(item.date == null ? "" : item.date).trim(),
          summary: String(item.summary == null ? "" : item.summary).trim(),
          sections,
        };
      })
      .filter((item) => item.version || item.date || item.summary || item.sections.length);
    // Newest first: by date descending, then by version number descending.
    return list.slice().sort((a, b) => {
      const byDate = b.date.localeCompare(a.date);
      if (byDate !== 0) return byDate;
      return compareChangelogVersions(b.version, a.version);
    });
  }

  function renderChangelogLoading() {
    if (!el.changelogBody) return;
    el.changelogBody.innerHTML =
      '<div class="changelog-state" role="status">' +
        '<span class="changelog-spinner" aria-hidden="true"></span>' +
        "<span>正在读取更新日志…</span>" +
      "</div>";
  }

  function renderChangelogError(error) {
    if (!el.changelogBody) return;
    const message = error && error.status === 404
      ? "当前版本暂不支持更新日志，请更新软件后再试。"
      : ((error && error.message) || "无法读取更新日志，请稍后重试。");
    el.changelogBody.innerHTML =
      '<div class="changelog-state" role="alert">' +
        '<span class="almanac-error-icon" aria-hidden="true">' + icon("alert") + "</span>" +
        "<strong>暂时看不到更新日志</strong>" +
        "<p>" + esc(message) + "</p>" +
        '<button class="btn btn-soft" type="button" data-changelog-retry="1">' + icon("rotate") + "<span>重试</span></button>" +
      "</div>";
  }

  // Changelog presentation: the panel is for teachers, not maintainers.  By
  // default only the newest two versions are shown, technical sections
  // (tests / compatibility / release notes / data estimates) and the
  // maintainer part of a summary are collapsed into <details>, and older
  // versions stay behind an explicit “展开更早版本” button.
  const CHANGELOG_DEFAULT_VERSIONS = 2;
  const CHANGELOG_TECH_HEADING = /(测试|验证|已知|限制|兼容|升级|发布|打包|术语|品牌口径|数据量|维护者|未验证|构建|文档)/;
  const CHANGELOG_DEV_TERMS = /(pytest|passed|%LOCALAPPDATA%|Wine|4K 300%|desktopBalanceKey|verify-release|BROWSER_SMOKE_OK|Go 启动器|Go 1\.|windres|NSIS|xvfb)/;
  const CHANGELOG_SUMMARY_MARKERS = [
    "\n测试：",
    "测试：pytest",
    "pytest",
    "%LOCALAPPDATA%",
    "BROWSER_SMOKE_OK",
    "verify-release",
    "Wine",
    "Go 启动器",
    "desktopBalanceKey",
    "4K 300%",
  ];

  function changelogSummaryParts(summary) {
    const raw = String(summary == null ? "" : summary).trim();
    if (!raw) return { visible: "", hidden: "" };
    let cut = raw.length;
    CHANGELOG_SUMMARY_MARKERS.forEach((marker) => {
      const index = raw.indexOf(marker);
      if (index > 0 && index < cut) cut = index;
    });
    let visible = raw.slice(0, cut).trim();
    if (cut < raw.length) {
      const boundary = Math.max(visible.lastIndexOf("。"), visible.lastIndexOf("；"), visible.lastIndexOf(";"), visible.lastIndexOf("\n"));
      if (boundary >= 40) visible = visible.slice(0, boundary + 1).trim();
    }
    const hidden = raw.slice(visible.length).trim();
    return { visible, hidden };
  }

  function renderChangelogSections(sections) {
    return (sections || []).map((section) => {
      const heading = section.heading
        ? '<h4 class="changelog-section-heading">' + esc(section.heading) + "</h4>"
        : "";
      const entries = section.items.length
        ? '<ul class="changelog-items">' + section.items.map((entry) => "<li>" + esc(entry) + "</li>").join("") + "</ul>"
        : "";
      return '<section class="changelog-section">' + heading + entries + "</section>";
    }).join("");
  }

  function changelogVersionHtml(item, options) {
    const opts = options || {};
    const summary = changelogSummaryParts(item.summary);
    const userSections = [];
    const techSections = [];
    item.sections.forEach((section) => {
      const isTech = CHANGELOG_TECH_HEADING.test(section.heading) ||
        section.items.some((entry) => CHANGELOG_DEV_TERMS.test(entry)) ||
        // Older versions were written for maintainers; keep their detailed
        // sections behind “技术细节” and surface only the summary by default.
        !opts.isLatest;
      if (isTech) techSections.push(section);
      else userSections.push(section);
    });
    const head =
      '<div class="changelog-version-head">' +
        (item.version ? '<span class="changelog-version-badge">v' + esc(item.version) + "</span>" : "") +
        (item.date ? '<span class="changelog-version-date">' + esc(item.date) + "</span>" : "") +
      "</div>";
    const summaryHtml = summary.visible
      ? '<p class="changelog-summary">' + esc(summary.visible) + "</p>"
      : "";
    const userHtml = renderChangelogSections(userSections);
    const empty = !summary.visible && !userHtml && !techSections.length
      ? '<p class="changelog-summary">这个版本暂无详细条目。</p>'
      : "";
    const hiddenParts = techSections.length + (summary.hidden ? 1 : 0);
    let detailsHtml = "";
    if (hiddenParts) {
      detailsHtml =
        '<details class="changelog-tech">' +
          "<summary>技术细节与完整记录" + (hiddenParts > 1 ? "（" + hiddenParts + " 项）" : "") + "</summary>" +
          '<div class="changelog-tech-body">' +
            (summary.hidden ? '<p class="changelog-summary is-full">' + esc(summary.hidden) + "</p>" : "") +
            renderChangelogSections(techSections) +
          "</div>" +
        "</details>";
    }
    return '<article class="changelog-version">' + head + summaryHtml + userHtml + empty + detailsHtml + "</article>";
  }

  function renderChangelogList() {
    if (!el.changelogBody) return;
    const versions = Array.isArray(state.changelog) ? state.changelog : [];
    if (!versions.length) return;
    const olderCount = Math.max(0, versions.length - CHANGELOG_DEFAULT_VERSIONS);
    const expanded = Boolean(state.changelogExpandedOlder);
    const keepScroll = el.changelogBody.scrollTop;
    const shown = expanded || !olderCount ? versions : versions.slice(0, CHANGELOG_DEFAULT_VERSIONS);
    const items = shown.map((item, index) => changelogVersionHtml(item, { isLatest: index === 0 })).join("");
    const moreHtml = olderCount
      ? '<div class="changelog-more">' +
        '<button class="btn btn-soft" id="changelogOlderBtn" type="button" aria-expanded="' + (expanded ? "true" : "false") + '" aria-controls="changelogList">' +
          (expanded ? "收起更早版本" : "展开更早版本（" + olderCount + " 个）") +
        "</button>" +
        "</div>"
      : "";
    el.changelogBody.innerHTML = '<div class="changelog-list" id="changelogList">' + items + "</div>" + moreHtml;
    el.changelogBody.scrollTop = keepScroll;
  }

  function renderChangelogContent(versions) {
    if (!el.changelogBody) return;
    const list = Array.isArray(versions) ? versions : [];
    state.changelog = list;
    if (el.changelogFootnote) el.changelogFootnote.textContent = "更新日志来自本机 CHANGELOG.md";
    if (!list.length) {
      el.changelogBody.innerHTML =
        '<div class="changelog-state">' +
          '<span class="almanac-error-icon" aria-hidden="true">' + icon("history") + "</span>" +
          "<strong>暂无更新日志</strong>" +
          "<p>更新记录会在这里显示。</p>" +
        "</div>";
      return;
    }
    renderChangelogList();
  }

  async function loadChangelog(force) {
    if (!el.changelogBody) return;
    if (!force && state.changelog) {
      renderChangelogContent(state.changelog);
      return;
    }
    if (state.changelogLoading) return;
    const seq = ++state.changelogRequestSeq;
    state.changelogLoading = true;
    renderChangelogLoading();
    try {
      const data = await apiRequest("/api/changelog", { method: "GET", timeout: CHANGELOG_TIMEOUT });
      if (seq !== state.changelogRequestSeq) return;
      if (!data || typeof data !== "object") throw new Error("返回数据格式不正确，请稍后重试。");
      if (data.ok === false) throw new Error(data.error || "读取更新日志失败，请稍后重试。");
      const versions = normalizeChangelogVersions(data.versions);
      state.changelog = versions;
      renderChangelogContent(versions);
    } catch (error) {
      if (seq !== state.changelogRequestSeq) return;
      renderChangelogError(error);
    } finally {
      if (seq === state.changelogRequestSeq) state.changelogLoading = false;
    }
  }

  // Settings → About → changelog expands inline; no modal on top of a modal.
  function setChangelogExpanded(expanded, options) {
    const opts = options || {};
    state.changelogExpanded = Boolean(expanded);
    if (el.changelogInline) el.changelogInline.hidden = !state.changelogExpanded;
    if (el.aboutChangelogBtn) {
      el.aboutChangelogBtn.setAttribute("aria-expanded", state.changelogExpanded ? "true" : "false");
    }
    if (el.aboutChangelogBtnText) {
      el.aboutChangelogBtnText.textContent = state.changelogExpanded ? "收起更新日志" : "查看更新日志";
    }
    if (state.changelogExpanded) {
      loadChangelog(Boolean(opts.force));
      if (opts.scroll !== false) {
        window.requestAnimationFrame(() => {
          if (!el.changelogBody) return;
          try {
            el.changelogBody.scrollIntoView({ block: "nearest", behavior: "auto" });
          } catch (error) {
            /* best effort */
          }
        });
      }
    } else {
      state.changelogRequestSeq += 1;
      state.changelogLoading = false;
      state.changelogExpandedOlder = false;
    }
  }

  function toggleChangelog() {
    setChangelogExpanded(!state.changelogExpanded);
  }

  // ---------------------------------------------------------------------
  // Board fetch / apply
  // ---------------------------------------------------------------------
  async function fetchBoardData() {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 8000);
    const started = performance.now();
    try {
      const response = await fetch("/api/board", { cache: "no-store", signal: controller.signal });
      if (!response.ok) {
        let message = "读取作业失败（" + response.status + "）";
        try {
          const data = await response.json();
          if (data && data.error) message = data.error;
        } catch (error) {
          /* keep generic message */
        }
        throw new Error(message);
      }
      const data = await response.json();
      state.lastFetchDuration = performance.now() - started;
      return data;
    } catch (error) {
      if (error && error.name === "AbortError") throw new Error("读取作业超时。");
      throw error;
    } finally {
      window.clearTimeout(timer);
    }
  }

  function applyBoard(data) {
    const previousSignature = state.boardSignature;
    state.app = data.app || state.app || { name: APP_NAME, version: boot.version || "1.0.0" };
    state.settings = data.settings || {};
    if (typeof state.settings.classic_sidebar_hidden === "boolean" && !state.sidebarSaving) {
      state.sidebarHidden = state.settings.classic_sidebar_hidden;
    } else {
      state.settings.classic_sidebar_hidden = state.sidebarHidden;
    }
    if (!state.sidebarSaving) writeSidebarCache(state.sidebarHidden);
    state.defaultDueDate = data.default_due_date || state.defaultDueDate || "";
    state.defaultDueTime = data.default_due_time || state.defaultDueTime || "07:50";
    syncSidebarVisibility();
    syncExportDirPanel();
    syncDefaultDueLabels();
    state.subjects = data.subjects || [];
    state.levels = data.levels || [];
    state.subjectMap = Object.fromEntries(state.subjects.map((item) => [item.key, item]));
    state.levelMap = Object.fromEntries(state.levels.map((item) => [item.key, item]));
    state.assignments = data.assignments || [];
    state.presets = data.presets || [];
    state.countdowns = data.countdowns || [];
    state.network = data.network || {};
    state.features = data.features || {};
    state.files = data.files || {};
    state.storagePath = data.storage_path || "";
    state.loaded = true;
    state.fetchedAt = Date.now();
    state.dueSignature = dueStatusSignature();
    ensureFilterValid();

    const signature = JSON.stringify({
      assignments: state.assignments,
      presets: state.presets,
      countdowns: state.countdowns,
      subjects: state.subjects,
      levels: state.levels,
      network: state.network,
      features: state.features,
      files: state.files,
      storagePath: state.storagePath,
      className: state.settings.class_name || "",
      version: state.app && state.app.version,
    });
    if (signature !== previousSignature) {
      state.boardSignature = signature;
      renderBackground();
    } else {
      setOffline(false);
    }
    maybeRenderHistoryTimeline();
    if (parentSyncPanelActive() && !state.parentSyncBusy) {
      syncParentSyncSwitch();
      syncParentSyncTokenUi();
      updateParentSyncBusyUi();
      renderParentSyncStatus();
    }
    scheduleOnboarding();
  }

  async function pollBoard() {
    if (document.hidden || state.fetchInFlight) return;
    state.fetchInFlight = true;
    try {
      const data = await fetchBoardData();
      applyBoard(data);
      setOffline(false);
    } catch (error) {
      handleBoardError(error);
    } finally {
      state.fetchInFlight = false;
    }
  }

  async function refreshBoard() {
    const deadline = Date.now() + 10000;
    while (state.fetchInFlight && Date.now() < deadline) await sleep(70);
    state.fetchInFlight = true;
    try {
      const data = await fetchBoardData();
      applyBoard(data);
      setOffline(false);
      return data;
    } catch (error) {
      handleBoardError(error);
      throw error;
    } finally {
      state.fetchInFlight = false;
    }
  }

  function setOffline(offline) {
    state.offline = Boolean(offline);
    if (el.offlineBanner) el.offlineBanner.hidden = !state.offline;
  }

  function handleBoardError() {
    setOffline(true);
    if (!state.loaded) {
      if (el.assignmentGrid) {
        el.assignmentGrid.hidden = false;
        el.assignmentGrid.setAttribute("aria-busy", "false");
        el.assignmentGrid.innerHTML = '<div class="loading-grid">暂时无法读取作业记录，正在自动重试…</div>';
        if (IS_DESKTOP) scheduleDesktopLayout(true);
      }
      if (el.emptyState) el.emptyState.hidden = true;
      if (el.boardSubtitle) el.boardSubtitle.textContent = "暂时无法读取作业记录，正在重试…";
    }
  }

  function renderBackground() {
    renderBranding();
    renderSubjectNav();
    renderCountdownStrip();
    renderBoardContent();
    updateUploadUi();
    syncNativeControls();
    scheduleDesktopRegion();
  }

  function renderBranding() {
    const className = String((state.settings && state.settings.class_name) || "").trim();
    const displayName = className || APP_NAME;
    // Big-screen mode: the class name is the main title and "班级作业板" is the
    // subtitle (the old brand heading/subheading were swapped by user request).
    if (el.brandTitle) el.brandTitle.textContent = displayName;
    if (el.brandSub) el.brandSub.textContent = APP_NAME;
    if (el.brandBlock) {
      el.brandBlock.setAttribute("aria-label", className ? className + " · " + APP_NAME : APP_NAME);
    }
    if (el.clockClassName) el.clockClassName.textContent = displayName;
    if (el.desktopClassName) el.desktopClassName.textContent = displayName;
    document.title = className ? className + " · " + APP_NAME : APP_NAME;
  }

  function renderSubjectNav() {
    if (!el.subjectNav) return;
    const items = [ALL_NAV].concat(state.subjects);
    el.subjectNav.innerHTML = items.map((item) => {
      const active = state.filter.subject === item.key;
      return (
        '<button class="nav-item' + (active ? " is-active" : "") + '" type="button"' +
        ' data-subject="' + esc(item.key) + '" aria-pressed="' + (active ? "true" : "false") + '">' +
        '<span class="nav-tile" style="--nav-color:' + esc(item.color) + ';--nav-soft:' + esc(item.soft) + '">' +
        esc(item.short) + '</span>' +
        '<span class="nav-label">' + esc(item.name) + '</span>' +
        '<span class="nav-count">' + subjectCount(item.key) + '</span>' +
        '</button>'
      );
    }).join("");
    if (el.totalCountBadge) el.totalCountBadge.textContent = "共 " + activeAssignments().length + " 项";
  }

  function renderCountdownStrip() {
    if (!el.countdownStrip) return;
    const upcoming = state.countdowns
      .filter((item) => item.target_date >= state.dateKey)
      .slice()
      .sort((a, b) => a.target_date.localeCompare(b.target_date) || a.id - b.id);
    if (!upcoming.length) {
      el.countdownStrip.hidden = true;
      el.countdownStrip.innerHTML = "";
      scheduleDesktopRegion();
      return;
    }
    el.countdownStrip.hidden = false;
    el.countdownStrip.innerHTML = upcoming.map((item) => {
      const days = diffDays(state.dateKey, item.target_date);
      const today = days === 0;
      const soon = days > 0 && days <= 3;
      const label = today
        ? '今天就是 <strong>' + esc(item.title) + "</strong>"
        : '距离 <strong>' + esc(item.title) + "</strong> 还有";
      return (
        '<button class="countdown-card' + (today ? " is-today" : soon ? " is-soon" : "") + '" type="button"' +
        ' data-action="open-countdowns" aria-label="' + esc(item.title + "，" + (today ? "就是今天" : "还有 " + days + " 天")) + '">' +
        '<span class="countdown-icon">' + icon("calendar") + '</span>' +
        '<span class="countdown-info">' +
        '<span class="countdown-label">' + label + '</span>' +
        '<span class="countdown-date">' + esc(formatFullDate(item.target_date)) + '</span>' +
        '</span>' +
        '<span class="countdown-days"><strong>' + days + '</strong><span>天</span></span>' +
        '</button>'
      );
    }).join("");
    scheduleDesktopRegion();
  }

  function renderBoardContent() {
    if (!el.assignmentGrid || !state.loaded) return;
    // Expired homework is intentionally absent from the main board and the
    // desktop note; it is only shown in the History timeline.
    const filtered = activeAssignments().filter(matchesFilter);
    const subject = state.filter.subject;
    const isAll = subject === "all";
    const meta = isAll ? null : state.subjectMap[subject];
    const hasLevels = !isAll && subjectHasLevels(subject);

    if (el.boardTitle) {
      el.boardTitle.textContent = isAll ? "全部作业" : meta.name + "作业";
    }
    if (el.boardSubtitle) {
      const parts = ["共 " + filtered.length + " 项"];
      if (isAll) parts.push("所有科目");
      else if (hasLevels && state.filter.layer !== "all") parts.push(levelName(state.filter.layer));
      el.boardSubtitle.innerHTML = metaRowHtml(parts);
    }

    if (el.layerFilter) {
      if (!hasLevels) {
        el.layerFilter.hidden = true;
        el.layerFilter.innerHTML = "";
      } else {
        el.layerFilter.hidden = false;
        const chips = [
          { key: "all", label: "全部层级", count: layerCount(subject, "all") },
          { key: "A", label: "A 层", count: layerCount(subject, "A") },
          { key: "B", label: "B 层", count: layerCount(subject, "B") },
        ];
        el.layerFilter.innerHTML = chips.map((chip) => (
          '<button class="layer-chip' + (state.filter.layer === chip.key ? " is-active" : "") + '" type="button"' +
          ' data-layer="' + chip.key + '" aria-pressed="' + (state.filter.layer === chip.key ? "true" : "false") + '">' +
          esc(chip.label) + ' <span class="chip-count">' + chip.count + "</span></button>"
        )).join("");
      }
    }

    if (!filtered.length) {
      el.assignmentGrid.hidden = true;
      el.assignmentGrid.innerHTML = "";
      el.assignmentGrid.setAttribute("aria-busy", "false");
      state.desktopCardLayout = null;
      state.dueSignature = dueStatusSignature();
      showEmptyState(subject, hasLevels);
      scheduleDesktopRegion();
      if (IS_DESKTOP) scheduleDesktopLayout(true);
      return;
    }

    if (el.emptyState) el.emptyState.hidden = true;
    el.assignmentGrid.hidden = false;
    el.assignmentGrid.setAttribute("aria-busy", "false");
    state.dueSignature = dueStatusSignature();
    if (IS_DESKTOP) {
      syncDesktopScrollbarGutter();
      const contentHeight = renderDesktopColumns(filtered);
      syncDesktopQrFit();
      applyDesktopNoteLayout(measureNoteMetrics(), contentHeight);
      scheduleDesktopRegion();
      return;
    }
    el.assignmentGrid.innerHTML = filtered.map(renderCard).join("");
    window.requestAnimationFrame(fitNoteTitles);
    scheduleDesktopRegion();
  }

  function showEmptyState(subject, hasLevels) {
    if (!el.emptyState) return;
    el.emptyState.hidden = false;
    const total = state.assignments.length;
    const expiredCount = total - activeAssignments().length;
    if (el.emptyHistoryBtn) el.emptyHistoryBtn.hidden = expiredCount <= 0;
    if (!total) {
      el.emptyTitle.textContent = IS_DESKTOP ? "桌面上还没有作业" : "还没有作业记录";
      el.emptyText.textContent = IS_DESKTOP
        ? "点下方工具条的“记作业”添加作业，或让老师用手机扫码上传。"
        : "点“记作业”添加作业，或让老师用手机扫码上传。";
      el.emptyAddBtn.querySelector("span").textContent = "记第一条作业";
      return;
    }
    const meta = subject !== "all" ? state.subjectMap[subject] : null;
    if (meta && hasLevels && state.filter.layer !== "all") {
      const scopeName = meta.name + " " + levelName(state.filter.layer);
      if (expiredCount > 0) {
        el.emptyTitle.textContent = scopeName + "暂无待完成作业";
        el.emptyText.textContent = "可切换到“全部层级”，或到“历史”查看已截止作业。";
      } else {
        el.emptyTitle.textContent = scopeName + "还没有作业";
        el.emptyText.textContent = "可切换到“全部层级”查看，或为这个层级记一项作业。";
      }
      el.emptyAddBtn.querySelector("span").textContent = "记一项" + meta.name + "作业";
      return;
    }
    if (meta) {
      if (expiredCount > 0) {
        el.emptyTitle.textContent = meta.name + "暂无待完成作业";
        el.emptyText.textContent = "已截止作业可在“历史”中查看，也可以再记一项" + meta.name + "作业。";
      } else {
        el.emptyTitle.textContent = meta.name + "还没有作业";
        el.emptyText.textContent = IS_DESKTOP
          ? "点下方工具条“记作业”，添加一项" + meta.name + "作业。"
          : "点下方按钮，添加一项" + meta.name + "作业。";
      }
      el.emptyAddBtn.querySelector("span").textContent = "记一项" + meta.name + "作业";
      return;
    }
    if (expiredCount > 0) {
      el.emptyTitle.textContent = IS_DESKTOP ? "已截止的已收起" : "当前没有待完成作业";
      el.emptyText.textContent = IS_DESKTOP
        ? "已截止作业可在“历史”中查看；点下方工具条“记作业”可添加新作业。"
        : "已截止作业可在“历史”中查看；点“记作业”可添加新作业。";
      el.emptyAddBtn.querySelector("span").textContent = "记一条新作业";
      return;
    }
    el.emptyTitle.textContent = IS_DESKTOP ? "桌面上还没有作业" : "还没有作业记录";
    el.emptyText.textContent = IS_DESKTOP
      ? "点下方工具条的“记作业”添加作业，或让老师用手机扫码上传。"
      : "点“记作业”添加作业，或让老师用手机扫码上传。";
    el.emptyAddBtn.querySelector("span").textContent = "记第一条作业";
  }

  // Big-screen (classic) cards keep their original compact styling: shrink a
  // long title until it fits on one line, then fall back to wrapping. Desktop
  // sticky notes are excluded — their titles always wrap at full size and their
  // card height is measured from the full content instead.
  function fitNoteTitles() {
    if (!el.assignmentGrid) return;
    const titles = $$(".assignment-card .card-title", el.assignmentGrid)
      .filter((node) => !node.closest(".desktop-columns"));
    if (!titles.length) return;
    titles.forEach((node) => {
      node.classList.remove("is-title-wrapped");
      node.style.fontSize = "";
      const card = node.closest(".assignment-card");
      if (card) card.classList.remove("is-title-wrapped");
    });
    titles.forEach((node) => {
      const base = parseFloat(window.getComputedStyle(node).fontSize) || 16;
      // Never shrink a title below the 12px caption floor; fall back to wrapping.
      const minSize = Math.max(12, base * 0.62);
      let size = base;
      let guard = 0;
      while (node.scrollWidth > node.clientWidth + 0.5 && size > minSize && guard < 40) {
        size = Math.max(minSize, size - 0.5);
        node.style.fontSize = size.toFixed(2) + "px";
        guard += 1;
      }
      if (node.scrollWidth > node.clientWidth + 0.5) {
        node.style.fontSize = "";
        node.classList.add("is-title-wrapped");
        const card = node.closest(".assignment-card");
        if (card) card.classList.add("is-title-wrapped");
      }
    });
  }

  // ---------------------------------------------------------------------
  // Desktop note height tiers + balanced two-column card flow
  // ---------------------------------------------------------------------
  function desktopRootFontPx() {
    return parseFloat(window.getComputedStyle(document.documentElement).fontSize) || 16;
  }

  function desktopCssLength(value, fallback) {
    const text = String(value || "").trim();
    const rem = /^(-?[\d.]+)rem$/.exec(text);
    if (rem) return parseFloat(rem[1]) * desktopRootFontPx();
    const px = parseFloat(text);
    return Number.isFinite(px) ? px : fallback;
  }

  // Pick the smallest note-card tier (2U/3U/4U) that can fully contain the
  // card's natural content height. Anything taller than 4U keeps the 超大
  // label but grows to its natural height so no title/content is clipped.
  function chooseDesktopCardTier(naturalHeight, unit) {
    const natural = Math.max(0, Number(naturalHeight) || 0);
    const u = Number(unit) > 1 ? Number(unit) : 0;
    if (!u) return { tier: NOTE_CARD_TIER_MIN, height: Math.ceil(natural) };
    for (let tier = NOTE_CARD_TIER_MIN; tier <= NOTE_CARD_TIER_MAX; tier += 1) {
      const height = tier * u;
      if (natural <= height + NOTE_CARD_TIER_TOLERANCE) return { tier, height };
    }
    return {
      tier: NOTE_CARD_TIER_MAX,
      height: Math.max(NOTE_CARD_TIER_MAX * u, Math.ceil(natural)),
    };
  }

  function desktopColumnGap() {
    const column = el.assignmentGrid ? $(".desktop-column", el.assignmentGrid) : null;
    if (!column) return 8;
    const gap = parseFloat(window.getComputedStyle(column).rowGap);
    return Number.isFinite(gap) ? gap : 8;
  }

  function measureNoteMetrics() {
    const rootFont = desktopRootFontPx();
    const bodyStyle = window.getComputedStyle(document.body);
    const noteTop = desktopCssLength(bodyStyle.getPropertyValue("--note-top"), rootFont);
    const gapY = desktopCssLength(bodyStyle.getPropertyValue("--note-gap-y"), rootFont * 0.5);
    let unit = el.desktopClock ? el.desktopClock.getBoundingClientRect().height : 0;
    if (!(unit > 8)) {
      const remHeight = parseFloat(bodyStyle.getPropertyValue("--note-panel-height"));
      unit = (Number.isFinite(remHeight) && remHeight > 0 ? remHeight : 3.7) * rootFont;
    }
    let dockHeight = el.desktopDock ? el.desktopDock.getBoundingClientRect().height : 0;
    if (!(dockHeight > 8)) dockHeight = 3.4 * rootFont;
    let qrHeight = 0;
    if (el.desktopQrCard && !el.desktopQrCard.hidden) {
      const qrStyle = window.getComputedStyle(el.desktopQrCard);
      if (qrStyle.display !== "none") qrHeight = el.desktopQrCard.getBoundingClientRect().height;
    }
    const countdownVisible = Boolean(el.countdownStrip && !el.countdownStrip.hidden);
    return { rootFont, noteTop, gapY, unit, dockHeight, qrHeight, countdownVisible };
  }

  // Keep the desktop QR card (with its caption) clear of the centered dock.
  // At normal sizes the dock stays centered; when large font scaling makes the
  // QR card wider than the free space, the dock shifts right slightly; if that
  // still is not enough the caption wraps into two short lines.
  function syncDesktopQrFit() {
    if (!IS_DESKTOP || !el.desktopClock || !el.desktopDock) return;
    const qr = el.desktopQrCard;
    if (!qr) return;
    if (window.getComputedStyle(qr).display === "none") {
      document.body.classList.remove("is-qr-cramped");
      setDesktopStyleVar("--note-dock-shift", "0px");
      return;
    }
    const clockRect = el.desktopClock.getBoundingClientRect();
    const dockRect = el.desktopDock.getBoundingClientRect();
    const centeredLeft = clockRect.left + (clockRect.width - dockRect.width) / 2;
    const maxShift = Math.max(0, clockRect.right - dockRect.width - centeredLeft);
    const gap = 8;
    document.body.classList.remove("is-qr-cramped");
    let shift = Math.ceil(qr.getBoundingClientRect().right + gap - centeredLeft);
    if (shift > 0 && shift > maxShift) {
      document.body.classList.add("is-qr-cramped");
      shift = Math.ceil(qr.getBoundingClientRect().right + gap - centeredLeft);
      shift = Math.max(0, Math.min(shift, maxShift));
    }
    setDesktopStyleVar("--note-dock-shift", Math.max(0, shift || 0) + "px");
  }

  // The scrollbar gutter is measured instead of hard-coded: the note runs in
  // WebView2 on Windows and in headless Chromium during tests, whose scrollbar
  // widths differ.  The measured value feeds `--note-scrollbar-gutter`, which
  // keeps the card grid aligned with the full-width date/countdown bars.
  function syncDesktopScrollbarGutter() {
    if (!IS_DESKTOP || !el.contentMain) return 0;
    const raw = el.contentMain.offsetWidth - el.contentMain.clientWidth;
    const gutter = Number.isFinite(raw) && raw > 0.5 ? Math.round(raw * 100) / 100 : 0;
    if (gutter !== state.desktopScrollbarGutter) {
      state.desktopScrollbarGutter = gutter;
      setDesktopStyleVar("--note-scrollbar-gutter", gutter.toFixed(2) + "px");
    }
    return gutter;
  }

  function desktopCardIdSignature() {
    if (!el.assignmentGrid) return "";
    return $$(".assignment-card", el.assignmentGrid)
      .map((node) => node.dataset.assignmentId || "")
      .join(",");
  }

  // Inputs that genuinely require re-measuring cards: note width, font scale,
  // countdown visibility and the set/order of cards.  `contentMain.clientWidth`
  // is deliberately NOT part of this key: with `scrollbar-gutter: stable` the
  // content width is constant, and including it previously let a scrollbar
  // toggle trigger repeated re-measures (and the v1.5.0 note flicker) on real
  // Windows WebViews with classic, layout-consuming scrollbars.
  function desktopBalanceKey() {
    if (!IS_DESKTOP || !el.assignmentGrid) return "";
    const countdown = Boolean(el.countdownStrip && !el.countdownStrip.hidden);
    return [
      Math.round(window.innerWidth),
      Math.round(state.fontScale * 100),
      Math.round(state.desktopScrollbarGutter * 100) / 100,
      countdown ? 1 : 0,
      desktopCardIdSignature(),
    ].join("|");
  }

  // ResizeObserver guard: the note height is fixed, so content-height changes
  // (new cards, tiered heights, internal scrolling) must not schedule another
  // layout pass.  Only real viewport/font/countdown/card changes do.
  function desktopObserveKey() {
    if (!IS_DESKTOP) return "";
    return [desktopBalanceKey(), Math.round(window.innerHeight)].join("|");
  }

  // Measure every card at its real half-column width, give it an explicit
  // 2U/3U/4U (or natural >4U) height, then distribute cards greedily into two
  // balanced columns while preserving their original order.
  function layoutDesktopCards(columns) {
    if (!columns || columns.length < 2) return 0;
    const wrap = columns[0].parentElement;
    // Collect cards from BOTH columns (a rebalance after resize/font changes
    // runs on an already-split grid) and restore their original order.
    const cards = $$(".assignment-card", columns[0]).concat($$(".assignment-card", columns[1]));
    cards.sort((a, b) => {
      const ai = Number(a.style.getPropertyValue("--card-index"));
      const bi = Number(b.style.getPropertyValue("--card-index"));
      if (Number.isFinite(ai) && Number.isFinite(bi) && ai !== bi) return ai - bi;
      return 0;
    });
    if (!cards.length) return 0;
    const metrics = measureNoteMetrics();
    const unit = metrics.unit;
    if (wrap) wrap.classList.add("is-measuring");
    // Re-measure every card at real half-column width in one column.
    const frag = document.createDocumentFragment();
    cards.forEach((card) => frag.appendChild(card));
    columns[0].innerHTML = "";
    columns[1].innerHTML = "";
    columns[0].appendChild(frag);
    // Reset any explicit height so the card lays out at its natural content
    // height (full title, full content, inline media, tags).
    cards.forEach((card) => {
      card.style.height = "";
      delete card.dataset.cardTier;
      delete card.dataset.cardNaturalHeight;
      delete card.dataset.cardHeight;
    });
    const naturals = cards.map((card) => card.getBoundingClientRect().height);
    const plans = cards.map((card, index) => {
      const plan = chooseDesktopCardTier(naturals[index], unit);
      card.style.height = plan.height.toFixed(2) + "px";
      card.dataset.cardTier = String(plan.tier);
      card.dataset.cardNaturalHeight = naturals[index].toFixed(2);
      card.dataset.cardHeight = plan.height.toFixed(2);
      return { tier: plan.tier, natural: naturals[index], height: plan.height };
    });
    if (wrap) wrap.classList.remove("is-measuring");

    const gap = desktopColumnGap();
    const buckets = [[], []];
    const totals = [0, 0];
    cards.forEach((card, index) => {
      const target = totals[0] <= totals[1] ? 0 : 1;
      totals[target] += plans[index].height + (buckets[target].length ? gap : 0);
      buckets[target].push(card);
    });
    columns[0].innerHTML = "";
    columns[1].innerHTML = "";
    buckets[0].forEach((card) => columns[0].appendChild(card));
    buckets[1].forEach((card) => columns[1].appendChild(card));
    const contentHeight = Math.ceil(Math.max(totals[0], totals[1]));
    state.desktopCardLayout = { unit, gap, cards: plans, contentHeight };
    return contentHeight;
  }

  // Height of already-laid-out columns, read from the explicit card heights so
  // hover transforms or transitions can never skew the measurement.
  function desktopColumnsMeasuredHeight(columns) {
    if (!columns || !columns.length) return 0;
    const gap = desktopColumnGap();
    let max = 0;
    columns.forEach((column) => {
      const cards = $$(".assignment-card", column);
      if (!cards.length) return;
      let total = 0;
      cards.forEach((card) => {
        const explicit = parseFloat(card.dataset.cardHeight);
        const height = Number.isFinite(explicit) && explicit > 0 ? explicit : card.offsetHeight || 0;
        total += height;
      });
      total += gap * (cards.length - 1);
      if (total > max) max = total;
    });
    return Math.ceil(max);
  }

  function renderDesktopColumns(filtered) {
    if (!el.assignmentGrid) return 0;
    // Make sure the card grid is measured at the final (gutter-compensated)
    // content width; otherwise a stale gutter would choose wrong 2U/3U/4U tiers.
    syncDesktopScrollbarGutter();
    el.assignmentGrid.innerHTML =
      '<div class="desktop-columns">' +
      '<div class="desktop-column" data-desktop-column="0"></div>' +
      '<div class="desktop-column" data-desktop-column="1"></div>' +
      "</div>";
    const columns = $$(".desktop-column", el.assignmentGrid);
    if (columns.length < 2) return 0;
    columns[0].innerHTML = filtered.map(renderCard).join("");
    const contentHeight = layoutDesktopCards(columns);
    state.desktopBalanceKey = desktopBalanceKey();
    state.desktopForceBalance = false;
    return contentHeight;
  }

  function measureDesktopContentHeight() {
    if (!el.contentMain) return 0;
    const contentTop = el.contentMain.getBoundingClientRect().top;
    let bottom = contentTop;
    [el.assignmentGrid, el.emptyState].forEach((node) => {
      if (!node || node.hidden) return;
      const box = node.getBoundingClientRect();
      if (box.height > 0.5) bottom = Math.max(bottom, box.bottom);
    });
    return Math.max(0, Math.ceil(bottom - contentTop));
  }

  function setDesktopStyleVar(name, value) {
    if (document.body.style.getPropertyValue(name) !== value) {
      document.body.style.setProperty(name, value);
    }
  }

  function applyDesktopNoteLayout(metrics, contentHeight) {
    if (!IS_DESKTOP || !metrics) return;
    // v1.5.1: the note window always fills the work area.  Its top is the fixed
    // --note-top and its bottom is 8px above the window bottom, so the dock and
    // QR card stay pinned to the bottom edge whether there are 0, 1 or 30
    // homework cards.  Card content never changes the window height: anything
    // taller than the fixed content slot scrolls inside #contentMain.
    const workHeight = Math.max(0, window.innerHeight - metrics.noteTop - NOTE_BOTTOM_MARGIN);
    const headHeight = metrics.unit + metrics.gapY + (metrics.countdownVisible ? metrics.unit + metrics.gapY : 0);
    const dockReserve = Math.max(metrics.dockHeight, metrics.qrHeight) + metrics.gapY;
    const height = workHeight;
    const noteBottom = metrics.noteTop + height;
    const cardsTop = metrics.noteTop + headHeight;
    setDesktopStyleVar("--note-height", height.toFixed(2) + "px");
    setDesktopStyleVar("--note-bottom", noteBottom.toFixed(2) + "px");
    setDesktopStyleVar("--note-cards-top", cardsTop.toFixed(2) + "px");
    setDesktopStyleVar("--note-dock-reserve", dockReserve.toFixed(2) + "px");
    const effectiveUnits = metrics.unit > 0 ? height / metrics.unit : 0;
    document.body.dataset.noteUnits = String(Math.round(effectiveUnits * 100) / 100);
    delete document.body.dataset.noteTier;
    delete document.body.dataset.noteTierUnits;
    delete document.body.dataset.noteMaxUnits;
    document.body.dataset.noteHeight = String(Math.round(height * 100) / 100);
    document.body.dataset.noteBottom = String(Math.round(noteBottom * 100) / 100);
    document.body.dataset.noteCardsTop = String(Math.round(cardsTop * 100) / 100);
    document.body.dataset.noteDockReserve = String(Math.round(dockReserve * 100) / 100);
    document.body.dataset.noteContentHeight = String(Math.round(contentHeight * 100) / 100);
    document.body.dataset.noteMaxHeight = String(Math.round(workHeight * 100) / 100);
    document.body.dataset.noteWorkMaxHeight = String(Math.round(workHeight * 100) / 100);
    const availableContent = Math.max(0, noteBottom - dockReserve - cardsTop);
    state.desktopLayoutInfo = {
      workMaxHeight: workHeight,
      units: effectiveUnits,
      unit: metrics.unit,
      noteTop: metrics.noteTop,
      height,
      noteBottom,
      cardsTop,
      dockReserve,
      contentHeight,
      availableContent,
      scrolls: contentHeight > availableContent + 1,
      countdownVisible: metrics.countdownVisible,
      cards: state.desktopCardLayout ? state.desktopCardLayout.cards : [],
    };
    state.desktopObservedKey = desktopObserveKey();
  }

  function runDesktopNoteLayout(options) {
    if (!IS_DESKTOP || !el.contentMain) return;
    const opts = typeof options === "boolean" ? { immediate: options } : (options || {});
    if (state.desktopLayoutBusy) {
      state.desktopLayoutPending = true;
      return;
    }
    state.desktopLayoutBusy = true;
    try {
      syncDesktopScrollbarGutter();
      let contentHeight = 0;
      const columns = el.assignmentGrid ? $$(".desktop-column", el.assignmentGrid) : [];
      const hasColumns = columns.length === 2 && el.assignmentGrid && !el.assignmentGrid.hidden;
      const key = desktopBalanceKey();
      if (hasColumns && (opts.force || state.desktopForceBalance || key !== state.desktopBalanceKey)) {
        contentHeight = layoutDesktopCards(columns);
        state.desktopBalanceKey = desktopBalanceKey();
        state.desktopForceBalance = false;
      } else if (hasColumns) {
        contentHeight = desktopColumnsMeasuredHeight(columns);
      } else {
        state.desktopCardLayout = null;
        contentHeight = measureDesktopContentHeight();
      }
      syncDesktopQrFit();
      applyDesktopNoteLayout(measureNoteMetrics(), contentHeight);
    } finally {
      state.desktopLayoutBusy = false;
    }
    scheduleDesktopRegion();
    if (state.desktopLayoutPending && state.desktopLayoutChain < 2) {
      // Coalesce at most two follow-up passes triggered while a layout was
      // running; this guarantees a noisy ResizeObserver can never spin the
      // note into an endless re-measure loop.
      state.desktopLayoutPending = false;
      state.desktopLayoutChain += 1;
      scheduleDesktopLayout({ followUp: true });
    } else {
      state.desktopLayoutPending = false;
    }
  }

  function scheduleDesktopLayout(options) {
    if (!IS_DESKTOP) return;
    const opts = typeof options === "boolean" ? { immediate: options } : (options || {});
    if (opts.force) state.desktopForceBalance = true;
    if (!opts.followUp) state.desktopLayoutChain = 0;
    if (state.desktopLayoutTimer) window.clearTimeout(state.desktopLayoutTimer);
    state.desktopLayoutTimer = window.setTimeout(() => {
      state.desktopLayoutTimer = null;
      runDesktopNoteLayout();
    }, opts.immediate ? 0 : NOTE_LAYOUT_DELAY);
  }

  // History must not be rebuilt on every 2.5s poll: the archive is only
  // re-rendered when its visible data signature changes, and a rebuild keeps
  // the scroll position / focused row instead of jumping back to the top.
  function historyDataSignature(items) {
    const list = items || historyAssignments();
    return list.map((item) => [
      item.id,
      item.updated_at || "",
      item.locked ? 1 : 0,
      item.due_date || "",
      item.due_time || "",
      item.scope || "",
      item.subject || "",
      item.level || "",
      item.subject_name || "",
      item.level_name || "",
      item.title || "",
      item.content || "",
      (item.attachments || []).map((att) => [att.id, att.name || "", att.thumb_url || "", att.size || 0].join(":")).join(","),
    ].join("~")).join("|");
  }

  function renderHistoryTimeline() {
    if (!el.historyBody) return false;
    const items = historyAssignments();
    const signature = historyDataSignature(items);
    if (state.historySignature === signature && el.historyBody.dataset.historyRendered === "1") {
      return false;
    }
    const previousScroll = el.historyBody.scrollTop;
    const active = document.activeElement;
    const focusNode = active && active.closest ? active.closest("[data-history-id]") : null;
    const focusHistoryId = focusNode ? focusNode.dataset.historyId : "";
    state.historySignature = signature;
    if (el.historyCount) {
      el.historyCount.textContent = items.length ? "共 " + items.length + " 项已截止" : "暂无已截止作业";
    }
    const restoreState = () => {
      el.historyBody.dataset.historyRendered = "1";
      const maxScroll = Math.max(0, el.historyBody.scrollHeight - el.historyBody.clientHeight);
      el.historyBody.scrollTop = Math.min(previousScroll, maxScroll);
      if (focusHistoryId) {
        const node = el.historyBody.querySelector('[data-history-id="' + focusHistoryId + '"]');
        if (node && typeof node.focus === "function") {
          try {
            node.focus({ preventScroll: true });
          } catch (error) {
            /* best effort */
          }
        }
      }
    };
    if (!items.length) {
      el.historyBody.innerHTML =
        '<div class="history-empty">' +
        '<span class="history-empty-icon" aria-hidden="true">' + icon("history") + "</span>" +
        "<strong>暂无历史作业</strong>" +
        "<p>当作业超过截止日期与时间后，会自动归档到这里。</p>" +
        "</div>";
      restoreState();
      scheduleDesktopRegion(true);
      return true;
    }
    const groups = new Map();
    items.forEach((item) => {
      const key = item.due_date || "未设置日期";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    });
    let index = 0;
    const html = Array.from(groups.entries()).map(([dateKey, list]) => {
      const heading = dateKey === "未设置日期" ? dateKey : formatFullDate(dateKey);
      const entries = list.map((item) => {
        const tags = [];
        if (item.scope === "all") {
          tags.push('<span class="tag tag-all">全科</span>');
        } else {
          tags.push('<span class="tag tag-subject">' + esc(item.subject_name) + "</span>");
          if (item.level_name) tags.push('<span class="tag tag-level">' + esc(item.level_name) + "</span>");
        }
        if (item.locked) tags.push(lockTagHtml(true));
        const content = item.content
          ? '<span class="history-content">' + esc(item.content) + "</span>"
          : "";
        const count = (item.attachments || []).length;
        const attachmentHtml = count
          ? '<span class="history-meta">' + icon("file") + "<span>附件 " + count + " 个</span></span>"
          : "";
        const timeLabel = item.due_time ? item.due_time : "当天";
        const title = esc(item.title);
        return (
          '<button class="history-item" type="button" data-history-id="' + item.id + '"' +
          ' aria-label="查看历史作业：' + title + '">' +
          '<span class="history-time">' + esc(timeLabel) + "</span>" +
          '<span class="history-rail" aria-hidden="true"><span class="history-dot"></span></span>' +
          '<span class="history-entry">' +
          '<span class="history-card-head">' + tags.join("") + "</span>" +
          '<strong class="history-title">' + title + "</strong>" +
          content +
          attachmentHtml +
          "</span>" +
          "</button>"
        );
      }).join("");
      return (
        '<section class="history-group">' +
        '<h3 class="history-date"><span class="history-date-dot" aria-hidden="true"></span>' + esc(heading) + "</h3>" +
        '<div class="history-items">' + entries + "</div>" +
        "</section>"
      );
    }).join("");
    el.historyBody.innerHTML = html;
    restoreState();
    scheduleDesktopRegion(true);
    return true;
  }

  function maybeRenderHistoryTimeline() {
    if (!el.historyDialog || !el.historyDialog.open || !el.historyBody) return;
    if (el.historyBody.dataset.historyRendered === "1" && state.historySignature === historyDataSignature()) return;
    renderHistoryTimeline();
  }

  function openHistoryDialog() {
    if (!el.historyDialog) return;
    renderHistoryTimeline();
    closeOtherDialogs(el.historyDialog);
    if (!el.historyDialog.open) el.historyDialog.showModal();
    scheduleDesktopRegion(true);
  }

  // ---------------------------------------------------------------------
  // Export folder settings + image export (direct save vs browser download)
  // ---------------------------------------------------------------------
  function settingsErrorMessage(error, fallback) {
    if (error && error.status === 404) return "当前版本暂不支持此功能，请更新软件后再试。";
    return (error && error.message) || fallback;
  }

  function looksLikeAbsolutePath(value) {
    return /^(?:[A-Za-z]:[\\/]|\\\\|\/)/.test(String(value || "").trim());
  }

  function exportDirValue() {
    return String((state.settings && state.settings.export_dir) || "").trim();
  }

  function exportDefaultDirValue() {
    return String((state.settings && state.settings.export_default_dir) || "").trim();
  }

  function exportEffectiveDirValue() {
    return exportDirValue() || exportDefaultDirValue();
  }

  function syncExportDirPanel(options) {
    const opts = options || {};
    if (!el.exportDirInput) return;
    const configured = exportDirValue();
    const fallback = exportDefaultDirValue();
    const effective = configured || fallback;
    if (opts.force || (document.activeElement !== el.exportDirInput && !state.exportDirDirty)) {
      el.exportDirInput.value = configured;
      state.exportDirDirty = false;
    }
    el.exportDirInput.placeholder = fallback || "留空使用默认下载文件夹";
    if (el.exportDefaultDirHint) {
      el.exportDefaultDirHint.textContent = fallback
        ? "默认目录：" + fallback
        : "默认目录：系统下载文件夹（由软件自动确定）";
    }
    if (el.exportEffectivePath) {
      el.exportEffectivePath.textContent = effective
        ? "当前生效：" + effective
        : "当前生效：系统默认下载文件夹";
    }
    const native = Boolean(state.native);
    if (el.exportChooseFolderBtn) {
      el.exportChooseFolderBtn.disabled = !native || state.exportDirBusy;
      el.exportChooseFolderBtn.title = native
        ? "选择导出文件夹"
        : "浏览器模式请手动填写绝对路径";
    }
    if (el.exportBrowserNote) el.exportBrowserNote.hidden = native;
    if (el.exportSaveDirBtn) el.exportSaveDirBtn.disabled = state.exportDirBusy;
    if (el.exportResetDirBtn) el.exportResetDirBtn.disabled = state.exportDirBusy;
    if (el.exportOpenDirBtn) el.exportOpenDirBtn.disabled = state.exportDirBusy;
  }

  async function saveExportDir(value, options) {
    const opts = options || {};
    if (state.exportDirBusy) return;
    hideError(el.exportDirError);
    const raw = String(value == null ? "" : value).trim();
    if (raw && !looksLikeAbsolutePath(raw)) {
      const message = "请填写绝对路径，例如 C:\\Users\\老师\\Downloads 或 /home/老师/Downloads。";
      showError(el.exportDirError, message);
      toast("导出路径需为绝对路径。", { error: true });
      if (el.exportDirInput) el.exportDirInput.focus();
      return;
    }
    state.exportDirBusy = true;
    syncExportDirPanel();
    try {
      const saved = await apiRequest("/api/settings", {
        method: "PUT",
        json: { export_dir: raw },
        timeout: 15000,
      });
      if (saved && typeof saved === "object") {
        state.settings = Object.assign({}, state.settings, saved);
      }
      if (!saved || typeof saved.export_dir !== "string") {
        state.settings = Object.assign({}, state.settings, { export_dir: raw });
      }
      state.exportDirDirty = false;
      syncExportDirPanel({ force: true });
      toast(opts.reset || !raw ? "已恢复默认导出位置。" : "导出路径已保存。");
    } catch (error) {
      const message = settingsErrorMessage(error, "保存导出路径失败，请重试。");
      showError(el.exportDirError, message);
      toast(message, { error: true });
    } finally {
      state.exportDirBusy = false;
      syncExportDirPanel();
    }
  }

  async function resetExportDir() {
    if (state.exportDirBusy) return;
    if (el.exportDirInput) el.exportDirInput.value = "";
    state.exportDirDirty = false;
    await saveExportDir("", { reset: true });
  }

  async function chooseExportFolder() {
    if (!state.native || state.exportDirBusy) return;
    if (typeof state.native.choose_folder !== "function") {
      toast("当前版本不支持选择文件夹，请手动填写绝对路径。", { error: true });
      return;
    }
    hideError(el.exportDirError);
    state.exportDirBusy = true;
    syncExportDirPanel();
    try {
      const initial = (el.exportDirInput && el.exportDirInput.value.trim()) || exportEffectiveDirValue() || "";
      const result = await state.native.choose_folder(initial);
      if (result && typeof result === "object") {
        if (result.ok === false && result.error) throw new Error(String(result.error));
        const picked = String(result.path || "").trim();
        if (picked && el.exportDirInput) {
          el.exportDirInput.value = picked;
          state.exportDirDirty = true;
          toast("已选择文件夹，点击“保存路径”后生效。");
        }
      }
    } catch (error) {
      const message = (error && error.message) || "选择文件夹失败，请重试。";
      showError(el.exportDirError, message);
      toast(message, { error: true });
    } finally {
      state.exportDirBusy = false;
      syncExportDirPanel();
    }
  }

  async function openExportDir() {
    if (state.exportDirBusy) return;
    state.exportDirBusy = true;
    syncExportDirPanel();
    try {
      const result = await apiRequest("/api/export/open", { method: "POST", json: {}, timeout: 15000 });
      if (result && result.path) toast("已打开导出文件夹：" + result.path, { duration: 3800 });
      else toast("已打开导出文件夹。");
    } catch (error) {
      toast(settingsErrorMessage(error, "无法打开导出文件夹。"), { error: true });
    } finally {
      state.exportDirBusy = false;
      syncExportDirPanel();
    }
  }

  function exportFilename(response, scope) {
    const fallback = "班级作业板-" + (scope === "history" ? "历史作业-" : "") +
      localDateKey(new Date()).replace(/-/g, "") + ".png";
    const header = response.headers.get("Content-Disposition") || "";
    const extended = /filename\*=UTF-8''([^;]+)/i.exec(header);
    if (extended) {
      try {
        return decodeURIComponent(extended[1].trim());
      } catch (error) {
        /* use fallback */
      }
    }
    const plain = /filename="?([^";]+)"?/i.exec(header);
    if (plain) return plain[1].trim();
    return fallback;
  }

  async function exportBoardImage(scope, button) {
    if (state.exporting) return;
    state.exporting = true;
    const original = button ? button.innerHTML : "";
    if (button) {
      button.disabled = true;
      button.textContent = "导出中…";
    }
    const scopeKey = scope || "all";
    // Desktop app or a configured export folder: the backend writes the PNG
    // straight into the folder and reports the full path. Plain browsers
    // without a configured folder keep the original download behaviour.
    const saveDirectly = Boolean(state.native) || Boolean(exportDirValue());
    try {
      if (saveDirectly) {
        const result = await apiRequest("/api/export/image?scope=" + encodeURIComponent(scopeKey), {
          method: "POST",
          json: {},
          timeout: 60000,
        });
        if (result && result.ok === false) throw new Error(result.error || "导出失败。");
        const target = result && (result.path || result.directory || result.filename);
        if (!target) throw new Error("导出完成，但未返回保存路径。");
        toast((scopeKey === "history" ? "已导出历史时间轴到：" : "已导出未截止作业到：") + target, { duration: 5600 });
        return;
      }
      const response = await fetch("/api/export/image?scope=" + encodeURIComponent(scopeKey), {
        cache: "no-store",
      });
      if (!response.ok) {
        let message = "导出失败（" + response.status + "）";
        try {
          const data = await response.json();
          if (data && data.error) message = data.error;
        } catch (error) {
          /* keep generic */
        }
        throw new Error(message);
      }
      const blob = await response.blob();
      const name = exportFilename(response, scopeKey);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = name;
      link.style.display = "none";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 5000);
      toast((scopeKey === "history" ? "已导出历史时间轴：" : "已导出未截止作业：") + name);
    } catch (error) {
      toast(settingsErrorMessage(error, "导出失败，请稍后重试。"), { error: true });
    } finally {
      state.exporting = false;
      if (button) {
        button.disabled = false;
        button.innerHTML = original;
      }
    }
  }

  async function saveDefaultDueTime() {
    hideError(el.defaultDueTimeError);
    const value = el.defaultDueTimeInput ? el.defaultDueTimeInput.value.trim() : "";
    if (!isValidTimeValue(value)) {
      showError(el.defaultDueTimeError, "请输入 24 小时制时间 HH:MM（00:00–23:59）。");
      if (el.defaultDueTimeInput) el.defaultDueTimeInput.focus();
      return;
    }
    const button = el.saveDefaultDueTimeBtn;
    if (button) button.disabled = true;
    try {
      const saved = await apiRequest("/api/settings", {
        method: "PUT",
        json: { default_due_time: value },
      });
      state.settings = Object.assign({}, state.settings, saved || {}, { default_due_time: value });
      state.defaultDueTime = (saved && saved.default_due_time) || value;
      syncDefaultDueLabels();
      try {
        await refreshBoard();
      } catch (error) {
        /* Polling will catch up. */
      }
      toast("默认截止时间已保存为 " + state.defaultDueTime + "。");
    } catch (error) {
      showError(el.defaultDueTimeError, error.message || "默认截止时间保存失败，请重试。");
    } finally {
      if (button) button.disabled = false;
      syncDefaultDueLabels();
    }
  }

  async function maximizeNativeWindow() {
    if (!state.native) {
      toast("浏览器模式无法最大化独立窗口，请直接调整浏览器窗口。", { error: true });
      return;
    }
    try {
      await state.native.window_action("maximize");
      toast("窗口已最大化；点击“小窗口”可还原。");
    } catch (error) {
      toast("最大化窗口失败：" + (error.message || "请稍后重试。"), { error: true });
    }
  }

  async function smallNativeWindow() {
    if (!state.native) {
      toast("浏览器模式无法调整独立窗口，请直接调整浏览器窗口。", { error: true });
      return;
    }
    if (!IS_DESKTOP) {
      try {
        await state.native.window_action("restore");
      } catch (error) {
        /* not maximized or unsupported; resize below still applies */
      }
    }
    await resizeNativeWindow(IS_DESKTOP ? 560 : 1200, IS_DESKTOP ? 680 : 760);
  }

  async function setAssignmentLock(locked) {
    const current = state.assignment;
    if (!current || current.mode !== "edit" || current.id == null || current.saving) return;
    const nextLocked = Boolean(locked);
    if (Boolean(current.locked) === nextLocked) return;
    if (el.assignmentLockBtn) el.assignmentLockBtn.disabled = true;
    try {
      await apiRequest("/api/assignments/" + current.id + "/lock", {
        method: "POST",
        json: { locked: nextLocked },
      });
      current.locked = nextLocked;
      const item = findAssignment(Number(current.id));
      if (item) item.locked = nextLocked;
      syncAssignmentLockUi();
      try {
        await refreshBoard();
      } catch (error) {
        /* Polling will eventually refresh. */
      }
      toast(nextLocked ? "作业已锁定，解锁后才能修改或删除。" : "已解锁，现在可以修改了。");
      if (!nextLocked && el.assignmentDialog && el.assignmentDialog.open && el.assignmentTitle) {
        el.assignmentTitle.focus();
      }
    } catch (error) {
      toast(error.message || "锁定状态没有保存成功，请重试。", { error: true });
    } finally {
      if (el.assignmentLockBtn) el.assignmentLockBtn.disabled = false;
      syncAssignmentLockUi();
    }
  }

  function syncAssignmentLockUi() {
    const current = state.assignment || {};
    const isEdit = current.mode === "edit" && current.id != null;
    const locked = Boolean(current.locked) && isEdit;
    if (el.assignmentLockBtn) {
      el.assignmentLockBtn.hidden = !isEdit;
      el.assignmentLockBtn.className = "btn assignment-lock-btn btn-soft" + (locked ? " is-locked" : "");
      el.assignmentLockBtn.setAttribute("aria-pressed", locked ? "true" : "false");
      el.assignmentLockBtn.title = locked ? "解锁后才能修改、删除或更换附件" : "锁定后不可修改、删除或更换附件";
      if (el.assignmentLockBtnText) el.assignmentLockBtnText.textContent = locked ? "解锁" : "锁定此作业";
      const use = el.assignmentLockBtn.querySelector("use");
      if (use) use.setAttribute("href", locked ? "#icon-unlock" : "#icon-lock");
    }
    if (el.assignmentLockNotice) el.assignmentLockNotice.hidden = !locked;
    if (el.assignmentBody) {
      el.assignmentBody.classList.toggle("is-locked", locked);
      if ("inert" in el.assignmentBody) el.assignmentBody.inert = locked;
      else el.assignmentBody.setAttribute("aria-disabled", locked ? "true" : "false");
    }
    if (el.assignmentForm) el.assignmentForm.classList.toggle("is-locked", locked);
    if (el.assignmentDeleteBtn) el.assignmentDeleteBtn.hidden = !isEdit || locked;
    if (el.assignmentSaveBtn) {
      el.assignmentSaveBtn.hidden = locked;
      el.assignmentSaveBtn.disabled = locked || Boolean(current.saving);
    }
    if (el.assignmentDialogSub) {
      if (locked) el.assignmentDialogSub.textContent = "这张作业已锁定；解锁后才能修改、删除或更换附件。";
      else if (isEdit) el.assignmentDialogSub.textContent = "修改后立即更新白板。";
      else el.assignmentDialogSub.textContent = "先选预设或直接填写，保存后立即显示在白板上。";
    }
  }

  // Locked homework shows an icon-only tag (a padlock) everywhere; the
  // accessible name and tooltip still say 已锁定.
  function lockTagHtml(locked) {
    if (!locked) return "";
    return '<span class="tag tag-locked" title="已锁定" aria-label="已锁定">' + icon("lock") + "</span>";
  }

  function renderCard(assignment, index) {
    const colors = cardColors(assignment);
    const tags = [];
    if (assignment.scope === "all") {
      tags.push('<span class="tag tag-all">全科</span>');
    } else {
      tags.push('<span class="tag tag-subject">' + esc(assignment.subject_name) + "</span>");
      if (assignment.level_name) tags.push('<span class="tag tag-level">' + esc(assignment.level_name) + "</span>");
    }
    const locked = Boolean(assignment.locked);
    if (locked) tags.push(lockTagHtml(true));
    const due = dueInfo(assignment.due_date, assignment.due_time);
    const attachmentList = assignment.attachments || [];
    const imageAttachments = attachmentList.filter((item) => item.previewable && item.thumb_url);
    const fileAttachments = attachmentList.filter((item) => !(item.previewable && item.thumb_url));
    if (fileAttachments.length || (!imageAttachments.length && attachmentList.length)) {
      const count = fileAttachments.length || attachmentList.length;
      const label = imageAttachments.length
        ? "另有 " + count + " 个文件附件，可在编辑窗口或大屏模式查看"
        : "有 " + count + " 个附件，可在编辑窗口或大屏模式查看";
      tags.push(
        '<span class="tag tag-muted tag-att-count" title="' + label + '">' + icon("file") +
        '<span>' + count + "</span></span>"
      );
    }
    const title = esc(assignment.title);
    const content = assignment.content
      ? '<p class="card-content" title="' + esc(assignment.content) + '">' + esc(assignment.content) + "</p>"
      : "";
    const dueBadge = due
      ? '<span class="due-badge ' + esc(due.cls) + '">' + esc(due.text) + "</span>"
      : "";
    const attachmentsHtml = !IS_DESKTOP && attachmentList.length
      ? '<div class="card-attachments">' + attachmentList.map(renderAttachment).join("") + "</div>"
      : "";
    let inlineMedia = "";
    if (IS_DESKTOP && imageAttachments.length) {
      const shown = imageAttachments.slice(0, 2);
      const more = imageAttachments.length - shown.length;
      inlineMedia =
        '<div class="card-inline-media" aria-label="图片附件预览">' +
        shown.map((item) => (
          '<button class="card-inline-thumb" type="button" data-action="preview" data-attachment-id="' + item.id +
          '" title="查看图片：' + esc(item.name) + '" aria-label="查看图片 ' + esc(item.name) + '">' +
          '<img loading="lazy" src="' + esc(item.thumb_url) + '" alt="' + esc(item.name) + '"></button>'
        )).join("") +
        (more > 0 ? '<span class="card-inline-more">+' + more + "</span>" : "") +
        "</div>";
    }
    const metaHtml = IS_DESKTOP
      ? ""
      : '<div class="card-meta">' +
        '<div class="card-byline"><span title="发布于 ' + esc(formatDateTime(assignment.created_at)) + '">' +
        esc(formatRelativeDateTime(assignment.created_at)) + "</span></div>" +
        '<div class="card-actions">' +
        '<button class="card-action" type="button" data-action="edit" data-assignment-id="' + assignment.id + '"' +
        ' aria-label="编辑 ' + title + '">' + icon("pencil") + "<span>编辑</span></button>" +
        '<button class="card-action is-danger" type="button" data-action="delete" data-assignment-id="' + assignment.id + '"' +
        (locked ? " disabled" : "") + ' aria-label="删除 ' + title + '">' + icon("trash") + "<span>删除</span></button>" +
        "</div></div>";
    // The locked state is conveyed by the padlock tag's title/aria-label.
    // Cards are keyboard reachable: Enter/Space opens the editor (desktop
    // notes have no inner controls; classic cards keep their edit/delete
    // buttons, which stop propagation via the click/keydown guards).
    const cardTooltip = locked ? "点击卡片查看并解锁" : "点击卡片编辑";
    const cardLabel = (locked ? "查看或解锁作业：" : "编辑作业：") + assignment.title;
    const cardRole = IS_DESKTOP ? ' role="button"' : "";
    const mediaClass = inlineMedia ? (" has-media" + (imageAttachments.length === 1 ? " has-media-1" : "")) : "";
    return (
      '<article class="assignment-card' + (locked ? " is-locked" : "") + mediaClass + '" data-assignment-id="' + assignment.id + '"' +
      ' data-locked="' + (locked ? "1" : "0") + '"' +
      ' tabindex="0"' + cardRole +
      ' aria-label="' + esc(cardLabel) + '"' +
      ' title="' + esc(cardTooltip) + '"' +
      ' style="--card-soft:' + esc(colors.soft) + ";--card-accent:" + esc(colors.accent) + ";--card-index:" + index + '">' +
      '<div class="card-top">' +
      '<div class="card-tags">' + tags.join("") + "</div>" +
      dueBadge +
      "</div>" +
      '<h3 class="card-title" title="' + title + '">' + title + "</h3>" +
      content +
      attachmentsHtml +
      inlineMedia +
      metaHtml +
      "</article>"
    );
  }

  function renderAttachment(attachment) {
    const name = esc(attachment.name);
    if (attachment.previewable && attachment.thumb_url) {
      return (
        '<button class="att-thumb" type="button" data-action="preview" data-attachment-id="' + attachment.id + '"' +
        ' title="查看图片：' + name + '" aria-label="查看图片 ' + name + '">' +
        '<img loading="lazy" src="' + esc(attachment.thumb_url) + '" alt="' + name + '">' +
        "</button>"
      );
    }
    const iconName = attachment.is_image ? "image" : attachment.is_video ? "file" : "file";
    return (
      '<button class="att-chip" type="button" data-action="open-attachment" data-attachment-id="' + attachment.id + '"' +
      ' title="用电脑默认程序打开：' + name + '">' +
      icon(iconName) + '<span class="att-name">' + name + "</span>" +
      "</button>"
    );
  }

  // ---------------------------------------------------------------------
  // Upload QR / upload card
  // ---------------------------------------------------------------------
  // Let the sidebar URL wrap cleanly between host and path instead of
  // orphaning a single trailing letter.
  function uploadUrlHtml(url) {
    const value = String(url || "");
    const match = /^(https?:\/\/[^/]+)(\/.*)?$/i.exec(value);
    if (!match) return esc(value);
    return esc(match[1]) + "<wbr>" + esc(match[2] || "");
  }

  function updateUploadUi() {
    if (!el.uploadCard) return;
    const net = state.network || {};
    const url = net.upload_url || "";
    const available = Boolean(url);
    el.uploadCard.classList.toggle("is-offline", !available);
    el.uploadQrWrap.hidden = !available;
    el.uploadOffline.hidden = available;
    el.uploadCard.title = available ? "放大手机上传二维码" : "查看手机上传说明";
    if (el.sidebarUploadUrl) {
      el.sidebarUploadUrl.innerHTML = available ? uploadUrlHtml(url) : "未连接局域网";
    }
    if (el.desktopQrCard) {
      el.desktopQrCard.classList.toggle("is-offline", !available);
      el.desktopQrCard.title = available ? "放大手机上传二维码" : "查看手机上传说明";
    }
    if (el.desktopQrImage) el.desktopQrImage.hidden = !available;
    if (el.desktopQrOffline) el.desktopQrOffline.hidden = available;
    if (el.desktopUploadUrl) {
      el.desktopUploadUrl.textContent = available
        ? url.replace(/^https?:\/\//, "").replace(/\/upload$/, "")
        : "未连接局域网";
    }
    if (el.qrFrame) el.qrFrame.hidden = !available;
    if (el.qrLinkRow) el.qrLinkRow.hidden = !available;
    if (el.qrOffline) el.qrOffline.hidden = available;
    if (el.qrDialogUrl) el.qrDialogUrl.textContent = url || "";
    if (el.copyQrUrlBtn) el.copyQrUrlBtn.disabled = !available;
    if (el.settingsUploadUrl) el.settingsUploadUrl.textContent = available ? url : "未连接局域网";
    if (el.settingsNetworkState) {
      el.settingsNetworkState.textContent = available
        ? "已连接局域网，端口 " + (net.port || "")
        : "还没有检测到可用的局域网地址";
    }
    if (el.settingsQrBtn) el.settingsQrBtn.disabled = !available;

    if (available) {
      if (state.qrSignature !== url) {
        state.qrSignature = url;
        const src = "/api/qr.svg?ts=" + Date.now();
        if (el.sidebarQr) el.sidebarQr.src = src;
        if (el.desktopQr) el.desktopQr.src = src;
        if (el.qrDialogImage) el.qrDialogImage.src = src;
        if (el.settingsQr) el.settingsQr.src = src;
      }
    } else {
      state.qrSignature = "";
      [el.sidebarQr, el.desktopQr, el.qrDialogImage, el.settingsQr].forEach((img) => {
        if (img) img.removeAttribute("src");
      });
    }
  }

  function openQrDialog() {
    updateUploadUi();
    if (!el.qrDialog) return;
    if (el.qrDialog.open) return;
    closeOtherDialogs(el.qrDialog);
    el.qrDialog.showModal();
  }

  async function copyQrUrl() {
    const url = (state.network && state.network.upload_url) || "";
    if (!url) {
      toast("还没有可复制的上传地址。", { error: true });
      return;
    }
    const copied = await copyText(url);
    if (copied) toast("上传链接已复制。");
    else toast("复制失败，请手动选择链接复制。", { error: true });
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (error) {
      /* fall through to the legacy path */
    }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      area.style.pointerEvents = "none";
      document.body.appendChild(area);
      area.select();
      area.setSelectionRange(0, area.value.length);
      const ok = document.execCommand("copy");
      area.remove();
      return ok;
    } catch (error) {
      return false;
    }
  }

  // ---------------------------------------------------------------------
  // Assignment dialog
  // ---------------------------------------------------------------------
  function resetAssignmentFileInput() {
    if (el.assignmentFilesInput) el.assignmentFilesInput.value = "";
  }

  function cleanupAssignmentFiles() {
    state.assignment.files.forEach((entry) => {
      if (entry.previewUrl) URL.revokeObjectURL(entry.previewUrl);
    });
    state.assignment.files = [];
    resetAssignmentFileInput();
  }

  function applyFileInputAccept() {
    if (!el.assignmentFilesInput) return;
    const extensions = state.files && state.files.allowed_extensions;
    if (Array.isArray(extensions) && extensions.length) {
      el.assignmentFilesInput.accept = extensions.join(",");
    }
  }

  function syncDefaultDueLabels() {
    const time = state.defaultDueTime || "07:50";
    if (el.assignmentDueTimeLabel) el.assignmentDueTimeLabel.textContent = "默认 " + time;
    if (el.assignmentDefaultTimeChip) el.assignmentDefaultTimeChip.textContent = "默认 " + time;
    if (el.defaultDueTimeHint) el.defaultDueTimeHint.textContent = "当前默认：" + time + "。";
    if (el.defaultDueTimeInput && document.activeElement !== el.defaultDueTimeInput) {
      el.defaultDueTimeInput.value = time;
    }
    if (el.assignmentDueNote) {
      el.assignmentDueNote.textContent =
        "格式 YYYY/MM/DD；默认下一个工作日、按设置中的默认时间（" + time +
        "）截止；周末与法定节假日自动顺延（内置 2026–2027 年国务院安排，含调休补班日）。";
    }
  }

  function nextWeekdayDateKey() {
    const cursor = new Date();
    cursor.setHours(0, 0, 0, 0);
    while (cursor.getDay() === 0 || cursor.getDay() === 6) {
      cursor.setDate(cursor.getDate() + 1);
    }
    return localDateKey(cursor);
  }

  // Deadline dates are typed as YYYY/MM/DD (text + numeric mask) while the
  // form submits ISO YYYY-MM-DD. Shared helpers with the countdown dialog keep
  // both inputs consistent.
  function parseDueInput(raw) {
    const parsed = parseCountdownInput(raw);
    return parsed.iso ? { iso: parsed.iso } : { error: DUE_DATE_ERROR };
  }

  function dueIsoFromDisplay(raw) {
    return parseDueInput(raw).iso || "";
  }

  function dueFallbackIso(input) {
    if (input && isValidDateValue(input.dataset.lastValid)) return input.dataset.lastValid;
    return isValidDateValue(state.defaultDueDate) ? state.defaultDueDate : "";
  }

  function setDueInvalidVisual(invalid) {
    if (!el.assignmentDue) return;
    el.assignmentDue.classList.toggle("is-invalid", Boolean(invalid));
    el.assignmentDue.setAttribute("aria-invalid", invalid ? "true" : "false");
  }

  function setAssignmentDueDate(value) {
    if (!el.assignmentDue) return;
    const raw = String(value == null ? "" : value).trim();
    let iso = "";
    if (raw) iso = isValidDateValue(raw) ? raw : dueIsoFromDisplay(raw);
    const display = iso ? isoToCountdownDisplay(iso) : "";
    el.assignmentDue.value = display;
    el.assignmentDue.dataset.lastValid = iso;
    el.assignmentDue.dataset.invalid = "";
    el.assignmentDue.dataset.invalidNotified = "";
    setDueInvalidVisual(false);
  }

  function setAssignmentDueTime(value) {
    if (!el.assignmentDueTime) return;
    el.assignmentDueTime.value = value;
    el.assignmentDueTime.dataset.lastValid = value;
  }

  function renderDuePreview() {
    if (!el.assignmentDuePreview) return;
    const rawDate = el.assignmentDue ? String(el.assignmentDue.value || "").trim() : "";
    const parsedDate = rawDate ? parseDueInput(rawDate) : { iso: "" };
    const dateIso = parsedDate.iso || "";
    const timeValue = el.assignmentDueTime ? el.assignmentDueTime.value || "" : "";
    const dateOk = !rawDate || Boolean(dateIso);
    const timeOk = !timeValue || isValidTimeValue(timeValue);
    el.assignmentDuePreview.classList.toggle("is-error", !dateOk || !timeOk);
    let text = "";
    if (!dateOk) {
      text = DUE_DATE_ERROR;
    } else if (!timeOk) {
      text = "时间无效：请输入 24 小时制 HH:MM（00:00–23:59）。";
    } else if (dateIso) {
      const at = dueTimestamp({ due_date: dateIso, due_time: timeValue });
      const expired = at !== null && Date.now() >= at;
      text = "截止时间：" + formatFullDate(dateIso) + (timeValue ? " " + timeValue : " 当天结束") + (expired ? "（已过期）" : "");
    } else {
      text = "未设置截止日期时，卡片不显示截止时间。";
    }
    el.assignmentDuePreview.textContent = text;
    const quickDate = dateIso;
    $$("[data-due-quick]", el.assignmentDialog).forEach((button) => {
      const kind = button.dataset.dueQuick;
      const target = kind === "today" ? localDateKey(new Date())
        : kind === "tomorrow" ? localDateKey(new Date(Date.now() + 86400000))
        : (state.defaultDueDate || nextWeekdayDateKey());
      button.classList.toggle("is-active", Boolean(quickDate) && quickDate === target);
      button.setAttribute("aria-pressed", quickDate && quickDate === target ? "true" : "false");
    });
    $$("[data-time-quick]", el.assignmentDialog).forEach((button) => {
      const kind = button.dataset.timeQuick;
      const target = kind === "default" ? (state.defaultDueTime || "07:50") : kind;
      button.classList.toggle("is-active", Boolean(timeValue) && timeValue === target);
      button.setAttribute("aria-pressed", timeValue && timeValue === target ? "true" : "false");
    });
  }

  function bindDateTimeInput(input, kind) {
    if (!input || input.dataset.dateBound === "1") return;
    input.dataset.dateBound = "1";
    const valid = () => isValidTimeValue(input.value);
    const normalize = () => {
      const badInput = Boolean(input.validity && input.validity.badInput);
      if (badInput || (input.value && !valid())) {
        const fallback = input.dataset.lastValid || state.defaultDueTime || "";
        input.value = fallback;
        toast("时间无效：请输入 00:00–23:59；已恢复上一次有效时间。", { error: true });
      } else if (!input.value) {
        input.dataset.lastValid = "";
      } else {
        input.dataset.lastValid = input.value;
      }
      renderDuePreview();
    };
    input.addEventListener("input", () => {
      if (input.value && valid()) input.dataset.lastValid = input.value;
      renderDuePreview();
    });
    input.addEventListener("change", normalize);
    input.addEventListener("blur", normalize);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        normalize();
      }
    });
  }

  function bindAssignmentDueInput() {
    const input = el.assignmentDue;
    if (!input || input.dataset.dueBound === "1") return;
    input.dataset.dueBound = "1";
    const restoreInvalid = () => {
      const fallbackIso = dueFallbackIso(input);
      input.value = isoToCountdownDisplay(fallbackIso);
      input.dataset.lastValid = fallbackIso;
      input.dataset.invalid = "1";
      input.dataset.invalidNotified = "1";
      setDueInvalidVisual(true);
      renderDuePreview();
    };
    const normalize = () => {
      // Keep rejections sticky until the user edits again: the restored valid
      // date is only a fallback for the field, while save() still refuses the
      // invalid attempt and asks the user to confirm a real date.
      if (input.dataset.invalid === "1") {
        const fallbackIso = dueFallbackIso(input);
        input.value = isoToCountdownDisplay(fallbackIso);
        input.dataset.lastValid = fallbackIso;
        setDueInvalidVisual(true);
        renderDuePreview();
        if (input.dataset.invalidNotified !== "1") {
          input.dataset.invalidNotified = "1";
          toast(DUE_DATE_RESTORED_ERROR, { error: true });
        }
        return;
      }
      const raw = String(input.value || "").trim();
      if (!raw) {
        input.value = "";
        input.dataset.lastValid = "";
        input.dataset.invalid = "";
        setDueInvalidVisual(false);
        hideError(el.formError);
        renderDuePreview();
        return;
      }
      const parsed = parseDueInput(raw);
      if (!parsed.iso) {
        restoreInvalid();
        toast(DUE_DATE_RESTORED_ERROR, { error: true });
        return;
      }
      input.value = isoToCountdownDisplay(parsed.iso);
      input.dataset.lastValid = parsed.iso;
      input.dataset.invalid = "";
      setDueInvalidVisual(false);
      hideError(el.formError);
      renderDuePreview();
    };
    input.addEventListener("input", () => {
      const formatted = formatCountdownInput(input.value);
      if (formatted !== input.value) input.value = formatted;
      const parsed = parseDueInput(input.value);
      if (parsed.iso) {
        // A valid (possibly non-padded) date such as 2027/2/3 or 2027/02/3
        // must clear any earlier partial-input rejection immediately; blur /
        // save then normalise it to 2027/02/03.
        input.dataset.invalid = "";
        input.dataset.invalidNotified = "";
        setDueInvalidVisual(false);
        hideError(el.formError);
        // Only a full YYYY/MM/DD value becomes the fallback for later invalid
        // input; partial dates like 2027/02/3 must not overwrite lastValid.
        if (/^\d{4}\/\d{2}\/\d{2}$/.test(input.value)) {
          input.dataset.lastValid = parsed.iso;
        }
      } else {
        input.dataset.invalid = input.value.trim() ? "1" : "";
        if (!input.value.trim()) input.dataset.invalidNotified = "";
        else if (input.dataset.invalidNotified === "1") input.dataset.invalidNotified = "";
      }
      renderDuePreview();
    });
    input.addEventListener("paste", (event) => {
      const clipboard = event.clipboardData || window.clipboardData;
      if (!clipboard) return;
      const text = clipboard.getData("text");
      if (text == null) return;
      event.preventDefault();
      // Accept pasted ISO dates (2027-01-15), slash dates (2027/1/5) and raw
      // digit strings (20270115) by formatting first, then validating.
      const formatted = formatCountdownInput(String(text).trim());
      const parsed = parseDueInput(formatted);
      input.value = parsed.iso ? isoToCountdownDisplay(parsed.iso) : formatted;
      if (parsed.iso) {
        input.dataset.lastValid = parsed.iso;
        input.dataset.invalid = "";
        input.dataset.invalidNotified = "";
        setDueInvalidVisual(false);
        hideError(el.formError);
      } else {
        input.dataset.invalid = input.value.trim() ? "1" : "";
        input.dataset.invalidNotified = "";
      }
      renderDuePreview();
    });
    input.addEventListener("change", normalize);
    input.addEventListener("blur", normalize);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        normalize();
      }
    });
  }

  function openAssignmentDialog(mode, assignment) {
    const isEdit = mode === "edit" && assignment;
    // Create mode deliberately starts with no subject selected: the teacher
    // either taps a preset or picks a subject explicitly (and then a level
    // directly below it). Edit mode and presets still fill these in.
    state.assignment = {
      mode: isEdit ? "edit" : "create",
      id: isEdit ? assignment.id : null,
      scope: isEdit ? assignment.scope : "subject",
      subject: isEdit ? (assignment.subject || "") : "",
      level: isEdit ? (assignment.level || "AB") : "AB",
      presetId: null,
      files: [],
      removed: new Set(),
      existing: isEdit ? (assignment.attachments || []).slice() : [],
      saving: false,
      locked: isEdit ? Boolean(assignment.locked) : false,
    };
    if (!isEdit) {
      el.assignmentTitle.value = "";
      el.assignmentContent.value = "";
      setAssignmentDueDate(state.defaultDueDate || "");
      if (el.assignmentDueTime) el.assignmentDueTime.value = state.defaultDueTime || "07:50";
    } else {
      el.assignmentTitle.value = assignment.title || "";
      el.assignmentContent.value = assignment.content || "";
      setAssignmentDueDate(assignment.due_date || "");
      if (el.assignmentDueTime) el.assignmentDueTime.value = assignment.due_time || "";
    }
    if (el.assignmentDueTime) el.assignmentDueTime.dataset.lastValid = el.assignmentDueTime.value || "";
    applyFileInputAccept();
    resetAssignmentFileInput();
    cleanupAssignmentFiles();
    hideError(el.formError);
    el.assignmentDialogTitle.textContent = isEdit ? "编辑作业" : "记作业";
    el.assignmentDialogSub.textContent = isEdit
      ? "修改后立即更新白板。"
      : "先选预设或直接填写，保存后立即显示在白板上。";
    el.assignmentSaveBtn.textContent = isEdit ? "保存修改" : "保存作业";
    el.assignmentPresetPanel.hidden = Boolean(isEdit);
    el.assignmentExistingFiles.hidden = !isEdit;
    syncDefaultDueLabels();
    renderAssignmentPickers();
    renderAssignmentPresets();
    renderAssignmentFileLists();
    syncAssignmentLockUi();
    renderDuePreview();
    closeOtherDialogs(el.assignmentDialog);
    if (!el.assignmentDialog.open) el.assignmentDialog.showModal();
    const modalBody = $(".assignment-body", el.assignmentDialog);
    if (modalBody) modalBody.scrollTop = 0;
    // Focus after the dialog has painted (next frame) instead of an 80ms
    // timer, so a quick click on a preset is never stolen by a late focus.
    const focusInitialControl = () => {
      if (!el.assignmentDialog.open) return;
      if (state.assignment.locked) {
        if (el.assignmentLockBtn) el.assignmentLockBtn.focus();
        return;
      }
      if (state.assignment.mode === "create") {
        const firstPreset = el.assignmentPresets ? $(".preset-chip", el.assignmentPresets) : null;
        if (firstPreset) {
          firstPreset.focus();
          return;
        }
        const firstSubject = el.assignmentSubjects ? $(".subject-option", el.assignmentSubjects) : null;
        if (firstSubject && el.assignmentSubjectField && !el.assignmentSubjectField.hidden) {
          firstSubject.focus();
          return;
        }
      }
      if (el.assignmentTitle) {
        el.assignmentTitle.focus();
      }
    };
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(focusInitialControl);
    } else {
      focusInitialControl();
    }
  }

  function renderAssignmentPickers() {
    const current = state.assignment;
    if (!subjectHasLevels(current.subject)) {
      current.level = "AB";
    } else if (!["A", "B", "AB"].includes(current.level)) {
      current.level = "AB";
    }
    $$("button", el.assignmentScope).forEach((button) => {
      const active = button.dataset.scope === current.scope;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    el.assignmentSubjectField.hidden = current.scope === "all";
    el.assignmentLevelField.hidden = current.scope === "all" || !subjectHasLevels(current.subject);
    if (el.assignmentSubjectHint) {
      el.assignmentSubjectHint.hidden = current.scope === "all" || Boolean(current.subject);
    }
    el.assignmentSubjects.innerHTML = state.subjects.map((subject) => {
      const active = current.subject === subject.key;
      return (
        '<button class="subject-option' + (active ? " is-active" : "") + '" type="button"' +
        ' data-subject-pick="' + esc(subject.key) + '" aria-pressed="' + (active ? "true" : "false") + '"' +
        ' style="--subject-color:' + esc(subject.color) + ';--subject-soft:' + esc(subject.soft) + '">' +
        '<span class="mini-tile">' + esc(subject.short) + '</span><span>' + esc(subject.name) + "</span>" +
        "</button>"
      );
    }).join("");
    $$("button", el.assignmentLevel).forEach((button) => {
      const active = button.dataset.level === current.level;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function renderAssignmentPresets() {
    if (!el.assignmentPresets) return;
    if (!state.presets.length) {
      el.assignmentPresets.innerHTML = '<span class="field-note">还没有预设。可以到“设置 → 预设作业”里添加。</span>';
      return;
    }
    el.assignmentPresets.innerHTML = state.presets.map((preset) => {
      const active = state.assignment.presetId === preset.id;
      let scope = "全科通用";
      if (preset.scope === "subject") {
        scope = preset.subject_name || "单科";
        if (preset.level_name) scope += " " + preset.level_name;
      }
      return (
        '<button class="preset-chip' + (active ? " is-active" : "") + '" type="button"' +
        ' data-preset-id="' + preset.id + '">' +
        "<span>" + esc(preset.name) + '</span><span class="chip-scope">' + esc(scope) + "</span>" +
        "</button>"
      );
    }).join("");
  }

  function applyPresetToForm(preset) {
    const current = state.assignment;
    current.presetId = preset.id;
    if (preset.scope === "subject") {
      current.scope = "subject";
      current.subject = preset.subject;
      current.level = preset.level || "AB";
    }
    // A "全科通用" preset is merely reusable for any subject; it must NOT
    // switch the assignment's publish scope to all subjects. Keep whatever
    // scope/subject/level the teacher already selected.
    el.assignmentTitle.value = preset.name;
    renderAssignmentPickers();
    renderAssignmentPresets();
    hideError(el.formError);
    window.setTimeout(() => {
      if (el.assignmentContent) el.assignmentContent.focus();
    }, 40);
  }

  function renderAssignmentFileLists() {
    if (!el.assignmentExistingFiles || !el.assignmentNewFiles) return;
    const current = state.assignment;
    if (current.existing.length) {
      el.assignmentExistingFiles.hidden = false;
      el.assignmentExistingFiles.innerHTML = current.existing.map((attachment) => {
        const removed = current.removed.has(attachment.id);
        const thumb = attachment.previewable && attachment.thumb_url
          ? '<img src="' + esc(attachment.thumb_url) + '" alt="">'
          : icon(attachment.is_image ? "image" : "file");
        return (
          '<div class="file-row' + (removed ? " is-marked-removed" : "") + '">' +
          '<span class="file-row-thumb">' + thumb + "</span>" +
          '<span class="file-row-text"><span class="file-row-name">' + esc(attachment.name) + "</span>" +
          '<span class="file-row-meta">' + formatBytes(attachment.size) + "</span>" +
          (removed ? '<span class="file-row-note">保存后删除</span>' : "") + "</span>" +
          '<button class="file-remove" type="button" data-existing-file="' + attachment.id + '">' +
          icon(removed ? "rotate" : "trash") + "<span>" + (removed ? "恢复" : "移除") + "</span></button>" +
          "</div>"
        );
      }).join("");
    } else {
      el.assignmentExistingFiles.hidden = true;
      el.assignmentExistingFiles.innerHTML = "";
    }
    el.assignmentNewFiles.innerHTML = current.files.map((entry, index) => {
      const file = entry.file;
      const thumb = entry.previewUrl
        ? '<img src="' + esc(entry.previewUrl) + '" alt="">'
        : icon("file");
      return (
        '<div class="file-row">' +
        '<span class="file-row-thumb">' + thumb + "</span>" +
        '<span class="file-row-text"><span class="file-row-name">' + esc(file.name) + "</span>" +
        '<span class="file-row-meta">' + formatBytes(file.size) + "</span></span>" +
        '<button class="file-remove" type="button" data-new-file="' + index + '">' +
        icon("trash") + "<span>移除</span></button>" +
        "</div>"
      );
    }).join("");
  }

  function maxFileLimit() {
    const value = Number(state.files && state.files.max_files);
    return Number.isFinite(value) && value > 0 ? value : 8;
  }

  function maxFileSizeLimit() {
    const value = Number(state.files && state.files.max_file_size);
    return Number.isFinite(value) && value > 0 ? value : 40 * 1024 * 1024;
  }

  function addAssignmentFiles(fileList) {
    const incoming = Array.from(fileList || []);
    if (!incoming.length) return;
    const allowed = new Set(((state.files && state.files.allowed_extensions) || []).map((ext) => String(ext).toLowerCase()));
    const maxSize = maxFileSizeLimit();
    const maxFiles = maxFileLimit();
    const current = state.assignment;
    const keptExisting = current.existing.filter((item) => !current.removed.has(item.id)).length;
    let remaining = maxFiles - keptExisting - current.files.length;
    let error = "";
    incoming.forEach((file) => {
      if (remaining <= 0) {
        error = "每项作业最多保留 " + maxFiles + " 个附件。";
        return;
      }
      const ext = extensionOf(file.name);
      if (allowed.size && !allowed.has(ext)) {
        error = "「" + file.name + "」的类型不支持。";
        return;
      }
      if (file.size <= 0) {
        error = "「" + file.name + "」是空文件。";
        return;
      }
      if (file.size > maxSize) {
        error = "「" + file.name + "」超过 " + Math.round(maxSize / 1024 / 1024) + " MB。";
        return;
      }
      const duplicate = current.files.some((entry) => (
        entry.file.name === file.name &&
        entry.file.size === file.size &&
        entry.file.lastModified === file.lastModified
      ));
      if (duplicate) return;
      const previewUrl = file.type && file.type.startsWith("image/") && !/[.](heic|heif)$/i.test(file.name)
        ? URL.createObjectURL(file)
        : null;
      current.files.push({ file, previewUrl });
      remaining -= 1;
    });
    if (error) showError(el.formError, error);
    else hideError(el.formError);
    renderAssignmentFileLists();
  }

  function toggleExistingAttachment(attachmentId) {
    const current = state.assignment;
    const attachment = current.existing.find((item) => item.id === attachmentId);
    if (!attachment) return;
    if (!current.removed.has(attachmentId)) {
      current.removed.add(attachmentId);
    } else {
      const keptExisting = current.existing.filter((item) => !current.removed.has(item.id)).length;
      if (keptExisting + current.files.length >= maxFileLimit()) {
        showError(el.formError, "最多保留 " + maxFileLimit() + " 个附件，请先移除其他文件。");
        return;
      }
      current.removed.delete(attachmentId);
      hideError(el.formError);
    }
    renderAssignmentFileLists();
  }

  function removeNewFile(index) {
    const entry = state.assignment.files[index];
    if (!entry) return;
    if (entry.previewUrl) URL.revokeObjectURL(entry.previewUrl);
    state.assignment.files.splice(index, 1);
    hideError(el.formError);
    renderAssignmentFileLists();
  }

  async function saveAssignment() {
    if (state.assignment.saving) return;
    hideError(el.formError);
    const current = state.assignment;
    if (current.locked) {
      toast("这张作业已锁定，请先点击“解锁”。");
      return;
    }
    const title = el.assignmentTitle.value.trim();
    if (!title) {
      showError(el.formError, "请填写作业标题。");
      el.assignmentTitle.focus();
      return;
    }
    if (current.scope === "subject" && !current.subject) {
      showError(el.formError, "还没有选择科目：请先点击上方预设，或在“科目”里选择一个科目后再保存。");
      const firstSubject = el.assignmentSubjects ? $(".subject-option", el.assignmentSubjects) : null;
      if (firstSubject) firstSubject.focus();
      return;
    }
    if (current.scope === "subject" && subjectHasLevels(current.subject) && !["A", "B", "AB"].includes(current.level)) {
      showError(el.formError, "请选择 A 层、B 层或 A/B 通用。");
      return;
    }
    const dueRaw = el.assignmentDue ? String(el.assignmentDue.value || "").trim() : "";
    const dueInvalid = Boolean(el.assignmentDue && el.assignmentDue.dataset.invalid === "1");
    const dueTime = el.assignmentDueTime ? el.assignmentDueTime.value.trim() : "";
    if (dueInvalid) {
      setDueInvalidVisual(true);
      showError(el.formError, DUE_DATE_RESTORED_ERROR + " 请确认截止日期后再保存。");
      el.assignmentDue.focus();
      return;
    }
    if (dueRaw && !parseDueInput(dueRaw).iso) {
      setDueInvalidVisual(true);
      showError(el.formError, DUE_DATE_ERROR);
      el.assignmentDue.focus();
      return;
    }
    const dueDate = dueRaw ? dueIsoFromDisplay(dueRaw) : "";
    if (el.assignmentDue) {
      el.assignmentDue.value = dueDate ? isoToCountdownDisplay(dueDate) : "";
      el.assignmentDue.dataset.lastValid = dueDate;
      el.assignmentDue.dataset.invalid = "";
      setDueInvalidVisual(false);
    }
    if (dueTime && !isValidTimeValue(dueTime)) {
      showError(el.formError, "截止时间无效：请使用 24 小时制 HH:MM（00:00–23:59）。");
      if (el.assignmentDueTime) el.assignmentDueTime.focus();
      return;
    }
    const form = new FormData();
    form.append("title", title);
    form.append("content", el.assignmentContent.value.trim());
    form.append("scope", current.scope);
    if (current.scope === "subject") {
      form.append("subject", current.subject);
      if (subjectHasLevels(current.subject)) form.append("level", current.level);
    }
    form.append("due_date", dueDate);
    form.append("due_time", dueTime);
    current.files.forEach((entry) => form.append("files", entry.file, entry.file.name));
    if (current.mode === "edit") {
      form.append("remove_attachment_ids", JSON.stringify(Array.from(current.removed)));
    }

    current.saving = true;
    const originalLabel = current.mode === "edit" ? "保存修改" : "保存作业";
    el.assignmentSaveBtn.disabled = true;
    el.assignmentSaveBtn.textContent = "保存中…";
    try {
      const url = current.mode === "edit" ? "/api/assignments/" + current.id : "/api/assignments";
      const saved = await apiRequest(url, {
        method: current.mode === "edit" ? "PUT" : "POST",
        body: form,
      });
      el.assignmentDialog.close();
      if (saved) revealAssignment(saved);
      try {
        await refreshBoard();
      } catch (error) {
        /* Polling will catch up; the action itself succeeded. */
      }
      const nowExpired = Boolean(saved && isExpiredAssignment(saved));
      if (nowExpired) {
        toast("作业已保存；已截止作业只在“历史”中显示。", { duration: 4600 });
      } else {
        toast(current.mode === "edit" ? "作业已更新。" : "作业已发布到白板。");
      }
    } catch (error) {
      showError(el.formError, error.message || "保存失败，请重试。");
      const formError = el.formError;
      if (formError && typeof formError.scrollIntoView === "function") {
        formError.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    } finally {
      current.saving = false;
      el.assignmentSaveBtn.disabled = false;
      el.assignmentSaveBtn.textContent = originalLabel;
    }
  }

  function revealAssignment(assignment) {
    if (!assignment) return;
    if (assignment.scope === "all") return;
    const subject = assignment.subject;
    if (!subject) return;
    if (state.filter.subject === "all") return;
    if (state.filter.subject !== subject) {
      state.filter = { subject, layer: "all" };
      return;
    }
    if (subjectHasLevels(subject) && state.filter.layer !== "all") {
      if (!(assignment.level === state.filter.layer || assignment.level === "AB")) {
        state.filter.layer = "all";
      }
    }
  }

  // ---------------------------------------------------------------------
  // Card actions
  // ---------------------------------------------------------------------
  async function deleteAssignment(assignment) {
    const confirmed = await askConfirm({
      title: "删除这项作业？",
      message: "「" + assignment.title + "」将从白板上消失，删除后不能恢复。",
      okLabel: "删除",
    });
    if (!confirmed) return;
    try {
      await apiRequest("/api/assignments/" + assignment.id, { method: "DELETE" });
      try {
        await refreshBoard();
      } catch (error) {
        /* Polling will eventually refresh. */
      }
      toast("作业已删除。");
    } catch (error) {
      toast(error.message || "删除失败，请重试。", { error: true });
    }
  }

  async function openAttachmentWithSystem(attachmentId) {
    try {
      await apiRequest("/api/attachments/" + attachmentId + "/open", { method: "POST" });
      toast("已交给电脑的默认程序打开。");
    } catch (error) {
      toast(error.message || "无法打开附件。", { error: true });
    }
  }

  function openLightbox(attachmentId) {
    const found = findAttachment(attachmentId);
    if (!found) return;
    const { attachment } = found;
    state.lightboxAttachmentId = attachmentId;
    el.lightboxName.textContent = attachment.name;
    el.lightboxImage.alt = attachment.name;
    el.lightboxImage.src = attachment.url;
    el.imageLightbox.hidden = false;
    document.body.classList.add("lightbox-open");
    scheduleDesktopRegion();
    window.setTimeout(() => {
      if (el.lightboxOpenBtn) el.lightboxOpenBtn.focus();
    }, 30);
  }

  function closeLightbox() {
    if (!el.imageLightbox || el.imageLightbox.hidden) return;
    el.imageLightbox.hidden = true;
    document.body.classList.remove("lightbox-open");
    if (el.lightboxImage) el.lightboxImage.removeAttribute("src");
    state.lightboxAttachmentId = null;
    scheduleDesktopRegion();
  }

  // ---------------------------------------------------------------------
  // Countdown dialog
  // ---------------------------------------------------------------------
  function sortCountdownsForManager() {
    const upcoming = state.countdowns
      .filter((item) => item.target_date >= state.dateKey)
      .sort((a, b) => a.target_date.localeCompare(b.target_date) || a.id - b.id);
    const past = state.countdowns
      .filter((item) => item.target_date < state.dateKey)
      .sort((a, b) => b.target_date.localeCompare(a.target_date) || b.id - a.id);
    return upcoming.concat(past);
  }

  function renderCountdownList() {
    if (!el.countdownList) return;
    const items = sortCountdownsForManager();
    if (!items.length) {
      el.countdownList.innerHTML = '<div class="countdown-empty">还没有倒计日。填上名称和日期后点“添加倒计日”。</div>';
      return;
    }
    el.countdownList.innerHTML = items.map((item) => {
      const date = parseDateOnly(item.target_date);
      const diff = diffDays(state.dateKey, item.target_date);
      const past = diff < 0;
      const today = diff === 0;
      const soon = diff > 0 && diff <= 3;
      const dayText = past ? Math.abs(diff) + " 天前结束" : diff === 0 ? "就是今天" : "还有 " + diff + " 天";
      return (
        '<div class="countdown-row' + (past ? " is-past" : "") + '">' +
        '<div class="countdown-row-date">' +
        '<span class="day">' + (date ? date.getDate() : "—") + "</span>" +
        '<span class="month">' + (date ? (date.getMonth() + 1) + "月" : "") + "</span>" +
        "</div>" +
        '<div class="countdown-row-main">' +
        '<span class="countdown-row-title">' + esc(item.title) + "</span>" +
        '<span class="countdown-row-sub">' + esc(formatFullDate(item.target_date)) + "</span>" +
        "</div>" +
        '<span class="countdown-row-days' + (today ? " is-today" : soon ? " is-soon" : "") + '">' + esc(dayText) + "</span>" +
        '<div class="countdown-row-actions">' +
        '<button class="card-action" type="button" data-countdown-edit="' + item.id + '" aria-label="编辑倒计日 ' + esc(item.title) + '">' +
        icon("pencil") + "<span>编辑</span></button>" +
        '<button class="card-action is-danger" type="button" data-countdown-delete="' + item.id + '" aria-label="删除倒计日 ' + esc(item.title) + '">' +
        icon("trash") + "<span>删除</span></button>" +
        "</div>" +
        "</div>"
      );
    }).join("");
  }

  function resetCountdownForm() {
    state.countdownEditingId = null;
    if (el.countdownTitleInput) el.countdownTitleInput.value = "";
    if (el.countdownDateInput) {
      el.countdownDateInput.value = "";
      el.countdownDateInput.dataset.lastValid = "";
      el.countdownDateInput.dataset.invalid = "";
    }
    syncCountdownQuickChips("");
    if (el.countdownSaveBtn) el.countdownSaveBtn.textContent = "添加倒计日";
    if (el.countdownCancelEditBtn) el.countdownCancelEditBtn.hidden = true;
    hideError(el.countdownError);
  }

  function quickCountdownDate(kind) {
    if (kind === "today") return localDateKey(new Date());
    if (kind === "tomorrow") return localDateKey(new Date(Date.now() + 86400000));
    return localDateKey(new Date(Date.now() + 7 * 86400000));
  }

  function syncCountdownQuickChips(iso) {
    if (!el.countdownDialog) return;
    $$("[data-countdown-quick]", el.countdownDialog).forEach((button) => {
      const target = quickCountdownDate(button.dataset.countdownQuick);
      const active = Boolean(iso) && iso === target;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function openCountdownDialog() {
    resetCountdownForm();
    renderCountdownList();
    closeOtherDialogs(el.countdownDialog);
    if (!el.countdownDialog.open) el.countdownDialog.showModal();
    const body = $(".modal-body", el.countdownDialog);
    if (body) body.scrollTop = 0;
  }

  function fillCountdownForm(item) {
    state.countdownEditingId = item.id;
    el.countdownTitleInput.value = item.title;
    const display = isoToCountdownDisplay(item.target_date);
    el.countdownDateInput.value = display;
    el.countdownDateInput.dataset.lastValid = display;
    el.countdownDateInput.dataset.invalid = "";
    syncCountdownQuickChips(item.target_date || "");
    el.countdownSaveBtn.textContent = "保存修改";
    el.countdownCancelEditBtn.hidden = false;
    hideError(el.countdownError);
    const body = $(".modal-body", el.countdownDialog);
    if (body) body.scrollTop = 0;
    el.countdownTitleInput.focus();
  }

  async function saveCountdown() {
    const title = el.countdownTitleInput.value.trim();
    const parsedDate = parseCountdownInput(el.countdownDateInput.value);
    if (!title) {
      showError(el.countdownError, "请填写倒计日名称。");
      el.countdownTitleInput.focus();
      return;
    }
    if (el.countdownDateInput.dataset.invalid === "1" || parsedDate.error || !parsedDate.iso) {
      showError(el.countdownError, COUNTDOWN_DATE_ERROR);
      el.countdownDateInput.focus();
      return;
    }
    const target = parsedDate.iso;
    const display = isoToCountdownDisplay(target);
    el.countdownDateInput.value = display;
    el.countdownDateInput.dataset.lastValid = display;
    hideError(el.countdownError);
    const editingId = state.countdownEditingId;
    const method = editingId ? "PUT" : "POST";
    const url = editingId ? "/api/countdowns/" + editingId : "/api/countdowns";
    el.countdownSaveBtn.disabled = true;
    try {
      await apiRequest(url, { method, json: { title, target_date: target } });
      resetCountdownForm();
      try {
        await refreshBoard();
      } catch (error) {
        /* ignore and let polling refresh */
      }
      renderCountdownList();
      toast(editingId ? "倒计日已更新。" : "倒计日已添加。");
    } catch (error) {
      showError(el.countdownError, error.message || "保存失败，请重试。");
    } finally {
      el.countdownSaveBtn.disabled = false;
    }
  }

  async function deleteCountdown(item) {
    const confirmed = await askConfirm({
      title: "删除这个倒计日？",
      message: "「" + item.title + "」将从倒计日和列表中移除。",
      okLabel: "删除",
    });
    if (!confirmed) return;
    try {
      await apiRequest("/api/countdowns/" + item.id, { method: "DELETE" });
      if (state.countdownEditingId === item.id) resetCountdownForm();
      try {
        await refreshBoard();
      } catch (error) {
        /* ignore */
      }
      renderCountdownList();
      toast("倒计日已删除。");
    } catch (error) {
      toast(error.message || "删除失败，请重试。", { error: true });
    }
  }

  // ---------------------------------------------------------------------
  // Settings dialog
  // ---------------------------------------------------------------------
  function syncFontControls() {
    if (!el.fontScaleReadout) return;
    const scale = state.fontScale;
    const percent = Math.round(scale * 100);
    el.fontScaleReadout.textContent = percent + "%";
    if (el.fontScaleRange) el.fontScaleRange.value = String(percent);
    if (el.fontDecreaseBtn) el.fontDecreaseBtn.disabled = scale <= MIN_FONT_SCALE + 0.001;
    if (el.fontIncreaseBtn) el.fontIncreaseBtn.disabled = scale >= MAX_FONT_SCALE - 0.001;
    $$("button", el.fontPresets).forEach((button) => {
      const target = Number(button.dataset.fontScale);
      button.classList.toggle("is-active", Math.abs(target - scale) < 0.001);
    });
  }

  function applyFontScale(value, options) {
    const opts = options || {};
    const numeric = Number(value);
    const scale = Math.min(MAX_FONT_SCALE, Math.max(MIN_FONT_SCALE, Math.round((Number.isFinite(numeric) ? numeric : 1) * 100) / 100));
    state.fontScale = scale;
    document.documentElement.style.setProperty("--font-scale", String(scale));
    syncFontControls();
    window.requestAnimationFrame(fitNoteTitles);
    scheduleDesktopLayout({ immediate: true, force: true });
    scheduleDesktopRegion();
    if (opts.persist) {
      window.clearTimeout(state.fontSaveTimer);
      state.fontSaveTimer = window.setTimeout(() => {
        state.fontSaveTimer = null;
        saveFontScale(scale);
      }, 320);
    }
  }

  async function saveFontScale(scale) {
    try {
      const saved = await apiRequest("/api/settings", { method: "PUT", json: { font_scale: scale } });
      if (saved) state.settings = Object.assign({}, state.settings, saved);
    } catch (error) {
      toast("字体大小没有保存成功：" + (error.message || "请稍后重试。"), { error: true });
    }
  }

  function flushFontSave() {
    if (state.fontSaveTimer) {
      window.clearTimeout(state.fontSaveTimer);
      state.fontSaveTimer = null;
      saveFontScale(state.fontScale);
    }
  }

  function setPresetFormVisibility() {
    const scope = el.presetScopeSelect.value;
    el.presetSubjectField.hidden = scope !== "subject";
    if (scope !== "subject") {
      el.presetLevelField.hidden = true;
      return;
    }
    const subject = el.presetSubjectSelect.value;
    el.presetLevelField.hidden = !subjectHasLevels(subject);
    if (subjectHasLevels(subject) && !["A", "B", "AB"].includes(el.presetLevelSelect.value)) {
      el.presetLevelSelect.value = "AB";
    }
  }

  function fillPresetSubjectOptions() {
    if (!el.presetSubjectSelect) return;
    const current = el.presetSubjectSelect.value;
    el.presetSubjectSelect.innerHTML = state.subjects.map((subject) => (
      '<option value="' + esc(subject.key) + '">' + esc(subject.name) + "</option>"
    )).join("");
    if (state.subjectMap[current]) el.presetSubjectSelect.value = current;
    else if (state.subjects.length) el.presetSubjectSelect.value = state.subjects[0].key;
  }

  function resetPresetForm() {
    state.presetEditingId = null;
    if (el.presetNameInput) el.presetNameInput.value = "";
    if (el.presetScopeSelect) el.presetScopeSelect.value = "subject";
    if (el.presetSubjectSelect) {
      if (!el.presetSubjectSelect.options.length) fillPresetSubjectOptions();
      el.presetSubjectSelect.value = state.subjects.length ? state.subjects[0].key : "chinese";
    }
    if (el.presetLevelSelect) el.presetLevelSelect.value = "AB";
    if (el.presetSaveBtn) el.presetSaveBtn.textContent = "添加预设";
    if (el.presetCancelEditBtn) el.presetCancelEditBtn.hidden = true;
    hideError(el.presetError);
    setPresetFormVisibility();
  }

  function renderPresetList() {
    if (!el.presetList) return;
    if (!state.presets.length) {
      el.presetList.innerHTML = '<div class="preset-empty">还没有预设。可以在上方添加常用作业模板。</div>';
      return;
    }
    el.presetList.innerHTML = state.presets.map((preset) => {
      let badge;
      if (preset.scope === "all") {
        badge = '<span class="tag tag-all">全科通用</span>';
      } else {
        const meta = state.subjectMap[preset.subject] || {};
        badge = '<span class="tag tag-subject" style="--card-soft:' + esc(meta.soft || "#E7ECE8") +
          ';--card-accent:' + esc(meta.color || "#33443F") + '">' + esc(preset.subject_name) + "</span>";
        if (preset.level_name) badge += '<span class="tag tag-level">' + esc(preset.level_name) + "</span>";
      }
      return (
        '<div class="preset-row">' +
        '<div class="preset-row-info"><span class="preset-row-name">' + esc(preset.name) + "</span>" + badge + "</div>" +
        '<div class="preset-row-actions">' +
        '<button class="card-action" type="button" data-preset-edit="' + preset.id + '" aria-label="编辑预设 ' + esc(preset.name) + '">' +
        icon("pencil") + "</button>" +
        '<button class="card-action is-danger" type="button" data-preset-delete="' + preset.id + '" aria-label="删除预设 ' + esc(preset.name) + '">' +
        icon("trash") + "</button>" +
        "</div>" +
        "</div>"
      );
    }).join("");
  }

  function syncNetworkPanel() {
    if (!state.network) return;
    const net = state.network;
    const override = net.override_ip || "";
    const primary = net.primary_ip || "";
    const options = [];
    options.push('<option value="">' + (primary ? "自动选择（" + esc(primary) + "）" : "自动选择") + "</option>");
    (net.ips || []).forEach((ip) => {
      let label = ip;
      if (ip === primary) label += "（推荐）";
      if (override && ip === override) label += "（当前）";
      options.push('<option value="' + esc(ip) + '">' + esc(label) + "</option>");
    });
    if (!(net.ips || []).length && !override) {
      options.length = 0;
      options.push('<option value="">未检测到局域网地址</option>');
    }
    el.lanIpSelect.innerHTML = options.join("");
    el.lanIpSelect.value = override;
    el.lanIpSelect.disabled = !(net.ips || []).length && !override;
    if (el.firewallBtn) el.firewallBtn.hidden = !(state.features && state.features.firewall_setup);
    if (el.dataPath) el.dataPath.textContent = state.storagePath || "—";
    updateUploadUi();
  }

  function syncAutostartControl() {
    const supported = Boolean(state.settings && state.settings.autostart_supported);
    const enabled = Boolean(state.settings && state.settings.autostart);
    if (el.autostartSwitch) {
      el.autostartSwitch.disabled = !supported;
      el.autostartSwitch.setAttribute("aria-checked", enabled ? "true" : "false");
      el.autostartSwitch.title = supported ? "切换开机自启" : "只有 Windows 支持开机自启";
    }
    if (el.autostartNote) el.autostartNote.hidden = supported;
  }

  function syncWindowModeControl() {
    if (!el.windowModeControl) return;
    const mode = (state.settings && state.settings.window_mode) || "desktop";
    $$("[data-window-mode]", el.windowModeControl).forEach((button) => {
      const active = button.dataset.windowMode === mode;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  async function setWindowMode(mode) {
    if (!["desktop", "classic"].includes(mode)) return;
    if (((state.settings && state.settings.window_mode) || "desktop") === mode) return;
    try {
      const saved = await apiRequest("/api/settings", { method: "PUT", json: { window_mode: mode } });
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      syncWindowModeControl();
      const modeLabel = mode === "desktop" ? "桌面便签" : "大屏模式";
      if (state.native && state.native.window_action) {
        const buttons = el.windowModeControl ? $$("[data-window-mode]", el.windowModeControl) : [];
        buttons.forEach((button) => { button.disabled = true; });
        toast("正在重启并切换为" + modeLabel + "…", { duration: 6000 });
        try {
          const result = await state.native.window_action("restart");
          if (result && result.restarting) return;
        } catch (error) {
          /* fall through to the manual hint */
        }
        buttons.forEach((button) => { button.disabled = false; });
        syncWindowModeControl();
      }
      toast("已切换为" + modeLabel + "，请退出并重新打开软件。", { duration: 6200 });
    } catch (error) {
      toast("切换显示方式失败：" + (error.message || "请稍后重试。"), { error: true });
      syncWindowModeControl();
    }
  }

  // Big-screen mode only: toggle the whole sidebar (subject list + QR upload
  // card) and persist the choice as classic_sidebar_hidden.
  function readSidebarCache() {
    try {
      const raw = window.localStorage.getItem(SIDEBAR_CACHE_KEY);
      if (raw === "1") return true;
      if (raw === "0") return false;
    } catch (error) {
      /* localStorage may be unavailable */
    }
    return null;
  }

  function writeSidebarCache(hidden) {
    try {
      window.localStorage.setItem(SIDEBAR_CACHE_KEY, hidden ? "1" : "0");
    } catch (error) {
      /* best effort */
    }
  }

  function syncSidebarVisibility() {
    const hidden = Boolean(state.sidebarHidden) && !IS_DESKTOP;
    document.body.classList.toggle("is-sidebar-hidden", hidden);
    if (!el.sidebarToggleBtn) return;
    el.sidebarToggleBtn.setAttribute("aria-pressed", hidden ? "true" : "false");
    const label = hidden ? "显示侧边栏" : "隐藏侧边栏";
    el.sidebarToggleBtn.setAttribute("aria-label", label);
    el.sidebarToggleBtn.title = label;
  }

  async function toggleSidebar() {
    if (IS_DESKTOP || state.sidebarSaving || !el.sidebarToggleBtn) return;
    const previous = state.sidebarHidden;
    const next = !previous;
    state.sidebarSaving = true;
    state.sidebarHidden = next;
    state.settings = Object.assign({}, state.settings, { classic_sidebar_hidden: next });
    syncSidebarVisibility();
    el.sidebarToggleBtn.disabled = true;
    try {
      const saved = await apiRequest("/api/settings", {
        method: "PUT",
        json: { classic_sidebar_hidden: next },
      });
      if (saved && typeof saved === "object") {
        state.settings = Object.assign({}, state.settings, saved, {
          classic_sidebar_hidden: typeof saved.classic_sidebar_hidden === "boolean"
            ? saved.classic_sidebar_hidden
            : next,
        });
        if (typeof saved.classic_sidebar_hidden === "boolean") {
          state.sidebarHidden = saved.classic_sidebar_hidden;
        }
      }
      syncSidebarVisibility();
      writeSidebarCache(state.sidebarHidden);
      window.requestAnimationFrame(fitNoteTitles);
    } catch (error) {
      state.sidebarHidden = previous;
      state.settings = Object.assign({}, state.settings, { classic_sidebar_hidden: previous });
      syncSidebarVisibility();
      writeSidebarCache(previous);
      toast("侧边栏设置保存失败：" + settingsErrorMessage(error, "请稍后重试。"), { error: true });
    } finally {
      el.sidebarToggleBtn.disabled = false;
      state.sidebarSaving = false;
    }
  }

  function syncNativeControls() {
    const available = Boolean(state.native);
    if (el.browserModeNote) el.browserModeNote.hidden = available;
    if (el.windowSmallBtn) el.windowSmallBtn.disabled = !available;
    if (el.windowLargeBtn) el.windowLargeBtn.disabled = !available;
    if (el.topmostSwitch) {
      el.topmostSwitch.disabled = !available;
      el.topmostSwitch.setAttribute("aria-checked", state.settings && state.settings.on_top ? "true" : "false");
      el.topmostSwitch.title = available ? "切换窗口置顶" : "浏览器模式不支持独立窗口置顶";
    }
    syncAutostartControl();
    syncExportDirPanel();
  }

  function renderGuideStep() {
    if (!el.guideDialog) return;
    const steps = $$(".guide-step", el.guideDialog);
    const total = steps.length || 4;
    state.guideStep = Math.max(0, Math.min(total - 1, state.guideStep));
    steps.forEach((step, index) => step.classList.toggle("is-active", index === state.guideStep));
    el.guideDots.forEach((dot, index) => {
      const active = index === state.guideStep;
      dot.classList.toggle("is-active", active);
      if (active) dot.setAttribute("aria-current", "true");
      else dot.removeAttribute("aria-current");
    });
    if (el.guideProgress) el.guideProgress.textContent = (state.guideStep + 1) + " / " + total;
    if (el.guidePrevBtn) el.guidePrevBtn.disabled = state.guideStep === 0;
    if (el.guideNextBtn) el.guideNextBtn.hidden = state.guideStep >= total - 1;
    if (el.guideDoneBtn) el.guideDoneBtn.hidden = state.guideStep < total - 1;
  }

  function goGuideStep(delta) {
    if (!el.guideDialog) return;
    const steps = $$(".guide-step", el.guideDialog);
    const total = steps.length || 4;
    const next = Math.max(0, Math.min(total - 1, state.guideStep + delta));
    if (next === state.guideStep) return;
    state.guideStep = next;
    renderGuideStep();
  }

  function setGuideStep(step) {
    if (!el.guideDialog) return;
    const steps = $$(".guide-step", el.guideDialog);
    const total = steps.length || 4;
    state.guideStep = Math.max(0, Math.min(total - 1, Number(step) || 0));
    renderGuideStep();
  }

  function openGuide() {
    if (!el.guideDialog) return;
    state.guideStep = 0;
    renderGuideStep();
    closeOtherDialogs(el.guideDialog);
    if (!el.guideDialog.open) el.guideDialog.showModal();
    scheduleDesktopRegion(true);
  }

  async function markOnboardingSeen() {
    if (state.settings && state.settings.onboarding_seen === true) return;
    state.settings = Object.assign({}, state.settings, { onboarding_seen: true });
    try {
      const saved = await apiRequest("/api/settings", { method: "PUT", json: { onboarding_seen: true } });
      if (saved) state.settings = Object.assign({}, state.settings, saved);
    } catch (error) {
      /* 新手引导标记失败不阻塞使用 */
    }
  }

  function scheduleOnboarding() {
    if (state.onboardingChecked || !state.loaded) return;
    state.onboardingChecked = true;
    if (state.settings && state.settings.onboarding_seen === true) return;
    window.setTimeout(() => {
      if (state.settings && state.settings.onboarding_seen === true) return;
      if (document.querySelector("dialog[open]")) return;
      openGuide();
    }, 650);
  }

  function openSettings(tab) {
    if (!el.settingsDialog) return;
    if (el.settingsDialog.open) {
      setSettingsTab(tab || state.settingsTab);
      syncSettingsForm();
      return;
    }
    clearParentSyncTokenInput();
    state.parentSyncStatusError = "";
    state.exportDirDirty = false;
    state.settingsTab = tab || "display";
    syncSettingsForm();
    closeOtherDialogs(el.settingsDialog);
    el.settingsDialog.showModal();
    const panels = $(".settings-panels", el.settingsDialog);
    if (panels) panels.scrollTop = 0;
    if (state.settingsTab === "parent") activateParentSyncPanel();
  }

  function syncSettingsForm() {
    if (!el.settingsDialog) return;
    el.classNameInput.value = (state.settings && state.settings.class_name) || "";
    el.weatherCityInput.value = (state.settings && state.settings.weather_city) || "";
    hideError(el.classInfoError);
    hideError(el.defaultDueTimeError);
    hideError(el.parentSyncError);
    syncDefaultDueLabels();
    syncFontControls();
    syncWindowModeControl();
    syncNativeControls();
    syncSidebarVisibility();
    syncExportDirPanel({ force: true });
    fillPresetSubjectOptions();
    resetPresetForm();
    renderPresetList();
    syncNetworkPanel();
    syncParentSyncPanel({ resetUrl: true });
    if (el.aboutVersion) {
      el.aboutVersion.textContent = "版本 " + ((state.app && state.app.version) || boot.version || "1.0.0");
    }
    el.aboutVersionInline.textContent = (state.app && state.app.version) || boot.version || "1.0.0";
    setSettingsTab(state.settingsTab);
  }

  function setSettingsTab(tab) {
    state.settingsTab = tab;
    el.settingsTabs.forEach((button) => {
      const active = button.dataset.settingsTab === tab;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
    el.settingsPanels.forEach((panel) => {
      panel.hidden = panel.dataset.settingsPanel !== tab;
    });
    const panels = $(".settings-panels", el.settingsDialog);
    if (panels) panels.scrollTop = 0;
    if (tab === "parent") {
      if (parentSyncPanelActive()) activateParentSyncPanel();
    } else {
      stopParentSyncPolling();
    }
  }

  async function saveClassInfo() {
    hideError(el.classInfoError);
    const className = el.classNameInput.value.trim();
    const weatherCity = el.weatherCityInput.value.trim();
    el.saveClassInfoBtn.disabled = true;
    try {
      const saved = await apiRequest("/api/settings", {
        method: "PUT",
        json: { class_name: className, weather_city: weatherCity },
      });
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      el.weatherCityInput.value = state.settings.weather_city || "";
      el.classNameInput.value = state.settings.class_name || "";
      try {
        await refreshBoard();
      } catch (error) {
        /* ignore */
      }
      renderBranding();
      if (typeof loadWeather === "function") loadWeather(true);
      syncNetworkPanel();
      toast("班级与天气设置已保存。");
    } catch (error) {
      showError(el.classInfoError, error.message || "保存失败，请重试。");
    } finally {
      el.saveClassInfoBtn.disabled = false;
    }
  }

  async function savePreset() {
    hideError(el.presetError);
    const name = el.presetNameInput.value.trim();
    if (!name) {
      showError(el.presetError, "请填写预设名称。");
      el.presetNameInput.focus();
      return;
    }
    const scope = el.presetScopeSelect.value;
    const subject = scope === "subject" ? el.presetSubjectSelect.value : null;
    const level = scope === "subject" && subjectHasLevels(subject) ? el.presetLevelSelect.value : null;
    const editingId = state.presetEditingId;
    el.presetSaveBtn.disabled = true;
    try {
      await apiRequest(editingId ? "/api/presets/" + editingId : "/api/presets", {
        method: editingId ? "PUT" : "POST",
        json: { name, scope, subject, level },
      });
      try {
        await refreshBoard();
      } catch (error) {
        /* ignore */
      }
      resetPresetForm();
      renderPresetList();
      toast(editingId ? "预设已更新。" : "预设已添加。");
    } catch (error) {
      showError(el.presetError, error.message || "保存失败，请重试。");
    } finally {
      el.presetSaveBtn.disabled = false;
    }
  }

  function editPreset(preset) {
    if (!preset) return;
    state.presetEditingId = preset.id;
    el.presetNameInput.value = preset.name;
    el.presetScopeSelect.value = preset.scope;
    if (preset.scope === "subject") {
      el.presetSubjectSelect.value = preset.subject || (state.subjects[0] && state.subjects[0].key) || "chinese";
      el.presetLevelSelect.value = preset.level || "AB";
    }
    state.presetEditingId = preset.id;
    el.presetSaveBtn.textContent = "保存修改";
    el.presetCancelEditBtn.hidden = false;
    hideError(el.presetError);
    setPresetFormVisibility();
    el.presetNameInput.focus();
  }

  async function deletePreset(preset) {
    const confirmed = await askConfirm({
      title: "删除这个预设？",
      message: "「" + preset.name + "」将不再出现在快捷预设里，已发布的作业不会受影响。",
      okLabel: "删除",
    });
    if (!confirmed) return;
    try {
      await apiRequest("/api/presets/" + preset.id, { method: "DELETE" });
      if (state.presetEditingId === preset.id) resetPresetForm();
      try {
        await refreshBoard();
      } catch (error) {
        /* ignore */
      }
      renderPresetList();
      toast("预设已删除。");
    } catch (error) {
      toast(error.message || "删除失败，请重试。", { error: true });
    }
  }

  async function toggleAutostart() {
    if (!(state.settings && state.settings.autostart_supported)) {
      toast("开机自启目前只支持 Windows。", { error: true });
      return;
    }
    const next = !state.settings.autostart;
    if (el.autostartSwitch) el.autostartSwitch.disabled = true;
    try {
      const saved = await apiRequest("/api/settings", { method: "PUT", json: { autostart: next } });
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      syncAutostartControl();
      toast(state.settings.autostart ? "已设置开机自启。" : "已取消开机自启。");
    } catch (error) {
      toast("设置开机自启失败：" + (error.message || "请稍后重试。"), { error: true });
      syncAutostartControl();
    }
  }

  async function toggleTopmost() {
    if (!state.native) {
      toast("只有桌面独立窗口才能设置置顶。", { error: true });
      return;
    }
    const next = !(state.settings && state.settings.on_top);
    try {
      const result = await state.native.set_topmost(next);
      state.settings = Object.assign({}, state.settings, {
        on_top: result && typeof result.on_top === "boolean" ? result.on_top : next,
      });
      syncNativeControls();
      toast(state.settings.on_top ? "窗口已置顶。" : "已取消窗口置顶。");
    } catch (error) {
      toast("设置置顶失败：" + (error.message || "请稍后重试。"), { error: true });
    }
  }

  function computeWindowSize(requestedWidth, requestedHeight) {
    const minWidth = IS_DESKTOP ? MIN_NOTE_WINDOW_WIDTH : MIN_WINDOW_WIDTH;
    const minHeight = IS_DESKTOP ? MIN_NOTE_WINDOW_HEIGHT : MIN_WINDOW_HEIGHT;
    const availWidth = Number(window.screen.availWidth) || requestedWidth;
    const availHeight = Number(window.screen.availHeight) || requestedHeight;
    // The desktop note is a full-height strip on the right side: its width is
    // capped at half the screen, but its height always reaches the bottom edge
    // of the work area so the dock stays at the screen bottom (4K@300%:
    // about 620×656 CSS px).  The classic window keeps ordinary resizing.
    if (IS_DESKTOP) {
      const maxWidth = Math.max(minWidth, Math.floor(availWidth * 0.5));
      const fullHeight = Math.max(minHeight, availHeight - 24);
      return {
        width: Math.max(minWidth, Math.min(requestedWidth, maxWidth)),
        height: fullHeight,
      };
    }
    return {
      width: Math.max(minWidth, Math.min(requestedWidth, availWidth - 48)),
      height: Math.max(minHeight, Math.min(requestedHeight, availHeight - 48)),
    };
  }

  async function resizeNativeWindow(requestedWidth, requestedHeight) {
    if (!state.native) {
      toast("浏览器模式无法调整独立窗口，请直接调整浏览器窗口。", { error: true });
      return;
    }
    const size = computeWindowSize(requestedWidth, requestedHeight);
    try {
      const result = await state.native.window_action("resize", size.width, size.height);
      state.settings = Object.assign({}, state.settings, {
        window: {
          width: (result && result.width) || size.width,
          height: (result && result.height) || size.height,
        },
      });
      if (result && result.restarting) {
        if (el.windowSmallBtn) el.windowSmallBtn.disabled = true;
        if (el.windowLargeBtn) el.windowLargeBtn.disabled = true;
        toast("正在重启便签以应用新宽度…");
        return;
      }
      toast("窗口已调整为 " + size.width + " × " + size.height + "。");
    } catch (error) {
      toast("调整窗口失败：" + (error.message || "请稍后重试。"), { error: true });
    }
  }

  async function updateFullscreenButton() {
    if (!el.fullscreenIcon) return;
    const active = state.native ? state.nativeFullscreen : Boolean(document.fullscreenElement);
    const use = $("use", el.fullscreenIcon);
    if (use) use.setAttribute("href", active ? "#icon-compress" : "#icon-fullscreen");
    if (el.fullscreenBtn) {
      el.fullscreenBtn.title = active ? "退出全屏" : "全屏显示";
      el.fullscreenBtn.setAttribute("aria-label", active ? "退出全屏" : "全屏显示");
    }
    if (el.windowFullscreenBtn && !IS_DESKTOP) {
      el.windowFullscreenBtn.textContent = active ? "退出全屏" : "全屏";
    }
  }

  async function toggleFullscreen() {
    if (state.native) {
      try {
        const result = await state.native.window_action("fullscreen");
        state.nativeFullscreen = result && typeof result.fullscreen === "boolean" ? result.fullscreen : !state.nativeFullscreen;
        updateFullscreenButton();
      } catch (error) {
        toast("切换全屏失败：" + (error.message || "请稍后重试。"), { error: true });
      }
      return;
    }
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch (error) {
      toast("浏览器阻止了全屏，请按 F11 试试。", { error: true });
    }
  }

  async function openDataFolder() {
    try {
      await apiRequest("/api/system/open-data", { method: "POST" });
    } catch (error) {
      toast(error.message || "无法打开数据文件夹。", { error: true });
    }
  }

  async function launchFirewallSetup() {
    if (!(state.features && state.features.firewall_setup)) {
      el.firewallBtn.hidden = true;
      return;
    }
    el.firewallBtn.disabled = true;
    try {
      await apiRequest("/api/system/firewall", { method: "POST" });
      toast("已请求管理员权限。请在 Windows 弹窗中点击“是”，完成后让手机重新扫码。", { duration: 5200 });
    } catch (error) {
      toast(error.message || "无法启动防火墙修复。", { error: true });
    } finally {
      el.firewallBtn.disabled = false;
    }
  }

  async function quitApplication() {
    const confirmed = await askConfirm({
      title: "退出班级作业板？",
      message: IS_DESKTOP
        ? "退出后桌面便签会消失，手机上传也会停止。作业记录已经自动保存。"
        : "退出后白板将不再显示，手机上传也会停止。作业记录已经自动保存。",
      okLabel: "退出",
    });
    if (!confirmed) return;
    if (state.native) {
      try {
        await state.native.window_action("quit");
      } catch (error) {
        toast("退出失败：" + (error.message || "请直接关闭窗口。"), { error: true });
      }
      return;
    }
    try {
      await apiRequest("/api/system/shutdown", { method: "POST" });
    } catch (error) {
      toast(error.message || "无法退出，请关闭运行本程序的窗口。", { error: true });
    }
  }

  async function changeLanIp() {
    if (!el.lanIpSelect) return;
    const value = el.lanIpSelect.value || "";
    el.lanIpSelect.disabled = true;
    try {
      const saved = await apiRequest("/api/settings", { method: "PUT", json: { lan_ip: value } });
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      try {
        await refreshBoard();
      } catch (error) {
        /* ignore */
      }
      syncNetworkPanel();
      toast(value ? "已切换到 " + value + "。" : "已恢复自动选择网络地址。");
    } catch (error) {
      toast(error.message || "切换网络地址失败。", { error: true });
      syncNetworkPanel();
    } finally {
      el.lanIpSelect.disabled = false;
    }
  }

  async function refreshNetworkAddress() {
    el.refreshNetworkBtn.disabled = true;
    try {
      const current = (state.settings && state.settings.lan_ip) || "";
      const saved = await apiRequest("/api/settings", { method: "PUT", json: { lan_ip: current } });
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      // This endpoint performs the one synchronous full enumeration, so the
      // normal /api/board polling remains non-blocking.
      await apiRequest("/api/network/refresh", { method: "POST" });
      try {
        await refreshBoard();
      } catch (error) {
        /* ignore */
      }
      syncNetworkPanel();
      toast("已重新检测局域网地址。");
    } catch (error) {
      toast(error.message || "刷新失败，请稍后重试。", { error: true });
    } finally {
      el.refreshNetworkBtn.disabled = false;
    }
  }

  // ---------------------------------------------------------------------
  // Parent read-only page sync settings
  // ---------------------------------------------------------------------
  function parentSyncPanelActive() {
    return Boolean(el.settingsDialog && el.settingsDialog.open && state.settingsTab === "parent");
  }

  function parentSyncIsEnabled() {
    if (state.settings && typeof state.settings.parent_sync_enabled === "boolean") {
      return state.settings.parent_sync_enabled;
    }
    return Boolean(state.parentSync && state.parentSync.enabled);
  }

  function parentSyncIsConfigured() {
    if (state.parentSync && typeof state.parentSync.token_configured === "boolean") {
      return state.parentSync.token_configured;
    }
    return Boolean(state.settings && state.settings.parent_sync_configured);
  }

  function parentSyncIsInProgress() {
    if (state.parentSyncBusy === "run") return true;
    return Boolean(state.parentSync && state.parentSync.in_progress === true);
  }

  function setNodeText(node, text) {
    if (node && node.textContent !== text) node.textContent = text;
  }

  function parentSyncTimeMs(value) {
    const ms = Date.parse(String(value || ""));
    return Number.isFinite(ms) ? ms : 0;
  }

  function formatParentSyncTime(value) {
    const raw = String(value || "").trim();
    if (!raw) return "";
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) return raw;
    return (
      date.getFullYear() + "-" + pad2(date.getMonth() + 1) + "-" + pad2(date.getDate()) +
      " " + pad2(date.getHours()) + ":" + pad2(date.getMinutes()) + ":" + pad2(date.getSeconds())
    );
  }

  // Adaptive "最后同步" label: 刚刚 / X 秒前 / X 分钟前 / X 小时前 / X 天前,
  // then an absolute date-time after 30 days. The exact local timestamp always
  // goes into the element's title (tooltip).
  function formatParentSyncRelative(value, nowMs) {
    const ms = typeof value === "number" ? value : parentSyncTimeMs(value);
    if (!Number.isFinite(ms) || ms <= 0) return "";
    const now = Number.isFinite(nowMs) ? nowMs : Date.now();
    const delta = Math.max(0, now - ms);
    if (delta < 10000) return "刚刚";
    if (delta < 60000) return Math.floor(delta / 1000) + " 秒前";
    if (delta < 3600000) return Math.floor(delta / 60000) + " 分钟前";
    if (delta < 86400000) return Math.floor(delta / 3600000) + " 小时前";
    if (delta < 30 * 86400000) return Math.floor(delta / 86400000) + " 天前";
    const date = new Date(ms);
    if (Number.isNaN(date.getTime())) return "";
    return (
      date.getFullYear() + "-" + pad2(date.getMonth() + 1) + "-" + pad2(date.getDate()) +
      " " + pad2(date.getHours()) + ":" + pad2(date.getMinutes())
    );
  }

  function updateParentSyncRelativeTime(nowMs) {
    if (!el.parentSyncStatusTime) return;
    const last = parentSyncLastInfo();
    const hasLast = Boolean(last && (last.at || typeof last.ok === "boolean" || last.message));
    const atMs = last && last.at ? parentSyncTimeMs(last.at) : 0;
    if (atMs > 0) {
      const relative = formatParentSyncRelative(atMs, nowMs);
      setNodeText(el.parentSyncStatusTime, "最后同步：" + (relative || "时间未知"));
      const exactTitle = "精确时间：" + formatParentSyncTime(last.at) + "（本地时间）";
      if (el.parentSyncStatusTime.title !== exactTitle) el.parentSyncStatusTime.title = exactTitle;
    } else if (hasLast) {
      setNodeText(el.parentSyncStatusTime, "最后同步：时间未知");
      if (el.parentSyncStatusTime.title !== "尚未同步过") el.parentSyncStatusTime.title = "尚未同步过";
    } else {
      setNodeText(el.parentSyncStatusTime, "最后同步：从未同步");
      if (el.parentSyncStatusTime.title !== "尚未同步过") el.parentSyncStatusTime.title = "尚未同步过";
    }
  }

  function parentSyncLastInfo() {
    const fromSettings = state.settings && state.settings.parent_sync_last;
    const fromStatus = state.parentSync && state.parentSync.last;
    const settingsLast = fromSettings && typeof fromSettings === "object" && Object.keys(fromSettings).length ? fromSettings : null;
    const statusLast = fromStatus && typeof fromStatus === "object" && Object.keys(fromStatus).length ? fromStatus : null;
    if (settingsLast && statusLast) {
      return parentSyncTimeMs(statusLast.at) >= parentSyncTimeMs(settingsLast.at) ? statusLast : settingsLast;
    }
    return statusLast || settingsLast || {};
  }

  function normalizeParentSyncUrl(value) {
    const raw = String(value == null ? "" : value).trim();
    if (!raw) return { url: DEFAULT_PARENT_SYNC_URL, fallback: true };
    if (/\s/.test(raw)) return { error: "三方共阅地址不能包含空格。" };
    let parsed = null;
    try {
      parsed = new URL(raw);
    } catch (error) {
      parsed = null;
    }
    if (!parsed || !/^https?:$/.test(parsed.protocol) || !parsed.hostname) {
      return { error: "三方共阅地址需为 http:// 或 https:// 开头的完整地址，例如 https://homework.fire-tnt.cn。" };
    }
    if (parsed.username || parsed.password) {
      return { error: "三方共阅地址不能包含账号或密码。" };
    }
    if (parsed.search || parsed.hash) {
      return { error: "三方共阅地址不能包含 ? 参数或 # 锚点，请填写根地址。" };
    }
    return { url: raw.replace(/\/+$/, ""), fallback: false };
  }

  function withRootSlash(url) {
    try {
      const parsed = new URL(url);
      if (!parsed.pathname || parsed.pathname === "/") return parsed.origin + "/";
      return String(url).replace(/\/+$/, "");
    } catch (error) {
      return String(url || "");
    }
  }

  function parentSyncLinkInfo() {
    const raw = el.parentSyncUrlInput ? el.parentSyncUrlInput.value : "";
    const normalized = normalizeParentSyncUrl(raw);
    if (normalized.error) return normalized;
    return { url: withRootSlash(normalized.url), fallback: normalized.fallback };
  }

  function setParentSyncTokenVisible(visible) {
    if (!el.parentSyncTokenInput) return;
    el.parentSyncTokenInput.type = visible ? "text" : "password";
    if (el.parentSyncTokenToggleBtn) {
      el.parentSyncTokenToggleBtn.setAttribute("aria-pressed", visible ? "true" : "false");
      el.parentSyncTokenToggleBtn.setAttribute("aria-label", visible ? "隐藏推送令牌" : "显示推送令牌");
      setNodeText(el.parentSyncTokenToggleBtn, visible ? "隐藏" : "显示");
    }
  }

  function clearParentSyncTokenInput() {
    if (el.parentSyncTokenInput) el.parentSyncTokenInput.value = "";
    setParentSyncTokenVisible(false);
    hideError(el.parentSyncError);
  }

  function syncParentSyncSwitch() {
    if (!el.parentSyncEnabledSwitch) return;
    const enabled = parentSyncIsEnabled();
    el.parentSyncEnabledSwitch.setAttribute("aria-checked", enabled ? "true" : "false");
    el.parentSyncEnabledSwitch.title = enabled
      ? "当前已启用，点击关闭三方共阅自动同步"
      : "当前未启用，点击启用三方共阅自动同步";
  }

  function parentSyncHourlyFullEnabled() {
    if (state.settings && typeof state.settings.parent_sync_hourly_full === "boolean") {
      return state.settings.parent_sync_hourly_full;
    }
    return true;
  }

  function syncParentSyncHourlySwitch() {
    if (!el.parentSyncHourlySwitch) return;
    const enabled = parentSyncHourlyFullEnabled();
    el.parentSyncHourlySwitch.setAttribute("aria-checked", enabled ? "true" : "false");
    el.parentSyncHourlySwitch.title = enabled
      ? "当前每小时全量校准；点击关闭，仅增量推送"
      : "当前仅增量推送；点击开启每小时全量校准";
  }

  async function toggleParentSyncHourly() {
    if (!el.parentSyncHourlySwitch || state.parentSyncBusy) return;
    hideError(el.parentSyncError);
    const previous = parentSyncHourlyFullEnabled();
    const next = !previous;
    el.parentSyncHourlySwitch.setAttribute("aria-checked", next ? "true" : "false");
    state.parentSyncBusy = "hourly";
    updateParentSyncBusyUi();
    try {
      const saved = await apiRequest("/api/settings", {
        method: "PUT",
        json: { parent_sync_hourly_full: next },
      });
      state.parentSyncStatusSeq += 1;
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      state.settings = Object.assign({}, state.settings, { parent_sync_hourly_full: next });
      toast(next ? "已开启每小时全量同步。" : "已关闭每小时全量同步，仅增量推送。");
    } catch (error) {
      state.settings = Object.assign({}, state.settings, { parent_sync_hourly_full: previous });
      const message = settingsErrorMessage(error, "切换每小时全量同步失败，请稍后重试。");
      showError(el.parentSyncError, message);
      toast(message, { error: true });
    } finally {
      state.parentSyncBusy = null;
      syncParentSyncPanel({ resetUrl: false });
    }
  }

  function syncParentSyncTokenUi() {
    const configured = parentSyncIsConfigured();
    if (el.parentSyncTokenInput) {
      el.parentSyncTokenInput.placeholder = configured
        ? "已配置，留空表示不修改"
        : "粘贴推送令牌（PUSH_TOKEN）";
    }
    if (el.parentSyncTokenState) {
      setNodeText(
        el.parentSyncTokenState,
        configured
          ? "已配置令牌（不回显）；留空不修改，输入新令牌可更换。"
          : "尚未配置令牌，请粘贴 PUSH_TOKEN 后保存并同步。"
      );
      el.parentSyncTokenState.classList.toggle("is-configured", configured);
    }
  }

  function updateParentSyncBusyUi() {
    const busy = state.parentSyncBusy;
    const inProgress = parentSyncIsInProgress();
    if (el.parentSyncSaveBtn) {
      el.parentSyncSaveBtn.disabled = Boolean(busy);
      setNodeText(
        el.parentSyncSaveBtnText,
        busy === "save" ? "正在保存…" : busy === "run" ? "正在同步…" : "保存并同步"
      );
    }
    if (el.parentSyncRunBtn) {
      el.parentSyncRunBtn.disabled = Boolean(busy) || inProgress;
      setNodeText(el.parentSyncRunBtnText, inProgress ? "正在同步…" : "立即同步");
    }
    if (el.parentSyncEnabledSwitch) el.parentSyncEnabledSwitch.disabled = Boolean(busy);
    if (el.parentSyncHourlySwitch) el.parentSyncHourlySwitch.disabled = Boolean(busy);
  }

  function renderParentSyncStatus() {
    if (!el.parentSyncStatus) return;
    const last = parentSyncLastInfo();
    const hasLast = Boolean(last && (last.at || typeof last.ok === "boolean" || last.message));
    const inProgress = parentSyncIsInProgress();
    const saving = state.parentSyncBusy === "save";
    const enabled = parentSyncIsEnabled();
    const configured = parentSyncIsConfigured();
    const failed = hasLast && last.ok === false;
    const succeeded = hasLast && last.ok === true;
    const busyVisual = inProgress || saving;

    if (el.parentSyncStatusDot) {
      const dotClass = "parent-sync-dot" + (busyVisual ? " is-busy" : failed ? " is-error" : succeeded ? " is-ok" : " is-idle");
      if (el.parentSyncStatusDot.className !== dotClass) el.parentSyncStatusDot.className = dotClass;
    }
    if (el.parentSyncStatusBadge) {
      el.parentSyncStatusBadge.hidden = !busyVisual;
      if (busyVisual) setNodeText(el.parentSyncStatusBadgeText, saving ? "正在保存…" : "正在同步…");
    }

    let title = "尚未同步";
    if (inProgress) title = "正在同步…";
    else if (saving) title = "正在保存设置…";
    else if (!hasLast) title = "尚未同步";
    else if (failed) title = "同步失败";
    else if (succeeded && last.skipped === true) title = "内容未变化，已跳过同步";
    else if (succeeded) title = "同步成功";
    else title = "最近一次同步";
    setNodeText(el.parentSyncStatusTitle, title);

    if (el.parentSyncStatusTime) {
      updateParentSyncRelativeTime();
    }

    if (el.parentSyncMessageRow && el.parentSyncStatusMessage) {
      let message = "";
      if (hasLast && typeof last.message === "string") message = last.message.trim();
      if (!message && failed) message = "同步失败，请检查三方共阅地址与推送令牌后重试。";
      if (message) {
        setNodeText(el.parentSyncStatusMessage, message);
        el.parentSyncMessageRow.classList.toggle("is-error", failed);
        el.parentSyncMessageRow.hidden = false;
      } else {
        setNodeText(el.parentSyncStatusMessage, "");
        el.parentSyncMessageRow.classList.remove("is-error");
        el.parentSyncMessageRow.hidden = true;
      }
    }

    if (el.parentSyncStatusMeta) {
      const chips = [];
      if (hasLast) {
        if (last.mode === "incremental") chips.push({ text: "增量", tone: "is-mode" });
        else if (last.mode === "full") chips.push({ text: "全量", tone: "is-mode" });
        if (typeof last.assignments === "number" && Number.isFinite(last.assignments)) {
          chips.push({ text: "作业 " + last.assignments + " 项", tone: "" });
        }
        if (typeof last.images === "number" && Number.isFinite(last.images)) {
          chips.push({ text: "图片 " + last.images + " 张", tone: "" });
        }
        if (typeof last.bytes === "number" && Number.isFinite(last.bytes) && last.bytes > 0) {
          chips.push({ text: formatApproxBytes(last.bytes), tone: "" });
        }
        if (last.skipped === true) chips.push({ text: "未变化，已跳过", tone: "is-muted" });
        if (succeeded && last.skipped !== true) chips.push({ text: "已同步", tone: "is-ok" });
        if (failed) chips.push({ text: "未推送成功", tone: "is-error" });
      }
      const html = chips.map((chip) => (
        '<span class="parent-sync-chip' + (chip.tone ? " " + chip.tone : "") + '">' + esc(chip.text) + "</span>"
      )).join("");
      if (el.parentSyncStatusMeta.innerHTML !== html) el.parentSyncStatusMeta.innerHTML = html;
      el.parentSyncStatusMeta.hidden = chips.length === 0;
    }

    if (el.parentSyncStatusNote) {
      let note = "";
      if (state.parentSyncStatusError && !busyVisual) {
        note = "暂时无法读取同步状态：" + state.parentSyncStatusError + "（会自动重试）";
      } else if (!enabled) {
        note = "当前未启用三方共阅同步：不会上传任何内容。";
      } else if (!configured) {
        note = "请先填写并保存推送令牌（PUSH_TOKEN），再开始同步。";
      } else if (state.parentSyncLoaded && !hasLast && !busyVisual) {
        note = "已启用，等待首次同步；也可以点击“立即同步”。";
      }
      setNodeText(el.parentSyncStatusNote, note);
      el.parentSyncStatusNote.hidden = !note;
    }

    el.parentSyncStatus.setAttribute("aria-busy", busyVisual ? "true" : "false");
    el.parentSyncStatus.classList.toggle("is-busy", busyVisual);
    el.parentSyncStatus.classList.toggle("is-error", failed && !busyVisual);
    el.parentSyncStatus.classList.toggle("is-ok", succeeded && !busyVisual);
  }

  function syncParentSyncPanel(options) {
    const opts = options || {};
    if (el.parentSyncUrlInput && (opts.resetUrl || !el.parentSyncUrlInput.value)) {
      el.parentSyncUrlInput.value = (state.settings && state.settings.parent_sync_url) || DEFAULT_PARENT_SYNC_URL;
    }
    if (el.parentOpenPageBtn && el.parentSyncUrlInput) {
      const info = parentSyncLinkInfo();
      if (!info.error) el.parentOpenPageBtn.href = info.url;
    }
    syncParentSyncSwitch();
    syncParentSyncHourlySwitch();
    syncParentSyncTokenUi();
    updateParentSyncBusyUi();
    renderParentSyncStatus();
  }

  function applyParentSyncStatusToState(status) {
    if (!status || typeof status !== "object") return;
    const patch = {};
    if (typeof status.enabled === "boolean") patch.parent_sync_enabled = status.enabled;
    if (typeof status.url === "string" && status.url) patch.parent_sync_url = status.url;
    if (typeof status.token_configured === "boolean") patch.parent_sync_configured = status.token_configured;
    if (typeof status.parent_sync_hourly_full === "boolean") patch.parent_sync_hourly_full = status.parent_sync_hourly_full;
    if (status.last && typeof status.last === "object") patch.parent_sync_last = status.last;
    if (Object.keys(patch).length) state.settings = Object.assign({}, state.settings || {}, patch);
  }

  function startParentSyncPolling() {
    if (state.parentSyncPollTimer) return;
    state.parentSyncPollTimer = window.setInterval(() => {
      if (!parentSyncPanelActive()) {
        stopParentSyncPolling();
        return;
      }
      if (document.hidden) return;
      refreshParentSyncStatus();
    }, PARENT_SYNC_POLL_MS);
  }

  function stopParentSyncPolling() {
    if (state.parentSyncPollTimer) {
      window.clearInterval(state.parentSyncPollTimer);
      state.parentSyncPollTimer = null;
    }
  }

  function activateParentSyncPanel() {
    if (!parentSyncPanelActive()) {
      stopParentSyncPolling();
      return;
    }
    syncParentSyncPanel({ resetUrl: false });
    startParentSyncPolling();
    refreshParentSyncStatus();
  }

  async function refreshParentSyncStatus() {
    const seq = ++state.parentSyncStatusSeq;
    try {
      const status = await apiRequest("/api/parent-sync/status", { timeout: 8000 });
      if (seq !== state.parentSyncStatusSeq) return;
      if (status && typeof status === "object") {
        state.parentSync = status;
        state.parentSyncLoaded = true;
        state.parentSyncStatusError = "";
        applyParentSyncStatusToState(status);
        if (!state.parentSyncBusy) {
          syncParentSyncSwitch();
          syncParentSyncHourlySwitch();
        }
        syncParentSyncTokenUi();
        updateParentSyncBusyUi();
        renderParentSyncStatus();
      }
    } catch (error) {
      if (seq !== state.parentSyncStatusSeq) return;
      let message = (error && error.message) || "无法读取同步状态。";
      if (error && error.status === 404) message = "当前版本未提供三方共阅同步接口。";
      else if (message.length > 120 || message.indexOf("<") !== -1) message = "无法读取同步状态。";
      state.parentSyncStatusError = message;
      renderParentSyncStatus();
    }
  }

  async function performParentSync(options) {
    const opts = options || {};
    const result = await apiRequest("/api/parent-sync/run", {
      method: "POST",
      json: { force: true },
      timeout: PARENT_SYNC_RUN_TIMEOUT,
    });
    state.parentSyncStatusSeq += 1;
    if (result && typeof result === "object") {
      state.parentSync = Object.assign({}, state.parentSync || {}, result, {
        in_progress: typeof result.in_progress === "boolean" ? result.in_progress : false,
      });
      state.parentSyncLoaded = true;
      state.parentSyncStatusError = "";
      applyParentSyncStatusToState(result);
    }
    syncParentSyncSwitch();
    syncParentSyncTokenUi();
    renderParentSyncStatus();
    const last = result && result.last;
    const failed = Boolean(last && last.ok === false);
    const skipped = Boolean(last && last.skipped === true);
    const succeeded = Boolean(last && last.ok === true);
    const rawFailure = last && typeof last.message === "string" ? last.message.trim() : "";
    const failure = rawFailure || "请检查三方共阅地址与推送令牌。";
    const failureToast = /^推送失败/.test(failure) ? failure : "同步失败：" + failure;
    const defaultPrefix = opts.usedDefault ? "三方共阅地址已恢复默认；" : "";
    if (opts.fromSave) {
      if (failed) {
        toast("三方共阅设置已保存，但" + failureToast, { error: true, duration: 5600 });
      } else if (skipped) {
        toast(defaultPrefix + "三方共阅设置已保存；作业没有变化，已跳过同步。", { duration: 4600 });
      } else if (succeeded) {
        toast(defaultPrefix + "三方共阅设置已保存，并已同步到三方共阅。");
      } else {
        toast(defaultPrefix + "三方共阅设置已保存，已开始同步。");
      }
    } else if (failed) {
      toast(failureToast, { error: true, duration: 5600 });
    } else if (skipped) {
      toast("作业内容没有变化，已跳过本次同步。");
    } else if (succeeded) {
      toast("已同步到三方共阅。");
    } else {
      toast("已开始同步，请稍候查看状态。");
    }
    return result;
  }

  async function toggleParentSync() {
    if (!el.parentSyncEnabledSwitch || state.parentSyncBusy) return;
    hideError(el.parentSyncError);
    const previous = parentSyncIsEnabled();
    const next = !previous;
    const token = el.parentSyncTokenInput ? el.parentSyncTokenInput.value.trim() : "";
    const payload = { parent_sync_enabled: next };
    if (next && token) payload.parent_sync_token = token;
    el.parentSyncEnabledSwitch.setAttribute("aria-checked", next ? "true" : "false");
    state.parentSyncBusy = "toggle";
    updateParentSyncBusyUi();
    try {
      const saved = await apiRequest("/api/settings", { method: "PUT", json: payload });
      state.parentSyncStatusSeq += 1;
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      const settings = state.settings || {};
      const configuredNow = next && token
        ? true
        : typeof settings.parent_sync_configured === "boolean"
          ? settings.parent_sync_configured
          : parentSyncIsConfigured();
      state.parentSync = Object.assign({}, state.parentSync || {}, {
        enabled: typeof settings.parent_sync_enabled === "boolean" ? settings.parent_sync_enabled : next,
        url: settings.parent_sync_url || DEFAULT_PARENT_SYNC_URL,
        token_configured: configuredNow,
      });
      if (next && token) clearParentSyncTokenInput();
      if (next) {
        toast(token ? "已启用三方共阅同步并保存令牌，正在推送最新作业…" : "已启用三方共阅同步，正在推送最新作业…");
      } else {
        toast("已关闭三方共阅同步，不再自动推送。");
      }
      if (parentSyncPanelActive()) refreshParentSyncStatus();
    } catch (error) {
      el.parentSyncEnabledSwitch.setAttribute("aria-checked", previous ? "true" : "false");
      const message = (error && error.message) || "切换三方共阅同步失败，请稍后重试。";
      showError(el.parentSyncError, message);
      toast(message, { error: true });
      if (next && !token && el.parentSyncTokenInput) el.parentSyncTokenInput.focus();
    } finally {
      state.parentSyncBusy = null;
      syncParentSyncPanel({ resetUrl: false });
    }
  }

  async function saveParentSync() {
    if (!el.parentSyncUrlInput || !el.parentSyncTokenInput || !el.parentSyncSaveBtn) return;
    if (state.parentSyncBusy) return;
    hideError(el.parentSyncError);
    const rawUrl = el.parentSyncUrlInput.value.trim();
    const urlResult = normalizeParentSyncUrl(rawUrl);
    if (urlResult.error) {
      showError(el.parentSyncError, urlResult.error);
      el.parentSyncUrlInput.focus();
      return;
    }
    const token = el.parentSyncTokenInput.value.trim();
    if (!token && !parentSyncIsConfigured()) {
      showError(el.parentSyncError, "请先粘贴推送令牌（PUSH_TOKEN），再保存并同步。");
      el.parentSyncTokenInput.focus();
      return;
    }
    const payload = { parent_sync_url: urlResult.url, parent_sync_enabled: true };
    if (token) payload.parent_sync_token = token;
    state.parentSyncBusy = "save";
    updateParentSyncBusyUi();
    renderParentSyncStatus();
    try {
      const saved = await apiRequest("/api/settings", { method: "PUT", json: payload });
      state.parentSyncStatusSeq += 1;
      if (saved) state.settings = Object.assign({}, state.settings, saved);
      const settings = state.settings || {};
      const configuredNow = token
        ? true
        : typeof settings.parent_sync_configured === "boolean"
          ? settings.parent_sync_configured
          : parentSyncIsConfigured();
      state.parentSync = Object.assign({}, state.parentSync || {}, {
        enabled: typeof settings.parent_sync_enabled === "boolean" ? settings.parent_sync_enabled : true,
        url: settings.parent_sync_url || urlResult.url,
        token_configured: configuredNow,
      });
      if (token) clearParentSyncTokenInput();
      el.parentSyncUrlInput.value = settings.parent_sync_url || urlResult.url;
      syncParentSyncPanel({ resetUrl: false });
      state.parentSyncBusy = "run";
      updateParentSyncBusyUi();
      renderParentSyncStatus();
      try {
        await performParentSync({ fromSave: true, usedDefault: urlResult.fallback && !rawUrl });
      } catch (runError) {
        let message = (runError && runError.message) || "同步失败，请稍后重试。";
        if (runError && runError.status === 404) message = "同步失败：当前版本的服务端未提供三方共阅同步接口。";
        showError(el.parentSyncError, message);
        toast(message, { error: true });
        if (parentSyncPanelActive()) refreshParentSyncStatus();
      }
    } catch (error) {
      let message = (error && error.message) || "保存三方共阅设置失败，请重试。";
      if (error && error.status === 404) message = "保存失败：当前版本的服务端未提供三方共阅同步接口。";
      showError(el.parentSyncError, message);
      toast(message, { error: true });
    } finally {
      state.parentSyncBusy = null;
      syncParentSyncPanel({ resetUrl: false });
    }
  }

  async function runParentSync() {
    if (state.parentSyncBusy) {
      if (state.parentSyncBusy === "run") toast("正在同步，请稍候…");
      return;
    }
    if (parentSyncIsInProgress()) {
      hideError(el.parentSyncError);
      toast("正在同步，请稍候…");
      if (parentSyncPanelActive()) refreshParentSyncStatus();
      return;
    }
    hideError(el.parentSyncError);
    if (!parentSyncIsEnabled()) {
      showError(el.parentSyncError, "三方共阅同步尚未启用：请先开启“启用三方共阅同步”开关，或点击“保存并同步”。");
      toast("请先开启“启用三方共阅同步”开关。", { error: true });
      if (el.parentSyncEnabledSwitch) el.parentSyncEnabledSwitch.focus();
      return;
    }
    if (!parentSyncIsConfigured()) {
      showError(el.parentSyncError, "请先填写并保存推送令牌（PUSH_TOKEN）。");
      if (el.parentSyncTokenInput) el.parentSyncTokenInput.focus();
      return;
    }
    state.parentSyncBusy = "run";
    updateParentSyncBusyUi();
    renderParentSyncStatus();
    try {
      await performParentSync({ fromSave: false, usedDefault: false });
    } catch (error) {
      let message = (error && error.message) || "同步失败，请稍后重试。";
      if (error && error.status === 404) message = "同步失败：当前版本的服务端未提供三方共阅同步接口。";
      showError(el.parentSyncError, message);
      toast(message, { error: true });
      if (parentSyncPanelActive()) refreshParentSyncStatus();
    } finally {
      state.parentSyncBusy = null;
      syncParentSyncPanel({ resetUrl: false });
    }
  }

  async function copyParentSyncUrl() {
    hideError(el.parentSyncError);
    const info = parentSyncLinkInfo();
    if (info.error) {
      showError(el.parentSyncError, info.error);
      if (el.parentSyncUrlInput) el.parentSyncUrlInput.focus();
      return;
    }
    const copied = await copyText(info.url);
    if (copied) toast("三方共阅链接已复制：" + info.url, { duration: 3600 });
    else toast("复制失败，请手动选择地址复制。", { error: true });
  }

  // ---------------------------------------------------------------------
  // Desktop sticky-note window region (click-through outside notes/toolbar)
  // ---------------------------------------------------------------------
  const DESKTOP_REGION_PADDING = 10;

  function desktopRegionRects() {
    const width = window.innerWidth;
    const height = window.innerHeight;
    if (document.querySelector("dialog[open]") || (el.imageLightbox && !el.imageLightbox.hidden)) {
      return [[0, 0, width, height]];
    }
    const rects = [];
    const clip = el.contentMain ? el.contentMain.getBoundingClientRect() : null;
    const add = (node, pad, clipBox) => {
      if (!node || node.hidden) return;
      const box = node.getBoundingClientRect();
      if (!box || box.width < 1 || box.height < 1) return;
      let left = Math.floor(box.left - pad);
      let top = Math.floor(box.top - pad);
      let right = Math.ceil(box.right + pad);
      let bottom = Math.ceil(box.bottom + pad);
      if (clipBox) {
        left = Math.max(left, Math.floor(clipBox.left));
        top = Math.max(top, Math.floor(clipBox.top));
        right = Math.min(right, Math.ceil(clipBox.right));
        bottom = Math.min(bottom, Math.ceil(clipBox.bottom));
      }
      left = Math.max(0, left);
      top = Math.max(0, top);
      right = Math.min(width, right);
      bottom = Math.min(height, bottom);
      if (right > left && bottom > top) rects.push([left, top, right, bottom]);
    };
    $$(".assignment-card").forEach((node) => add(node, 12, clip));
    $$("[data-desktop-keep]").forEach((node) => add(node, DESKTOP_REGION_PADDING));
    $$("#countdownStrip .countdown-card").forEach((node) => add(node, 8));
    $$(".empty-state:not([hidden])").forEach((node) => add(node, 8, clip));
    $$("#offlineBanner:not([hidden])").forEach((node) => add(node, 8));
    $$(".loading-grid").forEach((node) => add(node, 8, clip));
    if (el.toastStack && el.toastStack.children.length) add(el.toastStack, DESKTOP_REGION_PADDING);
    if (el.contentMain && clip && el.contentMain.scrollHeight > el.contentMain.clientHeight + 2) {
      rects.push([
        Math.floor(clip.right - 14),
        Math.floor(clip.top),
        Math.ceil(clip.right),
        Math.ceil(clip.bottom),
      ]);
    }
    return rects;
  }

  function syncDesktopRegion(force) {
    if (!IS_DESKTOP) return;
    const api = nativeApi();
    if (!api || typeof api.set_desktop_region !== "function") return;
    const rects = desktopRegionRects();
    const dpr = Number(window.devicePixelRatio) || 1;
    const signature = JSON.stringify(rects) + "|" + dpr;
    if (!force && signature === state.desktopRegionSignature) return;
    state.desktopRegionSignature = signature;
    try {
      const result = api.set_desktop_region(rects, dpr);
      if (result && typeof result.catch === "function") {
        result.catch(() => {
          state.desktopRegionSignature = "";
        });
      }
    } catch (error) {
      state.desktopRegionSignature = "";
    }
  }

  function scheduleDesktopRegion(force) {
    if (!IS_DESKTOP) return;
    if (force) {
      window.setTimeout(() => syncDesktopRegion(true), 0);
      return;
    }
    if (state.desktopRegionScheduled) return;
    state.desktopRegionScheduled = true;
    window.setTimeout(() => {
      state.desktopRegionScheduled = false;
      syncDesktopRegion(false);
    }, 30);
  }

  function installDesktopModalHooks() {
    if (!IS_DESKTOP || !window.HTMLDialogElement) return;
    const proto = window.HTMLDialogElement.prototype;
    if (!proto.__homeworkBoardHooked) {
      const nativeShowModal = proto.showModal;
      const nativeClose = proto.close;
      proto.showModal = function () {
        const result = nativeShowModal.apply(this, arguments);
        scheduleDesktopRegion(true);
        return result;
      };
      proto.close = function () {
        const result = nativeClose.apply(this, arguments);
        scheduleDesktopRegion(true);
        return result;
      };
      proto.__homeworkBoardHooked = true;
    }
    document.addEventListener("close", () => scheduleDesktopRegion(true), true);
    document.addEventListener("cancel", () => scheduleDesktopRegion(true), true);
  }

  // ---------------------------------------------------------------------
  // Native detection
  // ---------------------------------------------------------------------
  function detectNative() {
    const api = nativeApi();
    if (!api) {
      state.nativeDetected = true;
      syncNativeControls();
      return;
    }
    if (state.native === api) return;
    state.native = api;
    state.nativeDetected = true;
    state.nativeFullscreen = false;
    syncNativeControls();
    updateFullscreenButton();
    scheduleDesktopRegion(true);
  }

  // ---------------------------------------------------------------------
  // Event wiring
  // ---------------------------------------------------------------------
  function wireEvents() {
    // Sticky :hover transforms are a known problem on touch screens: after a
    // finger taps and drags away, the card can stay lifted until another tap.
    // Track the last input type and suppress hover lift while using touch.
    document.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "touch" || event.pointerType === "pen") {
        document.body.classList.add("using-touch");
      } else if (event.pointerType === "mouse") {
        document.body.classList.remove("using-touch");
      }
    }, { capture: true, passive: true });
    document.addEventListener("pointermove", (event) => {
      if (event.pointerType === "mouse" && document.body.classList.contains("using-touch")) {
        document.body.classList.remove("using-touch");
      }
    }, { capture: true, passive: true });
    document.addEventListener("touchstart", () => {
      document.body.classList.add("using-touch");
    }, { capture: true, passive: true });

    el.addAssignmentBtn.addEventListener("click", () => openAssignmentDialog("create"));
    el.emptyAddBtn.addEventListener("click", () => openAssignmentDialog("create"));
    if (el.emptyGuideBtn) el.emptyGuideBtn.addEventListener("click", openGuide);
    if (el.emptyHistoryBtn) el.emptyHistoryBtn.addEventListener("click", openHistoryDialog);
    if (el.assignmentDeleteBtn) {
      el.assignmentDeleteBtn.addEventListener("click", () => {
        const current = state.assignment;
        if (!current || current.mode !== "edit" || current.id == null) return;
        const assignment = findAssignment(Number(current.id));
        if (!assignment) return;
        if (assignment.locked) {
          toast("这张便签已锁定，先解锁再删除。");
          return;
        }
        if (el.assignmentDialog.open) el.assignmentDialog.close();
        deleteAssignment(assignment);
      });
    }
    if (el.guideDialog) {
      el.guideDialog.addEventListener("close", markOnboardingSeen);
      if (el.guidePrevBtn) el.guidePrevBtn.addEventListener("click", () => goGuideStep(-1));
      if (el.guideNextBtn) el.guideNextBtn.addEventListener("click", () => goGuideStep(1));
      if (el.guideDoneBtn) el.guideDoneBtn.addEventListener("click", () => {
        markOnboardingSeen();
        if (el.guideDialog.open) el.guideDialog.close();
      });
      el.guideDots.forEach((dot) => {
        dot.addEventListener("click", () => setGuideStep(Number(dot.dataset.guideDot)));
      });
      el.guideDialog.addEventListener("keydown", (event) => {
        if (event.key === "ArrowLeft") {
          event.preventDefault();
          goGuideStep(-1);
        } else if (event.key === "ArrowRight") {
          event.preventDefault();
          goGuideStep(1);
        }
      });
      const guideBody = $(".guide-body", el.guideDialog);
      if (guideBody) {
        guideBody.addEventListener("pointerdown", (event) => {
          if (event.pointerType === "mouse" && event.button !== 0) return;
          if (event.target.closest("button, a, input, textarea, select")) return;
          state.guidePointer = { id: event.pointerId, x: event.clientX, y: event.clientY };
          try {
            guideBody.setPointerCapture(event.pointerId);
          } catch (error) {
            /* best effort */
          }
        });
        guideBody.addEventListener("pointerup", (event) => {
          const start = state.guidePointer;
          state.guidePointer = null;
          if (!start || start.id !== event.pointerId) return;
          const dx = event.clientX - start.x;
          const dy = event.clientY - start.y;
          if (Math.abs(dx) < 48 || Math.abs(dx) < Math.abs(dy) * 1.35) return;
          goGuideStep(dx < 0 ? 1 : -1);
        });
        guideBody.addEventListener("pointercancel", () => {
          state.guidePointer = null;
        });
      }
    }
    if (el.settingsGuideBtn) {
      el.settingsGuideBtn.addEventListener("click", () => {
        if (el.settingsDialog && el.settingsDialog.open) el.settingsDialog.close();
        window.setTimeout(openGuide, 60);
      });
    }
    if (el.historyBtn) el.historyBtn.addEventListener("click", openHistoryDialog);
    if (el.desktopHistoryBtn) el.desktopHistoryBtn.addEventListener("click", openHistoryDialog);
    if (el.historyExportBtn) {
      el.historyExportBtn.addEventListener("click", () => exportBoardImage("history", el.historyExportBtn));
    }
    if (el.historyBody) {
      el.historyBody.addEventListener("click", (event) => {
        const item = event.target.closest("[data-history-id]");
        if (!item) return;
        const assignment = findAssignment(Number(item.dataset.historyId));
        if (!assignment) return;
        if (el.historyDialog && el.historyDialog.open) el.historyDialog.close();
        openAssignmentDialog("edit", assignment);
      });
    }
    el.settingsBtn.addEventListener("click", () => openSettings("display"));
    el.countdownBtn.addEventListener("click", openCountdownDialog);
    el.fullscreenBtn.addEventListener("click", toggleFullscreen);
    el.uploadCard.addEventListener("click", openQrDialog);
    if (el.desktopAddBtn) el.desktopAddBtn.addEventListener("click", () => openAssignmentDialog("create"));
    if (el.desktopQrBtn) el.desktopQrBtn.addEventListener("click", openQrDialog);
    if (el.desktopQrCard) el.desktopQrCard.addEventListener("click", openQrDialog);
    if (el.desktopCountdownBtn) el.desktopCountdownBtn.addEventListener("click", openCountdownDialog);
    if (el.desktopSettingsBtn) el.desktopSettingsBtn.addEventListener("click", () => openSettings("display"));
    if (el.desktopQuitBtn) el.desktopQuitBtn.addEventListener("click", quitApplication);
    if (el.windowModeControl) {
      el.windowModeControl.addEventListener("click", (event) => {
        const button = event.target.closest("[data-window-mode]");
        if (button) setWindowMode(button.dataset.windowMode);
      });
    }
    if (el.sidebarToggleBtn) {
      el.sidebarToggleBtn.addEventListener("click", toggleSidebar);
    }

    // “今日天时” triggers: the whole date/time card in both modes; keyboard too.
    if (el.clockBox) {
      el.clockBox.addEventListener("click", openAlmanac);
      el.clockBox.addEventListener("keydown", (event) => {
        if (event.target !== el.clockBox) return;
        if (event.key === "Enter" || event.key === " " || event.key === "Spacebar") {
          event.preventDefault();
          openAlmanac();
        }
      });
    }
    if (el.desktopClock) {
      let clockPointer = null;
      el.desktopClock.addEventListener("pointerdown", (event) => {
        clockPointer = { x: event.screenX, y: event.screenY };
      });
      el.desktopClock.addEventListener("pointercancel", () => {
        clockPointer = null;
      });
      el.desktopClock.addEventListener("click", (event) => {
        const start = clockPointer;
        clockPointer = null;
        // A drag on the native window must not also open the almanac card.
        if (start && (Math.abs(event.screenX - start.x) > 8 || Math.abs(event.screenY - start.y) > 8)) return;
        openAlmanac();
      });
      el.desktopClock.addEventListener("keydown", (event) => {
        if (event.target !== el.desktopClock) return;
        if (event.key === "Enter" || event.key === " " || event.key === "Spacebar") {
          event.preventDefault();
          openAlmanac();
        }
      });
    }
    if (el.almanacBody) {
      el.almanacBody.addEventListener("click", (event) => {
        if (event.target.closest("[data-almanac-retry]")) loadAlmanac();
      });
    }
    if (el.almanacDialog) {
      el.almanacDialog.addEventListener("click", (event) => {
        if (event.target === el.almanacDialog) closeAlmanac();
      });
      el.almanacDialog.addEventListener("close", () => {
        state.almanacRequestSeq += 1;
        state.almanacData = null;
        state.almanacForecastSignature = "";
        const target = state.almanacReturnFocus;
        state.almanacReturnFocus = null;
        if (target && document.contains(target)) {
          try {
            target.focus({ preventScroll: true });
          } catch (error) {
            try {
              target.focus();
            } catch (ignored) {
              /* best effort */
            }
          }
        }
      });
    }

    el.subjectNav.addEventListener("click", (event) => {
      const button = event.target.closest("[data-subject]");
      if (!button) return;
      const key = button.dataset.subject;
      if (key === state.filter.subject && state.filter.layer === "all") return;
      state.filter = { subject: key, layer: "all" };
      renderSubjectNav();
      renderBoardContent();
      if (el.contentMain) el.contentMain.scrollTop = 0;
    });

    el.layerFilter.addEventListener("click", (event) => {
      const button = event.target.closest("[data-layer]");
      if (!button) return;
      state.filter.layer = button.dataset.layer;
      renderBoardContent();
      if (el.contentMain) el.contentMain.scrollTop = 0;
    });

    el.countdownStrip.addEventListener("click", (event) => {
      if (event.target.closest('[data-action="open-countdowns"]')) openCountdownDialog();
    });

    el.assignmentGrid.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-action]");
      if (trigger) {
        // Inner card controls (edit/delete/preview/open) must not also open
        // the editor through the card's own click handler.
        event.stopPropagation();
        const action = trigger.dataset.action;
        if (action === "edit") {
          const assignment = findAssignment(Number(trigger.dataset.assignmentId));
          if (assignment) openAssignmentDialog("edit", assignment);
        } else if (action === "delete") {
          const assignment = findAssignment(Number(trigger.dataset.assignmentId));
          if (!assignment) return;
          if (assignment.locked) {
            toast("这张作业已锁定，请先点“编辑”并解锁后再删除。");
            return;
          }
          deleteAssignment(assignment);
        } else if (action === "preview") {
          openLightbox(Number(trigger.dataset.attachmentId));
        } else if (action === "open-attachment") {
          openAttachmentWithSystem(Number(trigger.dataset.attachmentId));
        }
        return;
      }
      // Both desktop sticky notes and big-screen cards open the editor when
      // the card body (title/content/blank area) is clicked. Buttons, links
      // and other interactive children are excluded above.
      if (event.target.closest("button, a, input, textarea, select, label")) return;
      const card = event.target.closest(".assignment-card");
      if (!card) return;
      const assignment = findAssignment(Number(card.dataset.assignmentId));
      if (!assignment) return;
      openAssignmentDialog("edit", assignment);
    });

    el.assignmentGrid.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " " && event.key !== "Spacebar") return;
      if (event.target.closest("button, a, input, textarea, select, label")) return;
      const card = event.target.closest(".assignment-card");
      if (!card || event.target !== card) return;
      event.preventDefault();
      const assignment = findAssignment(Number(card.dataset.assignmentId));
      if (assignment) openAssignmentDialog("edit", assignment);
    });

    // Assignment dialog controls
    el.assignmentScope.addEventListener("click", (event) => {
      const button = event.target.closest("[data-scope]");
      if (!button) return;
      state.assignment.scope = button.dataset.scope;
      state.assignment.presetId = null;
      renderAssignmentPickers();
      renderAssignmentPresets();
    });

    el.assignmentSubjects.addEventListener("click", (event) => {
      const button = event.target.closest("[data-subject-pick]");
      if (!button) return;
      state.assignment.subject = button.dataset.subjectPick;
      state.assignment.presetId = null;
      renderAssignmentPickers();
      renderAssignmentPresets();
    });

    el.assignmentLevel.addEventListener("click", (event) => {
      const button = event.target.closest("[data-level]");
      if (!button) return;
      state.assignment.level = button.dataset.level;
      state.assignment.presetId = null;
      renderAssignmentPickers();
      renderAssignmentPresets();
    });

    el.assignmentPresets.addEventListener("click", (event) => {
      const button = event.target.closest("[data-preset-id]");
      if (!button) return;
      const preset = state.presets.find((item) => item.id === Number(button.dataset.presetId));
      if (preset) applyPresetToForm(preset);
    });

    bindAssignmentDueInput();
    bindDateTimeInput(el.assignmentDueTime, "time");
    const dueQuickBlock = $(".due-quick-block", el.assignmentDialog);
    if (dueQuickBlock) {
      dueQuickBlock.addEventListener("click", (event) => {
        const dateButton = event.target.closest("[data-due-quick]");
        if (dateButton) {
          const kind = dateButton.dataset.dueQuick;
          let value = "";
          if (kind === "today") value = localDateKey(new Date());
          else if (kind === "tomorrow") value = localDateKey(new Date(Date.now() + 86400000));
          else value = state.defaultDueDate || nextWeekdayDateKey();
          setAssignmentDueDate(value);
          hideError(el.formError);
          renderDuePreview();
          return;
        }
        const timeButton = event.target.closest("[data-time-quick]");
        if (timeButton) {
          const kind = timeButton.dataset.timeQuick;
          const value = kind === "default" ? (state.defaultDueTime || "07:50") : kind;
          setAssignmentDueTime(value);
          hideError(el.formError);
          renderDuePreview();
        }
      });
    }

    el.assignmentFilesInput.addEventListener("change", () => {
      addAssignmentFiles(el.assignmentFilesInput.files);
      resetAssignmentFileInput();
    });

    el.assignmentDropzone.addEventListener("dragover", (event) => {
      event.preventDefault();
      el.assignmentDropzone.classList.add("is-dragover");
    });

    el.assignmentDropzone.addEventListener("dragleave", () => {
      el.assignmentDropzone.classList.remove("is-dragover");
    });

    el.assignmentDropzone.addEventListener("drop", (event) => {
      event.preventDefault();
      el.assignmentDropzone.classList.remove("is-dragover");
      if (event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files.length) {
        addAssignmentFiles(event.dataTransfer.files);
      }
    });

    el.assignmentExistingFiles.addEventListener("click", (event) => {
      const button = event.target.closest("[data-existing-file]");
      if (!button) return;
      toggleExistingAttachment(Number(button.dataset.existingFile));
    });

    el.assignmentNewFiles.addEventListener("click", (event) => {
      const button = event.target.closest("[data-new-file]");
      if (!button) return;
      removeNewFile(Number(button.dataset.newFile));
    });

    el.assignmentForm.addEventListener("submit", (event) => event.preventDefault());
    el.assignmentForm.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.target.tagName !== "INPUT") return;
      if (event.target.type === "file" || event.target.type === "date") return;
      event.preventDefault();
      if (event.target === el.assignmentTitle) el.assignmentContent.focus();
    });
    el.assignmentSaveBtn.addEventListener("click", saveAssignment);
    if (el.assignmentLockBtn) {
      el.assignmentLockBtn.addEventListener("click", () => setAssignmentLock(!state.assignment.locked));
    }

    el.assignmentDialog.addEventListener("close", () => {
      cleanupAssignmentFiles();
      state.assignment.existing = [];
      state.assignment.removed = new Set();
      hideError(el.formError);
    });

    // QR dialog
    el.copyQrUrlBtn.addEventListener("click", copyQrUrl);
    el.qrGoNetworkBtn.addEventListener("click", () => {
      if (el.qrDialog.open) el.qrDialog.close();
      if (el.settingsDialog.open) {
        syncSettingsForm();
        setSettingsTab("network");
      } else {
        openSettings("network");
      }
    });

    // Countdown dialog
    if (el.countdownDateInput) {
      const input = el.countdownDateInput;
      const normalizeCountdownDate = () => {
        // Once a date was rejected, keep the rejection sticky until the user
        // edits the field again, so the change+blur pair (or clicking save)
        // cannot silently fall back to the previous valid date.
        if (input.dataset.invalid === "1") {
          input.value = input.dataset.lastValid || "";
          syncCountdownQuickChips("");
          showError(el.countdownError, COUNTDOWN_DATE_ERROR);
          return;
        }
        const parsed = parseCountdownInput(input.value);
        if (!String(input.value || "").trim()) {
          input.value = "";
          input.dataset.lastValid = "";
          input.dataset.invalid = "";
          syncCountdownQuickChips("");
          hideError(el.countdownError);
          return;
        }
        if (parsed.error || !parsed.iso) {
          input.value = input.dataset.lastValid || "";
          input.dataset.invalid = "1";
          syncCountdownQuickChips("");
          showError(el.countdownError, COUNTDOWN_DATE_ERROR);
          return;
        }
        const display = isoToCountdownDisplay(parsed.iso);
        input.value = display;
        input.dataset.lastValid = display;
        input.dataset.invalid = "";
        syncCountdownQuickChips(parsed.iso);
        hideError(el.countdownError);
      };
      input.addEventListener("input", () => {
        const formatted = formatCountdownInput(input.value);
        if (formatted !== input.value) input.value = formatted;
        const parsed = parseCountdownInput(input.value);
        if (parsed.iso) {
          input.dataset.lastValid = isoToCountdownDisplay(parsed.iso);
          input.dataset.invalid = "";
          syncCountdownQuickChips(parsed.iso);
          hideError(el.countdownError);
        } else {
          input.dataset.invalid = input.value.trim() ? "1" : "";
          syncCountdownQuickChips("");
        }
      });
      input.addEventListener("paste", (event) => {
        const clipboard = event.clipboardData || window.clipboardData;
        if (!clipboard) return;
        const text = clipboard.getData("text");
        if (text == null) return;
        event.preventDefault();
        input.value = formatCountdownInput(text);
        const parsed = parseCountdownInput(input.value);
        if (parsed.iso) {
          input.dataset.lastValid = isoToCountdownDisplay(parsed.iso);
          input.dataset.invalid = "";
          syncCountdownQuickChips(parsed.iso);
          hideError(el.countdownError);
        } else {
          input.dataset.invalid = input.value.trim() ? "1" : "";
        }
      });
      input.addEventListener("change", normalizeCountdownDate);
      input.addEventListener("blur", normalizeCountdownDate);
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          normalizeCountdownDate();
        }
      });
    }
    const countdownQuickRow = $("[data-countdown-quick]", el.countdownDialog)?.parentElement;
    if (countdownQuickRow) {
      countdownQuickRow.addEventListener("click", (event) => {
        const button = event.target.closest("[data-countdown-quick]");
        if (!button) return;
        const value = quickCountdownDate(button.dataset.countdownQuick);
        const display = isoToCountdownDisplay(value);
        el.countdownDateInput.value = display;
        el.countdownDateInput.dataset.lastValid = display;
        el.countdownDateInput.dataset.invalid = "";
        syncCountdownQuickChips(value);
        hideError(el.countdownError);
      });
    }
    el.countdownSaveBtn.addEventListener("click", saveCountdown);
    el.countdownCancelEditBtn.addEventListener("click", resetCountdownForm);
    el.countdownList.addEventListener("click", (event) => {
      const editButton = event.target.closest("[data-countdown-edit]");
      const deleteButton = event.target.closest("[data-countdown-delete]");
      if (editButton) {
        const item = state.countdowns.find((entry) => entry.id === Number(editButton.dataset.countdownEdit));
        if (item) fillCountdownForm(item);
      } else if (deleteButton) {
        const item = state.countdowns.find((entry) => entry.id === Number(deleteButton.dataset.countdownDelete));
        if (item) deleteCountdown(item);
      }
    });
    el.countdownDialog.addEventListener("close", resetCountdownForm);

    // General close buttons
    document.addEventListener("click", (event) => {
      const closer = event.target.closest("[data-close-dialog]");
      if (!closer) return;
      const dialog = document.getElementById(closer.dataset.closeDialog);
      if (dialog && dialog.open) dialog.close();
    });

    // Settings tabs and font
    el.settingsTabs.forEach((button) => {
      button.addEventListener("click", () => setSettingsTab(button.dataset.settingsTab));
    });

    el.fontDecreaseBtn.addEventListener("click", () => {
      applyFontScale(Math.round((state.fontScale - 0.05) * 100) / 100, { persist: true });
    });
    el.fontIncreaseBtn.addEventListener("click", () => {
      applyFontScale(Math.round((state.fontScale + 0.05) * 100) / 100, { persist: true });
    });
    el.fontScaleRange.addEventListener("input", () => {
      applyFontScale(Number(el.fontScaleRange.value) / 100, { persist: true });
    });
    el.fontPresets.addEventListener("click", (event) => {
      const button = event.target.closest("[data-font-scale]");
      if (!button) return;
      applyFontScale(Number(button.dataset.fontScale), { persist: true });
    });

    // Native/window controls
    el.topmostSwitch.addEventListener("click", toggleTopmost);
    el.autostartSwitch.addEventListener("click", toggleAutostart);
    el.windowSmallBtn.addEventListener("click", smallNativeWindow);
    el.windowLargeBtn.addEventListener("click", () => {
      if (IS_DESKTOP) resizeNativeWindow(800, 840);
      else maximizeNativeWindow();
    });
    el.windowFullscreenBtn.addEventListener("click", toggleFullscreen);

    // Default due time
    if (el.saveDefaultDueTimeBtn) {
      el.saveDefaultDueTimeBtn.addEventListener("click", saveDefaultDueTime);
    }
    if (el.defaultDueTimeInput) {
      let lastDefaultTime = el.defaultDueTimeInput.value || state.defaultDueTime || "07:50";
      el.defaultDueTimeInput.addEventListener("input", () => {
        hideError(el.defaultDueTimeError);
        if (!el.defaultDueTimeInput.value || isValidTimeValue(el.defaultDueTimeInput.value)) {
          lastDefaultTime = el.defaultDueTimeInput.value;
        }
      });
      const normalizeDefaultTime = () => {
        const badInput = Boolean(el.defaultDueTimeInput.validity && el.defaultDueTimeInput.validity.badInput);
        if (badInput || (el.defaultDueTimeInput.value && !isValidTimeValue(el.defaultDueTimeInput.value))) {
          el.defaultDueTimeInput.value = lastDefaultTime || state.defaultDueTime || "07:50";
          showError(el.defaultDueTimeError, "请输入 24 小时制时间 HH:MM（00:00–23:59）；已恢复上一次有效时间。");
        } else if (!el.defaultDueTimeInput.value) {
          el.defaultDueTimeInput.value = state.defaultDueTime || "07:50";
        } else {
          lastDefaultTime = el.defaultDueTimeInput.value;
          hideError(el.defaultDueTimeError);
        }
      };
      el.defaultDueTimeInput.addEventListener("change", normalizeDefaultTime);
      el.defaultDueTimeInput.addEventListener("blur", normalizeDefaultTime);
    }
    if (el.exportImageBtn) {
      el.exportImageBtn.addEventListener("click", () => exportBoardImage("all", el.exportImageBtn));
    }
    if (el.exportDirInput) {
      el.exportDirInput.addEventListener("input", () => {
        state.exportDirDirty = true;
        hideError(el.exportDirError);
      });
      el.exportDirInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          saveExportDir(el.exportDirInput.value);
        }
      });
    }
    if (el.exportSaveDirBtn) {
      el.exportSaveDirBtn.addEventListener("click", () => saveExportDir(el.exportDirInput ? el.exportDirInput.value : ""));
    }
    if (el.exportResetDirBtn) el.exportResetDirBtn.addEventListener("click", resetExportDir);
    if (el.exportChooseFolderBtn) el.exportChooseFolderBtn.addEventListener("click", chooseExportFolder);
    if (el.exportOpenDirBtn) el.exportOpenDirBtn.addEventListener("click", openExportDir);

    // Class info
    el.saveClassInfoBtn.addEventListener("click", saveClassInfo);

    // Presets
    el.presetScopeSelect.addEventListener("change", () => {
      if (el.presetScopeSelect.value === "subject" && el.presetSubjectSelect && !el.presetSubjectSelect.options.length) {
        fillPresetSubjectOptions();
      }
      setPresetFormVisibility();
    });
    el.presetSubjectSelect.addEventListener("change", () => {
      if (subjectHasLevels(el.presetSubjectSelect.value) && !["A", "B", "AB"].includes(el.presetLevelSelect.value)) {
        el.presetLevelSelect.value = "AB";
      }
      setPresetFormVisibility();
    });
    el.presetSaveBtn.addEventListener("click", savePreset);
    el.presetCancelEditBtn.addEventListener("click", resetPresetForm);
    el.presetList.addEventListener("click", (event) => {
      const editButton = event.target.closest("[data-preset-edit]");
      const deleteButton = event.target.closest("[data-preset-delete]");
      if (editButton) {
        const preset = state.presets.find((item) => item.id === Number(editButton.dataset.presetEdit));
        if (preset) editPreset(preset);
      } else if (deleteButton) {
        const preset = state.presets.find((item) => item.id === Number(deleteButton.dataset.presetDelete));
        if (preset) deletePreset(preset);
      }
    });

    // Network
    el.lanIpSelect.addEventListener("change", changeLanIp);
    el.refreshNetworkBtn.addEventListener("click", refreshNetworkAddress);
    el.firewallBtn.addEventListener("click", launchFirewallSetup);
    el.openDataFolderBtn.addEventListener("click", openDataFolder);
    el.quitBtn.addEventListener("click", quitApplication);
    el.settingsQrBtn.addEventListener("click", openQrDialog);

    // Parent page sync
    if (el.parentSyncEnabledSwitch) {
      el.parentSyncEnabledSwitch.addEventListener("click", toggleParentSync);
    }
    if (el.parentSyncHourlySwitch) {
      el.parentSyncHourlySwitch.addEventListener("click", toggleParentSyncHourly);
    }
    if (el.parentSyncUrlInput) {
      el.parentSyncUrlInput.addEventListener("input", () => {
        hideError(el.parentSyncError);
        const info = parentSyncLinkInfo();
        if (!info.error && el.parentOpenPageBtn) el.parentOpenPageBtn.href = info.url;
      });
      el.parentSyncUrlInput.addEventListener("blur", () => {
        const raw = el.parentSyncUrlInput.value.trim();
        if (!raw) {
          hideError(el.parentSyncError);
          if (el.parentOpenPageBtn) el.parentOpenPageBtn.href = withRootSlash(DEFAULT_PARENT_SYNC_URL);
          return;
        }
        const result = normalizeParentSyncUrl(raw);
        if (result.error) {
          showError(el.parentSyncError, result.error);
        } else {
          hideError(el.parentSyncError);
          if (el.parentOpenPageBtn) el.parentOpenPageBtn.href = withRootSlash(result.url);
        }
      });
    }
    if (el.parentOpenPageBtn) {
      el.parentOpenPageBtn.addEventListener("click", (event) => {
        hideError(el.parentSyncError);
        const info = parentSyncLinkInfo();
        if (info.error) {
          event.preventDefault();
          showError(el.parentSyncError, info.error);
          if (el.parentSyncUrlInput) el.parentSyncUrlInput.focus();
          return;
        }
        el.parentOpenPageBtn.href = info.url;
      });
    }
    if (el.parentCopyUrlBtn) {
      el.parentCopyUrlBtn.addEventListener("click", copyParentSyncUrl);
    }
    if (el.parentSyncTokenToggleBtn && el.parentSyncTokenInput) {
      el.parentSyncTokenToggleBtn.addEventListener("click", () => {
        const nextVisible = el.parentSyncTokenInput.type === "password";
        setParentSyncTokenVisible(nextVisible);
        el.parentSyncTokenInput.focus();
      });
    }
    if (el.parentSyncTokenInput) {
      el.parentSyncTokenInput.addEventListener("input", () => hideError(el.parentSyncError));
    }
    if (el.parentSyncSaveBtn) {
      el.parentSyncSaveBtn.addEventListener("click", saveParentSync);
    }
    if (el.parentSyncRunBtn) {
      el.parentSyncRunBtn.addEventListener("click", runParentSync);
    }

    // Settings close
    el.settingsDialog.addEventListener("close", () => {
      flushFontSave();
      stopParentSyncPolling();
      clearParentSyncTokenInput();
      if (state.changelogExpanded) setChangelogExpanded(false, { scroll: false });
    });

    // 关于 → 更新日志（内联展开/收起，不再弹窗套弹窗）
    if (el.aboutChangelogBtn) {
      el.aboutChangelogBtn.addEventListener("click", toggleChangelog);
    }
    if (el.changelogBody) {
      el.changelogBody.addEventListener("click", (event) => {
        if (event.target.closest("[data-changelog-retry]")) {
          loadChangelog(true);
          return;
        }
        if (event.target.closest("#changelogOlderBtn")) {
          state.changelogExpandedOlder = !state.changelogExpandedOlder;
          renderChangelogList();
          const button = $("#changelogOlderBtn");
          if (button && typeof button.focus === "function") {
            try {
              button.focus({ preventScroll: true });
            } catch (error) {
              /* best effort */
            }
          }
        }
      });
    }

    // Confirm dialog
    el.confirmOkBtn.addEventListener("click", () => resolveConfirm(true));
    el.confirmCancelBtn.addEventListener("click", () => resolveConfirm(false));
    el.confirmDialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      resolveConfirm(false);
    });
    el.confirmDialog.addEventListener("close", () => {
      if (state.confirmResolver) resolveConfirm(false);
    });

    // Lightbox
    el.imageLightbox.addEventListener("click", (event) => {
      if (event.target.closest("[data-lightbox-close]")) {
        closeLightbox();
        return;
      }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && el.imageLightbox && !el.imageLightbox.hidden) {
        event.preventDefault();
        closeLightbox();
      }
      if (event.key === "Escape" && el.confirmDialog && el.confirmDialog.open) {
        /* handled by the dialog's cancel event */
      }
    });
    el.lightboxOpenBtn.addEventListener("click", () => {
      if (state.lightboxAttachmentId) {
        openAttachmentWithSystem(state.lightboxAttachmentId);
        closeLightbox();
      }
    });

    document.addEventListener("fullscreenchange", updateFullscreenButton);

    // Auto-refresh when the tab becomes visible again.
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) pollBoard();
    });
    window.addEventListener("focus", () => pollBoard());
    if (el.contentMain) {
      el.contentMain.addEventListener("scroll", () => scheduleDesktopRegion(), { passive: true });
    }
    window.addEventListener("resize", () => {
      window.requestAnimationFrame(fitNoteTitles);
      scheduleDesktopLayout(false);
      scheduleDesktopRegion();
    });
  }

  // ---------------------------------------------------------------------
  // Start-up
  // ---------------------------------------------------------------------
  function init() {
    cacheElements();
    if (!IS_DESKTOP) {
      const cachedSidebar = readSidebarCache();
      if (cachedSidebar !== null) state.sidebarHidden = cachedSidebar;
    }
    syncSidebarVisibility();
    if (IS_DESKTOP) {
      state.filter = { subject: "all", layer: "all" };
      installDesktopModalHooks();
      window.setInterval(() => syncDesktopRegion(false), 450);
    }
    applyFontScale(state.fontScale, { persist: false });
    tickClock();
    window.setInterval(tickClock, 500);
    wireEvents();
    window.addEventListener("pywebviewready", detectNative);
    detectNative();
    window.setTimeout(detectNative, 400);
    window.setTimeout(detectNative, 1200);
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => {
        window.requestAnimationFrame(fitNoteTitles);
        scheduleDesktopLayout({ immediate: true, force: true });
      }).catch(() => {});
    }
    if (IS_DESKTOP && el.contentMain) {
      syncDesktopScrollbarGutter();
      if (typeof ResizeObserver === "function") {
        state.desktopResizeObserver = new ResizeObserver(() => {
          if (state.desktopLayoutBusy) {
            state.desktopLayoutPending = true;
            return;
          }
          // The note height is fixed, so only genuine viewport/font/countdown/
          // card changes need another pass; content-height changes (and the
          // note's own fixed height) must not feed back into a layout loop.
          if (desktopObserveKey() === state.desktopObservedKey) return;
          scheduleDesktopLayout(false);
        });
        state.desktopResizeObserver.observe(el.contentMain);
      }
      el.contentMain.addEventListener("load", (event) => {
        if (event.target && event.target.tagName === "IMG") scheduleDesktopLayout(true);
      }, true);
    }
    scheduleDesktopRegion(true);
    renderWeather();
    loadWeather(false);
    window.setInterval(() => loadWeather(false), 15 * 60 * 1000);

    el.assignmentGrid.innerHTML = '<div class="loading-grid">正在读取作业记录…</div>';
    if (IS_DESKTOP) scheduleDesktopLayout(true);
    if (!state.pollStarted) {
      state.pollStarted = true;
      refreshBoard().catch(() => {});
      window.setInterval(pollBoard, 2500);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

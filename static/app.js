'use strict';

/* ==========================================================================
   拾页 reader - front-end
   ========================================================================== */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const THEMES = ['day', 'paper', 'sage', 'dark', 'black'];
const THEME_LABELS = { day: '日间', paper: '纸色', sage: '护眼', dark: '夜间', black: '纯黑' };
const STATUS_LABELS = { want: '想读', reading: '在读', done: '读完' };
const STATUS_VALUES = ['all', 'want', 'reading', 'done', 'none'];
const DEFAULT_SETTINGS = { theme: 'paper', autoTheme: false, font: 'serif', customFont: '', fontFamily: '', size: 19, line: 1.9, width: 720, autoSpeed: 60, mode: 'paged' };

const PALETTES = [
  ['#6a5142', '#33251e'],
  ['#7b4a37', '#3b211b'],
  ['#415c53', '#20322c'],
  ['#4d4d6d', '#26263b'],
  ['#6b5a3c', '#30281a'],
  ['#7c3f4a', '#3a1d24'],
  ['#3d5a6b', '#1e2e37'],
  ['#5b4a6b', '#2b2338'],
];

const state = {
  books: [],
  fonts: [],
  shelfQuery: '',
  shelfSort: loadShelfSort(),
  shelfCategory: loadShelfCategory(),
  shelfStatus: loadShelfStatus(),
  shelfSelectMode: false,
  selectedBooks: new Set(),
  bookMenuBook: null,
  bookMenuOpenedAt: 0,
  suppressClickUntil: 0,
  confirmResolve: null,
  bookInfoBook: null,
  bookInfoStatus: '',
  pendingGlobalSearch: null,
  categoryBook: null,
  categoryBooks: [],
  book: null,
  chapter: -1,
  renderedFor: '',
  chapterToken: 0,
  paging: { page: 0, pageCount: 1, width: 0, height: 0, ready: false },
  restoreToken: 0,
  restoring: false,
  lastPayload: null,
  chromeHidden: false,
  chromeTimer: null,
  search: { q: '', hits: [], total: 0, pos: -1 },
  searchRanges: [],
  auto: { active: false, raf: 0, last: 0, busy: false, settleUntil: 0, lastSave: 0 },
  tts: {
    active: false,
    paused: false,
    blocks: [],
    index: 0,
    rate: 1,
    voice: '',
    token: 0,
    selectionMode: false,
    autoAdvance: false,
  },
  importing: false,
  selText: '',
  tocBuiltFor: '',
  returnPoint: null,
  returnTimer: null,
  uploadXhr: null,
  uploadCanceled: false,
  pendingTextUrl: '',
};

let settings = loadSettings();
let saveTimer = null;
const PROGRESS_LOCAL_PREFIX = 'shiye.progress.';
const PROGRESS_PENDING_KEY = 'shiye.progressPending';
let progressFlushBusy = false;
let progressOfflineNotified = false;
let initialRoute = true;
let shelfLiveBusy = false;
let shelfSignature = '';
let libraryEvents = null;
let progressRaf = 0;
let toastTimer = null;
let undoTimer = null;
let restoreTimer = null;
let dragDepth = 0;
let bookPressTimer = null;
let bookPressStart = null;
let pendingRelayoutPosition = null;
let customFontFace = null;

/* ------------------------------- helpers -------------------------------- */

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function loadShelfSort() {
  try {
    const value = localStorage.getItem('shiye.sort');
    return ['recent', 'added', 'title'].includes(value) ? value : 'recent';
  } catch {
    return 'recent';
  }
}

function loadShelfCategory() {
  try {
    return localStorage.getItem('shiye.category') || 'all';
  } catch {
    return 'all';
  }
}

function loadShelfStatus() {
  try {
    const value = localStorage.getItem('shiye.statusFilter');
    return STATUS_VALUES.includes(value) ? value : 'all';
  } catch {
    return 'all';
  }
}

function isTypingTarget(target) {
  if (!target || !target.tagName) return false;
  const tag = target.tagName.toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable;
}

function extractUrl(text) {
  const raw = (text || '').trim();
  if (!raw) return '';
  const match = raw.match(/https?:\/\/[^\s"'<>]+/i);
  if (match) {
    return match[0].replace(/[)\],.;!?'"，。；：！？、）】》]+$/g, '');
  }
  const bare = raw.replace(/\s+/g, '');
  if (/^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:[/?#][^\s]*)?$/i.test(bare)) {
    return 'https://' + bare;
  }
  return '';
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function loadSettings() {
  try {
    const raw = JSON.parse(localStorage.getItem('shiye.settings') || '{}');
    const merged = { ...DEFAULT_SETTINGS, ...raw };
    if (!THEMES.includes(merged.theme)) merged.theme = DEFAULT_SETTINGS.theme;
    merged.autoTheme = Boolean(merged.autoTheme);
    if (!['paged', 'scroll'].includes(merged.mode)) merged.mode = DEFAULT_SETTINGS.mode;
    if (!['serif', 'sans', 'kai', 'custom'].includes(merged.font)) merged.font = 'serif';
    merged.customFont = String(merged.customFont || '');
    merged.fontFamily = String(merged.fontFamily || '');
    if (merged.font === 'custom' && (!merged.customFont || !merged.fontFamily)) {
      merged.font = 'serif';
      merged.customFont = '';
      merged.fontFamily = '';
    }
    return merged;
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

function persistSettings() {
  try {
    localStorage.setItem('shiye.settings', JSON.stringify(settings));
  } catch {
    /* ignore */
  }
}

function showToast(message, duration = 2600) {
  const toast = $('#toast');
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toast.hidden = true;
  }, duration);
}

function hideUndo() {
  clearTimeout(undoTimer);
  const bar = $('#undoBar');
  if (bar) bar.hidden = true;
}

function showUndo(message, action) {
  const bar = $('#undoBar');
  if (!bar) return;
  $('#undoText').textContent = message;
  const button = $('#undoBtn');
  button.onclick = async () => {
    hideUndo();
    try {
      await action();
    } catch (error) {
      showToast(error.message);
    }
  };
  bar.hidden = false;
  clearTimeout(undoTimer);
  undoTimer = setTimeout(hideUndo, 10000);
}

async function api(path, options = {}) {
  const opts = { ...options };
  if (opts.body && !opts.headers) opts.headers = { 'Content-Type': 'application/json' };
  const res = await fetch(path, opts);
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    throw new Error((data && data.error) || `请求失败（${res.status}）`);
  }
  return data;
}

function hashString(value) {
  let hash = 0;
  for (let i = 0; i < value.length; i += 1) {
    hash = (hash * 31 + value.charCodeAt(i)) | 0;
  }
  return Math.abs(hash);
}

function firstGrapheme(title) {
  const trimmed = (title || '').trim();
  return trimmed ? Array.from(trimmed)[0] : '书';
}

function sourceLabel(source) {
  if (!source) return '本地';
  if (source.label) return source.label;
  if (source.type === 'web') return '网页';
  if (source.type === 'epub') return 'EPUB';
  return '本地';
}

function formatRelative(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const diff = Date.now() - date.getTime();
  if (diff < 60 * 1000) return '刚刚';
  if (diff < 60 * 60 * 1000) return `${Math.floor(diff / 60000)} 分钟前`;
  if (diff < 24 * 60 * 60 * 1000) return `${Math.floor(diff / 3600000)} 小时前`;
  if (diff < 7 * 24 * 60 * 60 * 1000) return `${Math.floor(diff / 86400000)} 天前`;
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日`;
}

function progressPercent(book) {
  const count = Math.max(1, book.chapterCount || 1);
  const progress = book.progress || {};
  return clamp(Math.round((((progress.chapter || 0) + (progress.ratio || 0)) / count) * 100), 0, 100);
}

function articleChildren() {
  return Array.from($('#chapter').children);
}

function visibleBlockIndex() {
  const children = articleChildren();
  if (!children.length) return 0;
  if (isPaged() && state.paging.ready) {
    const page = state.paging.page;
    for (let index = 0; index < children.length; index += 1) {
      const rects = children[index].getClientRects();
      for (const rect of rects) {
        if (rect.width <= 0 && rect.height <= 0) continue;
        if (pageForClientRect(rect) === page) return index;
      }
    }
    return 0;
  }
  const areaRect = $('#scrollArea').getBoundingClientRect();
  const threshold = areaRect.top + 70;
  for (let index = 0; index < children.length; index += 1) {
    if (children[index].getBoundingClientRect().bottom > threshold) return index;
  }
  return children.length - 1;
}

function blockAnchor(index) {
  const element = articleChildren()[index];
  if (!element) return '';
  return (element.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 24);
}

/* ---------------------------- reading mode ------------------------------ */

function isPaged() {
  return settings.mode === 'paged';
}

function applyReaderMode() {
  const reader = $('#readerView');
  if (!reader) return;
  reader.classList.toggle('paged', isPaged());
  $$('#modeSeg button').forEach((button) => {
    button.classList.toggle('active', button.dataset.mode === settings.mode);
  });
  if (!isPaged()) {
    const chapter = $('#chapter');
    if (chapter) {
      chapter.style.transform = '';
      chapter.style.width = '';
      chapter.style.height = '';
      chapter.style.columnWidth = '';
    }
    state.paging.ready = false;
  }
  updateProgressBar();
}

function captureReadingPosition() {
  if (!state.book || $('#readerView').hidden) return null;
  const block = visibleBlockIndex();
  return {
    chapter: Math.max(0, state.chapter),
    ratio: currentRatio(),
    block,
    anchor: blockAnchor(block),
  };
}

function measurePagedLayout() {
  const area = $('#scrollArea');
  const chapter = $('#chapter');
  if (!area || !chapter) return null;
  area.scrollLeft = 0;
  area.scrollTop = 0;
  const style = getComputedStyle(area);
  const padX = (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0);
  const padY = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0);
  const availableWidth = Math.max(220, area.clientWidth - padX);
  const availableHeight = Math.max(220, area.clientHeight - padY);
  const width = Math.max(220, Math.min(Number(settings.width) || 720, availableWidth));
  const height = availableHeight;
  const reader = $('#readerView');
  if (reader) {
    reader.style.setProperty('--page-w', `${width}px`);
    reader.style.setProperty('--page-h', `${height}px`);
  }
  chapter.style.width = `${width}px`;
  chapter.style.height = `${height}px`;
  chapter.style.columnWidth = `${width}px`;
  chapter.style.transform = 'translateX(0px)';
  state.paging.page = 0;
  void chapter.offsetWidth;
  const pageCount = Math.max(1, Math.ceil((chapter.scrollWidth - 1) / width));
  state.paging.width = width;
  state.paging.height = height;
  state.paging.pageCount = pageCount;
  return { width, height, pageCount };
}

function applyPageTransform() {
  const chapter = $('#chapter');
  if (!chapter) return;
  const area = $('#scrollArea');
  if (area) area.scrollLeft = 0;
  const offset = -state.paging.page * state.paging.width;
  chapter.style.transform = `translateX(${offset}px)`;
}

function chapterTranslateX() {
  const chapter = $('#chapter');
  if (!chapter) return 0;
  const transform = getComputedStyle(chapter).transform;
  if (!transform || transform === 'none') return 0;
  const match = transform.match(/matrix\(([^)]+)\)/);
  if (!match) return 0;
  const parts = match[1].split(',').map((part) => parseFloat(part));
  return parts.length >= 6 ? parts[4] : 0;
}

function pageForClientRect(rect) {
  const viewport = $('#pageViewport');
  if (!viewport || !rect) return 0;
  const viewRect = viewport.getBoundingClientRect();
  const width = Math.max(1, state.paging.width);
  const offset = rect.left - viewRect.left - chapterTranslateX();
  return clamp(Math.floor(offset / width), 0, Math.max(0, state.paging.pageCount - 1));
}

function pageForBlock(block, anchor = '') {
  if (!isPaged() || !state.paging.ready) return 0;
  const children = articleChildren();
  let element = children[Number(block)];
  if (element && anchor) {
    const text = (element.textContent || '').replace(/\s+/g, ' ').trim();
    if (!text.includes(anchor)) {
      element = children.find((child) =>
        (child.textContent || '').replace(/\s+/g, ' ').trim().includes(anchor)
      );
    }
  }
  if (!element) return 0;
  const rects = element.getClientRects();
  for (const rect of rects) {
    if (rect.width <= 0 && rect.height <= 0) continue;
    return pageForClientRect(rect);
  }
  return 0;
}

function goToPage(index, options = {}) {
  if (!isPaged()) return;
  state.restoreToken += 1;
  state.restoring = false;
  clearTimeout(restoreTimer);
  const count = Math.max(1, state.paging.pageCount);
  state.paging.page = clamp(Number(index) || 0, 0, count - 1);
  applyPageTransform();
  updateProgressBar();
  updateBottomBar();
  state.lastPayload = progressPayload();
  window.ShiyeFeatures?.updateFocus?.();
  if (options.save !== false) saveProgressDebounced();
  if (options.hideChrome !== false) hideReaderChrome();
}

function layoutPaged(preserve = false) {
  if (!isPaged() || $('#readerView').hidden || !$('#chapter')) return;
  const position = preserve ? captureReadingPosition() : null;
  const metrics = measurePagedLayout();
  if (!metrics) return;
  state.paging.ready = true;
  if (position) {
    const page = pageForBlock(position.block, position.anchor);
    state.paging.page = clamp(page, 0, metrics.pageCount - 1);
  } else {
    state.paging.page = 0;
  }
  applyPageTransform();
  updateProgressBar();
  updateBottomBar();
  state.lastPayload = progressPayload();
  window.ShiyeFeatures?.updateFocus?.();
}

function restorePagedPosition(position, remeasure = true) {
  if (!isPaged()) return;
  if (remeasure) layoutPaged(false);
  if (!state.paging.ready) return;
  const count = Math.max(1, state.paging.pageCount);
  let page = 0;
  if (position && Number.isInteger(Number(position.block)) && Number(position.block) >= 0) {
    page = pageForBlock(Number(position.block), position.anchor || '');
  } else if (position) {
    page = Math.round(clamp(Number(position.ratio) || 0, 0, 1) * (count - 1));
  }
  state.paging.page = clamp(page, 0, count - 1);
  applyPageTransform();
  updateProgressBar();
  updateBottomBar();
  state.lastPayload = progressPayload();
  window.ShiyeFeatures?.updateFocus?.();
}

let relayoutTimer = 0;
function scheduleReaderRelayout(position = null) {
  if ($('#readerView').hidden) return;
  if (!position && isPaged() && state.lastPayload
      && state.lastPayload.chapter === state.chapter) {
    position = state.lastPayload;
  }
  if (state.restoring) {
    clearTimeout(relayoutTimer);
    relayoutTimer = setTimeout(() => scheduleReaderRelayout(null), 200);
    return;
  }
  clearTimeout(relayoutTimer);
  relayoutTimer = setTimeout(() => {
    if ($('#readerView').hidden) return;
    const target = position || captureReadingPosition();
    applyReaderMode();
    if (isPaged()) {
      layoutPaged(false);
      restorePagedPosition(target, false);
    } else {
      restoreProgress(target || { ratio: 0 });
      updateProgressBar();
    }
  }, 120);
}

function jumpScrollArea(top) {
  const area = $('#scrollArea');
  state.restoring = false;
  state.restoreToken += 1;
  clearTimeout(restoreTimer);
  const previous = area.style.scrollBehavior;
  area.style.scrollBehavior = 'auto';
  area.scrollTop = top;
  area.style.scrollBehavior = previous;
  updateProgressBar();
  state.lastPayload = progressPayload();
  saveProgressDebounced();
}

function nextPage() {
  if (!state.book) return;
  if (isPaged()) {
    if (state.paging.page < state.paging.pageCount - 1) {
      goToPage(state.paging.page + 1);
    } else if (state.chapter < state.book.chapters.length - 1) {
      goChapter(state.chapter + 1);
    } else {
      showToast('已经读到最后一页');
    }
    return;
  }
  const area = $('#scrollArea');
  const max = area.scrollHeight - area.clientHeight;
  if (max > 0 && area.scrollTop < max - 4) {
    jumpScrollArea(Math.min(max, area.scrollTop + area.clientHeight * 0.86));
  } else if (state.chapter < state.book.chapters.length - 1) {
    goChapter(state.chapter + 1);
  } else {
    showToast('已经读到最后一页');
  }
}

function prevPage() {
  if (!state.book) return;
  if (isPaged()) {
    if (state.paging.page > 0) {
      goToPage(state.paging.page - 1);
    } else if (state.chapter > 0) {
      const target = state.chapter - 1;
      goChapter(target).then(() => {
        setTimeout(() => {
          if (isPaged() && state.chapter === target) {
            goToPage(Math.max(0, state.paging.pageCount - 1), { save: true, hideChrome: false });
          }
        }, 420);
      }).catch(() => {});
    }
    return;
  }
  const area = $('#scrollArea');
  if (area.scrollTop > 4) {
    jumpScrollArea(Math.max(0, area.scrollTop - area.clientHeight * 0.86));
  } else if (state.chapter > 0) {
    goChapter(state.chapter - 1);
  }
}

function scrollToBlock(block, anchor = '', options = {}) {
  if (!isPaged()) {
    const element = articleChildren()[Number(block)];
    if (element) element.scrollIntoView({ behavior: 'smooth', block: 'start' });
    return;
  }
  const apply = () => {
    if (!isPaged() || !state.paging.ready) return false;
    const page = pageForBlock(Number(block), anchor);
    goToPage(page, { save: options.save !== false, hideChrome: false });
    return true;
  };
  if (apply()) return;
  let tries = 0;
  const timer = setInterval(() => {
    tries += 1;
    if (apply() || tries >= 24) clearInterval(timer);
  }, 50);
}

function revealElement(element) {
  if (!element) return;
  if (!isPaged()) {
    state.restoring = false;
    state.restoreToken += 1;
    clearTimeout(restoreTimer);
    element.scrollIntoView({ behavior: 'smooth', block: 'start' });
    return;
  }
  const children = articleChildren();
  let target = element;
  while (target && target.parentElement !== $('#chapter')) target = target.parentElement;
  const index = children.indexOf(target);
  if (index >= 0) scrollToBlock(index, '', { save: false });
}

function updateBottomBar() {
  const label = $('#barPageLabel');
  const slider = $('#barProgress');
  if (!label || !slider) return;
  if (isPaged()) {
    const count = Math.max(1, state.paging.pageCount);
    label.textContent = `第 ${state.paging.page + 1} / ${count} 页`;
    slider.max = String(Math.max(1, count - 1));
    slider.value = String(clamp(state.paging.page, 0, count - 1));
  } else {
    const ratio = currentRatio();
    label.textContent = `本章 ${Math.round(ratio * 100)}%`;
    slider.max = '1000';
    slider.value = String(Math.round(ratio * 1000));
  }
  const prev = $('#barPrevChapter');
  const next = $('#barNextChapter');
  if (prev) prev.disabled = state.chapter <= 0;
  if (next) next.disabled = !state.book || state.chapter >= state.book.chapters.length - 1;
}

function showReaderChrome(autoHide = true) {
  const reader = $('#readerView');
  if (!reader) return;
  reader.classList.remove('chrome-hidden');
  state.chromeHidden = false;
  clearTimeout(state.chromeTimer);
  if (autoHide) {
    state.chromeTimer = setTimeout(() => hideReaderChrome(), 3600);
  }
}

function hideReaderChrome() {
  const reader = $('#readerView');
  if (!reader) return;
  clearTimeout(state.chromeTimer);
  state.chromeHidden = true;
  reader.classList.add('chrome-hidden');
}

function toggleReaderChrome() {
  if (state.chromeHidden) showReaderChrome(true);
  else hideReaderChrome();
}

function handleReaderTap(x, y) {
  if ($('#readerView').hidden) return;
  if (!$('#scrim').hidden || !$('#lightbox').hidden) return;
  if (!$('#selToolbar').hidden) return;
  const area = $('#scrollArea');
  const rect = area.getBoundingClientRect();
  if (x < rect.left + 10 || x > rect.right - 10) return;
  const relative = (x - rect.left) / Math.max(1, rect.width);
  if (relative < 0.3) {
    prevPage();
    hideReaderChrome();
  } else if (relative > 0.7) {
    nextPage();
    hideReaderChrome();
  } else {
    toggleReaderChrome();
  }
}

function setReaderMode(mode) {
  if (!['paged', 'scroll'].includes(mode) || mode === settings.mode) return;
  const position = captureReadingPosition();
  settings.mode = mode;
  pendingRelayoutPosition = position;
  persistSettings();
  applySettings();
  if (mode === 'scroll') {
    showToast('已切换到上下滚动', 1500);
  } else {
    showToast('已切换到左右翻页', 1500);
  }
}

/* ------------------------------- settings ------------------------------- */

function effectiveTheme() {
  if (!settings.autoTheme) return settings.theme;
  const hour = new Date().getHours();
  return hour >= 19 || hour < 7 ? 'dark' : 'paper';
}

function applyAutoTheme() {
  if (!settings.autoTheme) return;
  document.documentElement.dataset.theme = effectiveTheme();
}

function applySettings() {
  const position = pendingRelayoutPosition
    || ($('#readerView') && !$('#readerView').hidden ? captureReadingPosition() : null);
  pendingRelayoutPosition = null;
  const theme = effectiveTheme();
  document.documentElement.dataset.theme = theme;
  const root = document.documentElement.style;
  root.setProperty('--reader-size', `${settings.size}px`);
  root.setProperty('--reader-line', String(settings.line));
  root.setProperty('--reader-width', `${settings.width}px`);
  const customFamily = settings.font === 'custom' && settings.fontFamily;
  root.setProperty(
    '--reader-font',
    customFamily ? `"${settings.fontFamily}", var(--font-serif)` : `var(--font-${settings.font})`
  );

  $$('#themeGrid button').forEach((button) => {
    button.classList.toggle('active', button.dataset.theme === theme);
  });
  const autoToggle = $('#autoThemeToggle');
  if (autoToggle) autoToggle.checked = settings.autoTheme;
  $$('#fontSeg button').forEach((button) => {
    button.classList.toggle('active', button.dataset.font === settings.font);
  });
  const customRow = $('#customFontRow');
  if (customRow) customRow.classList.toggle('active', settings.font === 'custom');
  const customSelect = $('#customFontSelect');
  if (customSelect) customSelect.value = settings.font === 'custom' ? settings.customFont : '';
  const deleteBtn = $('#fontDeleteBtn');
  if (deleteBtn) deleteBtn.hidden = !settings.customFont;
  $$('#modeSeg button').forEach((button) => {
    button.classList.toggle('active', button.dataset.mode === settings.mode);
  });
  const sizeRange = $('#sizeRange');
  const lineRange = $('#lineRange');
  const widthRange = $('#widthRange');
  if (sizeRange) sizeRange.value = settings.size;
  if (lineRange) lineRange.value = settings.line;
  if (widthRange) widthRange.value = settings.width;
  if ($('#sizeVal')) $('#sizeVal').value = settings.size;
  if ($('#lineVal')) $('#lineVal').value = settings.line.toFixed(2);
  if ($('#widthVal')) $('#widthVal').value = settings.width;
  const autoSpeedRange = $('#autoSpeedRange');
  if (autoSpeedRange) autoSpeedRange.value = settings.autoSpeed;
  if ($('#autoSpeedVal')) $('#autoSpeedVal').value = settings.autoSpeed;
  applyReaderMode();
  scheduleReaderRelayout(position);
}

function cycleTheme() {
  const index = THEMES.indexOf(effectiveTheme());
  settings.theme = THEMES[(index + 1) % THEMES.length];
  settings.autoTheme = false;
  applySettings();
  persistSettings();
  showToast(`主题：${THEME_LABELS[settings.theme]}`, 1400);
}

/* ----------------------------- custom fonts ----------------------------- */

function removeCustomFontFace() {
  if (!customFontFace) return;
  try {
    document.fonts.delete(customFontFace);
  } catch {
    /* ignore */
  }
  customFontFace = null;
}

function selectStandardFont(font) {
  const next = ['serif', 'sans', 'kai'].includes(font) ? font : 'serif';
  removeCustomFontFace();
  settings.font = next;
  settings.customFont = '';
  settings.fontFamily = '';
  applySettings();
  persistSettings();
}

async function loadCustomFont(entry, options = {}) {
  if (!entry || !entry.url) return false;
  if (!('FontFace' in window) || !document.fonts) {
    showToast('当前浏览器不支持自定义字体');
    return false;
  }
  const family = `ShiyeCustom_${entry.id}`;
  try {
    const face = new FontFace(family, `url("${entry.url}")`);
    await face.load();
    removeCustomFontFace();
    document.fonts.add(face);
    customFontFace = face;
    settings.font = 'custom';
    settings.customFont = entry.id;
    settings.fontFamily = family;
    applySettings();
    if (options.persist !== false) persistSettings();
    return true;
  } catch {
    showToast('字体加载失败，文件可能已损坏');
    return false;
  }
}

function renderFontOptions() {
  const select = $('#customFontSelect');
  if (!select) return;
  clearNode(select);
  const placeholder = el('option', '', '自定义字体');
  placeholder.value = '';
  select.append(placeholder);
  state.fonts.forEach((font) => {
    const option = el('option', '', font.name || '自定义字体');
    option.value = font.id;
    select.append(option);
  });
  const known = state.fonts.some((font) => font.id === settings.customFont);
  select.value = known ? settings.customFont : '';
  const deleteBtn = $('#fontDeleteBtn');
  if (deleteBtn) deleteBtn.hidden = !known;
  const hint = $('#fontHint');
  if (hint) {
    hint.textContent = state.fonts.length
      ? '支持 TTF / OTF / WOFF / WOFF2，字体只保存在本机 data/fonts。'
      : '还没有自定义字体。支持 TTF / OTF / WOFF / WOFF2，文件只保存在本机。';
  }
}

async function refreshFonts() {
  try {
    const data = await api('/api/fonts');
    state.fonts = data.fonts || [];
    renderFontOptions();
  } catch {
    state.fonts = [];
    renderFontOptions();
    return;
  }
  if (settings.font !== 'custom') return;
  const entry = state.fonts.find((font) => font.id === settings.customFont);
  if (entry) {
    await loadCustomFont(entry, { persist: false });
  } else {
    selectStandardFont('serif');
  }
}

async function uploadCustomFont(file) {
  if (!file) return;
  const suffix = (file.name.split('.').pop() || '').toLowerCase();
  if (!['ttf', 'otf', 'woff', 'woff2'].includes(suffix)) {
    showToast('只支持 TTF / OTF / WOFF / WOFF2 字体');
    return;
  }
  if (file.size > 20 * 1024 * 1024) {
    showToast('字体文件太大，最多 20 MB');
    return;
  }
  const button = $('#fontUploadBtn');
  const label = button ? button.textContent : '';
  if (button) {
    button.disabled = true;
    button.textContent = '上传中…';
  }
  try {
    const data = await api(`/api/fonts?name=${encodeURIComponent(file.name)}`, {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    });
    await refreshFonts();
    const entry = state.fonts.find((font) => font.id === (data.font && data.font.id));
    if (entry) await loadCustomFont(entry);
    showToast(`字体已添加：${entry ? entry.name : file.name}`, 1800);
  } catch (error) {
    showToast(error.message);
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = label;
    }
  }
}

/* -------------------------------- shelf --------------------------------- */

function visibleBooks() {
  const query = state.shelfQuery.trim().toLowerCase();
  let books = state.books.slice();
  if (query) {
    books = books.filter((book) => {
      const haystack = [book.title, book.author, book.source && book.source.label, book.category]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return haystack.includes(query);
    });
  }
  if (state.shelfStatus && state.shelfStatus !== 'all') {
    books = books.filter((book) => {
      const status = book.status || '';
      return state.shelfStatus === 'none' ? !status : status === state.shelfStatus;
    });
  }
  if (state.shelfCategory && state.shelfCategory !== 'all') {
    if (state.shelfCategory === '__uncat__') {
      books = books.filter((book) => !book.category);
    } else {
      books = books.filter((book) => book.category === state.shelfCategory);
    }
  }
  if (state.shelfSort === 'added') {
    books.sort((a, b) => (b.addedAt || '').localeCompare(a.addedAt || ''));
  } else if (state.shelfSort === 'title') {
    books.sort((a, b) => (a.title || '').localeCompare(b.title || '', 'zh-Hans-CN'));
  }
  return books;
}

function renderShelf() {
  const grid = $('#bookGrid');
  clearNode(grid);

  const total = state.books.length;
  if (total === 0) {
    state.shelfQuery = '';
    state.shelfCategory = 'all';
  }
  const categoryCounts = new Map();
  let uncategorized = 0;
  state.books.forEach((book) => {
    const category = (book.category || '').trim();
    if (category) {
      categoryCounts.set(category, (categoryCounts.get(category) || 0) + 1);
    } else {
      uncategorized += 1;
    }
  });
  const categoryNames = Array.from(categoryCounts.keys()).sort((a, b) =>
    a.localeCompare(b, 'zh-Hans-CN')
  );
  if (
    state.shelfCategory !== 'all' &&
    state.shelfCategory !== '__uncat__' &&
    !categoryCounts.has(state.shelfCategory)
  ) {
    state.shelfCategory = 'all';
  }
  const books = visibleBooks();
  const categorySelect = $('#shelfCategory');
  if (categorySelect) {
    clearNode(categorySelect);
    const allOption = el('option', '', '全部分类');
    allOption.value = 'all';
    categorySelect.append(allOption);
    categoryNames.forEach((name) => {
      const option = el('option', '', `${name} (${categoryCounts.get(name)})`);
      option.value = name;
      categorySelect.append(option);
    });
    const uncatOption = el('option', '', `未分类 (${uncategorized})`);
    uncatOption.value = '__uncat__';
    categorySelect.append(uncatOption);
    categorySelect.value = state.shelfCategory;
  }
  $('#bookCount').textContent = total
    ? books.length !== total
      ? `${books.length}/${total} 本`
      : `${total} 本`
    : '';
  $('#emptyShelf').hidden = total > 0;
  $('#shelfFilterRow').hidden = total === 0;
  $('#noResults').hidden = !(total > 0 && books.length === 0);
  $('#shelfSort').value = state.shelfSort;
  const statusSelect = $('#shelfStatus');
  if (statusSelect) statusSelect.value = state.shelfStatus;
  const globalSearchBtn = $('#globalSearchBtn');
  if (globalSearchBtn) globalSearchBtn.hidden = total === 0;
  const searchInput = $('#shelfSearch');
  if (searchInput.value !== state.shelfQuery) searchInput.value = state.shelfQuery;

  const continueBtn = $('#continueBtn');
  if (total) {
    const latest = state.books.find((book) => book.lastReadAt) || state.books[0];
    continueBtn.hidden = false;
    continueBtn.textContent = latest.lastReadAt
      ? `继续阅读《${latest.title}》`
      : `开始阅读《${latest.title}》`;
  } else {
    continueBtn.hidden = true;
  }

  books.forEach((book) => {
    grid.append(buildBookCard(book));
  });

  grid.classList.toggle('select-mode', state.shelfSelectMode);
  const manageBtn = $('#manageBtn');
  if (manageBtn) {
    manageBtn.hidden = total === 0;
    manageBtn.textContent = state.shelfSelectMode ? '完成' : '管理';
    manageBtn.classList.toggle('active', state.shelfSelectMode);
  }
  const shelfView = $('#shelfView');
  if (shelfView) shelfView.classList.toggle('managing', state.shelfSelectMode);
  updateManageBar();
}

function buildBookCard(book) {
  const card = el('div', 'book-card');
  const open = el('button', 'book-open');
  open.type = 'button';

  const palette = PALETTES[hashString(book.title || book.id) % PALETTES.length];
  const cover = el('div', 'book-cover');
  cover.style.setProperty('--c1', palette[0]);
  cover.style.setProperty('--c2', palette[1]);

  const initial = el('span', 'cover-initial', firstGrapheme(book.title));
  const coverTitle = el('span', 'cover-title', book.title || '未命名');
  const badge = el('span', 'source-badge', sourceLabel(book.source));
  cover.append(initial, coverTitle, badge);
  if (book.status && STATUS_LABELS[book.status]) {
    cover.append(el('span', 'book-status-badge', STATUS_LABELS[book.status]));
  }

  if (book.cover) {
    const img = document.createElement('img');
    img.src = book.cover;
    img.alt = '';
    img.loading = 'lazy';
    img.addEventListener('error', () => {
      img.remove();
      cover.classList.remove('has-cover');
    });
    cover.classList.add('has-cover');
    cover.append(img);
  }

  const meta = el('div', 'book-meta');
  meta.append(el('h3', '', book.title || '未命名'));

  const subBits = [sourceLabel(book.source)];
  subBits.push(`${book.chapterCount || 1} 章`);
  if (book.chars) {
    subBits.push(`约 ${Math.max(1, Math.round(book.chars / 400))} 分钟`);
  }
  const sub = el('p', 'book-sub');
  if (book.category) {
    sub.append(el('span', 'book-cat-label', book.category));
    sub.append(document.createTextNode(' · '));
  }
  sub.append(document.createTextNode(subBits.join(' · ')));
  meta.append(sub);

  const tags = Array.isArray(book.tags) ? book.tags.filter(Boolean) : [];
  if (tags.length) {
    const tagRow = el('div', 'book-tags');
    tags.slice(0, 3).forEach((tag) => tagRow.append(el('span', 'book-tag', tag)));
    if (tags.length > 3) tagRow.append(el('span', 'book-tag more', `+${tags.length - 3}`));
    meta.append(tagRow);
  }

  const track = el('div', 'mini-progress');
  const fill = el('i');
  fill.style.width = `${progressPercent(book)}%`;
  track.append(fill);
  meta.append(track);

  const row = el('div', 'book-row');
  row.append(el('span', '', `${progressPercent(book)}%${book.lastReadAt ? ' · ' + formatRelative(book.lastReadAt) : ''}`));
  meta.append(row);

  open.append(cover, meta);
  open.addEventListener('click', (event) => {
    if (state.shelfSelectMode) {
      event.preventDefault();
      toggleBookSelection(book.id);
      return;
    }
    if (performance.now() < state.suppressClickUntil) {
      event.preventDefault();
      return;
    }
    openBook(book.id);
  });

  const check = el('span', 'book-check');
  check.setAttribute('aria-hidden', 'true');
  card.dataset.bookId = book.id;
  card.classList.toggle('selected', state.selectedBooks.has(book.id));
  card.append(open, check);
  return card;
}

function bookById(bookId) {
  return state.books.find((book) => book.id === bookId) || null;
}

function selectedBookObjects() {
  return state.books.filter((book) => state.selectedBooks.has(book.id));
}

function updateManageBar() {
  const bar = $('#manageBar');
  if (!bar) return;
  bar.hidden = !state.shelfSelectMode;
  const count = state.selectedBooks.size;
  const countNode = $('#manageCount');
  if (countNode) countNode.textContent = `已选 ${count} 本`;
  const selectAll = $('#manageSelectAll');
  if (selectAll) {
    const visible = visibleBooks();
    selectAll.textContent = visible.length && visible.every((book) => state.selectedBooks.has(book.id))
      ? '取消全选'
      : '全选';
  }
  const move = $('#manageMove');
  const del = $('#manageDelete');
  if (move) move.disabled = count === 0;
  if (del) del.disabled = count === 0;
}

function enterSelectMode(initialId = '') {
  state.shelfSelectMode = true;
  state.selectedBooks = new Set(initialId ? [initialId] : []);
  closeBookMenu();
  renderShelf();
}

function exitSelectMode() {
  state.shelfSelectMode = false;
  state.selectedBooks = new Set();
  renderShelf();
}

function toggleBookSelection(bookId) {
  if (!state.shelfSelectMode) return;
  if (state.selectedBooks.has(bookId)) {
    state.selectedBooks.delete(bookId);
  } else {
    state.selectedBooks.add(bookId);
  }
  const card = $(`.book-card[data-book-id="${bookId}"]`);
  if (card) card.classList.toggle('selected', state.selectedBooks.has(bookId));
  updateManageBar();
}

function openBookMenu(book, x, y) {
  if (!book) return;
  closeBookMenu();
  state.bookMenuBook = book;
  state.bookMenuOpenedAt = performance.now();
  $('#bookMenuTitle').textContent = book.title || '未命名';
  const bits = [sourceLabel(book.source), `${book.chapterCount || 1} 章`];
  if (book.category) bits.unshift(book.category);
  $('#bookMenuMeta').textContent = bits.join(' · ');
  const menu = $('#bookMenu');
  const scrim = $('#bookMenuScrim');
  menu.hidden = false;
  menu.setAttribute('aria-hidden', 'false');
  scrim.hidden = false;
  if (window.innerWidth > 760) {
    menu.style.left = `${x}px`;
    menu.style.top = `${y}px`;
    requestAnimationFrame(() => {
      const rect = menu.getBoundingClientRect();
      const margin = 10;
      let left = x;
      let top = y;
      if (left + rect.width > window.innerWidth - margin) {
        left = window.innerWidth - rect.width - margin;
      }
      if (top + rect.height > window.innerHeight - margin) {
        top = window.innerHeight - rect.height - margin;
      }
      menu.style.left = `${Math.max(margin, left)}px`;
      menu.style.top = `${Math.max(margin, top)}px`;
      const first = menu.querySelector('button');
      if (first) first.focus({ preventScroll: true });
    });
  } else {
    menu.style.left = '';
    menu.style.top = '';
    requestAnimationFrame(() => {
      const first = menu.querySelector('button');
      if (first) first.focus({ preventScroll: true });
    });
  }
}

function closeBookMenu() {
  const menu = $('#bookMenu');
  const scrim = $('#bookMenuScrim');
  if (menu) {
    menu.hidden = true;
    menu.setAttribute('aria-hidden', 'true');
  }
  if (scrim) scrim.hidden = true;
  state.bookMenuBook = null;
}

function closeConfirm(result = false) {
  const modal = $('#confirmModal');
  if (modal) modal.hidden = true;
  const resolve = state.confirmResolve;
  state.confirmResolve = null;
  if (resolve) resolve(result);
}

function showConfirm({ title = '确认删除', message = '', okText = '删除' } = {}) {
  if (state.confirmResolve) {
    closeConfirm(false);
  }
  return new Promise((resolve) => {
    state.confirmResolve = resolve;
    $('#confirmTitle').textContent = title;
    $('#confirmMessage').textContent = message;
    $('#confirmOk').textContent = okText;
    $('#confirmModal').hidden = false;
    setTimeout(() => $('#confirmCancel').focus(), 60);
  });
}

async function confirmDeleteBooks(books) {
  const list = (books || []).filter(Boolean);
  if (!list.length) return;
  const one = list.length === 1;
  const title = one ? `删除《${list[0].title || '这本书'}》？` : `删除这 ${list.length} 本书？`;
  const message = one
    ? '书、图片、摘录和进度会一起从书架移除；10 秒内可以撤销。'
    : `已选 ${list.length} 本书，书、图片、摘录和进度会一起移除；10 秒内可以撤销。`;
  closeBookMenu();
  const ok = await showConfirm({ title, message, okText: '删除' });
  if (!ok) return;
  await deleteBooks(list);
}

async function deleteBooks(books) {
  const list = (books || []).filter(Boolean);
  if (!list.length) return;
  const trashed = [];
  let failed = 0;
  for (const book of list) {
    try {
      const result = await api(`/api/book/${book.id}`, { method: 'DELETE' });
      if (result && result.trashId) trashed.push(result);
      else failed += 1;
    } catch {
      failed += 1;
    }
  }
  if (!trashed.length) {
    showToast('删除失败，请稍后重试');
    await refreshLibrary();
    return;
  }
  const ids = new Set(trashed.map((item) => item.bookId));
  state.books = state.books.filter((book) => !ids.has(book.id));
  state.selectedBooks.forEach((id) => {
    if (ids.has(id)) state.selectedBooks.delete(id);
  });
  if (state.book && ids.has(state.book.id)) state.book = null;
  if (state.bookMenuBook && ids.has(state.bookMenuBook.id)) closeBookMenu();
  if (state.books.length === 0) {
    state.shelfSelectMode = false;
    state.selectedBooks = new Set();
  }
  renderShelf();
  window.ShiyeFeatures?.onShelf?.();
  const message = trashed.length > 1
    ? `已移除 ${trashed.length} 本书`
    : `已移除《${trashed[0].title || '这本书'}》`;
  showUndo(message, async () => {
    for (const item of trashed) {
      await api(`/api/trash/${item.trashId}/restore`, { method: 'POST' });
    }
    await refreshLibrary();
    showToast('已撤销删除');
  });
  if (failed) showToast(`${failed} 本书删除失败`);
}

async function refreshLibrary() {
  try {
    const data = await api('/api/library');
    state.books = (data.books || []).filter(Boolean);
    shelfSignature = shelfLiveSignature(state.books);
    renderShelf();
  } catch (error) {
    showToast(`书架加载失败：${error.message}`);
  }
}

/* --------------------------- book info / cover --------------------------- */

function exportBook(book) {
  if (!book) return;
  const link = document.createElement('a');
  link.href = `/api/book/${book.id}/export/epub`;
  link.download = `${(book.title || '未命名').replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'book'}.epub`;
  document.body.append(link);
  link.click();
  link.remove();
  showToast('正在导出 EPUB；在 iPhone 上可用「图书」打开离线阅读', 4000);
}

function openBookInfo(book) {
  if (!book) return;
  state.bookInfoBook = book;
  state.bookInfoStatus = book.status || '';
  renderBookInfo();
  $('#bookInfoModal').hidden = false;
  setTimeout(() => $('#bookInfoTags').focus({ preventScroll: true }), 60);
}

function renderBookInfo() {
  const book = state.bookInfoBook;
  if (!book) return;
  const palette = PALETTES[hashString(book.title || book.id) % PALETTES.length];
  const wrap = $('#bookInfoCoverWrap');
  wrap.style.setProperty('--c1', palette[0]);
  wrap.style.setProperty('--c2', palette[1]);
  const image = $('#bookInfoCover');
  const initial = $('#bookInfoInitial');
  if (book.cover) {
    image.src = book.cover;
    image.hidden = false;
    initial.hidden = true;
    wrap.classList.add('has-cover');
  } else {
    image.removeAttribute('src');
    image.hidden = true;
    initial.hidden = false;
    initial.textContent = firstGrapheme(book.title);
    wrap.classList.remove('has-cover');
  }
  $('#bookInfoTitle').textContent = book.title || '未命名';
  const bits = [sourceLabel(book.source), `${book.chapterCount || 1} 章`];
  if (book.category) bits.push(book.category);
  if (book.chars) bits.push(`约 ${Math.max(1, Math.round(book.chars / 400))} 分钟`);
  $('#bookInfoMeta').textContent = bits.join(' · ');
  $$('#bookInfoStatus button').forEach((button) => {
    button.classList.toggle('active', (button.dataset.status || '') === state.bookInfoStatus);
  });
  const tags = Array.isArray(book.tags) ? book.tags : [];
  $('#bookInfoTags').value = tags.join('、');
}

async function saveBookInfo() {
  const book = state.bookInfoBook;
  if (!book) return;
  const button = $('#bookInfoSave');
  const tags = $('#bookInfoTags')
    .value.split(/[,，、;；]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)
    .slice(0, 12);
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    const data = await api(`/api/book/${book.id}/meta`, {
      method: 'PUT',
      body: JSON.stringify({ status: state.bookInfoStatus, tags }),
    });
    const updated = { ...book, ...(data.book || {}), status: state.bookInfoStatus, tags };
    state.bookInfoBook = updated;
    const index = state.books.findIndex((item) => item.id === book.id);
    if (index >= 0) state.books[index] = { ...state.books[index], ...updated };
    if (state.book && state.book.id === book.id) {
      state.book.status = updated.status;
      state.book.tags = updated.tags;
    }
    renderShelf();
    $('#bookInfoModal').hidden = true;
    showToast('书籍信息已保存');
  } catch (error) {
    showToast(error.message || '保存失败');
  } finally {
    button.disabled = false;
    button.textContent = '保存';
  }
}

async function uploadBookCover(file) {
  const book = state.bookInfoBook;
  if (!book || !file) return;
  if (!/^image\/(png|jpeg|webp|gif)$/.test(file.type)) {
    showToast('请选择 PNG / JPG / WebP / GIF 图片');
    return;
  }
  if (file.size > 8 * 1024 * 1024) {
    showToast('封面图片不能超过 8 MB');
    return;
  }
  const button = $('#bookInfoCoverBtn');
  const original = button.textContent;
  button.disabled = true;
  button.textContent = '上传中…';
  try {
    const data = await api(`/api/book/${book.id}/cover`, {
      method: 'PUT',
      headers: { 'Content-Type': file.type },
      body: file,
    });
    book.cover = data.cover || book.cover;
    const index = state.books.findIndex((item) => item.id === book.id);
    if (index >= 0) state.books[index].cover = book.cover;
    if (state.book && state.book.id === book.id) state.book.cover = book.cover;
    renderBookInfo();
    renderShelf();
    showToast('封面已更新');
  } catch (error) {
    showToast(error.message || '封面上传失败');
  } finally {
    button.disabled = false;
    button.textContent = original;
    $('#bookInfoCoverFile').value = '';
  }
}

/* ---------------------------- global search ----------------------------- */

function openGlobalSearch() {
  $('#globalSearchModal').hidden = false;
  const input = $('#globalSearchInput');
  setTimeout(() => {
    input.focus({ preventScroll: true });
    input.select();
  }, 60);
}

async function submitGlobalSearch(event) {
  event.preventDefault();
  const input = $('#globalSearchInput');
  const query = input.value.trim();
  const summary = $('#globalSearchSummary');
  const results = $('#globalSearchResults');
  if (!query) {
    input.focus();
    return;
  }
  summary.textContent = '正在搜索所有书…';
  clearNode(results);
  const submit = $('#globalSearchForm button[type="submit"]');
  if (submit) submit.disabled = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 25000);
  try {
    const data = await api(`/api/search?q=${encodeURIComponent(query)}`, {
      signal: controller.signal,
    });
    renderGlobalSearchResults(data);
  } catch (error) {
    summary.textContent = error.name === 'AbortError' ? '搜索超时，请缩小关键词再试' : error.message;
  } finally {
    clearTimeout(timer);
    if (submit) submit.disabled = false;
  }
}

function renderGlobalSearchResults(data) {
  const summary = $('#globalSearchSummary');
  const container = $('#globalSearchResults');
  clearNode(container);
  const hits = Array.isArray(data.hits) ? data.hits : [];
  const total = data.total || 0;
  if (!hits.length) {
    summary.textContent = `没有在书里找到「${data.query || ''}」`;
    return;
  }
  summary.textContent = `共 ${total} 处匹配${total > hits.length ? `，显示前 ${hits.length} 条` : ''}`;
  let lastBook = '';
  hits.forEach((hit) => {
    if (hit.bookId !== lastBook) {
      lastBook = hit.bookId;
      container.append(el('div', 'global-search-group', hit.bookTitle || '未命名'));
    }
    const button = el('button', 'global-search-hit');
    button.type = 'button';
    button.append(el('span', 'global-search-chapter', hit.title || ''));
    const snippet = el('span', 'global-search-snippet');
    snippet.append(document.createTextNode(hit.before || ''));
    snippet.append(el('mark', '', hit.match || ''));
    snippet.append(document.createTextNode(hit.after || ''));
    button.append(snippet);
    button.addEventListener('click', () => openGlobalSearchHit(hit, data.query || ''));
    container.append(button);
  });
}

function openGlobalSearchHit(hit, query) {
  if (!hit || !hit.bookId) return;
  closeModal('globalSearchModal');
  state.pendingGlobalSearch = {
    bookId: hit.bookId,
    chapter: hit.chapter,
    index: hit.index,
    query,
  };
  const target = `#/book/${hit.bookId}/${hit.chapter || 0}`;
  if (location.hash === target) route();
  else location.hash = target;
}

function shelfLiveSignature(books) {
  return (books || []).map((book) => {
    const progress = book.progress || {};
    return [
      book.id,
      book.progressUpdatedAt,
      book.lastReadAt,
      progress.chapter,
      progress.ratio,
      progress.updatedAt,
      book.category,
      book.status,
      (book.tags || []).join(','),
      book.title,
      book.chapterCount,
      book.cover,
    ].join(':');
  }).join('|');
}

function canLiveRefreshShelf() {
  if (!state.books || !$('#shelfView') || $('#shelfView').hidden) return false;
  if (!$('#readerView').hidden || state.shelfSelectMode || state.importing) return false;
  if (document.visibilityState !== 'visible') return false;
  if (!$('#bookMenu').hidden || !$('#categoryModal').hidden) return false;
  if ($('#lanModal') && !$('#lanModal').hidden) return false;
  if (!$('#confirmModal').hidden) return false;
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName || '')) {
    return false;
  }
  return true;
}

function connectLibraryEvents() {
  if (libraryEvents || typeof EventSource === 'undefined') return;
  try {
    libraryEvents = new EventSource('/api/events');
    const onChange = () => {
      refreshShelfLive().catch(() => {});
      window.ShiyeFeatures?.refreshStats?.();
    };
    libraryEvents.addEventListener('progress', onChange);
    libraryEvents.addEventListener('library', onChange);
  } catch {
    libraryEvents = null;
  }
}

async function refreshShelfLive() {
  if (shelfLiveBusy || !canLiveRefreshShelf()) return;
  shelfLiveBusy = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 6000);
  try {
    const data = await api('/api/library', { signal: controller.signal });
    const next = (data.books || []).filter(Boolean);
    const signature = shelfLiveSignature(next);
    if (signature === shelfSignature) return;
    const y = window.scrollY;
    state.books = next;
    shelfSignature = signature;
    renderShelf();
    requestAnimationFrame(() => window.scrollTo(0, y));
  } catch {
    // Keep the current shelf; retry on the next visible tick.
  } finally {
    clearTimeout(timer);
    shelfLiveBusy = false;
  }
}

function pushRemoteProgress(useBeacon = false) {
  if (useBeacon && navigator.sendBeacon) {
    try {
      navigator.sendBeacon('/api/remote/push');
    } catch {
      /* ignore */
    }
    return;
  }
  fetch('/api/remote/push', { method: 'POST', keepalive: true }).catch(() => {});
}

function showShelf() {
  closeBookMenu();
  if (state.book && !$('#readerView').hidden) {
    saveProgressNow().finally(() => pushRemoteProgress());
  }
  state.chapterToken += 1;
  state.returnPoint = null;
  hideReturnChip();
  stopAutoScroll();
  window.ShiyeFeatures?.onShelf?.();
  stopTts();
  closeDrawers();
  hideSelectionToolbar();
  $('#lightbox').hidden = true;
  $('#shelfView').hidden = false;
  $('#readerView').hidden = true;
  document.documentElement.classList.remove('reading');
  document.body.classList.remove('reading');
  document.title = '拾页 · 阅读器';
  refreshLibrary();
}

function showReader() {
  $('#shelfView').hidden = true;
  $('#readerView').hidden = false;
  document.documentElement.classList.add('reading');
  document.body.classList.add('reading');
  showReaderChrome(true);
}

/* ------------------------------- routing -------------------------------- */

function openBook(bookId) {
  if (!bookId) return;
  if (state.shelfSelectMode) {
    state.shelfSelectMode = false;
    state.selectedBooks.clear();
  }
  if (state.book && state.book.id !== bookId) saveProgressNow();
  const target = `#/book/${bookId}`;
  if (location.hash === target) {
    route();
  } else {
    location.hash = target;
  }
}

async function route() {
  const firstLoad = initialRoute;
  initialRoute = false;
  const hash = location.hash || '';
  const match = hash.match(/^#\/book\/([0-9]{14}-[0-9a-f]{6})(?:\/(\d+))?$/);
  if (!match) {
    showShelf();
    return;
  }
  const bookId = match[1];
  const chapterParam = match[2] !== undefined ? parseInt(match[2], 10) : null;
  try {
    // A Home Screen shortcut may contain an old chapter in its hash.
    // On the first load, prefer the saved/local progress instead.
    await renderBook(bookId, firstLoad ? null : chapterParam);
    const pending = state.pendingGlobalSearch;
    if (pending && pending.bookId === bookId) {
      state.pendingGlobalSearch = null;
      await runSearch(pending.query, false);
      if (state.search.hits.length) {
        let pos = state.search.hits.findIndex(
          (hit) => hit.chapter === pending.chapter && hit.index === pending.index
        );
        if (pos < 0) pos = 0;
        await jumpToHit(pos);
        showToast('已定位到搜索结果');
      }
    }
  } catch (error) {
    state.pendingGlobalSearch = null;
    showToast(error.message || '打开失败');
    history.replaceState(null, '', location.pathname + location.search);
    showShelf();
  }
}

async function renderBook(bookId, chapterParam) {
  const isNewBook = !state.book || state.book.id !== bookId;
  if (isNewBook) {
    const meta = await api(`/api/book/${bookId}`);
    state.book = meta;
    mergeLocalProgress(meta);
    state.chapter = -1;
    state.renderedFor = '';
    state.lastPayload = null;
    state.restoring = false;
    state.restoreToken += 1;
    state.tocBuiltFor = '';
    state.search = { q: '', hits: [], total: 0, pos: -1 };
    state.searchRanges = [];
    clearSearchHighlights();
    clearNode($('#searchResults'));
    $('#searchSummary').textContent = '';
    $('#searchNav').hidden = true;
    $('#searchInput').value = '';
    $('#tocFilter').value = '';
    $('#chapter').innerHTML = '';
    $('#chapterLoading').hidden = true;
    stopTts();
    stopAutoScroll();
    buildToc();
    setReaderChrome();
    showReader();
  }

  const book = state.book;
  const chapterCount = book.chapters.length;
  if (!chapterCount) throw new Error('这本书没有章节');

  const saved = book.progress || { chapter: 0, ratio: 0 };
  const target = chapterParam === null
    ? clamp(saved.chapter || 0, 0, chapterCount - 1)
    : clamp(chapterParam, 0, chapterCount - 1);
  const restorePoint = target === (saved.chapter || 0) ? saved : null;

  if (state.renderedFor !== `${bookId}:${target}`) {
    await loadChapter(target, { progress: restorePoint, save: false });
    // Opening a book must not rewrite its saved position just because the
    // page was rendered. Only an explicit chapter jump is a new position.
    if (chapterParam !== null) saveProgressDebounced();
  } else if (state.chapter !== target) {
    state.chapter = target;
  }

  showReader();
  setReaderChrome();
  if (state.renderedFor === `${bookId}:${target}`) {
    applyReaderMode();
    if (isPaged()) scheduleReaderRelayout();
  }
  const canonical = `#/book/${bookId}`;
  if (location.hash !== canonical) {
    history.replaceState(null, '', canonical);
  }
}

/* ------------------------------ chapter --------------------------------- */

async function loadChapter(index, options = {}) {
  if (!state.book) return;
  const book = state.book;
  if (index < 0 || index >= book.chapters.length) return;
  if (state.tts.active) stopTts();

  const token = ++state.chapterToken;
  const loading = $('#chapterLoading');
  loading.hidden = false;
  $('#chapter').classList.add('is-loading');

  let data;
  try {
    data = await api(`/api/book/${book.id}/chapter/${index}`);
  } catch (error) {
    loading.hidden = true;
    $('#chapter').classList.remove('is-loading');
    if (token === state.chapterToken) throw error;
    return;
  }
  if (token !== state.chapterToken) return;

  state.chapter = index;
  state.renderedFor = `${book.id}:${index}`;
  state.paging.page = 0;
  state.paging.pageCount = 1;
  state.paging.ready = false;
  $('#chapter').innerHTML = data.html || '<p>这一章没有正文。</p>';
  $('#chapter').classList.remove('is-loading');
  loading.hidden = true;
  book.progress = {
    chapter: index,
    ratio: (options.progress && options.progress.ratio) || options.ratio || 0,
    block: options.progress ? options.progress.block : undefined,
    anchor: options.progress ? options.progress.anchor : '',
  };

  // Attach small accessibility touches to images.
  $$('#chapter img').forEach((img) => {
    if (!img.alt) img.alt = '';
    if (isPaged()) {
      img.loading = 'eager';
      img.addEventListener('load', () => scheduleReaderRelayout());
    }
  });

  applyReaderMode();
  if (isPaged()) layoutPaged(false);
  setReaderChrome();
  buildToc();

  if (state.search.q) {
    applySearchHighlight();
  }

  const area = $('#scrollArea');
  if (options.progress) {
    restoreProgress(options.progress);
  } else if (options.ratio != null) {
    restoreScroll(options.ratio);
  } else {
    area.scrollTop = 0;
    if (isPaged()) goToPage(0, { save: false, hideChrome: false });
  }
  if (state.auto.active) {
    // A freshly rendered chapter is briefly shorter than its final layout
    // (images, fonts). Do not mistake that for the end of the chapter.
    state.auto.settleUntil = performance.now() + 900;
    state.auto.last = performance.now();
  }
  updateProgressBar();
  showReaderChrome(true);
  document.dispatchEvent(
    new CustomEvent('shiye:chapter', { detail: { book: state.book, chapter: index } })
  );

  if (options.save !== false) saveProgressDebounced();
}

function restoreProgress(progress) {
  const target = progress && typeof progress === 'object' ? progress : { ratio: 0 };
  const token = ++state.restoreToken;
  state.restoring = true;
  const finish = () => {
    if (token !== state.restoreToken) return;
    state.restoring = false;
    // Do not save the restored position here: if the cache was stale this
    // would stamp the old page as new and destroy the real progress.
  };
  if (isPaged()) {
    const apply = () => {
      if (token !== state.restoreToken || !isPaged() || $('#readerView').hidden) return;
      layoutPaged(false);
      restorePagedPosition(target, false);
    };
    clearTimeout(restoreTimer);
    requestAnimationFrame(() => {
      apply();
      requestAnimationFrame(apply);
    });
    restoreTimer = setTimeout(() => {
      apply();
      finish();
    }, 420);
    return;
  }
  const area = $('#scrollArea');
  const block = Number(target.block);
  const anchor = target.anchor || '';
  const apply = () => {
    if (token !== state.restoreToken) return;
    const children = articleChildren();
    if (Number.isInteger(block) && block >= 0 && block < children.length) {
      const element = children[block];
      const text = (element.textContent || '').replace(/\s+/g, ' ').trim();
      if (!anchor || text.includes(anchor)) {
        const areaRect = area.getBoundingClientRect();
        const rect = element.getBoundingClientRect();
        area.scrollTop += rect.top - areaRect.top - 18;
        return;
      }
    }
    const max = area.scrollHeight - area.clientHeight;
    if (max > 0) area.scrollTop = clamp(Number(target.ratio) || 0, 0, 1) * max;
  };
  clearTimeout(restoreTimer);
  requestAnimationFrame(() => {
    apply();
    requestAnimationFrame(apply);
  });
  restoreTimer = setTimeout(() => {
    apply();
    finish();
  }, 420);
}

function restoreScroll(ratio) {
  restoreProgress({ ratio });
}

async function goChapter(index, options = {}) {
  if (!state.book) return;
  const count = state.book.chapters.length;
  if (index < 0 || index >= count) return;
  closeDrawers();
  if (index === state.chapter) {
    if (isPaged()) goToPage(0, { save: false });
    else $('#scrollArea').scrollTo({ top: 0, behavior: 'smooth' });
    return;
  }
  if (options.remember !== false) rememberReturnPoint();
  await saveProgressNow();
  const target = `#/book/${state.book.id}/${index}`;
  history.replaceState(null, '', target);
  try {
    await renderBook(state.book.id, index);
    if (state.returnPoint) showReturnChip();
  } catch (error) {
    showToast(error.message);
  }
}

function rememberReturnPoint() {
  if (!state.book || state.chapter < 0 || $('#readerView').hidden || state.auto.active) {
    return;
  }
  if (state.returnPoint) return;
  const block = visibleBlockIndex();
  state.returnPoint = {
    bookId: state.book.id,
    chapter: state.chapter,
    ratio: currentRatio(),
    block,
    anchor: blockAnchor(block),
    title: state.book.title || '',
  };
}

function showReturnChip() {
  const chip = $('#returnChip');
  if (!state.returnPoint || !state.book) return;
  const samePlace =
    state.returnPoint.bookId === state.book.id &&
    state.returnPoint.chapter === state.chapter;
  if (samePlace) {
    chip.hidden = true;
    return;
  }
  chip.hidden = false;
  clearTimeout(state.returnTimer);
  state.returnTimer = setTimeout(() => {
    chip.hidden = true;
  }, 20000);
}

function hideReturnChip() {
  clearTimeout(state.returnTimer);
  const chip = $('#returnChip');
  if (chip) chip.hidden = true;
}

function waitForRendered(bookId, chapter, timeout = 5000) {
  return new Promise((resolve) => {
    const started = Date.now();
    const timer = setInterval(() => {
      if (state.renderedFor === `${bookId}:${chapter}` || Date.now() - started > timeout) {
        clearInterval(timer);
        resolve();
      }
    }, 80);
  });
}

async function restoreReturnPoint() {
  const point = state.returnPoint;
  if (!point) return;
  hideReturnChip();
  state.returnPoint = null;
  if (!state.book || state.book.id !== point.bookId) {
    location.hash = `#/book/${point.bookId}/${point.chapter}`;
    await waitForRendered(point.bookId, point.chapter);
    restoreProgress(point);
  } else if (state.chapter !== point.chapter) {
    await loadChapter(point.chapter, { progress: point, save: false });
    restoreProgress(point);
  } else {
    restoreProgress(point);
  }
  saveProgressDebounced();
}

function setReaderChrome() {
  const book = state.book;
  if (!book) return;
  const count = book.chapters.length;
  const chapter = count ? book.chapters[clamp(state.chapter, 0, count - 1)] : null;
  $('#readerBookTitle').textContent = book.title || '未命名';
  $('#readerChapterTitle').textContent = chapter ? chapter.title : '';
  const current = Math.max(0, state.chapter);
  $('#chapterPos').textContent = count ? `第 ${current + 1} / ${count} 章` : '';
  $('#prevChapter').disabled = state.chapter <= 0;
  $('#nextChapter').disabled = state.chapter >= count - 1;
  document.title = `${book.title || '阅读'} · 拾页`;
  updateProgressBar();
}

function buildToc() {
  const list = $('#tocList');
  if (!state.book) return;
  const chapters = state.book.chapters;
  if (!chapters.length) {
    clearNode(list);
    list.append(el('p', 'toc-empty', '这本书还没有目录。'));
    state.tocBuiltFor = '';
    return;
  }

  if (state.tocBuiltFor !== state.book.id) {
    clearNode(list);
    chapters.forEach((chapter, index) => {
      const button = el('button', 'toc-item');
      button.type = 'button';
      button.dataset.index = String(index);
      button.append(el('span', 'toc-num', String(index + 1).padStart(2, '0')));
      button.append(document.createTextNode(chapter.title || `第 ${index + 1} 章`));
      button.addEventListener('click', () => {
        goChapter(index);
      });
      list.append(button);
    });
    state.tocBuiltFor = state.book.id;
  }

  list.querySelectorAll('.toc-sub').forEach((sub) => sub.remove());
  list.querySelectorAll('.toc-item').forEach((button) => {
    button.classList.toggle('active', Number(button.dataset.index) === state.chapter);
  });

  const active = list.querySelector('.toc-item.active');
  if (active) {
    const chapter = chapters[state.chapter] || {};
    const extraHeadings = (chapter.headings || []).filter((heading) => {
      const title = (heading.title || '').trim();
      return (
        title &&
        title !== (chapter.title || '').trim() &&
        title !== (state.book.title || '').trim()
      );
    });
    let anchor = active;
    extraHeadings.forEach((heading) => {
      const sub = el('button', `toc-sub level-${heading.level}`, heading.title);
      sub.type = 'button';
      sub.addEventListener('click', () => {
        closeDrawers();
        const target = document.getElementById(heading.id);
        if (target) revealElement(target);
      });
      anchor.after(sub);
      anchor = sub;
    });
    requestAnimationFrame(() => active.scrollIntoView({ block: 'center' }));
  }
  applyTocFilter();
}

function applyTocFilter() {
  const input = $('#tocFilter');
  if (!input || !state.book) return;
  const query = input.value.trim().toLowerCase();
  const items = $$('#tocDrawer .toc-item');
  let visible = 0;
  items.forEach((item) => {
    const show = !query || (item.textContent || '').toLowerCase().includes(query);
    item.hidden = !show;
    if (show) visible += 1;
  });
  $$('#tocDrawer .toc-sub').forEach((sub) => {
    sub.hidden = Boolean(query);
  });
  $('#tocHint').textContent = query
    ? `匹配 ${visible} / ${items.length} 章`
    : `共 ${items.length} 章`;
}

function updateProgressBar() {
  if (!state.book) return;
  const count = Math.max(1, state.book.chapters.length);
  const ratio = currentRatio();
  const overall = ((Math.max(0, state.chapter) + ratio) / count) * 100;
  $('#progressFill').style.width = `${clamp(overall, 0, 100).toFixed(2)}%`;
  updateBottomBar();
}

function currentRatio() {
  if (isPaged() && state.paging.ready) {
    const count = Math.max(1, state.paging.pageCount);
    return count <= 1 ? 0 : clamp(state.paging.page / (count - 1), 0, 1);
  }
  const area = $('#scrollArea');
  const max = area.scrollHeight - area.clientHeight;
  if (max <= 0) return 0;
  return clamp(area.scrollTop / max, 0, 1);
}

function progressPayload() {
  const block = visibleBlockIndex();
  return {
    chapter: Math.max(0, state.chapter),
    ratio: Number(currentRatio().toFixed(5)),
    block,
    anchor: blockAnchor(block),
  };
}

function progressLocalKey(bookId) {
  return `${PROGRESS_LOCAL_PREFIX}${bookId}`;
}

function normalizeProgress(payload) {
  if (!payload || typeof payload !== 'object') return null;
  const chapter = Math.max(0, Math.floor(Number(payload.chapter) || 0));
  const ratio = Math.min(1, Math.max(0, Number(payload.ratio) || 0));
  const result = { chapter, ratio };
  if (payload.block !== undefined && Number.isFinite(Number(payload.block))) {
    result.block = Math.max(0, Math.floor(Number(payload.block)));
  }
  if (payload.anchor) result.anchor = String(payload.anchor).slice(0, 140);
  return result;
}

function normalizeStamp(value) {
  let ts = Math.max(0, Number(value) || 0);
  // Older builds could store milliseconds multiplied twice (microseconds)
  // or plain seconds. Bring every stored stamp back to milliseconds.
  while (ts > 1e14) ts = Math.floor(ts / 1000);
  if (ts > 0 && ts < 1e11) ts = Math.floor(ts * 1000);
  return ts;
}

function readLocalProgress(bookId) {
  try {
    const raw = localStorage.getItem(progressLocalKey(bookId));
    if (!raw) return null;
    const data = JSON.parse(raw);
    const progress = normalizeProgress(data);
    if (!progress) return null;
    const ts = normalizeStamp(data.ts);
    if (ts !== data.ts) {
      try {
        localStorage.setItem(progressLocalKey(bookId), JSON.stringify({ ...progress, ts }));
      } catch {
        /* ignore */
      }
    }
    return { ...progress, ts };
  } catch {
    return null;
  }
}

function nextProgressStamp(bookId) {
  const local = readLocalProgress(bookId);
  return Math.max(normalizeStamp(Date.now()), (local ? local.ts : 0) + 1);
}

function writeLocalProgress(bookId, payload, ts = Date.now()) {
  const progress = normalizeProgress(payload);
  if (!progress) return;
  try {
    localStorage.setItem(
      progressLocalKey(bookId),
      JSON.stringify({ ...progress, ts: normalizeStamp(ts) })
    );
  } catch {
    /* storage may be unavailable */
  }
}

function readPendingProgress() {
  try {
    const raw = localStorage.getItem(PROGRESS_PENDING_KEY);
    if (!raw) return {};
    const data = JSON.parse(raw);
    if (!data || typeof data !== 'object' || Array.isArray(data)) return {};
    const result = {};
    Object.entries(data).forEach(([bookId, value]) => {
      const progress = normalizeProgress(value);
      if (progress) result[bookId] = { ...progress, ts: normalizeStamp(value.ts) };
    });
    return result;
  } catch {
    return {};
  }
}

function writePendingProgress(map) {
  try {
    localStorage.setItem(PROGRESS_PENDING_KEY, JSON.stringify(map || {}));
  } catch {
    /* storage may be unavailable */
  }
}

function queuePendingProgress(bookId, payload, ts = Date.now()) {
  const progress = normalizeProgress(payload);
  if (!progress) return;
  const map = readPendingProgress();
  map[bookId] = { ...progress, ts: normalizeStamp(ts) || Date.now() };
  writePendingProgress(map);
}

function clearPendingProgress(bookId) {
  const map = readPendingProgress();
  if (!(bookId in map)) return;
  delete map[bookId];
  writePendingProgress(map);
}

async function sendProgress(bookId, payload, options = {}) {
  const body = normalizeProgress(payload);
  if (!body) throw new Error('进度内容无效');
  const localTs = Math.max(0, normalizeStamp(options.localTs) || Date.now());
  body.savedAt = localTs;
  const updatedAt = Math.floor(Number(options.updatedAt) || localTs / 1000);
  if (updatedAt > 0) body.updatedAt = updatedAt;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 9000);
  try {
    const res = await fetch(`/api/book/${bookId}/progress`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(`进度保存失败（${res.status}）`);
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    const current = readLocalProgress(bookId);
    const serverSavedAt = Math.max(
      0,
      normalizeStamp(data && data.progressSavedAt),
      normalizeStamp(data && data.progress && data.progress.savedAt)
    );
    const serverTs = serverSavedAt
      || normalizeStamp(data && data.progressUpdatedAt ? Number(data.progressUpdatedAt) * 1000 : 0);
    if (data && data.applied === false) {
      // The server already has a newer (or equal) save. Adopt it if it is at
      // least as new as this tab; otherwise keep the local position and retry
      // later instead of silently rolling the reader backwards.
      if (serverTs && (!current || serverTs >= current.ts)) {
        writeLocalProgress(bookId, data.progress || body, serverTs);
        clearPendingProgress(bookId);
      } else if (current) {
        queuePendingProgress(bookId, current, current.ts);
      }
      return data;
    }
    const saved = data && data.progress ? data.progress : body;
    writeLocalProgress(bookId, saved, serverTs || localTs);
    clearPendingProgress(bookId);
    return data;
  } finally {
    clearTimeout(timer);
  }
}

async function flushPendingProgress() {
  if (progressFlushBusy || navigator.onLine === false) return;
  progressFlushBusy = true;
  try {
    const pending = readPendingProgress();
    for (const [bookId, payload] of Object.entries(pending)) {
      try {
        await sendProgress(bookId, payload, {
          localTs: payload.ts,
        });
        progressOfflineNotified = false;
      } catch {
        // Keep it for the next online/visible window.
      }
    }
  } finally {
    progressFlushBusy = false;
  }
}

function mergeLocalProgress(book) {
  if (!book || !book.id) return;
  const local = readLocalProgress(book.id);
  const serverSavedAt = Math.max(
    0,
    normalizeStamp(book.progressSavedAt),
    normalizeStamp(book.progress && book.progress.savedAt)
  );
  const serverTs = serverSavedAt
    || normalizeStamp(Math.max(0, Number(book.progressUpdatedAt) || 0) * 1000);
  if (local && local.ts > serverTs + 1500) {
    book.progress = {
      chapter: local.chapter,
      ratio: local.ratio,
      ...(local.block !== undefined ? { block: local.block } : {}),
      ...(local.anchor ? { anchor: local.anchor } : {}),
    };
    book.progressUpdatedAt = Math.floor(local.ts / 1000);
    book.progressSavedAt = local.ts;
    queuePendingProgress(book.id, local, local.ts);
    setTimeout(() => flushPendingProgress().catch(() => {}), 0);
    return;
  }
  if (book.progress) writeLocalProgress(book.id, book.progress, serverTs);
}

function saveProgressDebounced() {
  if (state.restoring) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    saveProgressNow();
  }, 700);
}

function saveProgressNow(useBeacon = false) {
  clearTimeout(saveTimer);
  if (state.restoring) return Promise.resolve();
  if (!state.book || state.chapter < 0) return Promise.resolve();
  // Always read the current position. The old beacon path reused the last
  // debounced payload, so hiding the tab could write an older page back.
  const payload = progressPayload();
  state.lastPayload = payload;
  state.book.progress = payload;
  const summary = state.books.find((item) => item.id === state.book.id);
  if (summary) summary.progress = payload;

  const bookId = state.book.id;
  const now = nextProgressStamp(bookId);
  writeLocalProgress(bookId, payload, now);
  const url = `/api/book/${bookId}/progress`;
  if (useBeacon && navigator.sendBeacon) {
    queuePendingProgress(bookId, payload, now);
    const body = {
      ...payload,
      updatedAt: Math.floor(now / 1000),
      savedAt: now,
    };
    try {
      navigator.sendBeacon(url, new Blob([JSON.stringify(body)], { type: 'application/json' }));
    } catch {
      /* ignore */
    }
    return Promise.resolve();
  }
  return sendProgress(bookId, payload, { localTs: now }).catch(() => {
    queuePendingProgress(bookId, payload, now);
    if (!progressOfflineNotified) {
      progressOfflineNotified = true;
      showToast('网络不稳定，进度已暂存在本机，联网后会自动补传');
    }
  });
}

/* ------------------------------- search --------------------------------- */

function openSearch() {
  openDrawer('searchDrawer');
  const input = $('#searchInput');
  if (state.search.q && !input.value) input.value = state.search.q;
  requestAnimationFrame(() => input.focus());
  if (state.search.hits.length) renderSearchResults();
}

async function runSearch(rawQuery, autoJump = true) {
  const query = (rawQuery || '').trim();
  if (!state.book) return;
  if (!query) {
    state.search = { q: '', hits: [], total: 0, pos: -1 };
    state.searchRanges = [];
    clearSearchHighlights();
    clearNode($('#searchResults'));
    $('#searchSummary').textContent = '输入关键词，搜索整本书。';
    $('#searchNav').hidden = true;
    return;
  }
  $('#searchSummary').textContent = '搜索中…';
  try {
    const data = await api(
      `/api/book/${state.book.id}/search?q=${encodeURIComponent(query)}`
    );
    state.search = {
      q: query,
      hits: data.hits || [],
      total: data.total || 0,
      pos: -1,
    };
    renderSearchResults();
    if (state.search.hits.length) {
      if (autoJump) await jumpToHit(0);
    } else {
      state.searchRanges = [];
      clearSearchHighlights();
      $('#searchSummary').textContent = `没有找到「${query}」`;
      $('#searchNav').hidden = true;
    }
  } catch (error) {
    $('#searchSummary').textContent = error.message;
  }
}

function renderSearchResults() {
  const container = $('#searchResults');
  clearNode(container);
  const { hits, total, q } = state.search;
  $('#searchSummary').textContent = hits.length
    ? `共 ${total} 处匹配${total > hits.length ? `，显示前 ${hits.length} 条` : ''}`
    : q
      ? `没有找到「${q}」`
      : '';
  $('#searchNav').hidden = hits.length < 2;

  hits.forEach((hit, index) => {
    const button = el('button', 'hit');
    button.type = 'button';
    button.classList.toggle('active', index === state.search.pos);
    button.append(el('span', 'hit-title', hit.title || ''));
    const snippet = el('span', 'hit-text');
    snippet.append(document.createTextNode(hit.before || ''));
    snippet.append(el('mark', '', hit.match || ''));
    snippet.append(document.createTextNode(hit.after || ''));
    button.append(snippet);
    button.addEventListener('click', () => {
      jumpToHit(index);
    });
    container.append(button);
  });

  const active = container.querySelector('.hit.active');
  if (active) active.scrollIntoView({ block: 'nearest' });
}

async function jumpToHit(index) {
  const search = state.search;
  if (!state.book || !search.hits.length) return;
  const pos = ((index % search.hits.length) + search.hits.length) % search.hits.length;
  search.pos = pos;
  const hit = search.hits[pos];
  rememberReturnPoint();

  if (hit.chapter !== state.chapter || state.renderedFor !== `${state.book.id}:${hit.chapter}`) {
    await loadChapter(hit.chapter, { ratio: 0, save: false });
  }
  renderSearchResults();

  const ranges = collectSearchRanges(search.q);
  state.searchRanges = ranges;
  if (!ranges.length) return;
  const rangeIndex = clamp(hit.index, 0, ranges.length - 1);
  paintHighlights(ranges, rangeIndex);
  scrollToRange(ranges[rangeIndex]);
  showReturnChip();
  saveProgressDebounced();
}

function collectSearchRanges(query) {
  const article = $('#chapter');
  const needle = (query || '').toLowerCase();
  if (!needle) return [];
  const ranges = [];
  const walker = document.createTreeWalker(article, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
      const parent = node.parentElement;
      if (parent && parent.closest('script, style')) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  let node = walker.nextNode();
  let budget = 1200;
  while (node && budget > 0) {
    const haystack = node.nodeValue.toLowerCase();
    let from = 0;
    while (budget > 0) {
      const found = haystack.indexOf(needle, from);
      if (found < 0) break;
      const range = document.createRange();
      range.setStart(node, found);
      range.setEnd(node, found + needle.length);
      ranges.push(range);
      budget -= 1;
      from = found + needle.length;
    }
    node = walker.nextNode();
  }
  return ranges;
}

function paintHighlights(ranges, currentIndex) {
  if (!window.CSS || !CSS.highlights || typeof Highlight === 'undefined') return;
  if (ranges.length) {
    CSS.highlights.set('search', new Highlight(...ranges.slice(0, 900)));
  } else {
    CSS.highlights.delete('search');
  }
  if (currentIndex >= 0 && ranges[currentIndex]) {
    CSS.highlights.set('search-current', new Highlight(ranges[currentIndex]));
  } else {
    CSS.highlights.delete('search-current');
  }
}

function clearSearchHighlights() {
  if (!window.CSS || !CSS.highlights) return;
  CSS.highlights.delete('search');
  CSS.highlights.delete('search-current');
}

function applySearchHighlight() {
  if (!state.search.q) return [];
  const ranges = collectSearchRanges(state.search.q);
  state.searchRanges = ranges;
  let currentIndex = -1;
  const active = state.search.hits[state.search.pos];
  if (active && active.chapter === state.chapter && ranges.length) {
    currentIndex = clamp(active.index, 0, ranges.length - 1);
  }
  paintHighlights(ranges, currentIndex);
  return ranges;
}

function scrollToRange(range) {
  if (!range) return;
  if (isPaged()) {
    const apply = () => {
      if (!isPaged() || !state.paging.ready) return false;
      const rect = (range.getClientRects && range.getClientRects()[0]) || range.getBoundingClientRect();
      if (!rect) return false;
      goToPage(pageForClientRect(rect), { save: false, hideChrome: false });
      return true;
    };
    if (apply()) return;
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (apply() || tries >= 24) clearInterval(timer);
    }, 50);
    return;
  }
  const area = $('#scrollArea');
  state.restoring = false;
  state.restoreToken += 1;
  clearTimeout(restoreTimer);
  const rect = range.getBoundingClientRect();
  const areaRect = area.getBoundingClientRect();
  area.scrollTop += rect.top - areaRect.top - area.clientHeight * 0.3;
}

/* ------------------------------- drawers -------------------------------- */

function openDrawer(drawerId) {
  closeDrawers();
  const drawer = document.getElementById(drawerId);
  if (!drawer) return;
  drawer.classList.add('open');
  drawer.setAttribute('aria-hidden', 'false');
  $('#scrim').hidden = false;
  hideSelectionToolbar();
  stopAutoScroll();
  if (drawerId === 'tocDrawer' && window.innerWidth > 760) {
    requestAnimationFrame(() => $('#tocFilter').focus());
  }
}

function closeDrawers() {
  $$('.drawer.open').forEach((drawer) => {
    drawer.classList.remove('open');
    drawer.setAttribute('aria-hidden', 'true');
  });
  $('#scrim').hidden = true;
}

/* ------------------------------ selection -------------------------------- */

let selectionTimer = null;

function scheduleSelectionCheck() {
  clearTimeout(selectionTimer);
  selectionTimer = setTimeout(checkSelection, 60);
}

function checkSelection() {
  if ($('#readerView').hidden) return;
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
    hideSelectionToolbar();
    return;
  }
  const text = selection.toString().trim();
  if (!text) {
    hideSelectionToolbar();
    return;
  }
  const range = selection.getRangeAt(0);
  const article = $('#chapter');
  if (!article.contains(range.commonAncestorContainer)) {
    hideSelectionToolbar();
    return;
  }
  state.selText = text;

  const toolbar = $('#selToolbar');
  toolbar.hidden = false;
  const rect = range.getBoundingClientRect();
  const width = toolbar.offsetWidth;
  const height = toolbar.offsetHeight;
  let left = rect.left + rect.width / 2 - width / 2;
  left = clamp(left, 8, window.innerWidth - width - 8);
  let top = rect.top - height - 9;
  if (top < 8) top = rect.bottom + 9;
  toolbar.style.left = `${left}px`;
  toolbar.style.top = `${top}px`;
}

function hideSelectionToolbar() {
  const toolbar = $('#selToolbar');
  if (toolbar) toolbar.hidden = true;
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.append(textarea);
    textarea.select();
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch {
      ok = false;
    }
    textarea.remove();
    return ok;
  }
}

/* --------------------------------- TTS ----------------------------------- */

const synth = 'speechSynthesis' in window ? window.speechSynthesis : null;

function ttsSupported() {
  return Boolean(synth && 'SpeechSynthesisUtterance' in window);
}

function collectTtsBlocks() {
  const nodes = $$(
    '#chapter p, #chapter h1, #chapter h2, #chapter h3, #chapter h4, #chapter li, #chapter blockquote, #chapter figcaption, #chapter td, #chapter pre',
    document
  );
  return nodes.filter((node) => {
    if (node.classList.contains('tts-active')) return false;
    if (!node.textContent || !node.textContent.trim()) return false;
    if (node.querySelector('p, h1, h2, h3, h4, li, blockquote, td, figcaption, pre')) return false;
    return true;
  });
}

function firstVisibleBlockIndex(blocks) {
  if (isPaged() && state.paging.ready) {
    const page = state.paging.page;
    for (let i = 0; i < blocks.length; i += 1) {
      const rects = blocks[i].getClientRects();
      for (const rect of rects) {
        if (rect.width <= 0 && rect.height <= 0) continue;
        if (pageForClientRect(rect) === page) return i;
      }
    }
    return 0;
  }
  const area = $('#scrollArea');
  const areaRect = area.getBoundingClientRect();
  const threshold = areaRect.top + 90;
  for (let i = 0; i < blocks.length; i += 1) {
    const rect = blocks[i].getBoundingClientRect();
    if (rect.bottom > threshold) return i;
  }
  return 0;
}

function pickVoice() {
  if (!synth) return null;
  const voices = synth.getVoices();
  if (!voices.length) return null;
  if (state.tts.voice) {
    const found = voices.find((voice) => voice.name === state.tts.voice);
    if (found) return found;
  }
  return (
    voices.find((voice) => /^zh[-_]/i.test(voice.lang)) ||
    voices.find((voice) => /chinese|mandarin|cmn/i.test(`${voice.name} ${voice.lang}`)) ||
    null
  );
}

function populateVoices() {
  if (!synth) return;
  const select = $('#ttsVoice');
  if (!select) return;
  const all = synth.getVoices();
  const chinese = all.filter((voice) =>
    /^zh[-_]/i.test(voice.lang) || /chinese|mandarin|cmn/i.test(`${voice.name} ${voice.lang}`)
  );
  const list = chinese.length ? chinese : all;
  const wanted = state.tts.voice || localStorage.getItem('shiye.voice') || '';
  clearNode(select);
  const auto = el('option', '', '默认');
  auto.value = '';
  select.append(auto);
  list.forEach((voice) => {
    const option = el('option', '', `${voice.name}${voice.lang ? ` · ${voice.lang}` : ''}`);
    option.value = voice.name;
    select.append(option);
  });
  if (wanted && list.some((voice) => voice.name === wanted)) {
    select.value = wanted;
    state.tts.voice = wanted;
  } else {
    select.value = '';
    state.tts.voice = '';
  }
}

function clearActiveBlocks() {
  $$('#chapter .tts-active').forEach((node) => node.classList.remove('tts-active'));
}

function showTtsBar(label) {
  $('#ttsLabel').textContent = label || '朗读中';
  $('#ttsBar').hidden = false;
  $('#ttsPause').textContent = '暂停';
}

function hideTtsBar() {
  $('#ttsBar').hidden = true;
}

function startTts(options = {}) {
  if (!ttsSupported()) {
    showToast('当前浏览器不支持语音朗读，建议使用 Edge 或 Chrome');
    return;
  }
  stopAutoScroll();
  stopTts();
  state.tts.rate = parseFloat($('#ttsRate')?.value || '1') || 1;
  if (options.text) {
    speakSelectionText(options.text);
    return;
  }
  const blocks = collectTtsBlocks();
  if (!blocks.length) {
    showToast('这一章没有可朗读的文字');
    return;
  }
  state.tts.active = true;
  state.tts.paused = false;
  state.tts.selectionMode = false;
  state.tts.autoAdvance = options.autoAdvance !== false;
  state.tts.blocks = blocks;
  state.tts.index = options.fromStart ? 0 : firstVisibleBlockIndex(blocks);
  state.tts.token += 1;
  showTtsBar('朗读中 · 本章');
  speakCurrentBlock();
}

function speakCurrentBlock() {
  const tts = state.tts;
  if (!tts.active) return;
  if (tts.index >= tts.blocks.length) {
    advanceTtsChapter();
    return;
  }
  const token = tts.token;
  const block = tts.blocks[tts.index];
  const text = (block.textContent || '').replace(/\s+/g, ' ').trim();
  if (!text) {
    tts.index += 1;
    speakCurrentBlock();
    return;
  }
  clearActiveBlocks();
  block.classList.add('tts-active');
  revealElement(block);

  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = 'zh-CN';
  utterance.rate = tts.rate;
  const voice = pickVoice();
  if (voice) utterance.voice = voice;
  utterance.onend = () => {
    if (token !== tts.token) return;
    block.classList.remove('tts-active');
    tts.index += 1;
    speakCurrentBlock();
  };
  utterance.onerror = (event) => {
    if (token !== tts.token) return;
    block.classList.remove('tts-active');
    if (event.error === 'interrupted' || event.error === 'canceled') return;
    if (event.error === 'synthesis-unavailable') {
      showToast('系统语音引擎不可用，请先安装中文语音包');
      finishTts();
      return;
    }
    tts.index += 1;
    speakCurrentBlock();
  };
  tts.utterance = utterance;
  synth.speak(utterance);
}

function speakSelectionText(text) {
  const tts = state.tts;
  const content = (text || '').trim().slice(0, 8000);
  if (!content) return;
  tts.active = true;
  tts.paused = false;
  tts.selectionMode = true;
  tts.autoAdvance = false;
  tts.blocks = [];
  tts.index = 0;
  tts.token += 1;
  showTtsBar('朗读选中内容');
  const token = tts.token;
  const utterance = new SpeechSynthesisUtterance(content);
  utterance.lang = 'zh-CN';
  utterance.rate = tts.rate;
  const voice = pickVoice();
  if (voice) utterance.voice = voice;
  utterance.onend = () => {
    if (token === tts.token) finishTts();
  };
  utterance.onerror = (event) => {
    if (token !== tts.token) return;
    if (event.error === 'synthesis-unavailable') {
      showToast('系统语音引擎不可用，请先安装中文语音包');
    } else if (event.error !== 'interrupted' && event.error !== 'canceled') {
      showToast('朗读失败，可能是系统缺少中文语音');
    }
    finishTts();
  };
  tts.utterance = utterance;
  synth.speak(utterance);
}

function toggleTtsPause() {
  const tts = state.tts;
  if (!tts.active || !synth) return;
  if (tts.paused) {
    synth.resume();
    tts.paused = false;
    $('#ttsPause').textContent = '暂停';
  } else {
    synth.pause();
    tts.paused = true;
    $('#ttsPause').textContent = '继续';
  }
}

function stopTts() {
  const tts = state.tts;
  tts.token += 1;
  tts.active = false;
  tts.paused = false;
  tts.selectionMode = false;
  tts.autoAdvance = false;
  tts.blocks = [];
  tts.index = 0;
  if (synth) synth.cancel();
  clearActiveBlocks();
  hideTtsBar();
}

function finishTts() {
  const tts = state.tts;
  tts.token += 1;
  tts.active = false;
  tts.paused = false;
  tts.selectionMode = false;
  tts.autoAdvance = false;
  tts.blocks = [];
  tts.index = 0;
  clearActiveBlocks();
  hideTtsBar();
}

function advanceTtsChapter() {
  const tts = state.tts;
  if (
    !tts.autoAdvance ||
    tts.selectionMode ||
    !state.book ||
    state.chapter >= state.book.chapters.length - 1
  ) {
    if (state.book && state.chapter >= state.book.chapters.length - 1) {
      showToast('已经读完最后一章');
    }
    finishTts();
    return;
  }
  const token = ++tts.token;
  tts.active = false;
  tts.paused = false;
  if (synth) synth.cancel();
  clearActiveBlocks();
  hideTtsBar();
  goChapter(state.chapter + 1, { remember: false })
    .then(() => {
      if (token === tts.token && tts.autoAdvance) {
        startTts({ fromStart: true, autoAdvance: true });
      }
    })
    .catch(() => {});
}

function restartTts() {
  const tts = state.tts;
  if (!tts.active || !synth) return;
  if (tts.selectionMode) return;
  tts.token += 1;
  synth.cancel();
  tts.paused = false;
  $('#ttsPause').textContent = '暂停';
  speakCurrentBlock();
}

/* ----------------------------- auto scroll ------------------------------- */

function setAutoButton(active) {
  const button = $('#autoBtn');
  if (button) button.classList.toggle('active', active);
}

function startAutoScroll() {
  if (!state.book || $('#readerView').hidden) return;
  if (isPaged()) {
    setReaderMode('scroll');
    setTimeout(() => startAutoScroll(), 220);
    return;
  }
  clearTimeout(restoreTimer);
  const area = $('#scrollArea');
  const max = area.scrollHeight - area.clientHeight;
  if (max <= 2) {
    showToast('这一章还不够长，暂时不用自动滚动');
    return;
  }
  if (area.scrollTop >= max - 2) {
    if (state.chapter < state.book.chapters.length - 1) {
      goChapter(state.chapter + 1, { remember: false })
        .then(() => startAutoScroll())
        .catch(() => {});
    } else {
      showToast('已经读到最后一章');
    }
    return;
  }
  if (state.tts.active) stopTts();
  state.auto.active = true;
  state.auto.last = performance.now();
  state.auto.busy = false;
  state.auto.settleUntil = performance.now() + 250;
  state.auto.lastSave = performance.now();
  state.auto.acc = 0;
  area.style.scrollBehavior = 'auto';
  setAutoButton(true);
  cancelAnimationFrame(state.auto.raf);
  state.auto.raf = requestAnimationFrame(autoScrollStep);
  showToast('自动滚动中 · 按 A 或滚轮暂停', 1800);
}

function autoScrollStep(now) {
  const auto = state.auto;
  if (!auto.active) return;
  const area = $('#scrollArea');
  const max = area.scrollHeight - area.clientHeight;
  const dt = clamp((now - auto.last) / 1000, 0, 0.1);
  auto.last = now;
  if (max > 0) {
    // WKWebView truncates scrollTop to whole pixels; accumulate the fraction
    // so slow speeds (e.g. 50 px/s = 0.83 px/frame) still move.
    auto.acc = (auto.acc || 0) + settings.autoSpeed * dt;
    const step = Math.floor(auto.acc);
    if (step > 0) {
      auto.acc -= step;
      area.scrollTop = Math.min(max, area.scrollTop + step);
    }
  }
  if (now - auto.lastSave > 5000) {
    auto.lastSave = now;
    saveProgressNow();
  }
  if (max > 0 && area.scrollTop >= max - 0.5 && now >= auto.settleUntil) {
    if (state.chapter < state.book.chapters.length - 1 && !auto.busy) {
      auto.busy = true;
      goChapter(state.chapter + 1, { remember: false })
        .then(() => {
          auto.busy = false;
          auto.last = performance.now();
        })
        .catch(() => {
          auto.busy = false;
          stopAutoScroll();
        });
    } else if (!auto.busy) {
      stopAutoScroll();
      showToast('已经读到最后一章');
      return;
    }
  }
  auto.raf = requestAnimationFrame(autoScrollStep);
}

function stopAutoScroll() {
  const auto = state.auto;
  const wasActive = auto.active;
  auto.active = false;
  auto.busy = false;
  auto.settleUntil = 0;
  auto.lastSave = 0;
  auto.acc = 0;
  if (auto.raf) cancelAnimationFrame(auto.raf);
  auto.raf = 0;
  if (wasActive) {
    $('#scrollArea').style.scrollBehavior = '';
    saveProgressDebounced();
  }
  setAutoButton(false);
}

function toggleAutoScroll() {
  if (state.auto.active) {
    stopAutoScroll();
  } else {
    startAutoScroll();
  }
}

/* ------------------------------- lightbox -------------------------------- */

function openLightbox(img) {
  stopAutoScroll();
  const src = img.currentSrc || img.src;
  $('#lightboxImg').src = src;
  $('#lightboxImg').alt = img.alt || '';
  $('#lightboxCap').textContent = img.alt || '';
  const save = $('#lightboxSave');
  if (save) {
    save.href = src;
    let name = 'image';
    try {
      name = decodeURIComponent(src.split('?')[0].split('#')[0].split('/').pop() || 'image');
    } catch {
      name = 'image';
    }
    save.download = name;
  }
  $('#lightbox').hidden = false;
}

function closeLightbox() {
  $('#lightbox').hidden = true;
  $('#lightboxImg').src = '';
}

/* -------------------------------- import --------------------------------- */

function setImportStatus(message, kind) {
  const box = $('#importStatus');
  const text = $('#importStatusText');
  box.hidden = false;
  box.classList.remove('error', 'success');
  if (kind === 'error') box.classList.add('error');
  if (kind === 'success') box.classList.add('success');
  text.textContent = message;
  const spinner = box.querySelector('.spinner');
  if (spinner) spinner.style.display = kind === 'busy' ? '' : 'none';
}

function hideImportStatus() {
  $('#importStatus').hidden = true;
}

function setImporting(value, cancelable = false) {
  state.importing = value;
  $('#urlBtn').disabled = value;
  $('#fileBtn').disabled = value;
  $('#folderBtn').disabled = value;
  $('#pasteTextBtn').disabled = value;
  const cancel = $('#importCancel');
  if (cancel) cancel.hidden = !(value && cancelable);
}

function closeModal(modalId) {
  const modal = document.getElementById(modalId);
  if (modal) modal.hidden = true;
}

function openTextImport(sourceUrl = '') {
  state.pendingTextUrl = sourceUrl || '';
  $('#textImportTitle').value = '';
  $('#textImportText').value = '';
  $('#textImportModal').hidden = false;
  setTimeout(() => $('#textImportText').focus(), 60);
}

async function saveTextImport() {
  const text = $('#textImportText').value;
  if (text.trim().length < 20) {
    showToast('正文太短，至少需要 20 个字');
    return;
  }
  const button = $('#saveTextImport');
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    const book = await api('/api/import/text', {
      method: 'POST',
      body: JSON.stringify({
        title: $('#textImportTitle').value.trim(),
        text,
        url: state.pendingTextUrl,
      }),
    });
    closeModal('textImportModal');
    setImportStatus(
      book.duplicate ? `《${book.title}》已在书架` : `已导入《${book.title}》`,
      'success'
    );
    refreshLibrary();
    setTimeout(hideImportStatus, 2600);
    openBook(book.id);
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = '保存为书';
  }
}

async function importUrl(url) {
  if (state.importing) return;
  setImporting(true);
  setImportStatus('正在抓取正文和图片…文章较长时需要十几秒', 'busy');
  try {
    const book = await api('/api/import/url', {
      method: 'POST',
      body: JSON.stringify({ url }),
    });
    $('#urlInput').value = '';
    setImportStatus(
      book.duplicate ? `《${book.title}》已在书架，直接打开` : `已导入《${book.title}》`,
      'success'
    );
    refreshLibrary();
    setTimeout(hideImportStatus, 2600);
    openBook(book.id);
  } catch (error) {
    setImportStatus(error.message, 'error');
    if (/没有提取到正文|抓不到|禁止抓取/.test(error.message)) {
      openTextImport(url);
    }
  } finally {
    setImporting(false);
  }
}

const SELF_CONTAINED_RE = /\.(epub|pdf|mobi|azw|azw3|prc|cbz|zip|tar|tgz|tbz2|txz|gz|rar|7z)$/i;
const SINGLE_DOC_RE = /\.(txt|text|md|markdown|docx|fb2|rtf|mht|mhtml|pdf)$/i;
const IGNORED_PATH_RE = /(^|\/)(\.git|\.svn|node_modules|__MACOSX|\.idea|\.vscode)(\/|$)/i;

function singleImportFile(path) {
  if (!path) return false;
  if (SELF_CONTAINED_RE.test(path)) return true;
  if (path.includes('/')) return false;
  return SINGLE_DOC_RE.test(path);
}

function uploadFiles(rawItems) {
  if (state.importing || !rawItems.length) return;
  const items = rawItems.filter((item) => !IGNORED_PATH_RE.test(item.path || item.file.name));
  if (!items.length) return;
  if (items.length > 5000) {
    showToast('文件太多了，请分批导入');
    return;
  }
  const singles = [];
  const batch = [];
  const folders = new Map();
  items.forEach((item) => {
    const path = item.path || item.file.name;
    if (singleImportFile(path)) {
      singles.push([item]);
      return;
    }
    const slash = path.indexOf('/');
    if (slash > 0) {
      const top = path.slice(0, slash);
      if (!folders.has(top)) folders.set(top, []);
      folders.get(top).push(item);
    } else {
      batch.push(item);
    }
  });
  const groups = singles.slice();
  folders.forEach((files) => groups.push(files));
  if (batch.length) groups.push(batch);
  if (!groups.length) return;
  state.uploadCanceled = false;
  setImporting(true, true);
  runUploadGroups(groups);
}

async function runUploadGroups(groups) {
  let lastImported = null;
  let duplicates = 0;
  try {
    for (let index = 0; index < groups.length; index += 1) {
      if (state.uploadCanceled) break;
      setImportStatus(
        groups.length > 1 ? `正在导入第 ${index + 1} / ${groups.length} 个…` : '正在上传…',
        'busy'
      );
      const data = await uploadGroup(groups[index], index, groups.length);
      if (!data || data.canceled) break;
      if (data.duplicate) {
        duplicates += 1;
        setImportStatus(`《${data.title}》已在书架`, 'success');
      } else {
        lastImported = data;
        setImportStatus(`已导入《${data.title}》`, 'success');
      }
    }
    if (state.uploadCanceled) {
      setImportStatus('已取消导入', 'error');
    } else if (lastImported) {
      refreshLibrary();
      setTimeout(hideImportStatus, 2600);
      openBook(lastImported.id);
    } else if (duplicates) {
      refreshLibrary();
      setTimeout(hideImportStatus, 2600);
    }
  } catch (error) {
    setImportStatus(error.message, 'error');
  } finally {
    setImporting(false);
  }
}

function uploadGroup(items, index, total) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    const paths = items.map((item) => item.path || item.file.name);
    form.append('paths', JSON.stringify(paths));
    items.forEach((item, itemIndex) => {
      form.append('files', item.file, paths[itemIndex]);
    });

    const xhr = new XMLHttpRequest();
    state.uploadXhr = xhr;
    xhr.open('POST', '/api/import/upload');
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total) {
        const percent = Math.round((event.loaded / event.total) * 100);
        setImportStatus(
          total > 1
            ? `正在上传 ${index + 1}/${total} · ${percent}%`
            : `正在上传 ${percent}%`,
          'busy'
        );
      }
    };
    xhr.upload.onload = () => {
      setImportStatus(
        total > 1 ? `第 ${index + 1}/${total} 个解析中…` : '上传完成，正在解析排版…',
        'busy'
      );
    };
    xhr.onload = () => {
      state.uploadXhr = null;
      let data = {};
      try {
        data = JSON.parse(xhr.responseText || '{}');
      } catch {
        data = {};
      }
      if (xhr.status >= 200 && xhr.status < 300 && data.id) {
        resolve(data);
      } else {
        reject(new Error(data.error || `导入失败（HTTP ${xhr.status}）`));
      }
    };
    xhr.onerror = () => {
      state.uploadXhr = null;
      reject(new Error('上传失败，请确认阅读器还在运行'));
    };
    xhr.onabort = () => {
      state.uploadXhr = null;
      state.uploadCanceled = true;
      resolve({ canceled: true });
    };
    xhr.send(form);
  });
}

function inputFiles(input) {
  const files = Array.from(input.files || []);
  return files.map((file) => ({
    file,
    path: file.webkitRelativePath || file.name,
  }));
}

async function walkEntry(entry, prefix, output) {
  if (!entry) return;
  if (entry.isFile) {
    const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
    output.push({ file, path: prefix + file.name });
    return;
  }
  if (entry.isDirectory) {
    const reader = entry.createReader();
    while (true) {
      const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
      if (!batch.length) break;
      for (const child of batch) {
        await walkEntry(child, `${prefix}${entry.name}/`, output);
      }
    }
  }
}

async function handleDrop(event) {
  const transfer = event.dataTransfer;
  if (!transfer) return;
  const output = [];
  const items = Array.from(transfer.items || []);
  if (items.length && items[0].webkitGetAsEntry) {
    for (const item of items) {
      const entry = item.webkitGetAsEntry();
      if (entry) await walkEntry(entry, '', output);
    }
  }
  if (!output.length) {
    Array.from(transfer.files || []).forEach((file) => {
      output.push({ file, path: file.webkitRelativePath || file.name });
    });
  }
  if (output.length) {
    uploadFiles(output);
    return;
  }
  const text = transfer.getData('text/uri-list') || transfer.getData('text/plain');
  const url = extractUrl(text);
  if (url) {
    importUrl(url);
  } else {
    showToast('没有识别到文件或网页链接');
  }
}

function dragPayloadKind(event) {
  const transfer = event.dataTransfer;
  if (!transfer || !transfer.types) return '';
  const types = Array.from(transfer.types);
  if (types.includes('Files')) return 'files';
  if (types.includes('text/uri-list')) return 'link';
  if (!$('#shelfView').hidden && types.includes('text/plain')) return 'link';
  return '';
}

async function pasteFromClipboard() {
  try {
    const text = await navigator.clipboard.readText();
    const url = extractUrl(text);
    if (!url) {
      showToast('剪贴板里没有找到网址');
      return;
    }
    $('#urlInput').value = url;
    $('#urlInput').focus();
    showToast('网址已填入，按回车抓取', 1800);
  } catch {
    showToast('浏览器不允许读取剪贴板，请用 Ctrl+V 粘贴到输入框');
  }
}

async function quitReader() {
  if (!window.confirm('退出阅读器？下次需要重新双击启动。')) return;
  try {
    const response = await fetch('/api/shutdown', { method: 'POST' });
    if (!response.ok) throw new Error('shutdown failed');
    stopAutoScroll();
    stopTts();
    closeDrawers();
    closeLightbox();
    document.body.style.overflow = 'hidden';
    $('#quitOverlay').hidden = false;
  } catch {
    showToast('退出失败，请关闭启动窗口');
  }
}

/* ------------------------------ categories ------------------------------- */

function categoryStats() {
  const counts = new Map();
  let uncategorized = 0;
  state.books.forEach((book) => {
    const category = (book.category || '').trim();
    if (category) {
      counts.set(category, (counts.get(category) || 0) + 1);
    } else {
      uncategorized += 1;
    }
  });
  return {
    counts,
    uncategorized,
    names: Array.from(counts.keys()).sort((a, b) => a.localeCompare(b, 'zh-Hans-CN')),
  };
}

function openCategoryModal(book) {
  openCategoryModalForBooks([book]);
}

function openCategoryModalForBooks(books) {
  const list = (books || []).filter(Boolean);
  if (!list.length) return;
  state.categoryBooks = list;
  state.categoryBook = list[0];
  const title = $('#categoryBookTitle');
  if (title) {
    title.textContent = list.length === 1
      ? `《${list[0].title || '未命名'}》`
      : `已选 ${list.length} 本书`;
  }
  $('#categoryNewInput').value = '';
  renderCategoryOptions();
  $('#categoryModal').hidden = false;
  setTimeout(() => $('#categoryNewInput').focus(), 60);
}

function renderCategoryOptions() {
  const box = $('#categoryOptions');
  clearNode(box);
  const books = state.categoryBooks || [];
  if (!books.length) return;
  const { counts, uncategorized, names } = categoryStats();
  const current = (books[0].category || '').trim();
  const common = books.every((book) => (book.category || '').trim() === current);

  const none = el('button', 'category-chip', `未分类 (${uncategorized})`);
  none.type = 'button';
  none.classList.toggle('active', common && !current);
  none.addEventListener('click', () => assignCategory(''));
  box.append(none);

  names.forEach((name) => {
    const chip = el('button', 'category-chip', `${name} (${counts.get(name)})`);
    chip.type = 'button';
    chip.classList.toggle('active', common && name === current);
    chip.addEventListener('click', () => assignCategory(name));
    box.append(chip);
  });
}

async function assignCategory(rawCategory) {
  const books = (state.categoryBooks || []).filter(Boolean);
  if (!books.length) return;
  const category = (rawCategory || '').trim().slice(0, 24);
  if (category === 'all' || category === '__uncat__') {
    showToast('这个分类名被系统占用了');
    return;
  }
  try {
    for (const book of books) {
      const data = await api(`/api/book/${book.id}/category`, {
        method: 'PUT',
        body: JSON.stringify({ category }),
      });
      book.category = data.category || '';
      const summary = state.books.find((item) => item.id === book.id);
      if (summary) summary.category = book.category;
    }
    $('#categoryModal').hidden = true;
    state.categoryBook = null;
    state.categoryBooks = [];
    if (state.shelfSelectMode) {
      state.shelfSelectMode = false;
      state.selectedBooks = new Set();
    }
    renderShelf();
    showToast(
      books.length > 1
        ? `已把 ${books.length} 本书移到${category ? `「${category}」` : '未分类'}`
        : category
          ? `已归入「${category}」`
          : '已移到未分类'
    );
  } catch (error) {
    showToast(error.message);
  }
}

function createCategory() {
  const value = $('#categoryNewInput').value.trim();
  if (!value) {
    showToast('先输入一个分类名');
    return;
  }
  assignCategory(value);
}

/* ------------------------------ bind events ------------------------------ */

let selectionBound = false;

function bindEvents() {
  // Theme + settings
  $('#themeToggleShelf').addEventListener('click', cycleTheme);
  $('#continueBtn').addEventListener('click', () => {
    const latest = state.books.find((book) => book.lastReadAt) || state.books[0];
    if (latest) openBook(latest.id);
  });
  $('#manageBtn').addEventListener('click', () => {
    if (state.shelfSelectMode) exitSelectMode();
    else enterSelectMode();
  });
  $('#manageCancel').addEventListener('click', exitSelectMode);
  $('#manageSelectAll').addEventListener('click', () => {
    const visible = visibleBooks();
    if (visible.length && visible.every((book) => state.selectedBooks.has(book.id))) {
      state.selectedBooks = new Set();
    } else {
      state.selectedBooks = new Set(visible.map((book) => book.id));
    }
    renderShelf();
  });
  $('#manageMove').addEventListener('click', () => {
    const books = selectedBookObjects();
    if (!books.length) return;
    openCategoryModalForBooks(books);
  });
  $('#manageDelete').addEventListener('click', () => {
    const books = selectedBookObjects();
    if (!books.length) return;
    confirmDeleteBooks(books);
  });
  $('#bookMenuScrim').addEventListener('click', closeBookMenu);
  $('#bookMenu').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-book-action]');
    const book = state.bookMenuBook;
    if (!button || !book) return;
    const action = button.dataset.bookAction;
    closeBookMenu();
    if (action === 'read') {
      openBook(book.id);
    } else if (action === 'category') {
      openCategoryModal(book);
    } else if (action === 'info') {
      openBookInfo(book);
    } else if (action === 'export') {
      exportBook(book);
    } else if (action === 'select') {
      enterSelectMode(book.id);
    } else if (action === 'delete') {
      confirmDeleteBooks([book]);
    }
  });
  $('#confirmCancel').addEventListener('click', () => closeConfirm(false));
  $('#confirmOk').addEventListener('click', () => closeConfirm(true));
  $('#confirmModal').addEventListener('click', (event) => {
    if (event.target === $('#confirmModal')) closeConfirm(false);
  });

  $('#shelfSearch').addEventListener('input', (event) => {
    state.shelfQuery = event.target.value;
    renderShelf();
  });
  $('#shelfSort').addEventListener('change', (event) => {
    state.shelfSort = event.target.value;
    try {
      localStorage.setItem('shiye.sort', state.shelfSort);
    } catch {
      /* ignore */
    }
    renderShelf();
  });
  $('#shelfCategory').addEventListener('change', (event) => {
    state.shelfCategory = event.target.value;
    try {
      localStorage.setItem('shiye.category', state.shelfCategory);
    } catch {
      /* ignore */
    }
    renderShelf();
  });
  $('#shelfStatus').addEventListener('change', (event) => {
    state.shelfStatus = event.target.value;
    try {
      localStorage.setItem('shiye.statusFilter', state.shelfStatus);
    } catch {
      /* ignore */
    }
    renderShelf();
  });
  $('#clearShelfFilter').addEventListener('click', () => {
    state.shelfQuery = '';
    state.shelfCategory = 'all';
    state.shelfStatus = 'all';
    $('#shelfSearch').value = '';
    try {
      localStorage.setItem('shiye.category', 'all');
      localStorage.setItem('shiye.statusFilter', 'all');
    } catch {
      /* ignore */
    }
    renderShelf();
    $('#shelfSearch').focus();
  });

  // 书籍信息：状态、标签、自定义封面
  $('#globalSearchBtn').addEventListener('click', openGlobalSearch);
  $('#globalSearchForm').addEventListener('submit', submitGlobalSearch);
  $('#bookInfoStatus').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-status]');
    if (!button) return;
    state.bookInfoStatus = button.dataset.status || '';
    $$('#bookInfoStatus button').forEach((item) => {
      item.classList.toggle('active', item === button);
    });
  });
  $('#bookInfoSave').addEventListener('click', saveBookInfo);
  $('#bookInfoExportBtn').addEventListener('click', () => exportBook(state.bookInfoBook));
  $('#bookInfoCoverBtn').addEventListener('click', () => $('#bookInfoCoverFile').click());
  $('#bookInfoCoverFile').addEventListener('change', (event) => {
    const file = event.target.files && event.target.files[0];
    uploadBookCover(file);
  });

  // 书架：右键 / 长按菜单
  const grid = $('#bookGrid');
  grid.addEventListener('contextmenu', (event) => {
    const card = event.target.closest('.book-card');
    if (!card) return;
    event.preventDefault();
    const book = bookById(card.dataset.bookId);
    if (!book) return;
    if (!$('#bookMenu').hidden && state.bookMenuBook && state.bookMenuBook.id === book.id) return;
    openBookMenu(book, event.clientX, event.clientY);
  });
  grid.addEventListener('pointerdown', (event) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    if (state.shelfSelectMode) return;
    const card = event.target.closest('.book-card');
    if (!card) return;
    const book = bookById(card.dataset.bookId);
    if (!book) return;
    clearTimeout(bookPressTimer);
    bookPressStart = { x: event.clientX, y: event.clientY, pointerId: event.pointerId };
    bookPressTimer = setTimeout(() => {
      if (!bookPressStart) return;
      state.suppressClickUntil = performance.now() + 900;
      openBookMenu(book, bookPressStart.x, bookPressStart.y);
      bookPressTimer = null;
    }, 480);
  });
  grid.addEventListener('pointermove', (event) => {
    if (!bookPressStart) return;
    if (Math.hypot(event.clientX - bookPressStart.x, event.clientY - bookPressStart.y) > 8) {
      clearTimeout(bookPressTimer);
      bookPressTimer = null;
      bookPressStart = null;
    }
  });
  const cancelBookPress = () => {
    clearTimeout(bookPressTimer);
    bookPressTimer = null;
    bookPressStart = null;
  };
  grid.addEventListener('pointerup', cancelBookPress);
  grid.addEventListener('pointercancel', cancelBookPress);

  document.addEventListener(
    'pointerdown',
    (event) => {
      if ($('#bookMenu').hidden) return;
      if (event.target.closest('#bookMenu')) return;
      if (performance.now() - state.bookMenuOpenedAt < 120) return;
      closeBookMenu();
    },
    true
  );
  window.addEventListener('resize', closeBookMenu);
  window.addEventListener('scroll', () => {
    if (performance.now() - state.bookMenuOpenedAt > 250) closeBookMenu();
  }, true);
  document.addEventListener('keydown', (event) => {
    if (!$('#confirmModal').hidden) {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeConfirm(false);
      }
      return;
    }
    if (!$('#bookMenu').hidden) {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeBookMenu();
        return;
      }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const items = $$('#bookMenu button');
        const current = document.activeElement;
        const index = items.indexOf(current);
        const next = event.key === 'ArrowDown'
          ? (index + 1 + items.length) % items.length
          : (index - 1 + items.length) % items.length;
        event.preventDefault();
        items[next].focus();
        return;
      }
      if (event.key === 'Tab') return;
    }
    if (state.shelfSelectMode && $('#readerView').hidden && event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      exitSelectMode();
    }
  });
  $('#categoryCreate').addEventListener('click', createCategory);
  $('#categoryNewInput').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      createCategory();
    }
  });
  $('#categoryClear').addEventListener('click', () => assignCategory(''));
  $('#pasteBtn').addEventListener('click', pasteFromClipboard);
  $('#quitBtn').addEventListener('click', quitReader);

  $('#themeGrid').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-theme]');
    if (!button) return;
    settings.theme = button.dataset.theme;
    settings.autoTheme = false;
    applySettings();
    persistSettings();
  });
  $('#autoThemeToggle').addEventListener('change', (event) => {
    settings.autoTheme = event.target.checked;
    applySettings();
    persistSettings();
    showToast(settings.autoTheme ? '已开启：日落自动夜间' : '已关闭自动主题', 1600);
  });
  $('#fontSeg').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-font]');
    if (!button) return;
    selectStandardFont(button.dataset.font);
  });
  $('#fontUploadBtn').addEventListener('click', () => $('#fontFileInput').click());
  $('#fontFileInput').addEventListener('change', (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = '';
    uploadCustomFont(file);
  });
  $('#customFontSelect').addEventListener('change', async (event) => {
    const entry = state.fonts.find((font) => font.id === event.target.value);
    if (!entry) {
      selectStandardFont('serif');
      return;
    }
    await loadCustomFont(entry);
  });
  $('#fontDeleteBtn').addEventListener('click', async () => {
    const fontId = settings.customFont || $('#customFontSelect').value;
    const entry = state.fonts.find((font) => font.id === fontId);
    if (!entry) return;
    const ok = await showConfirm({
      title: `删除字体「${entry.name || '自定义字体'}」？`,
      message: '字体文件会从本机删除，正在使用它的书会回到宋体。',
      okText: '删除',
    });
    if (!ok) return;
    try {
      await api(`/api/fonts/${entry.id}`, { method: 'DELETE' });
      if (settings.customFont === entry.id) selectStandardFont('serif');
      await refreshFonts();
      showToast('字体已删除');
    } catch (error) {
      showToast(error.message);
    }
  });
  $('#sizeRange').addEventListener('input', (event) => {
    settings.size = parseInt(event.target.value, 10);
    applySettings();
    persistSettings();
  });
  $('#lineRange').addEventListener('input', (event) => {
    settings.line = parseFloat(event.target.value);
    applySettings();
    persistSettings();
  });
  $('#widthRange').addEventListener('input', (event) => {
    settings.width = parseInt(event.target.value, 10);
    applySettings();
    persistSettings();
  });
  $('#autoSpeedRange').addEventListener('input', (event) => {
    settings.autoSpeed = parseInt(event.target.value, 10) || 60;
    applySettings();
    persistSettings();
  });

  // Shelf import
  $('#urlForm').addEventListener('submit', (event) => {
    event.preventDefault();
    const url = $('#urlInput').value.trim();
    if (!url) {
      $('#urlInput').focus();
      return;
    }
    importUrl(url);
  });
  $('#fileBtn').addEventListener('click', () => $('#fileInput').click());
  $('#folderBtn').addEventListener('click', () => $('#folderInput').click());
  $('#pasteTextBtn').addEventListener('click', () => openTextImport(''));
  $('#saveTextImport').addEventListener('click', saveTextImport);
  $('#importCancel').addEventListener('click', () => {
    if (!state.importing) return;
    state.uploadCanceled = true;
    setImportStatus('正在取消…', 'busy');
    if (state.uploadXhr) {
      try {
        state.uploadXhr.abort();
      } catch {
        /* ignore */
      }
    }
  });
  $$('[data-close]').forEach((button) => {
    button.addEventListener('click', () => closeModal(button.dataset.close));
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (!$('#bookInfoModal').hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeModal('bookInfoModal');
      return;
    }
    if (!$('#globalSearchModal').hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeModal('globalSearchModal');
      return;
    }
    if (!$('#inboxModal').hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeModal('inboxModal');
    }
  });
  $$('.modal').forEach((modal) => {
    modal.addEventListener('click', (event) => {
      if (event.target === modal) modal.hidden = true;
    });
  });
  $('#fileInput').addEventListener('change', (event) => {
    const items = inputFiles(event.target);
    event.target.value = '';
    uploadFiles(items);
  });
  $('#folderInput').addEventListener('change', (event) => {
    const items = inputFiles(event.target);
    event.target.value = '';
    uploadFiles(items);
  });

  // Drag & drop (files, folders, or a dragged web link)
  window.addEventListener('dragenter', (event) => {
    if (!dragPayloadKind(event)) return;
    event.preventDefault();
    dragDepth += 1;
    $('#dropOverlay').hidden = false;
  });
  window.addEventListener('dragover', (event) => {
    if (dragPayloadKind(event)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = 'copy';
    }
  });
  window.addEventListener('dragleave', (event) => {
    if (!dragPayloadKind(event)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) $('#dropOverlay').hidden = true;
  });
  window.addEventListener('drop', (event) => {
    const kind = dragPayloadKind(event);
    if (!kind) {
      // Never let a text drag navigate the reader away from the page.
      if (event.dataTransfer && event.dataTransfer.types &&
          Array.from(event.dataTransfer.types).includes('text/plain')) {
        event.preventDefault();
      }
      return;
    }
    event.preventDefault();
    dragDepth = 0;
    $('#dropOverlay').hidden = true;
    handleDrop(event);
  });

  // Paste a URL anywhere on the shelf to import it directly.
  document.addEventListener('paste', (event) => {
    if (!$('#readerView').hidden || state.importing) return;
    if (isTypingTarget(event.target)) return;
    const text = (event.clipboardData && event.clipboardData.getData('text/plain')) || '';
    const url = extractUrl(text);
    if (!url) return;
    event.preventDefault();
    $('#urlInput').value = url;
    importUrl(url);
  });

  // Reader navigation
  $('#backBtn').addEventListener('click', () => {
    saveProgressNow();
    location.hash = '';
  });
  $('#prevChapter').addEventListener('click', () => goChapter(state.chapter - 1));
  $('#nextChapter').addEventListener('click', () => goChapter(state.chapter + 1));
  $('#returnChip').addEventListener('click', restoreReturnPoint);
  $('#tocBtn').addEventListener('click', () => openDrawer('tocDrawer'));
  $('#searchBtn').addEventListener('click', openSearch);
  $('#settingsBtn').addEventListener('click', () => openDrawer('settingsDrawer'));
  $('#barTocBtn').addEventListener('click', () => openDrawer('tocDrawer'));
  $('#barSettingsBtn').addEventListener('click', () => openDrawer('settingsDrawer'));
  $('#barPrevChapter').addEventListener('click', () => goChapter(state.chapter - 1));
  $('#barNextChapter').addEventListener('click', () => goChapter(state.chapter + 1));
  $('#barProgress').addEventListener('input', (event) => {
    if (!state.book) return;
    const value = Number(event.target.value) || 0;
    if (isPaged()) {
      goToPage(value, { save: true, hideChrome: false });
    } else {
      const area = $('#scrollArea');
      const max = area.scrollHeight - area.clientHeight;
      if (max > 0) area.scrollTop = (value / 1000) * max;
      updateProgressBar();
    }
  });
  $('#readerBottom').addEventListener('pointerdown', () => {
    showReaderChrome(true);
  });
  $('#modeSeg').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-mode]');
    if (button) setReaderMode(button.dataset.mode);
  });
  $('#ttsBtn').addEventListener('click', () => {
    if (state.tts.active) {
      stopTts();
    } else {
      startTts();
    }
  });
  $('#autoBtn').addEventListener('click', toggleAutoScroll);
  $('#scrim').addEventListener('click', closeDrawers);
  $$('.drawer-close').forEach((button) => button.addEventListener('click', closeDrawers));

  // Search
  $('#searchForm').addEventListener('submit', (event) => {
    event.preventDefault();
    runSearch($('#searchInput').value);
  });
  $('#prevHit').addEventListener('click', () => jumpToHit(state.search.pos - 1));
  $('#nextHit').addEventListener('click', () => jumpToHit(state.search.pos + 1));

  // TOC filter / jump
  $('#tocFilter').addEventListener('input', applyTocFilter);
  $('#tocFilter').addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    if (!state.book) return;
    const value = event.target.value.trim();
    if (/^\d+$/.test(value)) {
      const index = parseInt(value, 10) - 1;
      if (index >= 0 && index < state.book.chapters.length) {
        event.target.value = '';
        goChapter(index);
        return;
      }
    }
    applyTocFilter();
    const visible = $$('#tocDrawer .toc-item').filter((item) => !item.hidden);
    if (visible.length === 1) {
      goChapter(parseInt(visible[0].dataset.index, 10));
    } else if (!visible.length) {
      showToast('没有匹配的章节');
    }
  });

  // TTS controls
  $('#ttsPause').addEventListener('click', toggleTtsPause);
  $('#ttsStop').addEventListener('click', stopTts);
  $('#ttsRate').addEventListener('change', (event) => {
    state.tts.rate = parseFloat(event.target.value) || 1;
    if (state.tts.active) restartTts();
  });
  $('#ttsVoice').addEventListener('change', (event) => {
    state.tts.voice = event.target.value;
    try {
      localStorage.setItem('shiye.voice', state.tts.voice);
    } catch {
      /* ignore */
    }
    if (state.tts.active) restartTts();
  });

  // Selection toolbar
  $('#chapter').addEventListener('mouseup', scheduleSelectionCheck);
  $('#chapter').addEventListener('keyup', scheduleSelectionCheck);
  document.addEventListener('selectionchange', scheduleSelectionCheck);
  $('#selToolbar').addEventListener('mousedown', (event) => event.preventDefault());
  $('#selToolbar').addEventListener('click', async (event) => {
    const button = event.target.closest('button[data-act]');
    if (!button) return;
    const action = button.dataset.act;
    const text = state.selText;
    if (!text) return;
    if (action === 'copy') {
      const ok = await copyText(text);
      showToast(ok ? '已复制' : '复制失败');
      hideSelectionToolbar();
    } else if (action === 'highlight') {
      hideSelectionToolbar();
      if (window.ShiyeFeatures && window.ShiyeFeatures.openHighlight) {
        window.ShiyeFeatures.openHighlight();
      }
    } else if (action === 'speak') {
      hideSelectionToolbar();
      startTts({ text });
    } else if (action === 'search') {
      window.open(
        `https://www.bing.com/search?q=${encodeURIComponent(text.slice(0, 80))}`,
        '_blank',
        'noopener'
      );
      hideSelectionToolbar();
    }
  });

  // Images / in-book links
  $('#chapter').addEventListener('click', (event) => {
    const link = event.target.closest('a');
    if (link && $('#chapter').contains(link)) {
      const href = link.getAttribute('href') || '';
      if (href.startsWith('#epub-')) {
        event.preventDefault();
        const rest = href.slice(6);
        const separator = rest.indexOf('::');
        const token = separator >= 0 ? rest.slice(0, separator) : rest;
        const anchor = separator >= 0 ? rest.slice(separator + 2) : '';
        const index = state.book && state.book.linkMap ? state.book.linkMap[token] : undefined;
        if (Number.isInteger(index)) {
          rememberReturnPoint();
          goChapter(index, { remember: false }).then(() => {
            if (anchor) {
              const target = document.getElementById(anchor);
              if (target) revealElement(target);
            }
            showReturnChip();
          });
        }
        return;
      }
      if (href.startsWith('#')) {
        const target = document.getElementById(href.slice(1));
        if (target) {
          event.preventDefault();
          revealElement(target);
        }
        return;
      }
    }
    const img = event.target.closest('img');
    if (img && $('#chapter').contains(img)) openLightbox(img);
  });
  $('#lightbox').addEventListener('click', (event) => {
    if (event.target.closest('.lightbox-actions')) return;
    closeLightbox();
  });
  $('#lightboxClose').addEventListener('click', (event) => {
    event.stopPropagation();
    closeLightbox();
  });

  // Scroll / progress
  const area = $('#scrollArea');
  area.addEventListener('scroll', () => {
    hideSelectionToolbar();
    if (!progressRaf) {
      progressRaf = requestAnimationFrame(() => {
        progressRaf = 0;
        updateProgressBar();
      });
    }
    saveProgressDebounced();
  });
  area.addEventListener('pointerdown', () => {
    clearTimeout(restoreTimer);
    stopAutoScroll();
  });
  area.addEventListener('wheel', () => {
    if (state.auto.active) stopAutoScroll();
  }, { passive: true });
  area.addEventListener('touchstart', () => {
    if (state.auto.active) stopAutoScroll();
  }, { passive: true });

  // Tap zones / swipe paging. Ignore interactions with links, images,
  // controls, text selection and nested scrollers.
  let tapStart = null;
  const interactiveSelector = 'a, img, button, input, textarea, select, label, pre, table, .chapter-nav, #ttsBar, #selToolbar, .scene-fab, .return-chip, .reader-bottom';
  area.addEventListener('pointerdown', (event) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    tapStart = {
      x: event.clientX,
      y: event.clientY,
      time: performance.now(),
      target: event.target,
      scrollLeft: area.scrollLeft,
      scrollTop: area.scrollTop,
    };
  });
  area.addEventListener('pointerup', (event) => {
    if (!tapStart) return;
    const start = tapStart;
    tapStart = null;
    if (Math.abs(area.scrollLeft - start.scrollLeft) > 2) return;
    if (Math.abs(area.scrollTop - start.scrollTop) > 2) return;
    const selection = window.getSelection();
    if (selection && !selection.isCollapsed) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    if (Math.abs(dx) > 45 && Math.abs(dx) > Math.abs(dy) * 1.2) {
      if (dx < 0) nextPage();
      else prevPage();
      hideReaderChrome();
      return;
    }
    if (Math.hypot(dx, dy) > 10) return;
    if (performance.now() - start.time > 700) return;
    if (start.target && start.target.closest && start.target.closest(interactiveSelector)) return;
    handleReaderTap(event.clientX, event.clientY);
  });
  area.addEventListener('pointercancel', () => {
    tapStart = null;
  });

  let wheelLock = 0;
  area.addEventListener('wheel', (event) => {
    if (!isPaged()) return;
    if (event.target.closest && event.target.closest('pre, table')) return;
    if (Math.abs(event.deltaY) < 12) return;
    event.preventDefault();
    const now = performance.now();
    if (now - wheelLock < 360) return;
    wheelLock = now;
    if (event.deltaY > 0) nextPage();
    else prevPage();
  }, { passive: false });

  // Keyboard
  document.addEventListener('keydown', (event) => {
    if ($('#readerView').hidden) {
      if (
        event.key === '/' &&
        !isTypingTarget(event.target) &&
        !event.metaKey && !event.ctrlKey && !event.altKey
      ) {
        event.preventDefault();
        $('#shelfSearch').focus();
      }
      return;
    }
    if (isTypingTarget(event.target)) {
      if (event.key === 'Escape') event.target.blur();
      return;
    }
    if ((event.target.tagName || '').toLowerCase() === 'button') return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;

    if (event.key === 'Escape') {
      if (!$('#lightbox').hidden) {
        closeLightbox();
      } else if ($('#scrim').hidden === false) {
        closeDrawers();
      } else if (!$('#selToolbar').hidden) {
        hideSelectionToolbar();
      } else if (!state.chromeHidden) {
        hideReaderChrome();
      } else {
        saveProgressNow();
        location.hash = '';
      }
      return;
    }

    if (event.key === 'ArrowLeft') {
      if (window.getSelection() && !window.getSelection().isCollapsed) return;
      event.preventDefault();
      stopAutoScroll();
      prevPage();
    } else if (event.key === 'ArrowRight') {
      if (window.getSelection() && !window.getSelection().isCollapsed) return;
      event.preventDefault();
      stopAutoScroll();
      nextPage();
    } else if (event.key === ' ') {
      event.preventDefault();
      stopAutoScroll();
      if (event.shiftKey) prevPage();
      else nextPage();
    } else if (event.key === 'j' || event.key === 'J') {
      stopAutoScroll();
      nextPage();
    } else if (event.key === 'k' || event.key === 'K') {
      stopAutoScroll();
      prevPage();
    } else if (event.key === '[') {
      event.preventDefault();
      stopAutoScroll();
      goChapter(state.chapter - 1);
    } else if (event.key === ']') {
      event.preventDefault();
      stopAutoScroll();
      goChapter(state.chapter + 1);
    } else if (event.key === 'a' || event.key === 'A') {
      toggleAutoScroll();
    } else if (event.key === 'Home') {
      event.preventDefault();
      stopAutoScroll();
      if (isPaged()) goToPage(0, { save: true });
      else area.scrollTo({ top: 0, behavior: 'smooth' });
    } else if (event.key === 'End') {
      event.preventDefault();
      stopAutoScroll();
      if (isPaged()) goToPage(state.paging.pageCount - 1, { save: true });
      else area.scrollTo({ top: area.scrollHeight, behavior: 'smooth' });
    } else if (event.key === 't' || event.key === 'T') {
      cycleTheme();
    } else if (event.key === '/') {
      event.preventDefault();
      openSearch();
    }
  });

  // Save on leave / hide
  window.addEventListener('beforeunload', () => {
    saveProgressNow(true);
    pushRemoteProgress(true);
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      saveProgressNow(true);
      pushRemoteProgress(true);
    } else {
      flushPendingProgress().catch(() => {});
      refreshShelfLive().catch(() => {});
    }
  });
  window.addEventListener('online', () => {
    flushPendingProgress().catch(() => {});
    pushRemoteProgress();
  });
  window.addEventListener('focus', () => {
    refreshShelfLive().catch(() => {});
  });
  window.addEventListener('resize', () => {
    hideSelectionToolbar();
    if (!$('#readerView').hidden) scheduleReaderRelayout();
  });
  if (window.ResizeObserver) {
    const resizeObserver = new ResizeObserver(() => {
      if (!$('#readerView').hidden) scheduleReaderRelayout();
    });
    resizeObserver.observe(area);
  }
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => {
      if (!$('#readerView').hidden) scheduleReaderRelayout();
    }).catch(() => {});
  }
  window.addEventListener('hashchange', route);
}

/* --------------------------------- init ---------------------------------- */

function consumeAddParam() {
  const params = new URLSearchParams(location.search);
  const url = (params.get('add') || '').trim();
  if (!url) return;
  params.delete('add');
  const query = params.toString();
  try {
    history.replaceState(null, '', location.pathname + (query ? `?${query}` : '') + location.hash);
  } catch {
    /* ignore */
  }
  if (!/^https?:\/\//i.test(url)) {
    showToast('书签只支持 http(s) 网页');
    return;
  }
  $('#urlInput').value = url;
  setTimeout(() => importUrl(url), 350);
}

function init() {
  applySettings();
  bindEvents();
  populateVoices();
  if (synth) {
    synth.onvoiceschanged = populateVoices;
    setTimeout(populateVoices, 600);
  }
  refreshFonts().catch(() => {});
  connectLibraryEvents();
  flushPendingProgress().catch(() => {});
  setInterval(() => {
    flushPendingProgress().catch(() => {});
  }, 45000);
  setInterval(() => {
    refreshShelfLive().catch(() => {});
  }, 5000);
  setInterval(applyAutoTheme, 10 * 60 * 1000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') applyAutoTheme();
  });
  route();
  consumeAddParam();
}

window.Shiye = {
  state,
  api,
  $,
  $$,
  el,
  showToast,
  showConfirm,
  showShelf,
  openBook,
  loadChapter,
  goChapter,
  rememberReturnPoint,
  restoreReturnPoint,
  restoreProgress,
  visibleBlockIndex,
  blockAnchor,
  scrollToBlock,
  revealElement,
  goToPage,
  setReaderMode,
  currentRatio,
  saveProgressNow,
  saveProgressDebounced,
  refreshLibrary,
  renderShelf,
  closeDrawers,
  closeModal,
  openTextImport,
  openDrawer,
  waitForRendered,
  showReturnChip,
  hideReturnChip,
  startAutoScroll,
  stopAutoScroll,
  toggleAutoScroll,
  startTts,
  stopTts,
  getBook: () => state.book,
};

init();

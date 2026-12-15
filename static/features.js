'use strict';

/* ==========================================================================
   拾页 v2 - 拾页本 / 阅读氛围 / 阅读足迹 / 诊断 / 手机阅读
   ========================================================================== */

(() => {
  const S = window.Shiye;
  if (!S) return;
  const { state, api, $, $$, el, showToast, showConfirm } = S;

  const HIGHLIGHT_COLORS = ['yellow', 'green', 'blue', 'pink'];
  const QUOTE_THEMES = {
    yellow: { a: '#f8f0e0', b: '#e7d3b0', ink: '#33291f', accent: '#9c3f2f' },
    green: { a: '#eef4e8', b: '#d1e0c6', ink: '#283325', accent: '#5c7a4e' },
    blue: { a: '#eaf1f8', b: '#cddfee', ink: '#26313b', accent: '#4f7fb5' },
    pink: { a: '#f9edf0', b: '#ecd3db', ink: '#3a2a30', accent: '#b85c7d' },
  };

  const F = {
    cache: new Map(),
    allAnnotations: [],
    scope: 'all',
    pending: null,
    color: 'yellow',
    quote: null,
    focus: (() => {
      try {
        return localStorage.getItem('shiye.focus') === '1';
      } catch {
        return false;
      }
    })(),
    ambient: 'off',
    ambientVolume: (() => {
      try {
        const value = parseInt(localStorage.getItem('shiye.ambientVolume') || '35', 10);
        return Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 35;
      } catch {
        return 35;
      }
    })(),
    audio: null,
    sleepMinutes: 0,
    sleepUntil: 0,
    sleepTimer: null,
    stats: null,
    statsDirty: false,
    goal: (() => {
      try {
        const value = parseInt(localStorage.getItem('shiye.goal') || '0', 10);
        return [0, 15, 30, 60].includes(value) ? value : 0;
      } catch {
        return 0;
      }
    })(),
    inbox: { items: [], feeds: [], tab: 'later', entriesFeedId: '', entries: [], entriesTitle: '' },
    remote: { link: '', lastSync: 0, running: false, jobTimer: 0 },
    lanUrls: [],
    notebookToken: 0,
    annotationToken: 0,
    focusRaf: 0,
  };

  /* ---------------------------- annotations ----------------------------- */

  function chapterElement() {
    return $('#chapter');
  }

  function blockOf(node) {
    const article = chapterElement();
    let element = node && node.nodeType === 1 ? node : node && node.parentElement;
    while (element && element.parentElement !== article) {
      element = element.parentElement;
    }
    return element && element.parentElement === article ? element : null;
  }

  function offsetIn(block, node, offset) {
    try {
      const range = document.createRange();
      range.selectNodeContents(block);
      range.setEnd(node, offset);
      return range.toString().length;
    } catch {
      return 0;
    }
  }

  function rangeFromOffsets(block, start, end) {
    const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    let total = 0;
    let startNode = null;
    let startOffset = 0;
    let endNode = null;
    let endOffset = 0;
    let node = walker.nextNode();
    while (node) {
      const length = node.nodeValue.length;
      if (startNode === null && total + length >= start) {
        startNode = node;
        startOffset = Math.max(0, start - total);
      }
      if (endNode === null && total + length >= end) {
        endNode = node;
        endOffset = Math.max(0, end - total);
        break;
      }
      total += length;
      node = walker.nextNode();
    }
    if (!startNode || !endNode) return null;
    try {
      const range = document.createRange();
      range.setStart(startNode, Math.min(startOffset, startNode.nodeValue.length));
      range.setEnd(endNode, Math.min(endOffset, endNode.nodeValue.length));
      return range;
    } catch {
      return null;
    }
  }

  function readSelection() {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
      return { error: '先选中一段文字' };
    }
    const text = selection.toString().trim();
    if (!text) return { error: '先选中一段文字' };
    const range = selection.getRangeAt(0);
    const startBlock = blockOf(range.startContainer);
    const endBlock = blockOf(range.endContainer);
    if (!startBlock || !endBlock) return { error: '没有找到正文位置' };
    if (startBlock !== endBlock) return { error: '请在同一段文字内选择' };
    const start = offsetIn(startBlock, range.startContainer, range.startOffset);
    const end = offsetIn(startBlock, range.endContainer, range.endOffset);
    if (end <= start) return { error: '选择范围太小' };
    const article = chapterElement();
    return {
      bookId: state.book.id,
      chapter: state.chapter,
      block: Array.from(article.children).indexOf(startBlock),
      start,
      end,
      text,
    };
  }

  async function annotationsFor(bookId, force = false) {
    if (!force && F.cache.has(bookId)) return F.cache.get(bookId);
    const data = await api(`/api/book/${bookId}/annotations`);
    const list = data.annotations || [];
    F.cache.set(bookId, list);
    return list;
  }

  function clearAnnotationHighlights() {
    if (!window.CSS || !CSS.highlights) return;
    HIGHLIGHT_COLORS.forEach((color) => CSS.highlights.delete(`annot-${color}`));
  }

  function paintAnnotations() {
    if (!window.CSS || !CSS.highlights || typeof Highlight === 'undefined') return;
    clearAnnotationHighlights();
    const book = state.book;
    if (!book) return;
    const list = F.cache.get(book.id) || [];
    const article = chapterElement();
    const groups = { yellow: [], green: [], blue: [], pink: [] };
    list.forEach((annotation) => {
      if (Number(annotation.chapter) !== state.chapter) return;
      const block = article.children[Number(annotation.block) || 0];
      if (!block) return;
      const range = rangeFromOffsets(
        block,
        Number(annotation.start) || 0,
        Number(annotation.end) || 0
      );
      if (!range) return;
      const color = groups[annotation.color] ? annotation.color : 'yellow';
      groups[color].push(range);
    });
    HIGHLIGHT_COLORS.forEach((color) => {
      if (!groups[color].length) return;
      try {
        CSS.highlights.set(`annot-${color}`, new Highlight(...groups[color]));
      } catch {
        /* ignore */
      }
    });
  }

  function openHighlight() {
    if (!state.book) {
      showToast('打开一本书再摘录');
      return;
    }
    const info = readSelection();
    if (info.error) {
      showToast(info.error);
      return;
    }
    F.pending = info;
    F.color = 'yellow';
    $('#annotationQuote').textContent = info.text;
    $('#annotationNote').value = '';
    $$('#annotationColors button').forEach((button) => {
      button.classList.toggle('active', button.dataset.color === 'yellow');
    });
    $('#annotationModal').hidden = false;
    setTimeout(() => $('#annotationNote').focus(), 60);
  }

  function setHighlightColor(color) {
    F.color = color;
    $$('#annotationColors button').forEach((button) => {
      button.classList.toggle('active', button.dataset.color === color);
    });
  }

  async function saveHighlight() {
    if (!F.pending) return;
    const button = $('#saveAnnotation');
    button.disabled = true;
    button.textContent = '保存中…';
    try {
      const data = await api(`/api/book/${F.pending.bookId}/annotations`, {
        method: 'POST',
        body: JSON.stringify({
          chapter: F.pending.chapter,
          block: F.pending.block,
          start: F.pending.start,
          end: F.pending.end,
          text: F.pending.text,
          note: $('#annotationNote').value.trim(),
          color: F.color,
        }),
      });
      const annotation = data.annotation;
      const list = F.cache.get(F.pending.bookId) || [];
      list.push(annotation);
      F.cache.set(F.pending.bookId, list);
      F.pending = null;
      $('#annotationModal').hidden = true;
      const selection = window.getSelection();
      if (selection) selection.removeAllRanges();
      paintAnnotations();
      bumpAnnotationCount(1);
      showToast('已加入拾页本');
    } catch (error) {
      showToast(error.message);
    } finally {
      button.disabled = false;
      button.textContent = '保存';
    }
  }

  function bumpAnnotationCount(delta) {
    if (F.stats) {
      F.stats.annotationCount = Math.max(0, (F.stats.annotationCount || 0) + delta);
      renderStats();
    }
    const count = $('#notebookCount');
    if (count && F.stats) {
      count.textContent = F.stats.annotationCount ? String(F.stats.annotationCount) : '';
    }
  }

  /* ------------------------------ notebook ------------------------------- */

  async function openNotebook() {
    try {
      const data = await api('/api/annotations');
      F.allAnnotations = data.annotations || [];
      const grouped = new Map();
      F.allAnnotations.forEach((annotation) => {
        const bookId = annotation.bookId;
        if (!grouped.has(bookId)) grouped.set(bookId, []);
        grouped.get(bookId).push(annotation);
      });
      F.cache = grouped;
      if (state.book && !F.cache.has(state.book.id)) F.cache.set(state.book.id, []);
      F.scope = $('#readerView').hidden ? 'all' : 'book';
      $$('#notebookSeg button').forEach((button) => {
        button.classList.toggle('active', button.dataset.scope === F.scope);
      });
      renderNotebook();
      S.openDrawer('notebookDrawer');
    } catch (error) {
      showToast(error.message);
    }
  }

  function notebookItems() {
    if (F.scope === 'book' && state.book) {
      return F.allAnnotations.filter((item) => item.bookId === state.book.id);
    }
    return F.allAnnotations;
  }

  function annotationDate(annotation) {
    return (annotation.createdAt || '').slice(0, 10);
  }

  function renderNotebook() {
    const list = $('#notebookList');
    while (list.firstChild) list.removeChild(list.firstChild);
    const items = notebookItems();
    if (!items.length) {
      list.append(
        el(
          'p',
          'note-empty',
          F.scope === 'book'
            ? '这本书还没有摘录。选中一段文字，点「高亮」就会出现在这里。'
            : '拾页本还是空的。读的时候选中文字，点「高亮」收藏它。'
        )
      );
      return;
    }
    items.forEach((annotation) => {
      const item = el('article', 'note-item');
      item.dataset.color = annotation.color || 'yellow';
      item.append(el('p', 'note-text', annotation.text));
      if (annotation.note) item.append(el('p', 'note-note', annotation.note));
      const chapterTitle =
        annotation.chapterTitle ||
        (state.book && state.book.id === annotation.bookId
          ? (state.book.chapters[annotation.chapter] || {}).title
          : '');
      const meta = el(
        'div',
        'note-meta',
        [
          annotation.bookTitle || '',
          chapterTitle || `第 ${Number(annotation.chapter) + 1} 章`,
          annotationDate(annotation),
        ]
          .filter(Boolean)
          .join(' · ')
      );
      item.append(meta);
      const actions = el('div', 'note-actions');
      const jump = el('button', '', '跳转');
      jump.type = 'button';
      jump.addEventListener('click', () => jumpToAnnotation(annotation));
      const quote = el('button', '', '金句卡');
      quote.type = 'button';
      quote.addEventListener('click', () => openQuote(annotation));
      const remove = el('button', '', '删除');
      remove.type = 'button';
      remove.addEventListener('click', () => deleteAnnotation(annotation));
      actions.append(jump, quote, remove);
      item.append(actions);
      list.append(item);
    });
  }

  async function jumpToAnnotation(annotation) {
    S.rememberReturnPoint();
    S.closeDrawers();
    const bookId = annotation.bookId;
    const chapter = Number(annotation.chapter) || 0;
    if ($('#readerView').hidden || !state.book || state.book.id !== bookId) {
      location.hash = `#/book/${bookId}/${chapter}`;
      await S.waitForRendered(bookId, chapter);
    } else if (state.chapter !== chapter) {
      await S.loadChapter(chapter, { ratio: 0, save: false });
    }
    await new Promise((resolve) => setTimeout(resolve, 120));
    if (scrollToAnnotation(annotation)) {
      S.showReturnChip();
      S.saveProgressDebounced();
    } else {
      showToast('这段文字的位置找不到了，可能内容已变化');
    }
  }

  function scrollToAnnotation(annotation) {
    const article = chapterElement();
    const blockIndex = Number(annotation.block) || 0;
    const block = article.children[blockIndex];
    if (!block) return false;
    const range = rangeFromOffsets(
      block,
      Number(annotation.start) || 0,
      Number(annotation.end) || 0
    );
    if (S.scrollToBlock) {
      S.scrollToBlock(blockIndex, '', { save: false });
      return true;
    }
    if (!range) {
      block.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return true;
    }
    const area = $('#scrollArea');
    const rect = range.getBoundingClientRect();
    const areaRect = area.getBoundingClientRect();
    area.scrollTop += rect.top - areaRect.top - area.clientHeight * 0.32;
    return true;
  }

  async function deleteAnnotation(annotation) {
    if (!window.confirm('从拾页本删除这条摘录？')) return;
    try {
      await api(
        `/api/book/${annotation.bookId}/annotations/${annotation.id}`,
        { method: 'DELETE' }
      );
      F.allAnnotations = F.allAnnotations.filter((item) => item.id !== annotation.id);
      const list = F.cache.get(annotation.bookId);
      if (list) {
        F.cache.set(
          annotation.bookId,
          list.filter((item) => item.id !== annotation.id)
        );
      }
      paintAnnotations();
      renderNotebook();
      bumpAnnotationCount(-1);
      showToast('已删除');
    } catch (error) {
      showToast(error.message);
    }
  }

  function exportNotebook() {
    const items = notebookItems();
    if (!items.length) {
      showToast('拾页本里还没有内容');
      return;
    }
    const lines = ['# 拾页本', ''];
    items.forEach((annotation) => {
      lines.push(`## ${annotation.bookTitle || ''} · 第 ${Number(annotation.chapter) + 1} 章`);
      lines.push('');
      lines.push(
        annotation.text
          .split('\n')
          .map((line) => `> ${line}`)
          .join('\n')
      );
      if (annotation.note) {
        lines.push('');
        lines.push(`**笔记：** ${annotation.note}`);
      }
      lines.push('');
      lines.push(`<small>${annotationDate(annotation)}</small>`);
      lines.push('');
      lines.push('---');
      lines.push('');
    });
    const blob = new Blob(['\ufeff' + lines.join('\n')], {
      type: 'text/markdown;charset=utf-8',
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `拾页本-${new Date().toISOString().slice(0, 10)}.md`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  /* ----------------------------- quote card ------------------------------ */

  function wrapCanvasText(ctx, text, maxWidth) {
    const lines = [];
    text.split('\n').forEach((paragraph) => {
      if (!paragraph) {
        lines.push('');
        return;
      }
      let line = '';
      for (const character of paragraph) {
        const test = line + character;
        if (line && ctx.measureText(test).width > maxWidth) {
          lines.push(line);
          line = character;
        } else {
          line = test;
        }
      }
      if (line) lines.push(line);
    });
    return lines;
  }

  function openQuote(annotation) {
    F.quote = annotation;
    drawQuote(annotation);
    $('#quoteModal').hidden = false;
  }

  function drawQuote(annotation) {
    const canvas = $('#quoteCanvas');
    const ctx = canvas.getContext('2d');
    const width = canvas.width;
    const height = canvas.height;
    const theme = QUOTE_THEMES[annotation.color] || QUOTE_THEMES.yellow;

    const gradient = ctx.createLinearGradient(0, 0, width, height);
    gradient.addColorStop(0, theme.a);
    gradient.addColorStop(1, theme.b);
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, width, height);

    ctx.strokeStyle = 'rgba(0,0,0,0.12)';
    ctx.lineWidth = 2;
    ctx.strokeRect(54, 54, width - 108, height - 108);

    ctx.fillStyle = theme.accent;
    ctx.font = '600 24px "Microsoft YaHei", "PingFang SC", sans-serif';
    ctx.fillText('拾 页 · 摘 录', 90, 120);

    ctx.fillStyle = theme.ink;
    ctx.font = '600 34px "Songti SC", "STSong", SimSun, serif';
    const titleLines = wrapCanvasText(ctx, annotation.bookTitle || '未命名', width - 200);
    let y = 190;
    titleLines.slice(0, 2).forEach((line) => {
      ctx.fillText(line, 90, y);
      y += 44;
    });

    y += 22;
    ctx.strokeStyle = theme.accent;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(90, y);
    ctx.lineTo(190, y);
    ctx.stroke();
    y += 60;

    const text = annotation.text || '';
    const fontSize = text.length <= 60 ? 46 : text.length <= 120 ? 38 : text.length <= 220 ? 32 : 27;
    const lineHeight = Math.round(fontSize * 1.62);
    ctx.fillStyle = theme.ink;
    ctx.font = `500 ${fontSize}px "Songti SC", "STSong", SimSun, serif`;
    const maxQuoteHeight = annotation.note ? height - 520 : height - 360;
    let lines = wrapCanvasText(ctx, text, width - 200);
    const maxLines = Math.max(1, Math.floor(maxQuoteHeight / lineHeight));
    if (lines.length > maxLines) {
      lines = lines.slice(0, maxLines);
      lines[maxLines - 1] = lines[maxLines - 1].slice(0, -1) + '…';
    }
    lines.forEach((line) => {
      ctx.fillText(line, 90, y);
      y += lineHeight;
    });

    if (annotation.note) {
      y += 34;
      ctx.fillStyle = 'rgba(0,0,0,0.58)';
      ctx.font = '400 24px "Microsoft YaHei", "PingFang SC", sans-serif';
      const noteLines = wrapCanvasText(ctx, `笔记：${annotation.note}`, width - 200).slice(0, 4);
      noteLines.forEach((line) => {
        ctx.fillText(line, 90, y);
        y += 38;
      });
    }

    ctx.fillStyle = 'rgba(0,0,0,0.45)';
    ctx.font = '400 22px "Microsoft YaHei", "PingFang SC", sans-serif';
    const date = annotationDate(annotation);
    ctx.fillText(`${date} · 第 ${Number(annotation.chapter) + 1} 章`, 90, height - 120);
    ctx.textAlign = 'right';
    ctx.fillStyle = theme.accent;
    ctx.font = '600 22px "Microsoft YaHei", "PingFang SC", sans-serif';
    ctx.fillText('SHIYE', width - 90, height - 120);
    ctx.textAlign = 'left';
  }

  function downloadQuote() {
    const canvas = $('#quoteCanvas');
    canvas.toBlob((blob) => {
      if (!blob) {
        showToast('导出失败');
        return;
      }
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `拾页摘录-${new Date().toISOString().slice(0, 10)}.png`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    }, 'image/png');
  }

  /* ------------------------------- stats -------------------------------- */

  function minutesText(seconds) {
    const value = Number(seconds) || 0;
    if (value <= 0) return '0';
    const minutes = Math.floor(value / 60);
    return minutes > 0 ? String(minutes) : '<1';
  }

  function renderGoal(stats) {
    const line = $('#goalLine');
    const fill = $('#goalFill');
    const label = $('#goalLabel');
    if (!line || !fill || !label) return;
    if (!F.goal) {
      line.hidden = true;
      return;
    }
    line.hidden = false;
    const today = stats.todaySeconds || 0;
    const ratio = Math.min(1, today / (F.goal * 60));
    fill.style.width = `${Math.round(ratio * 100)}%`;
    const done = today >= F.goal * 60;
    line.classList.toggle('done', done);
    label.textContent = done
      ? `今日目标完成 · ${minutesText(today)} / ${F.goal} 分钟`
      : `今日 ${minutesText(today)} / ${F.goal} 分钟`;
  }

  function setGoal(minutes) {
    F.goal = [0, 15, 30, 60].includes(minutes) ? minutes : 0;
    try {
      localStorage.setItem('shiye.goal', String(F.goal));
    } catch {
      /* ignore */
    }
    $$('#goalSeg button').forEach((button) => {
      button.classList.toggle('active', Number(button.dataset.goal) === F.goal);
    });
    if (F.stats) renderStats();
    showToast(F.goal ? `每日目标：${F.goal} 分钟` : '已取消每日目标', 1500);
  }

  async function loadStats() {
    try {
      F.stats = await api('/api/stats');
      F.statsDirty = false;
      renderStats();
    } catch {
      /* keep the shelf usable even if stats fail */
    }
  }

  async function refreshStats() {
    await loadStats();
  }

  function renderStats() {
    const stats = F.stats;
    const strip = $('#statsStrip');
    if (!strip) return;
    if (!stats || !stats.bookCount) {
      strip.hidden = true;
      return;
    }
    strip.hidden = false;
    $('#statToday').textContent = minutesText(stats.todaySeconds);
    $('#statStreak').textContent = String(stats.streak || 0);
    $('#statWeek').textContent = minutesText(stats.weekSeconds);
    const bars = $('#statBars');
    while (bars.firstChild) bars.removeChild(bars.firstChild);
    const days = stats.month || stats.days || [];
    const max = Math.max(1, ...days.map((day) => day.seconds || 0));
    const today = new Date();
    const todayKey = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
    days.forEach((day) => {
      const cell = document.createElement('span');
      const level = Math.max(0, Math.min(1, (day.seconds || 0) / max));
      cell.style.setProperty('--level', level.toFixed(3));
      cell.classList.toggle('today', day.date === todayKey);
      cell.title = `${day.date} · ${minutesText(day.seconds)} 分钟`;
      bars.append(cell);
    });
    renderGoal(stats);
    const hours = Math.floor((stats.totalSeconds || 0) / 3600);
    $('#statNote').textContent = `累计 ${hours} 小时 · ${stats.bookCount} 本书 · ${stats.annotationCount || 0} 条摘录`;
    const count = $('#notebookCount');
    if (count) count.textContent = stats.annotationCount ? String(stats.annotationCount) : '';
  }

  async function heartbeat() {
    if (document.visibilityState !== 'visible') return;
    if ($('#readerView').hidden) return;
    const book = state.book;
    if (!book || state.chapter < 0) return;
    try {
      await fetch('/api/stats/heartbeat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bookId: book.id, seconds: 30 }),
      });
      F.statsDirty = true;
    } catch {
      /* ignore */
    }
  }

  /* ------------------------------- focus -------------------------------- */

  function updateFocus() {
    if (!F.focus || $('#readerView').hidden) return;
    const children = Array.from(chapterElement().children);
    children.forEach((child) => child.classList.remove('focus-current'));
    const index = S.visibleBlockIndex();
    if (children[index]) children[index].classList.add('focus-current');
  }

  function applyFocus(enabled) {
    F.focus = Boolean(enabled);
    try {
      localStorage.setItem('shiye.focus', F.focus ? '1' : '0');
    } catch {
      /* ignore */
    }
    $('#readerView').classList.toggle('focus-mode', F.focus);
    $('#focusToggle').checked = F.focus;
    if (F.focus) updateFocus();
    else {
      $$('#chapter .focus-current').forEach((node) => node.classList.remove('focus-current'));
    }
    updateSceneFab();
  }

  /* ------------------------------ ambient ------------------------------- */

  function noiseBuffer(ctx) {
    const buffer = ctx.createBuffer(1, ctx.sampleRate * 2, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    let last = 0;
    for (let index = 0; index < data.length; index += 1) {
      const white = Math.random() * 2 - 1;
      last = (last + 0.02 * white) / 1.02;
      data[index] = last * 3.2;
    }
    return buffer;
  }

  function ensureAudio() {
    if (!F.audio) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return null;
      const ctx = new Ctx();
      const master = ctx.createGain();
      master.gain.value = (F.ambientVolume / 100) * 0.6;
      master.connect(ctx.destination);
      F.audio = { ctx, master, nodes: [], crackle: null, noise: null };
    }
    if (F.audio.ctx.state === 'suspended') F.audio.ctx.resume();
    return F.audio;
  }

  function cleanupAmbient() {
    const audio = F.audio;
    if (!audio) return;
    if (audio.crackle) {
      clearInterval(audio.crackle);
      audio.crackle = null;
    }
    audio.nodes.forEach((node) => {
      try {
        if (node.stop) node.stop();
      } catch {
        /* ignore */
      }
      try {
        node.disconnect();
      } catch {
        /* ignore */
      }
    });
    audio.nodes = [];
  }

  function startAmbient(kind) {
    F.ambient = kind;
    $$('#ambientSeg button').forEach((button) => {
      button.classList.toggle('active', button.dataset.sound === kind);
    });
    cleanupAmbient();
    updateSceneFab();
    if (kind === 'off') return;
    const audio = ensureAudio();
    if (!audio) {
      F.ambient = 'off';
      $$('#ambientSeg button').forEach((button) => {
        button.classList.toggle('active', button.dataset.sound === 'off');
      });
      showToast('这个浏览器不支持环境声');
      updateSceneFab();
      return;
    }
    const { ctx, master } = audio;
    if (!audio.noise) audio.noise = noiseBuffer(ctx);
    const source = ctx.createBufferSource();
    source.buffer = audio.noise;
    source.loop = true;
    const gain = ctx.createGain();
    let node = source;

    if (kind === 'rain') {
      const high = ctx.createBiquadFilter();
      high.type = 'highpass';
      high.frequency.value = 420;
      const low = ctx.createBiquadFilter();
      low.type = 'lowpass';
      low.frequency.value = 6800;
      gain.gain.value = 0.26;
      node.connect(high);
      high.connect(low);
      low.connect(gain);
    } else if (kind === 'fire') {
      const low = ctx.createBiquadFilter();
      low.type = 'lowpass';
      low.frequency.value = 900;
      gain.gain.value = 0.2;
      node.connect(low);
      low.connect(gain);
      audio.crackle = setInterval(() => {
        if (F.ambient !== 'fire') return;
        const crackle = ctx.createBufferSource();
        crackle.buffer = audio.noise;
        const high = ctx.createBiquadFilter();
        high.type = 'highpass';
        high.frequency.value = 1600 + Math.random() * 1800;
        const envelope = ctx.createGain();
        const now = ctx.currentTime;
        envelope.gain.setValueAtTime(0.0001, now);
        envelope.gain.exponentialRampToValueAtTime(0.035 + Math.random() * 0.05, now + 0.005);
        envelope.gain.exponentialRampToValueAtTime(0.0001, now + 0.05 + Math.random() * 0.06);
        crackle.connect(high);
        high.connect(envelope);
        envelope.connect(master);
        crackle.start(now, Math.random() * 1.5, 0.12);
      }, 520);
    } else {
      const band = ctx.createBiquadFilter();
      band.type = 'bandpass';
      band.frequency.value = 380;
      band.Q.value = 0.6;
      gain.gain.value = 0.22;
      const lfo = ctx.createOscillator();
      lfo.frequency.value = 0.07;
      const lfoGain = ctx.createGain();
      lfoGain.gain.value = 0.13;
      lfo.connect(lfoGain);
      lfoGain.connect(gain.gain);
      lfo.start();
      audio.nodes.push(lfo, lfoGain);
      node.connect(band);
      band.connect(gain);
    }

    gain.connect(master);
    source.start();
    audio.nodes.push(source, gain, node);
  }

  function stopAmbient() {
    F.ambient = 'off';
    cleanupAmbient();
    $$('#ambientSeg button').forEach((button) => {
      button.classList.toggle('active', button.dataset.sound === 'off');
    });
    updateSceneFab();
  }

  /* ------------------------------- sleep -------------------------------- */

  function updateSleepHint() {
    const hint = $('#sleepHint');
    if (!hint) return;
    if (!F.sleepUntil) {
      hint.textContent = '到点会停止自动滚动、朗读和环境声。';
      return;
    }
    const left = Math.max(0, F.sleepUntil - Date.now());
    const minutes = Math.floor(left / 60000);
    const seconds = Math.floor((left % 60000) / 1000);
    hint.textContent = `还有 ${minutes}:${String(seconds).padStart(2, '0')} · 到点自动停止`;
  }

  function clearSleep() {
    if (F.sleepTimer) clearInterval(F.sleepTimer);
    F.sleepTimer = null;
    F.sleepUntil = 0;
    F.sleepMinutes = 0;
    $$('#sleepSeg button').forEach((button) => {
      button.classList.toggle('active', button.dataset.min === '0');
    });
    updateSleepHint();
    updateSceneFab();
  }

  function setSleep(minutes) {
    clearSleep();
    F.sleepMinutes = minutes;
    if (!minutes) return;
    F.sleepUntil = Date.now() + minutes * 60000;
    $$('#sleepSeg button').forEach((button) => {
      button.classList.toggle('active', Number(button.dataset.min) === minutes);
    });
    F.sleepTimer = setInterval(() => {
      if (!F.sleepUntil) return;
      if (Date.now() >= F.sleepUntil) {
        clearSleep();
        S.stopAutoScroll();
        S.stopTts();
        stopAmbient();
        showToast('定时结束，晚安');
        return;
      }
      updateSleepHint();
    }, 1000);
    updateSleepHint();
    updateSceneFab();
  }

  function updateSceneFab() {
    const button = $('#sceneBtn');
    if (!button) return;
    button.classList.toggle(
      'active',
      F.focus || F.ambient !== 'off' || Boolean(F.sleepUntil)
    );
  }

  function openSceneDrawer() {
    S.closeDrawers();
    const drawer = $('#sceneDrawer');
    drawer.classList.add('open');
    drawer.setAttribute('aria-hidden', 'false');
    $('#scrim').hidden = false;
    $('#focusToggle').checked = F.focus;
    $('#ambientVolume').value = F.ambientVolume;
    $('#sceneAutoBtn').textContent = state.auto.active ? '暂停自动滚动' : '开始自动滚动';
    updateSleepHint();
  }

  /* ----------------------------- diagnostics ----------------------------- */

  async function openDiagnostics() {
    try {
      const data = await api('/api/diagnostics');
      const mb = ((data.dataBytes || 0) / 1048576).toFixed(1);
      $('#diagnosticsSummary').innerHTML =
        `版本 <strong>${data.version}</strong> · Python ${data.python}<br>` +
        `端口 ${data.port} · 手机访问 ${data.lan ? '已开启' : '未开启'}<br>` +
        `书架 ${data.books} 本 · 摘录 ${data.annotations} 条 · 数据 ${mb} MB<br>` +
        `今日阅读 ${minutesText(data.stats.todaySeconds)} 分钟 · 连续 ${data.stats.streak} 天`;
      $('#diagnosticsLog').textContent = (data.log || []).join('\n') || '暂无日志';
      $('#diagnosticsModal').hidden = false;
    } catch (error) {
      showToast(error.message);
    }
  }

  /* -------------------------------- LAN --------------------------------- */

  function lanLabel(url) {
    if (/\/\/100\./.test(url)) return 'Tailscale · 在外面用';
    if (/\/\/(?:192\.168|10\.|172\.(?:1[6-9]|2\d|3[01])\.)/.test(url)) {
      return '同一 Wi-Fi · 在家用';
    }
    if (/\/\/26\./.test(url)) return 'Radmin VPN · 其他网络';
    return '其他网络';
  }

  async function copyText(value, message = '链接已复制') {
    try {
      await navigator.clipboard.writeText(value);
      showToast(message);
    } catch {
      showToast('复制失败，请手动选中链接');
    }
  }

  function lanToggles() {
    return ['#lanToggle', '#lanToggleShelf'].map((id) => $(id)).filter(Boolean);
  }

  function lanBoxes() {
    return ['#lanInfo', '#lanInfoShelf'].map((id) => $(id)).filter(Boolean);
  }

  function lanCopyButtons() {
    return ['#copyLanBtn', '#copyLanBtnShelf'].map((id) => $(id)).filter(Boolean);
  }

  function fillLanBox(box) {
    while (box.firstChild) box.removeChild(box.firstChild);
    const hint = el('p', '', '已开启。按手机所在网络选择对应链接：');
    box.append(hint);
    F.lanUrls.forEach((url) => {
      const group = el('div', 'lan-link-group');
      const head = el('div', 'lan-link-head');
      head.append(el('span', 'lan-link-label', lanLabel(url)));
      const copy = el('button', 'lan-copy-one', '复制');
      copy.type = 'button';
      copy.addEventListener('click', () => copyText(url));
      head.append(copy);
      group.append(head);
      const link = document.createElement('a');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = url;
      group.append(link);
      box.append(group);
    });
  }

  function renderLanInfo(data) {
    const boxes = lanBoxes();
    if (!boxes.length) return;
    const enabled = Boolean(data && data.enabled);
    lanToggles().forEach((toggle) => {
      toggle.checked = enabled;
    });
    boxes.forEach((box) => {
      while (box.firstChild) box.removeChild(box.firstChild);
      if (!enabled) {
        box.textContent =
          '已关闭，只有这台电脑能打开。打开后，手机在同一 Wi-Fi 或登录同一 Tailscale 网络即可访问。';
      }
    });
    if (!enabled) {
      F.lanUrls = [];
      lanCopyButtons().forEach((button) => {
        button.hidden = true;
      });
      return;
    }
    F.lanUrls = data.urls || [];
    boxes.forEach(fillLanBox);
    const hasTailscale = F.lanUrls.some((url) => /\/\/100\./.test(url));
    lanCopyButtons().forEach((button) => {
      button.hidden = !F.lanUrls.length;
      button.textContent = hasTailscale ? '复制 Tailscale 链接' : '复制手机链接';
    });
  }

  async function loadLanInfo() {
    const boxes = lanBoxes();
    if (!boxes.length) return;
    try {
      const data = await api('/api/lan');
      renderLanInfo(data);
    } catch {
      lanToggles().forEach((toggle) => {
        toggle.checked = false;
      });
      boxes.forEach((box) => {
        box.textContent = '暂时无法读取手机访问信息。';
      });
    }
  }

  async function setLanEnabled(enabled) {
    const toggles = lanToggles();
    const boxes = lanBoxes();
    toggles.forEach((toggle) => {
      toggle.disabled = true;
    });
    boxes.forEach((box) => {
      box.textContent = enabled ? '正在开启手机访问…' : '正在关闭手机访问…';
    });
    try {
      const data = await api('/api/lan', {
        method: 'POST',
        body: JSON.stringify({ enabled: Boolean(enabled) })
      });
      renderLanInfo(data);
      showToast(enabled ? '手机访问已开启' : '手机访问已关闭');
    } catch (error) {
      toggles.forEach((toggle) => {
        toggle.checked = !enabled;
      });
      showToast(error.message);
      await loadLanInfo();
    } finally {
      toggles.forEach((toggle) => {
        toggle.disabled = false;
      });
    }
  }

  async function copyLanUrl() {
    if (!F.lanUrls.length) return;
    const remote = F.lanUrls.find((url) => /\/\/100\./.test(url)) || F.lanUrls[0];
    await copyText(remote);
  }

  function openLanModal() {
    const modal = $('#lanModal');
    if (!modal) return;
    modal.hidden = false;
    loadLanInfo();
  }

  function openBackupModal() {
    const modal = $('#backupModal');
    if (!modal) return;
    modal.hidden = false;
    const status = $('#backupStatus');
    if (status) status.textContent = '';
  }

  function downloadBackup() {
    const status = $('#backupStatus');
    if (status) status.textContent = '正在准备完整备份，文件较大时请稍等…';
    const link = document.createElement('a');
    link.href = '/api/backup';
    link.download = '';
    document.body.append(link);
    link.click();
    link.remove();
  }

  async function restoreBackupFile(file) {
    if (!file) return;
    const status = $('#backupStatus');
    const ok = await showConfirm({
      title: '恢复这个备份？',
      message: '当前书架、图片、摘录和进度会被备份中的内容覆盖。恢复期间请不要关闭阅读器。',
      okText: '覆盖恢复',
    });
    if (!ok) return;
    if (status) status.textContent = '正在上传并恢复，请稍等…';
    try {
      const res = await fetch('/api/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/zip' },
        body: file,
      });
      let data = null;
      try {
        data = await res.json();
      } catch {
        data = null;
      }
      if (!res.ok) {
        throw new Error((data && data.error) || `恢复失败（${res.status}）`);
      }
      if (status) {
        status.textContent = `恢复完成：${data.books || 0} 本书。正在刷新…`;
      }
      setTimeout(() => location.reload(), 900);
    } catch (error) {
      if (status) status.textContent = `恢复失败：${error.message}`;
      showToast(error.message);
    }
  }

  /* --------------------------- inbox / feeds ----------------------------- */

  function hostOf(url) {
    try {
      return new URL(url).hostname.replace(/^www\./, '');
    } catch {
      return url || '';
    }
  }

  function shortDate(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return `${date.getMonth() + 1} 月 ${date.getDate()} 日`;
  }

  function updateInboxBadge() {
    const node = $('#inboxCount');
    if (!node) return;
    const count = F.inbox.items.length;
    node.textContent = count ? String(count) : '';
    node.hidden = !count;
  }

  async function loadInbox() {
    try {
      const data = await api('/api/inbox');
      F.inbox.items = Array.isArray(data.items) ? data.items : [];
      F.inbox.feeds = Array.isArray(data.feeds) ? data.feeds : [];
      updateInboxBadge();
      if (!$('#inboxModal').hidden) renderInbox();
    } catch (error) {
      if (!$('#inboxModal').hidden) showToast(error.message);
    }
  }

  function renderInbox() {
    $$('#inboxTabs button').forEach((button) => {
      button.classList.toggle('active', button.dataset.inboxTab === F.inbox.tab);
    });
    $('#inboxLaterPane').hidden = F.inbox.tab !== 'later';
    $('#inboxFeedsPane').hidden = F.inbox.tab !== 'feeds';
    renderLaterList();
    renderFeedList();
    renderFeedEntries();
  }

  function renderLaterList() {
    const list = $('#laterList');
    clearNode(list);
    if (!F.inbox.items.length) {
      list.append(el('p', 'inbox-empty', '还没有稍后读。把网址粘到上面，或用浏览器书签收进来。'));
      return;
    }
    F.inbox.items.forEach((item) => {
      const row = el('div', 'inbox-item');
      const main = el('div', 'inbox-item-main');
      main.append(el('strong', '', item.title || hostOf(item.url)));
      main.append(el('span', 'inbox-url', item.url));
      if (item.note) main.append(el('span', 'inbox-note', item.note));
      const meta = el('span', 'inbox-meta', `加入于 ${shortDate(item.addedAt) || '刚刚'}`);
      main.append(meta);
      const actions = el('div', 'inbox-item-actions');
      const importBtn = el('button', 'btn primary', '收进书架');
      importBtn.type = 'button';
      importBtn.addEventListener('click', () => importInboxItem(item, importBtn));
      const del = el('button', 'btn ghost', '删除');
      del.type = 'button';
      del.addEventListener('click', () => removeInboxItem(item));
      actions.append(importBtn, del);
      row.append(main, actions);
      list.append(row);
    });
  }

  function renderFeedList() {
    const list = $('#feedList');
    clearNode(list);
    if (!F.inbox.feeds.length) {
      list.append(el('p', 'inbox-empty', '还没有订阅。填一个 RSS / Atom 地址试试。'));
      return;
    }
    F.inbox.feeds.forEach((feed) => {
      const row = el('div', 'inbox-item feed-item');
      const main = el('div', 'inbox-item-main');
      main.append(el('strong', '', feed.title || hostOf(feed.url)));
      main.append(el('span', 'inbox-url', feed.url));
      if (feed.lastError) {
        main.append(el('span', 'inbox-error', feed.lastError));
      } else {
        main.append(
          el('span', 'inbox-meta', feed.lastFetched ? `上次检查 ${shortDate(feed.lastFetched)}` : '还没检查过')
        );
      }
      const actions = el('div', 'inbox-item-actions');
      const open = el('button', 'btn primary', feed.id === F.inbox.entriesFeedId ? '收起更新' : '查看更新');
      open.type = 'button';
      open.addEventListener('click', () => {
        if (feed.id === F.inbox.entriesFeedId) {
          F.inbox.entriesFeedId = '';
          F.inbox.entries = [];
          renderInbox();
        } else {
          refreshFeed(feed, open);
        }
      });
      const del = el('button', 'btn ghost', '退订');
      del.type = 'button';
      del.addEventListener('click', () => removeFeed(feed));
      actions.append(open, del);
      row.append(main, actions);
      list.append(row);
    });
  }

  function renderFeedEntries() {
    const box = $('#feedEntries');
    clearNode(box);
    if (!F.inbox.entriesFeedId || !F.inbox.entries.length) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.append(el('h4', '', `${F.inbox.entriesTitle || '订阅'} · 最新文章`));
    F.inbox.entries.forEach((entry) => {
      const row = el('div', 'feed-entry');
      const main = el('div', 'feed-entry-main');
      main.append(el('strong', '', entry.title || '无标题'));
      if (entry.summary) main.append(el('p', '', entry.summary));
      const meta = [entry.published, hostOf(entry.url)].filter(Boolean).join(' · ');
      if (meta) main.append(el('span', 'inbox-meta', meta));
      const actions = el('div', 'inbox-item-actions');
      const importBtn = el('button', 'btn primary', '收进书架');
      importBtn.type = 'button';
      importBtn.addEventListener('click', () => importFeedEntry(entry, importBtn));
      const link = el('a', 'btn ghost', '打开原文');
      link.href = entry.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      actions.append(importBtn, link);
      row.append(main, actions);
      box.append(row);
    });
  }

  async function importInboxItem(item, button) {
    if (button.disabled) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = '抓取中…';
    try {
      const book = await api(`/api/inbox/${item.id}/import`, { method: 'POST' });
      F.inbox.items = F.inbox.items.filter((entry) => entry.id !== item.id);
      updateInboxBadge();
      renderInbox();
      S.refreshLibrary();
      S.openBook(book.id);
      S.closeModal('inboxModal');
      showToast(book.duplicate ? `《${book.title}》已在书架` : `已收进书架《${book.title}》`);
    } catch (error) {
      showToast(error.message);
      if (/没有提取到正文|抓不到|禁止抓取/.test(error.message)) {
        S.openTextImport(item.url);
      }
      button.disabled = false;
      button.textContent = original;
    }
  }

  async function importFeedEntry(entry, button) {
    if (button.disabled) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = '抓取中…';
    try {
      const book = await api('/api/import/url', {
        method: 'POST',
        body: JSON.stringify({ url: entry.url }),
      });
      S.refreshLibrary();
      S.openBook(book.id);
      S.closeModal('inboxModal');
      showToast(book.duplicate ? `《${book.title}》已在书架` : `已收进书架《${book.title}》`);
    } catch (error) {
      showToast(error.message);
      if (/没有提取到正文|抓不到|禁止抓取/.test(error.message)) {
        S.openTextImport(entry.url);
      }
      button.disabled = false;
      button.textContent = original;
    }
  }

  async function removeInboxItem(item) {
    try {
      await api(`/api/inbox/${item.id}`, { method: 'DELETE' });
      F.inbox.items = F.inbox.items.filter((entry) => entry.id !== item.id);
      updateInboxBadge();
      renderInbox();
      showToast('已从稍后读移除');
    } catch (error) {
      showToast(error.message);
    }
  }

  async function addInboxItem(event) {
    event.preventDefault();
    const input = $('#laterUrl');
    const url = input.value.trim();
    if (!url) {
      input.focus();
      return;
    }
    try {
      const data = await api('/api/inbox', {
        method: 'POST',
        body: JSON.stringify({ url, source: 'manual' }),
      });
      input.value = '';
      if (data.item && !data.item.duplicate) {
        F.inbox.items.unshift(data.item);
        showToast('已加入稍后读');
      } else {
        showToast('这条网址已经在稍后读里');
      }
      updateInboxBadge();
      renderInbox();
    } catch (error) {
      showToast(error.message);
    }
  }

  async function refreshFeed(feed, button) {
    if (button.disabled) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = '检查中…';
    try {
      const data = await api(`/api/feeds/${feed.id}/refresh`, { method: 'POST' });
      F.inbox.entriesFeedId = feed.id;
      F.inbox.entriesTitle = data.title || feed.title || '';
      F.inbox.entries = Array.isArray(data.entries) ? data.entries : [];
      const stored = F.inbox.feeds.find((item) => item.id === feed.id);
      if (stored) {
        stored.title = data.title || stored.title;
        stored.lastError = '';
        stored.lastFetched = new Date().toISOString();
      }
      showToast(`找到 ${F.inbox.entries.length} 篇文章`);
    } catch (error) {
      const stored = F.inbox.feeds.find((item) => item.id === feed.id);
      if (stored) stored.lastError = error.message;
      showToast(error.message);
    } finally {
      button.disabled = false;
      button.textContent = original;
      renderInbox();
    }
  }

  async function addFeed(event) {
    event.preventDefault();
    const input = $('#feedUrl');
    const url = input.value.trim();
    if (!url) {
      input.focus();
      return;
    }
    try {
      const data = await api('/api/feeds', {
        method: 'POST',
        body: JSON.stringify({ url }),
      });
      const feed = data.feed;
      input.value = '';
      if (!feed) return;
      const index = F.inbox.feeds.findIndex((item) => item.id === feed.id);
      if (index >= 0) F.inbox.feeds[index] = feed;
      else F.inbox.feeds.unshift(feed);
      renderInbox();
      if (feed.duplicate) {
        showToast('这个订阅已经加过了');
      } else {
        await refreshFeed(feed, { disabled: false, textContent: '查看更新' });
      }
    } catch (error) {
      showToast(error.message);
    }
  }

  async function removeFeed(feed) {
    const ok = await showConfirm({
      title: `退订「${feed.title || hostOf(feed.url)}」？`,
      message: '只会停止读取这个订阅，已经收进书架的文章不受影响。',
      okText: '退订',
    });
    if (!ok) return;
    try {
      await api(`/api/feeds/${feed.id}`, { method: 'DELETE' });
      F.inbox.feeds = F.inbox.feeds.filter((item) => item.id !== feed.id);
      if (F.inbox.entriesFeedId === feed.id) {
        F.inbox.entriesFeedId = '';
        F.inbox.entries = [];
      }
      renderInbox();
      showToast('已退订');
    } catch (error) {
      showToast(error.message);
    }
  }

  function bookmarkletCode() {
    const base = `${location.origin}/?add=`;
    return (
      'javascript:(()=>{window.open(' +
      JSON.stringify(base) +
      "+encodeURIComponent(location.href),'_blank')})()"
    );
  }

  function prepareBookmarklet() {
    const link = $('#bookmarkletLink');
    if (!link) return;
    const code = bookmarkletCode();
    link.setAttribute('href', code);
    link.dataset.code = code;
  }

  function openInbox() {
    const modal = $('#inboxModal');
    if (!modal) return;
    modal.hidden = false;
    prepareBookmarklet();
    renderInbox();
    loadInbox();
  }

  /* --------------------------- remote sync ------------------------------- */

  function remoteStatus(message) {
    const node = $('#remoteStatus');
    if (node) node.textContent = message;
  }

  function remoteHost(link) {
    try {
      return new URL(link).host;
    } catch {
      return link;
    }
  }

  function formatDuration(startedAt, finishedAt = 0) {
    const start = Number(startedAt) || 0;
    if (!start) return '';
    const end = Number(finishedAt) || Math.floor(Date.now() / 1000);
    const seconds = Math.max(0, end - start);
    if (seconds < 60) return `${seconds} 秒`;
    const minutes = Math.floor(seconds / 60);
    const rest = seconds % 60;
    return rest ? `${minutes} 分 ${rest} 秒` : `${minutes} 分钟`;
  }

  function setRemoteBusy(busy) {
    F.remote.running = !!busy;
    const button = $('#remoteSyncBtn');
    if (!button) return;
    button.disabled = !!busy;
    button.textContent = busy ? '同步中…' : '立即同步';
  }

  function stopRemotePoll() {
    if (F.remote.jobTimer) {
      clearTimeout(F.remote.jobTimer);
      F.remote.jobTimer = 0;
    }
  }

  function describeRemoteJob(job) {
    if (!job) return '';
    if (job.state === 'running') {
      const elapsed = formatDuration(job.startedAt);
      return `${job.message || '正在同步…'}${elapsed ? ` · 已用 ${elapsed}` : ''} · 可关闭窗口，后台会继续`;
    }
    return job.message || '';
  }

  async function pollRemoteJob() {
    stopRemotePoll();
    setRemoteBusy(true);
    try {
      const job = await api('/api/remote/sync/status');
      if (!job || job.state === 'idle') {
        setRemoteBusy(false);
        return;
      }
      if (job.state === 'running') {
        remoteStatus(describeRemoteJob(job));
        F.remote.jobTimer = setTimeout(pollRemoteJob, 1000);
        return;
      }
      setRemoteBusy(false);
      const input = $('#remoteUrl');
      if (job.state === 'done') {
        const data = job.result || {};
        if (data.link) {
          F.remote.link = data.link;
          F.remote.lastSync = Number(data.lastSync) || 0;
          if (input && !input.value.trim()) input.value = data.link;
        }
        remoteStatus(
          `同步完成（${formatDuration(job.startedAt, job.finishedAt)}）：下载/更新 ${data.pulled || 0} 本，跳过 ${data.skipped || 0} 本，` +
          `回传进度 ${data.pushedProgress || 0} 本，回传书 ${data.pushedBooks || 0} 本。`
        );
        await S.refreshLibrary();
        showToast('电脑书架已同步到本机');
      } else {
        remoteStatus(`同步失败：${job.error || '请稍后重试'}`);
      }
    } catch (error) {
      stopRemotePoll();
      setRemoteBusy(false);
      remoteStatus(`同步状态查询失败：${error.message}`);
    }
  }

  async function loadRemoteInfo() {
    try {
      const data = await api('/api/remote');
      F.remote.link = data.link || '';
      F.remote.lastSync = Number(data.lastSync) || 0;
      const input = $('#remoteUrl');
      if (input && !input.value && F.remote.link) input.value = F.remote.link;
      if (F.remote.link) {
        remoteStatus(
          F.remote.lastSync
            ? `已连接：${remoteHost(F.remote.link)} · 上次同步 ${shortDate(new Date(F.remote.lastSync * 1000).toISOString())}`
            : `已连接：${remoteHost(F.remote.link)}`
        );
      } else {
        remoteStatus('还没有连接另一台电脑。填入链接后会自动同步。');
      }
      try {
        const job = await api('/api/remote/sync/status');
        if (job && job.state === 'running') {
          await pollRemoteJob();
        }
      } catch {
        // Older server or status unavailable; keep the connection info above.
      }
    } catch (error) {
      remoteStatus(error.message);
    }
  }

  function openRemoteModal() {
    const modal = $('#remoteModal');
    if (!modal) return;
    modal.hidden = false;
    loadRemoteInfo();
    setTimeout(() => $('#remoteUrl').focus({ preventScroll: true }), 60);
  }

  async function syncRemote() {
    const input = $('#remoteUrl');
    const url = input.value.trim();
    if (!/^https?:\/\//i.test(url)) {
      remoteStatus('请先粘贴完整的电脑书架链接。');
      input.focus();
      return;
    }
    setRemoteBusy(true);
    remoteStatus('正在连接另一台电脑…');
    try {
      const started = await api('/api/remote/sync/start', {
        method: 'POST',
        body: JSON.stringify({ url }),
      });
      if (started?.job) remoteStatus(describeRemoteJob(started.job));
      await pollRemoteJob();
    } catch (error) {
      setRemoteBusy(false);
      remoteStatus(`同步失败：${error.message}`);
    }
  }

  function openRemoteLink() {
    const input = $('#remoteUrl');
    const url = (input.value || F.remote.link || '').trim();
    if (!/^https?:\/\//i.test(url)) {
      remoteStatus('请先粘贴完整的电脑书架链接。');
      input.focus();
      return;
    }
    window.open(url, '_blank', 'noopener');
  }

  async function forgetRemote() {
    if (F.remote.running) {
      remoteStatus('正在同步，请等待同步完成后再清除连接。');
      return;
    }
    try {
      await api('/api/remote', { method: 'DELETE' });
      F.remote = { link: '', lastSync: 0, running: false, jobTimer: 0 };
      const input = $('#remoteUrl');
      if (input) input.value = '';
      remoteStatus('已清除连接。本机书架和进度不会被删除。');
      showToast('已清除电脑同步链接');
    } catch (error) {
      remoteStatus(error.message);
    }
  }

  /* ------------------------------- events ------------------------------- */

  function bind() {
    $('#shelfLanBtn')?.addEventListener('click', openLanModal);
    $('#remoteBtn')?.addEventListener('click', openRemoteModal);
    $('#remoteSyncBtn')?.addEventListener('click', syncRemote);
    $('#remoteOpenBtn')?.addEventListener('click', openRemoteLink);
    $('#remoteForgetBtn')?.addEventListener('click', forgetRemote);
    $('#inboxBtn')?.addEventListener('click', openInbox);
    $('#inboxTabs')?.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-inbox-tab]');
      if (!button) return;
      F.inbox.tab = button.dataset.inboxTab || 'later';
      renderInbox();
    });
    $('#laterForm')?.addEventListener('submit', addInboxItem);
    $('#feedForm')?.addEventListener('submit', addFeed);
    $('#copyBookmarklet')?.addEventListener('click', () => {
      copyText($('#bookmarkletLink').dataset.code || bookmarkletCode(), '书签代码已复制');
    });
    $('#backupBtn')?.addEventListener('click', openBackupModal);
    $('#downloadBackupBtn')?.addEventListener('click', downloadBackup);
    $('#restoreBackupBtn')?.addEventListener('click', () => {
      $('#restoreBackupFile')?.click();
    });
    $('#restoreBackupFile')?.addEventListener('change', (event) => {
      const file = event.target.files && event.target.files[0];
      event.target.value = '';
      restoreBackupFile(file);
    });
    $('#notebookBtn').addEventListener('click', openNotebook);
    $('#goalSeg')?.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-goal]');
      if (!button) return;
      setGoal(Number(button.dataset.goal) || 0);
    });
    $('#notebookSeg').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-scope]');
      if (!button) return;
      F.scope = button.dataset.scope;
      $$('#notebookSeg button').forEach((item) => {
        item.classList.toggle('active', item.dataset.scope === F.scope);
      });
      renderNotebook();
    });
    $('#exportNotes').addEventListener('click', exportNotebook);

    $('#annotationColors').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-color]');
      if (button) setHighlightColor(button.dataset.color);
    });
    $('#saveAnnotation').addEventListener('click', saveHighlight);

    $('#sceneBtn').addEventListener('click', openSceneDrawer);
    $('#focusToggle').addEventListener('change', (event) => {
      applyFocus(event.target.checked);
    });
    $('#ambientSeg').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-sound]');
      if (button) startAmbient(button.dataset.sound);
    });
    $('#ambientVolume').addEventListener('input', (event) => {
      F.ambientVolume = parseInt(event.target.value, 10) || 0;
      try {
        localStorage.setItem('shiye.ambientVolume', String(F.ambientVolume));
      } catch {
        /* ignore */
      }
      if (F.audio) F.audio.master.gain.value = (F.ambientVolume / 100) * 0.6;
    });
    $('#sleepSeg').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-min]');
      if (button) setSleep(Number(button.dataset.min) || 0);
    });
    $('#sceneAutoBtn').addEventListener('click', () => {
      S.toggleAutoScroll();
      $('#sceneAutoBtn').textContent = state.auto.active ? '暂停自动滚动' : '开始自动滚动';
    });
    $('#sceneNotebookBtn').addEventListener('click', openNotebook);

    $('#downloadQuote').addEventListener('click', downloadQuote);
    $('#diagnosticsBtn').addEventListener('click', openDiagnostics);
    $('#copyLanBtn').addEventListener('click', copyLanUrl);
    $('#copyLanBtnShelf')?.addEventListener('click', copyLanUrl);
    $('#lanToggle')?.addEventListener('change', (event) => {
      setLanEnabled(event.target.checked);
    });
    $('#lanToggleShelf')?.addEventListener('change', (event) => {
      setLanEnabled(event.target.checked);
    });
    $('#settingsBtn').addEventListener('click', () => setTimeout(loadLanInfo, 80));
    $('#barSettingsBtn')?.addEventListener('click', () => setTimeout(loadLanInfo, 80));
    $('#ttsBtn').addEventListener('click', () => {
      setTimeout(() => {
        $('#sceneAutoBtn').textContent = state.auto.active ? '暂停自动滚动' : '开始自动滚动';
      }, 50);
    });

    document.addEventListener('shiye:chapter', async () => {
      const token = ++F.annotationToken;
      updateFocus();
      const book = state.book;
      if (!book) return;
      try {
        await annotationsFor(book.id);
        if (token !== F.annotationToken) return;
        paintAnnotations();
      } catch {
        /* ignore */
      }
    });

    const area = $('#scrollArea');
    area.addEventListener(
      'scroll',
      () => {
        if (!F.focus || F.focusRaf) return;
        F.focusRaf = requestAnimationFrame(() => {
          F.focusRaf = 0;
          updateFocus();
        });
      },
      { passive: true }
    );

    setInterval(heartbeat, 30000);
  }

  function onShelf() {
    stopAmbient();
    clearSleep();
    if (F.focus) updateFocus();
    loadStats();
    loadInbox();
  }

  function init() {
    bind();
    $('#focusToggle').checked = F.focus;
    $('#ambientVolume').value = F.ambientVolume;
    $$('#goalSeg button').forEach((button) => {
      button.classList.toggle('active', Number(button.dataset.goal) === F.goal);
    });
    loadStats();
    loadLanInfo();
    loadInbox();
    if (F.focus) {
      $('#readerView').classList.add('focus-mode');
    }
    updateSceneFab();
  }

  window.ShiyeFeatures = {
    openHighlight,
    openNotebook,
    onShelf,
    refreshStats,
    startAmbient,
    stopAmbient,
    setSleep,
    updateFocus,
  };

  init();
})();

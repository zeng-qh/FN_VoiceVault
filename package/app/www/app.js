import { TrimApp } from '/app/voicevault/vendor/trim-app.js';

const BASE = '/app/voicevault';
const $ = (id) => document.getElementById(id);
const sdk = new TrimApp({ appName: 'voicevault' });

const state = {
  platform: { theme: 'light', language: 'zh-CN', systemVersion: '' },
  user: { uid: 1000, isAdmin: false, username: '' },
  roots: [],
  records: [],
  current: null,
  authState: null,
  uploadSeq: 0,
  audio: $('audio'),
  miniAudio: null,
};

// ---------------------------------------------------------------------------
// 基础工具
// ---------------------------------------------------------------------------

function toast(msg, ms = 3000) {
  const el = $('toast');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { el.hidden = true; }, ms);
}

function fmtSize(n) {
  if (!n) return '0 B';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${u[i]}`;
}

function fmtDuration(s) {
  if (!s || !isFinite(s)) return '--:--';
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}`
           : `${m}:${String(ss).padStart(2, '0')}`;
}

function fmtDate(ts) {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function fmtTime(ts) {
  const d = new Date(ts * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function statusLabel(s) {
  return ({ none: '未转写', pending: '待转写', running: '转写中', done: '已转写', error: '转写失败' })[s] || '未转写';
}

async function api(method, path, body) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  const resp = await fetch(`${BASE}/api${path}`, opt);
  const text = await resp.text();
  let data;
  try { data = JSON.parse(text); } catch { data = { raw: text }; }
  if (!resp.ok) throw new Error(data.error || data.msg || `HTTP ${resp.status}`);
  return data;
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme === 'dark' ? 'dark' : 'light';
}

function applyLanguage(lang) {
  document.documentElement.lang = lang || 'zh-CN';
}

// ---------------------------------------------------------------------------
// SDK 初始化与宿主能力
// ---------------------------------------------------------------------------

async function initHost() {
  let standalone = true, isWeb = false;
  try {
    await sdk.ready();
    standalone = Boolean(sdk.isStandaloneWeb);
    isWeb = Boolean(sdk.isWeb);
    const cfg = await sdk.getPlatformConfig();
    state.platform = cfg || state.platform;
    applyTheme(cfg?.theme);
    applyLanguage(cfg?.language);
    await sdk.setTitle('飞牛录音 VoiceVault');
    // $on 仅支持 Web 宿主（非独立浏览器、非移动端 WebView）
    if (isWeb && !standalone) {
      sdk.$on('os/theme', (theme) => applyTheme(theme)).catch(() => {});
      sdk.$on('os/language', (lang) => { applyLanguage(lang); }).catch(() => {});
    }
  } catch (e) {
    console.warn('TrimApp SDK 未连接宿主，使用独立浏览器模式：', e);
  }
  const info = $('hostInfo');
  const mode = standalone ? '独立浏览器（授权需路由跳转）' : (isWeb ? 'fnOS Web 宿主' : 'fnOS App 内嵌');
  info.innerHTML = `运行环境：<b>${esc(mode)}</b><br>系统版本：${esc(state.platform.systemVersion || '—')}<br>主题 / 语言：${esc(state.platform.theme || '—')} / ${esc(state.platform.language || '—')}<br>当前用户：UID ${esc(state.user.uid)} ${state.user.isAdmin ? '（管理员）' : ''}`;
  $('settingsHostInfo').innerHTML = info.innerHTML;
  $('btnPickShared').disabled = standalone && !state.user.isAdmin;
}

async function hostAction(fn, fallbackMsg) {
  try {
    await fn();
  } catch (e) {
    toast(fallbackMsg || `宿主能力不可用：${e.message || e}`);
  }
}

function createAuthState() {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  const s = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  state.authState = s;
  try { sessionStorage.setItem('vv_auth_state', s); } catch {}
  return s;
}

async function pickDirectory(kind) {
  const isShared = kind === 'shared';
  const method = isShared ? 'pickSharedFile' : 'pickUserFile';
  const title = isShared ? '选择要授权给应用的共享目录（仅管理员）' : '选择要授权给本应用的个人目录';
  try {
    if (sdk.isStandaloneWeb) {
      const authState = createAuthState();
      await sdk.openAppAuth(method, {
        appName: 'voicevault',
        directory: true,
        sidebarGroup: ['myFiles', 'otherShare', 'external', 'favorites'],
        redirectUri: `${BASE}/callback.html`,
        state: authState,
      }, { target: '_blank', features: 'width=750,height=630' });
      toast('已打开授权页面，完成后请回到本页刷新授权状态');
      return;
    }
    const res = isShared
      ? await sdk.pickSharedFile({ title, okText: '确认授权', sidebarGroup: ['myFiles', 'otherShare', 'favorites'] })
      : await sdk.pickUserFile({ directory: true, title, okText: '确认授权', sidebarGroup: ['myFiles', 'otherShare', 'external', 'favorites'] });
    if (res && res.code !== 0) throw new Error(res.msg || `授权失败 (${res.code})`);
    if (res?.data?.length) {
      toast(`已授权 ${res.data.length} 个目录，正在同步…`);
      await refreshAll();
    }
  } catch (e) {
    toast(e.message || '授权操作未完成');
  }
}

window.addEventListener('message', (event) => {
  if (event.origin !== window.location.origin) return;
  if (event.data?.type !== 'voicevault:auth-result') return;
  const result = event.data.result || {};
  let saved = state.authState;
  try { saved = sessionStorage.getItem('vv_auth_state'); } catch {}
  if (saved && result.state && String(result.state) !== saved) {
    toast('授权回调 state 校验失败，已忽略');
    return;
  }
  if (result.status === 'success') {
    toast('授权成功，正在同步目录…');
    refreshAll();
  } else if (result.status === 'error') {
    toast(`授权失败：${result.error || '权限不足'}`);
  }
});

// ---------------------------------------------------------------------------
// 数据加载与渲染
// ---------------------------------------------------------------------------

async function refreshAccess() {
  const data = await api('GET', '/access');
  state.roots = data.roots || [];
  const box = $('rootList');
  if (!state.roots.length) {
    box.innerHTML = '<p class="muted">暂无授权目录</p>';
    return;
  }
  box.innerHTML = state.roots.map((r) => {
    const tag = ({ shared_data: '应用共享', shared_access: '管理员授权', user_access: '个人授权' })[r.origin] || r.origin;
    const canRevoke = r.origin !== 'shared_data';
    return `<div class="root-item">
      <div class="root-top"><span class="root-name">${esc(r.semantic || r.path)}</span><span class="tag ${r.origin === 'shared_data' ? 'gray' : ''}">${esc(tag)}</span></div>
      <div class="root-path">${esc(r.path)}${r.writable ? '' : ' · 只读'}</div>
      ${canRevoke ? `<div><button class="link-btn" data-revoke="${esc(r.origin)}" data-path="${esc(r.path)}">移除授权</button></div>` : ''}
    </div>`;
  }).join('');
  box.querySelectorAll('[data-revoke]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (!confirm('确定移除该目录授权吗？已保存的录音文件不会被删除。')) return;
      try {
        await api('POST', '/access/revoke', { origin: btn.dataset.revoke, path: btn.dataset.path });
        toast('已移除授权');
        await refreshAll();
      } catch (e) { toast(e.message); }
    });
  });
}

async function refreshStats() {
  const s = await api('GET', '/stats');
  $('statCount').textContent = s.count;
  $('statTranscribed').textContent = s.transcribed;
  $('statDuration').textContent = fmtDuration(s.totalDuration);
  $('statBytes').textContent = fmtSize(s.totalBytes);
}

async function refreshFilters() {
  const [m, c] = await Promise.all([api('GET', '/months'), api('GET', '/contacts')]);
  const monthSel = $('monthFilter'), catSel = $('categoryFilter');
  const mv = monthSel.value, cv = catSel.value;
  monthSel.innerHTML = '<option value="">全部月份</option>' + (m.months || []).map((x) => `<option value="${esc(x)}">${esc(x)}</option>`).join('');
  catSel.innerHTML = '<option value="">全部来源</option>' + (c.contacts || []).map((x) => `<option value="${esc(x.name)}">${esc(x.name)} (${x.count})</option>`).join('');
  monthSel.value = mv; catSel.value = cv;
}

async function refreshList() {
  const q = $('search').value.trim();
  const month = $('monthFilter').value;
  const category = $('categoryFilter').value;
  const qs = new URLSearchParams({ pageSize: '200' });
  if (q) qs.set('q', q);
  if (month) qs.set('month', month);
  if (category) qs.set('category', category);
  const data = await api('GET', `/recordings?${qs}`);
  state.records = data.items || [];
  $('listCount').textContent = `${data.total} 条`;

  const warn = $('warnings');
  if (data.warnings?.length) {
    warn.hidden = false;
    warn.textContent = data.warnings.join('；');
  } else warn.hidden = true;

  const timeline = $('timeline');
  if (!state.records.length) {
    timeline.innerHTML = '<div class="empty-state">还没有录音。点击右上「上传」添加，或在左侧「授权目录」中授权 NAS 里已有的录音文件夹。</div>';
    return;
  }
  const groups = new Map();
  for (const r of state.records) {
    const day = fmtDate(r.mtime);
    if (!groups.has(day)) groups.set(day, []);
    groups.get(day).push(r);
  }
  timeline.innerHTML = [...groups.entries()].map(([day, items]) => `
    <div class="day-group">
      <h3 class="day-title">${esc(day)} · ${items.length} 条</h3>
      <div class="rec-list">${items.map((r) => `
        <div class="rec-card" data-id="${esc(r.id)}">
          <button class="play-btn" data-play="${esc(r.id)}" title="播放">▶</button>
          <div class="rec-main" data-detail="${esc(r.id)}">
            <div class="rec-title">${esc(r.title || r.name)}</div>
            <div class="rec-sub">
              <span>${fmtTime(r.mtime)}</span>
              <span>${fmtDuration(r.duration)}</span>
              <span>${fmtSize(r.size)}</span>
              ${r.category ? `<span class="tag">${esc(r.category)}</span>` : ''}
              <span class="status-${esc(r.transcript_status)}">${statusLabel(r.transcript_status)}</span>
              <span class="path">${esc(r.semanticPath || r.path)}</span>
            </div>
          </div>
          <div class="rec-actions">
            <button class="icon-btn" data-detail="${esc(r.id)}" title="详情">📄</button>
            ${r.canDelete ? `<button class="icon-btn" data-delete="${esc(r.id)}" title="删除">🗑</button>` : ''}
          </div>
        </div>`).join('')}
      </div>
    </div>`).join('');

  timeline.querySelectorAll('[data-play]').forEach((b) => b.addEventListener('click', (e) => { e.stopPropagation(); playRecord(b.dataset.play); }));
  timeline.querySelectorAll('[data-detail]').forEach((el) => el.addEventListener('click', () => openDetail(el.dataset.detail)));
  timeline.querySelectorAll('[data-delete]').forEach((b) => b.addEventListener('click', (e) => {
    e.stopPropagation();
    if (!confirm('确定删除这条录音文件吗？此操作不可恢复。')) return;
    api('DELETE', `/recordings/${b.dataset.delete}`).then(() => { toast('已删除'); refreshAll(); }).catch((err) => toast(err.message));
  }));
}

async function refreshAll() {
  await Promise.all([refreshAccess(), refreshStats(), refreshFilters(), refreshList()]);
}

// ---------------------------------------------------------------------------
// 播放与详情
// ---------------------------------------------------------------------------

const mini = $('miniPlayer');
function playRecord(id) {
  const rec = state.records.find((r) => r.id === id);
  if (!rec) return;
  if (!state.miniAudio) {
    state.miniAudio = new Audio();
    state.miniAudio.addEventListener('loadedmetadata', () => {
      if (state.current && Math.abs(state.current.duration || 0) < 1) {
        api('PATCH', `/recordings/${state.current.id}`, { duration: state.miniAudio.duration }).catch(() => {});
      }
    });
    state.miniAudio.addEventListener('timeupdate', () => {
      const a = state.miniAudio;
      $('miniSeek').value = a.duration ? (a.currentTime / a.duration) * 100 : 0;
      $('miniTime').textContent = `${fmtDuration(a.currentTime)} / ${fmtDuration(a.duration)}`;
    });
    $('btnMiniToggle').addEventListener('click', () => {
      if (state.miniAudio.paused) { state.miniAudio.play(); $('btnMiniToggle').textContent = '⏸'; }
      else { state.miniAudio.pause(); $('btnMiniToggle').textContent = '▶'; }
    });
    $('btnMiniClose').addEventListener('click', () => { state.miniAudio.pause(); mini.hidden = true; });
    $('miniSeek').addEventListener('input', (e) => {
      if (state.miniAudio.duration) state.miniAudio.currentTime = (e.target.value / 100) * state.miniAudio.duration;
    });
  }
  state.current = rec;
  state.miniAudio.src = `${BASE}/api/recordings/${rec.id}/file`;
  $('miniTitle').textContent = rec.title || rec.name;
  mini.hidden = false;
  state.miniAudio.play().then(() => { $('btnMiniToggle').textContent = '⏸'; }).catch((e) => toast(`播放失败：${e.message}`));
}

async function openDetail(id) {
  let rec;
  try { rec = await api('GET', `/recordings/${id}`); }
  catch (e) { toast(e.message); return; }
  state.current = rec;
  $('detailDate').textContent = `${fmtDate(rec.mtime)} ${fmtTime(rec.mtime)}`;
  $('detailTitle').textContent = rec.title || rec.name;
  $('detailPath').textContent = rec.semanticPath || rec.path;
  $('editTitle').value = rec.title || '';
  $('editNotes').value = rec.notes || '';
  $('editCategory').value = rec.category || '';
  $('fileMeta').innerHTML = `文件名：${esc(rec.name)}<br>大小：${fmtSize(rec.size)} · 时长：${fmtDuration(rec.duration)}<br>内部路径：${esc(rec.path)}<br>来源：${esc(rec.origin)}`;
  $('audio').src = `${BASE}/api/recordings/${rec.id}/file`;
  $('audio').addEventListener('loadedmetadata', () => {
    if (Math.abs(rec.duration || 0) < 1 && $('audio').duration) {
      api('PATCH', `/recordings/${rec.id}`, { duration: $('audio').duration }).catch(() => {});
    }
  }, { once: true });
  await loadTranscript(rec);
  $('drawer').hidden = false;
  $('drawerMask').hidden = false;
}

function closeDetail() {
  $('audio').pause();
  $('drawer').hidden = true;
  $('drawerMask').hidden = true;
}

async function loadTranscript(rec) {
  const box = $('transcript'), badge = $('transcriptStatus');
  badge.textContent = statusLabel(rec.transcript_status);
  badge.className = 'badge status-' + rec.transcript_status;
  if (rec.transcript_status !== 'done') {
    box.innerHTML = `<p class="muted">${rec.transcript_error ? '转写失败：' + esc(rec.transcript_error) : '暂无文字稿。可在设置中启用本地语音转文字，或点击「立即转写」手动触发。'}</p>`;
    return;
  }
  try {
    const d = await api('GET', `/recordings/${rec.id}/transcript`);
    const tr = d.transcript || {};
    const segs = tr.segments || [];
    if (!segs.length) {
      box.innerHTML = `<p>${esc(tr.text || '')}</p>`;
    } else {
      box.innerHTML = segs.map((s, i) => `<div class="seg" data-start="${Number(s.start) || 0}"><span class="ts">${fmtDuration(s.start)}</span>${esc((s.speaker ? `[${s.speaker}] ` : '') + (s.text || ''))}</div>`).join('');
      box.querySelectorAll('.seg').forEach((el) => el.addEventListener('click', () => {
        $('audio').currentTime = Number(el.dataset.start) || 0;
        $('audio').play().catch(() => {});
      }));
    }
  } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
}

// ---------------------------------------------------------------------------
// 上传（分片断点续传 + 服务端 SHA-256 去重）
// ---------------------------------------------------------------------------

const AUDIO_RE = /\.(m4a|mp3|wav|amr|aac|ogg|oga|flac|opus|webm|3gp|mp4|wma|aiff)$/i;

function addUploadItem(file) {
  const seq = ++state.uploadSeq;
  const el = document.createElement('div');
  el.className = 'q-item';
  el.innerHTML = `<div class="q-top"><span class="q-name">${esc(file.name)}</span><span class="q-status">等待中</span></div><div class="q-bar"><i style="width:0%"></i></div>`;
  $('uploadQueue').prepend(el);
  const item = { el, status: el.querySelector('.q-status'), bar: el.querySelector('.q-bar > i') };
  if (!AUDIO_RE.test(file.name)) {
    item.status.textContent = '✕ 非音频文件';
    return;
  }
  uploadFile(file, item, seq);
}

async function uploadFile(file, item, seq) {
  const chunkSize = 512 * 1024;
  const relPath = file.webkitRelativePath || file.name;
  try {
    item.status.textContent = '初始化…';
    const init = await api('POST', '/upload/init', {
      relPath, device: '网页上传', size: file.size, mtime: Math.floor(file.lastModified / 1000), chunkSize,
      destRoot: (state.roots.find((r) => r.writable && r.origin === 'user_access') || {}).path || '',
    });
    item.status.textContent = '上传中 0%';
    const received = new Set(init.received || []);
    for (let i = 0; i < init.totalChunks; i++) {
      if (received.has(i)) continue;
      const blob = file.slice(i * init.chunkSize, Math.min((i + 1) * init.chunkSize, file.size));
      let ok = false;
      for (let attempt = 0; attempt < 3 && !ok; attempt++) {
        try {
          const resp = await fetch(`${BASE}/api/upload/chunk/${init.uploadId}/${i}`, { method: 'PUT', body: blob });
          if (!resp.ok) throw new Error(`分片 ${i} HTTP ${resp.status}`);
          ok = true;
        } catch (e) {
          if (attempt === 2) throw e;
          await new Promise((r) => setTimeout(r, 1000 * (attempt + 1)));
        }
      }
      const pct = Math.round((i + 1) / init.totalChunks * 100);
      item.bar.style.width = pct + '%';
      item.status.textContent = `上传中 ${pct}%`;
    }
    item.status.textContent = '合并校验…';
    const done = await api('POST', `/upload/complete/${init.uploadId}`, {});
    item.bar.style.width = '100%';
    item.status.textContent = done.dedup ? '⚡ 秒传（已存在）' : '✓ 完成';
    refreshAll();
  } catch (e) {
    item.status.textContent = '✕ 失败：' + (e.message || '未知错误');
    toast(`上传 ${file.name} 失败：${e.message}`);
  }
}

// ---------------------------------------------------------------------------
// 设置
// ---------------------------------------------------------------------------

async function openSettings() {
  try {
    const d = await api('GET', '/settings');
    const s = d.settings;
    $('setAsrEnabled').checked = !!s.asrEnabled;
    $('setAutoTranscribe').checked = !!s.autoTranscribe;
    $('setAsrEndpoint').value = s.asrEndpoint || 'http://localhost:8000';
    $('setAsrModel').value = s.asrModel || 'tiny';
    $('setAsrDiarize').checked = !!s.asrDiarize;
    $('setPageSize').value = s.pageSize || 20;
    $('settingsModal').hidden = false;
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------------------
// 事件绑定
// ---------------------------------------------------------------------------

function bindEvents() {
  $('brand').addEventListener('click', () => {
    $('search').value = '';
    $('monthFilter').value = '';
    $('categoryFilter').value = '';
    refreshList();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });
  let searchTimer;
  $('search').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(refreshList, 250); });
  $('monthFilter').addEventListener('change', refreshList);
  $('categoryFilter').addEventListener('change', refreshList);
  $('btnRefresh').addEventListener('click', () => refreshAll().then(() => toast('已刷新')));
  $('btnRefreshAuth').addEventListener('click', () => refreshAccess().then(() => toast('授权状态已同步')));
  $('btnPickUser').addEventListener('click', () => pickDirectory('user'));
  $('btnPickShared').addEventListener('click', () => pickDirectory('shared'));
  $('btnAccess').addEventListener('click', () => { $('btnPickUser').scrollIntoView({ behavior: 'smooth', block: 'center' }); });
  $('btnUpload').addEventListener('click', () => { $('uploadModal').hidden = false; });
  $('btnSettings').addEventListener('click', openSettings);

  $('btnCloseDrawer').addEventListener('click', closeDetail);
  $('drawerMask').addEventListener('click', closeDetail);
  $('btnCloseUpload').addEventListener('click', () => { $('uploadModal').hidden = true; });
  $('btnCloseSettings').addEventListener('click', () => { $('settingsModal').hidden = true; });
  $('btnClearDone').addEventListener('click', () => {
    [...$('uploadQueue').children].filter((el) => /✓|秒传|✕/.test(el.textContent)).forEach((el) => el.remove());
  });

  $('btnSaveMeta').addEventListener('click', async () => {
    if (!state.current) return;
    try {
      await api('PATCH', `/recordings/${state.current.id}`, {
        title: $('editTitle').value, notes: $('editNotes').value, category: $('editCategory').value,
      });
      toast('已保存');
      await refreshAll();
    } catch (e) { toast(e.message); }
  });
  $('btnDelete').addEventListener('click', async () => {
    if (!state.current || !confirm('确定删除这条录音文件吗？此操作不可恢复。')) return;
    try {
      await api('DELETE', `/recordings/${state.current.id}`);
      toast('已删除');
      closeDetail();
      await refreshAll();
    } catch (e) { toast(e.message); }
  });
  $('btnTranscribe').addEventListener('click', async () => {
    if (!state.current) return;
    try {
      await api('POST', `/recordings/${state.current.id}/transcribe`, {});
      toast('已加入转写队列，请稍后刷新');
      setTimeout(() => openDetail(state.current.id), 4000);
    } catch (e) { toast(e.message); }
  });
  $('btnCopyTranscript').addEventListener('click', async () => {
    const txt = [...$('transcript').querySelectorAll('.seg')].map((s) => s.textContent).join('\n') || $('transcript').textContent;
    try { await navigator.clipboard.writeText(txt); toast('文字稿已复制'); }
    catch { toast('复制失败，请手动选中'); }
  });
  ['txt', 'srt'].forEach((fmt) => $(`btnExport${fmt.toUpperCase()}`).addEventListener('click', () => {
    if (state.current) window.open(`${BASE}/api/recordings/${state.current.id}/transcript/export?format=${fmt}`, '_blank');
  }));

  $('btnHostOpen').addEventListener('click', () => state.current && hostAction(() => sdk.openFile(state.current.path), '仅 fnOS 宿主内可调用系统打开'));
  $('btnHostDetails').addEventListener('click', () => state.current && hostAction(() => sdk.showFileDetails([state.current.path]), '仅 fnOS 宿主内可查看文件详情'));
  $('btnHostFM').addEventListener('click', () => state.current && hostAction(() => sdk.openFileManager(state.current.root), '仅 fnOS 宿主内可打开文件管理器'));
  $('btnOpenSettings').addEventListener('click', () => hostAction(() => sdk.openAppSetting(), '仅 fnOS 宿主内可打开应用设置'));
  $('btnOpenFM').addEventListener('click', () => {
    const root = state.roots.find((r) => r.path.startsWith('/vol'))?.path || state.roots[0]?.path;
    if (root) hostAction(() => sdk.openFileManager(root), '仅 fnOS 宿主内可打开文件管理器');
  });

  const dz = $('dropzone'), fi = $('fileInput');
  dz.addEventListener('click', () => fi.click());
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault(); dz.classList.remove('dragover');
    [...e.dataTransfer.files].forEach(addUploadItem);
  });
  fi.addEventListener('change', () => { [...fi.files].forEach(addUploadItem); fi.value = ''; });

  $('btnSaveSettings').addEventListener('click', async () => {
    try {
      const d = await api('PUT', '/settings', {
        asrEnabled: $('setAsrEnabled').checked,
        autoTranscribe: $('setAutoTranscribe').checked,
        asrEndpoint: $('setAsrEndpoint').value.trim(),
        asrModel: $('setAsrModel').value,
        asrDiarize: $('setAsrDiarize').checked,
        pageSize: Number($('setPageSize').value) || 20,
      });
      $('settingsModal').hidden = true;
      toast('设置已保存');
      return d;
    } catch (e) { toast(e.message); }
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closeDetail(); $('uploadModal').hidden = true; $('settingsModal').hidden = true; }
    if (!$('drawer').hidden && e.target.tagName !== 'INPUT' && e.target.tagName !== 'TEXTAREA') {
      if (e.code === 'Space') { e.preventDefault(); $('audio').paused ? $('audio').play() : $('audio').pause(); }
      if (e.code === 'ArrowRight') $('audio').currentTime = Math.min(($('audio').duration || 0), $('audio').currentTime + 5);
      if (e.code === 'ArrowLeft') $('audio').currentTime = Math.max(0, $('audio').currentTime - 5);
    }
  });
}

async function main() {
  bindEvents();
  try {
    const ctx = await api('GET', '/context');
    state.user = ctx.user || state.user;
    state.platform = { ...state.platform, ...(ctx.platform || {}) };
    applyTheme(state.platform.theme);
    applyLanguage(state.platform.language);
  } catch (e) { toast(`无法连接服务：${e.message}`); }
  await initHost();
  await refreshAll();
}

main().catch((e) => { console.error(e); toast('初始化失败：' + e.message); });

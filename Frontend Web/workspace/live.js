(() => {
  'use strict';
  const url = new URL(location.href);
  if (url.searchParams.get('demo') === '1') return;
  if (['#analyze', '#quick-review'].includes(url.hash)) {
    url.searchParams.delete('demo');
    url.hash = url.hash === '#quick-review' ? 'review' : 'jobs';
    history.replaceState(null, '', url);
  }

  const shell = document.querySelector('#shell');
  shell.classList.add('live');

  const esc = value => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
  const panel = (title, body) => `<section class="panel"><div class="panelhead"><h2>${esc(title)}</h2></div>${body}</section>`;
  const heading = (title, note, action = '') => `<div class="heading"><div><h1>${esc(title)}</h1><p>${esc(note)}</p></div>${action}</div>`;
  const link = (href, text) => `<a class="btn" href="${esc(href)}">${esc(text)}</a>`;
  const submit = text => `<div class="actions"><button class="btn primary">${text}</button></div>`;
  const lines = text => text.split('\n').map(s => s.trim()).filter(Boolean);
  const base = '/api/v1';

  const STAGE_LIST = ['submitted', 'screened', 'shortlisted', 'interviewing', 'offer', 'hired', 'rejected', 'withdrawn'];
  const stageColors = {
    submitted: '#94a3b8',
    screened: '#3b82f6',
    shortlisted: '#8b5cf6',
    interviewing: '#f59e0b',
    offer: '#10b981',
    hired: '#115940',
    rejected: '#ef4444',
    withdrawn: '#6b7280',
  };
  const stageLabel = stage => {
    const s = String(stage || '').toLowerCase();
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : 'Unknown';
  };

  const ICON_ALIASES = {
    home: 'House',
    house: 'House',
    phone: 'Phone',
    calls: 'Phone',
    search: 'Search',
    sourcing: 'Search',
    inbox: 'Mail',
    mail: 'Mail',
    review: 'Mail',
    chart: 'ChartColumn',
    reports: 'ChartColumn',
    briefcase: 'BriefcaseBusiness',
    jobs: 'BriefcaseBusiness',
    users: 'Users',
    team: 'Users',
    candidates: 'Users',
    user: 'UserRound',
    'user-plus': 'UserPlus',
    outreach: 'Send',
    send: 'Send',
    screening: 'Phone',
    video: 'Video',
    interviews: 'Video',
    calendar: 'CalendarDays',
    tasks: 'ListChecks',
    note: 'FileText',
    notes: 'FileText',
    referral: 'UserPlus',
    referrals: 'UserPlus',
    offer: 'BriefcaseBusiness',
    offers: 'BriefcaseBusiness',
    operations: 'Activity',
    activity: 'Activity',
    settings: 'Settings',
    bell: 'Bell',
    plus: 'Plus',
    menu: 'Menu',
    x: 'X',
    close: 'X',
    check: 'Check',
    'check-circle': 'CircleCheck',
    sparkles: 'Sparkles',
    'panel-left': 'PanelLeft',
    'chevron-down': 'ChevronDown',
    'chevron-right': 'ChevronRight',
    'chevron-left': 'ChevronLeft',
    'arrow-right': 'ArrowRight',
    'arrow-up-right': 'ArrowUpRight',
    logout: 'LogOut',
    sliders: 'SlidersHorizontal',
    filter: 'Filter',
    download: 'Download',
    upload: 'Upload',
    trash: 'Trash2',
    edit: 'Pencil',
    copy: 'Copy',
    clock: 'Clock3',
    layers: 'Layers',
    star: 'Star',
    trending: 'TrendingUp',
    building: 'Building2',
    'map-pin': 'MapPin',
    archive: 'Archive',
    list: 'ClipboardList',
    help: 'CircleHelp',
    'file-text': 'FileText',
    'rotate-ccw': 'RotateCcw',
    ellipsis: 'Ellipsis',
    mic: 'Mic',
    play: 'Play',
    pause: 'Pause',
  };

  function icon(name, size = 18) {
    const dict = (typeof veraIcons !== 'undefined' && veraIcons) || window.veraIcons || {};
    const key = ICON_ALIASES[String(name || '').toLowerCase()] || name;
    const path = dict[key] || '<circle cx="12" cy="12" r="4"/>';
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
  }

  function safeDate(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  const fmtDate = iso => {
    const d = safeDate(iso);
    return d ? d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : '—';
  };
  const fmtTime = iso => {
    const d = safeDate(iso);
    return d ? d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }) : '—';
  };
  const fmtDateTime = iso => {
    const d = safeDate(iso);
    return d ? d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';
  };
  function relTime(iso) {
    const d = safeDate(iso);
    if (!d) return '—';
    const diffSec = Math.round((d.getTime() - Date.now()) / 1000);
    const abs = Math.abs(diffSec);
    const rtf = typeof Intl !== 'undefined' && Intl.RelativeTimeFormat
      ? new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })
      : null;
    const unit = abs < 60 ? ['second', 1]
      : abs < 3600 ? ['minute', 60]
      : abs < 86400 ? ['hour', 3600]
      : abs < 2592000 ? ['day', 86400]
      : ['month', 2592000];
    const value = Math.round(diffSec / unit[1]);
    if (rtf) return rtf.format(value, unit[0]);
    const label = Math.abs(value) === 1 ? unit[0] : unit[0] + 's';
    return value < 0 ? `${Math.abs(value)} ${label} ago` : `in ${value} ${label}`;
  }

  const TOP_NAV = [
    ['home', 'home', 'Home', null],
    ['calls', 'phone', 'Calls', 'calls'],
    ['sourcing', 'search', 'Sourcing', null],
    ['review', 'inbox', 'Application Review', 'reviews'],
    ['evaluate', 'chart', 'Rankings', null],
    ['reports', 'chart', 'Reports', null],
    ['jobs', 'briefcase', 'Job Posts', 'open_jobs'],
  ];

  const LIBRARY_NAV = [
    ['candidates', 'users', 'Candidates', 'candidates'],
  ];

  const MORE_NAV = [
    ['outreach', 'outreach', 'Outreach'],
    ['screening', 'screening', 'Screening'],
    ['interviews', 'interviews', 'Interviews'],
    ['calendar', 'calendar', 'Calendar'],
    ['tasks', 'tasks', 'Tasks & activity'],
    ['notes', 'notes', 'Notes'],
    ['referrals', 'referrals', 'Referrals'],
    ['offers', 'offers', 'Offers'],
    ['team', 'team', 'Team'],
    ['operations', 'operations', 'Operations'],
    ['settings', 'settings', 'Settings'],
  ];

  const ROUTE_TITLES = {
    home: 'Home',
    calls: 'Calls',
    sourcing: 'Sourcing',
    review: 'Application Review',
    evaluate: 'Evaluate & Rank',
    reports: 'Reports',
    jobs: 'Job Posts',
    candidates: 'Candidates',
    outreach: 'Outreach',
    screening: 'Screening',
    interviews: 'Interviews',
    calendar: 'Calendar',
    tasks: 'Tasks & activity',
    notes: 'Notes',
    referrals: 'Referrals',
    offers: 'Offers',
    team: 'Team',
    operations: 'Operations',
    settings: 'Settings',
    new: 'Create job',
    version: 'New job version',
    job: 'Job details',
    intake: 'Add candidate',
    sources: 'Application sources',
    passages: 'Evidence passages',
    run: 'Evaluation run',
    activity: 'Recruiting activity',
  };

  const DASHBOARD_ROUTES = {
    home: 'renderHome',
    jobs: 'renderJobs',
    candidates: 'renderCandidates',
    calls: 'renderCalls',
    sourcing: 'renderSourcing',
    review: 'renderReview',
    evaluate: 'renderEvaluate',
    reports: 'renderReports',
    outreach: 'renderOutreach',
    screening: 'renderScreening',
    interviews: 'renderInterviews',
    calendar: 'renderCalendar',
    tasks: 'renderTasks',
    notes: 'renderNotes',
    referrals: 'renderReferrals',
    offers: 'renderOffers',
    settings: 'renderSettings',
  };

  const MORE_KEYS = new Set(MORE_NAV.map(item => item[0]));
  const ALL_NAV_KEYS = new Set([...TOP_NAV.map(item => item[0]), ...LIBRARY_NAV.map(item => item[0]), ...MORE_KEYS]);
  const JOB_TAB_ALIASES = {
    overview: 'overview',
    analytics: 'overview',
    pipeline: 'pipeline',
    evaluations: 'evaluations',
    applications: 'applications',
    access: 'access',
    tools: 'tools',
  };
  const VALID_JOB_TABS = new Set(['overview', 'pipeline', 'evaluations', 'applications', 'access', 'tools']);

  let session, workspace, generation = 0, timer, keepGrantsOpen = false, pendingNotice = '', pendingNoticeError = false, noticeTimer;
  let lastCounts = {};
  let lastWorkspaces = [];
  let drawerOpen = false;
  let railCollapsed = false;
  let shellMounted = false;
  let lastWorkspacesSig = '';
  let lastInvitationsSig = '';
  let lastAuthState = null;
  let lastRouteKey = '';
  let skeletonTimer = null;
  let lastSessionCheckAt = 0;
  let lastInvitationsEnabled = false;
  let forceNextAuth = false;
  let sessionRevalidateInFlight = false;
  let currentTabByJob = new Map();
  const purgeTasksByApp = new Map();
  let purgePollTimer = null, purgePollInFlight = false, activeSourcesAppId = null;
  const PURGE_TERMINAL_STATES = new Set(['completed', 'failed']);
  const PURGE_POLL_INTERVAL_MS = 3000;
  const SESSION_REVALIDATE_MS = 10000;

  try {
    railCollapsed = sessionStorage.getItem('vera.live.rail') === 'collapsed';
  } catch { /* ignore storage errors */ }

  function getModalEl() {
    let dialog = document.getElementById('modal');
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.id = 'modal';
      dialog.setAttribute('aria-labelledby', 'dialogTitle');
      document.body.appendChild(dialog);
    }
    return dialog;
  }

  function closeModal() {
    const dialog = document.getElementById('modal');
    if (dialog && dialog.open) dialog.close();
  }

  function openModal(html, onBind) {
    const dialog = getModalEl();
    dialog.classList.add('live-modal');
    dialog.innerHTML = html;
    dialog.onclick = e => {
      if (e.target === dialog) closeModal();
    };
    if (!dialog.open) dialog.showModal();
    if (typeof onBind === 'function') onBind(dialog);
    return dialog;
  }

  function confirmAction(title, body, confirmLabel = 'Confirm') {
    return new Promise(resolve => {
      let settled = false;
      const finish = value => {
        if (settled) return;
        settled = true;
        resolve(value);
      };
      const dialog = openModal(
        `<div class="live-modal-head"><h2 id="dialogTitle">${esc(title)}</h2><button type="button" class="icon" data-confirm-cancel aria-label="Close">${icon('x', 16)}</button></div>` +
        `<div class="live-modal-body"><p>${esc(body)}</p></div>` +
        `<div class="live-modal-actions"><button type="button" class="btn" data-confirm-cancel>Cancel</button><button type="button" class="btn primary" data-confirm-ok>${esc(confirmLabel)}</button></div>`,
        el => {
          el.querySelectorAll('[data-confirm-cancel]').forEach(btn => {
            btn.addEventListener('click', () => {
              finish(false);
              closeModal();
            });
          });
          const ok = el.querySelector('[data-confirm-ok]');
          if (ok) {
            ok.addEventListener('click', () => {
              finish(true);
              closeModal();
            });
            ok.focus();
          }
        }
      );
      dialog.addEventListener('close', () => finish(false), { once: true });
    });
  }

  function setDrawerOpen(open) {
    drawerOpen = Boolean(open);
    shell.classList.toggle('drawer-open', drawerOpen);
    const toggle = shell.querySelector('[data-action="toggle-drawer"]');
    if (toggle) toggle.setAttribute('aria-expanded', String(drawerOpen));
  }

  function setRailCollapsed(collapsed) {
    railCollapsed = Boolean(collapsed);
    shell.classList.toggle('rail-collapsed', railCollapsed);
    try {
      sessionStorage.setItem('vera.live.rail', railCollapsed ? 'collapsed' : 'open');
    } catch { /* ignore */ }
  }

  function applyCounts() {
    shell.querySelectorAll('[data-badge]').forEach(el => {
      const key = el.dataset.badge;
      const val = Number(lastCounts[key] ?? 0);
      if (val > 0) {
        el.textContent = val > 999 ? '999+' : String(val);
        el.hidden = false;
      } else {
        el.textContent = '';
        el.hidden = true;
      }
    });
    const dot = shell.querySelector('[data-badge-dot="notifications"]');
    if (dot) {
      const unread = Number(lastCounts.notifications ?? 0);
      dot.hidden = !(unread > 0);
    }
  }

  async function refreshCounts() {
    if (!workspace || !session) return;
    const wsId = workspace.workspace_id;
    try {
      const response = await fetch(base + '/dashboard/summary?days=7', {
        method: 'GET',
        credentials: 'same-origin',
        headers: {
          'X-Workspace-Id': wsId,
          'X-Expected-Permission-Revision': String(workspace.permission_revision),
        },
        cache: 'no-store',
      });
      if (!response.ok) return;
      const data = await response.json().catch(() => null);
      if (!data?.counts || workspace?.workspace_id !== wsId) return;
      lastCounts = data.counts;
      applyCounts();
    } catch {
      // Non-fatal: core workspace navigation stays functional without summary endpoint.
    }
  }

  function safeDecode(value) {
    if (!value) return '';
    try {
      return decodeURIComponent(value);
    } catch {
      return value;
    }
  }

  function parseHash() {
    const raw = location.hash.startsWith('#') ? location.hash.slice(1) : location.hash;
    const qIdx = raw.indexOf('?');
    const pathPart = qIdx >= 0 ? raw.slice(0, qIdx) : raw;
    const queryPart = qIdx >= 0 ? raw.slice(qIdx + 1) : '';
    const segments = pathPart.split('/');
    const route = (segments[0] || 'home').toLowerCase();
    const id = segments[1] || '';
    const cursor = segments[2] || '';
    const sub = segments[3] || '';
    const params = new URLSearchParams(queryPart);
    return { route, id, cursor, sub, params, raw };
  }

  function activeNavForRoute(route) {
    if (ALL_NAV_KEYS.has(route)) return route;
    return '';
  }

  function go(hash) {
    const target = String(hash || '#home');
    const normalized = target.startsWith('#') ? target : '#' + target;
    if (location.hash === normalized || (normalized === '#home' && !location.hash)) {
      render();
    } else {
      location.hash = normalized.slice(1);
    }
  }

  function resetShellState() {
    shellMounted = false;
    lastWorkspacesSig = '';
    lastInvitationsSig = '';
    lastInvitationsEnabled = false;
    lastAuthState = null;
    lastRouteKey = '';
    lastSessionCheckAt = 0;
    forceNextAuth = false;
    clearSkeleton();
  }

  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('vera-session') : null;
  const MAX_TIMEOUT_MS = 0x7fffffff;
  let expiryTimer = null;
  function clearExpiryTimer() {
    if (expiryTimer !== null) {
      clearTimeout(expiryTimer);
      expiryTimer = null;
    }
  }
  function scheduleExpiryCheck(expiresAt) {
    clearExpiryTimer();
    const parsed = Date.parse(expiresAt);
    if (!Number.isFinite(parsed)) return;
    const remaining = parsed - Date.now();
    // Clamp below 32-bit signed int limit (~24.85 days) to prevent immediate setTimeout overflow.
    const delay = remaining > 0 ? Math.min(remaining, MAX_TIMEOUT_MS) : 60000;
    const expectedSession = session;
    expiryTimer = setTimeout(async () => {
      expiryTimer = null;
      if (!session || session !== expectedSession) return;
      try {
        const me = await request(base + '/auth/me');
        if (!session || session !== expectedSession) return;
        session = me;
        lastSessionCheckAt = Date.now();
        scheduleExpiryCheck(me.expires_at);
      } catch (err) {
        // Real 401 is already handled inside request() -> endSession().
        // On transient network/5xx errors, keep the session alive and re-check later.
        if (session === expectedSession && err?.status !== 401) {
          expiryTimer = setTimeout(() => {
            if (session === expectedSession) scheduleExpiryCheck(session.expires_at);
          }, 60000);
        }
      }
    }, delay);
  }
  function endSession(expired) {
    generation++;
    clearTimeout(timer);
    clearExpiryTimer();
    stopPurgePolling();
    purgeTasksByApp.clear();
    session = workspace = null;
    lastCounts = {};
    lastWorkspaces = [];
    resetShellState();
    shell.replaceChildren();
    location.replace(expired ? 'sign-in.html#expired' : 'sign-in.html');
  }

  async function checkAccess() {
    const previous = session;
    if (!previous) return;
    try {
      const me = await request(base + '/auth/me');
      if (previous !== session) return;
      lastSessionCheckAt = Date.now();
      session = me;
      scheduleExpiryCheck(me.expires_at);
      if (me.user.id !== previous.user.id || me.csrf_token !== previous.csrf_token) {
        resetShellState();
        shell.replaceChildren();
        location.reload();
      } else if (me.active_workspace_id !== previous.active_workspace_id ||
                 me.permission_revision !== previous.permission_revision) {
        render({ forceAuth: true });
      }
    } catch (err) {
      // Only clear the session on an actual HTTP 401 (handled by request()).
      // Do not log out users or destroy the shell on transient network/5xx errors.
      if (err?.status === 401 && session === previous) {
        endSession(true);
      }
    }
  }

  function revalidateSessionIfStale() {
    if (!session || sessionRevalidateInFlight) return;
    if (Date.now() - lastSessionCheckAt < SESSION_REVALIDATE_MS) return;
    sessionRevalidateInFlight = true;
    checkAccess().finally(() => {
      sessionRevalidateInFlight = false;
    });
  }
  if (channel) channel.onmessage = event => {
    if (event.data === 'signed-out') endSession(false);
    else checkAccess();
  };
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') checkAccess();
  });

  setInterval(() => {
    if (document.visibilityState === 'visible') checkAccess();
  }, 60000);

  function stopPurgePolling() {
    if (purgePollTimer !== null) {
      clearTimeout(purgePollTimer);
      purgePollTimer = null;
    }
  }

  function canWriteForJob(job) {
    if (!job) return false;
    return job.grant
      ? ['hiring_manager', 'job_recruiter'].includes(job.grant.job_role)
      : !job.is_restricted && ['owner', 'admin', 'hiring_manager', 'recruiter'].includes(workspace?.role);
  }

  function getAppPurgeTasks(appId) {
    if (!purgeTasksByApp.has(appId)) purgeTasksByApp.set(appId, new Map());
    return purgeTasksByApp.get(appId);
  }

  function formatPurgeStateLabel(task) {
    if (task.state === 'queued') return 'Queued — source revoked, waiting for background purge';
    if (task.state === 'claimed') return 'In progress — purge worker processing';
    if (task.state === 'completed') {
      const counts = `${task.purged_objects_count ?? 0} objects · ${task.purged_passages_count ?? 0} passages · ${task.purged_versions_count ?? 0} versions purged`;
      return `Completed — ${counts}`;
    }
    if (task.state === 'failed') {
      return `Failed${task.last_error_code ? ` — ${task.last_error_code}` : ''}`;
    }
    return String(task.state || 'unknown');
  }

  function renderPurgeTasksMarkup(appId) {
    const map = purgeTasksByApp.get(appId);
    if (!map || !map.size) return '';
    const rows = [...map.values()].map(task => {
      const warning = task.warning ? `<br><small role="status">Warning: ${esc(task.warning)}</small>` : '';
      return `<div class="row" data-purge-task-id="${esc(task.purge_task_id)}"><div><strong>${esc(task.source_key || task.source_id)}</strong><br><small>${esc(formatPurgeStateLabel(task))}</small>${warning}</div><span>${esc(task.state)}</span></div>`;
    }).join('');
    return panel('Purge tasks', `<div id="purge-tasks">${rows}</div>`);
  }

  function renderSourcesListMarkup(sourceList, canWrite) {
    if (!sourceList.length) return '<article>No active sources for this application. ' +
      (canWrite ? 'Attach a PDF or Word résumé below to add evidence.' : 'Ask the hiring team to attach a résumé.') + '</article>';
    return sourceList.map(s => {
      if (!canWrite) {
        return `<a class="row" data-source-id="${esc(s.source_id)}" href="#passages/${esc(s.source_id)}/${esc(s.current_version)}"><strong>${esc(s.source_key)}</strong><span>${esc(s.kind)} · v${esc(s.current_version)} · ${esc(s.status)}</span></a>`;
      }
      return `<div class="row" data-source-id="${esc(s.source_id)}"><div><a href="#passages/${esc(s.source_id)}/${esc(s.current_version)}"><strong>${esc(s.source_key)}</strong></a><br><small>${esc(s.kind)} · v${esc(s.current_version)} · ${esc(s.status)}</small></div><div class="actions"><button type="button" class="btn" data-reindex-source="${esc(s.source_id)}" data-reindex-version="${esc(s.current_version)}" data-source-key="${esc(s.source_key)}">Reindex</button><button type="button" class="btn" data-purge-source="${esc(s.source_id)}" data-source-key="${esc(s.source_key)}">Purge</button></div></div>`;
    }).join('');
  }

  async function refreshActiveSourcesList(appId) {
    const data = await request(base + '/applications/' + encodeURIComponent(appId) + '/sources');
    let canWrite = false;
    if (data.job_id) {
      const job = await request(base + '/jobs/' + encodeURIComponent(data.job_id));
      canWrite = canWriteForJob(job);
    }
    const listEl = shell.querySelector('#sources-list');
    if (listEl && activeSourcesAppId === appId) {
      listEl.innerHTML = renderSourcesListMarkup(data.sources || [], canWrite);
    }
    return data;
  }

  async function refreshWorkspaceRevision() {
    const { workspaces } = await request(base + '/workspaces');
    const updated = workspaces.find(w => w.workspace_id === workspace?.workspace_id);
    if (!updated) throw new Error('Workspace authorization could not be refreshed.');
    workspace = updated;
    return updated;
  }

  function updatePurgeTasksDom(appId) {
    const container = shell.querySelector('#purge-tasks-container');
    if (container && activeSourcesAppId === appId) {
      container.innerHTML = renderPurgeTasksMarkup(appId);
    }
  }

  function schedulePurgePoll(appId) {
    if (purgePollTimer !== null || purgePollInFlight) return;
    if (activeSourcesAppId !== appId || parseHash().route !== 'sources' || parseHash().id !== appId) return;
    const map = purgeTasksByApp.get(appId);
    if (!map || ![...map.values()].some(t => !PURGE_TERMINAL_STATES.has(t.state))) return;
    purgePollTimer = setTimeout(() => {
      purgePollTimer = null;
      pollPurgeTasks(appId);
    }, PURGE_POLL_INTERVAL_MS);
  }

  async function pollPurgeTasks(appId) {
    if (purgePollInFlight) return;
    if (activeSourcesAppId !== appId || parseHash().route !== 'sources' || parseHash().id !== appId) return;
    const map = purgeTasksByApp.get(appId);
    if (!map) return;
    const pending = [...map.values()].filter(t => !PURGE_TERMINAL_STATES.has(t.state));
    if (!pending.length) return;
    purgePollInFlight = true;
    let completedAny = false;
    try {
      for (const task of pending) {
        if (activeSourcesAppId !== appId || parseHash().id !== appId) return;
        try {
          const latest = await request(base + '/source-purge-tasks/' + encodeURIComponent(task.purge_task_id));
          Object.assign(task, latest, { warning: '' });
          if (task.state === 'completed') completedAny = true;
        } catch (err) {
          task.warning = err.message || 'Temporary polling error.';
        }
      }
      if (activeSourcesAppId === appId && parseHash().id === appId) {
        updatePurgeTasksDom(appId);
        if (completedAny) {
          await refreshActiveSourcesList(appId).catch(() => {});
        }
      }
    } finally {
      purgePollInFlight = false;
      schedulePurgePoll(appId);
    }
  }

  async function request(path, body, method = body ? 'POST' : 'GET', extraHeaders = {}) {
    const headers = { ...extraHeaders };
    if (path.startsWith(base + '/')) {
      if ((body || (method !== 'GET' && method !== 'HEAD')) && session?.csrf_token) {
        headers['X-CSRF-Token'] = session.csrf_token;
      }
      if (workspace && !path.startsWith(base + '/auth/')) {
        headers['X-Workspace-Id'] = workspace.workspace_id;
        headers['X-Expected-Permission-Revision'] = String(workspace.permission_revision);
      }
    }
    if (body !== undefined && body !== null && !(body instanceof FormData)) {
      if (typeof body !== 'string') {
        if (!headers['Content-Type']) headers['Content-Type'] = 'application/json';
        body = JSON.stringify(body);
      } else if (!headers['Content-Type']) {
        headers['Content-Type'] = 'application/json';
      }
    }
    const response = await fetch(path, { method, headers, body, credentials: 'same-origin', cache: 'no-store' });
    if (response.status === 401 && path.startsWith(base + '/')) {
      endSession(Boolean(session));
      throw new Error('Please sign in again.');
    }
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      const err = new Error(data?.error?.message || data?.error || 'VERA could not process the request.');
      err.status = response.status;
      err.code = data?.error?.code;
      throw err;
    }
    return data;
  }

  function api(path, opts = {}) {
    const method = (opts.method || (opts.body !== undefined ? 'POST' : 'GET')).toUpperCase();
    return request(path, opts.body, method, opts.headers || {});
  }

  function makeCtx() {
    const ws = workspace ? {
      id: workspace.workspace_id,
      workspace_id: workspace.workspace_id,
      name: workspace.name,
      slug: workspace.slug,
      role: workspace.role,
      permission_revision: workspace.permission_revision,
      paid_access: workspace.paid_access,
    } : null;
    return {
      api,
      esc,
      session,
      workspace: ws,
      notice: notify,
      go,
      refreshCounts,
      openModal,
      closeModal,
      confirmAction,
      icon,
      fmtDate,
      fmtTime,
      fmtDateTime,
      relTime,
      stageLabel,
      STAGE_LIST,
      stageColors,
    };
  }

  const activities = recruitingViews({ request, esc, panel, heading, link, submit, notify, render });

  function initials(text) {
    const clean = String(text || 'V').trim();
    const parts = clean.split(/[\s@._-]+/).filter(Boolean);
    if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
    return clean.slice(0, 2).toUpperCase();
  }

  function renderNavLink(key, iconName, name, activeKey, badgeKey = null) {
    const badgeVal = badgeKey ? Number(lastCounts[badgeKey] ?? 0) : 0;
    const isCurrent = key === activeKey;
    const badge = badgeKey
      ? `<em class="live-badge" data-badge="${esc(badgeKey)}"${badgeVal > 0 ? '' : ' hidden'}>${badgeVal > 999 ? '999+' : (badgeVal > 0 ? esc(badgeVal) : '')}</em>`
      : '';
    return `<a href="#${esc(key)}" data-nav-key="${esc(key)}" class="${isCurrent ? 'current' : ''}"${isCurrent ? ' aria-current="page"' : ''}>${icon(iconName, 17)}<span>${esc(name)}</span>${badge}</a>`;
  }

  function openAccountModal() {
    const email = session?.user?.email || 'VERA';
    const roleLabel = workspace?.role ? String(workspace.role).replaceAll('_', ' ') : 'Account';
    const wsName = workspace?.name || 'No workspace selected';
    openModal(
      `<div class="live-modal-head"><h2 id="dialogTitle">Account</h2><button type="button" class="icon" data-acc-close aria-label="Close">${icon('x', 16)}</button></div>` +
      `<div class="live-modal-body live-acc-body">` +
        `<div class="live-acc-head"><span class="live-acc-avatar">${esc(initials(email))}</span><div><strong>${esc(email)}</strong><small>${esc(wsName)} · ${esc(roleLabel)}</small></div></div>` +
        `<div class="live-acc-links">` +
          `<a class="row" href="#settings" data-acc-nav>${icon('settings', 16)}<span>Workspace settings</span></a>` +
          `<a class="row" href="#team" data-acc-nav>${icon('team', 16)}<span>Team &amp; access</span></a>` +
          `<a class="row" href="#operations" data-acc-nav>${icon('operations', 16)}<span>Operations</span></a>` +
        `</div>` +
      `</div>` +
      `<div class="live-modal-actions"><button type="button" class="btn" data-acc-close>Close</button><button type="button" class="btn" data-acc-logout>Sign out</button></div>`,
      el => {
        el.querySelectorAll('[data-acc-close]').forEach(b => b.addEventListener('click', closeModal));
        el.querySelectorAll('[data-acc-nav]').forEach(a => a.addEventListener('click', closeModal));
        const out = el.querySelector('[data-acc-logout]');
        if (out) {
          out.addEventListener('click', () => action(out, async () => {
            await request(base + '/auth/logout', {});
            closeModal();
            channel?.postMessage('signed-out');
            endSession(false);
          }));
        }
      }
    );
  }

  function skeletonHTML() {
    return `<div class="live-skeleton" aria-hidden="true">` +
      `<div class="live-sk-head"><span class="live-sk-line live-sk-title"></span><span class="live-sk-line live-sk-sub"></span></div>` +
      `<div class="live-sk-grid"><span class="live-sk-card"></span><span class="live-sk-card"></span><span class="live-sk-card"></span><span class="live-sk-card"></span></div>` +
      `<div class="live-sk-panel"><span class="live-sk-line live-sk-row"></span><span class="live-sk-line live-sk-row"></span><span class="live-sk-line live-sk-row short"></span></div>` +
    `</div>`;
  }

  function clearSkeleton() {
    if (skeletonTimer !== null) {
      clearTimeout(skeletonTimer);
      skeletonTimer = null;
    }
    const view = shell.querySelector('#view');
    if (view) view.classList.remove('is-loading');
  }

  function scheduleSkeleton(view, current) {
    clearSkeleton();
    if (!view) return;
    if (!view.children.length && !view.textContent.trim()) {
      view.innerHTML = skeletonHTML();
      return;
    }
    view.classList.add('is-loading');
    skeletonTimer = setTimeout(() => {
      skeletonTimer = null;
      if (current === generation && view.isConnected) {
        view.innerHTML = skeletonHTML();
        view.classList.remove('is-loading');
      }
    }, 180);
  }

  function animateViewEnter(view) {
    if (!view) return;
    view.classList.remove('is-entering');
    // Force a reflow only on the view container so the subtle entrance animation replays cleanly.
    void view.offsetWidth;
    view.classList.add('is-entering');
  }

  function setTextIfChanged(el, next) {
    const val = String(next ?? '');
    if (el && el.textContent !== val) el.textContent = val;
  }

  function ensureShell() {
    let view = shell.querySelector('#view');
    if (shellMounted && view && shell.querySelector('#live-rail')) {
      return view;
    }
    const evaluatorLink = `<a href="evaluate.html">${icon('sparkles', 17)}<span>CV Evaluator</span></a>`;
    const topLinks = TOP_NAV.map(([key, ic, label, badge]) => (key === 'evaluate' ? evaluatorLink : '') + renderNavLink(key, ic, label, '', badge)).join('');
    const libLinks = LIBRARY_NAV.map(([key, ic, label, badge]) => renderNavLink(key, ic, label, '', badge)).join('');
    const moreLinks = MORE_NAV.map(([key, ic, label]) => renderNavLink(key, ic, label, '')).join('');

    shell.innerHTML =
      `<aside class="rail" id="live-rail" aria-label="Workspace navigation">` +
        `<div class="brand">` +
          `<a href="index.html" aria-label="VERA website home"><img src="media/vera-logo.svg" width="126" alt="VERA"></a>` +
          `<button type="button" class="icon live-collapse-btn" data-action="collapse-rail" title="Collapse sidebar" aria-label="Collapse sidebar">${icon('panel-left', 16)}</button>` +
          `<button type="button" class="icon live-drawer-close" data-action="close-drawer" aria-label="Close navigation">${icon('x', 18)}</button>` +
        `</div>` +
        `<div class="org live-org" id="live-org" hidden>` +
          `<b id="live-org-initial" aria-hidden="true">V</b>` +
          `<span class="live-org-text"><strong id="live-org-name">Select workspace</strong><small id="live-org-sub">Live workspace</small></span>` +
          `${icon('chevron-down', 15)}` +
          `<select aria-label="Workspace" id="workspace"></select>` +
        `</div>` +
        `<nav id="live-rail-nav">` +
          topLinks +
          `<label>Library</label>` +
          libLinks +
          moreLinks +
        `</nav>` +
        `<button type="button" class="rail-user" data-action="account" aria-label="Account menu">` +
          `<b id="live-user-initials" aria-hidden="true">V</b>` +
          `<span><strong id="live-user-email">VERA</strong><small id="live-user-role">Account</small></span>` +
        `</button>` +
      `</aside>` +
      `<button type="button" class="live-backdrop" data-action="close-drawer" aria-label="Close navigation"></button>` +
      `<div class="work">` +
        `<header class="live-topbar">` +
          `<button type="button" class="icon live-menu-btn" data-action="toggle-drawer" aria-label="Open navigation" aria-expanded="${drawerOpen}" aria-controls="live-rail">${icon('menu', 18)}</button>` +
          `<button type="button" class="icon live-expand-btn" data-action="expand-rail" title="Expand sidebar" aria-label="Expand sidebar">${icon('panel-left', 16)}</button>` +
          `<div class="live-crumb" id="live-crumb">` +
            `<strong id="live-crumb-ws" hidden></strong>` +
            `<span class="live-crumb-sep" id="live-crumb-sep" aria-hidden="true" hidden>${icon('chevron-right', 14)}</span>` +
            `<span id="live-crumb-page">Workspace</span>` +
          `</div>` +
          `<div class="spacer"></div>` +
          `<div class="live-topbar-ws-actions" id="live-topbar-ws-actions" hidden>` +
            `<button type="button" class="icon live-icon-btn" data-action="global-search" title="Search (Ctrl+K)" aria-label="Search workspace">${icon('search', 18)}</button>` +
            `<button type="button" class="icon bell live-bell" data-action="notifications" title="Notifications" aria-label="Notifications">${icon('bell', 18)}<i class="live-bell-dot" data-badge-dot="notifications" hidden></i></button>` +
            `<span class="live-mode-pill">Live workspace</span>` +
          `</div>` +
          `<span id="live-auth-action"></span>` +
        `</header>` +
        `<main><div role="alert" id="live-alert"></div><div id="live-invitations"></div><div id="view" aria-live="polite"></div></main>` +
      `</div>`;

    shellMounted = true;
    lastWorkspacesSig = '';
    lastInvitationsSig = '';
    lastAuthState = null;

    if (pendingNotice) {
      const noticeEl = document.getElementById('notice');
      if (noticeEl) {
        noticeEl.textContent = pendingNotice;
        noticeEl.classList.toggle('is-error', pendingNoticeError);
        noticeEl.hidden = false;
      }
    }
    view = shell.querySelector('#view');
    return view;
  }

  function updateInvitations(invitations = []) {
    const host = shell.querySelector('#live-invitations');
    if (!host) return;
    const sig = invitations.map(o => `${o.id}:${o.name}:${o.role}:${o.expires_at}`).join('|');
    if (sig === lastInvitationsSig) return;
    lastInvitationsSig = sig;
    if (!invitations.length) {
      host.innerHTML = '';
      return;
    }
    host.innerHTML = panel('Workspace invitations', invitations.map(offer =>
      `<form data-invitation="${esc(offer.id)}"><strong>${esc(offer.name)}</strong>
        <p>Join as ${esc(offer.role)} · Expires ${esc(new Date(offer.expires_at).toLocaleString())}</p>
        ${submit('Accept invitation')}</form>`
    ).join(''));
  }

  function frame(workspaces = [], routeInfo = parseHash()) {
    lastWorkspaces = workspaces;
    const view = ensureShell();
    const navEl = shell.querySelector('#live-rail-nav');
    const prevScroll = navEl ? navEl.scrollTop : 0;

    const activeKey = activeNavForRoute(routeInfo.route);
    const pageTitle = ROUTE_TITLES[routeInfo.route] || 'Workspace';
    const userEmail = session?.user?.email || '';
    const userInitials = initials(userEmail || workspace?.name || 'V');
    const userRole = workspace ? String(workspace.role || '').replaceAll('_', ' ') : 'Account';
    const orgInitial = (workspace?.name || 'V').slice(0, 1).toUpperCase();
    const orgName = workspace?.name || 'Select workspace';
    const orgSub = workspace ? String(workspace.role || 'Live workspace').replaceAll('_', ' ') : 'Live workspace';

    shell.dataset.route = routeInfo.route;
    shell.classList.toggle('home-view', routeInfo.route === 'home');
    shell.classList.toggle('rail-collapsed', railCollapsed);
    shell.classList.toggle('drawer-open', drawerOpen);

    shell.querySelectorAll('[data-nav-key]').forEach(a => {
      const isCurrent = a.dataset.navKey === activeKey;
      if (a.classList.contains('current') !== isCurrent) {
        a.classList.toggle('current', isCurrent);
      }
      if (isCurrent) {
        if (a.getAttribute('aria-current') !== 'page') a.setAttribute('aria-current', 'page');
      } else if (a.hasAttribute('aria-current')) {
        a.removeAttribute('aria-current');
      }
    });

    const orgEl = shell.querySelector('#live-org');
    if (orgEl) {
      orgEl.hidden = !workspaces.length;
      if (workspaces.length) {
        setTextIfChanged(shell.querySelector('#live-org-initial'), orgInitial);
        setTextIfChanged(shell.querySelector('#live-org-name'), orgName);
        setTextIfChanged(shell.querySelector('#live-org-sub'), orgSub);
        const wsSelect = shell.querySelector('#workspace');
        if (wsSelect) {
          const sig = workspaces.map(w => `${w.workspace_id}:${w.name}:${w.role}`).join('|');
          if (sig !== lastWorkspacesSig) {
            lastWorkspacesSig = sig;
            const choices = workspaces.map(w =>
              `<option value="${esc(w.workspace_id)}">${esc(w.name)} · ${esc(w.role)}</option>`
            ).join('');
            wsSelect.innerHTML = `<option disabled value="">Select workspace</option>${choices}`;
          }
          const targetVal = workspace?.workspace_id || '';
          if (wsSelect.value !== targetVal) wsSelect.value = targetVal;
        }
      }
    }

    setTextIfChanged(shell.querySelector('#live-user-initials'), userInitials);
    setTextIfChanged(shell.querySelector('#live-user-email'), userEmail || 'VERA');
    setTextIfChanged(shell.querySelector('#live-user-role'), userRole);

    const crumbWs = shell.querySelector('#live-crumb-ws');
    const crumbSep = shell.querySelector('#live-crumb-sep');
    const crumbPage = shell.querySelector('#live-crumb-page');
    if (crumbWs) {
      crumbWs.hidden = !workspace;
      if (workspace) setTextIfChanged(crumbWs, workspace.name);
    }
    if (crumbSep) crumbSep.hidden = !workspace;
    setTextIfChanged(crumbPage, pageTitle);

    const wsActions = shell.querySelector('#live-topbar-ws-actions');
    if (wsActions) wsActions.hidden = !workspace;

    const authed = Boolean(session);
    if (authed !== lastAuthState) {
      lastAuthState = authed;
      const authAction = shell.querySelector('#live-auth-action');
      if (authAction) {
        authAction.innerHTML = authed
          ? `<button type="button" class="live-signout" id="logout">Sign out</button>`
          : link('sign-in.html', 'Sign in');
      }
    }

    applyCounts();
    if (navEl && navEl.scrollTop !== prevScroll) {
      navEl.scrollTop = prevScroll;
    }
    return view;
  }

  function routeErrorView(error) {
    const isAuth = error?.status === 401;
    const actions = isAuth
      ? link('sign-in.html', 'Return to sign in')
      : session
        ? `${link('#home', 'Back to Home')}${link('#jobs', 'Browse Job posts')}<button type="button" class="btn" id="live-retry">Retry</button>`
        : `<button type="button" class="btn primary" id="live-retry">Retry</button>${link('sign-in.html', 'Sign in')}`;
    return `<section class="panel live-empty-card">` +
      `<div class="live-empty-icon">${icon('help', 28)}</div>` +
      `<h1>${isAuth ? 'Sign in required' : 'Could not load this view'}</h1>` +
      `<p>${esc(error?.message || 'VERA could not process the request.')}</p>` +
      `<div class="actions">${actions}</div>` +
    `</section>`;
  }

  function notFoundView(route) {
    return `<section class="panel live-empty-card">` +
      `<div class="live-empty-icon">${icon('help', 28)}</div>` +
      `<h1>Page not found</h1>` +
      `<p>We could not find <code>#${esc(route)}</code> or the ID format is invalid.</p>` +
      `<div class="actions">${link('#home', 'Back to Home')}${link('#jobs', 'Browse Job posts')}</div>` +
    `</section>`;
  }

  async function evaluationFields() {
    if (workspace?.paid_access === false) {
      return '<p>Paid AI review requires approval from your VERA operator.</p>';
    }
    let policy;
    try {
      policy = await request('/api/config');
    } catch {
      return '<p>AI service status is unavailable. Reload this job to try again.</p>';
    }
    if (!policy.configured) return '<p role="status">' + esc(policy.reason) + '</p>';
    const health = await request(base + '/operations').catch(() => null);
    if (health && !health.worker) return '<p>No recent worker poll. Start the workspace evaluation worker and reload.</p>';
    return `<input type="hidden" name="provider" value="${esc(policy.provider)}">
      <input type="hidden" name="model" value="${esc(policy.model)}">
      <label>Résumés · PDF or DOCX, 50 MB total
      <input type="file" multiple accept=".pdf,.docx" name="resumes" required></label>
      <label class="choice"><input type="checkbox" name="confirm_paid" value="true" required>Send the job and résumés to ${esc(policy.provider)} (${esc(policy.model)}) for a paid evaluation</label>
      <label>Shortlist size<input type="number" min="3" max="50" name="top_n" value="10" required></label>
      <label class="choice"><input type="checkbox" name="enrich" value="true">Check external portfolio and GitHub links</label>` + submit('Start evaluation');
  }

  function results(data) {
    const candidates = (data.candidates || []).map(c => {
      const verdict = c.verdict;
      const evidence = Object.values(c.matches || {}).map(m =>
        `<p><strong>${esc(m.skill)}</strong> · ${esc(m.meta?.label || m.strength)} ${esc(m.source)}</p>
         ${(m.evidence || []).map(e => `<blockquote>${esc(e.quote)} · ${esc(e.source)}</blockquote>`).join('')}`
      ).join('');
      return `<details><summary>${esc(c.rank ?? '—')} · ${esc(c.display_name ?? c.candidate_label)} · ${esc(c.score ?? c.status)}</summary>
        <p>${esc(verdict || c.error_code)}</p>${evidence}</details>`;
    }).join('');
    const exportDenied = data.can_export === false;
    const disabledAttr = exportDenied ? ' disabled title="Export permission required — ask a hiring manager to grant export access"' : '';
    const exportHint = exportDenied
      ? '<small class="live-export-note">Exports are disabled for your current grant. Ask a hiring manager to allow exports (JSON, CSV, Excel).</small>'
      : '';
    const downloads =
      `<button class="btn" id="export"${disabledAttr}>Export JSON</button>` +
      `<button class="btn" id="export-csv" data-export-format="csv"${disabledAttr}>Export CSV</button>` +
      `<button class="btn" id="export-xlsx" data-export-format="xlsx"${disabledAttr}>Export Excel</button>`;
    const errors = (data.failed || []).map(f => `<article>${esc(f.name)} · ${esc(f.error)}</article>`).join('');
    return panel(`${data.total_reviewed} reviewed`, `<div class="actions">${downloads}</div>${exportHint}${candidates}${errors}`);
  }

  async function jobs() {
    const data = await request(base + '/jobs');
    const rows = data.jobs.map(j => `<a class="row" href="#job/${esc(j.job_id)}"><strong>${esc(j.title)}</strong>
      <span>${esc(j.status)} · v${esc(j.current_version)}</span></a>`).join('');
    const canCreate = ['owner', 'admin', 'hiring_manager', 'recruiter'].includes(workspace.role);
    return heading('Jobs', workspace.name, canCreate ? link('#new', 'Create job') : '') +
      panel('Your jobs', rows || '<article>No jobs available in this workspace.</article>');
  }

  function newJob(job) {
    const title = job ? 'New version' : 'Create job';
    const note = job ? 'Enter the full role and requirements for this draft.' : 'A new job starts as a restricted draft.';
    const allowSelfExport = !job && ['owner', 'admin', 'hiring_manager'].includes(workspace?.role);
    const exportOption = allowSelfExport
      ? '<label class="choice"><input type="checkbox" name="creator_can_export" value="true">Allow me to export evaluation results for this job</label>'
      : '';
    return heading(title, note) + panel('Job details', `<form id="new">
      ${job ? `<input type="hidden" name="expected_version" value="${job.current_version}">` : ''}
      <label>${job ? 'Role' : 'Job'} title<input required name="title" value="${esc(job?.title)}" maxlength="255"></label>
      <label>Location<input name="location"></label>
      <label>Responsibilities · one per line<textarea required name="responsibilities"></textarea></label>
      <label>Required skills · one per line<textarea required name="skills"></textarea></label>
      ${exportOption}
      ${submit('Save draft')}</form>`);
  }

  function describeJobAccess(job, ws) {
    const labels = {
      owner: 'Owner',
      admin: 'Admin',
      recruiter: 'Recruiter',
      hiring_manager: 'Hiring manager',
      job_recruiter: 'Job recruiter',
      interviewer: 'Interviewer',
      job_viewer: 'Job viewer',
      viewer: 'Viewer',
    };
    const rawRole = job?.grant?.job_role || (!job?.is_restricted ? ws?.role : null);
    const roleLabel = labels[rawRole] || (rawRole ? String(rawRole) : 'Restricted');
    const modeLabel = canWriteForJob(job) ? 'Can edit' : 'Read-only';
    const canExport = Boolean(
      job?.grant && job.grant.job_role !== 'interviewer' && job.grant.can_export
    );
    const exportLabel = canExport ? 'Export allowed' : 'Export denied';
    return `Your access: ${roleLabel} · ${modeLabel} · ${exportLabel}`;
  }

  function renderGrantsPanel(grants, memberships, isOpen = false) {
    const activeMembers = memberships.filter(m => m.is_active);
    const emailById = new Map(memberships.map(m => [m.user_id, m.email]));
    const rows = grants.map(g => {
      const label = emailById.get(g.user_id) || g.user_id;
      return `<div class="row"><div><strong>${esc(label)}</strong><br><small>${esc(g.job_role)} · Export ${g.can_export ? 'allowed' : 'denied'}</small></div><button type="button" class="btn" data-remove-grant="${esc(g.user_id)}">Remove</button></div>`;
    }).join('');
    const memberOptions = activeMembers.map(m =>
      `<option value="${esc(m.user_id)}">${esc(m.email)} · ${esc(m.role)}</option>`
    ).join('');
    const roleOptions = ['hiring_manager', 'job_recruiter', 'interviewer', 'job_viewer']
      .map(role => `<option value="${role}">${role}</option>`).join('');
    const grantForm = activeMembers.length
      ? `<form id="grant">
          <label>Workspace member<select name="user_id" required>${memberOptions}</select></label>
          <label>Job role<select name="job_role" required>${roleOptions}</select></label>
          <label class="choice"><input type="checkbox" name="can_export" value="true">Allow exports (JSON, CSV, Excel)</label>
          ${submit('Save grant')}</form>`
      : '<article>No active workspace members available.</article>';
    const teamLink = (WORKSPACE_ROLE_RANKS[workspace?.role] || 0) > 1
      ? '<div class="actions"><a class="btn" id="manage-team-link" href="#team">Manage workspace members →</a></div>'
      : '';
    return `<details class="panel" id="grants-panel"${isOpen ? ' open' : ''}><summary>Access &amp; export grants</summary><p id="grant-status" aria-live="polite"></p>${rows || '<article>No job grants configured.</article>'}${grantForm}${teamLink}</details>`;
  }

  function renderRunRow(r) {
    const counts = `${r.total_reviewed}/${r.total_submitted} reviewed` + (r.failed_count ? ` · ${r.failed_count} failed` : '');
    const created = r.created_at ? new Date(r.created_at).toLocaleString() : '—';
    return `<a class="row" data-run-id="${esc(r.run_id)}" href="#run/${esc(r.run_id)}"><div><strong>${esc(r.status)}</strong><br><small>${esc(r.provider)} · ${esc(r.model)} · ${esc(created)}</small></div><span>${esc(counts)} →</span></a>`;
  }

  function renderRunsPanel(jobId, runData) {
    const seen = new Set();
    const uniqueRuns = (runData.runs || []).filter(r => {
      if (!r?.run_id || seen.has(r.run_id)) return false;
      seen.add(r.run_id);
      return true;
    });
    const rows = uniqueRuns.map(renderRunRow).join('');
    const loadMore = runData.has_more && runData.next_cursor
      ? `<div class="actions"><button type="button" class="btn" id="load-more-runs" data-job-id="${esc(jobId)}" data-cursor="${esc(runData.next_cursor)}">Load more</button></div>`
      : '';
    return panel(
      'Evaluation runs',
      `<div id="runs-list">${rows || '<article>No evaluation runs yet.</article>'}</div><p id="runs-status" aria-live="polite"></p>${loadMore}`
    );
  }

  function applyJobTab(container, tab) {
    if (!container) return;
    container.querySelectorAll('[data-job-tab]').forEach(btn => {
      const active = btn.dataset.jobTab === tab;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
    });
    container.querySelectorAll('[data-job-section]').forEach(sec => {
      const allowed = (sec.dataset.jobSection || '').split(/\s+/).filter(Boolean);
      sec.hidden = !allowed.includes(tab);
    });
  }

  async function jobDetail(id, cursor, requestedTab) {
    const path = base + '/jobs/' + id;
    const [job, page, dashCands] = await Promise.all([
      request(path),
      request(path + '/applications' + (cursor ? '?cursor=' + encodeURIComponent(cursor) : '')),
      request(base + '/dashboard/candidates?job_id=' + encodeURIComponent(id) + '&limit=250').catch(() => null),
    ]);
    const pageApps = page.applications || [];
    const enrichedApps = (Array.isArray(dashCands?.candidates) && (dashCands.candidates.length || !pageApps.length))
      ? dashCands.candidates
      : pageApps;
    let runsPanel;
    try {
      const runData = await request(path + '/runs');
      runsPanel = renderRunsPanel(id, runData);
    } catch (err) {
      runsPanel = panel('Evaluation runs', `<article>${esc(err.message)}</article>`);
    }
    const versions = Array.isArray(job.versions) ? job.versions : [];
    const version = versions.find(v => v.version === job.current_version);
    const writer = canWriteForJob(job);
    const canManageGrants = job.grant?.job_role === 'hiring_manager' ||
      ((Boolean(job.grant) || !job.is_restricted) && ['owner', 'admin'].includes(workspace.role));
    const normalizedReqTab = requestedTab ? (JOB_TAB_ALIASES[String(requestedTab).toLowerCase()] || '') : '';
    const savedTab = currentTabByJob.get(id);
    const activeTab = VALID_JOB_TABS.has(normalizedReqTab)
      ? normalizedReqTab
      : (VALID_JOB_TABS.has(savedTab) ? savedTab : 'overview');
    currentTabByJob.set(id, activeTab);

    let grantsPanel = '';
    if (canManageGrants) {
      try {
        const [grantData, memberData] = await Promise.all([
          request(path + '/grants'),
          request(base + '/workspaces/' + workspace.workspace_id + '/memberships'),
        ]);
        grantsPanel = renderGrantsPanel(grantData.grants || [], memberData.memberships || [], keepGrantsOpen || activeTab === 'access');
        keepGrantsOpen = false;
      } catch (err) {
        grantsPanel = panel('Access & export grants', `<article>${esc(err.message)}</article>`);
      }
    }
    const settings = writer ? `<details class="panel"><summary>Manage job</summary>
      <form id="metadata"><input type="hidden" name="updated_at" value="${esc(job.updated_at)}"><label>Job title<input name="title" maxlength="255" value="${esc(job.title)}" required></label>
      <label>Status<select name="status">${['open', 'paused', 'closed', 'archived'].map(status =>
        `<option ${job.status === status ? 'selected' : ''}>${status}</option>`).join('')}</select></label>
      <label class="choice"><input type="checkbox" name="is_restricted" ${canManageGrants ? '' : 'disabled'} ${job.is_restricted ? 'checked' : ''}>Restrict access to people with job grants</label>
      ${submit('Update job')}</form>${link('#version/' + id, 'Create new version')}</details>` : '';
    const form = version ? `<form id="${version.status === 'approved' ? 'run' : 'approve'}">
      <input type="hidden" name="job_version_id" value="${esc(version.job_version_id)}">
      <input type="hidden" name="expected_version" value="${esc(version.version)}">
      ${version.status === 'approved' ? await evaluationFields() :
        `<p>${esc(version.role_title)} · ${esc(version.location)}</p>${job.grant?.job_role === 'hiring_manager' ? submit('Approve version ' + version.version) : 'A hiring manager must approve this draft.'}`}</form>` : '';
    const intake = writer && job.status === 'open' ? `<form id="intake">
      <label>Candidate reference<input name="reference" required maxlength="48" pattern="[a-zA-Z0-9_\\-]+" placeholder="CAND-1042"></label>
      <small>Use a unique code for this job, without names or contact details. Reusing a code opens the existing application.</small>
      ${submit('Add candidate')}</form>` : '';
    const rows = pageApps.map(a => `<a class="row" href="#sources/${esc(a.application_id)}"><strong>${esc(a.display_label)}</strong>
      <span>${esc(a.stage)} · ${esc(a.latest_status || 'No evaluation')} · Score ${esc(a.latest_score ?? '—')} · Sources →</span></a>
      ${writer ? link('#activity/' + id + '/' + a.application_id, 'Review and schedule') : ''}
      ${writer ? `<form class="actions" data-stage-id="${esc(a.application_id)}" data-updated="${esc(a.updated_at)}">
        <label>Stage for ${esc(a.display_label)}<select name="stage">${STAGE_LIST.map(stage =>
          `<option value="${stage}" ${a.stage === stage ? 'selected' : ''}>${stage}</option>`).join('')}</select></label>
        <button class="btn">Save stage</button></form>` : ''}`).join('');
    const next = page.next_cursor ? link('#job/' + id + '/' + encodeURIComponent(page.next_cursor), 'Next page') : '';
    const accessSummary = `<p id="job-access-summary">${esc(describeJobAccess(job, workspace))}</p>`;

    const vd = window.VERADashboard;
    const ctx = makeCtx();
    let analyticsHtml = '';
    if (vd?.buildJobAnalyticsHTML) {
      try {
        analyticsHtml = vd.buildJobAnalyticsHTML(job, enrichedApps, ctx);
      } catch (err) {
        analyticsHtml = panel('Job analytics', `<article>${esc(err.message || 'Analytics could not be rendered.')}</article>`);
      }
    }
    let pipelineHtml = '';
    if (vd?.buildPipelineBoardHTML) {
      try {
        pipelineHtml = vd.buildPipelineBoardHTML(job, enrichedApps, ctx);
      } catch (err) {
        pipelineHtml = panel('Pipeline', `<article>${esc(err.message || 'Pipeline board could not be rendered.')}</article>`);
      }
    } else {
      pipelineHtml = panel('Pipeline', `<article>Pipeline board unavailable. Use the Applications tab to update candidate stages.</article>`);
    }

    const tabStrip = `<div class="live-tabs" role="tablist" aria-label="Job sections">` +
      `<button type="button" class="live-tab" role="tab" data-job-tab="overview">Overview</button>` +
      `<button type="button" class="live-tab" role="tab" data-job-tab="pipeline">Pipeline</button>` +
      `<button type="button" class="live-tab" role="tab" data-job-tab="evaluations">Evaluations</button>` +
      `<button type="button" class="live-tab" role="tab" data-job-tab="applications">Applications</button>` +
      `<button type="button" class="live-tab" role="tab" data-job-tab="access">Access</button>` +
      `<button type="button" class="live-tab" role="tab" data-job-tab="tools">Tools</button>` +
    `</div>`;

    const accessSection = grantsPanel
      ? `<div data-job-section="overview access">${settings}${grantsPanel}</div>`
      : `<div data-job-section="overview access">${settings}</div><div data-job-section="access">${panel('Access & export grants', '<article>You do not have permission to manage grants for this job.</article>')}</div>`;

    const html =
      heading(job.title, version ? `Version ${version.version} · ${version.status}` : job.status, link('#jobs', 'All jobs')) +
      accessSummary +
      tabStrip +
      `<div class="live-job-view" data-job-id="${esc(id)}">` +
        `<div data-job-section="overview" id="job-analytics-slot">${analyticsHtml}</div>` +
        accessSection +
        `<div data-job-section="overview evaluations">${writer ? panel('Evaluation', form) : ''}${runsPanel}</div>` +
        `<div data-job-section="overview applications">${panel('Applications', intake + (rows || '<article>No applications yet.</article>') + next)}</div>` +
        `<div data-job-section="pipeline" id="job-pipeline-slot">${pipelineHtml}</div>` +
        `<div data-job-section="tools" id="job-tools-slot"><div class="panel"><article>Loading recruiting tools…</article></div></div>` +
      `</div>`;

    const bind = container => {
      const root = container.querySelector('.live-job-view');
      if (!root) return;
      let toolsLoaded = false;
      const loadTools = async () => {
        if (toolsLoaded) return;
        toolsLoaded = true;
        const slot = root.querySelector('#job-tools-slot');
        if (!slot) return;
        try {
          slot.innerHTML = await activities.view(id, null, workspace);
        } catch (err) {
          toolsLoaded = false;
          slot.innerHTML = panel('Tools', `<article>${esc(err.message)}</article>`);
        }
      };
      const bindPipeline = () => {
        const slot = root.querySelector('#job-pipeline-slot');
        if (slot && vd?.bindPipelineBoard) {
          try {
            vd.bindPipelineBoard(slot, job, enrichedApps, makeCtx(), () => render());
          } catch (err) {
            slot.innerHTML = panel('Pipeline', `<article>${esc(err.message || 'Pipeline controls unavailable.')}</article>`);
          }
        }
      };
      bindPipeline();
      applyJobTab(container, activeTab);
      if (activeTab === 'tools') loadTools();

      container.querySelectorAll('[data-job-tab]').forEach(btn => {
        btn.addEventListener('click', () => {
          const nextTab = btn.dataset.jobTab;
          currentTabByJob.set(id, nextTab);
          applyJobTab(container, nextTab);
          if (!cursor) {
            const nextHash = nextTab === 'overview' ? '#job/' + id : '#job/' + id + '/' + nextTab;
            if (location.hash !== nextHash) {
              history.replaceState(null, '', nextHash);
              lastRouteKey = `job|${id}|${nextTab === 'overview' ? '' : nextTab}|`;
            }
          }
          if (nextTab === 'access') {
            const grantsEl = root.querySelector('#grants-panel');
            if (grantsEl) grantsEl.open = true;
          }
          if (nextTab === 'tools') loadTools();
        });
      });
    };

    return { html, bind };
  }

  const WORKSPACE_ROLE_RANKS = { owner: 4, admin: 3, recruiter: 2, hiring_manager: 2, interviewer: 1, viewer: 1 };

  async function team(enabled) {
    const { memberships, sent_invitations = [] } = await request(base + '/workspaces/' + workspace.workspace_id + '/memberships');
    const actorRank = WORKSPACE_ROLE_RANKS[workspace.role] || 0;
    const assignableRoles = Object.keys(WORKSPACE_ROLE_RANKS)
      .filter(role => role !== 'owner' && WORKSPACE_ROLE_RANKS[role] < actorRank);
    const rows = memberships.map(m => {
      const targetRank = WORKSPACE_ROLE_RANKS[m.role] || 0;
      const canManage = m.user_id !== session?.user?.id && m.role !== 'owner' && actorRank > targetRank && assignableRoles.length > 0;
      const summary = `<div><strong>${esc(m.email)}</strong><br><small>${esc(m.role)} · ${m.is_active ? 'Active' : 'Inactive'}</small></div>`;
      if (!canManage) {
        return `<div class="row"><strong>${esc(m.email)}</strong><span>${esc(m.role)} · ${m.is_active ? 'Active' : 'Inactive'}</span></div>`;
      }
      const roleOpts = assignableRoles.map(role =>
        `<option value="${role}" ${m.role === role ? 'selected' : ''}>${role}</option>`
      ).join('');
      return `<div class="row">${summary}
        <form class="actions" data-member-form="${esc(m.user_id)}">
          <select name="role" aria-label="Role for ${esc(m.email)}">${roleOpts}</select>
          <label class="choice"><input type="checkbox" name="is_active" value="true" ${m.is_active ? 'checked' : ''}>Active</label>
          <button type="submit" class="btn">Update</button>
          <button type="button" class="btn" data-remove-member="${esc(m.user_id)}" data-member-email="${esc(m.email)}">Remove</button>
        </form></div>`;
    }).join('');
    const sent = sent_invitations.map(offer => `<div class="row"><div>
      <strong>${esc(offer.recipient)}</strong><small>${esc(offer.role)} · Expires ${esc(new Date(offer.expires_at).toLocaleString())}</small></div>
      <button type="button" class="btn" data-revoke-invitation="${esc(offer.id)}">Withdraw invitation</button></div>`).join('');
    const addForm = assignableRoles.length
      ? panel('Add workspace member', `<form id="member-add">
          <label>Existing user UUID<input name="user_id" required pattern="[a-fA-F0-9-]{36}" placeholder="00000000-0000-0000-0000-000000000000"></label>
          <label>Workspace role<select name="role" required>${assignableRoles.map(role => `<option value="${role}" ${role === 'viewer' ? 'selected' : ''}>${role}</option>`).join('')}</select></label>
          ${enabled ? '<label>Access method<select name="method"><option value="invite">Invite for 7 days</option><option value="direct">Add immediately</option></select></label><p>Invitations appear in the recipient’s workspace. No email is sent.</p>' : ''}
          ${submit(enabled ? 'Create invitation' : 'Add member')}</form>`)
      : '';
    return heading('Team', workspace.name, '<button class="btn" id="refresh-access">Refresh team</button>') +
      panel('Your account ID', `<article><label>Share this ID to receive invitations<input readonly value="${esc(session.user.id)}"></label></article>`) +
      panel('Workspace members', `<p id="team-status" aria-live="polite"></p>${rows || '<article>No members to display.</article>'}`) +
      (sent ? panel('Your pending invitations', sent) : '') + addForm;
  }

  async function sources(id) {
    const data = await request(base + '/applications/' + encodeURIComponent(id) + '/sources');
    let canWrite = false;
    if (data.job_id) {
      const job = await request(base + '/jobs/' + encodeURIComponent(data.job_id));
      canWrite = canWriteForJob(job);
    }
    activeSourcesAppId = id;
    const uploadPanel = canWrite
      ? panel('Attach a résumé', `<form id="source"><label>Source key<input required name="source_key" placeholder="resume"></label>
        <label>Résumé<input type="file" name="file" required accept=".pdf,.docx"></label>${submit('Upload source')}</form>`)
      : '';
    const backAction = data.job_id ? link('#job/' + data.job_id, 'Back to job') : '';
    const html = heading('Application sources', [data.display_label, data.job_title, data.stage].join(' · '), backAction) +
      panel('Evidence', `<p id="sources-status" aria-live="polite"></p><div id="sources-list">${renderSourcesListMarkup(data.sources || [], canWrite)}</div>`) +
      `<div id="purge-tasks-container">${renderPurgeTasksMarkup(id)}</div>` +
      uploadPanel;
    queueMicrotask(() => schedulePurgePoll(id));
    return html;
  }

  async function passages(id, version) {
    const data = await request(base + '/sources/' + id + '/versions/' + version + '/passages');
    return heading('Evidence passages', 'Source version ' + version) +
      (data.passages.length
        ? data.passages.map(p => panel(esc(p.section_title || p.section_kind), `<article>${esc(p.redacted_text)}</article>`)).join('')
        : panel('No passages available', '<p>This version has no redacted text to review. Check the source file or ask the hiring team to reindex it.</p>'));
  }

  function onboarding(me, canRequest, pending) {
    let creation = '';
    if (pending) {
      creation = panel('Setting up your workspace',
        `<article><p>${esc(pending)} is waiting for the workspace operator.
        You can leave this page and return later.</p></article>`);
    } else if (canRequest) {
      creation = panel('Create your first workspace', `<form id="first-workspace">
        <label>Workspace name<input name="name" required maxlength="200" autocomplete="organization"></label>
        <p>You will be its owner. Paid AI reviews require separate approval.</p>
        ${submit('Create workspace')}</form>`);
    }
    return heading('Workspace access', me.user.email) + creation +
      panel('Join an existing workspace', `<article>
        <label>Account ID<input readonly value="${esc(me.user.id)}"></label>
        <p>Share your ID with a team administrator, then check access for invitations or membership.</p>
        <button class="btn primary" id="refresh-access">Check access</button></article>`);
  }

  async function render(options = {}) {
    const forceAuth = Boolean((options && options.forceAuth) || forceNextAuth);
    forceNextAuth = false;
    clearTimeout(timer);
    clearSkeleton();
    stopPurgePolling();
    activeSourcesAppId = null;
    setDrawerOpen(false);
    const current = ++generation;
    const routeInfo = parseHash();
    const { route, id, cursor, sub, params } = routeInfo;
    const routeKey = `${route}|${id}|${cursor}|${params.get('tab') || ''}`;
    const isRouteChange = routeKey !== lastRouteKey;
    const hasCachedAuth = !forceAuth && Boolean(session && workspace && shellMounted);

    let view = frame(lastWorkspaces, routeInfo);
    const alertEl = shell.querySelector('[role=alert]');
    if (alertEl && isRouteChange) alertEl.textContent = '';

    try {
      if (location.protocol === 'file:') {
        clearSkeleton();
        view.textContent = 'Start the VERA server and open /web/ to connect to the backend.';
        return;
      }

      if (!hasCachedAuth) {
        if (isRouteChange) scheduleSkeleton(view, current);
        const me = await request(base + '/auth/me');
        const { workspaces, can_request_workspace, pending_workspace, invitations = [], invitations_enabled } = await request(base + '/workspaces');
        if (current !== generation) return;
        session = me;
        lastSessionCheckAt = Date.now();
        scheduleExpiryCheck(me.expires_at);
        workspace = workspaces.find(w => w.workspace_id === me.active_workspace_id);
        view = frame(workspaces, routeInfo);
        updateInvitations(invitations);
        lastInvitationsEnabled = invitations_enabled;
        if (!workspace) {
          clearSkeleton();
          if (workspaces.length === 1 && workspaces[0].role === 'owner' &&
              workspaces[0].slug?.startsWith('self-')) {
            await request(base + '/auth/workspace', { workspace_id: workspaces[0].workspace_id });
            if (current !== generation) return;
            if (route === 'home' || route === 'jobs') render({ forceAuth: true });
            else location.hash = 'home';
            return;
          }
          view.innerHTML = workspaces.length ? '<p>Select a workspace above.</p>' :
            onboarding(me, can_request_workspace, pending_workspace);
          lastRouteKey = routeKey;
          if (isRouteChange) animateViewEnter(view);
          if (pending_workspace) timer = setTimeout(() => render({ forceAuth: true }), 5000);
          return;
        }
      } else {
        revalidateSessionIfStale();
        if (isRouteChange) scheduleSkeleton(view, current);
      }

      refreshCounts();

      const validId = /^[a-f0-9-]+$/i.test(id);
      const vd = window.VERADashboard;
      const dashMethod = DASHBOARD_ROUTES[route];
      if (dashMethod && vd && typeof vd[dashMethod] === 'function') {
        clearSkeleton();
        const res = await vd[dashMethod](view, makeCtx(), { id, cursor, params });
        if (current !== generation) return;
        view.classList.remove('is-loading');
        if (typeof res === 'string') {
          view.innerHTML = res;
        }
        lastRouteKey = routeKey;
        if (isRouteChange) {
          animateViewEnter(view);
          window.scrollTo(0, 0);
        }
        return;
      }

      let html = '';
      let postBind = null;
      if (route === 'home' || route === 'jobs') {
        html = await jobs();
      } else if (route === 'team') {
        html = await team(lastInvitationsEnabled);
      } else if (route === 'operations') {
        html = await activities.view(null, null, workspace);
      } else if (route === 'activity' && validId) {
        html = await activities.view(id, cursor, workspace);
      } else if (route === 'sources' && validId) {
        html = await sources(id);
      } else if (route === 'passages' && validId && /^[0-9]+$/.test(cursor)) {
        html = await passages(id, cursor);
      } else if (route === 'new') {
        html = newJob();
      } else if (route === 'intake' && validId) {
        const job = await request(base + '/jobs/' + id);
        html = heading('Add candidate', job.title, link('#job/' + id, 'Back to job')) +
          panel('Manual intake', `<form id="intake" data-intake-job="${esc(id)}">
            <label>Candidate reference<input name="reference" required maxlength="48" pattern="[a-zA-Z0-9_\\-]+" placeholder="CAND-1042"></label>
            <small>Use a unique code for this job, without names or contact details. Reusing a code opens the existing application.</small>
            ${submit('Add candidate')}</form>`);
      } else if (route === 'version' && validId) {
        html = newJob(await request(base + '/jobs/' + id));
      } else if (route === 'job' && validId) {
        const decodedCursor = safeDecode(cursor);
        const decodedSub = safeDecode(sub);
        const aliasFromPath = JOB_TAB_ALIASES[decodedCursor.toLowerCase()];
        const appCursor = aliasFromPath
          ? (aliasFromPath === 'applications' && decodedSub ? decodedSub : null)
          : (decodedCursor || null);
        const requestedTab = params.get('tab') || aliasFromPath || '';
        const out = await jobDetail(id, appCursor, requestedTab);
        html = out.html;
        postBind = out.bind;
      } else if (route === 'run' && validId) {
        const run = await request(base + '/runs/' + id);
        if (current !== generation) return;
        const cancelled = run.task?.last_error_code === 'cancelled_by_user';
        html = heading('Evaluation', cancelled ? 'Cancelled' : run.status, link('#job/' + run.job_id, 'Back to job'));
        if (['completed', 'partial'].includes(run.status)) html += results(run);
        else if (['queued', 'running', 'processing', 'pending'].includes(run.status)) {
          html += '<p>Waiting for the evaluation worker. This page refreshes automatically.</p>';
          if (run.task?.state === 'queued' && run.task.attempts === 0 && canWriteForJob(await request(base + '/jobs/' + run.job_id))) {
            html += `<button class="btn" data-cancel-run="${esc(id)}" data-job="${esc(run.job_id)}">Cancel queued review</button>`;
          }
          timer = setTimeout(render, 4000);
        } else {
          html += panel('Review stopped', '<article>' + (cancelled ? 'Cancelled before processing.' : esc(run.task?.last_error_code || 'Check the evaluation worker.')) +
            '<p>To retry, attach the files again and confirm the current model and charges. Check prior usage first.</p>' +
            link('#job/' + run.job_id, 'Return to job for a new review') + '</article>');
        }
      } else {
        html = notFoundView(route + (id ? '/' + id : ''));
      }

      if (current === generation) {
        clearSkeleton();
        view.innerHTML = html;
        if (typeof postBind === 'function') postBind(view);
        lastRouteKey = routeKey;
        if (isRouteChange) {
          animateViewEnter(view);
          window.scrollTo(0, 0);
        }
      }
    } catch (error) {
      if (current !== generation) return;
      clearSkeleton();
      view.innerHTML = routeErrorView(error);
      lastRouteKey = '';
      showError(error);
    }
  }

  function notify(message, isError = false) {
    pendingNotice = message;
    pendingNoticeError = Boolean(isError);
    const notice = document.getElementById('notice');
    if (notice) {
      notice.textContent = message;
      notice.classList.toggle('is-error', pendingNoticeError);
      notice.hidden = false;
    }
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => {
      pendingNotice = '';
      pendingNoticeError = false;
      const current = document.getElementById('notice');
      if (current) {
        current.textContent = '';
        current.classList.remove('is-error');
        current.hidden = true;
      }
    }, 3200);
  }

  function showError(error) {
    const alert = shell.querySelector('[role=alert]');
    if (!alert) return;
    alert.textContent = error.message;
    alert.scrollIntoView({ block: 'center' });
  }

  async function action(control, task) {
    const current = generation;
    if (!control || control.disabled) return;
    control.disabled = true;
    const alert = shell.querySelector('[role=alert]');
    if (alert) alert.textContent = '';
    try { await task(); }
    catch (error) { if (current === generation) showError(error); }
    finally { control.disabled = false; }
  }

  const LIVE_FORM_IDS = new Set([
    'intake', 'first-workspace', 'metadata', 'member-add', 'grant', 'source', 'new', 'approve', 'run',
  ]);
  function isLiveForm(form) {
    if (!form) return false;
    return LIVE_FORM_IDS.has(form.id) || Boolean(
      form.dataset.record || form.dataset.stageId || form.dataset.invitation || form.dataset.memberForm
    );
  }

  shell.addEventListener('submit', event => {
    const form = event.target;
    if (!isLiveForm(form)) return;
    event.preventDefault();
    const data = new FormData(form);
    const values = Object.fromEntries(data);
    const id = form.dataset.intakeJob || parseHash().id;
    action(form.querySelector('button:not([type=button])'), async () => {
      if (form.dataset.record) {
        await activities.save(form, id, values);
      } else if (form.id === 'intake') {
        const result = await request(base + '/jobs/' + id + '/applications', { reference: values.reference });
        location.hash = 'sources/' + result.application_id;
      } else if (form.dataset.stageId) {
        await request(base + '/jobs/' + id + '/applications/' + form.dataset.stageId,
          { stage: values.stage, updated_at: form.dataset.updated }, 'PATCH');
        notify('Application stage saved.');
        render();
      } else if (form.id === 'first-workspace') {
        await request(base + '/workspaces', { name: values.name.trim() });
        render({ forceAuth: true });
      } else if (form.id === 'metadata') {
        if (!form.elements.is_restricted.disabled && !values.is_restricted) {
          const ok = await confirmAction(
            'Make job visible to workspace?',
            'Make this job and its applications visible to the entire workspace?',
            'Make visible'
          );
          if (!ok) return;
        }
        await request(base + '/jobs/' + id, { ...values, is_restricted: form.elements.is_restricted.checked }, 'PATCH');
        render();
      } else if (form.dataset.invitation) {
        await request(base + '/invitations/' + encodeURIComponent(form.dataset.invitation) + '/accept', {});
        notify('Invitation accepted.');
        if (parseHash().route === 'jobs') render({ forceAuth: true });
        else {
          forceNextAuth = true;
          lastRouteKey = '';
          location.hash = 'jobs';
        }
      } else if (form.id === 'member-add') {
        const invite = values.method === 'invite';
        const statusEl = shell.querySelector('#team-status');
        if (statusEl) statusEl.textContent = invite ? 'Creating invitation…' : 'Adding member…';
        try {
          await request(base + '/workspaces/' + workspace.workspace_id + (invite ? '/invitations' : '/memberships'), {
            user_id: values.user_id.trim(),
            role: values.role,
          });
          notify(invite ? 'Invitation created. Ask the recipient to refresh their workspace.' : 'Workspace member added.');
          render();
        } catch (err) {
          if (statusEl) statusEl.textContent = err.message;
          throw err;
        }
      } else if (form.dataset.memberForm) {
        const statusEl = shell.querySelector('#team-status');
        if (statusEl) statusEl.textContent = 'Updating member…';
        try {
          await request(
            base + '/workspaces/' + workspace.workspace_id + '/memberships/' + encodeURIComponent(form.dataset.memberForm),
            {
              role: values.role,
              is_active: Boolean(values.is_active),
            },
            'PATCH'
          );
          notify('Workspace member updated.');
          render();
        } catch (err) {
          if (statusEl) statusEl.textContent = err.message;
          throw err;
        }
      } else if (form.id === 'grant') {
        const statusEl = shell.querySelector('#grant-status');
        if (statusEl) statusEl.textContent = 'Saving grant…';
        const isInterviewer = values.job_role === 'interviewer';
        try {
          await request(base + '/jobs/' + id + '/grants', {
            user_id: values.user_id,
            job_role: values.job_role,
            can_export: isInterviewer ? false : Boolean(values.can_export),
          });
          if (statusEl) statusEl.textContent = 'Job grant saved.';
          notify('Job grant saved.');
          keepGrantsOpen = true;
          render();
        } catch (err) {
          if (statusEl) statusEl.textContent = err.message;
          throw err;
        }
      } else if (form.id === 'source') {
        data.set('kind', 'resume');
        await request(base + '/applications/' + id + '/sources', data);
        render();
      } else if (form.id === 'new') {
        if (!lines(values.skills).length || !lines(values.responsibilities).length) {
          throw new Error('Enter at least one skill and responsibility.');
        }
        const version = values.expected_version;
        const path = version ? '/jobs/' + id + '/versions' : '/jobs';
        const created = await request(base + path, {
          ...(version
            ? { role_title: values.title, expected_version: Number(version) }
            : { title: values.title, creator_can_export: Boolean(values.creator_can_export) }),
          location: values.location.trim() || null,
          responsibilities: lines(values.responsibilities),
          requirements: lines(values.skills).map((skill, i) => ({ id: 'req_' + (i + 1), skill, kind: 'must_have', weight: 10, aliases: [] }))
        });
        location.hash = 'job/' + created.job_id;
      } else if (form.id === 'approve') {
        await request(base + '/jobs/' + id + '/approve', { ...values, expected_version: Number(values.expected_version) });
        render();
      } else if (form.id === 'run') {
        data.set('enrich', values.enrich || 'false');
        form.dataset.key ||= crypto.randomUUID();
        data.set('idempotency_key', form.dataset.key);
        const run = await request(base + '/jobs/' + id + '/runs', data);
        location.hash = 'run/' + run.run_id;
      }
    });
  });

  shell.addEventListener('change', event => {
    if (event.target.form && isLiveForm(event.target.form)) delete event.target.form.dataset.key;
    if (event.target.form?.id === 'member-add' && event.target.name === 'method') {
      event.target.form.querySelector('button').textContent =
        event.target.value === 'invite' ? 'Create invitation' : 'Add member immediately';
    }
    if (event.target.form?.id === 'grant' && event.target.name === 'job_role') {
      const exportBox = event.target.form.elements.can_export;
      if (exportBox) {
        const isInterviewer = event.target.value === 'interviewer';
        exportBox.disabled = isInterviewer;
        if (isInterviewer) exportBox.checked = false;
      }
    }
    if (event.target.id === 'workspace') action(event.target, async () => {
      await request(base + '/auth/workspace', { workspace_id: event.target.value });
      lastCounts = {};
      lastRouteKey = '';
      channel?.postMessage('workspace-changed');
      if (parseHash().route === 'jobs') render({ forceAuth: true });
      else {
        forceNextAuth = true;
        location.hash = 'jobs';
      }
    });
  });

  shell.addEventListener('input', event => {
    if (event.target.id !== 'record-filter') return;
    const phrase = event.target.value.toLowerCase().trim();
    shell.querySelectorAll('.record').forEach(row => { row.hidden = !row.textContent.toLowerCase().includes(phrase); });
  });

  shell.addEventListener('click', event => {
    const actEl = event.target.closest('[data-action]');
    if (actEl) {
      const act = actEl.dataset.action;
      if (act === 'toggle-drawer') { setDrawerOpen(!drawerOpen); return; }
      if (act === 'close-drawer') { setDrawerOpen(false); return; }
      if (act === 'collapse-rail') { setRailCollapsed(true); return; }
      if (act === 'expand-rail') { setRailCollapsed(false); return; }
      if (act === 'account') { openAccountModal(); return; }
      if (act === 'global-search') {
        if (window.VERADashboard?.openGlobalSearch) {
          window.VERADashboard.openGlobalSearch(makeCtx());
        } else {
          notify('Search is loading…');
        }
        return;
      }
      if (act === 'notifications') {
        if (window.VERADashboard?.openNotifications) {
          window.VERADashboard.openNotifications(makeCtx(), actEl);
        } else {
          notify('Notifications are loading…');
        }
        return;
      }
      if (act === 'quick-add-candidate') {
        if (window.VERADashboard?.openAddCandidateModal) {
          window.VERADashboard.openAddCandidateModal(makeCtx(), null, () => {
            refreshCounts();
            render();
          });
        } else {
          go('#jobs');
        }
        return;
      }
    }

    const button = event.target.closest('button');
    if (!button) return;

    if (button.dataset.revokeInvitation) action(button, async () => {
      const ok = await confirmAction('Withdraw invitation?', 'This pending invitation will no longer be valid.', 'Withdraw');
      if (!ok) return;
      await request(base + '/workspaces/' + workspace.workspace_id + '/invitations/' +
        encodeURIComponent(button.dataset.revokeInvitation), null, 'DELETE');
      notify('Invitation withdrawn.');
      render();
    });
    if (button.dataset.operation) action(button, () => activities.change(button, parseHash().id));
    if (button.dataset.cancelRun) action(button, async () => {
      const ok = await confirmAction('Cancel queued review?', 'Cancel this queued review and remove its staged uploads?', 'Cancel review');
      if (!ok) return;
      await request(base + '/jobs/' + button.dataset.job + '/runs/' + button.dataset.cancelRun + '/cancel', {});
      render();
    });
    if (button.id === 'refresh-access' || button.id === 'live-retry') render({ forceAuth: true });
    if (button.id === 'load-more-runs') action(button, async () => {
      const jobId = button.dataset.jobId;
      const cursor = button.dataset.cursor;
      if (!jobId || !cursor) return;
      const statusEl = shell.querySelector('#runs-status');
      const listEl = shell.querySelector('#runs-list');
      if (statusEl) statusEl.textContent = 'Loading more runs…';
      try {
        const nextData = await request(base + '/jobs/' + encodeURIComponent(jobId) + '/runs?cursor=' + encodeURIComponent(cursor));
        if (listEl) {
          const existing = new Set([...listEl.querySelectorAll('[data-run-id]')].map(el => el.dataset.runId));
          const toAppend = (nextData.runs || []).filter(r => {
            if (!r?.run_id || existing.has(r.run_id)) return false;
            existing.add(r.run_id);
            return true;
          });
          if (toAppend.length) {
            listEl.insertAdjacentHTML('beforeend', toAppend.map(renderRunRow).join(''));
          }
        }
        if (statusEl) statusEl.textContent = '';
        if (nextData.has_more && nextData.next_cursor) {
          button.dataset.cursor = nextData.next_cursor;
        } else {
          button.remove();
        }
      } catch (err) {
        if (statusEl) statusEl.textContent = err.message;
        throw err;
      }
    });
    if (button.dataset.removeMember) action(button, async () => {
      const email = button.dataset.memberEmail || button.dataset.removeMember;
      const ok = await confirmAction('Remove member?', `Remove ${email} from this workspace?`, 'Remove');
      if (!ok) return;
      const statusEl = shell.querySelector('#team-status');
      if (statusEl) statusEl.textContent = 'Removing member…';
      try {
        await request(
          base + '/workspaces/' + workspace.workspace_id + '/memberships/' + encodeURIComponent(button.dataset.removeMember),
          null,
          'DELETE'
        );
        notify('Workspace member removed.');
        render();
      } catch (err) {
        if (statusEl) statusEl.textContent = err.message;
        throw err;
      }
    });
    if (button.dataset.removeGrant) action(button, async () => {
      const jobId = parseHash().id;
      const statusEl = shell.querySelector('#grant-status');
      if (statusEl) statusEl.textContent = 'Removing grant…';
      try {
        await request(base + '/jobs/' + jobId + '/grants/' + encodeURIComponent(button.dataset.removeGrant), null, 'DELETE');
        if (statusEl) statusEl.textContent = 'Job grant removed.';
        notify('Job grant removed.');
        keepGrantsOpen = true;
        render();
      } catch (err) {
        if (statusEl) statusEl.textContent = err.message;
        throw err;
      }
    });
    if (button.dataset.reindexSource) action(button, async () => {
      const sourceId = button.dataset.reindexSource;
      const version = button.dataset.reindexVersion;
      const sourceKey = button.dataset.sourceKey || sourceId;
      const appId = parseHash().id;
      const statusEl = shell.querySelector('#sources-status');
      if (statusEl) statusEl.textContent = `Reindexing ${sourceKey}…`;
      try {
        const res = await request(
          base + '/sources/' + encodeURIComponent(sourceId) + '/versions/' + encodeURIComponent(version) + '/reindex',
          {}
        );
        const reindexedText = res.reindexed ? 'yes' : 'no';
        const msg = `Reindexed ${sourceKey} v${res.version}: ${res.processing_state} · ${res.passage_count} passages (reindexed: ${reindexedText}).`;
        if (statusEl) statusEl.textContent = msg;
        notify('Source reindexed.');
        if (appId && activeSourcesAppId === appId) {
          await refreshActiveSourcesList(appId).catch(() => {});
        }
      } catch (err) {
        if (statusEl) statusEl.textContent = err.message;
        throw err;
      }
    });
    if (button.dataset.purgeSource) action(button, async () => {
      const sourceId = button.dataset.purgeSource;
      const sourceKey = button.dataset.sourceKey || sourceId;
      const appId = parseHash().id;
      const ok = await confirmAction(
        `Purge "${sourceKey}"?`,
        'This action is irreversible and immediately revokes the source.',
        'Purge source'
      );
      if (!ok) return;
      const statusEl = shell.querySelector('#sources-status');
      if (statusEl) statusEl.textContent = `Purging ${sourceKey}…`;
      try {
        const res = await request(
          base + '/sources/' + encodeURIComponent(sourceId),
          null,
          'DELETE'
        );
        const row = shell.querySelector(`#sources-list [data-source-id="${CSS.escape(sourceId)}"]`);
        if (row) row.remove();
        const listEl = shell.querySelector('#sources-list');
        if (listEl && !listEl.querySelector('[data-source-id]')) {
          listEl.innerHTML = '<article>No sources registered.</article>';
        }
        const taskMap = getAppPurgeTasks(appId);
        taskMap.set(res.purge_task_id, {
          purge_task_id: res.purge_task_id,
          source_id: res.source_id,
          source_key: sourceKey,
          job_id: res.job_id,
          state: res.state,
          status_url: res.status_url,
          warning: '',
        });
        updatePurgeTasksDom(appId);
        if (statusEl) statusEl.textContent = `Purge ${res.state} for ${sourceKey}.`;
        notify(`Source purge ${res.state}.`);
        try {
          await refreshWorkspaceRevision();
          await refreshActiveSourcesList(appId);
          schedulePurgePoll(appId);
        } catch (refreshErr) {
          const tracked = taskMap.get(res.purge_task_id);
          if (tracked) tracked.warning = refreshErr.message || 'Could not refresh workspace authorization.';
          updatePurgeTasksDom(appId);
          if (statusEl) statusEl.textContent = `Purge ${res.state} for ${sourceKey}, but failed to refresh authorization: ${refreshErr.message}`;
        }
      } catch (err) {
        if (statusEl) statusEl.textContent = err.message;
        throw err;
      }
    });
    if (button.id === 'logout') action(button, async () => {
      await request(base + '/auth/logout', {});
      channel?.postMessage('signed-out');
      endSession(false);
    });
    if (button.id === 'export') action(button, async () => {
      const data = await request(base + '/runs/' + parseHash().id + '/export');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
      a.download = 'evaluation.json';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    if (button.dataset.exportFormat) action(button, async () => {
      const runId = parseHash().id;
      const fmt = button.dataset.exportFormat;
      const headers = {};
      if (workspace) {
        headers['X-Workspace-Id'] = workspace.workspace_id;
        headers['X-Expected-Permission-Revision'] = String(workspace.permission_revision);
      }
      const response = await fetch(
        base + '/runs/' + encodeURIComponent(runId) + '/export?format=' + encodeURIComponent(fmt),
        { method: 'GET', headers, credentials: 'same-origin', cache: 'no-store' }
      );
      if (response.status === 401) {
        endSession(Boolean(session));
        throw new Error('Please sign in again.');
      }
      if (!response.ok) {
        const errData = await response.json().catch(() => null);
        throw new Error(errData?.error?.message || errData?.error || 'VERA could not export the evaluation.');
      }
      const blob = await response.blob();
      const disposition = response.headers.get('Content-Disposition') || '';
      const match = disposition.match(/filename="([^"]+)"/i);
      const filename = match ? match[1] : `vera-run-${runId}.${fmt}`;
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      notify(`${fmt.toUpperCase()} export downloaded.`);
    });
  });

  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      if (!workspace || !window.VERADashboard?.openGlobalSearch) return;
      event.preventDefault();
      window.VERADashboard.openGlobalSearch(makeCtx());
      return;
    }
    if (event.key === 'Escape' && drawerOpen) {
      setDrawerOpen(false);
    }
  });

  window.addEventListener('hashchange', () => render());
  window.addEventListener('pagehide', stopPurgePolling);
  window.addEventListener('pageshow', e => { if (e.persisted) render({ forceAuth: true }); });
  render({ forceAuth: true });
})();

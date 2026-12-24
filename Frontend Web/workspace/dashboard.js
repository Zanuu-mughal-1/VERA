/* VERA Live Dashboard Modules (window.VERADashboard)
 * Powers all live authenticated views using /api/v1/dashboard/* and existing /api/v1/* endpoints.
 * All dynamic strings are escaped via ctx.esc(). Zero conflict with ?demo=1 preview mode.
 */
(() => {
  'use strict';

  const DEFAULT_STAGES = [
    'submitted', 'screened', 'shortlisted', 'interviewing',
    'offer', 'hired', 'rejected', 'withdrawn'
  ];
  const DEFAULT_STAGE_COLORS = {
    submitted: '#98a6a0',
    screened: '#6ca8ec',
    shortlisted: '#4f7ed9',
    interviewing: '#8f6ed5',
    offer: '#e6a83a',
    hired: '#158f65',
    rejected: '#d15c50',
    withdrawn: '#b4bcb8'
  };
  const VERDICT_ORDER = ['Strong Match', 'Moderate Match', 'Weak Match', 'Disqualified'];
  const VERDICT_COLORS = {
    'Strong Match': '#00bc7d',
    'Moderate Match': '#f3b744',
    'Weak Match': '#eb824b',
    'Disqualified': '#df594b'
  };
  const KIND_LABELS = {
    review: 'Application review',
    list: 'Shortlist',
    referral: 'Referral',
    offer: 'Offer',
    outreach: 'Outreach',
    interview: 'Interview',
    call: 'Call',
    note: 'Note',
    career: 'Career posting',
    report: 'Saved report',
    search: 'Saved search',
    preferences: 'Preferences',
    retention: 'Retention policy',
    subscription: 'Subscription',
    reward: 'Referral reward'
  };

  /* ── Helpers ────────────────────────────────────────────────────────── */
  const stagesOf = ctx => Array.isArray(ctx?.STAGE_LIST) && ctx.STAGE_LIST.length ? ctx.STAGE_LIST : DEFAULT_STAGES;
  const stageColor = (ctx, stage) => ctx?.stageColors?.[stage] || DEFAULT_STAGE_COLORS[stage] || '#98a6a0';
  const stageLabel = (ctx, stage) => {
    if (typeof ctx?.stageLabel === 'function') return ctx.stageLabel(stage);
    const s = String(stage || '');
    return s ? s.charAt(0).toUpperCase() + s.slice(1).replaceAll('_', ' ') : 'Unknown';
  };
  const esc = (ctx, v) => (ctx?.esc ? ctx.esc(v) : String(v ?? '')
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#39;'));

  const ic = (ctx, name, size = 16) => {
    if (typeof ctx?.icon === 'function') {
      const out = ctx.icon(name, size);
      if (out && String(out).includes('<svg')) return out;
    }
    const icons = (typeof veraIcons !== 'undefined' && veraIcons) || window.VERAIcons || window.veraIcons || {};
    let path = icons[name];
    if (!path && typeof name === 'string') {
      const lower = name.toLowerCase();
      const key = Object.keys(icons).find(k => k.toLowerCase() === lower);
      if (key) path = icons[key];
    }
    if (!path) {
      return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true"><circle cx="12" cy="12" r="4"/></svg>`;
    }
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
  };

  async function api(ctx, path, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const fetchOpts = { method };
    if (opts.body !== undefined) {
      fetchOpts.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
      fetchOpts.headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    } else if (opts.headers) {
      fetchOpts.headers = opts.headers;
    }
    return ctx.api(path, fetchOpts);
  }

  const initials = str => {
    const raw = String(str || '?').trim();
    const numMatch = raw.match(/^(?:CAND|[A-Z]{2,6})[-_](\d+)$/i);
    if (numMatch) return numMatch[1].slice(-2).padStart(2, '0');
    const parts = raw.split(/[\s._-]+/).filter(Boolean);
    return (parts.slice(0, 2).map(p => p[0]).join('') || '?').toUpperCase();
  };
  const colorIdx = str => {
    let h = 0;
    const s = String(str || '');
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return h % 5;
  };
  const avatar = (ctx, label, lg = false) =>
    `<span class="vd-avatar vd-c${colorIdx(label)}${lg ? ' vd-avatar-lg' : ''}">${esc(ctx, initials(label))}</span>`;

  const fmtDate = (ctx, iso) => {
    if (!iso) return '—';
    if (typeof ctx?.fmtDate === 'function') return ctx.fmtDate(iso);
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
  };
  const fmtShortDate = iso => {
    if (!iso) return '';
    const s = String(iso);
    const d = new Date(s.length === 10 ? s + 'T12:00:00' : s);
    return Number.isNaN(d.getTime()) ? s : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  };
  const fmtTime = (ctx, iso) => {
    if (!iso) return '';
    if (typeof ctx?.fmtTime === 'function') return ctx.fmtTime(iso);
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' });
  };
  const fmtDateTime = (ctx, iso) => {
    if (!iso) return '—';
    if (typeof ctx?.fmtDateTime === 'function') return ctx.fmtDateTime(iso);
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  };
  const relTime = (ctx, iso) => {
    if (!iso) return '';
    if (typeof ctx?.relTime === 'function') return ctx.relTime(iso);
    const diff = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
    if (Number.isNaN(diff)) return '';
    if (diff < 60) return 'just now';
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    if (diff < 86400 * 14) return `${Math.floor(diff / 86400)}d ago`;
    return fmtShortDate(iso);
  };

  const badgeClass = val => {
    const s = String(val || '').toLowerCase();
    if (s.includes('strong match')) return 'vd-badge-strong';
    if (s.includes('moderate')) return 'vd-badge-moderate';
    if (s.includes('weak')) return 'vd-badge-weak';
    if (s.includes('disqual')) return 'vd-badge-disqualified';
    if (['open', 'hired', 'approved', 'completed', 'sent', 'published'].includes(s)) return 'vd-badge-' + s;
    if (['interviewing', 'scheduled', 'shortlisted', 'active'].includes(s)) return 'vd-badge-' + s;
    if (['offer', 'screened', 'saved'].includes(s)) return 'vd-badge-' + s;
    if (['draft', 'submitted', 'pending'].includes(s)) return 'vd-badge-' + s;
    if (['rejected', 'cancelled', 'failed'].includes(s)) return 'vd-badge-' + s;
    if (['closed', 'withdrawn'].includes(s)) return 'vd-badge-' + s;
    return '';
  };
  const badge = (ctx, text, extra = '') =>
    `<span class="vd-badge ${badgeClass(text)} ${extra}">${esc(ctx, text || '—')}</span>`;

  const scoreChip = (ctx, score) => {
    if (score === null || score === undefined || Number.isNaN(Number(score))) {
      return `<span class="vd-score">—</span>`;
    }
    const n = Math.round(Number(score));
    const cls = n >= 80 ? 'vd-score-hi' : n >= 60 ? 'vd-score-mid' : 'vd-score-lo';
    return `<span class="vd-score ${cls}">${esc(ctx, n)}</span>`;
  };

  const pipelineStrip = (ctx, counts = {}) => {
    const stages = stagesOf(ctx);
    const total = stages.reduce((a, s) => a + Number(counts[s] || 0), 0);
    if (!total) return `<div class="vd-strip" title="No candidates yet"></div>`;
    return `<div class="vd-strip" role="img" aria-label="Pipeline distribution">${stages.map(s => {
      const n = Number(counts[s] || 0);
      if (!n) return '';
      return `<i title="${esc(ctx, stageLabel(ctx, s))}: ${n}" style="flex:${n};background:${stageColor(ctx, s)}"></i>`;
    }).join('')}</div>`;
  };

  const emptyState = (ctx, iconName, title, text, ctaHtml = '') =>
    `<div class="vd-empty"><div class="vd-empty-icon">${ic(ctx, iconName, 20)}</div><strong>${esc(ctx, title)}</strong><p>${esc(ctx, text)}</p>${ctaHtml}</div>`;

  const loadingState = (ctx, label = 'Loading workspace data…', variant = 'default') => {
    const skelHeader = `<div class="vd-skel-head"><div class="vd-skel-head-l"><div class="vd-skel-bar vd-skel-title"></div><div class="vd-skel-bar vd-skel-sub"></div></div><div class="vd-skel-actions"><div class="vd-skel-bar vd-skel-btn"></div><div class="vd-skel-bar vd-skel-btn"></div></div></div>`;
    const skelMetrics = `<div class="vd-metrics">${Array.from({ length: 4 }, () => `<div class="vd-metric vd-skel-card"><div class="vd-skel-bar" style="width:52%;height:13px"></div><div class="vd-skel-bar" style="width:38%;height:30px;margin-top:12px"></div><div class="vd-skel-bar" style="width:64%;height:11px;margin-top:10px"></div></div>`).join('')}</div>`;
    const skelRows = (n = 5) => `<div class="vd-skel-rows">${Array.from({ length: n }, () => `<div class="vd-skel-row"><div class="vd-skel-bar vd-skel-av"></div><div class="vd-skel-row-main"><div class="vd-skel-bar" style="width:36%;height:13px"></div><div class="vd-skel-bar" style="width:22%;height:10px;margin-top:6px"></div></div><div class="vd-skel-bar" style="width:68px;height:22px;border-radius:99px"></div></div>`).join('')}</div>`;
    const skelToolbar = `<div class="vd-skel-toolbar"><div class="vd-skel-bar" style="width:240px;height:36px;border-radius:9px"></div><div class="vd-skel-bar" style="width:190px;height:34px;border-radius:9px"></div></div>`;
    let body = '';
    if (variant === 'home') {
      body = `${skelMetrics}
        <div class="vd-grid-dash">
          <div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:34%;height:16px"></div><div class="vd-skel-bar vd-skel-chart"></div></div>
          <div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:40%;height:16px;margin-bottom:14px"></div>${skelRows(4)}</div>
        </div>
        <div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:24%;height:16px;margin-bottom:14px"></div>${skelRows(4)}</div>`;
    } else if (variant === 'reports') {
      body = `${skelMetrics}
        <div class="vd-grid-dash">
          <div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:34%;height:16px"></div><div class="vd-skel-bar vd-skel-chart"></div></div>
          <div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:44%;height:16px;margin-bottom:14px"></div>${skelRows(4)}</div>
        </div>
        <div class="vd-grid-2">
          <div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:42%;height:16px;margin-bottom:14px"></div>${skelRows(3)}</div>
          <div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:42%;height:16px;margin-bottom:14px"></div>${skelRows(3)}</div>
        </div>`;
    } else if (variant === 'split') {
      body = `${skelToolbar}
        <div class="vd-split vd-skel-split">
          <div class="vd-split-list">${skelRows(6)}</div>
          <div class="vd-split-detail"><div class="vd-skel-bar" style="width:48%;height:22px"></div><div class="vd-skel-bar" style="width:32%;height:13px;margin-top:10px"></div><div class="vd-skel-bar" style="width:100%;height:88px;margin-top:22px;border-radius:12px"></div><div class="vd-skel-bar" style="width:86%;height:14px;margin-top:16px"></div><div class="vd-skel-bar" style="width:72%;height:14px;margin-top:10px"></div></div>
        </div>`;
    } else if (variant === 'calendar') {
      body = `<div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:26%;height:18px;margin-bottom:16px"></div><div class="vd-skel-cal">${Array.from({ length: 28 }, () => `<div class="vd-skel-cal-cell"><div class="vd-skel-bar" style="width:22px;height:14px"></div></div>`).join('')}</div></div>`;
    } else if (variant === 'sourcing') {
      body = `<div class="vd-skel-bar" style="width:100%;height:136px;border-radius:16px;margin-bottom:20px"></div><div class="vd-panel vd-skel-panel">${skelRows(5)}</div>`;
    } else if (variant === 'offers') {
      body = `${skelMetrics}<div class="vd-panel vd-skel-panel">${skelRows(5)}</div>`;
    } else if (variant === 'notes') {
      body = `${skelToolbar}<div class="vd-grid-equal">${Array.from({ length: 3 }, () => `<div class="vd-panel vd-skel-panel" style="margin-bottom:0"><div class="vd-skel-bar" style="width:48%;height:14px"></div><div class="vd-skel-bar" style="width:94%;height:12px;margin-top:16px"></div><div class="vd-skel-bar" style="width:80%;height:12px;margin-top:8px"></div><div class="vd-skel-bar" style="width:58%;height:12px;margin-top:8px"></div></div>`).join('')}</div>`;
    } else if (variant === 'settings') {
      body = `<div class="vd-settings-grid"><div class="vd-settings-nav">${Array.from({ length: 5 }, () => `<div class="vd-skel-bar" style="width:100%;height:34px;border-radius:9px;margin-bottom:4px"></div>`).join('')}</div><div class="vd-panel vd-skel-panel"><div class="vd-skel-bar" style="width:30%;height:18px;margin-bottom:18px"></div><div class="vd-skel-bar" style="width:100%;height:38px;border-radius:9px;margin-bottom:14px"></div><div class="vd-skel-bar" style="width:130px;height:36px;border-radius:10px"></div></div></div>`;
    } else if (variant === 'table') {
      body = `${skelToolbar}<div class="vd-panel vd-skel-panel">${skelRows(6)}</div>`;
    } else {
      body = `<div class="vd-panel vd-skel-panel">${skelRows(4)}</div>`;
    }
    return `<div class="vd-wrap vd-skel-wrap" role="status" aria-busy="true" aria-label="${esc(ctx, label)}">${skelHeader}${body}<span class="vd-sr-only">${esc(ctx, label)}</span></div>`;
  };

  /* Per-container async render guard so rapid tab switches never overwrite the active view */
  const renderTokens = new WeakMap();
  const nextRenderToken = el => {
    const next = (renderTokens.get(el) || 0) + 1;
    renderTokens.set(el, next);
    return next;
  };
  const isCurrentRender = (el, token) => renderTokens.get(el) === token;
  const markRefreshing = (el, active) => {
    if (!el || !el.classList) return;
    const wrap = el.querySelector ? el.querySelector('.vd-wrap') : null;
    if (wrap && wrap.classList) wrap.classList.toggle('vd-is-refreshing', Boolean(active));
  };

  const errorBox = (ctx, err) =>
    `<div class="vd-wrap"><div class="vd-error-box"><strong>Could not load view</strong><div style="margin-top:4px">${esc(ctx, err?.message || String(err || 'Unexpected error'))}</div></div></div>`;

  const heading = (ctx, title, sub = '', actionsHtml = '') =>
    `<div class="vd-head"><div class="vd-head-text"><h1>${esc(ctx, title)}</h1>${sub ? `<p>${esc(ctx, sub)}</p>` : ''}</div>${actionsHtml ? `<div class="vd-actions">${actionsHtml}</div>` : ''}</div>`;

  const modalShell = (ctx, title, bodyHtml, footHtml = '') =>
    `<div class="vd-modal-head"><h2 id="dialogTitle">${esc(ctx, title)}</h2><button type="button" class="vd-btn vd-btn-icon vd-btn-ghost" data-vd-close aria-label="Close">${ic(ctx, 'X', 16)}</button></div>
     <div class="vd-modal-body">${bodyHtml}</div>
     ${footHtml ? `<div class="vd-modal-foot">${footHtml}</div>` : ''}`;

  const bindClose = ctx => {
    const dlg = document.getElementById('modal');
    if (!dlg) return;
    dlg.querySelectorAll('[data-vd-close]').forEach(btn => {
      btn.addEventListener('click', () => ctx.closeModal());
    });
  };

  const isSameDay = (a, b) =>
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

  const localDatetimeDefault = (offsetHours = 24) => {
    const d = new Date(Date.now() + offsetHours * 3600000);
    d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15, 0, 0);
    const pad = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  };

  const downloadFile = (filename, content, mime) => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([content], { type: mime }));
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };

  const copyText = async (ctx, text) => {
    try {
      await navigator.clipboard.writeText(text);
      ctx.notice('Copied to clipboard.');
    } catch {
      ctx.notice('Clipboard access unavailable.', true);
    }
  };

  /* Helper to perform record lifecycle mutations on /api/v1/[jobs/:id/]operations */
  async function operateRecord(ctx, rec, action, confirmMsg) {
    if (confirmMsg) {
      const ok = await ctx.confirmAction('Confirm action', confirmMsg, action.charAt(0).toUpperCase() + action.slice(1));
      if (!ok) return false;
    }
    const basePath = rec.job_id
      ? `/api/v1/jobs/${encodeURIComponent(rec.job_id)}/operations`
      : '/api/v1/operations';
    await api(ctx, basePath, {
      method: 'POST',
      body: {
        action,
        id: rec.record_id,
        revision: rec.revision,
        confirm: true
      }
    });
    ctx.notice(`Record updated (${action}).`);
    if (typeof ctx.refreshCounts === 'function') ctx.refreshCounts();
    return true;
  }

  function recordActionButtons(ctx, rec) {
    const btns = [];
    if (rec.state === 'draft' && ['outreach', 'offer', 'reward', 'subscription'].includes(rec.kind)) {
      btns.push(`<button type="button" class="vd-btn vd-btn-sm vd-btn-green" data-rec-act="approve" data-rec-id="${esc(ctx, rec.record_id)}">${ic(ctx, 'Check', 13)}Approve</button>`);
    }
    if (['approved', 'scheduled'].includes(rec.state) && (!rec.delivery || rec.delivery === 'failed') && ['outreach', 'offer', 'interview', 'call', 'reward', 'subscription'].includes(rec.kind)) {
      btns.push(`<button type="button" class="vd-btn vd-btn-sm" data-rec-act="send" data-rec-id="${esc(ctx, rec.record_id)}">${ic(ctx, 'Send', 13)}${rec.delivery === 'failed' ? 'Retry' : 'Send'}</button>`);
    }
    if ((rec.kind === 'interview' && rec.delivery === 'booked') || (rec.kind === 'subscription' && rec.delivery === 'active')) {
      btns.push(`<button type="button" class="vd-btn vd-btn-sm vd-btn-danger" data-rec-act="withdraw" data-rec-id="${esc(ctx, rec.record_id)}">Withdraw</button>`);
    }
    if (rec.kind === 'call' && rec.details?.recording === 'consented') {
      btns.push(`<button type="button" class="vd-btn vd-btn-sm" data-rec-act="revoke" data-rec-id="${esc(ctx, rec.record_id)}">Revoke recording</button>`);
    }
    if ((!rec.delivery || rec.delivery === 'failed') && ['draft', 'approved', 'scheduled', 'published'].includes(rec.state)) {
      btns.push(`<button type="button" class="vd-btn vd-btn-sm vd-btn-danger" data-rec-act="cancel" data-rec-id="${esc(ctx, rec.record_id)}">Cancel</button>`);
    }
    return btns.join('');
  }

  function bindRecordActions(container, records, ctx, onRefresh) {
    const byId = new Map(records.map(r => [r.record_id, r]));
    container.querySelectorAll('[data-rec-act]').forEach(btn => {
      btn.addEventListener('click', async e => {
        e.stopPropagation();
        const rec = byId.get(btn.dataset.recId);
        const act = btn.dataset.recAct;
        if (!rec) return;
        const msgs = {
          approve: `Approve this ${KIND_LABELS[rec.kind] || rec.kind} draft?`,
          send: `Submit this ${KIND_LABELS[rec.kind] || rec.kind} to the configured provider?`,
          withdraw: `Request cancellation with the provider for this ${KIND_LABELS[rec.kind] || rec.kind}?`,
          revoke: 'Revoke future recording access for this call in VERA?',
          cancel: `Cancel this ${KIND_LABELS[rec.kind] || rec.kind}?`
        };
        try {
          btn.disabled = true;
          const changed = await operateRecord(ctx, rec, act, msgs[act]);
          if (changed && onRefresh) await onRefresh();
        } catch (err) {
          btn.disabled = false;
          ctx.notice(err?.message || 'Action failed.', true);
        }
      });
    });
  }

  /* Helper: Smooth SVG Area Chart */
  function buildAreaChartSVG(ctx, series, opts = {}) {
    const items = Array.isArray(series) ? series : [];
    if (!items.length) {
      return emptyState(ctx, 'ChartColumn', 'No trend data yet', 'Activity will appear here once candidates apply.');
    }
    const vals = items.map(x => Number(x.count || 0));
    const maxVal = Math.max(4, Math.ceil(Math.max(...vals, 1) / 4) * 4);
    const total = vals.reduce((a, b) => a + b, 0);
    const W = 600, H = 160;
    const step = items.length > 1 ? W / (items.length - 1) : W;
    const pts = vals.map((v, i) => [items.length > 1 ? i * step : W / 2, H - (v / maxVal) * H]);
    const linePath = pts.length === 1
      ? `M0 ${pts[0][1]} L${W} ${pts[0][1]}`
      : pts.map(([x, y], i) => {
          if (i === 0) return `M${x.toFixed(1)} ${y.toFixed(1)}`;
          const [px, py] = pts[i - 1];
          const cx = ((px + x) / 2).toFixed(1);
          return `C${cx} ${py.toFixed(1)},${cx} ${y.toFixed(1)},${x.toFixed(1)} ${y.toFixed(1)}`;
        }).join(' ');
    const areaPath = pts.length === 1
      ? `${linePath} L${W} ${H} L0 ${H} Z`
      : `${linePath} L${pts[pts.length - 1][0].toFixed(1)} ${H} L0 ${H} Z`;
    const gradId = opts.gradId || 'vdAreaFill';
    const labelCount = Math.min(5, items.length);
    const axisIndexes = labelCount === 1 ? [0] : Array.from({ length: labelCount }, (_, i) => Math.round(i * (items.length - 1) / (labelCount - 1)));

    return `
      <div class="vd-chart-total">${esc(ctx, total)}<small>${esc(ctx, opts.unit || 'applications')}</small></div>
      <div class="vd-plot">
        ${[0, 1, 2, 3, 4].map(i => `<div class="vd-gridline" style="top:${i * 25}%"><span>${maxVal - (i * maxVal) / 4}</span></div>`).join('')}
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
          <defs>
            <linearGradient id="${esc(ctx, gradId)}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#37ab7e" stop-opacity="0.28"/>
              <stop offset="100%" stop-color="#37ab7e" stop-opacity="0.01"/>
            </linearGradient>
          </defs>
          <path d="${areaPath}" fill="url(#${esc(ctx, gradId)})"/>
          <path d="${linePath}" fill="none" stroke="#19865e" stroke-width="2.6" vector-effect="non-scaling-stroke"/>
        </svg>
        ${items.map((pt, i) => {
          const leftPct = items.length > 1 ? (i * 100) / (items.length - 1) : 50;
          const topPct = 100 - (vals[i] * 100) / maxVal;
          return `<div tabindex="0" class="vd-point${i === items.length - 1 ? ' is-last' : ''}" style="left:${leftPct.toFixed(2)}%;top:${topPct.toFixed(2)}%"><b>${esc(ctx, fmtShortDate(pt.date))} · ${vals[i]}</b></div>`;
        }).join('')}
      </div>
      <div class="vd-axis">${axisIndexes.map(idx => `<span>${esc(ctx, fmtShortDate(items[idx].date))}</span>`).join('')}</div>`;
  }

  /* Helper: Multi-series Monthly SVG Trend Chart */
  function buildMonthlyChartSVG(ctx, monthly) {
    const rows = Array.isArray(monthly) ? monthly : [];
    if (!rows.length) {
      return emptyState(ctx, 'ChartColumn', 'No monthly data', 'Trends appear once applications are recorded.');
    }
    const keys = [
      ['applications', 'Applications', '#00bc7d'],
      ['interviews', 'Interviews', '#5e88e6'],
      ['offers', 'Offers', '#e5a836'],
      ['hired', 'Hired', '#0f6a49']
    ];
    const allVals = rows.flatMap(r => keys.map(([k]) => Number(r[k] || 0)));
    const maxVal = Math.max(4, Math.ceil(Math.max(...allVals, 1) / 4) * 4);
    const W = 600, H = 165;
    const xAt = i => rows.length > 1 ? (i * W) / (rows.length - 1) : W / 2;
    const yAt = v => H - (Number(v || 0) / maxVal) * H;
    const lines = keys.map(([k, label, color]) => {
      const pts = rows.map((r, i) => `${xAt(i).toFixed(1)},${yAt(r[k]).toFixed(1)}`).join(' ');
      const area = k === 'applications'
        ? `<polygon points="0,${H} ${pts} ${W},${H}" fill="url(#vdMonthlyFill)"/>` : '';
      const dots = rows.map((r, i) => `<circle cx="${xAt(i).toFixed(1)}" cy="${yAt(r[k]).toFixed(1)}" r="3.4" fill="${color}" stroke="#fff" stroke-width="1.5"><title>${esc(ctx, r.month)} · ${esc(ctx, label)}: ${Number(r[k] || 0)}</title></circle>`).join('');
      return `${area}<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="${k === 'applications' ? 2.6 : 2}" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>${dots}`;
    }).join('');
    return `
      <div class="vd-plot" style="height:175px;margin-top:16px">
        ${[0, 1, 2, 3, 4].map(i => `<div class="vd-gridline" style="top:${i * 25}%"><span>${maxVal - (i * maxVal) / 4}</span></div>`).join('')}
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-label="Monthly hiring trends">
          <defs><linearGradient id="vdMonthlyFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#00bc7d" stop-opacity="0.22"/><stop offset="100%" stop-color="#00bc7d" stop-opacity="0.01"/></linearGradient></defs>
          ${lines}
        </svg>
      </div>
      <div class="vd-axis">${rows.map(r => `<span>${esc(ctx, r.month)}</span>`).join('')}</div>
      <div class="vd-legend">${keys.map(([, label, color]) => `<span><i style="background:${color}"></i>${esc(ctx, label)}</span>`).join('')}</div>`;
  }

  /* Helper: Horizontal Bar List */
  function buildHBars(ctx, items, defaultColor = '#00bc7d') {
    const list = Array.isArray(items) ? items : [];
    const max = Math.max(...list.map(x => Number(x.value || 0)), 1);
    return `<div class="vd-hbars">${list.map(item => {
      const val = Number(item.value || 0);
      const pct = val > 0 ? Math.max(3, (val * 100) / max) : 0;
      return `<div class="vd-hbar-row">
        <span class="vd-hbar-label" title="${esc(ctx, item.label)}">${esc(ctx, item.label)}</span>
        <div class="vd-hbar-track"><div class="vd-hbar-fill" style="width:${pct.toFixed(1)}%;background:${item.color || defaultColor}"></div></div>
        <span class="vd-hbar-val">${esc(ctx, val)}</span>
      </div>`;
    }).join('')}</div>`;
  }

  function formatMatchSummary(ms) {
    if (!ms) return 'No evaluation summary yet.';
    if (typeof ms === 'string') return ms.trim() || 'No evaluation summary yet.';
    if (typeof ms === 'object') {
      const parts = [];
      for (const key of ['strong', 'professional', 'project', 'mentioned', 'missing']) {
        if (Number(ms[key]) > 0) parts.push(`${Number(ms[key])} ${key}`);
      }
      if (ms.total !== undefined && ms.total !== null && Number(ms.total) > 0) {
        parts.push(`${Number(ms.verified || 0)}/${Number(ms.total)} verified`);
      }
      return parts.length ? parts.join(' · ') : 'No evaluation summary yet.';
    }
    return String(ms);
  }

  /* ── Reusable Modals ────────────────────────────────────────────────── */
  async function openAddCandidateModal(ctx, defaultJobId, onDone) {
    let jobs = [];
    try {
      const data = await api(ctx, '/api/v1/jobs');
      jobs = (data.jobs || []).filter(j => j.status === 'open');
    } catch (err) {
      ctx.notice(err?.message || 'Unable to load jobs.', true);
      return;
    }
    const opts = jobs.map(j =>
      `<option value="${esc(ctx, j.job_id)}" ${j.job_id === defaultJobId ? 'selected' : ''}>${esc(ctx, j.title)} (${esc(ctx, j.status)})</option>`
    ).join('');
    const body = jobs.length ? `
      <form id="vd-add-cand-form">
        <div id="vd-form-err" class="vd-form-err" hidden></div>
        <label class="vd-field">Position<select name="job_id" class="vd-select" required>${opts}</select></label>
        <label class="vd-field">Candidate reference
          <input name="reference" class="vd-input" required maxlength="48" pattern="[A-Za-z0-9_-]+" title="1–48 letters, numbers, dashes or underscores" placeholder="e.g. CAND-204 or ALEX-KIM-01">
          <small>1–48 letters, numbers, dashes or underscores (uppercased automatically). Open jobs only.</small>
        </label>
      </form>` : emptyState(ctx, 'BriefcaseBusiness', 'No open jobs available', 'Open a job first before adding candidates.');
    const foot = jobs.length
      ? `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-add-cand-form" class="vd-btn vd-btn-primary">Add candidate</button>`
      : `<button type="button" class="vd-btn" data-vd-close>Close</button>`;
    ctx.openModal(modalShell(ctx, 'Add candidate', body, foot), () => {
      bindClose(ctx);
      const form = document.getElementById('vd-add-cand-form');
      if (!form) return;
      form.addEventListener('submit', async e => {
        e.preventDefault();
        const errEl = form.querySelector('#vd-form-err');
        const btn = document.querySelector('#modal button[type="submit"]');
        errEl.hidden = true;
        const fd = new FormData(form);
        const jobId = String(fd.get('job_id') || '');
        const reference = String(fd.get('reference') || '').trim();
        if (!jobId || !reference) return;
        try {
          if (btn) btn.disabled = true;
          await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}/applications`, {
            method: 'POST',
            body: { reference }
          });
          ctx.closeModal();
          ctx.notice(`Candidate ${reference.toUpperCase()} added.`);
          if (typeof ctx.refreshCounts === 'function') ctx.refreshCounts();
          if (typeof onDone === 'function') await onDone(jobId);
        } catch (err) {
          if (btn) btn.disabled = false;
          errEl.textContent = err?.message || 'Could not add candidate.';
          errEl.hidden = false;
        }
      });
    });
  }

  async function openScheduleModal(ctx, defaultKind = 'interview', defaultJobId = '', onDone = null, defaultAppId = '') {
    let jobs = [];
    try {
      const data = await api(ctx, '/api/v1/jobs');
      jobs = data.jobs || [];
    } catch (err) {
      ctx.notice(err?.message || 'Unable to load jobs.', true);
      return;
    }
    const jobOpts = jobs.map(j =>
      `<option value="${esc(ctx, j.job_id)}" ${j.job_id === defaultJobId ? 'selected' : ''}>${esc(ctx, j.title)} (${esc(ctx, j.status)})</option>`
    ).join('');
    const isCall = defaultKind === 'call';
    const body = jobs.length ? `
      <form id="vd-sched-form">
        <div id="vd-form-err" class="vd-form-err" hidden></div>
        <div class="vd-field-row">
          <label class="vd-field">Type
            <select name="kind" class="vd-select">
              <option value="interview" ${!isCall ? 'selected' : ''}>Interview</option>
              <option value="call" ${isCall ? 'selected' : ''}>Call</option>
            </select>
          </label>
          <label class="vd-field">Job
            <select name="job_id" class="vd-select" required>${jobOpts}</select>
          </label>
        </div>
        <label class="vd-field">Candidate
          <select name="application_id" class="vd-select" required><option value="">Loading candidates…</option></select>
        </label>
        <label class="vd-field">Topic / Title
          <input name="topic" class="vd-input" required maxlength="300" placeholder="${isCall ? 'Recruiter intro call' : 'Technical panel interview'}">
        </label>
        <div id="vd-sched-extra"></div>
        <div class="vd-field-row">
          <label class="vd-field">Start (local time)
            <input name="start" type="datetime-local" class="vd-input" required value="${esc(ctx, localDatetimeDefault(24))}">
          </label>
          <label class="vd-field">Duration (minutes)
            <input name="minutes" type="number" min="5" max="480" value="30" class="vd-input" required>
          </label>
        </div>
      </form>` : emptyState(ctx, 'CalendarPlus', 'No jobs available', 'Create a job before scheduling meetings.');
    const foot = jobs.length
      ? `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-sched-form" class="vd-btn vd-btn-primary">Reserve slot</button>`
      : `<button type="button" class="vd-btn" data-vd-close>Close</button>`;

    ctx.openModal(modalShell(ctx, isCall ? 'Schedule call' : 'Schedule interview', body, foot), () => {
      bindClose(ctx);
      const form = document.getElementById('vd-sched-form');
      if (!form) return;
      const kindSel = form.querySelector('[name="kind"]');
      const jobSel = form.querySelector('[name="job_id"]');
      const appSel = form.querySelector('[name="application_id"]');
      const extraBox = form.querySelector('#vd-sched-extra');
      const errEl = form.querySelector('#vd-form-err');

      const renderExtra = () => {
        if (kindSel.value === 'call') {
          extraBox.innerHTML = `
            <label class="vd-field">Phone (E.164 format)
              <input name="phone" type="tel" class="vd-input" required placeholder="+14155550199" pattern="\\+[1-9][0-9]{6,14}">
            </label>
            <label class="vd-field">Recording option
              <select name="recording" class="vd-select">
                <option value="off">Do not record</option>
                <option value="consented">All participants consented to recording</option>
              </select>
            </label>
            <label class="vd-check"><input type="checkbox" name="consent" value="confirmed" required> Contact consent obtained from candidate.</label>`;
        } else {
          extraBox.innerHTML = `
            <label class="vd-field">Recipient / Interviewer email
              <input name="recipient" type="email" class="vd-input" required placeholder="interviewer@company.com">
            </label>`;
        }
      };

      const loadApps = async () => {
        appSel.innerHTML = `<option value="">Loading…</option>`;
        try {
          const data = await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobSel.value)}/applications?limit=100`);
          const list = data.applications || [];
          if (!list.length) {
            appSel.innerHTML = `<option value="">No candidates in this job</option>`;
            return;
          }
          appSel.innerHTML = list.map(a =>
            `<option value="${esc(ctx, a.application_id)}" ${a.application_id === defaultAppId ? 'selected' : ''}>${esc(ctx, a.display_label)} · ${esc(ctx, stageLabel(ctx, a.stage))}</option>`
          ).join('');
        } catch {
          appSel.innerHTML = `<option value="">Unable to load candidates</option>`;
        }
      };

      renderExtra();
      loadApps();
      kindSel.addEventListener('change', renderExtra);
      jobSel.addEventListener('change', loadApps);

      form.addEventListener('submit', async e => {
        e.preventDefault();
        errEl.hidden = true;
        const fd = new FormData(form);
        const kind = String(fd.get('kind'));
        const jobId = String(fd.get('job_id'));
        const appId = String(fd.get('application_id'));
        if (!appId) {
          errEl.textContent = 'Select a candidate before reserving a slot.';
          errEl.hidden = false;
          return;
        }
        const startLocal = String(fd.get('start') || '');
        const startDate = new Date(startLocal);
        if (Number.isNaN(startDate.getTime()) || startDate.getTime() <= Date.now()) {
          errEl.textContent = 'Choose a future start date and time.';
          errEl.hidden = false;
          return;
        }
        const details = {
          topic: String(fd.get('topic') || '').trim(),
          start: startDate.toISOString(),
          minutes: String(fd.get('minutes') || '30')
        };
        if (kind === 'call') {
          details.phone = String(fd.get('phone') || '').trim();
          details.consent = fd.get('consent') ? 'confirmed' : '';
          details.recording = String(fd.get('recording') || 'off');
        } else {
          details.recipient = String(fd.get('recipient') || '').trim();
        }
        const submitBtn = document.querySelector('#modal button[type="submit"]');
        try {
          if (submitBtn) submitBtn.disabled = true;
          await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}/operations`, {
            method: 'POST',
            body: { kind, application_id: appId, details }
          });
          ctx.closeModal();
          ctx.notice(`${kind === 'call' ? 'Call' : 'Interview'} slot reserved.`);
          if (typeof ctx.refreshCounts === 'function') ctx.refreshCounts();
          if (typeof onDone === 'function') await onDone();
        } catch (err) {
          if (submitBtn) submitBtn.disabled = false;
          errEl.textContent = err?.message || 'Could not reserve slot (check for overlapping times).';
          errEl.hidden = false;
        }
      });
    });
  }

  /* ── 1. HOME ────────────────────────────────────────────────────────── */
  let homeDays = 14;
  async function renderHome(el, ctx, opts = {}) {
    const token = nextRenderToken(el);
    if (opts.soft && el.querySelector?.('.vd-wrap:not(.vd-skel-wrap)')) markRefreshing(el, true);
    else el.innerHTML = loadingState(ctx, 'Loading workspace overview…', 'home');
    try {
      const data = await api(ctx, `/api/v1/dashboard/summary?days=${homeDays}`);
      if (!isCurrentRender(el, token)) return;
      const kpis = data.kpis || {};
      const userName = String(data.user?.email || ctx.session?.user?.email || 'there').split('@')[0].split(/[._-]/)[0];
      const greetingName = userName.charAt(0).toUpperCase() + userName.slice(1);
      const today = new Date();
      const todayStr = today.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
      const upcoming = data.upcoming_schedule || [];
      const openJobs = (data.jobs_summary || []).filter(j => j.status === 'open');
      const activity = data.recent_activity || [];

      const cards = [
        { label: 'Open jobs', val: kpis.open_jobs ?? 0, sub: `${kpis.total_jobs ?? 0} total roles`, icon: 'BriefcaseBusiness', href: '#jobs', cls: 'vd-c0' },
        { label: 'Candidates', val: kpis.total_candidates ?? 0, sub: `+${kpis.new_last_7d ?? 0} last 7 days`, icon: 'Users', href: '#candidates', cls: 'vd-c1', up: (kpis.new_last_7d || 0) > 0 },
        { label: 'In interview', val: kpis.in_interview ?? 0, sub: `${kpis.upcoming_meetings ?? 0} upcoming meetings`, icon: 'Video', href: '#interviews', cls: 'vd-c2' },
        { label: 'Offers', val: kpis.offers ?? 0, sub: `${kpis.hired ?? 0} hired · ${kpis.pending_approvals ?? 0} pending`, icon: 'FileText', href: '#offers', cls: 'vd-c3' }
      ];

      const scheduleHtml = upcoming.length
        ? `<div class="vd-row-list">${upcoming.slice(0, 4).map((ev, i) => `
            <a class="vd-row-item" href="${ev.kind === 'call' ? '#calls' : '#interviews'}">
              <span class="vd-time-col">${esc(ctx, fmtTime(ctx, ev.starts_at))}<br><small style="font-weight:400">${esc(ctx, ev.starts_at ? (isSameDay(new Date(ev.starts_at), today) ? 'Today' : fmtShortDate(ev.starts_at)) : '—')}</small></span>
              <div class="vd-event-bar vd-c${i % 5}">
                <strong>${esc(ctx, ev.title || ev.details?.topic || (ev.kind === 'call' ? 'Call' : 'Interview'))}</strong>
                <small>${esc(ctx, ev.application_label || 'Candidate')} · ${esc(ctx, ev.job_title || '')}</small>
              </div>
              ${ic(ctx, ev.kind === 'call' ? 'Phone' : 'Video', 15)}
            </a>`).join('')}</div>`
        : emptyState(ctx, 'CalendarDays', 'No upcoming meetings', 'Reserve an interview or screening call slot.', `<button type="button" class="vd-btn vd-btn-sm" data-home-sched>${ic(ctx, 'CalendarPlus', 14)}Schedule meeting</button>`);

      const positionsHtml = openJobs.length
        ? `<div class="vd-scroll"><table class="vd-table">
            <thead><tr><th>Role</th><th>Status</th><th>Location</th><th>Candidates</th><th>Pipeline</th><th>Avg score</th><th></th></tr></thead>
            <tbody>${openJobs.slice(0, 6).map((j, i) => `
              <tr>
                <td><a class="vd-cell-flex" href="#job/${esc(ctx, j.job_id)}">
                  <span class="vd-tile vd-c${i % 5}">${ic(ctx, 'BriefcaseBusiness', 16)}</span>
                  <div><strong>${esc(ctx, j.title)}</strong><small>${esc(ctx, j.seniority || 'Standard')} · v${esc(ctx, j.current_version || 1)}</small></div>
                </a></td>
                <td>${badge(ctx, j.status)}</td>
                <td>${esc(ctx, j.location || 'Remote')}</td>
                <td><strong>${esc(ctx, j.candidate_count ?? 0)}</strong></td>
                <td>${pipelineStrip(ctx, j.stage_counts)}</td>
                <td>${scoreChip(ctx, j.avg_score)}</td>
                <td style="text-align:right"><a class="vd-btn vd-btn-sm vd-btn-ghost" href="#job/${esc(ctx, j.job_id)}">${ic(ctx, 'ChevronRight', 15)}</a></td>
              </tr>`).join('')}</tbody>
          </table></div>`
        : emptyState(ctx, 'BriefcaseBusiness', 'No open positions', 'Create your first role to start hiring.', `<a class="vd-btn vd-btn-primary vd-btn-sm" href="#new">${ic(ctx, 'Plus', 14)}Create job</a>`);

      const activityHtml = activity.length
        ? `<div class="vd-row-list">${activity.slice(0, 7).map(a => `
            <div class="vd-row-item">
              <span class="vd-tile vd-c${colorIdx(a.action)}" style="width:30px;height:30px">${ic(ctx, 'Activity', 14)}</span>
              <div class="vd-row-main">
                <strong>${esc(ctx, a.summary || a.action)}</strong>
                <small>${esc(ctx, a.actor_email || 'System')} · ${esc(ctx, relTime(ctx, a.created_at))}</small>
              </div>
            </div>`).join('')}</div>`
        : emptyState(ctx, 'Activity', 'No recent activity', 'Workspace actions and updates will appear here.');

      el.innerHTML = `<div class="vd-wrap">
        ${heading(ctx, `Welcome back, ${greetingName}`, `${data.workspace?.name || ctx.workspace?.name || 'Workspace'} · ${todayStr}`,
          `<button type="button" class="vd-btn" data-home-add>${ic(ctx, 'UserPlus', 15)}Add candidate</button>
           <a class="vd-btn vd-btn-primary" href="#new">${ic(ctx, 'Plus', 15)}Create job</a>`)}

        <div class="vd-metrics">
          ${cards.map(c => `<a class="vd-metric" href="${c.href}">
            <div class="vd-metric-top">${ic(ctx, c.icon, 16)}<span>${esc(ctx, c.label)}</span></div>
            <strong class="vd-metric-val">${esc(ctx, c.val)}</strong>
          </a>`).join('')}
        </div>

        <div class="vd-grid-dash">
          <section class="vd-panel">
            <div class="vd-panel-head vd-no-border">
              <h2>Application volume</h2>
              <div class="vd-pills" role="group" aria-label="Date range">
                ${[7, 14, 30].map(d => `<button type="button" class="vd-pill-btn${homeDays === d ? ' is-active' : ''}" data-days="${d}">${d}d</button>`).join('')}
              </div>
            </div>
            ${buildAreaChartSVG(ctx, data.volume_series, { gradId: 'vdHomeArea', unit: `applications in last ${homeDays} days` })}
          </section>

          <section class="vd-panel">
            <div class="vd-panel-head">
              <h2>Schedule</h2>
              <div class="vd-actions">
                <button type="button" class="vd-btn vd-btn-sm vd-btn-ghost" data-home-sched title="Schedule meeting">${ic(ctx, 'CalendarPlus', 15)}</button>
                <a class="vd-see" href="#calendar">Calendar ${ic(ctx, 'ArrowRight', 14)}</a>
              </div>
            </div>
            ${scheduleHtml}
          </section>
        </div>

        <section class="vd-panel">
          <div class="vd-panel-head">
            <h2>Open positions</h2>
            <a class="vd-see" href="#jobs">All jobs ${ic(ctx, 'ArrowRight', 14)}</a>
          </div>
          ${positionsHtml}
        </section>

        <div class="vd-grid-dash">
          <section class="vd-panel">
            <div class="vd-panel-head">
              <h2>Recent activity</h2>
              <a class="vd-see" href="#tasks">Action queue ${ic(ctx, 'ArrowRight', 14)}</a>
            </div>
            ${activityHtml}
          </section>

          <section class="vd-panel">
            <div class="vd-panel-head">
              <h2>Quick actions</h2>
              ${kpis.pending_approvals ? badge(ctx, `${kpis.pending_approvals} pending`) : ''}
            </div>
            <div class="vd-panel-body">
              <div class="vd-quick-grid">
                <button type="button" class="vd-quick-btn" data-home-add>${ic(ctx, 'UserPlus', 15)}Add candidate</button>
                <button type="button" class="vd-quick-btn" data-home-sched>${ic(ctx, 'CalendarPlus', 15)}Schedule</button>
                <a class="vd-quick-btn" href="#review">${ic(ctx, 'Mail', 15)}Review queue</a>
                <a class="vd-quick-btn" href="#reports">${ic(ctx, 'ChartColumn', 15)}Analytics</a>
                <a class="vd-quick-btn" href="#tasks">${ic(ctx, 'ListChecks', 15)}Approvals (${esc(ctx, kpis.pending_approvals ?? 0)})</a>
                <a class="vd-quick-btn" href="#sourcing">${ic(ctx, 'Search', 15)}Sourcing</a>
              </div>
              <div class="vd-callout" style="margin-top:14px">
                ${ic(ctx, 'Sparkles', 16)}
                <div>Average evaluation score across <strong>${esc(ctx, kpis.evaluated ?? 0)}</strong> evaluated candidates is <strong>${esc(ctx, kpis.avg_score ?? '—')}</strong> (${esc(ctx, kpis.strong_matches ?? 0)} strong matches).</div>
              </div>
            </div>
          </section>
        </div>
      </div>`;

      el.querySelectorAll('[data-days]').forEach(btn => {
        btn.addEventListener('click', () => {
          const next = Number(btn.dataset.days);
          if (next === homeDays) return;
          homeDays = next;
          renderHome(el, ctx, { soft: true });
        });
      });
      el.querySelectorAll('[data-home-add]').forEach(b => b.addEventListener('click', () => openAddCandidateModal(ctx, '', () => renderHome(el, ctx))));
      el.querySelectorAll('[data-home-sched]').forEach(b => b.addEventListener('click', () => openScheduleModal(ctx, 'interview', '', () => renderHome(el, ctx))));
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 2. JOBS ────────────────────────────────────────────────────────── */
  let jobsFilter = { status: 'all', q: '' };
  async function renderJobs(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading jobs…', 'table');
    try {
      const data = await api(ctx, '/api/v1/dashboard/summary?days=14');
      if (!isCurrentRender(el, token)) return;
      const allJobs = data.jobs_summary || [];

      const draw = () => {
        const q = jobsFilter.q.trim().toLowerCase();
        const filtered = allJobs.filter(j => {
          if (jobsFilter.status !== 'all' && String(j.status).toLowerCase() !== jobsFilter.status) return false;
          if (!q) return true;
          return [j.title, j.location, j.seniority, j.status].some(v => String(v || '').toLowerCase().includes(q));
        });

        const tableHtml = filtered.length
          ? `<div class="vd-scroll"><table class="vd-table">
              <thead><tr><th>Job title</th><th>Status</th><th>Location</th><th>Candidates</th><th>Pipeline</th><th>Avg score</th><th>Actions</th></tr></thead>
              <tbody>${filtered.map((j, i) => `
                <tr>
                  <td><a class="vd-cell-flex" href="#job/${esc(ctx, j.job_id)}">
                    <span class="vd-tile vd-c${i % 5}">${ic(ctx, 'BriefcaseBusiness', 16)}</span>
                    <div>
                      <strong>${esc(ctx, j.title)} ${j.is_restricted ? `<span class="vd-badge vd-badge-restricted vd-badge-nobullet" style="margin-left:4px;font-size:10px;padding:1px 6px">Restricted</span>` : ''}</strong>
                      <small>${esc(ctx, j.seniority || 'General')} · v${esc(ctx, j.current_version || 1)} · Updated ${esc(ctx, relTime(ctx, j.updated_at))}</small>
                    </div>
                  </a></td>
                  <td>${badge(ctx, j.status)}</td>
                  <td>${esc(ctx, j.location || 'Remote')}</td>
                  <td><strong>${esc(ctx, j.candidate_count ?? 0)}</strong><small>${esc(ctx, j.strong_matches ?? 0)} strong</small></td>
                  <td>${pipelineStrip(ctx, j.stage_counts)}</td>
                  <td>${scoreChip(ctx, j.avg_score)}</td>
                  <td><div class="vd-actions">
                    <a class="vd-btn vd-btn-sm" href="#job/${esc(ctx, j.job_id)}">Open</a>
                    <a class="vd-btn vd-btn-sm vd-btn-ghost" href="#job/${esc(ctx, j.job_id)}?tab=pipeline">Pipeline</a>
                    <a class="vd-btn vd-btn-sm vd-btn-ghost" href="#job/${esc(ctx, j.job_id)}?tab=overview">Analytics</a>
                  </div></td>
                </tr>`).join('')}</tbody>
            </table></div>`
          : emptyState(ctx, 'BriefcaseBusiness', 'No matching jobs', 'Try clearing filters or create a new job.', `<a class="vd-btn vd-btn-green vd-btn-sm" href="#new">${ic(ctx, 'Plus', 14)}Create job</a>`);

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Job posts', `${allJobs.length} total positions in ${data.workspace?.name || ctx.workspace?.name || 'workspace'}`,
            `<a class="vd-btn vd-btn-green" href="#new">${ic(ctx, 'Plus', 15)}Create job</a>`)}
          <div class="vd-toolbar">
            <input type="search" class="vd-input vd-search" id="vd-jobs-q" placeholder="Search title, location, seniority…" value="${esc(ctx, jobsFilter.q)}">
            <div class="vd-pills">
              ${[['all', 'All'], ['open', 'Open'], ['paused', 'Paused'], ['closed', 'Closed'], ['archived', 'Archived']].map(([k, l]) =>
                `<button type="button" class="vd-pill-btn${jobsFilter.status === k ? ' is-active' : ''}" data-job-status="${k}">${l}</button>`
              ).join('')}
            </div>
            <span class="vd-meta-count">${filtered.length} shown</span>
          </div>
          <section class="vd-panel">${tableHtml}</section>
        </div>`;

        el.querySelector('#vd-jobs-q')?.addEventListener('input', e => {
          const pos = e.target.selectionStart ?? e.target.value.length;
          jobsFilter.q = e.target.value;
          draw();
          const inp = el.querySelector('#vd-jobs-q');
          if (inp) { inp.focus(); try { inp.setSelectionRange(pos, pos); } catch {} }
        });
        el.querySelectorAll('[data-job-status]').forEach(btn => {
          btn.addEventListener('click', () => { jobsFilter.status = btn.dataset.jobStatus; draw(); });
        });
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 3. JOB PIPELINE & ANALYTICS HELPERS ────────────────────────────── */
  function buildPipelineBoardHTML(job, apps, ctx) {
    const stages = stagesOf(ctx);
    const list = Array.isArray(apps) ? apps : [];
    const byStage = new Map(stages.map(s => [s, []]));
    for (const a of list) {
      const s = byStage.has(a.stage) ? a.stage : stages[0];
      byStage.get(s).push(a);
    }
    return `<div class="vd-wrap"><div class="vd-board" data-vd-board="${esc(ctx, job.job_id)}">
      ${stages.map(stage => {
        const items = byStage.get(stage) || [];
        return `<section class="vd-col" data-vd-stage="${esc(ctx, stage)}" style="--vd-col-color:${stageColor(ctx, stage)}">
          <div class="vd-col-head"><strong>${esc(ctx, stageLabel(ctx, stage))}</strong><span>${items.length}</span></div>
          ${items.length ? items.map(a => `
            <article class="vd-card" draggable="true" data-app-id="${esc(ctx, a.application_id)}" data-updated-at="${esc(ctx, a.updated_at || '')}" data-current-stage="${esc(ctx, a.stage)}">
              <div class="vd-card-top">
                <span class="vd-card-title">${esc(ctx, a.display_label || a.synthetic_label || 'Candidate')}</span>
                ${a.latest_score !== null && a.latest_score !== undefined ? scoreChip(ctx, a.latest_score) : ''}
              </div>
              <div class="vd-card-meta">
                ${a.verdict ? badge(ctx, a.verdict) : ''}
                ${a.source_count ? `<span>${esc(ctx, a.source_count)} src</span>` : ''}
              </div>
              <div class="vd-card-links">
                <a href="#sources/${esc(ctx, a.application_id)}">Sources</a>
                ${a.latest_run_id ? `<a href="#run/${esc(ctx, a.latest_run_id)}">Run</a>` : ''}
              </div>
              <select class="vd-select vd-select-sm" data-move-select="${esc(ctx, a.application_id)}" aria-label="Move ${esc(ctx, a.display_label || 'candidate')}">
                ${stages.map(s => `<option value="${esc(ctx, s)}" ${s === a.stage ? 'selected' : ''}>${esc(ctx, stageLabel(ctx, s))}</option>`).join('')}
              </select>
            </article>`).join('') : `<div style="padding:18px 8px;text-align:center;color:#93a09a;font-size:12px">Drop here</div>`}
        </section>`;
      }).join('')}
    </div></div>`;
  }

  function bindPipelineBoard(container, job, apps, ctx, onRefresh) {
    const board = container.querySelector('[data-vd-board]') || container;
    const byId = new Map((apps || []).map(a => [a.application_id, a]));
    let draggedId = null;

    const moveStage = async (appId, newStage) => {
      const app = byId.get(appId);
      if (!app || app.stage === newStage) return;
      try {
        await api(ctx, `/api/v1/jobs/${encodeURIComponent(job.job_id)}/applications/${encodeURIComponent(appId)}`, {
          method: 'PATCH',
          body: { stage: newStage, updated_at: app.updated_at }
        });
        ctx.notice(`Moved ${app.display_label || 'candidate'} to ${stageLabel(ctx, newStage)}.`);
        if (typeof ctx.refreshCounts === 'function') ctx.refreshCounts();
        if (typeof onRefresh === 'function') await onRefresh();
      } catch (err) {
        ctx.notice(err?.message || 'Could not update stage (may be stale — please reload).', true);
        if (typeof onRefresh === 'function') await onRefresh();
      }
    };

    board.querySelectorAll('[data-move-select]').forEach(sel => {
      sel.addEventListener('change', () => moveStage(sel.dataset.moveSelect, sel.value));
    });

    board.querySelectorAll('.vd-card[draggable="true"]').forEach(card => {
      card.addEventListener('dragstart', e => {
        draggedId = card.dataset.appId;
        card.classList.add('is-dragging');
        e.dataTransfer?.setData('text/plain', draggedId);
      });
      card.addEventListener('dragend', () => {
        draggedId = null;
        card.classList.remove('is-dragging');
        board.querySelectorAll('.is-drop-target').forEach(c => c.classList.remove('is-drop-target'));
      });
    });

    board.querySelectorAll('.vd-col[data-vd-stage]').forEach(col => {
      col.addEventListener('dragover', e => { e.preventDefault(); col.classList.add('is-drop-target'); });
      col.addEventListener('dragleave', e => { if (!col.contains(e.relatedTarget)) col.classList.remove('is-drop-target'); });
      col.addEventListener('drop', e => {
        e.preventDefault();
        col.classList.remove('is-drop-target');
        const id = draggedId || e.dataTransfer?.getData('text/plain');
        if (id) moveStage(id, col.dataset.vdStage);
      });
    });
  }

  function buildJobAnalyticsHTML(job, apps, ctx) {
    const list = Array.isArray(apps) ? apps : [];
    const stages = stagesOf(ctx);
    const stageItems = stages.map(s => ({
      label: stageLabel(ctx, s),
      value: list.filter(a => a.stage === s).length,
      color: stageColor(ctx, s)
    }));
    const verdictItems = VERDICT_ORDER.map(v => ({
      label: v,
      value: list.filter(a => a.verdict === v).length,
      color: VERDICT_COLORS[v]
    }));
    const scores = list
      .filter(a => a.latest_score !== null && a.latest_score !== undefined)
      .map(a => Number(a.latest_score))
      .filter(n => !Number.isNaN(n));
    const buckets = [
      { label: '0–49', value: scores.filter(n => n < 50).length, color: '#df594b' },
      { label: '50–69', value: scores.filter(n => n >= 50 && n < 70).length, color: '#f3b744' },
      { label: '70–84', value: scores.filter(n => n >= 70 && n < 85).length, color: '#5e88e6' },
      { label: '85–100', value: scores.filter(n => n >= 85).length, color: '#00bc7d' }
    ];
    const avg = scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : '—';

    return `<div class="vd-wrap">
      <div class="vd-metrics">
        <div class="vd-metric"><div class="vd-metric-top"><span>Candidates</span></div><strong class="vd-metric-val">${list.length}</strong></div>
        <div class="vd-metric"><div class="vd-metric-top"><span>Evaluated</span></div><strong class="vd-metric-val">${scores.length}</strong></div>
        <div class="vd-metric"><div class="vd-metric-top"><span>Avg score</span></div><strong class="vd-metric-val">${esc(ctx, avg)}</strong></div>
        <div class="vd-metric"><div class="vd-metric-top"><span>Strong matches</span></div><strong class="vd-metric-val">${list.filter(a => a.verdict === 'Strong Match').length}</strong></div>
      </div>
      <div class="vd-grid-2">
        <section class="vd-panel"><div class="vd-panel-head"><h2>Stage breakdown</h2></div><div class="vd-panel-body">${buildHBars(ctx, stageItems)}</div></section>
        <section class="vd-panel"><div class="vd-panel-head"><h2>Verdicts</h2></div><div class="vd-panel-body">${buildHBars(ctx, verdictItems)}</div></section>
      </div>
      <section class="vd-panel"><div class="vd-panel-head"><h2>Score histogram</h2></div><div class="vd-panel-body">${buildHBars(ctx, buckets)}</div></section>
    </div>`;
  }

  /* ── 4. CANDIDATES ──────────────────────────────────────────────────── */
  let candState = { tab: 'all', q: '', job_id: '', verdict: '' };
  async function renderCandidates(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading candidates…', 'table');
    try {
      const [candData, jobsData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/candidates?limit=250'),
        api(ctx, '/api/v1/jobs')
      ]);
      if (!isCurrentRender(el, token)) return;
      const all = candData.candidates || [];
      const jobs = jobsData.jobs || [];
      const selected = new Set();
      const stages = stagesOf(ctx);

      const draw = () => {
        const q = candState.q.trim().toLowerCase();
        const filtered = all.filter(c => {
          if (candState.tab === 'shortlisted' && !(c.is_shortlisted || c.stage === 'shortlisted')) return false;
          if (candState.tab === 'interviewing' && c.stage !== 'interviewing') return false;
          if (candState.tab === 'offer' && c.stage !== 'offer') return false;
          if (candState.tab === 'hired' && c.stage !== 'hired') return false;
          if (candState.tab === 'archived' && !['rejected', 'withdrawn'].includes(c.stage)) return false;
          if (candState.job_id && c.job_id !== candState.job_id) return false;
          if (candState.verdict && c.verdict !== candState.verdict) return false;
          if (q && ![c.display_label, c.synthetic_label, c.job_title, c.verdict, c.stage].some(v => String(v || '').toLowerCase().includes(q))) return false;
          return true;
        });

        const tabDefs = [
          ['all', 'All', all.length],
          ['shortlisted', 'Shortlisted', all.filter(c => c.is_shortlisted || c.stage === 'shortlisted').length],
          ['interviewing', 'Interviewing', all.filter(c => c.stage === 'interviewing').length],
          ['offer', 'Offers', all.filter(c => c.stage === 'offer').length],
          ['hired', 'Hired', all.filter(c => c.stage === 'hired').length],
          ['archived', 'Archived', all.filter(c => ['rejected', 'withdrawn'].includes(c.stage)).length]
        ];

        const rowsHtml = filtered.length
          ? `<div class="vd-scroll"><table class="vd-table">
              <thead><tr><th style="width:34px"></th><th>Candidate</th><th>Job</th><th>Stage</th><th>Score</th><th>Verdict</th><th>Activity</th><th>Links</th></tr></thead>
              <tbody>${filtered.map(c => `
                <tr>
                  <td><input type="checkbox" data-cand-pick="${esc(ctx, c.application_id)}" ${selected.has(c.application_id) ? 'checked' : ''} aria-label="Select ${esc(ctx, c.display_label)}"></td>
                  <td><div class="vd-cell-flex">${avatar(ctx, c.display_label)}<div><strong>${esc(ctx, c.display_label)}</strong><small>${esc(ctx, fmtDate(ctx, c.created_at))}</small></div></div></td>
                  <td><a class="vd-see" href="#job/${esc(ctx, c.job_id)}">${esc(ctx, c.job_title)}</a></td>
                  <td><select class="vd-select vd-select-sm" data-cand-stage="${esc(ctx, c.application_id)}" aria-label="Stage for ${esc(ctx, c.display_label)}">
                    ${stages.map(s => `<option value="${esc(ctx, s)}" ${s === c.stage ? 'selected' : ''}>${esc(ctx, stageLabel(ctx, s))}</option>`).join('')}
                  </select></td>
                  <td>${scoreChip(ctx, c.latest_score)}</td>
                  <td>${c.verdict ? badge(ctx, c.verdict) : '<small style="color:#8b9691">Unscored</small>'}</td>
                  <td><small>${esc(ctx, c.source_count ?? 0)} src · ${esc(ctx, c.interview_count ?? 0)} int · ${esc(ctx, c.note_count ?? 0)} notes</small></td>
                  <td><div class="vd-actions">
                    <a class="vd-btn vd-btn-sm vd-btn-ghost" href="#sources/${esc(ctx, c.application_id)}">Sources</a>
                    ${c.latest_run_id ? `<a class="vd-btn vd-btn-sm vd-btn-ghost" href="#run/${esc(ctx, c.latest_run_id)}">Run</a>` : ''}
                  </div></td>
                </tr>`).join('')}</tbody>
            </table></div>`
          : emptyState(ctx, 'Users', 'No matching candidates', 'Adjust filters or add a new candidate.', `<button type="button" class="vd-btn vd-btn-green vd-btn-sm" data-cand-add>${ic(ctx, 'UserPlus', 14)}Add candidate</button>`);

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Candidates', `${all.length} active candidate applications across accessible jobs`,
            `<button type="button" class="vd-btn" id="vd-compare-btn" ${selected.size < 2 ? 'disabled' : ''}>Compare selected (${selected.size})</button>
             <button type="button" class="vd-btn vd-btn-green" data-cand-add>${ic(ctx, 'UserPlus', 15)}Add candidate</button>`)}
          <div class="vd-tabs">${tabDefs.map(([k, l, n]) =>
            `<button type="button" class="vd-tab${candState.tab === k ? ' is-active' : ''}" data-cand-tab="${k}">${l}<span class="vd-tab-count">${n}</span></button>`
          ).join('')}</div>
          <div class="vd-toolbar">
            <input type="search" class="vd-input vd-search" id="vd-cand-q" placeholder="Search reference, job, verdict…" value="${esc(ctx, candState.q)}">
            <select class="vd-select" id="vd-cand-job"><option value="">All jobs</option>${jobs.map(j => `<option value="${esc(ctx, j.job_id)}" ${j.job_id === candState.job_id ? 'selected' : ''}>${esc(ctx, j.title)}</option>`).join('')}</select>
            <select class="vd-select" id="vd-cand-verdict"><option value="">All verdicts</option>${VERDICT_ORDER.map(v => `<option value="${esc(ctx, v)}" ${v === candState.verdict ? 'selected' : ''}>${esc(ctx, v)}</option>`).join('')}</select>
            <span class="vd-meta-count">${filtered.length} shown</span>
          </div>
          <section class="vd-panel">${rowsHtml}</section>
        </div>`;

        el.querySelectorAll('[data-cand-tab]').forEach(b => b.addEventListener('click', () => { candState.tab = b.dataset.candTab; draw(); }));
        el.querySelector('#vd-cand-q')?.addEventListener('input', e => {
          const pos = e.target.selectionStart ?? e.target.value.length;
          candState.q = e.target.value;
          draw();
          const inp = el.querySelector('#vd-cand-q');
          if (inp) { inp.focus(); try { inp.setSelectionRange(pos, pos); } catch {} }
        });
        el.querySelector('#vd-cand-job')?.addEventListener('change', e => { candState.job_id = e.target.value; draw(); });
        el.querySelector('#vd-cand-verdict')?.addEventListener('change', e => { candState.verdict = e.target.value; draw(); });
        el.querySelectorAll('[data-cand-add]').forEach(b => b.addEventListener('click', () => openAddCandidateModal(ctx, candState.job_id, () => renderCandidates(el, ctx))));

        el.querySelectorAll('[data-cand-pick]').forEach(cb => {
          cb.addEventListener('change', () => {
            if (cb.checked && selected.size >= 4) {
              cb.checked = false;
              ctx.notice('Select between 2 and 4 candidates to compare.');
              return;
            }
            if (cb.checked) selected.add(cb.dataset.candPick); else selected.delete(cb.dataset.candPick);
            const btn = el.querySelector('#vd-compare-btn');
            if (btn) { btn.disabled = selected.size < 2; btn.textContent = `Compare selected (${selected.size})`; }
          });
        });

        el.querySelector('#vd-compare-btn')?.addEventListener('click', () => {
          const picked = all.filter(c => selected.has(c.application_id));
          if (picked.length < 2) return;
          const body = `<div class="vd-compare-grid">${picked.map(c => `
            <div class="vd-compare-col">
              <div style="display:flex;align-items:center;gap:9px">${avatar(ctx, c.display_label)}<div><h3>${esc(ctx, c.display_label)}</h3><small>${esc(ctx, c.job_title)}</small></div></div>
              <div class="vd-compare-row"><label>Stage</label>${badge(ctx, stageLabel(ctx, c.stage))}</div>
              <div class="vd-compare-row"><label>Score</label>${scoreChip(ctx, c.latest_score)}</div>
              <div class="vd-compare-row"><label>Verdict</label>${c.verdict ? badge(ctx, c.verdict) : 'Unscored'}</div>
              <div class="vd-compare-row"><label>Activity</label>${esc(ctx, c.source_count ?? 0)} sources · ${esc(ctx, c.interview_count ?? 0)} interviews · ${esc(ctx, c.review_count ?? 0)} reviews</div>
              <div class="vd-compare-row"><label>Summary</label><div>${esc(ctx, formatMatchSummary(c.match_summary))}</div></div>
            </div>`).join('')}</div>`;
          ctx.openModal(modalShell(ctx, 'Compare candidates', body, `<button type="button" class="vd-btn" data-vd-close>Close</button>`), () => bindClose(ctx));
        });

        el.querySelectorAll('[data-cand-stage]').forEach(sel => {
          sel.addEventListener('change', async () => {
            const c = all.find(x => x.application_id === sel.dataset.candStage);
            if (!c) return;
            try {
              await api(ctx, `/api/v1/jobs/${encodeURIComponent(c.job_id)}/applications/${encodeURIComponent(c.application_id)}`, {
                method: 'PATCH',
                body: { stage: sel.value, updated_at: c.updated_at }
              });
              ctx.notice(`Moved ${c.display_label} to ${stageLabel(ctx, sel.value)}.`);
              if (typeof ctx.refreshCounts === 'function') ctx.refreshCounts();
              await renderCandidates(el, ctx);
            } catch (err) {
              ctx.notice(err?.message || 'Stage update failed.', true);
              await renderCandidates(el, ctx);
            }
          });
        });
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 5. REPORTS ─────────────────────────────────────────────────────── */
  let reportMonths = 6;
  async function renderReports(el, ctx, opts = {}) {
    const token = nextRenderToken(el);
    if (opts.soft && el.querySelector?.('.vd-wrap:not(.vd-skel-wrap)')) markRefreshing(el, true);
    else el.innerHTML = loadingState(ctx, 'Loading hiring analytics…', 'reports');
    try {
      const data = await api(ctx, `/api/v1/dashboard/analytics?months=${reportMonths}`);
      if (!isCurrentRender(el, token)) return;
      const s = data.summary || {};
      const jobPerf = data.job_performance || [];
      const saved = data.saved_reports || [];
      const funnel = (data.funnel || []).map(f => ({ label: stageLabel(ctx, f.stage), value: f.count, color: stageColor(ctx, f.stage) }));
      const verdicts = VERDICT_ORDER.map(v => ({ label: v, value: Number(data.verdict_counts?.[v] || 0), color: ({ 'Strong Match': '#00bc7d', 'Moderate Match': '#f3c24a', 'Weak Match': '#ef8a50', 'Disqualified': '#e6604f' })[v] || '#9ca1a8' }));
      const buckets = (data.score_buckets || []).map((b, i) => ({ label: b.label, value: b.count, color: ['#e6604f', '#f3c24a', '#5fc995', '#00bc7d'][i] || '#00bc7d' }));
      const totalEval = Math.max(Number(s.total_evaluated || 0), 0);
      const strongCount = Number(data.verdict_counts?.['Strong Match'] || 0);
      const strongPct = totalEval > 0 ? Math.min(100, Math.round((strongCount * 100) / totalEval)) : 0;
      const topJobsBars = jobPerf.slice(0, 6).map((j, i) => ({
        label: j.title,
        value: Number(j.applications || 0),
        color: i === 0 ? '#0b1b15' : i === 1 ? '#256b56' : '#9ca1a8'
      }));

      el.innerHTML = `<div class="vd-wrap">
        ${heading(ctx, 'Hiring analytics', `Live pipeline, evaluation, and velocity metrics (${reportMonths}-month window)`,
          `<div class="vd-pills">${[3, 6, 12].map(m => `<button type="button" class="vd-pill-btn${reportMonths === m ? ' is-active' : ''}" data-rep-mo="${m}">${m} mo</button>`).join('')}</div>
           <button type="button" class="vd-btn" id="vd-rep-csv">${ic(ctx, 'Download', 14)}Export CSV</button>
           <button type="button" class="vd-btn vd-btn-primary" id="vd-rep-snap">${ic(ctx, 'Plus', 14)}Save snapshot</button>`)}

        <div class="vd-metrics">
          <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'Users', 14)}<span>Applications</span></div><strong class="vd-metric-val">${esc(ctx, s.total_applications ?? 0)}</strong><div class="vd-metric-sub vd-up">${ic(ctx, 'TrendingUp', 13)}${esc(ctx, s.total_evaluated ?? 0)} evaluated</div></div>
          <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'Sparkles', 14)}<span>Avg score</span></div><strong class="vd-metric-val">${esc(ctx, s.avg_score ?? '—')}</strong><div class="vd-metric-sub">${esc(ctx, s.total_referrals ?? 0)} referrals</div></div>
          <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'Video', 14)}<span>Interviews &amp; calls</span></div><strong class="vd-metric-val">${esc(ctx, (s.total_interviews || 0) + (s.total_calls || 0))}</strong><div class="vd-metric-sub">${esc(ctx, s.total_interviews ?? 0)} interviews · ${esc(ctx, s.total_calls ?? 0)} calls</div></div>
          <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'CircleCheck', 14)}<span>Hire conversion</span></div><strong class="vd-metric-val">${esc(ctx, s.conversion_rate ?? 0)}%</strong><div class="vd-metric-sub vd-up">${ic(ctx, 'TrendingUp', 13)}${esc(ctx, s.total_hired ?? 0)} hired · ${esc(ctx, s.total_offers ?? 0)} offers</div></div>
        </div>

        <div class="vd-grid-dash">
          <section class="vd-panel">
            <div class="vd-panel-head"><div><h2>Monthly trend</h2><small>Last ${reportMonths} months</small></div><span class="vd-trend-pill">${ic(ctx, 'TrendingUp', 13)}Trending</span></div>
            ${buildMonthlyChartSVG(ctx, data.monthly_series)}
          </section>
          <section class="vd-panel">
            <div class="vd-panel-head"><div><h2>Evaluation verdicts</h2><small>${esc(ctx, totalEval)} evaluated</small></div></div>
            <div class="vd-panel-body">${buildHBars(ctx, verdicts)}</div>
          </section>
        </div>

        <div class="vd-grid-2">
          <section class="vd-panel"><div class="vd-panel-head"><div><h2>Applications by role</h2><small>Top open &amp; closed positions</small></div></div><div class="vd-panel-body">${topJobsBars.length ? buildHBars(ctx, topJobsBars) : emptyState(ctx, 'BriefcaseBusiness', 'No roles yet', 'Add roles to compare volume.')}</div></section>
          <section class="vd-panel"><div class="vd-panel-head"><div><h2>Strong match share</h2><small>Strong Match vs other verdicts</small></div></div>
            <div class="vd-panel-body">
              <div class="vd-talk">
                <div class="vd-dial">
                  <svg viewBox="0 0 100 100" aria-hidden="true">
                    <circle cx="50" cy="50" r="43" fill="none" stroke="#eff2f4" stroke-width="13"/>
                    <circle cx="50" cy="50" r="43" fill="none" stroke="#00bf80" stroke-width="13" stroke-dasharray="${strongPct} 100" pathLength="100" transform="rotate(-90 50 50)" stroke-linecap="round"/>
                  </svg>
                  <b>${strongPct}%</b>
                  <small>Strong</small>
                </div>
                <div>
                  <div class="vd-dial-key"><i style="background:#00bf80"></i><span>Strong Match <strong>${strongCount}</strong></span></div>
                  <div class="vd-dial-key"><i style="background:#edf1f3"></i><span>Other verdicts <strong>${Math.max(0, totalEval - strongCount)}</strong></span></div>
                  <p style="margin:10px 0 0;font-size:13px;color:var(--vd-sub)">${esc(ctx, totalEval)} total evaluated candidates in this workspace.</p>
                </div>
              </div>
            </div>
          </section>
        </div>

        <div class="vd-grid-2">
          <section class="vd-panel"><div class="vd-panel-head"><h2>Conversion funnel</h2></div><div class="vd-panel-body">${buildHBars(ctx, funnel)}</div></section>
          <section class="vd-panel"><div class="vd-panel-head"><h2>Score distribution</h2></div><div class="vd-panel-body">${buildHBars(ctx, buckets)}</div></section>
        </div>

        <section class="vd-panel"><div class="vd-panel-head"><h2>Saved snapshots</h2><small>${saved.length}</small></div>
          ${saved.length ? `<div class="vd-row-list">${saved.map(r => `
            <div class="vd-row-item"><span class="vd-tile vd-c0" style="width:30px;height:30px">${ic(ctx, 'FileText', 14)}</span>
              <div class="vd-row-main"><strong>${esc(ctx, r.details?.name || r.name || 'Pipeline snapshot')}</strong><small>${esc(ctx, r.job_title || '')} · ${esc(ctx, fmtDateTime(ctx, r.created_at))}</small></div>
              ${badge(ctx, r.state || 'saved')}
            </div>`).join('')}</div>` : emptyState(ctx, 'FileText', 'No snapshots yet', 'Save a point-in-time snapshot for any job.')}
        </section>

        <section class="vd-panel">
          <div class="vd-panel-head"><h2>Per-job performance</h2></div>
          ${jobPerf.length ? `<div class="vd-scroll"><table class="vd-table">
            <thead><tr><th>Job</th><th>Status</th><th>Location</th><th>Apps</th><th>Evaluated</th><th>Avg score</th><th>Shortlisted</th><th>Interviewing</th><th>Offers</th><th>Hired</th></tr></thead>
            <tbody>${jobPerf.map(j => `<tr>
              <td><a class="vd-see" href="#job/${esc(ctx, j.job_id)}">${esc(ctx, j.title)}</a></td>
              <td>${badge(ctx, j.status)}</td>
              <td>${esc(ctx, j.location || 'Remote')}</td>
              <td>${esc(ctx, j.applications ?? 0)}</td>
              <td>${esc(ctx, j.evaluated ?? 0)}</td>
              <td>${scoreChip(ctx, j.avg_score)}</td>
              <td>${esc(ctx, j.shortlisted ?? 0)}</td>
              <td>${esc(ctx, j.interviewing ?? 0)}</td>
              <td>${esc(ctx, j.offers ?? 0)}</td>
              <td><strong>${esc(ctx, j.hired ?? 0)}</strong></td>
            </tr>`).join('')}</tbody>
          </table></div>` : emptyState(ctx, 'BriefcaseBusiness', 'No jobs yet', 'Create jobs to compare performance.')}
        </section>
      </div>`;

      el.querySelectorAll('[data-rep-mo]').forEach(b => b.addEventListener('click', () => {
        const next = Number(b.dataset.repMo);
        if (next === reportMonths) return;
        reportMonths = next;
        renderReports(el, ctx, { soft: true });
      }));
      el.querySelector('#vd-rep-csv')?.addEventListener('click', () => {
        const header = ['job', 'status', 'location', 'applications', 'evaluated', 'avg_score', 'shortlisted', 'interviewing', 'offers', 'hired'];
        const csvCell = v => `"${String(v ?? '').replaceAll('"', '""')}"`;
        const lines = [header.join(','), ...jobPerf.map(j => header.map(k => csvCell(j[k])).join(','))];
        downloadFile(`vera-analytics-${reportMonths}m.csv`, lines.join('\r\n'), 'text/csv');
        ctx.notice('CSV downloaded.');
      });
      el.querySelector('#vd-rep-snap')?.addEventListener('click', () => {
        if (!jobPerf.length) { ctx.notice('Create a job first.', true); return; }
        const body = `<form id="vd-snap-form">
          <div id="vd-form-err" class="vd-form-err" hidden></div>
          <label class="vd-field">Job<select name="job_id" class="vd-select" required>${jobPerf.map(j => `<option value="${esc(ctx, j.job_id)}">${esc(ctx, j.title)}</option>`).join('')}</select></label>
          <label class="vd-field">Snapshot name<input name="name" class="vd-input" required maxlength="120" value="Pipeline Snapshot ${esc(ctx, new Date().toISOString().slice(0, 10))}"></label>
        </form>`;
        ctx.openModal(modalShell(ctx, 'Save report snapshot', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-snap-form" class="vd-btn vd-btn-primary">Save snapshot</button>`), () => {
          bindClose(ctx);
          document.getElementById('vd-snap-form')?.addEventListener('submit', async e => {
            e.preventDefault();
            const fd = new FormData(e.target);
            try {
              await api(ctx, `/api/v1/jobs/${encodeURIComponent(String(fd.get('job_id')))}/operations`, {
                method: 'POST',
                body: { kind: 'report', details: { name: String(fd.get('name')).trim() } }
              });
              ctx.closeModal();
              ctx.notice('Report snapshot saved.');
              await renderReports(el, ctx);
            } catch (err) {
              const errEl = document.getElementById('vd-form-err');
              errEl.textContent = err?.message || 'Failed to save snapshot.';
              errEl.hidden = false;
            }
          });
        });
      });
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 6. CALLS ───────────────────────────────────────────────────────── */
  async function renderCalls(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading calls…', 'split');
    try {
      const data = await api(ctx, '/api/v1/dashboard/records?kind=call&limit=200');
      if (!isCurrentRender(el, token)) return;
      const all = data.records || [];
      let stateFilter = 'all';
      let selectedId = all[0]?.record_id || null;

      const draw = () => {
        const list = all.filter(r => stateFilter === 'all' || r.state === stateFilter || r.delivery === stateFilter);
        if (list.length && !list.some(r => r.record_id === selectedId)) selectedId = list[0].record_id;
        const active = list.find(r => r.record_id === selectedId) || null;

        const detailHtml = active ? `
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap">
            <div style="display:flex;align-items:center;gap:12px">
              ${avatar(ctx, active.application_label || 'CL', true)}
              <div>
                <h2 style="margin:0;font-size:20px">${esc(ctx, active.details?.topic || 'Candidate call')}</h2>
                <div style="color:var(--vd-sub);font-size:13px">${esc(ctx, active.application_label || 'Candidate')} · ${esc(ctx, active.job_title || '')}</div>
              </div>
            </div>
            <div class="vd-actions"><span class="vd-call-rec-pill">${esc(ctx, active.delivery || active.state)}</span>${recordActionButtons(ctx, active)}</div>
          </div>
          <div class="vd-facts">
            ${active.starts_at ? `<span class="vd-fact">${ic(ctx, 'CalendarDays', 13)}${esc(ctx, fmtDateTime(ctx, active.starts_at))}</span>` : ''}
            ${active.details?.phone ? `<span class="vd-fact">${ic(ctx, 'Phone', 13)}${esc(ctx, active.details.phone)}</span>` : ''}
            <span class="vd-fact">${ic(ctx, 'Mic', 13)}Recording: ${esc(ctx, active.details?.recording || 'off')}</span>
            <span class="vd-fact">${ic(ctx, 'UserRound', 13)}${esc(ctx, active.author_email || 'Team')}</span>
          </div>
          ${active.details?.summary ? `<div class="vd-tldr"><strong>${ic(ctx, 'Star', 13)}Call summary</strong>${esc(ctx, active.details.summary)}</div>` : ''}
          ${active.details?.notes ? `<div class="vd-detail-box"><strong>Talk notes</strong>\n\n${esc(ctx, active.details.notes)}</div>` : ''}
          <div class="vd-callout">
            ${ic(ctx, 'Mic', 16)}
            <div>
              ${active.delivery === 'completed' && active.details?.recording === 'consented'
                ? `Recording access is authorized. <a class="vd-see" href="#operations">Open provider recording in Operations</a>.`
                : `External telephony transcription is not configured for this workspace. Stored summaries and call metadata are shown above.`}
            </div>
          </div>
          <div style="margin-top:16px" class="vd-actions">
            ${active.job_id ? `<a class="vd-btn vd-btn-sm" href="#job/${esc(ctx, active.job_id)}">Open job</a>` : ''}
            ${active.application_id ? `<a class="vd-btn vd-btn-sm" href="#sources/${esc(ctx, active.application_id)}">Candidate sources</a>` : ''}
            <button type="button" class="vd-btn vd-btn-sm vd-btn-ghost" data-copy-call>${ic(ctx, 'Copy', 13)}Copy summary</button>
          </div>`
          : emptyState(ctx, 'Phone', 'No calls in this view', 'Schedule a screening call or adjust your status filter.', `<button type="button" class="vd-btn vd-btn-primary vd-btn-sm" data-sched-call>${ic(ctx, 'CalendarPlus', 14)}Schedule call</button>`);

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Calls', `${all.length} scheduled and completed calls`,
            `<button type="button" class="vd-btn vd-btn-primary" data-sched-call>${ic(ctx, 'CalendarPlus', 15)}Schedule call</button>`)}
          <div class="vd-toolbar">
            <div class="vd-pills">
              ${[['all', 'All'], ['scheduled', 'Scheduled'], ['completed', 'Completed'], ['cancelled', 'Cancelled']].map(([k, l]) =>
                `<button type="button" class="vd-pill-btn${stateFilter === k ? ' is-active' : ''}" data-call-f="${k}">${l}</button>`
              ).join('')}
            </div>
            <span class="vd-meta-count">${list.length} calls</span>
          </div>
          <div class="vd-split">
            <div class="vd-split-list">
              ${list.length ? list.map(r => `
                <button type="button" class="vd-split-item${r.record_id === selectedId ? ' is-selected' : ''}" data-call-pick="${esc(ctx, r.record_id)}">
                  <div style="display:flex;justify-content:space-between;gap:8px;align-items:center">
                    <strong style="font-size:13.5px">${esc(ctx, r.details?.topic || 'Candidate call')}</strong>
                    ${badge(ctx, r.delivery || r.state)}
                  </div>
                  <div style="font-size:12px;color:var(--vd-sub);margin-top:4px">${esc(ctx, r.application_label || 'Candidate')} · ${esc(ctx, r.job_title || '')}</div>
                  <div style="font-size:11.5px;color:#7e8a84;margin-top:4px">${esc(ctx, r.starts_at ? fmtDateTime(ctx, r.starts_at) : fmtDateTime(ctx, r.created_at))}</div>
                </button>`).join('') : `<div class="vd-empty"><p>No calls match this filter.</p></div>`}
            </div>
            <div class="vd-split-detail">${detailHtml}</div>
          </div>
        </div>`;

        el.querySelectorAll('[data-sched-call]').forEach(b => b.addEventListener('click', () => openScheduleModal(ctx, 'call', '', () => renderCalls(el, ctx))));
        el.querySelectorAll('[data-call-f]').forEach(b => b.addEventListener('click', () => { stateFilter = b.dataset.callF; draw(); }));
        el.querySelectorAll('[data-call-pick]').forEach(b => b.addEventListener('click', () => { selectedId = b.dataset.callPick; draw(); }));
        el.querySelector('[data-copy-call]')?.addEventListener('click', () => {
          if (!active) return;
          copyText(ctx, `${active.details?.topic || 'Call'} — ${active.application_label || ''}\n${active.details?.summary || active.details?.notes || ''}`);
        });
        bindRecordActions(el, all, ctx, () => renderCalls(el, ctx));
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 7. INTERVIEWS & SCREENING ──────────────────────────────────────── */
  async function renderSessionList(el, ctx, mode) {
    const token = nextRenderToken(el);
    const isScreening = mode === 'screening';
    el.innerHTML = loadingState(ctx, `Loading ${isScreening ? 'screening' : 'interviews'}…`, 'table');
    try {
      const data = await api(ctx, '/api/v1/dashboard/records?kind=interview,call&limit=200');
      if (!isCurrentRender(el, token)) return;
      const all = (data.records || []).filter(r => isScreening ? r.kind === 'call' || /screen/i.test(r.details?.topic || '') : true);
      let tab = 'upcoming';

      const draw = () => {
        const now = Date.now();
        const filtered = all.filter(r => {
          if (tab === 'upcoming') return r.state === 'scheduled' && (!r.starts_at || new Date(r.starts_at).getTime() >= now - 3600000);
          if (tab === 'completed') return r.state === 'completed' || r.delivery === 'completed' || (r.state === 'scheduled' && r.starts_at && new Date(r.starts_at).getTime() < now - 3600000);
          if (tab === 'drafts') return r.state === 'draft' || r.state === 'cancelled';
          return true;
        });

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, isScreening ? 'Screening' : 'Interviews', `${all.length} scheduled sessions across accessible jobs`,
            `<button type="button" class="vd-btn vd-btn-primary" data-sess-new>${ic(ctx, 'CalendarPlus', 15)}${isScreening ? 'Schedule screen' : 'Schedule interview'}</button>`)}
          <div class="vd-tabs">
            ${[['upcoming', 'Upcoming'], ['completed', 'Completed'], ['drafts', 'Drafts & Cancelled'], ['all', 'All']].map(([k, l]) =>
              `<button type="button" class="vd-tab${tab === k ? ' is-active' : ''}" data-sess-tab="${k}">${l}</button>`
            ).join('')}
          </div>
          <section class="vd-panel">
            ${filtered.length ? `<div class="vd-scroll"><table class="vd-table">
              <thead><tr><th>Session</th><th>Type</th><th>Candidate</th><th>Job</th><th>Time</th><th>Status</th><th>Actions</th></tr></thead>
              <tbody>${filtered.map(r => `<tr>
                <td><strong>${esc(ctx, r.details?.topic || (r.kind === 'call' ? 'Screening call' : 'Interview'))}</strong><small>${esc(ctx, r.details?.recipient || r.details?.phone || '')}</small></td>
                <td>${badge(ctx, r.kind === 'call' ? 'Call' : 'Interview', 'vd-badge-nobullet')}</td>
                <td>${esc(ctx, r.application_label || '—')}</td>
                <td>${r.job_id ? `<a class="vd-see" href="#job/${esc(ctx, r.job_id)}">${esc(ctx, r.job_title)}</a>` : '—'}</td>
                <td>${esc(ctx, r.starts_at ? fmtDateTime(ctx, r.starts_at) : fmtDateTime(ctx, r.created_at))}</td>
                <td>${badge(ctx, r.delivery || r.state)}</td>
                <td><div class="vd-actions">${recordActionButtons(ctx, r)}</div></td>
              </tr>`).join('')}</tbody>
            </table></div>` : emptyState(ctx, 'CalendarDays', 'No sessions in this tab', 'Reserve a new slot to get started.', `<button type="button" class="vd-btn vd-btn-sm vd-btn-primary" data-sess-new>Schedule</button>`)}
          </section>
        </div>`;

        el.querySelectorAll('[data-sess-tab]').forEach(b => b.addEventListener('click', () => { tab = b.dataset.sessTab; draw(); }));
        el.querySelectorAll('[data-sess-new]').forEach(b => b.addEventListener('click', () => openScheduleModal(ctx, isScreening ? 'call' : 'interview', '', () => renderSessionList(el, ctx, mode))));
        bindRecordActions(el, all, ctx, () => renderSessionList(el, ctx, mode));
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }
  const renderInterviews = (el, ctx) => renderSessionList(el, ctx, 'interviews');
  const renderScreening = (el, ctx) => renderSessionList(el, ctx, 'screening');

  /* ── 8. CALENDAR ────────────────────────────────────────────────────── */
  let calMonth = new Date();
  async function renderCalendar(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading calendar…', 'calendar');
    try {
      const data = await api(ctx, '/api/v1/dashboard/records?kind=interview,call&limit=200');
      if (!isCurrentRender(el, token)) return;
      const events = (data.records || []).filter(r => r.starts_at && r.state !== 'cancelled');
      const today = new Date();

      const draw = () => {
        const year = calMonth.getFullYear();
        const month = calMonth.getMonth();
        const first = new Date(year, month, 1);
        const startOffset = first.getDay();
        const label = first.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
        const cells = Array.from({ length: 42 }, (_, i) => {
          const d = new Date(year, month, i - startOffset + 1);
          const dayEvents = events.filter(ev => isSameDay(new Date(ev.starts_at), d))
            .sort((a, b) => new Date(a.starts_at) - new Date(b.starts_at));
          return `<div class="vd-cal-cell${d.getMonth() !== month ? ' is-outside' : ''}${isSameDay(d, today) ? ' is-today' : ''}">
            <span class="vd-cal-num">${d.getDate()}</span>
            ${dayEvents.map(ev => `<button type="button" class="vd-cal-ev${ev.kind === 'call' ? ' is-call' : ''}${ev.state === 'completed' ? ' is-completed' : ''}" data-cal-ev="${esc(ctx, ev.record_id)}" title="${esc(ctx, (ev.details?.topic || ev.kind) + ' · ' + (ev.application_label || ''))}">${esc(ctx, fmtTime(ctx, ev.starts_at))} ${esc(ctx, ev.details?.topic || ev.application_label || ev.kind)}</button>`).join('')}
          </div>`;
        }).join('');

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Calendar', `${events.length} scheduled interviews & calls`,
            `<button type="button" class="vd-btn" data-cal-nav="prev">${ic(ctx, 'ChevronLeft', 15)}</button>
             <button type="button" class="vd-btn" data-cal-nav="today">Today</button>
             <button type="button" class="vd-btn" data-cal-nav="next">${ic(ctx, 'ChevronRight', 15)}</button>
             <button type="button" class="vd-btn vd-btn-primary" data-cal-new>${ic(ctx, 'CalendarPlus', 15)}Schedule meeting</button>`)}
          <section class="vd-panel">
            <div class="vd-panel-head"><h2>${esc(ctx, label)}</h2><small>Local browser time zone</small></div>
            <div class="vd-scroll">
              <div class="vd-cal-head">${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map(d => `<div>${d}</div>`).join('')}</div>
              <div class="vd-cal-grid">${cells}</div>
            </div>
          </section>
        </div>`;

        el.querySelectorAll('[data-cal-nav]').forEach(b => b.addEventListener('click', () => {
          const dir = b.dataset.calNav;
          if (dir === 'today') calMonth = new Date();
          else calMonth = new Date(year, month + (dir === 'prev' ? -1 : 1), 1);
          draw();
        }));
        el.querySelector('[data-cal-new]')?.addEventListener('click', () => openScheduleModal(ctx, 'interview', '', () => renderCalendar(el, ctx)));
        el.querySelectorAll('[data-cal-ev]').forEach(b => b.addEventListener('click', () => {
          const ev = events.find(x => x.record_id === b.dataset.calEv);
          if (!ev) return;
          const body = `
            <div class="vd-facts">
              <span class="vd-fact">${ic(ctx, ev.kind === 'call' ? 'Phone' : 'Video', 13)}${esc(ctx, KIND_LABELS[ev.kind] || ev.kind)}</span>
              ${badge(ctx, ev.delivery || ev.state)}
            </div>
            <p><strong>When:</strong> ${esc(ctx, fmtDateTime(ctx, ev.starts_at))}${ev.ends_at ? ` – ${esc(ctx, fmtTime(ctx, ev.ends_at))}` : ''}</p>
            <p><strong>Candidate:</strong> ${esc(ctx, ev.application_label || '—')}</p>
            <p><strong>Job:</strong> ${esc(ctx, ev.job_title || '—')}</p>
            ${ev.details?.recipient ? `<p><strong>Recipient:</strong> ${esc(ctx, ev.details.recipient)}</p>` : ''}
            ${ev.details?.phone ? `<p><strong>Phone:</strong> ${esc(ctx, ev.details.phone)}</p>` : ''}
            ${ev.details?.notes ? `<div class="vd-detail-box">${esc(ctx, ev.details.notes)}</div>` : ''}`;
          const foot = `${recordActionButtons(ctx, ev)}<button type="button" class="vd-btn" data-vd-close>Close</button>`;
          ctx.openModal(modalShell(ctx, ev.details?.topic || 'Meeting details', body, foot), () => {
            bindClose(ctx);
            bindRecordActions(document.getElementById('modal'), [ev], ctx, async () => { ctx.closeModal(); await renderCalendar(el, ctx); });
          });
        }));
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  function highlightQuery(ctx, text, query) {
    const raw = String(text ?? '');
    const q = String(query || '').trim();
    if (!q || q.length < 2 || q.toLowerCase() === '/pipeline') return esc(ctx, raw);
    const lowerRaw = raw.toLowerCase();
    const lowerQ = q.toLowerCase();
    let out = '';
    let idx = 0;
    while (idx < raw.length) {
      const hit = lowerRaw.indexOf(lowerQ, idx);
      if (hit === -1) {
        out += esc(ctx, raw.slice(idx));
        break;
      }
      out += esc(ctx, raw.slice(idx, hit));
      out += `<mark class="vd-mark">${esc(ctx, raw.slice(hit, hit + q.length))}</mark>`;
      idx = hit + q.length;
    }
    return out;
  }

  /* ── 9. SOURCING ────────────────────────────────────────────────────── */
  async function renderSourcing(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading sourcing workspace…', 'sourcing');
    try {
      const [recData, strongData, jobsData, allCandData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/records?kind=search,list&limit=200'),
        api(ctx, '/api/v1/dashboard/candidates?verdict=Strong%20Match&limit=100'),
        api(ctx, '/api/v1/jobs'),
        api(ctx, '/api/v1/dashboard/candidates?limit=200')
      ]);
      if (!isCurrentRender(el, token)) return;
      let records = recData.records || [];
      let searches = records.filter(r => r.kind === 'search');
      let lists = records.filter(r => r.kind === 'list');
      const strong = strongData.candidates || [];
      const allCands = allCandData.candidates || [];
      const candById = new Map(allCands.map(c => [c.application_id, c]));
      const rediscover = allCands.filter(c => ['rejected', 'withdrawn', 'screened', 'shortlisted'].includes(c.stage) && (c.latest_score || 0) >= 65);
      const jobs = jobsData.jobs || [];
      let tab = 'searches';
      let lastMatches = null;
      let lastQuery = '';
      let lastJobId = jobs[0]?.job_id || '';

      const draw = () => {
        let contentHtml = '';
        if (tab === 'searches') {
          contentHtml = searches.length ? `<div class="vd-row-list">${searches.map(r => `
            <div class="vd-row-item">
              <span class="vd-tile vd-c1" style="width:32px;height:32px">${ic(ctx, 'Search', 15)}</span>
              <div class="vd-row-main"><strong>${esc(ctx, r.details?.query || 'Search')}</strong><small>${esc(ctx, r.job_title || '')} · ${esc(ctx, fmtDateTime(ctx, r.created_at))}</small></div>
              <button type="button" class="vd-btn vd-btn-sm" data-repeat-id="${esc(ctx, r.record_id)}">${ic(ctx, 'RotateCcw', 13)}Repeat</button>
            </div>`).join('')}</div>` : emptyState(ctx, 'Search', 'No saved searches yet', 'Run a passage search or /pipeline query above.');
        } else if (tab === 'lists') {
          contentHtml = lists.length ? `<div class="vd-row-list">${lists.map(r => `
            <div class="vd-row-item">
              <span class="vd-tile vd-c0" style="width:32px;height:32px">${ic(ctx, 'ListChecks', 15)}</span>
              <div class="vd-row-main"><strong>${esc(ctx, r.details?.list_name || 'Shortlist')}</strong><small>${esc(ctx, r.application_label || '')} · ${esc(ctx, r.job_title || '')}</small></div>
              ${r.application_id ? `<a class="vd-btn vd-btn-sm vd-btn-ghost" href="#sources/${esc(ctx, r.application_id)}">Sources</a>` : ''}
            </div>`).join('')}</div>` : emptyState(ctx, 'ListChecks', 'No shortlists yet', 'Add promising candidates to a named shortlist.');
        } else {
          const rows = tab === 'strong' ? strong : rediscover;
          contentHtml = rows.length ? `<div class="vd-scroll"><table class="vd-table">
            <thead><tr><th>Candidate</th><th>Job</th><th>Stage</th><th>Score</th><th>Verdict</th><th></th></tr></thead>
            <tbody>${rows.map(c => `<tr>
              <td><div class="vd-cell-flex">${avatar(ctx, c.display_label)}<strong>${esc(ctx, c.display_label)}</strong></div></td>
              <td><a class="vd-see" href="#job/${esc(ctx, c.job_id)}">${esc(ctx, c.job_title)}</a></td>
              <td>${badge(ctx, stageLabel(ctx, c.stage))}</td>
              <td>${scoreChip(ctx, c.latest_score)}</td>
              <td>${badge(ctx, c.verdict || 'Unscored')}</td>
              <td><a class="vd-btn vd-btn-sm vd-btn-ghost" href="#sources/${esc(ctx, c.application_id)}">Sources</a></td>
            </tr>`).join('')}</tbody>
          </table></div>` : emptyState(ctx, 'Sparkles', 'No candidates found', 'Evaluate candidates to surface strong matches.');
        }

        const qLower = lastQuery.trim().toLowerCase();
        const isPipeline = qLower === '/pipeline';
        const matchCandidate = c => {
          if (!qLower || isPipeline) return false;
          const hay = [
            c.display_label, c.synthetic_label, c.job_title, c.stage,
            stageLabel(ctx, c.stage), c.verdict,
            c.latest_score !== null && c.latest_score !== undefined ? String(Math.round(Number(c.latest_score))) : ''
          ].join(' ').toLowerCase();
          return hay.includes(qLower);
        };
        const selectedJobMatches = lastMatches && !isPipeline ? allCands.filter(c => (!lastJobId || c.job_id === lastJobId) && matchCandidate(c)) : [];
        const crossJobMatches = lastMatches && !isPipeline && !selectedJobMatches.length ? allCands.filter(matchCandidate) : [];
        const profileMatches = selectedJobMatches.length ? selectedJobMatches : crossJobMatches;

        const renderCandMatchCard = (c, excerptHtml = '') => `
          <div class="vd-match-card">
            <div class="vd-match-head">
              <div class="vd-cell-flex">
                ${avatar(ctx, c.display_label)}
                <div>
                  <strong>${esc(ctx, c.display_label)}</strong>
                  <small>${esc(ctx, c.job_title || '')}${c.match_summary ? ' · ' + esc(ctx, formatMatchSummary(c.match_summary)) : ''}</small>
                </div>
              </div>
              <div class="vd-match-meta">
                ${badge(ctx, stageLabel(ctx, c.stage))}
                ${scoreChip(ctx, c.latest_score)}
                ${c.verdict ? badge(ctx, c.verdict) : ''}
              </div>
            </div>
            ${excerptHtml ? `<div class="vd-match-excerpt">${excerptHtml}</div>` : ''}
            <div class="vd-actions" style="margin-top:10px">
              <a class="vd-btn vd-btn-sm" href="#sources/${esc(ctx, c.application_id)}">Open sources</a>
              ${c.job_id ? `<a class="vd-btn vd-btn-sm vd-btn-ghost" href="#job/${esc(ctx, c.job_id)}">Open job</a>` : ''}
              ${c.latest_run_id ? `<a class="vd-btn vd-btn-sm vd-btn-ghost" href="#run/${esc(ctx, c.latest_run_id)}">View run</a>` : ''}
            </div>
          </div>`;

        const passageMatches = lastMatches?.matches || [];
        const resultsBody = lastMatches ? (lastMatches.pipeline
          ? buildHBars(ctx, Object.entries(lastMatches.pipeline.stages || {}).map(([k, v]) => ({ label: stageLabel(ctx, k), value: v, color: stageColor(ctx, k) })))
          : `${passageMatches.length
              ? `<div class="vd-match-group"><h3>Redacted résumé passage matches (${passageMatches.length})</h3>${passageMatches.map(m => {
                  const cand = candById.get(m.application);
                  const excerptHtml = highlightQuery(ctx, m.excerpt, lastQuery);
                  if (cand) return renderCandMatchCard(cand, excerptHtml);
                  return `<div class="vd-match-card"><div class="vd-match-excerpt">${excerptHtml}</div><div class="vd-actions" style="margin-top:10px"><a class="vd-btn vd-btn-sm" href="#sources/${esc(ctx, m.application)}">Open sources</a></div></div>`;
                }).join('')}</div>`
              : ''}
            ${profileMatches.length
              ? `<div class="vd-match-group"${passageMatches.length ? ' style="margin-top:16px"' : ''}><h3>Matching candidate profiles (${profileMatches.length}${!selectedJobMatches.length && crossJobMatches.length ? ' across all jobs' : ''})</h3>${profileMatches.map(c => renderCandMatchCard(c, '')).join('')}</div>`
              : ''}
            ${!passageMatches.length && !profileMatches.length
              ? `<p style="color:var(--vd-sub);margin:0">No matching redacted passages or candidate profiles found for "${esc(ctx, lastQuery)}".</p>`
              : ''}`
        ) : '';

        const resultsBox = lastMatches ? `<section class="vd-panel">
          <div class="vd-panel-head"><h2>Search results${lastQuery ? ` <small style="margin-left:6px">“${esc(ctx, lastQuery)}”</small>` : ''}</h2><button type="button" class="vd-btn vd-btn-sm vd-btn-ghost" id="vd-clear-res">Clear</button></div>
          <div class="vd-panel-body">${resultsBody}</div></section>` : '';

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Sourcing', 'Search redacted resume passages, manage shortlists, and rediscover strong talent',
            `<button type="button" class="vd-btn" id="vd-new-list">${ic(ctx, 'Plus', 14)}New shortlist</button>`)}
          <div class="vd-hero">
            <h2>Find evidence inside active résumés</h2>
            <p>Search an exact phrase in redacted source passages, candidate reference (e.g. <code>CAND-104</code>), stage, verdict, or type <code>/pipeline</code> for live stage totals.</p>
            <form class="vd-hero-form" id="vd-src-form">
              <select name="job_id" class="vd-select" required>${jobs.map(j => `<option value="${esc(ctx, j.job_id)}"${j.job_id === lastJobId ? ' selected' : ''}>${esc(ctx, j.title)}</option>`).join('')}</select>
              <input name="query" class="vd-input" required value="${esc(ctx, lastQuery)}" placeholder="e.g. Kubernetes, CAND-104, Strong Match, or /pipeline">
              <button type="submit" class="vd-btn vd-btn-green">${ic(ctx, 'Search', 14)}Search</button>
            </form>
          </div>
          ${resultsBox}
          <div class="vd-tabs">
            <button type="button" class="vd-tab${tab === 'searches' ? ' is-active' : ''}" data-src-tab="searches">Saved searches <span class="vd-tab-count">${searches.length}</span></button>
            <button type="button" class="vd-tab${tab === 'lists' ? ' is-active' : ''}" data-src-tab="lists">Shortlists <span class="vd-tab-count">${lists.length}</span></button>
            <button type="button" class="vd-tab${tab === 'strong' ? ' is-active' : ''}" data-src-tab="strong">Strong matches <span class="vd-tab-count">${strong.length}</span></button>
            <button type="button" class="vd-tab${tab === 'rediscover' ? ' is-active' : ''}" data-src-tab="rediscover">Rediscover <span class="vd-tab-count">${rediscover.length}</span></button>
          </div>
          <section class="vd-panel">${contentHtml}</section>
        </div>`;

        el.querySelectorAll('[data-src-tab]').forEach(b => b.addEventListener('click', () => { tab = b.dataset.srcTab; draw(); }));
        el.querySelector('#vd-clear-res')?.addEventListener('click', () => { lastMatches = null; lastQuery = ''; draw(); });
        el.querySelector('#vd-src-form')?.addEventListener('submit', async e => {
          e.preventDefault();
          const fd = new FormData(e.target);
          const qVal = String(fd.get('query') || '').trim();
          const jVal = String(fd.get('job_id') || '');
          try {
            const res = await api(ctx, `/api/v1/jobs/${encodeURIComponent(jVal)}/operations`, {
              method: 'POST',
              body: { kind: 'search', details: { query: qVal } }
            });
            lastMatches = res;
            lastQuery = qVal;
            lastJobId = jVal;
            ctx.notice('Search saved.');
            try {
              const refreshed = await api(ctx, '/api/v1/dashboard/records?kind=search,list&limit=200');
              records = refreshed.records || [];
              searches = records.filter(r => r.kind === 'search');
              lists = records.filter(r => r.kind === 'list');
            } catch {}
            draw();
          } catch (err) {
            ctx.notice(err?.message || 'Search failed.', true);
          }
        });
        el.querySelectorAll('[data-repeat-id]').forEach(btn => {
          btn.addEventListener('click', async () => {
            const rec = searches.find(r => r.record_id === btn.dataset.repeatId);
            if (!rec?.job_id) return;
            try {
              lastMatches = await api(ctx, `/api/v1/jobs/${encodeURIComponent(rec.job_id)}/operations`, {
                method: 'POST',
                body: { action: 'repeat', id: rec.record_id, revision: rec.revision }
              });
              lastQuery = rec.details?.query || '';
              lastJobId = rec.job_id;
              draw();
            } catch (err) {
              ctx.notice(err?.message || 'Could not repeat search.', true);
            }
          });
        });
        el.querySelector('#vd-new-list')?.addEventListener('click', () => {
          const allApps = allCandData.candidates || [];
          if (!allApps.length) { ctx.notice('No candidates available.', true); return; }
          const body = `<form id="vd-list-form">
            <label class="vd-field">Candidate<select name="app" class="vd-select" required>${allApps.map(c => `<option value="${esc(ctx, c.job_id)}|${esc(ctx, c.application_id)}">${esc(ctx, c.display_label)} · ${esc(ctx, c.job_title)}</option>`).join('')}</select></label>
            <label class="vd-field">Shortlist name<input name="list_name" class="vd-input" required maxlength="120" placeholder="e.g. Finalists Q1"></label>
          </form>`;
          ctx.openModal(modalShell(ctx, 'Add to shortlist', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-list-form" class="vd-btn vd-btn-primary">Save</button>`), () => {
            bindClose(ctx);
            document.getElementById('vd-list-form')?.addEventListener('submit', async e => {
              e.preventDefault();
              const fd = new FormData(e.target);
              const [jobId, appId] = String(fd.get('app')).split('|');
              try {
                await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}/operations`, {
                  method: 'POST',
                  body: { kind: 'list', application_id: appId, details: { list_name: String(fd.get('list_name')).trim() } }
                });
                ctx.closeModal();
                ctx.notice('Candidate added to shortlist.');
                await renderSourcing(el, ctx);
              } catch (err) {
                ctx.notice(err?.message || 'Failed to save shortlist.', true);
              }
            });
          });
        });
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 10. APPLICATION REVIEW ─────────────────────────────────────────── */
  async function renderReview(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading review queue…', 'table');
    try {
      const [candData, revData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/candidates?limit=200'),
        api(ctx, '/api/v1/dashboard/records?kind=review&limit=200')
      ]);
      if (!isCurrentRender(el, token)) return;
      const queue = (candData.candidates || []).filter(c => ['submitted', 'screened'].includes(c.stage));
      const reviews = revData.records || [];

      const quickMove = async (c, target) => {
        try {
          await api(ctx, `/api/v1/jobs/${encodeURIComponent(c.job_id)}/applications/${encodeURIComponent(c.application_id)}`, {
            method: 'PATCH',
            body: { stage: target, updated_at: c.updated_at }
          });
          ctx.notice(`${c.display_label} moved to ${stageLabel(ctx, target)}.`);
          if (typeof ctx.refreshCounts === 'function') ctx.refreshCounts();
          await renderReview(el, ctx);
        } catch (err) {
          ctx.notice(err?.message || 'Could not move candidate.', true);
        }
      };

      el.innerHTML = `<div class="vd-wrap">
        ${heading(ctx, 'Application review', `${queue.length} candidates awaiting decision · ${reviews.length} reviews recorded`)}
        <section class="vd-panel">
          <div class="vd-panel-head"><h2>Inbox queue</h2><small>Submitted &amp; screened candidates</small></div>
          ${queue.length ? `<div class="vd-scroll"><table class="vd-table">
            <thead><tr><th>Candidate</th><th>Job</th><th>Stage</th><th>Score</th><th>Verdict</th><th>Quick action</th></tr></thead>
            <tbody>${queue.map(c => `<tr>
              <td><div class="vd-cell-flex">${avatar(ctx, c.display_label)}<div><strong>${esc(ctx, c.display_label)}</strong><small>${esc(ctx, fmtDate(ctx, c.created_at))}</small></div></div></td>
              <td><a class="vd-see" href="#job/${esc(ctx, c.job_id)}">${esc(ctx, c.job_title)}</a></td>
              <td>${badge(ctx, stageLabel(ctx, c.stage))}</td>
              <td>${scoreChip(ctx, c.latest_score)}</td>
              <td>${c.verdict ? badge(ctx, c.verdict) : '—'}</td>
              <td><div class="vd-actions">
                <button type="button" class="vd-btn vd-btn-sm" data-rev-write="${esc(ctx, c.application_id)}">${ic(ctx, 'Pencil', 12)}Review</button>
                <button type="button" class="vd-btn vd-btn-sm vd-btn-green" data-rev-move="shortlisted" data-rev-app="${esc(ctx, c.application_id)}">Shortlist</button>
                <button type="button" class="vd-btn vd-btn-sm" data-rev-move="interviewing" data-rev-app="${esc(ctx, c.application_id)}">Interview</button>
                <button type="button" class="vd-btn vd-btn-sm vd-btn-danger" data-rev-move="rejected" data-rev-app="${esc(ctx, c.application_id)}">Reject</button>
              </div></td>
            </tr>`).join('')}</tbody>
          </table></div>` : emptyState(ctx, 'CircleCheck', 'Inbox clear', 'All submitted and screened candidates have been triaged.')}
        </section>

        <section class="vd-panel">
          <div class="vd-panel-head"><h2>Submitted reviews</h2><small>${reviews.length}</small></div>
          ${reviews.length ? `<div class="vd-row-list">${reviews.map(r => `
            <div class="vd-row-item">
              <span class="vd-tile vd-c2" style="width:32px;height:32px">${ic(ctx, 'ClipboardList', 15)}</span>
              <div class="vd-row-main"><strong>${esc(ctx, r.application_label || 'Candidate')} · ${esc(ctx, r.job_title || '')}</strong><small>${esc(ctx, r.details?.assessment || '')}</small></div>
              <small>${esc(ctx, relTime(ctx, r.created_at))}</small>
            </div>`).join('')}</div>` : emptyState(ctx, 'FileText', 'No reviews yet', 'Click Review on any candidate to record evidence and feedback.')}
        </section>
      </div>`;

      el.querySelectorAll('[data-rev-move]').forEach(btn => {
        btn.addEventListener('click', () => {
          const c = queue.find(x => x.application_id === btn.dataset.revApp);
          if (c) quickMove(c, btn.dataset.revMove);
        });
      });
      el.querySelectorAll('[data-rev-write]').forEach(btn => {
        btn.addEventListener('click', () => {
          const c = queue.find(x => x.application_id === btn.dataset.revWrite);
          if (!c) return;
          const body = `<form id="vd-rev-form">
            <p style="margin-top:0;color:var(--vd-sub)">Candidate: <strong>${esc(ctx, c.display_label)}</strong> · ${esc(ctx, c.job_title)}</p>
            <label class="vd-field">Evidence &amp; assessment<textarea name="assessment" class="vd-textarea" rows="5" required maxlength="4000" placeholder="Summarize rubric evidence, strengths, and gaps…"></textarea></label>
          </form>`;
          ctx.openModal(modalShell(ctx, 'Submit review', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-rev-form" class="vd-btn vd-btn-primary">Save review</button>`), () => {
            bindClose(ctx);
            document.getElementById('vd-rev-form')?.addEventListener('submit', async e => {
              e.preventDefault();
              const fd = new FormData(e.target);
              try {
                await api(ctx, `/api/v1/jobs/${encodeURIComponent(c.job_id)}/operations`, {
                  method: 'POST',
                  body: { kind: 'review', application_id: c.application_id, details: { assessment: String(fd.get('assessment')).trim() } }
                });
                ctx.closeModal();
                ctx.notice('Review saved.');
                await renderReview(el, ctx);
              } catch (err) {
                ctx.notice(err?.message || 'Failed to save review.', true);
              }
            });
          });
        });
      });
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 11. OUTREACH ───────────────────────────────────────────────────── */
  async function renderOutreach(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading outreach…', 'table');
    try {
      const [recData, candData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/records?kind=outreach&limit=200'),
        api(ctx, '/api/v1/dashboard/candidates?limit=200')
      ]);
      if (!isCurrentRender(el, token)) return;
      const all = recData.records || [];
      const cands = candData.candidates || [];
      let tab = 'all';

      const draw = () => {
        const list = all.filter(r => tab === 'all' || r.state === tab || r.delivery === tab);
        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Outreach', `${all.length} candidate message drafts & sends`,
            `<button type="button" class="vd-btn vd-btn-primary" id="vd-new-out">${ic(ctx, 'Send', 14)}New outreach</button>`)}
          <div class="vd-tabs">
            ${[['all', 'All'], ['draft', 'Drafts'], ['approved', 'Approved'], ['sent', 'Sent']].map(([k, l]) =>
              `<button type="button" class="vd-tab${tab === k ? ' is-active' : ''}" data-out-tab="${k}">${l}</button>`
            ).join('')}
          </div>
          <section class="vd-panel">
            ${list.length ? `<div class="vd-scroll"><table class="vd-table">
              <thead><tr><th>Subject</th><th>Candidate</th><th>Recipient</th><th>Status</th><th>Updated</th><th>Actions</th></tr></thead>
              <tbody>${list.map(r => `<tr>
                <td><strong>${esc(ctx, r.details?.subject || 'Outreach')}</strong><small>${esc(ctx, (r.details?.message || '').slice(0, 72))}</small></td>
                <td>${esc(ctx, r.application_label || '—')}<small>${esc(ctx, r.job_title || '')}</small></td>
                <td>${esc(ctx, r.details?.recipient || '—')}</td>
                <td>${badge(ctx, r.delivery || r.state)}</td>
                <td>${esc(ctx, relTime(ctx, r.updated_at || r.created_at))}</td>
                <td><div class="vd-actions">${recordActionButtons(ctx, r)}</div></td>
              </tr>`).join('')}</tbody>
            </table></div>` : emptyState(ctx, 'Mail', 'No outreach messages', 'Draft a message for manager approval.', `<button type="button" class="vd-btn vd-btn-primary vd-btn-sm" id="vd-new-out-empty">New outreach</button>`)}
          </section>
        </div>`;

        el.querySelectorAll('[data-out-tab]').forEach(b => b.addEventListener('click', () => { tab = b.dataset.outTab; draw(); }));
        const openNew = () => {
          if (!cands.length) { ctx.notice('No candidates available.', true); return; }
          const body = `<form id="vd-out-form">
            <div id="vd-form-err" class="vd-form-err" hidden></div>
            <label class="vd-field">Candidate<select name="app" class="vd-select" required>${cands.map(c => `<option value="${esc(ctx, c.job_id)}|${esc(ctx, c.application_id)}">${esc(ctx, c.display_label)} · ${esc(ctx, c.job_title)}</option>`).join('')}</select></label>
            <label class="vd-field">Recipient email<input name="recipient" type="email" class="vd-input" required placeholder="candidate@example.com"></label>
            <label class="vd-field">Subject<input name="subject" class="vd-input" required maxlength="200" placeholder="Interview invitation"></label>
            <label class="vd-field">Message<textarea name="message" class="vd-textarea" rows="5" required maxlength="4000"></textarea></label>
          </form>`;
          ctx.openModal(modalShell(ctx, 'Draft outreach email', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-out-form" class="vd-btn vd-btn-primary">Save draft</button>`), () => {
            bindClose(ctx);
            document.getElementById('vd-out-form')?.addEventListener('submit', async e => {
              e.preventDefault();
              const fd = new FormData(e.target);
              const [jobId, appId] = String(fd.get('app')).split('|');
              try {
                await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}/operations`, {
                  method: 'POST',
                  body: { kind: 'outreach', application_id: appId, details: { recipient: String(fd.get('recipient')).trim(), subject: String(fd.get('subject')).trim(), message: String(fd.get('message')).trim() } }
                });
                ctx.closeModal();
                ctx.notice('Outreach draft saved for approval.');
                await renderOutreach(el, ctx);
              } catch (err) {
                const errEl = document.getElementById('vd-form-err');
                errEl.textContent = err?.message || 'Failed to save draft.';
                errEl.hidden = false;
              }
            });
          });
        };
        el.querySelector('#vd-new-out')?.addEventListener('click', openNew);
        el.querySelector('#vd-new-out-empty')?.addEventListener('click', openNew);
        bindRecordActions(el, all, ctx, () => renderOutreach(el, ctx));
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 12. OFFERS ─────────────────────────────────────────────────────── */
  async function renderOffers(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading offers…', 'offers');
    try {
      const [recData, candData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/records?kind=offer&limit=200'),
        api(ctx, '/api/v1/dashboard/candidates?limit=200')
      ]);
      if (!isCurrentRender(el, token)) return;
      const all = recData.records || [];
      const cands = candData.candidates || [];

      el.innerHTML = `<div class="vd-wrap">
        ${heading(ctx, 'Offers', `${all.length} offer drafts & approvals`,
          `<button type="button" class="vd-btn vd-btn-primary" id="vd-new-offer">${ic(ctx, 'Plus', 14)}New offer</button>`)}
        <div class="vd-metrics">
          <div class="vd-metric"><div class="vd-metric-top"><span>Drafts</span></div><strong class="vd-metric-val">${all.filter(r => r.state === 'draft').length}</strong></div>
          <div class="vd-metric"><div class="vd-metric-top"><span>Approved</span></div><strong class="vd-metric-val">${all.filter(r => r.state === 'approved').length}</strong></div>
          <div class="vd-metric"><div class="vd-metric-top"><span>Sent</span></div><strong class="vd-metric-val">${all.filter(r => r.delivery === 'sent' || r.state === 'sent').length}</strong></div>
          <div class="vd-metric"><div class="vd-metric-top"><span>Hired candidates</span></div><strong class="vd-metric-val">${cands.filter(c => c.stage === 'hired').length}</strong></div>
        </div>
        <section class="vd-panel">
          ${all.length ? `<div class="vd-scroll"><table class="vd-table">
            <thead><tr><th>Candidate</th><th>Job</th><th>Recipient</th><th>Terms summary</th><th>Status</th><th>Actions</th></tr></thead>
            <tbody>${all.map(r => `<tr>
              <td><strong>${esc(ctx, r.application_label || '—')}</strong></td>
              <td>${r.job_id ? `<a class="vd-see" href="#job/${esc(ctx, r.job_id)}">${esc(ctx, r.job_title)}</a>` : '—'}</td>
              <td>${esc(ctx, r.details?.recipient || '—')}</td>
              <td style="max-width:260px">${esc(ctx, (r.details?.terms || '').slice(0, 90))}</td>
              <td>${badge(ctx, r.delivery || r.state)}</td>
              <td><div class="vd-actions">${recordActionButtons(ctx, r)}</div></td>
            </tr>`).join('')}</tbody>
          </table></div>` : emptyState(ctx, 'FileText', 'No offers yet', 'Create an offer draft to route for approval.')}
        </section>
      </div>`;

      el.querySelector('#vd-new-offer')?.addEventListener('click', () => {
        if (!cands.length) { ctx.notice('No candidates available.', true); return; }
        const body = `<form id="vd-offer-form">
          <div id="vd-form-err" class="vd-form-err" hidden></div>
          <label class="vd-field">Candidate<select name="app" class="vd-select" required>${cands.map(c => `<option value="${esc(ctx, c.job_id)}|${esc(ctx, c.application_id)}">${esc(ctx, c.display_label)} · ${esc(ctx, c.job_title)}</option>`).join('')}</select></label>
          <label class="vd-field">Recipient email<input name="recipient" type="email" class="vd-input" required placeholder="candidate@example.com"></label>
          <label class="vd-field">Offer terms<textarea name="terms" class="vd-textarea" rows="5" required maxlength="4000" placeholder="Role, compensation, start date, equity/benefits…"></textarea></label>
        </form>`;
        ctx.openModal(modalShell(ctx, 'Create offer draft', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-offer-form" class="vd-btn vd-btn-primary">Save draft</button>`), () => {
          bindClose(ctx);
          document.getElementById('vd-offer-form')?.addEventListener('submit', async e => {
            e.preventDefault();
            const fd = new FormData(e.target);
            const [jobId, appId] = String(fd.get('app')).split('|');
            try {
              await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}/operations`, {
                method: 'POST',
                body: { kind: 'offer', application_id: appId, details: { recipient: String(fd.get('recipient')).trim(), terms: String(fd.get('terms')).trim() } }
              });
              ctx.closeModal();
              ctx.notice('Offer draft saved.');
              await renderOffers(el, ctx);
            } catch (err) {
              const errEl = document.getElementById('vd-form-err');
              errEl.textContent = err?.message || 'Failed to save offer.';
              errEl.hidden = false;
            }
          });
        });
      });
      bindRecordActions(el, all, ctx, () => renderOffers(el, ctx));
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 13. REFERRALS & REWARDS ────────────────────────────────────────── */
  async function renderReferrals(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading referrals…', 'table');
    try {
      const [recData, candData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/records?kind=referral,reward&limit=200'),
        api(ctx, '/api/v1/dashboard/candidates?limit=200')
      ]);
      if (!isCurrentRender(el, token)) return;
      const all = recData.records || [];
      const referrals = all.filter(r => r.kind === 'referral');
      const rewards = all.filter(r => r.kind === 'reward');
      const cands = candData.candidates || [];
      let tab = 'referrals';

      const draw = () => {
        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Referrals & rewards', `${referrals.length} referrals · ${rewards.length} reward payouts`,
            `<button type="button" class="vd-btn" id="vd-add-rew">${ic(ctx, 'Star', 14)}Log reward</button>
             <button type="button" class="vd-btn vd-btn-primary" id="vd-add-ref">${ic(ctx, 'UserPlus', 14)}Add referral</button>`)}
          <div class="vd-tabs">
            <button type="button" class="vd-tab${tab === 'referrals' ? ' is-active' : ''}" data-ref-tab="referrals">Referrals <span class="vd-tab-count">${referrals.length}</span></button>
            <button type="button" class="vd-tab${tab === 'rewards' ? ' is-active' : ''}" data-ref-tab="rewards">Rewards <span class="vd-tab-count">${rewards.length}</span></button>
          </div>
          <section class="vd-panel">
            ${tab === 'referrals'
              ? (referrals.length ? `<div class="vd-scroll"><table class="vd-table">
                  <thead><tr><th>Referrer</th><th>Candidate</th><th>Job</th><th>Recorded</th><th>Status</th></tr></thead>
                  <tbody>${referrals.map(r => `<tr>
                    <td><strong>${esc(ctx, r.details?.referrer || '—')}</strong></td>
                    <td>${esc(ctx, r.application_label || '—')}</td>
                    <td>${esc(ctx, r.job_title || '—')}</td>
                    <td>${esc(ctx, fmtDate(ctx, r.created_at))}</td>
                    <td>${badge(ctx, r.state)}</td>
                  </tr>`).join('')}</tbody>
                </table></div>` : emptyState(ctx, 'UserPlus', 'No referrals recorded', 'Track employee referrals here.'))
              : (rewards.length ? `<div class="vd-scroll"><table class="vd-table">
                  <thead><tr><th>Candidate</th><th>Job</th><th>Amount</th><th>Status</th><th>Actions</th></tr></thead>
                  <tbody>${rewards.map(r => `<tr>
                    <td><strong>${esc(ctx, r.application_label || '—')}</strong></td>
                    <td>${esc(ctx, r.job_title || '—')}</td>
                    <td><strong>${esc(ctx, r.details?.currency || '')} ${esc(ctx, r.details?.amount || '')}</strong></td>
                    <td>${badge(ctx, r.delivery || r.state)}</td>
                    <td><div class="vd-actions">${recordActionButtons(ctx, r)}</div></td>
                  </tr>`).join('')}</tbody>
                </table></div>` : emptyState(ctx, 'Star', 'No rewards logged', 'Create a payout draft tied to a referral.'))}
          </section>
        </div>`;

        el.querySelectorAll('[data-ref-tab]').forEach(b => b.addEventListener('click', () => { tab = b.dataset.refTab; draw(); }));
        el.querySelector('#vd-add-ref')?.addEventListener('click', () => {
          if (!cands.length) { ctx.notice('No candidates available.', true); return; }
          const body = `<form id="vd-ref-form">
            <label class="vd-field">Candidate<select name="app" class="vd-select" required>${cands.map(c => `<option value="${esc(ctx, c.job_id)}|${esc(ctx, c.application_id)}">${esc(ctx, c.display_label)} · ${esc(ctx, c.job_title)}</option>`).join('')}</select></label>
            <label class="vd-field">Referrer reference<input name="referrer" class="vd-input" required maxlength="120" placeholder="e.g. EMP-014 or team reference"></label>
          </form>`;
          ctx.openModal(modalShell(ctx, 'Record referral', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-ref-form" class="vd-btn vd-btn-primary">Save</button>`), () => {
            bindClose(ctx);
            document.getElementById('vd-ref-form')?.addEventListener('submit', async e => {
              e.preventDefault();
              const fd = new FormData(e.target);
              const [jobId, appId] = String(fd.get('app')).split('|');
              try {
                await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}/operations`, {
                  method: 'POST',
                  body: { kind: 'referral', application_id: appId, details: { referrer: String(fd.get('referrer')).trim() } }
                });
                ctx.closeModal();
                ctx.notice('Referral saved.');
                await renderReferrals(el, ctx);
              } catch (err) {
                ctx.notice(err?.message || 'Failed to save referral.', true);
              }
            });
          });
        });
        el.querySelector('#vd-add-rew')?.addEventListener('click', () => {
          if (!referrals.length) { ctx.notice('Add a referral before logging a reward.', true); return; }
          const body = `<form id="vd-rew-form">
            <label class="vd-field">Referral<select name="ref" class="vd-select" required>${referrals.map(r => `<option value="${esc(ctx, r.job_id)}|${esc(ctx, r.application_id)}|${esc(ctx, r.record_id)}">${esc(ctx, r.details?.referrer || 'Ref')} · ${esc(ctx, r.application_label || '')}</option>`).join('')}</select></label>
            <div class="vd-field-row">
              <label class="vd-field">Amount<input name="amount" class="vd-input" required pattern="(?:0|[1-9]\\d{0,6})\\.\\d\\d" placeholder="1500.00"></label>
              <label class="vd-field">Currency<input name="currency" class="vd-input" required pattern="[A-Z]{3}" value="USD" maxlength="3"></label>
            </div>
          </form>`;
          ctx.openModal(modalShell(ctx, 'Log referral reward draft', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-rew-form" class="vd-btn vd-btn-primary">Save draft</button>`), () => {
            bindClose(ctx);
            document.getElementById('vd-rew-form')?.addEventListener('submit', async e => {
              e.preventDefault();
              const fd = new FormData(e.target);
              const [jobId, appId, refId] = String(fd.get('ref')).split('|');
              try {
                await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}/operations`, {
                  method: 'POST',
                  body: { kind: 'reward', application_id: appId, details: { referral: refId, amount: String(fd.get('amount')).trim(), currency: String(fd.get('currency')).trim().toUpperCase() } }
                });
                ctx.closeModal();
                ctx.notice('Reward draft logged.');
                await renderReferrals(el, ctx);
              } catch (err) {
                ctx.notice(err?.message || 'Admin permissions required or invalid reward.', true);
              }
            });
          });
        });
        bindRecordActions(el, all, ctx, () => renderReferrals(el, ctx));
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 14. NOTES ──────────────────────────────────────────────────────── */
  async function renderNotes(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading notes library…', 'notes');
    try {
      const [recData, candData, jobsData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/records?kind=note&limit=200'),
        api(ctx, '/api/v1/dashboard/candidates?limit=200'),
        api(ctx, '/api/v1/jobs')
      ]);
      if (!isCurrentRender(el, token)) return;
      const all = recData.records || [];
      const cands = candData.candidates || [];
      const jobs = jobsData.jobs || [];
      let q = '', jobId = '';

      const draw = () => {
        const list = all.filter(r => {
          if (jobId && r.job_id !== jobId) return false;
          if (q && ![r.details?.note, r.job_title, r.application_label, r.author_email].some(v => String(v || '').toLowerCase().includes(q.toLowerCase()))) return false;
          return true;
        });

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Notes & knowledge', `${all.length} private recruiting notes`,
            `<button type="button" class="vd-btn vd-btn-primary" id="vd-new-note">${ic(ctx, 'Plus', 14)}New note</button>`)}
          <div class="vd-toolbar">
            <input type="search" class="vd-input vd-search" id="vd-note-q" placeholder="Filter notes…" value="${esc(ctx, q)}">
            <select class="vd-select" id="vd-note-job"><option value="">All jobs</option>${jobs.map(j => `<option value="${esc(ctx, j.job_id)}" ${j.job_id === jobId ? 'selected' : ''}>${esc(ctx, j.title)}</option>`).join('')}</select>
            <span class="vd-meta-count">${list.length} notes</span>
          </div>
          ${list.length ? `<div class="vd-grid-equal">${list.map(r => `
            <section class="vd-panel" style="margin-bottom:0">
              <div class="vd-panel-head">
                <div><strong style="font-size:14px">${esc(ctx, r.application_label || 'General')}</strong><small>${esc(ctx, r.job_title || '')}</small></div>
                <button type="button" class="vd-btn vd-btn-sm vd-btn-ghost" data-copy-note="${esc(ctx, r.record_id)}" title="Copy note">${ic(ctx, 'Copy', 14)}</button>
              </div>
              <div class="vd-panel-body" style="white-space:pre-wrap;font-size:13.5px">${esc(ctx, r.details?.note || '')}
                <div style="margin-top:12px;font-size:11.5px;color:var(--vd-sub)">${esc(ctx, r.author_email || 'Team')} · ${esc(ctx, fmtDateTime(ctx, r.created_at))}</div>
              </div>
            </section>`).join('')}</div>`
            : `<section class="vd-panel">${emptyState(ctx, 'FileText', 'No notes yet', 'Capture hiring debriefs, context, and candidate notes.')}</section>`}
        </div>`;

        el.querySelector('#vd-note-q')?.addEventListener('input', e => {
          const pos = e.target.selectionStart ?? e.target.value.length;
          q = e.target.value;
          draw();
          const inp = el.querySelector('#vd-note-q');
          if (inp) { inp.focus(); try { inp.setSelectionRange(pos, pos); } catch {} }
        });
        el.querySelector('#vd-note-job')?.addEventListener('change', e => { jobId = e.target.value; draw(); });
        el.querySelectorAll('[data-copy-note]').forEach(b => b.addEventListener('click', () => {
          const rec = all.find(x => x.record_id === b.dataset.copyNote);
          if (rec) copyText(ctx, rec.details?.note || '');
        }));
        el.querySelector('#vd-new-note')?.addEventListener('click', () => {
          if (!cands.length) { ctx.notice('No candidates available.', true); return; }
          const body = `<form id="vd-note-form">
            <label class="vd-field">Candidate<select name="app" class="vd-select" required>${cands.map(c => `<option value="${esc(ctx, c.job_id)}|${esc(ctx, c.application_id)}">${esc(ctx, c.display_label)} · ${esc(ctx, c.job_title)}</option>`).join('')}</select></label>
            <label class="vd-field">Note<textarea name="note" class="vd-textarea" rows="5" required maxlength="4000" placeholder="Add structured notes or follow-ups…"></textarea></label>
          </form>`;
          ctx.openModal(modalShell(ctx, 'New recruiting note', body, `<button type="button" class="vd-btn" data-vd-close>Cancel</button><button type="submit" form="vd-note-form" class="vd-btn vd-btn-primary">Save note</button>`), () => {
            bindClose(ctx);
            document.getElementById('vd-note-form')?.addEventListener('submit', async e => {
              e.preventDefault();
              const fd = new FormData(e.target);
              const [jId, aId] = String(fd.get('app')).split('|');
              try {
                await api(ctx, `/api/v1/jobs/${encodeURIComponent(jId)}/operations`, {
                  method: 'POST',
                  body: { kind: 'note', application_id: aId, details: { note: String(fd.get('note')).trim() } }
                });
                ctx.closeModal();
                ctx.notice('Note saved.');
                await renderNotes(el, ctx);
              } catch (err) {
                ctx.notice(err?.message || 'Failed to save note.', true);
              }
            });
          });
        });
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 15. TASKS & ACTIVITY ───────────────────────────────────────────── */
  async function renderTasks(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading action queue…', 'table');
    try {
      const [recData, candData, sumData] = await Promise.all([
        api(ctx, '/api/v1/dashboard/records?state=draft&limit=100'),
        api(ctx, '/api/v1/dashboard/candidates?stage=submitted&limit=50'),
        api(ctx, '/api/v1/dashboard/summary?days=7')
      ]);
      if (!isCurrentRender(el, token)) return;
      const drafts = recData.records || [];
      const awaiting = candData.candidates || [];
      const feed = sumData.recent_activity || [];

      el.innerHTML = `<div class="vd-wrap">
        ${heading(ctx, 'Tasks & activity', `${drafts.length} pending approvals · ${awaiting.length} candidates awaiting review`)}
        <div class="vd-grid-2">
          <section class="vd-panel">
            <div class="vd-panel-head"><h2>Pending approvals</h2>${badge(ctx, String(drafts.length))}</div>
            ${drafts.length ? `<div class="vd-row-list">${drafts.map(r => `
              <div class="vd-row-item">
                <div class="vd-row-main">
                  <strong>${esc(ctx, KIND_LABELS[r.kind] || r.kind)} · ${esc(ctx, r.application_label || r.job_title || 'Workspace')}</strong>
                  <small>${esc(ctx, r.details?.subject || r.details?.topic || r.details?.plan || r.details?.terms || (r.kind === 'reward' && r.details?.amount ? `${r.details.currency || ''} ${r.details.amount}`.trim() : '')).slice(0, 80)}</small>
                </div>
                <div class="vd-actions">${recordActionButtons(ctx, r)}</div>
              </div>`).join('')}</div>` : emptyState(ctx, 'CircleCheck', 'No drafts awaiting approval', 'All approval queues are clear.')}
          </section>

          <section class="vd-panel">
            <div class="vd-panel-head"><h2>Awaiting review</h2><a class="vd-see" href="#review">Open inbox ${ic(ctx, 'ArrowRight', 14)}</a></div>
            ${awaiting.length ? `<div class="vd-row-list">${awaiting.slice(0, 10).map(c => `
              <div class="vd-row-item">
                ${avatar(ctx, c.display_label)}
                <div class="vd-row-main"><strong>${esc(ctx, c.display_label)}</strong><small>${esc(ctx, c.job_title)} · ${esc(ctx, relTime(ctx, c.created_at))}</small></div>
                <a class="vd-btn vd-btn-sm" href="#review">Review</a>
              </div>`).join('')}</div>` : emptyState(ctx, 'CircleCheck', 'No submitted candidates', 'Everyone in the pipeline has been reviewed.')}
          </section>
        </div>

        <section class="vd-panel">
          <div class="vd-panel-head"><h2>Recent workspace activity</h2></div>
          ${feed.length ? `<div class="vd-row-list">${feed.map(a => `
            <div class="vd-row-item">
              <span class="vd-tile vd-c${colorIdx(a.action)}" style="width:30px;height:30px">${ic(ctx, 'Activity', 14)}</span>
              <div class="vd-row-main"><strong>${esc(ctx, a.summary || a.action)}</strong><small>${esc(ctx, a.actor_email || 'System')} · ${esc(ctx, fmtDateTime(ctx, a.created_at))}</small></div>
            </div>`).join('')}</div>` : emptyState(ctx, 'Activity', 'No activity yet', 'Events appear as your team works.')}
        </section>
      </div>`;

      bindRecordActions(el, drafts, ctx, () => renderTasks(el, ctx));
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 16. SETTINGS ───────────────────────────────────────────────────── */
  async function renderSettings(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading workspace settings…', 'settings');
    try {
      const ops = await api(ctx, '/api/v1/operations');
      if (!isCurrentRender(el, token)) return;
      const records = ops.records || [];
      const pref = records.find(r => r.kind === 'preferences')?.details?.notifications || 'on';
      const ret = records.find(r => r.kind === 'retention');
      const sub = records.find(r => r.kind === 'subscription');
      const integrations = ops.integrations || [];
      let tab = 'notifications';

      const draw = () => {
        const tabs = [
          ['notifications', 'Bell', 'Notifications'],
          ['retention', 'Archive', 'Retention'],
          ['subscription', 'Star', 'Subscription'],
          ['integrations', 'Layers', 'Integrations'],
          ['workspace', 'Building2', 'Workspace']
        ];
        let bodyHtml = '';
        if (tab === 'notifications') {
          bodyHtml = `<form id="vd-pref-form">
            <label class="vd-field">Show my activity updates
              <select name="notifications" class="vd-select">
                <option value="on" ${pref === 'on' ? 'selected' : ''}>Enabled</option>
                <option value="off" ${pref === 'off' ? 'selected' : ''}>Muted</option>
              </select>
              <small>Controls workspace activity updates in your notifications popover.</small>
            </label>
            <button type="submit" class="vd-btn vd-btn-primary">Save preference</button>
          </form>`;
        } else if (tab === 'retention') {
          bodyHtml = ops.admin ? `<form id="vd-ret-form">
            <label class="vd-field">Retention period (days)
              <input name="days" type="number" min="1" max="9999" class="vd-input" required value="${esc(ctx, ret?.details?.days || '90')}">
              <small>Notes, reviews, and private searches older than this period may be purged.</small>
            </label>
            <div class="vd-actions">
              <button type="submit" class="vd-btn vd-btn-primary">Save policy</button>
              ${ret ? `<button type="button" class="vd-btn vd-btn-danger" id="vd-purge-btn">Apply purge policy</button>` : ''}
            </div>
          </form>` : `<p style="color:var(--vd-sub)">Administrator permissions are required to manage retention policies.</p>`;
        } else if (tab === 'subscription') {
          bodyHtml = ops.admin ? `
            ${sub ? `<div class="vd-detail-box" style="margin-top:0;margin-bottom:14px">Current plan record: <strong>${esc(ctx, sub.details?.plan || '—')}</strong> · ${badge(ctx, sub.delivery || sub.state)}</div>` : ''}
            <form id="vd-sub-form">
              <label class="vd-field">Provider plan code
                <input name="plan" class="vd-input" required maxlength="100" placeholder="e.g. team-monthly">
              </label>
              <button type="submit" class="vd-btn vd-btn-primary">Save subscription draft</button>
            </form>` : `<p style="color:var(--vd-sub)">Administrator permissions are required to manage workspace billing.</p>`;
        } else if (tab === 'integrations') {
          bodyHtml = integrations.length
            ? `<div class="vd-row-list">${integrations.map(k => `<div class="vd-row-item"><div class="vd-row-main"><strong>${esc(ctx, k)}</strong><small>Configured external provider channel</small></div>${badge(ctx, 'active')}</div>`).join('')}</div>`
            : emptyState(ctx, 'Layers', 'No external providers connected', 'Email, telephony, calendar, and billing connectors are not configured in this workspace.');
        } else {
          bodyHtml = `
            <div class="vd-detail-box" style="margin-top:0">
              <strong>Workspace:</strong> ${esc(ctx, ctx.workspace?.name || '—')}\n
              <strong>Slug:</strong> ${esc(ctx, ctx.workspace?.slug || '—')}\n
              <strong>Your role:</strong> ${esc(ctx, ctx.workspace?.role || '—')}\n
              <strong>Evaluation worker:</strong> ${ops.worker ? 'Active (polled recently)' : 'Idle / not polling'}
            </div>
            <div class="vd-actions" style="margin-top:14px">
              <a class="vd-btn" href="#team">Manage team</a>
              <a class="vd-btn" href="#operations">Raw operations console</a>
            </div>`;
        }

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Settings', `Workspace configuration for ${ctx.workspace?.name || 'VERA'}`)}
          <div class="vd-settings-grid">
            <nav class="vd-settings-nav" aria-label="Settings sections">
              ${tabs.map(([k, i, l]) => `<button type="button" class="${tab === k ? 'is-active' : ''}" data-set-tab="${k}">${ic(ctx, i, 15)}${l}</button>`).join('')}
            </nav>
            <section class="vd-panel">
              <div class="vd-panel-head"><h2>${esc(ctx, tabs.find(t => t[0] === tab)?.[2] || '')}</h2></div>
              <div class="vd-panel-body">${bodyHtml}</div>
            </section>
          </div>
        </div>`;

        el.querySelectorAll('[data-set-tab]').forEach(b => b.addEventListener('click', () => { tab = b.dataset.setTab; draw(); }));
        el.querySelector('#vd-pref-form')?.addEventListener('submit', async e => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api(ctx, '/api/v1/operations', { method: 'POST', body: { kind: 'preferences', details: { notifications: String(fd.get('notifications')) } } });
            ctx.notice('Notification preference saved.');
            await renderSettings(el, ctx);
          } catch (err) { ctx.notice(err?.message || 'Failed to save.', true); }
        });
        el.querySelector('#vd-ret-form')?.addEventListener('submit', async e => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api(ctx, '/api/v1/operations', { method: 'POST', body: { kind: 'retention', details: { days: String(fd.get('days')) } } });
            ctx.notice('Retention policy saved.');
            await renderSettings(el, ctx);
          } catch (err) { ctx.notice(err?.message || 'Failed to save policy.', true); }
        });
        el.querySelector('#vd-purge-btn')?.addEventListener('click', async () => {
          const ok = await ctx.confirmAction('Apply retention purge', 'Permanently delete expired notes, reviews, and private searches across accessible jobs?', 'Purge');
          if (!ok) return;
          try {
            const res = await api(ctx, '/api/v1/operations', { method: 'POST', body: { action: 'purge' } });
            ctx.notice(`${res.count ?? 0} expired records deleted.`);
            await renderSettings(el, ctx);
          } catch (err) { ctx.notice(err?.message || 'Purge failed.', true); }
        });
        el.querySelector('#vd-sub-form')?.addEventListener('submit', async e => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api(ctx, '/api/v1/operations', { method: 'POST', body: { kind: 'subscription', details: { plan: String(fd.get('plan')).trim() } } });
            ctx.notice('Subscription draft saved.');
            await renderSettings(el, ctx);
          } catch (err) { ctx.notice(err?.message || 'Failed to save subscription.', true); }
        });
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  /* ── 17. GLOBAL SEARCH & NOTIFICATIONS ──────────────────────────────── */
  function openGlobalSearch(ctx) {
    const body = `
      <input type="search" id="vd-gsearch-in" class="vd-input" style="width:100%" placeholder="Search jobs, candidates, interviews, notes…" autocomplete="off">
      <div id="vd-gsearch-out" style="margin-top:10px;min-height:90px"><p style="color:var(--vd-sub);font-size:13px">Type at least 2 characters to search across your workspace.</p></div>`;
    ctx.openModal(modalShell(ctx, 'Search workspace', body, `<button type="button" class="vd-btn" data-vd-close>Close</button>`), () => {
      bindClose(ctx);
      const input = document.getElementById('vd-gsearch-in');
      const out = document.getElementById('vd-gsearch-out');
      if (!input || !out) return;
      input.focus();
      let timer = null;
      input.addEventListener('input', () => {
        clearTimeout(timer);
        const q = input.value.trim();
        if (q.length < 2) {
          out.innerHTML = `<p style="color:var(--vd-sub);font-size:13px">Type at least 2 characters to search across your workspace.</p>`;
          return;
        }
        timer = setTimeout(async () => {
          try {
            const res = await api(ctx, `/api/v1/dashboard/search?q=${encodeURIComponent(q)}`);
            const jobs = res.jobs || [], cands = res.candidates || [], recs = res.records || [];
            if (!jobs.length && !cands.length && !recs.length) {
              out.innerHTML = `<p style="color:var(--vd-sub);font-size:13px">No results for "${esc(ctx, q)}".</p>`;
              return;
            }
            const group = (title, items) => items.length ? `<div class="vd-search-group"><h3>${title}</h3><div class="vd-row-list">${items.join('')}</div></div>` : '';
            out.innerHTML =
              group('Jobs', jobs.map(j => `<a class="vd-row-item" href="#job/${esc(ctx, j.job_id)}" data-vd-close><div class="vd-row-main"><strong>${esc(ctx, j.title)}</strong><small>${esc(ctx, j.status)} · ${esc(ctx, j.location || 'Remote')}</small></div>${ic(ctx, 'ChevronRight', 14)}</a>`)) +
              group('Candidates', cands.map(c => `<a class="vd-row-item" href="#sources/${esc(ctx, c.application_id)}" data-vd-close><div class="vd-row-main"><strong>${esc(ctx, c.display_label)}</strong><small>${esc(ctx, c.job_title)} · ${esc(ctx, stageLabel(ctx, c.stage))}</small></div>${ic(ctx, 'ChevronRight', 14)}</a>`)) +
              group('Records', recs.map(r => `<a class="vd-row-item" href="${r.kind === 'call' ? '#calls' : r.kind === 'interview' ? '#interviews' : r.kind === 'note' ? '#notes' : r.kind === 'offer' ? '#offers' : '#tasks'}" data-vd-close><div class="vd-row-main"><strong>${esc(ctx, KIND_LABELS[r.kind] || r.kind)}${r.details?.topic || r.details?.subject || r.application_label ? ' · ' + esc(ctx, r.details?.topic || r.details?.subject || r.application_label) : ''}</strong><small>${esc(ctx, r.job_title || '')}</small></div>${ic(ctx, 'ChevronRight', 14)}</a>`));
            bindClose(ctx);
          } catch (err) {
            out.innerHTML = `<p style="color:var(--vd-danger);font-size:13px">${esc(ctx, err?.message || 'Search failed.')}</p>`;
          }
        }, 180);
      });
    });
  }

  async function openNotifications(ctx) {
    const skel = `<div class="vd-skel-rows" style="padding:4px 0">${Array.from({ length: 4 }, () => `<div class="vd-skel-row"><div class="vd-skel-bar vd-skel-av"></div><div class="vd-skel-row-main"><div class="vd-skel-bar" style="width:62%;height:13px"></div><div class="vd-skel-bar" style="width:42%;height:10px;margin-top:6px"></div></div></div>`).join('')}</div>`;
    ctx.openModal(modalShell(ctx, 'Notifications', skel, `<button type="button" class="vd-btn" data-vd-close>Close</button>`), () => bindClose(ctx));
    try {
      const data = await api(ctx, '/api/v1/dashboard/notifications');
      const items = data.notifications || [];
      const body = items.length ? `<div class="vd-row-list">${items.map(n => `
        <a class="vd-row-item" href="${esc(ctx, n.href || '#tasks')}" data-vd-close>
          <span class="vd-tile vd-c${colorIdx(n.kind)}" style="width:30px;height:30px">${ic(ctx, 'Bell', 14)}</span>
          <div class="vd-row-main">
            <strong>${esc(ctx, n.title)}</strong>
            <small>${esc(ctx, n.body || '')} · ${esc(ctx, relTime(ctx, n.created_at))}</small>
          </div>
          ${n.state ? badge(ctx, n.state) : ''}
        </a>`).join('')}</div>`
        : emptyState(ctx, 'Bell', 'All caught up', 'No new activity updates in this workspace.');
      ctx.openModal(modalShell(ctx, `Notifications (${data.unread_count ?? items.length})`, body,
        `<a class="vd-btn" href="#settings" data-vd-close>Notification settings</a><button type="button" class="vd-btn" data-vd-close>Close</button>`), () => bindClose(ctx));
    } catch (err) {
      ctx.openModal(modalShell(ctx, 'Notifications', `<div class="vd-error-box">${esc(ctx, err?.message || 'Unable to load notifications.')}</div>`,
        `<button type="button" class="vd-btn" data-vd-close>Close</button>`), () => bindClose(ctx));
    }
  }

  /* ── 18. EVALUATE & RANK ────────────────────────────────────────────── */
  let evalRankJobFilter = 'all';
  let evalSelectedJobId = '';
  async function renderEvaluate(el, ctx) {
    const token = nextRenderToken(el);
    el.innerHTML = loadingState(ctx, 'Loading evaluation workspace…', 'reports');
    try {
      const [candData, jobsData, sumData, policy, health] = await Promise.all([
        api(ctx, '/api/v1/dashboard/candidates?limit=200'),
        api(ctx, '/api/v1/jobs'),
        api(ctx, '/api/v1/dashboard/summary?days=14'),
        api(ctx, '/api/config').catch(() => null),
        api(ctx, '/api/v1/operations').catch(() => null)
      ]);
      if (!isCurrentRender(el, token)) return;

      const allCands = candData.candidates || [];
      const jobs = jobsData.jobs || [];
      const kpis = sumData.kpis || {};
      if (!jobs.some(j => j.job_id === evalSelectedJobId)) {
        evalSelectedJobId = jobs.find(j => j.status === 'open')?.job_id || jobs[0]?.job_id || '';
      }
      if (evalRankJobFilter !== 'all' && !jobs.some(j => j.job_id === evalRankJobFilter)) {
        evalRankJobFilter = 'all';
      }

      const paidAllowed = ctx.workspace?.paid_access !== false;
      const aiConfigured = Boolean(policy?.configured);
      const workerActive = Boolean(health?.worker);
      const canRun = paidAllowed && aiConfigured && workerActive && jobs.length > 0;
      const prereqReason = !paidAllowed
        ? 'Paid AI evaluation requires approval from your VERA operator.'
        : !policy
          ? 'AI service status is currently unavailable. Reload to retry.'
          : !aiConfigured
            ? (policy.reason || 'AI provider is not configured on this server.')
            : !workerActive
              ? 'Evaluation worker is idle (no recent worker poll). Start the workspace evaluation worker and reload.'
              : !jobs.length
                ? 'Create an approved job first before running an evaluation.'
                : '';

      const draw = () => {
        const selectedJob = jobs.find(j => j.job_id === evalSelectedJobId) || null;
        const filteredCands = allCands.filter(c => evalRankJobFilter === 'all' || c.job_id === evalRankJobFilter);
        const scored = filteredCands
          .filter(c => c.latest_score !== null && c.latest_score !== undefined && !Number.isNaN(Number(c.latest_score)))
          .sort((a, b) => {
            const diff = Number(b.latest_score) - Number(a.latest_score);
            if (diff !== 0) return diff;
            const ra = a.latest_rank ?? 999999;
            const rb = b.latest_rank ?? 999999;
            if (ra !== rb) return ra - rb;
            return String(a.display_label || '').localeCompare(String(b.display_label || ''));
          });
        const unscored = filteredCands
          .filter(c => c.latest_score === null || c.latest_score === undefined || Number.isNaN(Number(c.latest_score)))
          .sort((a, b) => String(a.display_label || '').localeCompare(String(b.display_label || '')));
        const rankedRows = [...scored.map((c, idx) => ({ c, rank: idx + 1 })), ...unscored.map(c => ({ c, rank: null }))];

        const leaderboardHtml = rankedRows.length
          ? `<div class="vd-scroll"><table class="vd-table">
              <thead><tr><th>Rank</th><th>Candidate</th><th>Job</th><th>Stage</th><th>Score</th><th>Verdict</th><th>Sources</th><th>Actions</th></tr></thead>
              <tbody>${rankedRows.map(({ c, rank }) => `
                <tr>
                  <td>${rank !== null ? `<span class="vd-rank-badge${rank <= 3 ? ' is-top' : ''}">#${rank}</span>` : `<span class="vd-rank-badge is-unscored">—</span>`}</td>
                  <td><div class="vd-cell-flex">${avatar(ctx, c.display_label)}<div><strong>${esc(ctx, c.display_label)}</strong><small>${esc(ctx, formatMatchSummary(c.match_summary))}</small></div></div></td>
                  <td><a class="vd-see" href="#job/${esc(ctx, c.job_id)}">${esc(ctx, c.job_title)}</a></td>
                  <td>${badge(ctx, stageLabel(ctx, c.stage))}</td>
                  <td>${scoreChip(ctx, c.latest_score)}</td>
                  <td>${c.verdict ? badge(ctx, c.verdict) : '<small style="color:var(--vd-sub)">Unscored</small>'}</td>
                  <td>${esc(ctx, c.source_count ?? 0)}</td>
                  <td><div class="vd-actions">
                    <a class="vd-btn vd-btn-sm" href="#sources/${esc(ctx, c.application_id)}">Sources</a>
                    ${c.latest_run_id ? `<a class="vd-btn vd-btn-sm vd-btn-ghost" href="#run/${esc(ctx, c.latest_run_id)}">Run</a>` : ''}
                    <a class="vd-btn vd-btn-sm vd-btn-ghost" href="#job/${esc(ctx, c.job_id)}">Open job</a>
                  </div></td>
                </tr>`).join('')}</tbody>
            </table></div>`
          : emptyState(ctx, 'Sparkles', 'No candidates in this view', 'Upload résumés above or add candidates to evaluate and rank them.');

        el.innerHTML = `<div class="vd-wrap">
          ${heading(ctx, 'Evaluate & Rank', 'Run paid AI résumé evaluations against approved job requirements and inspect live candidate rankings',
            `<a class="vd-btn" href="#new">${ic(ctx, 'Plus', 14)}Create job</a>
             ${selectedJob ? `<a class="vd-btn" href="#job/${esc(ctx, selectedJob.job_id)}">${ic(ctx, 'BriefcaseBusiness', 14)}Open job</a>` : ''}`)}

          <div class="vd-metrics">
            <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'Users', 15)}<span>Candidates</span></div><strong class="vd-metric-val">${esc(ctx, kpis.total_candidates ?? allCands.length)}</strong></div>
            <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'Sparkles', 15)}<span>Evaluated</span></div><strong class="vd-metric-val">${esc(ctx, kpis.evaluated ?? allCands.filter(c => c.latest_score !== null && c.latest_score !== undefined).length)}</strong></div>
            <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'CircleCheck', 15)}<span>Strong matches</span></div><strong class="vd-metric-val">${esc(ctx, kpis.strong_matches ?? allCands.filter(c => c.verdict === 'Strong Match').length)}</strong></div>
            <div class="vd-metric"><div class="vd-metric-top">${ic(ctx, 'TrendingUp', 15)}<span>Avg score</span></div><strong class="vd-metric-val">${esc(ctx, kpis.avg_score ?? '—')}</strong></div>
          </div>

          <section class="vd-panel">
            <div class="vd-panel-head">
              <div><h2>Job Req + Candidate CV Evaluator</h2><small>Uploads run through the authenticated evaluation worker — no simulated scores</small></div>
              <div class="vd-eval-status">
                <span class="vd-status-pill ${aiConfigured ? 'is-ok' : 'is-warn'}">${aiConfigured ? `AI: ${esc(ctx, policy.provider)} · ${esc(ctx, policy.model)}` : 'AI: not configured'}</span>
                <span class="vd-status-pill ${workerActive ? 'is-ok' : 'is-warn'}">${workerActive ? 'Worker active' : 'Worker idle'}</span>
                <span class="vd-status-pill ${paidAllowed ? 'is-ok' : 'is-warn'}">${paidAllowed ? 'Paid access enabled' : 'Paid access restricted'}</span>
              </div>
            </div>
            <div class="vd-panel-body">
              ${prereqReason ? `<div class="vd-callout" style="margin-top:0;margin-bottom:16px">${ic(ctx, 'CircleHelp', 16)}<div><strong>Evaluation prerequisites:</strong> ${esc(ctx, prereqReason)}</div></div>` : ''}
              <form id="vd-eval-form">
                <div id="vd-eval-err" class="vd-form-err" hidden></div>
                <div class="vd-eval-form-grid">
                  <label class="vd-field">Job requirement
                    <select name="job_id" class="vd-select" id="vd-eval-job" ${!jobs.length ? 'disabled' : ''} required>
                      ${jobs.length ? jobs.map(j => `<option value="${esc(ctx, j.job_id)}"${j.job_id === evalSelectedJobId ? ' selected' : ''}>${esc(ctx, j.title)} · ${esc(ctx, j.status)} · v${esc(ctx, j.current_version || 1)}</option>`).join('') : '<option value="">No jobs available</option>'}
                    </select>
                    <small>${selectedJob ? `Selected: ${esc(ctx, selectedJob.title)} (${esc(ctx, selectedJob.status)}, v${esc(ctx, selectedJob.current_version || 1)}). Must be approved before running.` : 'Create a job first to run evaluations.'}</small>
                  </label>
                  <label class="vd-field">Shortlist size (top N)
                    <input name="top_n" type="number" min="3" max="50" value="10" class="vd-input" required ${!canRun ? 'disabled' : ''}>
                    <small>3 to 50 ranked candidates per run.</small>
                  </label>
                </div>
                <label class="vd-field">Candidate résumés (PDF or DOCX, 50 MB total)
                  <input name="resumes" type="file" accept=".pdf,.docx" multiple class="vd-input" required ${!canRun ? 'disabled' : ''}>
                </label>
                <label class="vd-check">
                  <input type="checkbox" name="enrich" value="true" ${!canRun ? 'disabled' : ''}>
                  Check external GitHub &amp; portfolio links
                </label>
                ${canRun ? `<label class="vd-check">
                  <input type="checkbox" name="confirm_paid" value="true" required>
                  Send the approved job and résumés to <strong>${esc(ctx, policy.provider)} (${esc(ctx, policy.model)})</strong> for a paid evaluation
                </label>` : ''}
                <div class="vd-actions" style="margin-top:8px">
                  <button type="submit" class="vd-btn vd-btn-primary" id="vd-eval-submit" ${!canRun ? 'disabled' : ''}>${ic(ctx, 'Sparkles', 15)}Start evaluation</button>
                  <a class="vd-btn" href="evaluate.html">Upload job description &amp; CVs</a>
                  ${selectedJob ? `<a class="vd-btn vd-btn-ghost" href="#job/${esc(ctx, selectedJob.job_id)}">Open selected job</a>` : ''}
                </div>
              </form>
            </div>
          </section>

          <section class="vd-panel">
            <div class="vd-panel-head">
              <div><h2>Candidate ranking leaderboard</h2><small>${scored.length} scored · ${unscored.length} unscored</small></div>
              <div class="vd-actions">
                <select id="vd-rank-job" class="vd-select vd-select-sm" aria-label="Filter rankings by job">
                  <option value="all"${evalRankJobFilter === 'all' ? ' selected' : ''}>All jobs</option>
                  ${jobs.map(j => `<option value="${esc(ctx, j.job_id)}"${j.job_id === evalRankJobFilter ? ' selected' : ''}>${esc(ctx, j.title)}</option>`).join('')}
                </select>
              </div>
            </div>
            ${leaderboardHtml}
          </section>
        </div>`;

        el.querySelector('#vd-eval-job')?.addEventListener('change', e => {
          evalSelectedJobId = e.target.value;
          draw();
        });
        el.querySelector('#vd-rank-job')?.addEventListener('change', e => {
          evalRankJobFilter = e.target.value;
          draw();
        });
        el.querySelector('#vd-eval-form')?.addEventListener('submit', async e => {
          e.preventDefault();
          if (!canRun) return;
          const form = e.target;
          const errEl = form.querySelector('#vd-eval-err');
          const btn = form.querySelector('#vd-eval-submit');
          if (errEl) errEl.hidden = true;
          const jobId = String(form.elements.job_id?.value || '');
          if (!jobId) return;
          try {
            if (btn) btn.disabled = true;
            const jobDetail = await api(ctx, `/api/v1/jobs/${encodeURIComponent(jobId)}`);
            const version = (jobDetail.versions || []).find(v => v.version === jobDetail.current_version);
            if (!version || version.status !== 'approved') {
              throw new Error(`Current version of "${jobDetail.title}" is not approved yet. Open the job to approve it before running an evaluation.`);
            }
            const fd = new FormData(form);
            fd.delete('job_id');
            fd.set('job_version_id', version.job_version_id);
            fd.set('expected_version', String(version.version));
            fd.set('provider', policy.provider);
            fd.set('model', policy.model);
            fd.set('enrich', form.elements.enrich?.checked ? 'true' : 'false');
            form.dataset.key ||= (typeof crypto !== 'undefined' && crypto.randomUUID)
              ? crypto.randomUUID()
              : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
            fd.set('idempotency_key', form.dataset.key);
            const run = await ctx.api(`/api/v1/jobs/${encodeURIComponent(jobId)}/runs`, {
              method: 'POST',
              body: fd
            });
            ctx.notice('Evaluation queued.');
            if (typeof ctx.refreshCounts === 'function') ctx.refreshCounts();
            if (typeof ctx.go === 'function') ctx.go('#run/' + run.run_id);
            else location.hash = 'run/' + run.run_id;
          } catch (err) {
            if (btn) btn.disabled = false;
            if (errEl) {
              errEl.textContent = err?.message || 'Could not start evaluation.';
              errEl.hidden = false;
            } else {
              ctx.notice(err?.message || 'Could not start evaluation.', true);
            }
          }
        });
      };
      draw();
    } catch (err) {
      if (!isCurrentRender(el, token)) return;
      el.innerHTML = errorBox(ctx, err);
    }
  }

  window.VERADashboard = {
    renderHome,
    renderJobs,
    buildPipelineBoardHTML,
    bindPipelineBoard,
    buildJobAnalyticsHTML,
    renderCandidates,
    renderReports,
    renderCalls,
    renderInterviews,
    renderScreening,
    renderCalendar,
    renderSourcing,
    renderReview,
    renderEvaluate,
    renderOutreach,
    renderOffers,
    renderReferrals,
    renderNotes,
    renderTasks,
    renderSettings,
    openGlobalSearch,
    openNotifications,
    openAddCandidateModal,
    openScheduleModal
  };
})();

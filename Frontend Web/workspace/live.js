(() => {
  'use strict';
  if (new URLSearchParams(location.search).get('demo') === '1') return;

  const shell = document.querySelector('#shell');
  shell.classList.add('live');
  const esc = value => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
  const panel = (title, body) => `<section class="panel"><div class="panelhead"><h2>${esc(title)}</h2></div>${body}</section>`;
  const heading = (title, note, action = '') => `<div class="heading"><div><h1>${esc(title)}</h1><p>${esc(note)}</p></div>${action}</div>`;
  const link = (url, text) => `<a class="btn" href="${esc(url)}">${esc(text)}</a>`;
  const submit = text => `<div class="actions"><button class="btn primary">${text}</button></div>`;
  const lines = text => text.split('\n').map(s => s.trim()).filter(Boolean);
  const base = '/api/v1';
  let session, workspace, generation = 0, timer, keepGrantsOpen = false, pendingNotice = '', noticeTimer;
  const purgeTasksByApp = new Map();
  let purgePollTimer = null, purgePollInFlight = false, activeSourcesAppId = null;
  const PURGE_TERMINAL_STATES = new Set(['completed', 'failed']);
  const PURGE_POLL_INTERVAL_MS = 3000;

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
    if (!sourceList.length) return '<article>No sources registered.</article>';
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
    const {workspaces} = await request(base + '/workspaces');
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
    if (activeSourcesAppId !== appId || location.hash !== `#sources/${appId}`) return;
    const map = purgeTasksByApp.get(appId);
    if (!map || ![...map.values()].some(t => !PURGE_TERMINAL_STATES.has(t.state))) return;
    purgePollTimer = setTimeout(() => {
      purgePollTimer = null;
      pollPurgeTasks(appId);
    }, PURGE_POLL_INTERVAL_MS);
  }

  async function pollPurgeTasks(appId) {
    if (purgePollInFlight) return;
    if (activeSourcesAppId !== appId || location.hash !== `#sources/${appId}`) return;
    const map = purgeTasksByApp.get(appId);
    if (!map) return;
    const pending = [...map.values()].filter(t => !PURGE_TERMINAL_STATES.has(t.state));
    if (!pending.length) return;
    purgePollInFlight = true;
    let completedAny = false;
    try {
      for (const task of pending) {
        if (activeSourcesAppId !== appId || location.hash !== `#sources/${appId}`) return;
        try {
          const latest = await request(base + '/source-purge-tasks/' + encodeURIComponent(task.purge_task_id));
          Object.assign(task, latest, {warning: ''});
          if (task.state === 'completed') completedAny = true;
        } catch (err) {
          task.warning = err.message || 'Temporary polling error.';
        }
      }
      if (activeSourcesAppId === appId && location.hash === `#sources/${appId}`) {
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

  async function request(path, body, method = body ? 'POST' : 'GET') {
    const headers = {};
    if (path.startsWith(base + '/')) {
      if (body || method !== 'GET') headers['X-CSRF-Token'] = session.csrf_token;
      if (workspace && !path.startsWith(base + '/auth/')) {
        headers['X-Workspace-Id'] = workspace.workspace_id;
        headers['X-Expected-Permission-Revision'] = String(workspace.permission_revision);
      }
    }
    if (body && !(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
    const response = await fetch(path, {method, headers, body, cache:'no-store'});
    if (response.status === 401 && path.startsWith(base + '/')) {
      location.replace('sign-in.html');
      throw new Error('Please sign in again.');
    }
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      throw new Error(data?.error?.message || data?.error || 'VERA could not process the request.');
    }
    return data;
  }

  function frame(workspaces = []) {
    const choices = workspaces.map(w => `<option value="${esc(w.workspace_id)}" ${w === workspace ? 'selected' : ''}>${esc(w.name)} · ${esc(w.role)}</option>`).join('');
    const menu = [['analyze','Mail','Quick review'], ['jobs','BriefcaseBusiness','Jobs'], ['team','Users','Team']];
    const section = ['#team','#analyze'].includes(location.hash) ? location.hash.slice(1) : 'jobs';
    const nav = menu.map(([key, icon, name]) =>
      `<a href="#${key}" class="${key === section ? 'current' : ''}"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true">${veraIcons[icon]}</svg>${name}</a>`
    ).join('');
    shell.innerHTML = `<aside class="rail"><div class="brand"><a href="index.html"><img src="media/vera-logo.svg" alt="VERA"></a></div>
      <nav>${nav}</nav><div class="bottom">${esc(session?.user.email || 'Guest review')}</div></aside>
      <div class="work"><header><div class="actions compact"><a href="index.html"><img src="media/vera-logo.svg" alt="VERA"></a>
      ${link('#analyze','Quick review')}${link('#jobs','Jobs')}${link('#team','Team')}</div><strong>${esc(workspace?.name || 'VERA')}</strong><div class="spacer"></div>
      ${choices ? `<select aria-label="Workspace" id="workspace"><option disabled ${workspace ? '' : 'selected'}>Select workspace</option>${choices}</select>` : ''}
      ${session ? '<button class="btn" id="logout">Sign out</button>' : link('sign-in.html','Sign in')}</header>
      <main><div id="notice" role="status" aria-live="polite"${pendingNotice ? '' : ' hidden'}>${esc(pendingNotice)}</div><div role="alert"></div><div id="view" aria-live="polite">Loading…</div></main></div>`;
    return shell.querySelector('#view');
  }

  function uploadFields(quick) {
    return `<label>Résumés · PDF or DOCX, 50 MB total
      <input type="file" multiple accept=".pdf,.docx" name="resumes" ${quick ? '' : 'required'}></label>
      ${quick ? '<label class="choice"><input type="checkbox" name="use_sample_resumes" value="true">Use sample résumés if no files are selected</label>' : ''}
      <label>Evaluation provider<select name="provider"><option value="mock">Offline · mock</option>
      <option value="openai">OpenAI</option><option value="anthropic">Anthropic</option></select><small>Cloud providers receive résumé and job content. Offline mode uses local rules.</small></label>
      <label>Shortlist size<input type="number" min="3" max="50" name="top_n" value="10" required></label>
      <label class="choice"><input type="checkbox" name="enrich" value="true">Check external portfolio and GitHub links</label>`;
  }

  function quickReview() {
    return heading('Quick review','Outside workspace access controls. Use sample files for testing. Results are cached on this server.') +
      panel('Job description', `<form id="quick">
        <label>Paste the role and requirements<textarea name="jd_text" minlength="40" placeholder="Enter at least 40 characters or upload a job description"></textarea></label>
        <div class="actions"><button type="button" class="btn" id="sample">Load sample job</button></div>
        <label>Or upload a job description<input type="file" name="jd_file" accept=".pdf,.docx,.txt,.md"></label>
        ${uploadFields(true)}${submit('Review résumés')}</form>`) + '<div id="results"></div>';
  }

  function results(data, quick) {
    const candidates = data.candidates.map(c => {
      const verdict = quick ? c.verdict?.headline : c.verdict;
      const evidence = Object.values(c.matches || {}).map(m =>
        `<p><strong>${esc(m.skill)}</strong> · ${esc(m.meta?.label || m.strength)} ${esc(m.source)}</p>
         ${(m.evidence || []).map(e => `<blockquote>${esc(e.quote)} · ${esc(e.source)}</blockquote>`).join('')}`
      ).join('');
      const notes = quick ? ['strengths','gaps','questions'].map(k => c.verdict?.[k]?.length ?
        `<h3>${esc(k)}</h3><ul>${c.verdict[k].map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : '').join('') : '';
      return `<details><summary>${esc(c.rank ?? '—')} · ${esc(c.display_name ?? c.candidate_label)} · ${esc(c.score ?? c.status)}</summary>
        <p>${esc(verdict || c.error_code)}</p>${notes}${evidence}</details>`;
    }).join('');
    const downloads = quick ? [['ranking_csv','Rankings CSV'],['requirements_csv','Requirements CSV'],['json','JSON'], ...(data.has_excel ? [['xlsx','Excel']] : [])]
      .map(([fmt,label]) => link('/api/export/' + encodeURIComponent(data.run_id) + '/' + fmt, label)).join('')
      : '<button class="btn" id="export">Export JSON</button><button class="btn" id="export-csv" data-export-format="csv">Export CSV</button><button class="btn" id="export-xlsx" data-export-format="xlsx">Export Excel</button>';
    const errors = (data.failed || []).map(f => `<article>${esc(f.name)} · ${esc(f.error)}</article>`).join('');
    return panel(`${data.total_reviewed} reviewed`, `<div class="actions">${downloads}</div>${candidates}${errors}`);
  }

  async function jobs() {
    const data = await request(base + '/jobs');
    const rows = data.jobs.map(j => `<a class="row" href="#job/${esc(j.job_id)}"><strong>${esc(j.title)}</strong>
      <span>${esc(j.status)} · v${esc(j.current_version)}</span></a>`).join('');
    const canCreate = ['owner','admin','hiring_manager','recruiter'].includes(workspace.role);
    return heading('Jobs', workspace.name, canCreate ? link('#new','Create job') : '') +
      panel('Your jobs', rows || '<article>No jobs available in this workspace.</article>');
  }

  function newJob(job) {
    const title = job ? 'New version' : 'Create job';
    const note = job ? 'Enter the full role and requirements for this draft.' : 'A new job starts as a restricted draft.';
    const allowSelfExport = !job && ['owner','admin','hiring_manager'].includes(workspace?.role);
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
    const roleOptions = ['hiring_manager','job_recruiter','interviewer','job_viewer']
      .map(role => `<option value="${role}">${role}</option>`).join('');
    const grantForm = activeMembers.length
      ? `<form id="grant">
          <label>Workspace member<select name="user_id" required>${memberOptions}</select></label>
          <label>Job role<select name="job_role" required>${roleOptions}</select></label>
          <label class="choice"><input type="checkbox" name="can_export" value="true">Allow JSON export</label>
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

  async function jobDetail(id, cursor) {
    const path = base + '/jobs/' + id;
    const [job, page] = await Promise.all([request(path), request(path + '/applications' +
      (cursor ? '?cursor=' + encodeURIComponent(cursor) : ''))]);
    let runsPanel;
    try {
      const runData = await request(path + '/runs');
      runsPanel = renderRunsPanel(id, runData);
    } catch (err) {
      runsPanel = panel('Evaluation runs', `<article>${esc(err.message)}</article>`);
    }
    const version = job.versions.find(v => v.version === job.current_version);
    const writer = job.grant ? ['hiring_manager','job_recruiter'].includes(job.grant.job_role) :
      !job.is_restricted && ['owner','admin','hiring_manager','recruiter'].includes(workspace.role);
    const canManageGrants = job.grant?.job_role === 'hiring_manager' ||
      ((Boolean(job.grant) || !job.is_restricted) && ['owner','admin'].includes(workspace.role));
    let grantsPanel = '';
    if (canManageGrants) {
      try {
        const [grantData, memberData] = await Promise.all([
          request(path + '/grants'),
          request(base + '/workspaces/' + workspace.workspace_id + '/memberships'),
        ]);
        grantsPanel = renderGrantsPanel(grantData.grants || [], memberData.memberships || [], keepGrantsOpen);
        keepGrantsOpen = false;
      } catch (err) {
        grantsPanel = panel('Access & export grants', `<article>${esc(err.message)}</article>`);
      }
    }
    const settings = writer ? `<details class="panel"><summary>Manage job</summary>
      <form id="metadata"><label>Job title<input name="title" maxlength="255" value="${esc(job.title)}" required></label>
      <label>Status<select name="status">${['open','paused','closed','archived'].map(status =>
        `<option ${job.status === status ? 'selected' : ''}>${status}</option>`).join('')}</select></label>
      ${submit('Update job')}</form>${link('#version/' + id,'Create new version')}</details>` : '';
    const form = version ? `<form id="${version.status === 'approved' ? 'run' : 'approve'}">
      <input type="hidden" name="job_version_id" value="${esc(version.job_version_id)}">
      <input type="hidden" name="expected_version" value="${esc(version.version)}">
      ${version.status === 'approved' ? uploadFields(false) + submit('Start evaluation') :
        `<p>${esc(version.role_title)} · ${esc(version.location)}</p>${job.grant?.job_role === 'hiring_manager' ? submit('Approve version ' + version.version) : 'A hiring manager must approve this draft.'}`}</form>` : '';
    const rows = page.applications.map(a => `<a class="row" href="#sources/${esc(a.application_id)}"><strong>${esc(a.display_label)}</strong>
      <span>${esc(a.stage)} · ${esc(a.latest_status || 'Pending')} · Score ${esc(a.latest_score ?? '—')} · Sources →</span></a>`).join('');
    const next = page.next_cursor ? link('#job/' + id + '/' + encodeURIComponent(page.next_cursor), 'Next page') : '';
    const accessSummary = `<p id="job-access-summary">${esc(describeJobAccess(job, workspace))}</p>`;
    return heading(job.title, version ? `Version ${version.version} · ${version.status}` : job.status, link('#jobs','All jobs')) +
      accessSummary + settings + grantsPanel + (writer ? panel('Evaluation', form) : '') + runsPanel + panel('Applications', (rows || '<article>No applications yet.</article>') + next);
  }

  const WORKSPACE_ROLE_RANKS = {owner:4, admin:3, recruiter:2, hiring_manager:2, interviewer:1, viewer:1};

  async function team() {
    const {memberships} = await request(base + '/workspaces/' + workspace.workspace_id + '/memberships');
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
    const addForm = assignableRoles.length
      ? panel('Add workspace member', `<form id="member-add">
          <label>Existing user UUID<input name="user_id" required pattern="[a-fA-F0-9-]{36}" placeholder="00000000-0000-0000-0000-000000000000"></label>
          <label>Workspace role<select name="role" required>${assignableRoles.map(role => `<option value="${role}">${role}</option>`).join('')}</select></label>
          ${submit('Add member')}</form>`)
      : '';
    return heading('Team', workspace.name) +
      panel('Workspace members', `<p id="team-status" aria-live="polite"></p>${rows || '<article>No members to display.</article>'}`) +
      addForm;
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
    const html = heading('Application sources', 'Select a source to review its redacted passages.', backAction) +
      panel('Evidence', `<p id="sources-status" aria-live="polite"></p><div id="sources-list">${renderSourcesListMarkup(data.sources || [], canWrite)}</div>`) +
      `<div id="purge-tasks-container">${renderPurgeTasksMarkup(id)}</div>` +
      uploadPanel;
    queueMicrotask(() => schedulePurgePoll(id));
    return html;
  }

  async function passages(id, version) {
    const data = await request(base + '/sources/' + id + '/versions/' + version + '/passages');
    return heading('Evidence passages', 'Source version ' + version) +
      data.passages.map(p => panel(p.section_title || p.section_kind, `<article>${esc(p.redacted_text)}</article>`)).join('');
  }

  async function render() {
    clearTimeout(timer);
    stopPurgePolling();
    activeSourcesAppId = null;
    const current = ++generation;
    const [route, id, cursor] = location.hash.slice(1).split('/');
    workspace = null;
    let view = frame();
    try {
      if (location.protocol === 'file:') {
        view.textContent = 'Start the VERA server and open /web/ to connect to the backend.';
        return;
      }
      if (route === 'analyze') {
        view.innerHTML = quickReview();
        return;
      }
      const me = await request(base + '/auth/me');
      const {workspaces} = await request(base + '/workspaces');
      if (current !== generation) return;
      session = me;
      workspace = workspaces.find(w => w.workspace_id === me.active_workspace_id);
      view = frame(workspaces);
      if (!workspace) {
        view.textContent = workspaces.length ? 'Select a workspace above.' : 'Your account has no workspace memberships.';
        return;
      }
      let html;
      const validId = /^[a-f0-9-]+$/i.test(id);
      if (route === 'team') html = await team();
      else if (route === 'sources' && validId) html = await sources(id);
      else if (route === 'passages' && validId && /^[0-9]+$/.test(cursor)) html = await passages(id, cursor);
      else if (route === 'new') html = newJob();
      else if (route === 'version' && validId) html = newJob(await request(base + '/jobs/' + id));
      else if (route === 'job' && validId) html = await jobDetail(id, cursor && decodeURIComponent(cursor));
      else if (route === 'run' && validId) {
        const run = await request(base + '/runs/' + id);
        if (current !== generation) return;
        html = heading('Evaluation', run.status, link('#jobs','All jobs'));
        if (['completed','partial'].includes(run.status)) html += results(run, false);
        else if (['queued','running','processing','pending'].includes(run.status)) {
          html += '<p>Waiting for the evaluation worker. This page refreshes automatically.</p>';
          timer = setTimeout(render, 4000);
        } else html += esc(run.task?.last_error_code || 'Check the evaluation worker.');
      } else html = await jobs();
      if (current === generation) view.innerHTML = html;
    } catch (error) {
      if (current !== generation) return;
      view.innerHTML = link('#analyze','Open quick review');
      showError(error);
    }
  }

  function notify(message) {
    pendingNotice = message;
    const notice = shell.querySelector('#notice');
    if (notice) {
      notice.textContent = message;
      notice.hidden = false;
    }
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => {
      pendingNotice = '';
      const current = shell.querySelector('#notice');
      if (current) {
        current.textContent = '';
        current.hidden = true;
      }
    }, 3000);
  }

  function showError(error) {
    const alert = shell.querySelector('[role=alert]');
    alert.textContent = error.message;
    alert.scrollIntoView({block:'center'});
  }

  async function action(control, task) {
    const current = generation;
    if (!control || control.disabled) return;
    control.disabled = true;
    shell.querySelector('[role=alert]').textContent = '';
    try { await task(); }
    catch (error) { if (current === generation) showError(error); }
    finally { control.disabled = false; }
  }

  shell.addEventListener('submit', event => {
    event.preventDefault();
    const form = event.target;
    const data = new FormData(form);
    const values = Object.fromEntries(data);
    const id = location.hash.split('/')[1];
    action(form.querySelector('button:not([type=button])'), async () => {
      if (form.id === 'metadata') {
        await request(base + '/jobs/' + id, values, 'PATCH');
        render();
      } else if (form.id === 'member-add') {
        const statusEl = shell.querySelector('#team-status');
        if (statusEl) statusEl.textContent = 'Adding member…';
        try {
          await request(base + '/workspaces/' + workspace.workspace_id + '/memberships', {
            user_id: values.user_id.trim(),
            role: values.role,
          });
          notify('Workspace member added.');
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
            ? {role_title:values.title, expected_version:Number(version)}
            : {title:values.title, creator_can_export:Boolean(values.creator_can_export)}),
          location: values.location.trim() || null,
          responsibilities: lines(values.responsibilities),
          requirements: lines(values.skills).map((skill,i) => ({id:'req_' + (i+1), skill, kind:'must_have', weight:10, aliases:[]}))
        });
        location.hash = 'job/' + created.job_id;
      } else if (form.id === 'approve') {
        await request(base + '/jobs/' + id + '/approve', {...values, expected_version:Number(values.expected_version)});
        render();
      } else {
        data.set('enrich', values.enrich || 'false');
        if (form.id === 'quick') {
          if (values.jd_text.trim() && values.jd_file.size) {
            throw new Error('Choose either the pasted job description or a file.');
          }
          const output = shell.querySelector('#results');
          output.textContent = 'Reviewing résumés…';
          try { output.innerHTML = results(await request('/api/evaluate', data), true); }
          catch (error) { output.replaceChildren(); throw error; }
          output.scrollIntoView();
        } else if (form.id === 'run') {
          form.dataset.key ||= crypto.randomUUID();
          data.set('idempotency_key', form.dataset.key);
          const run = await request(base + '/jobs/' + id + '/runs', data);
          location.hash = 'run/' + run.run_id;
        }
      }
    });
  });

  shell.addEventListener('change', event => {
    if (event.target.form) delete event.target.form.dataset.key;
    if (event.target.form?.id === 'grant' && event.target.name === 'job_role') {
      const exportBox = event.target.form.elements.can_export;
      if (exportBox) {
        const isInterviewer = event.target.value === 'interviewer';
        exportBox.disabled = isInterviewer;
        if (isInterviewer) exportBox.checked = false;
      }
    }
    if (event.target.id === 'workspace') action(event.target, async () => {
      await request(base + '/auth/workspace', {workspace_id:event.target.value});
      if (location.hash === '#jobs') render();
      else location.hash = 'jobs';
    });
  });

  shell.addEventListener('click', event => {
    const button = event.target;
    if (button.id === 'sample') action(button, async () => {
      const form = button.form;
      const sample = await request('/api/sample-jd');
      form.elements.jd_file.value = '';
      form.elements.jd_text.value = sample.text;
    });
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
      if (!window.confirm(`Remove ${email} from this workspace?`)) return;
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
      const jobId = location.hash.split('/')[1];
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
      const appId = location.hash.split('/')[1];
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
      const appId = location.hash.split('/')[1];
      if (!window.confirm(`Purge "${sourceKey}"? This action is irreversible and immediately revokes the source.`)) return;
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
      location.replace('sign-in.html');
    });
    if (button.id === 'export') action(button, async () => {
      const data = await request(base + '/runs/' + location.hash.split('/')[1] + '/export');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)], {type:'application/json'}));
      a.download = 'evaluation.json';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    if (button.dataset.exportFormat) action(button, async () => {
      const runId = location.hash.split('/')[1];
      const fmt = button.dataset.exportFormat;
      const headers = {};
      if (workspace) {
        headers['X-Workspace-Id'] = workspace.workspace_id;
        headers['X-Expected-Permission-Revision'] = String(workspace.permission_revision);
      }
      const response = await fetch(
        base + '/runs/' + encodeURIComponent(runId) + '/export?format=' + encodeURIComponent(fmt),
        {method: 'GET', headers, cache: 'no-store'}
      );
      if (response.status === 401) {
        location.replace('sign-in.html');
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
  window.addEventListener('hashchange', render);
  window.addEventListener('pagehide', stopPurgePolling);
  window.addEventListener('pageshow', e => { if (e.persisted) render(); });
  render();
})();

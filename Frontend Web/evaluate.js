(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const base = '/api/v1';
  // Keep the product header's account links on the evaluator return path.
  document.querySelectorAll('header a[href="sign-in.html"], header a[href="sign-up.html"]').forEach(link => {
    link.addEventListener('click', event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      location.assign(link.href + '#evaluate');
    });
  });
  const lines = text => text.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  const files = [];
  let me, workspace, policy, version, key;
  let unavailable = 'Checking evaluation availability…';

  async function request(path, body) {
    const headers = {};
    if (workspace) {
      headers['X-Workspace-Id'] = workspace.workspace_id;
      headers['X-Expected-Permission-Revision'] = String(workspace.permission_revision);
    }
    if (body) {
      headers['X-CSRF-Token'] = me.csrf_token;
      if (!(body instanceof FormData)) {
        headers['Content-Type'] = 'application/json';
        body = JSON.stringify(body);
      }
    }
    const response = await fetch(path, {headers, body, method: body ? 'POST' : 'GET', cache: 'no-store'});
    const data = await response.json().catch(() => null);
    if (response.status === 401) {
      $('login').hidden = false;
      $('begin').href = $('login').href;
      $('begin').textContent = 'Sign in to evaluate';
      throw Error('Sign in to use your recruiting workspace.');
    }
    if (!response.ok || !data) throw Error(data?.error?.message || data?.error || 'Could not reach VERA. Try again.');
    return data;
  }

  function update() {
    const reason = unavailable || (!version ? 'Save a draft or choose a workspace job.' :
      version.status !== 'approved' ? 'This job needs hiring manager approval.' :
      !files.length ? 'Add at least one candidate CV.' : '');
    $('status').textContent = reason || 'Review the provider and confirm before submitting.';
    $('consent').hidden = Boolean(reason);
    $('start').disabled = Boolean(reason) || !$('confirm').checked || $('job').disabled;
  }

  function resetConsent() {
    key = null;
    $('confirm').checked = false;
    $('error').textContent = '';
    update();
  }

  async function editJob(action) {
    $('job').disabled = true;
    $('jobError').textContent = '';
    update();
    try { await action(); }
    catch (err) { $('jobError').textContent = err.message; }
    finally { $('job').disabled = false; update(); }
  }

  function mode(saved) {
    $('fresh').setAttribute('aria-pressed', String(!saved));
    $('saved').setAttribute('aria-pressed', String(saved));
    $('create').hidden = saved;
    $('choose').hidden = !saved;
    $('open').hidden = $('approve').hidden = true;
    $('version').textContent = '';
    $('jobError').textContent = '';
    version = null;
    resetConsent();
  }

  async function loadJob() {
    mode(true);
    const id = $('jobs').value;
    if (!id) return;
    $('open').href = 'workspace.html#job/' + id;
    $('open').hidden = false;
    // Creating a restricted job adds a grant and can change the permission revision.
    const {workspaces} = await request(base + '/workspaces');
    const currentWorkspace = workspaces.find(w => w.workspace_id === workspace.workspace_id);
    if (!currentWorkspace) throw Error('Workspace access changed. Reload this page.');
    workspace = currentWorkspace;
    const job = await request(base + '/jobs/' + id);
    const current = job.versions.find(v => v.version === job.current_version);
    if (!current || job.status !== 'open') throw Error('Select an open job with a current version.');
    if (job.grant && !['hiring_manager', 'job_recruiter'].includes(job.grant.job_role)) {
      throw Error('Ask a hiring manager for write access to this job.');
    }
    version = current;
    $('version').textContent = current.role_title + ' · Version ' + current.version + ' · ' + current.status;
    $('approve').hidden = current.status !== 'draft' || job.grant?.job_role !== 'hiring_manager';
    if (current.status === 'draft' && $('approve').hidden) {
      $('version').textContent += '. Ask a hiring manager to approve this draft.';
    }
  }

  $('fresh').onclick = () => mode(false);
  $('saved').onclick = $('jobs').onchange = () => editJob(loadJob);
  $('approve').onclick = () => editJob(async () => {
    if (!version || version.status !== 'draft') return;
    await request(base + '/jobs/' + $('jobs').value + '/approve', {
      job_version_id: version.job_version_id, expected_version: version.version
    });
    await loadJob();
  });

  $('paste').onclick = () => {
    $('details').hidden = false;
    $('paste').hidden = true;
    $('title').focus();
  };

  $('document').onchange = event => {
    const file = event.target.files[0];
    if (!file) return;
    event.target.value = '';
    editJob(async () => {
      if (file.size > 5 * 1024 * 1024) throw Error('Choose a job document up to 5 MB.');
      const data = new FormData();
      data.set('document', file);
      const {text} = await request(base + '/job-document', data);
      const rows = lines(text).map(s => s.replace(/^[#•*–-]+\s*/, ''));
      const heading = rows.findIndex(s => /^(required skills|requirements|qualifications|must.haves?|skills):?$/i.test(s));
      const skills = heading < 0 ? [] : rows.slice(heading + 1);
      const end = skills.findIndex(s => /:$|^(benefits|responsibilities|preferred qualifications|nice to have|about us)$/i.test(s));
      $('filename').textContent = file.name;
      $('title').value = rows[0].replace(/^(job title|role|position):\s*/i, '').slice(0, 255);
      $('description').value = text;
      $('skills').value = skills.slice(0, end < 0 ? undefined : end).join('\n');
      $('details').hidden = false;
      $('paste').hidden = true;
    });
  };

  $('details').onsubmit = event => {
    event.preventDefault();
    editJob(async () => {
      const title = $('title').value.trim();
      const responsibilities = lines($('description').value);
      const skills = [...new Set(lines($('skills').value))];
      if (!title || !responsibilities.length || !skills.length) throw Error('Enter a title, description and required skills.');
      const draft = await request(base + '/jobs', {
        title, responsibilities, is_restricted: true,
        requirements: skills.map((skill, i) => ({id: 'req_' + (i + 1), skill, kind: 'must_have', weight: 10, aliases: []}))
      });
      $('jobs').add(new Option(title, draft.job_id, true, true));
      $('jobs').value = draft.job_id;
      $('details').reset();
      $('details').hidden = true;
      $('paste').hidden = false;
      $('filename').textContent = 'Upload job description';
      await loadJob();
    });
  };

  function renderFiles() {
    $('files').replaceChildren();
    $('count').textContent = files.length ? files.length + ' of 50 CVs selected' : 'No CVs selected';
    $('clear').hidden = !files.length;
    files.forEach((file, i) => {
      const row = document.createElement('li');
      row.textContent = file.name;
      const remove = document.createElement('button');
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', 'Remove ' + file.name);
      remove.onclick = () => { files.splice(i, 1); renderFiles(); };
      row.append(remove);
      $('files').append(row);
    });
    $('fileError').textContent = '';
    resetConsent();
  }
  $('clear').onclick = () => { files.length = 0; renderFiles(); };
  $('resumes').onchange = event => {
    const added = Array.from(event.target.files);
    event.target.value = '';
    const batch = files.concat(added);
    if (added.some(f => !f.size || !/\.(pdf|docx)$/i.test(f.name))) {
      $('fileError').textContent = 'Only non-empty PDF and DOCX files are supported.';
    } else if (batch.length > 50 || batch.reduce((n, f) => n + f.size, 0) >= 50 * 1024 * 1024) {
      $('fileError').textContent = 'Select up to 50 CVs totaling less than 50 MB.';
    } else {
      files.push(...added);
      renderFiles();
    }
  };
  $('confirm').onchange = update;
  $('start').onclick = async () => {
    if ($('start').disabled) return;
    $('start').disabled = $('job').disabled = $('batch').disabled = $('confirm').disabled = true;
    $('status').textContent = 'Submitting evaluation…';
    $('error').textContent = '';
    try {
      key ||= crypto.randomUUID();
      const data = new FormData();
      for (const file of files) data.append('resumes', file);
      data.set('job_version_id', version.job_version_id);
      data.set('provider', policy.provider);
      data.set('model', policy.model);
      data.set('confirm_paid', 'true');
      data.set('idempotency_key', key);
      const run = await request(base + '/jobs/' + $('jobs').value + '/runs', data);
      location.assign('workspace.html#run/' + run.run_id);
    } catch (err) {
      $('error').textContent = err.message;
      $('job').disabled = $('batch').disabled = $('confirm').disabled = false;
      update();
    }
  };

  async function init() {
    me = await request(base + '/auth/me');
    const {workspaces} = await request(base + '/workspaces');
    workspace = workspaces.find(w => w.workspace_id === me.active_workspace_id);
    if (!workspace || ['viewer', 'interviewer'].includes(workspace.role)) {
      $('setup').hidden = false;
      $('session').textContent = 'Choose a workspace with recruiting access.';
      $('status').textContent = 'Workspace write access required.';
      return;
    }
    $('session').classList.add('connected');
    $('session').textContent = 'Workspace · ' + workspace.name;
    $('setup').hidden = false;
    const {jobs} = await request(base + '/jobs');
    $('jobs').add(new Option('Select a job', ''));
    for (const job of jobs.filter(j => j.status === 'open')) $('jobs').add(new Option(job.title, job.job_id));
    $('job').disabled = $('batch').disabled = false;
    update();
    try {
      policy = await request('/api/config');
      if (workspace.paid_access === false) unavailable = 'Ask your VERA operator to enable paid AI evaluation for this workspace.';
      else if (!policy.configured) unavailable = policy.reason || 'AI evaluation is unavailable.';
      else if (!(await request(base + '/operations')).worker) unavailable = 'Start the evaluation worker and refresh this page.';
      else {
        unavailable = '';
        $('terms').textContent = 'Send this job and the selected CVs to ' + policy.provider + ' (' + policy.model + ') for a paid evaluation.';
      }
    } catch (err) { unavailable = err.message; }
    update();
  }
  init().catch(err => {
    $('session').textContent = err.message;
    if ($('login').hidden) {
      $('setup').hidden = false;
      $('status').textContent = 'Workspace access is unavailable. Check the server configuration and reload.';
    }
  });
})();

// Job and account views share the authenticated request and error handling in live.js.
function recruitingViews({request, esc, panel, heading, link, submit, notify, render}) {
  const names = {
    review:'Application review', list:'Candidate list', referral:'Referral', offer:'Offer',
    outreach:'Email outreach', interview:'Interview', call:'Call', note:'Private team note',
    career:'Career posting', report:'Pipeline snapshot', search:'Recruiting assistant',
    preferences:'Notification settings', retention:'Retention policy', subscription:'Subscription',
    reward:'Referral reward'
  };
  const path = job => '/api/v1/' + (job ? 'jobs/' + encodeURIComponent(job) + '/' : '') + 'operations';
  const fmt = s => esc(new Date(s).toLocaleString());
  const input = (key, label, type='text', extra='') =>
    `<label>${label}<input required name="${key}" type="${type}" maxlength="4000" ${extra}></label>`;
  const area = (key,label) => `<label>${label}<textarea name="${key}" required maxlength="4000"></textarea></label>`;
  const recipient = input('recipient','Recipient','email');
  const slot = input('start','Starts in your local time','datetime-local') +
    input('minutes','Minutes','number','min="5" max="480" value="30"') + input('topic','Topic');
  const group = (kind, fields, action, app='') =>
    `<details><summary>${names[kind]}</summary><form data-record="${kind}">${app}${fields}${submit(action)}</form></details>`;
  const button = (op,label,r={}) =>
    `<button type="button" class="btn" data-operation="${op}" data-revision="${r.revision || ''}" data-record-id="${esc(r.id || '')}">${label}</button>`;
  const counts = stages => Object.entries(stages).map(([name,n]) =>
    `<span><b>${Number(n)}</b> ${esc(name)}</span>`).join('') || 'No applications yet.';
  const details = data => Object.entries(data).map(([key,value]) =>
    key === 'stages' ? `<div class="actions">${counts(value)}</div>` :
      `<p><strong>${esc(key.replaceAll('_',' '))}</strong> ${esc(value)}</p>`).join('');

  function actions(r,d) {
    const manage = d.manager || (d.admin && r.kind === 'subscription');
    let out = '';
    if (r.kind === 'search' && d.writer) out += button('repeat','Refresh answer',r);
    if (r.kind === 'call' && manage && r.details.recording === 'consented') {
      if (r.delivery === 'completed') out += button('play','Load recording',r);
      out += button('revoke','Revoke recording access',r);
    }
    if (r.state === 'draft' && manage) out += button('approve','Approve',r);
    if (r.state === 'published') out += link('/careers/' + r.id, 'View posting');
    if (['approved','scheduled'].includes(r.state) && (!r.delivery || r.delivery === 'failed') && manage) {
      out += d.integrations.includes(r.kind) ? button('send',r.delivery ? 'Retry delivery' : 'Submit to provider',r)
        : '<small>Requires an approved provider connection for this workspace.</small>';
    }
    if (manage && ['booked','active'].includes(r.delivery)) out += button('withdraw','Request cancellation',r);
    if ((!r.delivery || r.delivery === 'failed') && ['draft','approved','published','scheduled'].includes(r.state) &&
        (d.writer || manage) && (r.kind !== 'career' || manage)) {
      out += button('cancel',r.kind === 'career' ? 'Unpublish' : 'Cancel',r);
    }
    return out;
  }

  function timeline(d,labels) {
    const rows = d.records.map(r => `<article class="record" data-kind="${esc(r.kind)}" data-app="${esc(r.application_id || '')}">
      <strong>${esc(names[r.kind])} ${r.application_id ? '· '+esc(labels.get(r.application_id)) : ''}</strong>
      <small>${fmt(r.created)} · ${esc(r.state)}${r.delivery ? ' · Provider '+esc(r.delivery) : ''}</small>
      ${r.start ? '<p>'+fmt(r.start)+' – '+fmt(r.end)+'</p>' : ''}
      ${details(r.details)}<div class="actions">${actions(r,d)}</div></article>`).join('');
    return panel('Saved records', (rows ? '<label class="record-filter">Filter records<input id="record-filter" type="search" placeholder="Reference, list, topic or status"></label>' : '') +
      (rows || '<article>No records yet.</article>'));
  }

  function jobTools(d, selection) {
    const options = d.applications.map(a => `<option value="${esc(a.id)}" ${selection === a.id ? 'selected' : ''}>${esc(a.label)} · ${esc(a.stage)} · ${esc(a.id.slice(0,8))}</option>`).join('');
    const app = `<label>Application<select required name="application_id"><option value="">Choose application</option>${options}</select></label>`;
    const referrals = d.records.filter(r => r.kind === 'referral');
    let tools = group('report',input('name','Snapshot name'),'Save current totals') +
      group('search',input('query','Enter /pipeline or a phrase to find in résumés')+'<small>Uses saved stage totals or exact matches in current redacted passages. Private history. No AI request.</small>','Look up');
    if (d.manager) tools += group('career',area('description','Public job description')+
      input('apply_url','Employer application link','url')+'<small>Only approved open jobs visible to the whole workspace can be published. This creates a public URL.</small>','Publish opening');
    if (options) {
      tools += group('review',area('assessment','Evidence and assessment'),'Save review',app) +
        group('list',input('list_name','List name'),'Add to list',app) +
        group('referral',input('referrer','Referrer reference'),'Record referral',app) +
        group('note',area('note','Interview notes or follow-up'),'Save note',app) +
        group('interview',recipient+slot,'Reserve local slot',app) +
        group('call',input('phone','International number','tel')+slot+
          '<label class="choice"><input type="checkbox" name="consent" value="confirmed" required>Consent to contact obtained.</label><label>Recording<select name="recording"><option value="off">Do not record</option><option value="consented">All participants explicitly consented to recording</option></select></label>','Reserve call slot',app) +
        group('outreach',recipient+input('subject','Subject')+area('message','Email body'),'Save draft for approval',app) +
        group('offer',recipient+area('terms','Offer terms'),'Save draft for approval',app);
      if (d.admin && referrals.length) tools += group('reward',
        `<label>Referral<select name="referral">${referrals.map(r=>`<option value="${esc(r.id)}">${esc(r.details.referrer)} · ${esc(r.application_id.slice(0,8))}</option>`).join('')}</select></label>` +
        input('amount','Amount with two decimal places')+input('currency','Currency code','text','pattern="[A-Z]{3}"'),'Save payout draft',app);
    }
    return panel('Recruiting actions', '<article>Saving a draft or reserving a slot does not contact anyone. External delivery requires a separate confirmation.</article>'+tools);
  }

  async function view(job, selection, workspace) {
    const d = await request(path(job));
    const labels = new Map((d.applications || []).map(a => [a.id,a.label]));
    if (job) {
      const info = await request('/api/v1/jobs/'+job);
      const changes = d.history.map(h => `<div class="row"><strong>${esc(labels.get(h.id))}</strong>
        <span>${h.after ? esc(h.before)+' → '+esc(h.after) : 'Manual intake'} · ${fmt(h.at)}</span></div>`).join('');
      return heading(info.title,'Recruiting activity',link('#job/'+job,'Back to job')) +
        panel('Pipeline', `<article><div class="actions">${counts(d.report.stages)}</div>
        <p>${d.report.transitions} saved stage changes</p>${d.can_export ? button('export','Download stage totals') : ''}</article>`) +
        (d.writer ? jobTools(d, selection) : '') + '<div id="evidence-results" aria-live="polite"></div>' +
        timeline(d,labels) + panel('Application history',changes || '<article>No changes yet.</article>');
    }
    const pref = d.records.find(r=>r.kind==='preferences')?.details.notifications;
    const settings = group('preferences',`<label>Show my activity updates<select name="notifications"><option>on</option><option ${pref==='off'?'selected':''}>off</option></select></label>`,'Save preference') +
      (d.admin ? group('retention',input('days','Keep notes, reviews and private searches for this many days','number','min="1" max="9999"'),'Save policy') +
        (d.records.some(r=>r.kind==='retention') ? '<article>'+button('purge','Apply policy to accessible records')+'</article>' : '')+
        group('subscription',input('plan','Provider plan code'),'Save subscription draft') : '');
    return heading('Operations',workspace.name,link('#jobs','Open jobs')) +
      panel('Evaluation worker','<article>'+(d.worker ? 'Polled within the last 90 seconds.' : 'No recent poll. Start the workspace worker before submitting a review.')+'</article>') +
      panel('Settings and billing',settings) +
      (d.notifications ? panel('My activity updates',d.notifications.map(n =>
        `<a class="row" href="#activity/${esc(n.job)}"><strong>${esc(n.title)}</strong><span>${esc(names[n.kind])} · ${esc(n.state)} · ${fmt(n.at)}</span></a>`).join('') || '<article>No updates yet.</article>') : '') +
      timeline(d,labels) + (d.audit ? panel('Recent audit events',d.audit.map(a =>
        `<div class="row"><strong>${esc(a.action)}</strong><small>${fmt(a.at)} · ${esc(a.actor)}</small></div>`).join('') || '<article>No events.</article>') : '');
  }

  function answer(result) {
    const target = document.getElementById('evidence-results');
    if (!target) return;
    if (result.pipeline) {
      target.innerHTML = panel('Current pipeline', '<article>'+counts(result.pipeline.stages)+
        '<p>'+Number(result.pipeline.transitions)+' recorded stage changes</p></article>');
    } else {
      target.innerHTML = panel('Evidence matches', result.matches.map(m =>
        `<article>${esc(m.excerpt)} ${link('#sources/'+m.application,'Open sources')}</article>`).join('') ||
        '<article>No matching active passages.</article>');
    }
    target.scrollIntoView({block:'center'});
  }

  async function save(form, job, values) {
    const {application_id,...fields} = values;
    if (fields.start) fields.start = new Date(fields.start).toISOString();
    const kind = form.dataset.record;
    if (kind === 'career' && !confirm('Publish this text and application link publicly?')) return;
    const result = await request(path(job),{kind, application_id, details:fields});
    if (!form.isConnected) return;
    notify('Saved.');
    await render();
    if ((result.matches || result.pipeline) && location.hash.split('/')[1] === job) answer(result);
  }

  async function change(control, job) {
    const {operation:action, recordId:id, revision} = control.dataset;
    if (action === 'play') {
      const response = await fetch('/api/v1/jobs/'+encodeURIComponent(job)+'/calls/'+encodeURIComponent(id)+'/recording',
        {cache:'no-store'});
      if (!response.ok || !response.headers.get('Content-Type')?.startsWith('audio/')) {
        throw new Error('Recording unavailable. Check access, consent and provider status.');
      }
      const player = document.createElement('audio');
      player.controls = true;
      player.src = URL.createObjectURL(await response.blob());
      player.onloadeddata = () => URL.revokeObjectURL(player.src);
      control.replaceWith(player);
      return;
    }
    if (action === 'revoke' && !confirm('Block future recording access in VERA? Contact the provider separately for deletion.')) return;
    if (['send','withdraw','approve','cancel','purge'].includes(action)) {
      const message = action === 'purge' ? 'Permanently delete expired notes, reviews and your searches in accessible jobs?' :
        ['send','withdraw'].includes(action) ? 'Submit these details to the external provider? This can send communications or incur charges.' :
          action === 'approve' ? 'Approve this draft for submission?' : 'Cancel this record?';
      if (!confirm(message)) return;
    }
    const result = await request(path(job),{action,id,revision,confirm:true});
    if (action === 'repeat') {
      if (control.isConnected) answer(result);
      return;
    }
    if (action === 'export') {
      const csv = ['stage,count', ...Object.entries(result.stages).map(([s,n])=>s+','+n)].join('\r\n');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([csv],{type:'text/csv'}));
      a.download='pipeline.csv';
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),1000);
      return;
    }
    notify(action === 'purge' ? result.count+' expired records deleted.' : 'Record updated.');
    render();
  }
  return {view,save,change};
}

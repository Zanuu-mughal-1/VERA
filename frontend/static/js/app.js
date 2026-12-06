(() => {
  const form = document.getElementById('evaluate-form');
  const providerSelect = document.getElementById('provider-select');
  const modelGroup = document.getElementById('model-group');
  const modelInput = document.getElementById('model-input');
  const providerNotice = document.getElementById('provider-notice');
  const engineStatusPill = document.getElementById('engine-status-pill');
  const engineStatusText = document.getElementById('engine-status-text');

  const jdText = document.getElementById('jd-text');
  const jdFileInput = document.getElementById('jd-file-input');
  const jdFileLabel = document.getElementById('jd-file-label');
  const jdFileClear = document.getElementById('jd-file-clear');
  const jdDropzone = document.getElementById('jd-dropzone');
  const useSampleJd = document.getElementById('use-sample-jd');
  const loadSampleJdBtn = document.getElementById('load-sample-jd-btn');

  const resumeDropzone = document.getElementById('resume-dropzone');
  const resumeInput = document.getElementById('resume-files-input');
  const resumeFileList = document.getElementById('resume-file-list');
  const useSampleResumes = document.getElementById('use-sample-resumes');

  const submitBtn = document.getElementById('submit-btn');
  const submitBtnLabel = document.getElementById('submit-btn-label');
  const formError = document.getElementById('form-error');
  const loadingBar = document.getElementById('loading-bar');

  const resultsSection = document.getElementById('results-section');
  const navResultsLink = document.getElementById('nav-results-link');
  const resultsHeading = document.getElementById('results-heading');
  const resultsSubheading = document.getElementById('results-subheading');

  const exportXlsx = document.getElementById('export-xlsx');
  const exportReqCsv = document.getElementById('export-req-csv');
  const exportRankCsv = document.getElementById('export-rank-csv');
  const exportJson = document.getElementById('export-json');

  const jdRoleTitle = document.getElementById('jd-role-title');
  const jdExpBadge = document.getElementById('jd-exp-badge');
  const jdMustList = document.getElementById('jd-must-list');
  const jdNiceList = document.getElementById('jd-nice-list');
  const candidatesContainer = document.getElementById('candidates-container');
  const failedContainer = document.getElementById('failed-container');

  const matrixHeadRow = document.getElementById('matrix-head-row');
  const matrixBody = document.getElementById('matrix-body');
  const matrixCountTag = document.getElementById('matrix-count-tag');
  const matrixSearch = document.getElementById('matrix-search');
  const matrixFilterPills = document.getElementById('matrix-filter-pills');

  let selectedResumes = [];
  let matrixRows = [];
  let matrixCols = [];
  let activeMatrixStatus = 'ALL';

  function escapeHtml(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function showError(msg) {
    formError.textContent = msg;
    formError.classList.remove('is-hidden');
  }

  function clearError() {
    formError.textContent = '';
    formError.classList.add('is-hidden');
  }

  // ---------- Provider configuration ----------
  async function syncProviderConfig() {
    const provider = providerSelect.value;
    if (provider === 'mock') {
      modelGroup.classList.add('is-hidden');
    } else {
      modelGroup.classList.remove('is-hidden');
      if (provider === 'openai' && (!modelInput.value || modelInput.value.startsWith('claude'))) {
        modelInput.value = 'gpt-4o-mini';
      } else if (provider === 'anthropic' && (!modelInput.value || modelInput.value.startsWith('gpt'))) {
        modelInput.value = 'claude-sonnet-4-5';
      }
    }

    const params = new URLSearchParams({ provider });
    if (provider !== 'mock' && modelInput.value.trim()) {
      params.set('model', modelInput.value.trim());
    }

    try {
      const res = await fetch(`/api/config?${params.toString()}`);
      const data = await res.json();
      engineStatusText.textContent = `${data.provider} · ${data.model}`;
      engineStatusPill.classList.remove('status-pill--ok', 'status-pill--warn');

      if (!data.configured) {
        const keyName = data.provider === 'openai' ? 'OPENAI_API_KEY' : 'ANTHROPIC_API_KEY';
        engineStatusPill.classList.add('status-pill--warn');
        providerNotice.className = 'notice-banner notice-banner--error';
        providerNotice.innerHTML = `<code>${keyName}</code> is missing from <code>.env</code>. Add your key or switch back to <code>mock</code>.`;
      } else if (data.provider === 'mock') {
        engineStatusPill.classList.add('status-pill--warn');
        providerNotice.className = 'notice-banner notice-banner--warn';
        providerNotice.innerHTML = 'Offline baseline active — it matches keywords without distinguishing listed skills from production work. Switch to OpenAI or Anthropic (with keys in <code>.env</code>) for full evidence grading.';
      } else {
        engineStatusPill.classList.add('status-pill--ok');
        providerNotice.className = 'notice-banner is-hidden';
      }
    } catch {
      // Non-fatal UI status sync
    }
  }

  providerSelect.addEventListener('change', syncProviderConfig);
  modelInput.addEventListener('change', syncProviderConfig);

  // ---------- JD upload & sample loading ----------
  function updateJdFileUI() {
    const file = jdFileInput.files && jdFileInput.files[0];
    if (file) {
      jdFileLabel.textContent = `${file.name} (${formatBytes(file.size)})`;
      jdFileClear.classList.remove('is-hidden');
    } else {
      jdFileLabel.textContent = 'Or upload a JD file (.pdf, .docx, .txt, .md)';
      jdFileClear.classList.add('is-hidden');
    }
  }

  jdFileInput.addEventListener('change', updateJdFileUI);
  jdFileClear.addEventListener('click', () => {
    jdFileInput.value = '';
    updateJdFileUI();
  });

  if (loadSampleJdBtn) {
    loadSampleJdBtn.addEventListener('click', async () => {
      try {
        const res = await fetch('/api/sample-jd');
        if (!res.ok) return;
        const data = await res.json();
        jdText.value = data.text || '';
        if (useSampleJd) useSampleJd.checked = false;
        clearError();
      } catch {
        showError('Could not load bundled sample JD.');
      }
    });
  }

  // ---------- Resume file staging ----------
  function renderResumeFiles() {
    if (!selectedResumes.length) {
      resumeFileList.classList.add('is-hidden');
      resumeFileList.innerHTML = '';
    } else {
      resumeFileList.classList.remove('is-hidden');
      resumeFileList.innerHTML = selectedResumes
        .map(
          (file, idx) => `
            <li class="file-item">
              <span class="file-item-name">${escapeHtml(file.name)}</span>
              <span class="file-item-meta">
                <span>${formatBytes(file.size)}</span>
                <button type="button" class="file-remove" data-remove-idx="${idx}" aria-label="Remove ${escapeHtml(file.name)}">&times;</button>
              </span>
            </li>
          `
        )
        .join('');
    }
    updateSubmitLabel();
  }

  function addResumes(fileList) {
    const allowed = ['.pdf', '.docx'];
    const existingKeys = new Set(selectedResumes.map((f) => `${f.name}:${f.size}`));
    for (const file of Array.from(fileList || [])) {
      const lower = file.name.toLowerCase();
      if (!allowed.some((ext) => lower.endsWith(ext))) continue;
      const key = `${file.name}:${file.size}`;
      if (!existingKeys.has(key)) {
        selectedResumes.push(file);
        existingKeys.add(key);
      }
    }
    renderResumeFiles();
  }

  function updateSubmitLabel() {
    const count = selectedResumes.length || (useSampleResumes && useSampleResumes.checked ? 8 : 0);
    if (count === 1) {
      submitBtnLabel.textContent = 'Review Candidate';
    } else if (count > 1) {
      submitBtnLabel.textContent = `Rank ${count} Candidates`;
    } else {
      submitBtnLabel.textContent = 'Evaluate Candidates';
    }
  }

  resumeInput.addEventListener('change', () => {
    addResumes(resumeInput.files);
    resumeInput.value = '';
  });

  resumeFileList.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-remove-idx]');
    if (!btn) return;
    const idx = Number(btn.getAttribute('data-remove-idx'));
    selectedResumes.splice(idx, 1);
    renderResumeFiles();
  });

  if (useSampleResumes) {
    useSampleResumes.addEventListener('change', updateSubmitLabel);
  }

  function wireDropzone(zone, onDropFiles) {
    ['dragenter', 'dragover'].forEach((evt) => {
      zone.addEventListener(evt, (e) => {
        e.preventDefault();
        zone.classList.add('is-dragover');
      });
    });
    ['dragleave', 'drop'].forEach((evt) => {
      zone.addEventListener(evt, (e) => {
        e.preventDefault();
        zone.classList.remove('is-dragover');
      });
    });
    zone.addEventListener('drop', (e) => {
      if (e.dataTransfer && e.dataTransfer.files) {
        onDropFiles(e.dataTransfer.files);
      }
    });
  }

  wireDropzone(resumeDropzone, (files) => addResumes(files));
  wireDropzone(jdDropzone, (files) => {
    if (files.length) {
      const dt = new DataTransfer();
      dt.items.add(files[0]);
      jdFileInput.files = dt.files;
      updateJdFileUI();
    }
  });

  // ---------- Results rendering ----------
  function renderRequirements(job) {
    jdRoleTitle.textContent = job.role_title || 'Role';
    jdExpBadge.textContent = job.minimum_experience_years
      ? `Min. ${job.minimum_experience_years} yrs exp`
      : 'Experience not specified';

    jdMustList.innerHTML = job.must_haves.length
      ? job.must_haves
          .map(
            (r) => `
            <li class="req-pill-item">
              <span>${escapeHtml(r.skill)}</span>
              <span class="req-weight">wt ${escapeHtml(r.weight)}</span>
            </li>`
          )
          .join('')
      : '<li class="req-pill-item"><span class="text-muted">None extracted</span></li>';

    jdNiceList.innerHTML = job.nice_to_haves.length
      ? job.nice_to_haves
          .map(
            (r) => `
            <li class="req-pill-item">
              <span>${escapeHtml(r.skill)}</span>
              <span class="req-weight">wt ${escapeHtml(r.weight)}</span>
            </li>`
          )
          .join('')
      : '<li class="req-pill-item"><span class="text-muted">None extracted</span></li>';
  }

  function renderEvidenceList(cand, job) {
    const allReqs = [...job.must_haves, ...job.nice_to_haves];
    const items = allReqs
      .map((req) => {
        const match = cand.matches[req.id];
        if (!match) return '';
        const meta = match.meta || { symbol: '·', tone: 'missing', label: '' };
        const prefTag = req.kind === 'nice_to_have' ? '<span class="ev-pref">&middot; preferred</span>' : '';
        const quotesHtml = (match.evidence || [])
          .map((ev) => {
            const srcTag = ev.source !== 'resume' ? `<span class="ev-source">[${escapeHtml(ev.source)}]</span>` : '';
            return `<blockquote class="ev-quote">&ldquo;${escapeHtml(ev.quote)}&rdquo;${srcTag}</blockquote>`;
          })
          .join('');

        return `
          <div class="ev-item">
            <div class="ev-head">
              <span class="ev-skill">
                <span class="ev-dot--${escapeHtml(meta.tone)}">${escapeHtml(meta.symbol)}</span>
                <span>${escapeHtml(req.skill)}</span>
                ${prefTag}
              </span>
              <span class="ev-strength">${escapeHtml(meta.label)}</span>
            </div>
            ${quotesHtml}
          </div>`;
      })
      .join('');

    return items || '<p class="results-sub">No requirement matches recorded.</p>';
  }

  function renderSidePanel(cand) {
    const breakdownHtml = (cand.breakdown || [])
      .map(
        (b) => `
        <div class="breakdown-row">
          <div class="breakdown-label">
            <span>${escapeHtml(b.label)}</span>
            <span class="mono-index">${escapeHtml(b.value.toFixed(1))}</span>
          </div>
          <div class="breakdown-track">
            <div class="breakdown-fill" style="width:${Math.min(b.value * 1.4, 100)}%"></div>
          </div>
        </div>`
      )
      .join('');

    const expHtml =
      cand.experience_years !== null && cand.experience_years !== undefined
        ? `<div class="side-section"><h4 class="mini-heading">Experience</h4><div class="aside-title">${escapeHtml(cand.experience_years)} years</div></div>`
        : '';

    const linksEntries = Object.entries(cand.links || {});
    const linksHtml = linksEntries.length
      ? `<div class="side-section"><h4 class="mini-heading">Links Found</h4><ul class="link-list">${linksEntries
          .map(
            ([kind, url]) =>
              `<li><a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(kind)} &nearr;</a></li>`
          )
          .join('')}</ul></div>`
      : '';

    const notesEntries = Object.entries(cand.enrichment_notes || {});
    const notesHtml = notesEntries.length
      ? `<div class="side-section"><h4 class="mini-heading">Link Enrichment</h4>${notesEntries
          .map(([k, note]) => `<div class="aside-desc" style="margin-bottom:6px;"><strong>${escapeHtml(k)}:</strong> ${escapeHtml(note)}</div>`)
          .join('')}</div>`
      : '';

    const flagsHtml = (cand.flags || []).length
      ? `<div class="flag-box"><strong>Needs a human look</strong><ul>${cand.flags
          .map((f) => `<li>${escapeHtml(f.detail)}</li>`)
          .join('')}</ul></div>`
      : '';

    return `${breakdownHtml}${expHtml}${linksHtml}${notesHtml}${flagsHtml}`;
  }

  function renderVerdictSummary(verdict) {
    if (!verdict) return '';
    const renderBullets = (list) =>
      (list && list.length ? list : ['—'])
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join('');

    const questionsHtml =
      verdict.questions && verdict.questions.length
        ? `<div class="questions-block"><h4 class="mini-heading">Suggested Screening Questions</h4><ul class="verdict-list">${renderBullets(verdict.questions)}</ul></div>`
        : '';

    return `
      <div class="verdict-summary">
        <p class="verdict-headline">${escapeHtml(verdict.headline)}</p>
        <p class="verdict-coverage">Evidenced ${escapeHtml(verdict.must_have_hit)} of ${escapeHtml(verdict.must_have_total)} required areas.</p>
        <div class="verdict-cols">
          <div>
            <h4 class="mini-heading">Backed by Real Work</h4>
            <ul class="verdict-list">${renderBullets(verdict.strengths)}</ul>
          </div>
          <div>
            <h4 class="mini-heading">Thin Evidence</h4>
            <ul class="verdict-list">${renderBullets(verdict.thin)}</ul>
          </div>
          <div>
            <h4 class="mini-heading">Not Found</h4>
            <ul class="verdict-list">${renderBullets(verdict.gaps)}</ul>
          </div>
        </div>
        ${questionsHtml}
      </div>`;
  }

  function renderCandidates(data) {
    const isSingle = data.candidates.length === 1;
    resultsHeading.textContent = isSingle
      ? data.candidates[0].display_name
      : `Ranked Shortlist (${data.total_reviewed} reviewed)`;
    resultsSubheading.textContent = isSingle
      ? `Single-candidate verdict against ${data.job.role_title}`
      : `Showing top ${data.candidates.length} candidates ordered deterministically by evidence score.`;

    candidatesContainer.innerHTML = data.candidates
      .map((cand, idx) => {
        const v = cand.verdict;
        const verdictPill = v
          ? `<span class="verdict-pill tone-${escapeHtml(v.tone)}">${escapeHtml(v.label)}</span>`
          : '';
        const rankBadge = isSingle ? '' : `<span class="cand-rank">#${String(cand.rank).padStart(2, '0')}</span>`;
        const verdictBlock = isSingle ? renderVerdictSummary(v) : '';
        const openAttr = isSingle || idx === 0 ? 'open' : '';

        return `
          <article class="candidate-card">
            <div class="candidate-head">
              ${rankBadge}
              <div class="cand-identity">
                <h3 class="cand-name">${escapeHtml(cand.display_name)}</h3>
                <div class="cand-badges">
                  ${verdictPill}
                  <span class="mono-index">${escapeHtml(cand.candidate_id)}</span>
                </div>
              </div>
              <div class="cand-score-box">
                <div class="cand-score">${Math.round(cand.score)}<small>/100</small></div>
              </div>
            </div>
            ${verdictBlock}
            <details class="cand-details" ${openAttr}>
              <summary>
                <span>Evidence &amp; Score Breakdown</span>
                <span class="mono-index">${(cand.flags || []).length} flag(s)</span>
              </summary>
              <div class="cand-detail-grid">
                <div>
                  <h4 class="mini-heading">Evidence Against Requirements</h4>
                  ${renderEvidenceList(cand, data.job)}
                </div>
                <div>
                  <h4 class="mini-heading">Score Breakdown</h4>
                  ${renderSidePanel(cand)}
                </div>
              </div>
            </details>
          </article>`;
      })
      .join('');
  }

  function renderMatrixTable() {
    const query = (matrixSearch.value || '').trim().toLowerCase();
    const filtered = matrixRows.filter((row) => {
      if (activeMatrixStatus !== 'ALL' && row['Satisfied'] !== activeMatrixStatus) return false;
      if (!query) return true;
      return Object.values(row).some((val) => String(val ?? '').toLowerCase().includes(query));
    });

    matrixCountTag.textContent = `${filtered.length} rows`;
    matrixHeadRow.innerHTML = matrixCols.map((c) => `<th>${escapeHtml(c)}</th>`).join('');
    matrixBody.innerHTML = filtered
      .map(
        (row) => `
        <tr>
          ${matrixCols
            .map((col) => {
              const val = row[col] ?? '';
              if (col === 'Satisfied') {
                const toneMap = { Yes: 'success', Partial: 'info', Weak: 'warning', No: 'error' };
                const tone = toneMap[val];
                if (tone) {
                  return `<td><span class="verdict-pill tone-${tone}">${escapeHtml(val)}</span></td>`;
                }
              }
              return `<td>${escapeHtml(val)}</td>`;
            })
            .join('')}
        </tr>`
      )
      .join('');
  }

  matrixSearch.addEventListener('input', renderMatrixTable);
  matrixFilterPills.addEventListener('click', (e) => {
    const pill = e.target.closest('.filter-pill');
    if (!pill) return;
    matrixFilterPills.querySelectorAll('.filter-pill').forEach((p) => p.classList.remove('is-active'));
    pill.classList.add('is-active');
    activeMatrixStatus = pill.getAttribute('data-status') || 'ALL';
    renderMatrixTable();
  });

  function renderExports(data) {
    const id = encodeURIComponent(data.run_id);
    if (data.has_excel) {
      exportXlsx.href = `/api/export/${id}/xlsx`;
      exportXlsx.classList.remove('is-hidden');
    } else {
      exportXlsx.classList.add('is-hidden');
    }
    exportReqCsv.href = `/api/export/${id}/requirements_csv`;
    exportRankCsv.href = `/api/export/${id}/ranking_csv`;
    exportJson.href = `/api/export/${id}/json`;
  }

  // ---------- Form submission ----------
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearError();

    const fd = new FormData();
    fd.append('provider', providerSelect.value);
    if (providerSelect.value !== 'mock' && modelInput.value.trim()) {
      fd.append('model', modelInput.value.trim());
    }
    fd.append('top_n', document.getElementById('top-n-input').value || '10');
    fd.append('enrich', document.getElementById('enrich-checkbox').checked ? 'true' : 'false');
    fd.append('jd_text', jdText.value || '');
    if (jdFileInput.files && jdFileInput.files[0]) {
      fd.append('jd_file', jdFileInput.files[0]);
    }
    if (useSampleJd && useSampleJd.checked) {
      fd.append('use_sample_jd', 'true');
    }
    for (const file of selectedResumes) {
      fd.append('resumes', file, file.name);
    }
    if (useSampleResumes && useSampleResumes.checked) {
      fd.append('use_sample_resumes', 'true');
    }

    submitBtn.disabled = true;
    loadingBar.classList.remove('is-hidden');

    try {
      const res = await fetch('/api/evaluate', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) {
        showError(data.error || 'Evaluation request failed.');
        return;
      }

      renderRequirements(data.job);
      renderCandidates(data);
      renderExports(data);

      if (data.failed && data.failed.length) {
        failedContainer.classList.remove('is-hidden');
        failedContainer.innerHTML = `<strong>${data.failed.length} file(s) failed to process:</strong><ul>${data.failed
          .map((f) => `<li>${escapeHtml(f.name)}: ${escapeHtml(f.error)}</li>`)
          .join('')}</ul>`;
      } else {
        failedContainer.classList.add('is-hidden');
        failedContainer.innerHTML = '';
      }

      matrixRows = data.requirement_table || [];
      matrixCols = data.requirement_columns || [];
      activeMatrixStatus = 'ALL';
      matrixSearch.value = '';
      matrixFilterPills.querySelectorAll('.filter-pill').forEach((p, idx) => {
        p.classList.toggle('is-active', idx === 0);
      });
      renderMatrixTable();

      resultsSection.classList.remove('is-hidden');
      navResultsLink.classList.remove('is-hidden');
      resultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (err) {
      showError('Network error while running candidate evaluation.');
    } finally {
      submitBtn.disabled = false;
      loadingBar.classList.add('is-hidden');
    }
  });
})();

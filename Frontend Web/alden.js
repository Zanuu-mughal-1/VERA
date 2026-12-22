const stream = document.querySelector('#term-stream');
const promptCmd = document.querySelector('#prompt-cmd');
const stepBadge = document.querySelector('#step-badge');
const nextBtn = document.querySelector('#next');
const roleTabs = [...document.querySelectorAll('.role-tab')];
const chips = [...document.querySelectorAll('.term-chip')];

const roles = {
  backend: {
    label: 'Backend Engineer',
    cmd: 'alden search "Backend Engineer" --skills "Python, PostgreSQL"',
    criteria: 'Remote · Python APIs · PostgreSQL',
    teamPitch: 'Our backend team is redesigning its data pipeline.',
    profiles: [
      { name: 'Maya Chen', avatar: 'media/22c4e1cf1d58fd.webp', tag: 'PostgreSQL', work: 'migrating a payments API to Python', evidence: 'Built Python APIs and tuned PostgreSQL queries.' },
      { name: 'Sam Reed', avatar: 'media/2bbe48a500d0ff.webp', tag: 'Kafka', work: 'building an event platform with Python', evidence: 'Built Python services and managed Kafka streams.' }
    ]
  },
  design: {
    label: 'Product Designer',
    cmd: 'alden search "Product Designer" --skills "Design systems, 0-to-1"',
    criteria: 'Product UX · Design systems · Startup experience',
    teamPitch: 'Our design team is rethinking how recruiters review candidate profiles.',
    profiles: [
      { name: 'Elena Vance', avatar: 'media/05e97362f371b2.webp', tag: 'Design systems', work: 'redesigning a developer analytics workspace', evidence: 'Led 0-to-1 design systems and complex workflow UX.' },
      { name: 'Tariq Malik', avatar: 'media/0b1665d34de414.webp', tag: 'Workflows', work: 'shipping a multiplayer B2B onboarding flow', evidence: 'Prototyped product workflows and ran user tests.' }
    ]
  },
  gtm: {
    label: 'Founding AE',
    cmd: 'alden search "Founding AE" --skills "B2B SaaS, Mid-market"',
    criteria: 'Early-stage GTM · Mid-market deals · Recruiting SaaS',
    teamPitch: 'We are scaling founder-led sales into a repeatable mid-market motion.',
    profiles: [
      { name: 'Clara Brooks', avatar: 'media/1604ba6bc6141e.webp', tag: '0-to-1 SaaS', work: 'closing HR tech deals from scratch', evidence: 'First AE at a Series A SaaS; closed mid-market accounts.' },
      { name: 'Devon Park', avatar: 'media/d2c8666049b7be.webp', tag: 'Outbound', work: 'building an outbound playbook for talent teams', evidence: 'Closed recruiting teams via warm intros and outbound.' }
    ]
  }
};

const times = ['Tue, 10:00 AM', 'Wed, 2:00 PM', 'Thu, 4:00 PM'];
const nextLabels = ['Find candidates →', 'Draft outreach →', 'Approve draft →', 'Start over →'];

const initial = (role = 'backend') => ({
  role,
  step: 0,
  person: 0,
  time: 0,
  draft: null,
  approved: false
});

let state = initial();

function render() {
  const r = roles[state.role];
  const cand = r.profiles[state.person];
  const first = cand.name.split(' ')[0];
  const defaultDraft = 'Hi ' + first + ', your work ' + cand.work + ' caught my eye. ' + r.teamPitch + ' Would you be open to a 20-minute chat next week?';

  promptCmd.textContent = r.cmd;
  stepBadge.textContent = 'Step ' + (state.step + 1) + ' / 4';
  roleTabs.forEach(t => t.setAttribute('aria-selected', t.dataset.role === state.role ? 'true' : 'false'));
  chips.forEach((c, i) => c.setAttribute('aria-pressed', i === state.step ? 'true' : 'false'));

  const blocks = [];

  blocks.push(
    '<div class="term-step">' +
    '<div class="term-tool"><span class="term-dot done"></span><span>Brief · ' + r.label + '</span></div>' +
    '<div class="term-sub"><span>' + r.criteria + '</span></div>' +
    '</div>'
  );

  if (state.step >= 1) {
    const cardsHtml = r.profiles.map((p, i) =>
      '<button type="button" class="term-cand ' + (i === state.person ? 'selected' : '') + '" data-person="' + i + '">' +
      '<img src="' + p.avatar + '" alt="">' +
      '<span class="term-cand-info">' +
      '<span class="term-cand-top"><b>' + p.name + '</b><span>' + p.tag + '</span></span>' +
      '<p>' + p.evidence + '</p>' +
      '</span>' +
      '</button>'
    ).join('');

    blocks.push(
      '<div class="term-step">' +
      '<div class="term-tool"><span class="term-dot ' + (state.step > 1 ? 'done' : '') + '"></span><span>Shortlist · Select a candidate</span></div>' +
      '<div class="term-sub"><div class="term-cards">' + cardsHtml + '</div></div>' +
      '</div>'
    );
  }

  if (state.step >= 2) {
    blocks.push(
      '<div class="term-step">' +
      '<div class="term-tool"><span class="term-dot ' + (state.step > 2 ? 'done' : '') + '"></span><span>Outreach draft · ' + cand.name + '</span></div>' +
      '<div class="term-sub">' +
      '<div class="term-draft-box">' +
      '<div class="term-draft-meta"><span>Editable message</span><span>' + (state.approved ? 'Approved' : 'Needs approval') + '</span></div>' +
      '<textarea id="draft-input" aria-label="Outreach message" maxlength="500"></textarea>' +
      '</div>' +
      '</div>' +
      '</div>'
    );
  }

  if (state.step >= 3) {
    const slotsHtml = times.map((t, i) =>
      '<button type="button" class="term-slot" data-time="' + i + '" aria-pressed="' + (i === state.time ? 'true' : 'false') + '">' + t + '</button>'
    ).join('');

    blocks.push(
      '<div class="term-step">' +
      '<div class="term-tool"><span class="term-dot done"></span><span>Schedule · ' + cand.name + '</span></div>' +
      '<div class="term-sub">' +
      '<span><strong>' + first + ':</strong> "I\'d love to learn more. Any of these times work for me."</span>' +
      '<div class="term-slots">' + slotsHtml + '</div>' +
      '<span>Selected time: ' + times[state.time] + '</span>' +
      '</div>' +
      '</div>'
    );
  }

  stream.innerHTML = blocks.join('');
  nextBtn.disabled = false;
  nextBtn.textContent = nextLabels[state.step];

  stream.querySelectorAll('.term-cand').forEach(btn => {
    btn.onclick = () => {
      const i = Number(btn.dataset.person);
      if (i !== state.person) {
        state.person = i;
        state.draft = null;
        state.approved = false;
        render();
      }
    };
  });

  const draftInput = stream.querySelector('#draft-input');
  if (draftInput) {
    draftInput.value = state.draft ?? defaultDraft;
    nextBtn.disabled = !draftInput.value.trim();
    draftInput.oninput = () => {
      state.draft = draftInput.value;
      state.approved = false;
      nextBtn.disabled = !draftInput.value.trim();
    };
  }

  stream.querySelectorAll('.term-slot').forEach(btn => {
    btn.onclick = () => {
      state.time = Number(btn.dataset.time);
      render();
    };
  });
}

nextBtn.onclick = () => {
  if (state.step === 2) state.approved = true;
  state.step = state.step >= 3 ? 0 : state.step + 1;
  render();
};

chips.forEach(chip => {
  chip.onclick = () => {
    state.step = Number(chip.dataset.step);
    render();
  };
});

roleTabs.forEach(tab => {
  tab.onclick = () => {
    const r = tab.dataset.role;
    if (r && r !== state.role) {
      state = initial(r);
      render();
    }
  };
});

document.addEventListener('keydown', e => {
  if (e.altKey && e.key.toLowerCase() === 'm') location.href = 'directory.html';
});

render();

// MiroFish-style multi-agent network canvas + synchronized execution log
const swarmLog = document.querySelector('#swarm-log');
const swarmLabel = document.querySelector('#swarm-active-label');
const swarmCanvas = document.querySelector('#swarm-canvas');

if (swarmLog && swarmCanvas) {
  const swarmAgents = [
    { name: 'Sourcing Agent', status: 'Scanning', detail: 'Filtering Python & PostgreSQL engineers across Series A–B teams.' },
    { name: 'Verifier Agent', status: 'Checking', detail: 'Inspecting public commits, architecture posts, and shipped work.' },
    { name: 'Referrals Agent', status: 'Mapping', detail: 'Finding past teammates who can vouch for shortlisted candidates.' },
    { name: 'Outreach Agent', status: 'Drafting', detail: 'Writing a concise intro grounded in each candidate’s actual projects.' },
    { name: 'Scheduler Agent', status: 'Booking', detail: 'Offering open calendar slots and syncing confirmed calls to ATS.' }
  ];

  let activeAgent = 0;

  function renderSwarmLog() {
    swarmLabel.textContent = swarmAgents[activeAgent].name;
    swarmLog.innerHTML = swarmAgents.map((a, i) =>
      '<div class="swarm-line ' + (i === activeAgent ? 'is-active' : '') + '" data-agent="' + i + '">' +
      '<div class="swarm-line-top"><span>' + a.name + '</span><span>' + (i === activeAgent ? a.status + '…' : 'Ready') + '</span></div>' +
      '<span>' + a.detail + '</span>' +
      '</div>'
    ).join('');
    swarmLog.querySelectorAll('.swarm-line').forEach(el => {
      el.onclick = () => {
        activeAgent = Number(el.dataset.agent);
        renderSwarmLog();
      };
    });
  }

  renderSwarmLog();

  function renderSwarmLog() {
    swarmLabel.textContent = swarmAgents[activeAgent].name;
    swarmLog.innerHTML = swarmAgents.map((a, i) =>
      '<div class="swarm-line ' + (i === activeAgent ? 'is-active' : '') + '" data-agent="' + i + '">' +
      '<div class="swarm-line-top"><span>' + a.name + '</span><span>' + (i === activeAgent ? a.status + '…' : 'Ready') + '</span></div>' +
      '<span>' + a.detail + '</span>' +
      '</div>'
    ).join('');
    swarmLog.querySelectorAll('.swarm-line').forEach(el => {
      el.onclick = () => {
        activeAgent = Number(el.dataset.agent);
        renderSwarmLog();
      };
    });
  }

  renderSwarmLog();
  setInterval(() => {
    activeAgent = (activeAgent + 1) % swarmAgents.length;
    renderSwarmLog();
  }, 2400);

  // Canvas force-style knowledge/agent network
  const ctx = swarmCanvas.getContext('2d');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const palette = ['#1b9a67', '#134e6f', '#e07a22', '#6b3fa0', '#d64545', '#0f8b8d'];

  // Nodes: 0 = Alden core, 1..5 = 5 specialized agent hubs, 6+ = satellite entity nodes
  const nodes = [
    { id: 0, label: 'Alden Core', x: 0.50, y: 0.50, r: 9, color: '#0a2119', cluster: -1 },
    { id: 1, label: 'Sourcing', x: 0.24, y: 0.27, r: 7.5, color: palette[0], cluster: 0 },
    { id: 2, label: 'Verifier', x: 0.74, y: 0.25, r: 7.5, color: palette[1], cluster: 1 },
    { id: 3, label: 'Referrals', x: 0.22, y: 0.72, r: 7.5, color: palette[2], cluster: 2 },
    { id: 4, label: 'Outreach', x: 0.77, y: 0.71, r: 7.5, color: palette[3], cluster: 3 },
    { id: 5, label: 'Scheduler', x: 0.50, y: 0.84, r: 7.5, color: palette[4], cluster: 4 },
    // Sourcing satellites
    { id: 6, label: 'Python APIs', x: 0.11, y: 0.15, r: 5, color: palette[0], cluster: 0 },
    { id: 7, label: 'PostgreSQL', x: 0.36, y: 0.12, r: 5, color: palette[5], cluster: 0 },
    { id: 8, label: 'Series A–B', x: 0.09, y: 0.36, r: 5, color: palette[1], cluster: 0 },
    { id: 9, label: 'Remote Eng', x: 0.33, y: 0.39, r: 4.5, color: palette[0], cluster: 0 },
    // Verifier satellites
    { id: 10, label: 'GitHub PRs', x: 0.62, y: 0.11, r: 5, color: palette[1], cluster: 1 },
    { id: 11, label: 'Shipped Work', x: 0.88, y: 0.16, r: 5, color: palette[0], cluster: 1 },
    { id: 12, label: 'Architecture', x: 0.90, y: 0.36, r: 5, color: palette[5], cluster: 1 },
    { id: 13, label: 'Velocity', x: 0.66, y: 0.38, r: 4.5, color: palette[2], cluster: 1 },
    // Referrals satellites
    { id: 14, label: 'Team Overlap', x: 0.09, y: 0.60, r: 5, color: palette[2], cluster: 2 },
    { id: 15, label: 'Alumni', x: 0.11, y: 0.86, r: 5, color: palette[4], cluster: 2 },
    { id: 16, label: 'Maya Chen', x: 0.33, y: 0.62, r: 5.5, color: palette[0], cluster: 2 },
    { id: 17, label: 'Sam Reed', x: 0.34, y: 0.84, r: 5, color: palette[1], cluster: 2 },
    // Outreach satellites
    { id: 18, label: 'Tone Match', x: 0.66, y: 0.59, r: 4.5, color: palette[3], cluster: 3 },
    { id: 19, label: 'Draft Intro', x: 0.89, y: 0.57, r: 5, color: palette[3], cluster: 3 },
    { id: 20, label: 'Follow-ups', x: 0.90, y: 0.82, r: 5, color: palette[2], cluster: 3 },
    { id: 21, label: 'Approval Gate', x: 0.68, y: 0.86, r: 5, color: palette[0], cluster: 3 },
    // Scheduler satellites
    { id: 22, label: 'Calendar', x: 0.39, y: 0.92, r: 4.5, color: palette[4], cluster: 4 },
    { id: 23, label: 'Time Slots', x: 0.50, y: 0.67, r: 4.5, color: palette[5], cluster: 4 },
    { id: 24, label: 'ATS Sync', x: 0.60, y: 0.92, r: 5, color: palette[1], cluster: 4 }
  ].map((n, idx) => ({ ...n, phase: idx * 0.7, speed: 0.0008 + (idx % 4) * 0.00025 }));

  const edges = [
    [0, 1, 'ROUTES'], [0, 2, 'CHECKS'], [0, 3, 'MAPS'], [0, 4, 'DRAFTS'], [0, 5, 'BOOKS'],
    [1, 6, 'FILTERS'], [1, 7, 'INDEXES'], [1, 8, 'SCOPES'], [1, 9, 'MATCHES'],
    [2, 10, 'READS'], [2, 11, 'VERIFIES'], [2, 12, 'REVIEWS'], [2, 13, 'SCORES'],
    [3, 14, 'LINKS'], [3, 15, 'OVERLAPS'], [3, 16, 'VOUCHES'], [3, 17, 'KNOWS'],
    [4, 18, 'TUNES'], [4, 19, 'WRITES'], [4, 20, 'SEQUENCES'], [4, 21, 'WAITS'],
    [5, 22, 'SYNCS'], [5, 23, 'OFFERS'], [5, 24, 'LOGS'],
    [1, 2, 'FEEDS'], [2, 16, 'CONFIRMS'], [3, 4, 'CONTEXT'], [4, 5, 'HANDOFF'], [9, 16, 'CANDIDATE']
  ];

  function resizeCanvas() {
    const rect = swarmCanvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    swarmCanvas.width = Math.max(300, Math.floor(rect.width * dpr));
    swarmCanvas.height = Math.max(320, Math.floor(rect.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  resizeCanvas();
  window.addEventListener('resize', resizeCanvas);

  let t = 0;
  function drawFrame() {
    const rect = swarmCanvas.getBoundingClientRect();
    const w = rect.width || 460;
    const h = rect.height || 380;
    ctx.clearRect(0, 0, w, h);

    const pos = nodes.map(n => {
      const dx = reducedMotion ? 0 : Math.sin(t * n.speed + n.phase) * 7;
      const dy = reducedMotion ? 0 : Math.cos(t * n.speed * 1.1 + n.phase) * 6;
      return { ...n, px: n.x * w + dx, py: n.y * h + dy };
    });

    // Draw edges + relationship labels
    edges.forEach(([aIdx, bIdx, rel], idx) => {
      const a = pos[aIdx];
      const b = pos[bIdx];
      const isHot = a.cluster === activeAgent || b.cluster === activeAgent;

      ctx.beginPath();
      ctx.moveTo(a.px, a.py);
      ctx.lineTo(b.px, b.py);
      ctx.strokeStyle = isHot ? 'rgba(37, 139, 102, 0.55)' : 'rgba(10, 33, 25, 0.14)';
      ctx.lineWidth = isHot ? 1.4 : 0.9;
      ctx.stroke();

      // Tiny edge label
      const mx = (a.px + b.px) / 2;
      const my = (a.py + b.py) / 2;
      ctx.font = '500 7.5px monospace';
      ctx.fillStyle = isHot ? 'rgba(21, 92, 63, 0.85)' : 'rgba(75, 94, 86, 0.52)';
      ctx.textAlign = 'center';
      ctx.fillText(rel, mx, my - 2);

      // Animated signal pulse along active edges
      if (isHot && !reducedMotion) {
        const p = ((t * 0.0009 + idx * 0.17) % 1);
        const sx = a.px + (b.px - a.px) * p;
        const sy = a.py + (b.py - a.py) * p;
        ctx.beginPath();
        ctx.arc(sx, sy, 2.4, 0, Math.PI * 2);
        ctx.fillStyle = '#18a96b';
        ctx.fill();
      }
    });

    // Draw nodes + labels
    pos.forEach(n => {
      const isHot = n.cluster === activeAgent || n.id === 0;
      if (isHot) {
        ctx.beginPath();
        ctx.arc(n.px, n.py, n.r + 4.5, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(122, 250, 178, 0.28)';
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(n.px, n.py, n.r, 0, Math.PI * 2);
      ctx.fillStyle = n.color;
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#ffffff';
      ctx.stroke();

      ctx.font = (n.id <= 5 ? '600 10.5px' : '500 9.5px') + ' Euclid, Arial, sans-serif';
      ctx.fillStyle = isHot ? '#0a2119' : '#4b5e56';
      ctx.textAlign = 'left';
      ctx.fillText(n.label, n.px + n.r + 5, n.py + 3.5);
    });

    if (!reducedMotion) {
      t += 16;
      requestAnimationFrame(drawFrame);
    }
  }

  requestAnimationFrame(drawFrame);
}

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
      {name:'Maya Chen', avatar:'media/22c4e1cf1d58fd.webp', tag:'PostgreSQL', work:'migrating a payments API to Python', evidence:'Built Python APIs and tuned PostgreSQL queries.'},
      {name:'Sam Reed', avatar:'media/2bbe48a500d0ff.webp', tag:'Kafka', work:'building an event platform with Python', evidence:'Built Python services and managed Kafka streams.'}
    ]
  },
  design: {
    label: 'Product Designer',
    cmd: 'alden search "Product Designer" --skills "Design systems, 0-to-1"',
    criteria: 'Product UX · Design systems · Startup experience',
    teamPitch: 'Our design team is rethinking how recruiters review candidate profiles.',
    profiles: [
      {name:'Elena Vance', avatar:'media/05e97362f371b2.webp', tag:'Design systems', work:'redesigning a developer analytics workspace', evidence:'Led 0-to-1 design systems and complex workflow UX.'},
      {name:'Tariq Malik', avatar:'media/0b1665d34de414.webp', tag:'Workflows', work:'shipping a multiplayer B2B onboarding flow', evidence:'Prototyped product workflows and ran user tests.'}
    ]
  },
  gtm: {
    label: 'Founding AE',
    cmd: 'alden search "Founding AE" --skills "B2B SaaS, Mid-market"',
    criteria: 'Early-stage GTM · Mid-market deals · Recruiting SaaS',
    teamPitch: 'We are scaling founder-led sales into a repeatable mid-market motion.',
    profiles: [
      {name:'Clara Brooks', avatar:'media/1604ba6bc6141e.webp', tag:'0-to-1 SaaS', work:'closing HR tech deals from scratch', evidence:'First AE at a Series A SaaS; closed mid-market accounts.'},
      {name:'Devon Park', avatar:'media/d2c8666049b7be.webp', tag:'Outbound', work:'building an outbound playbook for talent teams', evidence:'Closed recruiting teams via warm intros and outbound.'}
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
          '<span><strong>' + first + ':</strong> “I’d love to learn more. Any of these times work for me.”</span>' +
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

const recruitingMenu = document.querySelector('header nav details');
document.addEventListener('click', e => {
  if (!recruitingMenu.contains(e.target)) recruitingMenu.open = false;
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && recruitingMenu.open) {
    recruitingMenu.open = false;
    recruitingMenu.querySelector('summary').focus();
  }
});

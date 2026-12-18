const roles = {
  backend: {
    label: 'Backend Engineer',
    criteria: 'Remote · Python APIs · PostgreSQL',
    teamPitch: 'Our backend team is redesigning its data pipeline.',
    profiles: [
      {name:'Maya Chen', avatar:'media/22c4e1cf1d58fd.webp', tag:'PostgreSQL', work:'migrating a payments API to Python', evidence:'Built Python APIs and tuned PostgreSQL queries.'},
      {name:'Sam Reed', avatar:'media/2bbe48a500d0ff.webp', tag:'Kafka', work:'building an event platform with Python', evidence:'Built Python services and managed Kafka streams.'}
    ]
  },
  design: {
    label: 'Product Designer',
    criteria: 'Product UX · Design systems · Startup experience',
    teamPitch: 'Our design team is rethinking how recruiters review candidate profiles.',
    profiles: [
      {name:'Elena Vance', avatar:'media/05e97362f371b2.webp', tag:'Design systems', work:'redesigning a developer analytics workspace', evidence:'Led 0-to-1 design systems and complex workflow UX.'},
      {name:'Tariq Malik', avatar:'media/0b1665d34de414.webp', tag:'Workflows', work:'shipping a multiplayer B2B onboarding flow', evidence:'Prototyped product workflows and ran user tests.'}
    ]
  },
  gtm: {
    label: 'Founding AE',
    criteria: 'Early-stage GTM · Mid-market deals · Recruiting SaaS',
    teamPitch: 'We’re hiring our first account executive to take over sales from the founders.',
    profiles: [
      {name:'Clara Brooks', avatar:'media/1604ba6bc6141e.webp', tag:'0-to-1 SaaS', work:'closing HR tech deals from scratch', evidence:'First AE at a Series A SaaS; closed mid-market accounts.'},
      {name:'Devon Park', avatar:'media/d2c8666049b7be.webp', tag:'Outbound', work:'building an outbound playbook for talent teams', evidence:'Closed recruiting teams via warm intros and outbound.'}
    ]
  }
};

const times = ['Tue, 10:00 AM', 'Wed, 2:00 PM', 'Thu, 4:00 PM'];

const scene = document.querySelector('#scene');
const next = document.querySelector('#next');
const role = document.querySelector('#role');
const steps = [...document.querySelectorAll('[data-step]')];
const reset = () => ({step:0, person:0, time:0, draft:null});
let state = reset();

function render() {
  const r = roles[role.value];
  const candidate = r.profiles[state.person];
  const first = candidate.name.split(' ')[0];
  steps.forEach((el,i) => el.setAttribute('aria-pressed', String(i === state.step)));
  next.textContent = ['Find candidates →','Draft outreach →','Approve draft →','Start over ↺'][state.step];
  next.disabled = false;
  switch (state.step) {
    case 0:
      scene.innerHTML = `<h3>${r.label}</h3><p>${r.teamPitch}</p>
        <ul>${r.criteria.split(' · ').map(skill => '<li>'+skill+'</li>').join('')}</ul>`;
      break;
    case 1:
      scene.innerHTML = '<h3>Choose a candidate</h3>' + r.profiles.map((p,i) =>
        `<button class="person" data-person="${i}" aria-pressed="${i===state.person}">
          <img src="${p.avatar}" alt=""><span><strong>${p.name}</strong>${p.evidence}</span>
        </button>`).join('');
      break;
    case 2: {
      scene.innerHTML = `<h3><label for="draft">Message to ${candidate.name}</label></h3><textarea id="draft" rows="5"></textarea>`;
      const draft = scene.querySelector('textarea');
      draft.value = state.draft ?? `Hi ${first}, your work ${candidate.work} caught my eye. ${r.teamPitch} Would you be open to a 20-minute chat next week?`;
      next.disabled = !draft.value.trim();
      draft.oninput = () => {
        state.draft = draft.value;
        next.disabled = !draft.value.trim();
      };
      break;
    }
    case 3:
      scene.innerHTML = `<h3>Schedule with ${first}</h3><p>“I’d love to learn more. Any of these times work for me.”</p>
        <div class="slots">${times.map((time,i)=>`<button data-time="${i}" aria-pressed="${i===state.time}">${time}</button>`).join('')}</div>
        <p>Selected time: ${times[state.time]}</p>`;
  }
}
scene.onclick = event => {
  const button = event.target.closest('button');
  if (!button) return;
  const person = button.dataset.person !== undefined;
  const key = person ? 'person' : 'time';
  const value = Number(button.dataset[key]);
  if (state[key] === value) return;
  if (person) Object.assign(state,{draft:null,time:0});
  state[key] = value;
  render();
  scene.querySelector('[data-'+key+'][aria-pressed="true"]').focus({preventScroll:true});
};
next.onclick = () => {
  if (state.step === 3) state = reset();
  else state.step++;
  render();
};
steps.forEach((button,i) => button.onclick = () => { state.step=i; render(); });
role.onchange = () => { state=reset(); render(); };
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

const stages = [...document.querySelectorAll('#stages a')];
const panel = document.querySelector('#panel');
const next = document.querySelector('#next');
const profiles = [
  {name:'Maya Chen', work:'migrating a payments API to Python', evidence:'Built Python APIs and tuned PostgreSQL queries.', skill:'PostgreSQL'},
  {name:'Sam Reed', work:'building an event platform with Python', evidence:'Built Python services and managed Kafka streams.', skill:'Kafka'}
];
const times = ['Tuesday, 10 am', 'Wednesday, 2 pm', 'Thursday, 4 pm'];
const initial = () => ({skill:'PostgreSQL', person:0, time:0, draft:null, approved:false});
let state = initial();
const choices = (key, items, selected) => items.map((item,i) =>
  '<label><input type="radio" name="'+key+'" value="'+i+'" '+(i===selected?'checked':'')+'><span>'+item+'</span></label>').join('');

function render(){
  const step = Math.max(0, stages.findIndex(a => a.hash === location.hash));
  stages.forEach((a,i) => a.setAttribute('aria-current', i===step?'step':'false'));
  const candidate = profiles[state.person];
  const first = candidate.name.split(' ')[0];
  const preferred = profiles.findIndex(p=>p.skill===state.skill);
  const draft = 'Hi '+first+', your work '+candidate.work+' caught my eye. Our backend team is redesigning its data pipeline. Would you be open to a 20 minute conversation next week?';
  const screens = [
    ['Set the hiring brief','We need a remote engineer who builds Python APIs. Which additional skill should Alden prioritize?',
      choices('skill',profiles.map(p=>p.skill),preferred),'Find candidates'],
    ['Review the shortlist','Choose a candidate for outreach. Alden shows the evidence behind each match.',
      choices('person',profiles.map(p=>'<b>'+p.name+'</b>'+(p.skill===state.skill?' <em>Matches priority</em>':'')+'<br>'+p.evidence),state.person),'Draft outreach'],
    ['Review the message','Edit the draft for '+candidate.name+' before approving it in this demo.',
      '<textarea aria-label="Outreach message" maxlength="700"></textarea>','Approve draft'],
    ['Choose an interview time',(state.approved?'Draft approved. ':'')+'Sample reply from '+first+' “I’d love to learn more. I’m free at any of these times.”',
      choices('time',times,state.time),'Preview interview'],
    ['Refine the next search','Interview preview for '+candidate.name+' · '+times[state.time]+'. Which skill should carry more weight in the next shortlist?',
      choices('skill',profiles.map(p=>p.skill),preferred),'Apply and view shortlist']
  ];
  const [title, copy, body, action] = screens[step];
  panel.innerHTML = '<h2>'+title+'</h2><p>'+copy+'</p>'+body;
  next.disabled = false;
  if(step===2){
    const input = panel.querySelector('textarea');
    input.value = state.draft ?? draft;
    next.disabled = !input.value.trim();
    input.oninput = () => {
      state.draft = input.value;
      state.approved = false;
      next.disabled = !input.value.trim();
    };
  }
  next.textContent = action+' →';
  next.onclick = () => {
    if(step===2) state.approved = true;
    location.hash = stages[step===4?1:step+1].hash;
  };
}
panel.onchange = ({target}) => {
  if(target.type!=='radio') return;
  const i = Number(target.value);
  if(target.name==='time') state.time=i;
  else {
    if(target.name==='skill') state.skill=profiles[i].skill;
    if(state.person!==i) Object.assign(state,{person:i,draft:null,approved:false,time:0});
  }
};
document.querySelector('#reset').onclick = () => {
  state=initial();
  location.hash=stages[0].hash;
  render();
};
window.addEventListener('hashchange',render);
document.addEventListener('keydown',e=>{if(e.altKey && e.key.toLowerCase()==='m') location.href='directory.html'});
render();

const recruitingMenu = document.querySelector('header nav details');
document.addEventListener('click',e=>{if(!recruitingMenu.contains(e.target))recruitingMenu.open=false});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&recruitingMenu.open){recruitingMenu.open=false;recruitingMenu.querySelector('summary').focus()}});

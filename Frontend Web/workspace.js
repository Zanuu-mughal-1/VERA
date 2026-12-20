(()=>{
'use strict'
if(new URLSearchParams(location.search).get('demo')!=='1')return
const $=s=>document.querySelector(s),all=s=>[...document.querySelectorAll(s)]
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;")
const ic=(k,n=18)=>`<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${veraIcons[k]}</svg>`
const link=(to,text,cls='')=>`<a href="#${to}" class="${cls}">${text}</a>`
const btn=(a,t,cls='btn')=>`<button type="button" data-act="${a}" class="${cls}">${t}</button>`
const iconBtn=(a,i,t)=>`<button type="button" data-act="${a}" class="icon" title="${t}" aria-label="${t}">${ic(i)}</button>`
const pill=t=>`<span class="pill s${['Open','Interview','Offer','Screening','Hired'].indexOf(t)}">${esc(t)}</span>`
const empty=t=>`<p class="empty">${t}</p>`
const uid=()=>crypto.randomUUID(),today=(offset=0)=>{let d=new Date();d.setDate(d.getDate()+offset);return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-')}
const fmt=(d,weekday=false)=>new Date(d+'T12:00').toLocaleDateString('en-US',{month:'short',day:'numeric',weekday:weekday?'short':undefined})
const stages=['Applied','Screening','Interview','Offer','Hired'], statuses=['Draft','Open','Closed']
const teams=['Design','Engineering','Marketing','Operations','Other'],symbols=['PenTool','CodeXml','Megaphone','Layers','BriefcaseBusiness']
const key='vera.phase1.v1'
function seed(){
 const jobs=['Product Designer','Frontend Engineer','Growth Marketing Lead','Product Manager','Backend Engineer','UX Researcher'].map((title,i)=>({
 id:'j'+i,title,team:teams[[0,1,2,3,1,0][i]],location:['Remote','Lahore','Remote','London','Remote','New York'][i],status:i===5?'Draft':'Open',type:'Full time',date:today(-35+i),description:'Join the '+['design','engineering','marketing','product','engineering','research'][i]+' team as a '+title+'. Own projects from discovery through delivery and share outcomes with the team.',published:i<3
 }))
 const people=[],names='Sam Noor Alex Jamie Aisha Ali Elena Maya Noah Omar Hana Kai Daniel Zoe Leah James Aria Oscar Sofia Mia Leo Ella Lina Ben Priya Anya Rohan Zara Adam Oliver Sarah Ryan Amir Taylor Lucas Lily Hassan Arjun Lara Jacob Ruby Felix'.split(' '),last='Lee Ali Kim Shah Wilson Ahmed Grant Cooper Khan Patel Chang Tan Reed Aziz Blake Malik Wood Clark Cole Davis Fox Park'.split(' ')
 const skills=['Figma, Prototyping, User research','React, TypeScript, CSS','SEO, Analytics, Copywriting','Roadmaps, Strategy, Research','Python, SQL, Docker']
 ;[7,4,9,6,12,8,10,5,8,13,9,14,11,16,8,6,10,7,9,11,6,8,14,9,7,12,10,5,13,8].forEach((count,day)=>{
 for(let k=0;k<count;k++){
 let i=people.length,j=i<3?0:(i*7+day)%5,name=names[i%names.length]+' '+last[(i+Math.floor(i/names.length)*5)%last.length],date=today(-day)
 people.push({id:'p'+i,name,job:jobs[j].id,skills:skills[j],stage:stages[i<3?i:i%29===0?4:i%11===0?3:i%5===0?2:i%3===0?1:0],source:['Careers page','Direct application','Talent pool','Careers page','Sourcing','Direct application','Sourcing'][i%7],email:name.toLowerCase().replace(' ','.')+'@example.com',date,pool:i%8===0?'Future hires':'',history:[{date,text:'Application received'}]})
 }})
 return {jobs,people,profile:{name:'Zain',company:'VERA',workspace:'Hiring team',role:'Recruiter',color:'#175943'},pools:['Future hires'],templates:[{title:'Product Designer',description:'Design accessible interfaces, prototype user journeys and test solutions with customers.'}],events:['09:30','11:00','14:30','16:00'].map((time,i)=>({id:uid(),time,date:today(),person:'p'+[1,2,5,10][i],title:['Recruiter screen','Portfolio review','Team interview','Technical interview'][i]})),tasks:['Review new applications','Prepare interview scorecards','Finalize the UX Researcher brief'].map(title=>({id:uid(),title,date:today()})),log:[{text:'Noor Ali moved to Screening',date:today(),to:'person/p1'},{text:'Alex Kim moved to Interview',date:today(),to:'person/p2'},{text:'Product Designer opened',date:today(-1),to:'job/j0'}]}
}
let db
try{db=JSON.parse(localStorage.getItem(key))}catch{}
db??=seed()
const modal=$('#modal'),shell=$('#shell')
let timer,route,id,tab,range=14,month=new Date(),selected=new Set()
function toast(t){$('#notice').textContent=t;$('#notice').hidden=false;clearTimeout(timer);timer=setTimeout(()=>$('#notice').hidden=true,3500)}
function save(text,to){
 if(text)db.log.unshift({date:today(),text,to,by:db.profile.name})
 try{localStorage.setItem(key,JSON.stringify(db))}catch{toast('Storage unavailable. Changes will last only in this tab.')}
}
const job=k=>db.jobs.find(x=>x.id===k),person=k=>db.people.find(x=>x.id===k)
const active=()=>db.people.filter(x=>!x.archived),forJob=k=>active().filter(p=>p.job===k)
const initials=s=>esc(s.trim().split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase())
const avatar=s=>`<span class="avatar c${s.charCodeAt(0)%5}">${initials(s)}</span>`
const tile=j=>`<span class="tile c${teams.indexOf(j.team)}">${ic(symbols[teams.indexOf(j.team)])}</span>`
const title=(t,sub='',actions='')=>`<div class="heading"><div><h1>${t}</h1>${sub?`<p>${sub}</p>`:''}</div><div class="actions">${actions}</div></div>`
const panel=(t,body,action='',cls='')=>`<section class="panel ${cls}"><div class="panelhead"><h2>${t}</h2>${action}</div>${body}</section>`
const see=(to,t='View all')=>link(to,t+ic('ArrowRight',15),'see')
const row=(to,t,s,icon='ChevronRight')=>link(to,`<div><strong>${esc(t)}</strong><small>${esc(s)}</small></div>${ic(icon,16)}`,'row')
const nav=[['alden','Sparkles','Alden'],['assistant','MessageSquare','Assistant'],['knowledge','FileText','Knowledge base'],['referrals','UserPlus','Referrals'],['offers','BriefcaseBusiness','Offers'],['team','Users','Team'],['settings','Settings','Settings'],['calls','Video','Calls'],['sourcing','Search','Sourcing'],['review','Mail','Application Review'],['outreach','Send','Outreach'],['screening','Phone','Screening'],['interviews','CalendarDays','Interviews'],['reports','ChartColumn','Reports'],['home','House','Overview'],['jobs','BriefcaseBusiness','Jobs'],['candidates','Users','Candidates'],['templates','LayoutTemplate','Job templates']]
const hiring=createHiring({ic,link,iconBtn,popup,toast,modal})
const calls=createCalls({ic,link,btn,esc,popup,toast,modal,iconBtn})
function layout(body){
 const prof=db.profile,unread=db.operations?.settings.badges===false?0:db.log.filter(x=>!x.read).length
 let section=['job','edit','new','draft'].includes(route)?'jobs':['person','compare','archive','shortlist','add','upload'].includes(route)?'candidates':route
 return `${calls.sidebar(section,prof,db.operations?.settings.plan)}${section==='calls'||(section==='reports'&&!id)?body:`<div class="work"><header>${iconBtn('menu','Menu','Open sidebar')}<strong>${esc(prof.workspace)}</strong>${ic('ChevronRight',14)}<span>${nav.find(x=>x[0]===section)?.[2]||'Workspace'}</span><div class="spacer"></div><small class="demo">Local demo</small>${iconBtn('search','Search','Search workspace')}${btn('alerts',ic('Bell')+(unread?'<i></i>':''),'icon bell')}</header><main>${body}</main></div>`}`
}
function jobTable(list){
 return list.length?`<div class="scroll"><table class="jobs"><thead><tr><th>Job title</th><th>Status</th><th>Location</th><th>Candidates</th><th>Pipeline</th><th></th></tr></thead><tbody>${list.map(j=>{
 let a=forJob(j.id)
 return `<tr data-find="${esc(j.title+' '+j.team+' '+j.location)}" data-filter="${j.status}"><td>${link('job/'+j.id,tile(j)+'<div><strong>'+esc(j.title)+'</strong><small>'+esc(j.team)+'</small></div>','flex')}</td><td>${pill(j.status)}</td><td>${esc(j.location)}</td><td>${a.length}</td><td>${link('job/'+j.id+'/pipeline',`<div class="strip" role="img" aria-label="Open pipeline">${stages.map((s,i)=>`<i title="${s} · ${a.filter(p=>p.stage===s).length}" style="flex:${a.filter(p=>p.stage===s).length};background:var(--s${i})"></i>`).join('')}</div>`,'pipeline')}</td><td>${link('job/'+j.id,ic('ChevronRight',16),'icon')}</td></tr>`
 }).join('')}</tbody></table></div>`:empty('No jobs yet.')
}
function schedule(date){
 return db.events.filter(e=>e.date===date&&!['Cancelled','Completed'].includes(e.status)).sort((a,b)=>a.time.localeCompare(b.time)).map((e,i)=>{
 const p=person(e.person)
 return btn('event/'+e.id,`<time>${e.time}</time><div class="event c${i%5}"><strong>${esc(e.title)}</strong><small>${esc(p?.name||'Team meeting')}</small></div>${ic('Video',16)}`,'meeting')
 }).join('')||empty('No meetings scheduled.')
}
function chart(rangeOverride){
 return drawChart(rangeOverride||range)
}
function drawChart(range){
 const dates=Array.from({length:range},(_,i)=>today(i-range+1)),values=dates.map(d=>db.people.filter(p=>p.date===d).length),max=Math.max(4,Math.ceil(Math.max(...values)/4)*4)
 let points=values.map((v,i)=>[i*600/(range-1),160-v/max*160])
 let path=points.map(([x,y],i)=>i?`C${x-300/(range-1)} ${points[i-1][1]},${x-300/(range-1)} ${y},${x} ${y}`:`M0 ${y}`).join(' ')
 return `<div class="charttotal">${values.reduce((a,b)=>a+b,0)} <small>applications</small></div><div class="plot">
 ${[0,1,2,3,4].map(i=>`<div class="gridline" style="top:${i*25}%"><span>${max-i*max/4}</span></div>`).join('')}
 <svg viewBox="0 0 600 160" preserveAspectRatio="none" width="100%" height="100%"><defs><linearGradient id="fill" x2="0" y2="1"><stop stop-color="#37ab7e" stop-opacity=".28"/><stop offset="1" stop-color="#37ab7e" stop-opacity=".01"/></linearGradient></defs><path d="${path} L600 160H0Z" fill="url(#fill)"/><path d="${path}" stroke="#19865e" stroke-width="2.7" vector-effect="non-scaling-stroke" fill="none"/></svg>
 ${dates.map((d,i)=>`<div tabindex="0" class="point" style="left:${i*100/(range-1)}%;top:${100-values[i]*100/max}%"><b>${fmt(d)} · ${values[i]}</b></div>`).join('')}
 </div><div class="axis">${[0,.25,.5,.75,1].map(t=>'<span>'+fmt(dates[Math.round(t*(range-1))])+'</span>').join('')}</div>`
}
function home(){
 let open=db.jobs.filter(j=>j.status==='Open'),people=active(),now=new Date()
 const metrics=[['Open jobs',open,'jobs','BriefcaseBusiness'],['Candidates',people,'candidates','Users'],['In interview',people.filter(x=>x.stage==='Interview'),'candidates/Interview','Video'],['Offers',people.filter(x=>x.stage==='Offer'),'candidates/Offer','FileText']]
 return title('Welcome back, '+esc(db.profile.name.split(' ')[0]),now.toLocaleDateString('en-US',{weekday:'long',month:'long',day:'numeric',year:'numeric'}),link('add',ic('UserPlus',16)+'Add candidate','btn')+link('new',ic('Plus',17)+'Create job','btn primary'))+
 `<div class="metrics">${metrics.map(([name,list,to,icon],i)=>link(to,`<div class="flex"><span class="tile c${i}">${ic(icon)}</span>${name}${ic('ArrowUpRight',15)}</div><strong>${list.length}</strong>`,'metric')).join('')}</div>
 <div class="dash">${panel('Application volume',chart(),`<select aria-label="Chart date range" id="range">${[7,14,30].map(x=>`<option value="${x}" ${range===x?'selected':''}>Last ${x} days</option>`).join('')}</select>`)}
 ${panel("Today's schedule",schedule(today()),iconBtn('event','CalendarPlus','Schedule meeting')+see('calendar','Calendar'),'agenda')}</div>
 ${panel('Open positions',jobTable(open.slice(0,5)),see('jobs','All jobs'))}`
}


const input=(name,label,value='',type='text',req=true)=>`<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" ${req?'required':''} maxlength="200"></label>`
const area=(name,label,value='',req=false)=>`<label>${label}<textarea name="${name}" rows="6" maxlength="12000" ${req?'required':''}>${esc(value)}</textarea></label>`
const options=(items,v)=>items.map(x=>{let [k,t]=Array.isArray(x)?x:[x,x];return `<option value="${esc(k)}" ${v===k?'selected':''}>${esc(t)}</option>`}).join('')
const select=(name,label,items,v)=>`<label>${label}<select name="${name}">${options(items,v)}</select></label>`
const form=(action,fields,label='Save changes',before='')=>`<form data-save="${action}">${fields}<div class="actions">${before}<button class="btn primary">${label}</button></div></form>`
const filters=(label,list=[],v='')=>`<div class="tools"><input type="search" placeholder="Search ${label}" aria-label="Search ${label}" id="find">${list.length?`<select id="filter" aria-label="Filter ${label}">${options([['','All '+label],...list],v)}</select>`:''}<small id="matches"></small></div>`
const tabs=(items,value)=>`<div class="tabs">${items.map(([u,t])=>link(u,t,u===value?'active':'')).join('')}</div>`
function jobs(){
 if(route==='jobs')return title('Jobs','Manage your open roles, drafts and closed positions.',link('draft',ic('Sparkles')+'Draft description','btn')+link('new',ic('Plus')+'Create job','btn primary'))+filters('jobs',statuses)+panel('All positions',jobTable(db.jobs))
 if(route==='templates')return title('Job templates','Reuse a brief when opening a similar role.',btn('template','New template','btn primary'))+`<div class="cards">${db.templates.map((t,i)=>panel(esc(t.title),`<article>${esc(t.description)}</article><div class="actions">${link('new/'+i,'Use template','btn primary')}${btn('template/'+i,'Edit')}</div>`)).join('')}</div>`
 if(route==='careers')return title('Careers page','Preview your local careers page. Publishing to a live site requires a backend.')+`<div class="dash">${panel('Page settings',form('brand',input('company','Company name',db.profile.company)+area('intro','Introduction',db.profile.intro||'Help us build our next chapter.')+input('color','Accent color',db.profile.color,'color'),'Update preview'))}
 <section class="panel"><article style="border-top:6px solid ${db.profile.color}"><h1>${esc(db.profile.company)}</h1><p>${esc(db.profile.intro||'Help us build our next chapter.')}</p><h2>Open roles</h2></article>${db.jobs.filter(j=>j.published&&j.status==='Open').map(j=>row('job/'+j.id,j.title,j.location)).join('')||empty('Publish a job to see it here.')}</section></div>`
 let j=job(id)
 if(route==='job'&&!j||route==='edit'&&!j)return empty('Job unavailable.')
 if(route!=='job'){
 let data=j||db.templates[id]||{}
 return title(j?'Edit job':route==='draft'?'Job description builder':'Create job','Use a template or write your own brief.')+`<section class="panel formpage">${form('job',input('title','Job title',data.title)+`<div class="pair">${select('team','Department',teams,j?.team||db.profile.defaultTeam)}${input('location','Location',j?.location||'Remote')}${select('type','Employment type',['Full time','Part time','Contract','Internship'],j?.type)}${select('status','Status',statuses,j?.status)}</div>`+input('skills','Key skills (optional)',j?.skills,'text',false)+btn('generate',ic('Sparkles',16)+'Generate template draft')+'<small>Local template only. AI generation is not connected.</small>'+area('description','Job description',data.description,true),j?'Save changes':'Create job',link('jobs','Cancel','btn'))}</section>`
 }
 let url='job/'+id,people=forJob(id),view=tab||'details'
 let head=title(esc(j.title),esc([j.team,j.location,j.type].join(' · ')),link('edit/'+id,'Edit job','btn')+btn('publish/'+id,'Publishing','btn primary'))+tabs([['details','Overview'],['pipeline','Pipeline'],['analytics','Analytics']].map(([k,t])=>[url+'/'+k,t]),url+'/'+view)
 if(view==='pipeline')return head+`<div class="board">${(db.operations?.settings.stages||stages).map((s,i)=>`<section data-stage="${s}" style="--accent:var(--s${i})"><h3>${s} · ${people.filter(x=>x.stage===s).length}</h3>${people.filter(x=>x.stage===s).map(p=>`<article draggable="true" data-person="${p.id}">${link('person/'+p.id,avatar(p.name)+esc(p.name),'flex')}<select aria-label="Stage for ${esc(p.name)}" data-move="${p.id}">${options(stages,s)}</select></article>`).join('')||empty('No candidates')}</section>`).join('')}</div>`
 if(view==='analytics')return head+panel(people.length+' active candidates',`<article>${stages.map((s,i)=>{let n=people.filter(x=>x.stage===s).length;return `<p>${s} · ${n}</p><div class="bar"><div style="width:${100*n/(people.length||1)}%;background:var(--s${i})"></div></div>`}).join('')}</article>`)
 return head+panel('Job description','<article>'+esc(j.description)+'</article>',pill(j.status))+panel('Candidates',peopleTable(people),link('add/'+id,'Add candidate','btn'))
}
function peopleTable(list,compare=false){
 return list.length?`<div class="scroll"><table class="people"><thead><tr><th>Candidate</th><th>Position</th><th>Stage</th><th>Applied</th><th></th></tr></thead><tbody>${list.map(p=>`<tr data-find="${esc([p.name,p.email,p.skills,job(p.job)?.title].join(' '))}" data-filter="${p.stage}"><td><div class="flex">${compare?`<input type="checkbox" aria-label="Compare ${esc(p.name)}" data-pick="${p.id}" ${selected.has(p.id)?'checked':''}>`:''}${link('person/'+p.id,avatar(p.name)+'<strong>'+esc(p.name)+'</strong>','flex')}</div></td><td>${link('job/'+p.job,esc(job(p.job)?.title))}</td><td>${pill(p.stage)}</td><td>${fmt(p.date)}</td><td>${iconBtn('star/'+p.id,'CircleCheck',p.short?'Remove from shortlist':'Shortlist candidate').replace('class="icon"',p.short?'class="icon green"':'class="icon"')}</td></tr>`).join('')}</tbody></table></div>`:empty('No candidates in this view.')
}
const jobSelect=v=>select('job','Position',db.jobs.map(j=>[j.id,j.title]),v)
function evidence(text=''){
 return [['Experience',/experience|years?|engineer|designer|developer|manager|analyst/i],['Education',/education|university|college|bachelor|master|degree|phd/i]].map(([label,pattern])=>{
 const matches=text.split(/[.\n]+/).map(x=>x.trim()).filter(x=>pattern.test(x)).slice(0,3)
 return '<h3>'+label+' excerpts</h3>'+esc(matches.map(x=>x.slice(0,220)).join('\n')||'No matching excerpts')
 }).join('')
}
function people(){
 if(route==='pools')return title('Talent pools','Group people for future positions.',btn('pool','Create pool','btn primary'))+panel('Pools',db.pools.map((s,i)=>row('pool/'+i,s,active().filter(p=>p.pool===s).length+' candidates')).join(''))
 if(route==='add'||route==='upload'){
 let upload=route==='upload'
 return title(upload?'Import resumes':'Add candidate',upload?'Choose sample PDF or TXT files, up to 5 MB each. Only extracted text is saved locally.':'Use sample information in this shared browser demo.')+`<section class="panel formpage">${form(route,jobSelect(id)+(upload?'<label>Resume files<input type="file" required multiple accept=".pdf,.txt" name="files"></label><p role="status" id="progress"></p>':input('name','Full name')+input('email','Email address','','email')+input('skills','Skills','','text',false)+area('resume','Resume text')),upload?'Import resumes':'Save candidate',link('candidates','Cancel','btn'))}</section>`
 }
 if(route==='compare')return title('Compare candidates','Compare the information supplied by each candidate.',link('candidates','Back to candidates','btn'))+`<div class="cards">${[...selected].map(person).filter(Boolean).map(p=>panel(esc(p.name),`<article>${pill(p.stage)}<h3>Job</h3>${esc(job(p.job).title)}<h3>Skills</h3>${esc(p.skills||'Not provided')}<h3>Resume</h3>${esc(p.resume||'Not provided')}</article>`,see('person/'+p.id,'Profile'))).join('')||empty('Select two to four candidates in the candidates table.')}</div>`
 if(route==='person'){
 let p=person(id);if(!p)return empty('Candidate unavailable.')
 let base='person/'+id,view=tab||'profile'
 return title(esc(p.name),esc(job(p.job)?.title),(!p.archived&&p.stage!=='Hired'?link('offers/create/'+p.id,'Create offer','btn'):'')+(!p.archived?link('screening/new/'+p.id,'Screen','btn')+link('interviews/new/'+p.id,'Interview','btn'):'')+(p.email&&!p.archived?link('outreach/compose/'+id,'Contact','btn'):'')+btn('editPerson/'+id,'Edit')+btn('archive/'+id,p.archived?'Restore':'Archive')+btn('star/'+id,p.short?'Remove shortlist':'Shortlist','btn primary'))+tabs([['profile','Profile'],['resume','Resume analysis'],['timeline','Timeline']].map(([k,t])=>[base+'/'+k,t]),base+'/'+view)+`<div class="dash">${view==='timeline'?panel('Activity',p.history.map(x=>row(base,x.text,fmt(x.date))).join(''),btn('note/'+id,'Add note')):view==='resume'?panel('Resume analysis','<article><small>Local keyword match · Verify against the original</small><h3>Skills found</h3>'+esc(scan(p.resume||'')||'No recognized skills')+evidence(p.resume)+'<h3>Resume text</h3>'+esc(p.resume||'Add resume text under Edit.')+'</article>'):panel('Candidate details',`<article><small>Email</small>${esc(p.email||'Not provided')}<h3>Skills</h3>${esc(p.skills||'Not provided')}<h3>Position</h3>${link('job/'+p.job,esc(job(p.job)?.title),'see')}<h3>Applied</h3>${fmt(p.date)}</article>`,avatar(p.name))}
 ${panel('Hiring status',form('status/'+p.id,select('stage','Pipeline stage',stages,p.stage)+select('pool','Talent pool',[['','No pool'],...db.pools],p.pool),'Save changes',btn('event//'+id,'Schedule')))}</div>`
 }
 let pool=route==='pool'?db.pools[id]:null
 let list=pool?active().filter(x=>x.pool===pool):route==='archive'?db.people.filter(x=>x.archived):route==='shortlist'?active().filter(x=>x.short):active()
 return title(esc(pool||'Candidates'),list.length+' people',link('upload',ic('Upload',16)+'Import resumes','btn')+link('add',ic('Plus',16)+'Add candidate','btn primary'))+tabs([['candidates','All candidates'],['shortlist','Shortlisted'],['archive','Archived'],['pools','Talent pools']],pool?'pools':route)+filters('candidates',stages,id)+panel('Candidate list',peopleTable(list,true),btn('compare','Compare ('+selected.size+')'))
}


function calendar(){
 const first=new Date(month.getFullYear(),month.getMonth(),1),start=first.getDay()
 return title('Calendar','All meetings use your device’s local time.',btn('event','Schedule meeting','btn primary'))+panel(first.toLocaleString('en-US',{month:'long',year:'numeric'}),`<div class="scroll"><div class="month">${['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].map(s=>'<small>'+s+'</small>').join('')}${Array.from({length:42},(_,i)=>{
 const d=new Date(first.getFullYear(),first.getMonth(),i-start+1,12),key=new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,10)
 return `<div class="${d.getMonth()!==first.getMonth()?'muted':''}">${btn('event///'+key,d.getDate(),key===today()?'today':'day')}${db.events.filter(x=>x.date===key&&x.status!=='Cancelled').sort((a,b)=>a.time.localeCompare(b.time)).map(e=>btn('event/'+e.id,esc(e.time+' '+e.title),'slot')).join('')}</div>`
 }).join('')}</div></div>`,iconBtn('prev','ChevronLeft','Previous month')+btn('today','Today')+iconBtn('next','ChevronRight','Next month'))
}
function activity(){
 if(route==='tasks')return title('My tasks','Track actions and due dates.',btn('task','Add task','btn primary'))+panel('Task list',db.tasks.map(t=>`<div class="row"><label class="flex"><input type="checkbox" data-task="${t.id}" ${t.done?'checked':''}><span>${esc(t.title)}</span></label><small>${fmt(t.date)}</small>${iconBtn('removeTask/'+t.id,'Trash2','Remove task')}</div>`).join('')||empty('All caught up.'))
 return title('Activity','Recent changes to your workspace.')+panel('Activity feed',db.log.map(x=>row(x.to||'home',x.text,fmt(x.date))).join(''))
}
const steps=['Your profile','Company details','Workspace','Invite teammates','Hiring preferences','Welcome tour']
function setup(){
 let n=Number(id)||0,p=db.profile
 let fields=[
 input('name','Display name',p.name)+select('role','Your role',['Recruiter','Hiring manager','Interviewer','Administrator'],p.role),
 input('company','Company name',p.company)+input('industry','Industry',p.industry,'text',false),
 select('mode','Workspace type',['Create demo workspace','Join sample team'],p.mode)+input('workspace','Workspace name',p.workspace)+'<small>Both options use the same local sample data.</small>',
 area('invites','Teammate emails (optional)',p.invites)+'<small>Save an invitation draft. No messages will be sent.</small>',
 select('focus','Start my workday on',[['home','Overview'],['calls','Calls'],['tasks','My tasks'],['calendar','Calendar']],p.focus)+select('defaultTeam','Default job department',teams,p.defaultTeam),
 '<p>Open Jobs to define a role, then add people in Candidates. Move cards through the job pipeline to see your overview update. Press Ctrl + K to find a person or position.</p><p>This demo shares local data across sign-ins on this browser. Use sample records only.</p>'
 ]
 return `<div class="wizard"><a href="#home"><img src="media/vera-logo.svg" width="96" alt="VERA"></a><small>Workspace setup · ${n+1} of 6</small><div class="bar"><div style="width:${(n+1)*100/6}%"></div></div><h1>${steps[n]}</h1>${form('setup',fields[n],n===5?'Open workspace':'Continue',link(n?'setup/'+(n-1):'home',n?'Back':'Skip setup','btn'))}</div>`
}
const recruiting=createRecruiting({store:()=>db,job,person,active,move,save,go,render,ic,esc,avatar,link,input,area,select,options,empty,uid,today,fmt,popup,modal,toast,stages})
const interviews=createInterviews({store:()=>db,person,job,active,move,save,go,render,ic,esc,avatar,link,input,area,select,options,empty,uid,today,fmt,popup,modal,toast})
const operations=createOperations({prepare:()=>{recruiting.init();interviews.init()},store:()=>db,person,job,active,add,move,save,go,render,ic,esc,avatar,link,input,area,select,options,empty,uid,today,fmt,popup,modal,toast,stages,extract,chart})
function render(){
 const scroll=$('.rail nav')?.scrollTop||0
 modal.close();modal.replaceChildren()
 ;[route,id,tab]=location.hash.slice(1).split('/')
 route||=db.profile.focus||'calls'
 shell.classList.remove('opened')
 calls.stop();interviews.stop()
 shell.classList.toggle('home-view',route==='home')
 shell.classList.toggle('call-view',route==='calls')
 let body=route==='reports'&&!id?hiring.view():operations.routes.includes(route)?operations.view(route,id,tab):interviews.routes.includes(route)?interviews.view(route,id,tab):route==='calls'?calls.view():recruiting.routes.includes(route)?recruiting.view(route,id,tab):route==='home'?home():route==='setup'&&steps[id]?setup():route==='calendar'?calendar():['tasks','activity'].includes(route)?activity():['job','jobs','templates','draft','new','edit','careers'].includes(route)?jobs():people()
 shell.innerHTML=route==='setup'&&steps[id]?body:layout(body)
 document.title=($('h1')?.textContent||'Workspace')+' | VERA'
 if($('.rail nav'))$('.rail nav').scrollTop=scroll
 if(operations.routes.includes(route))operations.preview()
 if($('#find'))filter()
 if(route==='outreach')recruiting.preview()
 if(interviews.routes.includes(route))interviews.mount()
}
function go(dest){if(location.hash==='#'+dest)render();else location.hash=dest}
window.onhashchange=()=>{render();window.scrollTo(0,0)}
function filter(){
 let count=0
 for(let tr of all('[data-find]')){
 tr.hidden=!tr.dataset.find.toLowerCase().includes($('#find').value.trim().toLowerCase())||!!$('#filter').value&&tr.dataset.filter!==$('#filter').value
 if(!tr.hidden)count++
 }
 $('#matches').textContent=count+' results'
}
function search(){
 let q=$('#query').value.toLowerCase().trim()
 $('#results').innerHTML=[...nav.map(([k,i,t])=>[k,t,'Workspace']),...db.jobs.map(j=>['job/'+j.id,j.title,'Job']),...db.people.map(p=>['person/'+p.id,p.name,job(p.job).title])].filter(x=>(x[1]+' '+x[2]).toLowerCase().includes(q)).slice(0,25).map(x=>row(...x)).join('')||empty('No matching records.')
}
function popup(t,html){
 modal.innerHTML=`<div class="panelhead"><h2 id="dialogTitle">${t}</h2>${iconBtn('close','X','Close')}</div>${html}`
 if(!modal.open)modal.showModal()
 modal.querySelector('input,textarea,select')?.focus()
}
function move(p,s){
 if(p.stage===s)return
 if(s==='Hired')p.hired=today();p.stage=s;p.history.unshift({date:today(),text:'Moved to '+s})
 save(p.name+' moved to '+s,'person/'+p.id)
}
function action(a){
 const [k,v,u,date]=a.split('/'),p=person(v),j=job(v)
 switch(k){
 case 'workspace':return popup('Workspace',nav.map(([key,i,label])=>link(key,ic(i)+label,'row')).join('')+row('setup/0','Workspace setup',db.profile.company))
 case 'menu':shell.classList.toggle(innerWidth<=900?'opened':'collapsed');return
 case 'close':modal.close();return
 case 'account':return popup('Account',row('settings','Settings','Manage preferences')+row('setup/0',db.profile.name,'Edit workspace details')+'<button class="row" data-act="reset">Reset demo data</button><a class="row" href="sign-in.html">Leave local demo</a>')
 case 'reset':return popup('Reset this demo?', '<article>This replaces all locally saved records, imported text and settings with the original sample data in this browser.</article>'+btn('confirmReset','Reset demo data','read'))
 case 'confirmReset':interviews.clear();db=seed();selected.clear();save();modal.close();go('home');return
 case 'alerts':return popup('Notifications',btn('read','Mark all as read','read')+db.log.slice(0,25).map(x=>row(x.to||'home',x.text,x.read?fmt(x.date):'Unread')).join(''))
 case 'read':db.log.forEach(x=>x.read=true);save();break
 case 'search':popup('Search workspace','<div class="tools"><input id="query" type="search" aria-label="Search workspace" placeholder="People, jobs or pages"></div><div id="results"></div>');search();return
 case 'today':month=new Date();break
 case 'prev':case 'next':month=new Date(month.getFullYear(),month.getMonth()+(k==='prev'?-1:1),1);break
 case 'task':return popup('New task',form(a,input('title','Task')+input('date','Due date',today(),'date'),'Add task'))
 case 'removeTask':db.tasks=db.tasks.filter(t=>t.id!==v);save();break
 case 'event':{
 let e=db.events.find(x=>x.id===v)
 if(e&&(e.kind||e.person))return go(interviews.path(e))
 return popup(e?'Meeting details':'Schedule meeting',form('event/'+(v||''),input('title','Meeting title',e?.title||'Interview')+select('person','Candidate',[['','Team meeting'],...db.people.map(x=>[x.id,x.name])],e?.person||u)+input('date','Date',e?.date||date||today(),'date')+input('time','Time',e?.time||'10:00','time')+'<small>Saved locally. No invitations will be sent.</small>','Save meeting',e?btn('cancel/'+v,'Remove'):''))
 }
 case 'cancel':db.events=db.events.filter(x=>x.id!==v);save('Meeting removed','calendar');break
 case 'generate':{
 let f=$('form').elements
 if(!f.title.value.trim()){f.title.focus();toast('Enter a job title first.');return}
 let draft='We are hiring a '+f.title.value+' for our '+f.team.value+' team in '+f.location.value+'.\n\nResponsibilities\nOwn projects from planning to delivery. Work with teammates to define priorities and evaluate outcomes.\n\nWhat to bring\n'+(f.skills.value||'Relevant project experience')+'. Include an example of a recent project and explain your contribution.'
 f.description.value+=(f.description.value?'\n\n':'')+draft;f.description.focus();return
 }
 case 'publish':return popup('Publishing',form(a,select('state','Careers page visibility',[['on','Open and publish locally'],['off','Unlist from careers page']],j.published?'on':'off')+'<small>Only the local careers preview changes.</small>','Update listing'))
 case 'template':return popup('Job template',form(a,input('title','Title',db.templates[v]?.title)+area('description','Description',db.templates[v]?.description,true),'Save template'))
 case 'pool':return popup('New talent pool',form(a,input('name','Pool name'),'Create pool'))
 case 'editPerson':return popup('Edit candidate',form(a,input('name','Name',p.name)+input('email','Email',p.email,'email',false)+input('skills','Skills',p.skills,'text',false)+area('resume','Resume text',p.resume)))
 case 'note':return popup('Timeline note',form(a,area('text','Note','',true),'Add note'))
 case 'star':p.short=!p.short;p.history.unshift({date:today(),text:p.short?'Shortlisted':'Removed from shortlist'});save(p.name+(p.short?' shortlisted':' removed from shortlist'),'person/'+v);break
 case 'archive':p.archived=!p.archived;p.history.unshift({date:today(),text:p.archived?'Archived':'Restored'});save(p.name+(p.archived?' archived':' restored'),'person/'+v);break
 case 'compare':if(selected.size<2)return toast('Select two to four candidates.');return go('compare')
 }
 render()
}
document.addEventListener('click',e=>{
 let el=e.target.closest('[data-act]')
 if(el)action(el.dataset.act)
 if(e.target.closest('a')){modal.close();shell.classList.remove('opened')}
})
document.addEventListener('keydown',e=>{
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();action('search')}
 if(e.key==='Escape')shell.classList.remove('opened')
})
document.oninput=e=>{if(e.target.id==='find')filter();if(e.target.id==='query')search()}
document.onchange=e=>{
 let t=e.target,d=t.dataset
 if(t.id==='filter')filter()
 if(t.id==='range'){range=+t.value;render()}
 if(d.task){let x=db.tasks.find(x=>x.id===d.task);x.done=t.checked;save(x.title+(x.done?' completed':' reopened'),'tasks');render()}
 if(d.move){const board=$('.board'),x=board.scrollLeft;move(person(d.move),t.value);render();$('.board').scrollLeft=x}
 if(d.pick){
 if(t.checked&&selected.size>=4){t.checked=false;return toast('Choose up to four candidates.')}
 selected[t.checked?'add':'delete'](d.pick)
 $('[data-act="compare"]').textContent='Compare ('+selected.size+')'
 }
}
document.ondragstart=e=>{if(e.target.dataset.person)e.dataTransfer.setData('text/plain',e.target.dataset.person)}
document.ondragover=e=>{if(e.target.closest('[data-stage]'))e.preventDefault()}
document.ondrop=e=>{
 const s=e.target.closest('[data-stage]'),p=person(e.dataTransfer.getData('text/plain'))
 if(s&&p&&p.job===id){e.preventDefault();const x=$('.board').scrollLeft;move(p,s.dataset.stage);render();$('.board').scrollLeft=x}
}


const scan=text=>['JavaScript','TypeScript','React','SQL','Figma','Python','Excel','CSS','HTML','Node.js','Docker','Java','AWS','Azure','Git','SEO','Marketing','Sales','Design','Research','Analytics','Management','Communication','Leadership'].filter(s=>new RegExp('\\b'+s.replace('.','\\.')+'\\b','i').test(text)).join(', ')
let pdfReady
function loadPdf(){
 return pdfReady??=Promise.all(['pdf','pdf.worker'].map(name=>new Promise((resolve,reject)=>{
 const s=document.createElement('script');s.src='workspace/'+name+'.js';s.onload=resolve;s.onerror=reject;document.head.append(s)
 })))
}
async function extract(file){
 if(file.size>5242880)throw Error('File too large')
 if(/\.txt$/i.test(file.name))return (await file.text()).trim().slice(0,12000)
 if(!/\.pdf$/i.test(file.name))throw Error('Unsupported format')
 await loadPdf()
 const doc=await pdfjsLib.getDocument({data:await file.arrayBuffer(),isEvalSupported:false,useWorkerFetch:false}).promise
 try{
 let text=''
 for(let n=1;n<=doc.numPages&&text.length<12000;n++){
 let page=await doc.getPage(n)
 text+=(await page.getTextContent()).items.map(x=>x.str+(x.hasEOL?'\n':'')).join(' ')+'\n'
 }
 return text.trim().slice(0,12000)
 }finally{await doc.destroy()}
}
function add(data){
 const p={id:uid(),date:today(),stage:'Applied',history:[{date:today(),text:'Added to '+job(data.job).title}],...data}
 db.people.unshift(p);save(p.name+' added','person/'+p.id);return p
}
document.onsubmit=async e=>{
 e.preventDefault()
 const f=e.target,[k,v]=f.dataset.save.split('/'),d=Object.fromEntries(new FormData(f)),p=person(v)
 for(let field of f.querySelectorAll('input,textarea')){
 if(field.required&&!field.value.trim()){field.focus();toast('Complete the required fields.');return}
 }
 let dest=''
 switch(k){
 case 'setup':Object.assign(db.profile,d);dest=id==='5'?db.profile.focus:'setup/'+(+id+1);break
 case 'task':db.tasks.unshift({...d,id:uid()});save('Task added: '+d.title,'tasks');break
 case 'event':if(v)Object.assign(db.events.find(x=>x.id===v),d);else db.events.push({...d,id:uid()});save('Scheduled '+d.title,'calendar');break
 case 'job':{
 let j=job(id)
 if(j)Object.assign(j,d)
 else{j={...d,id:uid(),date:today()};db.jobs.unshift(j)}
 if(j.status!=='Open')j.published=false
 dest='job/'+j.id;save(j.title+' saved',dest);break
 }
 case 'template':if(v!==undefined)db.templates[v]=d;else db.templates.push(d);break
 case 'brand':Object.assign(db.profile,d);toast('Preview updated');break
 case 'publish':job(v).published=d.state==='on';if(job(v).published)job(v).status='Open';save('Updated '+job(v).title+' visibility','careers');break
 case 'pool':if(!db.pools.includes(d.name))db.pools.push(d.name);break
 case 'add':dest='person/'+add({...d,source:'Manual entry'}).id;break
 case 'editPerson':Object.assign(p,d);save('Updated '+p.name,'person/'+v);break
 case 'status':move(p,d.stage);p.pool=d.pool;toast('Candidate updated');break
 case 'note':p.history.unshift({date:today(),text:d.text});break
 case 'upload':{
 const files=[...f.elements.files.files],errors=[],progress=f.querySelector('#progress')
 f.querySelector('button').disabled=true
 let n=0
 for(const file of files){
 progress.textContent='Reading '+file.name
 try{
 let resume=await extract(file)
 if(!resume)throw Error('No readable text')
 add({source:"Resume upload",name:file.name.replace(/\.[^.]+$/,'').replace(/[_-]/g,' ')||'Candidate',email:resume.match(/[\w.+-]+@[\w.-]+\.\w+/)?.[0]||'',skills:scan(resume),resume,job:d.job});n++
 }catch{errors.push(file.name)}
 }
 if(!f.isConnected)return
 if(errors.length){progress.textContent=n+' imported. Unable to read '+errors.join(', ')+'. Choose smaller, text-based files.';f.elements.files.value='';f.querySelector('button').disabled=false;return}
 dest='candidates';toast(n+' resumes imported');break
 }
 }
 save();modal.close();if(dest)go(dest);else render()
}
render()
})()


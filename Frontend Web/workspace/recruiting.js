function createRecruiting({store,job,person,active,move,save,go,render,ic,esc,avatar,link,input,area,select,options,empty,uid,today,fmt,popup,modal,toast,stages}){
 const $=s=>document.querySelector(s),all=s=>Array.from(document.querySelectorAll(s))
 const routes=['sourcing','review','outreach']
 const menus={
 sourcing:[['search','Discover'],['saved','Saved searches'],['projects','Projects'],['matches','Recommendations'],['rediscover','Rediscover']],
 review:[['inbox','Applications'],['queue','Review queue'],['criteria','Criteria'],['history','History']],
 outreach:[['overview','Overview'],['inbox','Inbox'],['campaigns','Sequences'],['scheduled','Scheduled'],['templates','Templates'],['analytics','Analytics']]
 }
 const base={q:'',role:'',stage:'',place:'',pool:''}
 let db,data,route,page,id,criteriaJob,reviewRole='',query={...base},picks=new Set(),limit=15,last='',pending=[],decision=[]
 const intro={title:'First introduction',subject:'A {role} opportunity',body:'Hi {first},\n\nYour experience with {skills} caught my eye. We’re looking for a {role} at {company}. Would you be open to a short conversation this week?\n\n{sender}'}
 const follow={title:'Follow-up',subject:'Following up on {role}',body:'Hi {first},\n\nWould you like me to share the role brief and team details? Happy to answer questions here.\n\n{sender}'}
 function init(){
 db=store()
 if(!db.recruiting){
 query={...base};reviewRole='';criteriaJob=null;pending=[];picks.clear()
 const p=db.people.find(p=>p.id==='p1')
 db.recruiting={searches:[],projects:[],criteria:{},history:[],templates:[{...intro,id:uid()},{...follow,id:uid()}],campaigns:[],messages:p?[
 {id:uid(),pid:p.id,subject:'Product design at VERA',body:'Hi Noor, would you be open to discussing our design team and the next steps?',state:'Sent',time:Date.now()-7200000},
 {id:uid(),pid:p.id,subject:'Re: Product design at VERA',body:'Thanks for reaching out. Could you send me the role brief before we schedule a conversation?',state:'Received',time:Date.now()-3600000}]:[]}
 save()
 }
 data=db.recruiting
 }
 const B=(key,t,icon='',cls='btn')=>`<button type="button" class="${cls}" data-r="${esc(key)}">${icon?ic(icon,16):''}${t}</button>`
 const primary=(key,t,i)=>B(key,t,i,'btn primary')
 const F=(key,content,label,extra='')=>`<form data-recruit="${key}">${content}<div class="actions">${extra}<button class="btn primary" type="submit">${label}</button></div></form>`
 const head=(name,actions='')=>`<div class="rhead"><h1>${name}</h1><div class="actions">${actions}</div></div>`
 const badge=t=>`<span class="tag">${esc(t)}</span>`
 const roleList=()=>db.jobs.map(j=>[j.id,j.title])
 const roleSelect=(v,any=true)=>`<select aria-label="Position" data-role>${options([...(any?[['','All jobs']]:[]),...roleList()],v)}</select>`
 const personLine=p=>link('person/'+p.id,avatar(p.name)+`<div><strong>${esc(p.name)}</strong><small>${esc(job(p.job)?.title)}</small></div>`,'flex')
 const card=(title,body,action='')=>`<section class="rcard"><div class="rhead"><h2>${title}</h2>${action}</div>${body}</section>`
 const metrics=items=>`<div class="rmetrics">${items.map(([label,value,path])=>link(path,`<small>${label}</small><b>${value}</b>`)).join('')}</div>`
 const split=s=>(s||'').split(/[,\n]/).map(t=>t.trim()).filter(Boolean)
 const has=(p,t)=>[p.skills,p.resume].some(v=>(v||'').toLowerCase().includes(t.toLowerCase()))
 const sampleSkills=['Figma, Prototyping, Research','React, TypeScript, CSS','SEO, Analytics, Copywriting','Roadmaps, Strategy, Research','Python, SQL, Docker','Research, Prototyping']
 const terms=j=>split(data.criteria[j.id]??j.skills??sampleSkills[j.id.replace(/^j/,'')]??'')
 const evidence=(p,j)=>terms(j).map(x=>`<span class="evidence ${has(p,x)?'present':''}">${ic(has(p,x)?'Check':'Search',13)}${esc(x)}</span>`).join('')||'<small>No criteria set</small>'
 const state=p=>p.archived?'Archived':p.stage
 function view(r,t,k){
 init()
 if(r==='sourcing' && sessionStorage.getItem('vera.sampleSearch')!==null){
   query={...base,q:sessionStorage.getItem('vera.sampleSearch')}
   sessionStorage.removeItem('vera.sampleSearch')
 }
 route=r;page=t||menus[r][0][0];id=k
 if(last!==location.hash){picks.clear();limit=15;last=location.hash}
 const body=r==='sourcing'?source():r==='review'?review():outreach()
 return `<div class="recruit"><div class="rtabs">${menus[r].map(([slug,label])=>link(r+'/'+slug,label,(page===slug||slug==='campaigns'&&page==='builder'||slug==='inbox'&&page==='compose')?'selected':'')).join('')}</div>${body}</div>`
 }
 function findPeople(){
 const tokens=query.q.toLowerCase().match(/[\p{L}\d+#]+/gu)?.filter(x=>!['find','with','the','for','in','a','an','and','who','has','have','me','show','looking','people','experience','candidates','candidate','skills','of','using','based','at','from','knowledge'].includes(x)).map(x=>x.replace(/(engineer|designer|developer)s$/,'$1'))||[]
 return db.people.filter(p=>{
 let j=job(p.job)
 if(page!=='rediscover'&&p.archived||query.role&&p.job!==query.role||query.stage&&p.stage!==query.stage||query.pool&&p.pool!==query.pool||query.place&&j.location!==query.place)return false
 let text=[p.name,j.title,j.location,p.skills,p.resume,p.stage,p.pool].join(' ').toLowerCase()
 return tokens.every(t=>text.includes(t))
 })
 }
 function source(){
 if(page==='saved')return head('Saved searches',link('sourcing/search','New search','btn primary'))+data.searches.map(s=>card(esc(s.name),`<p>${esc(Object.values(s.query).filter(Boolean).map(x=>job(x)?.title||x).join(' · ')||'All candidates')}</p>`,B('run/'+s.id,'Run search','Search')+B('deleteSearch/'+s.id,'Remove'))).join('')+(data.searches.length?'':empty('Save a search from Discover to run it again.'))
 if(page==='projects'){
 const project=data.projects.find(x=>x.id===id)
 if(project)return head(esc(project.name),link('sourcing/projects','All projects','btn')+link('sourcing/search','Find candidates','btn primary'))+results(project.ids.map(person).filter(Boolean),'Project members')
 return head('Sourcing projects',primary('project','New project','Plus'))+`<div class="cards">${data.projects.map(x=>card(esc(x.name),`<p>${x.ids.length} candidates</p>`,link('sourcing/projects/'+x.id,'Open '+ic('ArrowRight',14),'see'))).join('')||empty('Create a project to group candidates for a hiring search.')}</div>`
 }
 if(page==='matches'){
 const j=job(criteriaJob)||db.jobs[0],ts=terms(j)
 const list=active().filter(p=>p.job!==j.id&&ts.some(t=>has(p,t)))
 return head('Recommendations',roleSelect(j.id,false))+card('Shared skills across roles',`<p>Profiles from other roles with at least one matching keyword. Review the evidence before contacting anyone.</p><div class="actions">${ts.map(badge).join('')}</div>`,link('review/criteria/'+j.id,'Edit criteria','btn'))+results(list,'Potential matches',j)
 }
 const rediscover=page==='rediscover'
 const list=findPeople()
 return head(rediscover?'Talent rediscovery':'Sourcing',B('saveSearch','Save search','CircleCheck')+primary('project','New project','Plus'))+
 `<section class="finder"><div><div class="eyeline">${ic('Search',16)} ${rediscover?'Active and archived profiles':'Search your workspace'}</div><h2>${rediscover?'Revisit past applicants':'Who are you looking for?'}</h2>
 <form data-recruit="search"><input aria-label="Candidate search" name="q" value="${esc(query.q)}" placeholder="Find frontend engineers with React in Lahore"><button class="btn primary">${ic('ArrowRight')} Search</button></form>
 <div class="chips">${['Product designers with Figma','Python and SQL','React in Lahore'].map((x,i)=>B('example/'+i,x,'','suggest')).join('')}</div></div></section>
 <div class="rhead"><div class="actions">${roleSelect(query.role)}${B('filters','Filters'+(query.stage||query.pool||query.place?' · On':''),'SlidersHorizontal')}${Object.values(query).some(Boolean)?B('clear','Clear','','see'):''}</div><small>Matches all keywords in local profiles and job details</small></div>`+results(list,'Candidates')
 }
 function results(list,label,j){
 const bulk=route==='review'
 return `<div class="results"><div class="rhead"><h2>${label} <span>${list.length}</span></h2><div class="actions">
 <small id="chosen">${picks.size} selected</small>${bulk?B('decide','Review selected','ListChecks'):B('assign','Add to project','Plus')+B('sequence','Add to sequence','Mail')}</div></div>
 ${list.length?`<div class="rtable"><table><thead><tr><th><input type="checkbox" aria-label="Select visible candidates" data-all></th><th>${bulk?'Applicant':'Candidate'}</th><th>${bulk||j?'Criteria evidence':'Skills'}</th><th>${bulk?'Applied':'Stage'}</th><th></th></tr></thead><tbody>
 ${list.slice(0,limit).map(p=>`<tr><td><input type="checkbox" aria-label="Select ${esc(p.name)}" data-check="${p.id}" ${picks.has(p.id)?'checked':''}></td><td>${personLine(p)}</td><td><div class="skills">${bulk||j?evidence(p,j||job(p.job)):split(p.skills).slice(0,4).map(badge).join('')||'—'}</div></td><td>${bulk?fmt(p.date):badge(state(p))}</td><td>${bulk?B('inspect/'+p.id,'Review','ChevronRight','see'):p.archived?B('restore/'+p.id,'Restore'):link('outreach/compose/'+p.id,'Contact '+ic('Mail',15),'see')}${page==='projects'?B('unlink/'+p.id,'Remove','','see'):''}</td></tr>`).join('')}
 </tbody></table></div>${list.length>limit?B('more','Show more','ChevronDown','btn rmore'):''}`:empty('No matching candidates. Try another role or fewer filters.')}</div>`
 }
 function review(){
 if(page==='criteria'){
 const j=job(id)||job(reviewRole)||job(criteriaJob)||db.jobs[0]
 return head('Review criteria',roleSelect(j.id,false))+`<div class="rgrid">${card(esc(j.title),F('criteria/'+j.id,area('terms','Job skills, separated by commas',terms(j).join(', '))+'<small>Checks the skills field and resume text for each term. Missing terms require human review.</small>','Save criteria'))}${card('Role brief','<p>'+esc(j.description)+'</p>',link('edit/'+j.id,'Edit job','see'))}</div>`
 }
 if(page==='history')return head('Review history')+(data.history.map(x=>card(esc(x.action)+' · '+esc(person(x.pid)?.name),'<p>'+esc(x.note)+'</p><small>'+esc(x.by)+' · '+esc(x.date)+'</small>',link('person/'+x.pid+'/timeline','Timeline','see'))).join('')||empty('Review decisions will appear here.'))
 let all=active().filter(p=>!reviewRole||p.job===reviewRole),list=all.filter(p=>p.stage==='Applied'),queue=list.filter(p=>p.queued)
 return head('Application Review',roleSelect(reviewRole)+link('review/criteria'+(reviewRole?'/'+reviewRole:''),ic('SlidersHorizontal',16)+'Criteria','btn'))+
 metrics([['Awaiting review',list.length,'review/inbox'],['In queue',queue.length,'review/queue'],['In screening',all.filter(p=>p.stage==='Screening').length,'candidates/Screening'],['Decisions',data.history.length,'review/history']])+
 `<div class="legend">${ic('CircleCheck',16)} Keyword found <span>${ic('Search',15)} Verify manually</span></div>`+results(page==='queue'?queue:list,page==='queue'?'Review queue':'Applications')
 }
 function inspect(p){
 let j=job(p.job)
 popup('Application details',`<div class="rbody">${personLine(p)}<h3>Evidence from profile</h3>${terms(j).map(t=>{
 let text=[p.skills,p.resume].find(x=>x?.toLowerCase().includes(t.toLowerCase())),pos=text?.toLowerCase().indexOf(t.toLowerCase())
 return `<div class="proof"><strong>${esc(t)}</strong><p>${text?esc(text.slice(Math.max(0,pos-45),pos+85)):'No keyword found. Verify with the candidate.'}</p></div>`
 }).join('')||'No criteria set.'}<h3>Resume</h3><p>${esc(p.resume||'No resume uploaded.')}</p><div class="actions">${link('person/'+p.id,'Profile','btn')}${B('queue/'+p.id,p.queued?'Remove from queue':'Queue')}${primary('single/'+p.id,'Decision')}</div></div>`)
 }


 const messageTime=m=>new Date(m.time).toLocaleString('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})
 const interpolate=(s,p)=>s.replace(/\{(first|role|company|skills|sender)\}/g,(_,k)=>({first:p.name.split(' ')[0],role:job(p.job).title,skills:split(p.skills).slice(0,2).join(' and ')||'your field',sender:[db.operations?.settings.sender||db.profile.name,db.operations?.settings.signature].filter(Boolean).join('\n'),company:db.profile.company}[k]))
 const recipients=()=>active().filter(x=>x.email).map(p=>[p.id,p.name+' · '+p.email])
 const templateList=()=>[['','Choose a template'],...data.templates.map(t=>[t.id,t.title])]
 const when=(t=Date.now()+3600000)=>new Date(t-new Date(t).getTimezoneOffset()*60000).toISOString().slice(0,16)
 const disclaimer='<small>Local simulation only. No email is delivered.</small>'
 function mailFields(t){
 return select('template','Message template',templateList())+input('subject','Subject',t.subject)+area('body','Message',t.body,true)
 }
 function compose(){
 const p=person(id)||person(recipients()[0]?.[0])
 if(!p||!recipients().some(([k])=>k===p.id))return head('New message')+empty('Choose an active candidate with an email address.')
 return head('New message',link('outreach/inbox','Back to inbox','btn'))+`<div class="rgrid">${card('Compose email',F('compose',select('pid','Recipient',recipients(),p.id)+mailFields({subject:'',body:''})+B('draft','Generate template draft','Sparkles')+select('delivery','Delivery',['Save draft','Simulate send','Schedule'])+'<div id="later" hidden>'+input('time','Local date and time',when(),'datetime-local',false)+'</div>'+disclaimer,'Continue'))}${card('Preview','<article id="preview"></article>')}</div>`
 }
 function inbox(){
 let threads=[...new Set(data.messages.filter(m=>['Sent','Received','Draft'].includes(m.state)).reverse().map(m=>m.pid))]
 let pid=threads.includes(id)?id:threads[0],p=person(pid)
 return head('Inbox',link('outreach/compose',ic('Pencil',15)+'Compose','btn primary'))+(p?`<div class="inbox"><div>${threads.map(k=>{
 const last=data.messages.filter(m=>m.pid===k&&['Sent','Received','Draft'].includes(m.state)).at(-1)
 return link('outreach/inbox/'+k,avatar(person(k).name)+'<div><strong>'+esc(person(k).name)+'</strong><small>'+esc(last.subject)+'</small></div>',k===pid?'thread chosen':'thread')
 }).join('')}</div><div class="chat"><div class="rhead">${personLine(p)}${B('reply/'+pid,'Simulate reply')}</div>
 ${data.messages.filter(m=>m.pid===pid&&['Sent','Received','Draft'].includes(m.state)).map(m=>`<div class="bubble"><small>${m.state} · ${messageTime(m)}</small><strong>${esc(m.subject)}</strong><article>${esc(m.body)}</article>${m.state==='Draft'?B('dispatch/'+m.id,'Simulate send'):''}</div>`).join('')}
 ${F('respond/'+pid,area('text','Reply','',true)+disclaimer,'Simulate send')}</div></div>`:empty('No conversations yet.'))
 }
 function builder(){
 const c=data.campaigns.find(x=>x.id===id)
 if(id&&!c)return empty('Sequence unavailable.')
 if(c&&c.state!=='Draft')return head(esc(c.name),link('outreach/scheduled','View schedule','btn'))+stats(data.messages.filter(m=>m.cid===id))+messageRows(data.messages.filter(m=>m.cid===id))
 let members=c?.ids||pending
 return head(c?'Edit sequence':'New sequence',link('outreach/campaigns','All sequences','btn'))+
 `<form data-recruit="builder" class="rgrid">${card('Sequence details',input('name','Sequence name',c?.name)+select('template','Start from a template',templateList())+input('subject','Opening subject',c?.subject||intro.subject)+area('body','Opening message',c?.body||intro.body,true)+
 '<small>Use {first}, {role}, {company}, {skills} and {sender} to personalize each message.</small>'+
 '<h3>Follow-up automation</h3>'+select('delay','Wait after first message',[['0','No follow-up'],['1','1 day'],['3','3 days'],['5','5 days'],['7','7 days']],c?.delay||'3')+area('follow','Follow-up message',c?.follow??follow.body)+'<small>Simulated replies cancel outstanding follow-ups.</small>')}
 ${card('Recipients',`<label>Search by name or email<input id="memberFind" type="search" placeholder="Search candidates"></label><small id="memberCount">${members.length} selected</small><div class="members">${recipients().map(([k,name])=>`<label><input type="checkbox" name="members" value="${k}" ${members.includes(k)?'checked':''}>${esc(name)}</label>`).join('')}</div>`+input('time','Local start time',c?.time||when(),'datetime-local')+disclaimer+'<div class="actions"><button class="btn" value="draft">Save draft</button><button class="btn primary" value="launch">Schedule sequence</button></div>')}</form>`
 }
 function stats(ms){
 const sent=ms.filter(m=>m.state==='Sent'),replied=new Set(ms.filter(m=>m.state==='Received').map(m=>m.pid))
 const unique=new Set(sent.map(m=>m.pid))
 return metrics([['Simulated sends',sent.length,'outreach/analytics'],['Scheduled',ms.filter(m=>m.state==='Scheduled').length,'outreach/scheduled'],['Replies',replied.size,'outreach/inbox'],['Reply rate',unique.size?Math.round(100*[...unique].filter(k=>replied.has(k)).length/unique.size)+'%':'—','outreach/analytics']])
 }
 function messageRows(ms){
 return ms.map(m=>`<div class="messageRow">${personLine(person(m.pid))}<div><strong>${esc(m.subject)}</strong><small>${messageTime(m)} · ${m.state}</small></div>${B('message/'+m.id,'View','','see')}</div>`).join('')||empty('No messages here yet.')
 }
 function campaigns(){
 return data.campaigns.map(c=>link('outreach/builder/'+c.id,`<div><strong>${esc(c.name)}</strong><small>${c.ids.length} recipients · ${+c.delay?2:1} steps</small></div>${badge(c.state)}${ic('ChevronRight',16)}`,'messageRow')).join('')||empty('Create a sequence to schedule personalized messages and follow-ups.')
 }
 function outreach(){
 if(page==='compose')return compose()
 if(page==='inbox')return inbox()
 if(page==='builder')return builder()
 if(page==='templates')return head('Message templates',primary('template','New template','Plus'))+`<div class="cards">${data.templates.map(t=>card(esc(t.title),'<article>'+esc(t.body)+'</article>',B('template/'+t.id,'Edit','Pencil'))).join('')}</div>`
 if(page==='scheduled')return head('Scheduled messages',B('due','Simulate due sends','Clock3'))+card('Local outbox',disclaimer+messageRows(data.messages.filter(m=>m.state==='Scheduled').sort((a,b)=>a.time-b.time)))
 if(page==='campaigns')return head('Sequences',link('outreach/builder',ic('Plus')+'New sequence','btn primary'))+card('All sequences',campaigns())
 if(page==='analytics')return head('Outreach analytics')+stats(data.messages)+card('Message activity',messageRows(data.messages.slice().reverse()))
 return head('Outreach',link('outreach/compose',ic('Pencil',16)+'Compose','btn')+link('outreach/builder',ic('Plus')+'New sequence','btn primary'))+stats(data.messages)+
 `<div class="rgrid">${card('Sequences',campaigns(),link('outreach/campaigns','View all','see'))}${card('Recent messages',messageRows(data.messages.slice(-4).reverse()),link('outreach/inbox','Inbox','see'))}</div>`+disclaimer
 }
 function preview(){
 if(!$('#preview'))return
 const f=$('[data-recruit=compose]').elements,p=person(f.pid.value)
 $('#later').hidden=f.delivery.value!=='Schedule'
 $('#preview').textContent=interpolate(f.subject.value+'\n\n'+f.body.value,p).trim()||'Choose a template or write a message to preview it here.'
 }
 function refresh(){const y=window.scrollY;render();window.scrollTo(0,y)}
 function jump(path){picks.clear();limit=15;go(path)}
 function decide(ids){
 decision=ids.filter(k=>person(k)?.stage==='Applied'&&!person(k).archived)
 if(!decision.length)return toast('Select an application first.')
 popup('Review '+decision.length+' application'+(decision.length>1?'s':''),F('decision',select('action','Decision',['Queue for review','Move to screening','Archive application'])+area('note','Reviewer note','',true)+'<small>'+esc(decision.map(x=>person(x).name).join(', '))+'</small>','Confirm decision'))
 }
 function message(pid,subject,body,state,time=Date.now(),cid='',step=0){
 data.messages.push({id:uid(),pid,subject,body,state,time,cid,step})
 if(state==='Received'&&cid)for(const m of data.messages)if(m.pid===pid&&m.cid===cid&&m.step===1&&m.state==='Scheduled')m.state='Cancelled'
 }
 function dispatch(m){
 if(!['Scheduled','Draft'].includes(m.state))return
 if(person(m.pid).archived||!person(m.pid).email){m.state='Cancelled';return}
 m.state='Sent';m.time=Date.now()
 person(m.pid).history.unshift({date:today(),text:'Simulated email · '+m.subject})
 }
 function updateCampaigns(){
 for(const c of data.campaigns)if(c.state!=='Draft')c.state=data.messages.some(m=>m.cid===c.id&&m.state==='Scheduled')?'Scheduled':'Completed'
 }
 function act(key){
 const [k,v]=key.split('/'),p=person(v),m=data.messages.find(x=>x.id===v)
 switch(k){
 case 'more':limit+=20;return refresh()
 case 'example':query={...base,q:['Product designers with Figma','Python and SQL','React in Lahore'][v]};picks.clear();limit=15;return refresh()
 case 'clear':query={...base};picks.clear();limit=15;return refresh()
 case 'filters':query.q=$('.finder input').value;return popup('Search filters',F('filters',select('stage','Stage',[['','Any stage'],...stages],query.stage)+select('place','Job location',[['','Any location'],...new Set(db.jobs.map(j=>j.location))],query.place)+select('pool','Pool',[['','Any pool'],...db.pools],query.pool),'Apply filters'))
 case 'saveSearch':return popup('Save search',F('saveSearch',input('name','Search name',query.q),'Save search'))
 case 'run':{const s=data.searches.find(x=>x.id===v);query={...s.query};return jump('sourcing/'+s.page)}
 case 'deleteSearch':data.searches=data.searches.filter(x=>x.id!==v);break
 case 'project':return popup('New project',F('project',input('name','Project name'),'Create project'))
 case 'assign':if(!picks.size)return toast('Select candidates first.');return popup('Add to project',F('assign',select('project','Project',[['','Create new project'],...data.projects.map(x=>[x.id,x.name])])+input('name','New project name','','text',false),'Add candidates'))
 case 'unlink':{let pr=data.projects.find(x=>x.id===id);pr.ids=pr.ids.filter(x=>x!==v);picks.delete(v);break}
 case 'restore':p.archived=false;save(p.name+' restored','person/'+v);break
 case 'sequence':pending=[...picks].filter(k=>person(k).email&&!person(k).archived);if(!pending.length)return toast('Select active candidates with email addresses.');return jump('outreach/builder')
 case 'inspect':return inspect(p)
 case 'queue':p.queued=!p.queued;save(p.name+(p.queued?' queued':' removed from queue'),'review/queue');picks.delete(v);break
 case 'single':return decide([v])
 case 'decide':return decide([...picks])
 case 'template':{let t=data.templates.find(x=>x.id===v);return popup('Message template',F('template/'+(v||''),input('title','Template name',t?.title)+input('subject','Subject',t?.subject)+area('body','Message',t?.body,true),'Save template'))}
 case 'draft':{const f=$('[data-recruit=compose]').elements;f.subject.value=intro.subject;f.body.value=intro.body;return preview()}
 case 'reply':return popup('Simulate incoming reply',F('reply/'+v,area('text','Sample reply','',true),'Add reply'))
 case 'message':return popup(esc(m.subject),'<article>'+esc(m.body)+'</article>'+(m.state==='Scheduled'?'<div class="rbody">'+B('cancel/'+m.id,'Cancel message')+'</div>':''))
 case 'cancel':m.state='Cancelled';if(m.cid&&!m.step)data.messages.filter(x=>x.cid===m.cid&&x.pid===m.pid&&x.step&&x.state==='Scheduled').forEach(x=>x.state='Cancelled');break
 case 'dispatch':dispatch(m);break
 case 'due':{const due=data.messages.filter(m=>m.state==='Scheduled'&&m.time<=Date.now());due.forEach(dispatch);toast(due.filter(m=>m.state==='Sent').length+' simulated sends');break}
 }
 updateCampaigns();save();refresh()
 }


 function submit(e){
 const f=e.target,[k,v]=f.dataset.recruit.split('/'),formData=new FormData(f),d=Object.fromEntries(formData)
 let dest='',log=''
 const warn=text=>{let out=f.querySelector('.warning');if(!out){out=document.createElement('p');out.className='warning';out.setAttribute('role','alert');f.append(out)}out.textContent=text;out.scrollIntoView({block:'nearest'})}
 if([...f.elements].some(t=>t.required&&!t.value.trim()))return warn('Please complete all required fields.')
 switch(k){
 case 'search':query.q=d.q;picks.clear();limit=15;break
 case 'filters':Object.assign(query,d);picks.clear();limit=15;break
 case 'saveSearch':query.q=$('[name=q]').value;data.searches.unshift({...d,id:uid(),page,query:{...query}});dest='sourcing/saved';break
 case 'project':case 'assign':{
 let pr=data.projects.find(x=>x.id===d.project)
 if(!pr){if(!d.name.trim())return warn('Enter a project name.');pr={name:d.name,id:uid(),ids:[]};data.projects.unshift(pr)}
 if(k==='assign')pr.ids=[...new Set([...pr.ids,...picks])]
 dest='sourcing/projects/'+pr.id;break
 }
 case 'criteria':data.criteria[v]=d.terms;criteriaJob=reviewRole=v;dest='review/inbox';break
 case 'decision':{
 for(const pid of decision){
 const p=person(pid);p.queued=d.action==='Queue for review'
 if(d.action==='Move to screening')move(p,'Screening')
 if(d.action==='Archive application')p.archived=true
 p.history.unshift({text:d.action+' · '+d.note,date:today()})
 data.history.unshift({...d,by:db.profile.name,pid,date:today()})
 }
 log=decision.length+' application decisions recorded';dest='review/history';decision=[];break
 }
 case 'template':if(v)Object.assign(data.templates.find(t=>t.id===v),d);else data.templates.push({...d,id:uid()});break
 case 'compose':{
 const p=person(d.pid),later=d.delivery==='Schedule',time=later?Date.parse(d.time):Date.now()
 if(later&&!(time>Date.now()))return warn('Choose a future date and time.')
 message(p.id,interpolate(d.subject,p),interpolate(d.body,p),later?'Scheduled':'Draft',time)
 if(d.delivery==='Simulate send')dispatch(data.messages.at(-1))
 dest=later?'outreach/scheduled':'outreach/inbox/'+p.id;break
 }
 case 'respond':case 'reply':{
 const last=data.messages.filter(x=>x.pid===v&&['Sent','Received'].includes(x.state)).at(-1)
 message(v,last?.subject||'Conversation',d.text,k==='reply'?'Received':'Draft',Date.now(),last?.cid)
 if(k==='respond')dispatch(data.messages.at(-1))
 dest='outreach/inbox/'+v;break
 }
 case 'builder':{
 const ids=formData.getAll('members'),draft=e.submitter?.value==='draft',start=Date.parse(d.time)
 if(!draft&&!ids.length)return warn('Choose at least one recipient.')
 if(!draft&&start<Date.now()-59000)return warn('Choose a current or future start time.')
 if(+d.delay&&!d.follow.trim())return warn('Enter a follow-up or choose No follow-up.')
 const c={...d,id:id||uid(),ids,state:draft?'Draft':'Scheduled'}
 if(id)Object.assign(data.campaigns.find(x=>x.id===id),c);else data.campaigns.unshift(c)
 if(!draft)for(const pid of ids){
 const p=person(pid),subject=interpolate(d.subject,p)
 message(pid,subject,interpolate(d.body,p),'Scheduled',start,c.id)
 if(+d.delay)message(pid,'Re: '+subject,interpolate(d.follow,p),'Scheduled',start+Number(d.delay)*86400000,c.id,1)
 }
 pending=[];dest=draft?'outreach/campaigns':'outreach/scheduled';log='Sequence '+d.name+' saved';break
 }
 }
 updateCampaigns();save(log,dest);modal.close();if(dest)jump(dest);else refresh()
 }
 document.addEventListener('submit',e=>{
 if(!e.target.matches('[data-recruit]'))return
 e.preventDefault();e.stopImmediatePropagation();submit(e)
 },true)
 document.addEventListener('click',e=>{
 const target=e.target.closest('[data-r]')
 if(target)act(target.dataset.r)
 })
 document.addEventListener('input',e=>{
 if(e.target.id==='memberFind')for(const row of all('.members label'))row.hidden=!row.textContent.toLowerCase().includes(e.target.value.toLowerCase())
 if(e.target.closest('[data-recruit=compose]'))preview()
 })
 document.addEventListener('change',e=>{
 const t=e.target
 if(t.matches('[data-role]')){
 if($('.finder input'))query.q=$('.finder input').value
 if(page==='criteria')return jump('review/criteria/'+t.value)
 if(page==='matches')criteriaJob=t.value
 else if(route==='review')reviewRole=t.value
 else query.role=t.value
 picks.clear();limit=15;refresh()
 }
 if(t.matches('[data-check],[data-all]')){
 if(t.matches('[data-all]'))for(const x of all('[data-check]'))x.checked=t.checked
 for(const x of all('[data-check]'))if(x.checked)picks.add(x.dataset.check);else picks.delete(x.dataset.check)
 $('[data-all]').checked=all('[data-check]').every(x=>x.checked)
 $('#chosen').textContent=picks.size+' selected'
 }
 if(t.name==='members')$('#memberCount').textContent=all('.members input:checked').length+' selected'
 if(t.name==='template'&&t.closest('[data-recruit]')){
 const template=data.templates.find(x=>x.id===t.value)
 if(template){t.form.elements.subject.value=template.subject;t.form.elements.body.value=template.body;preview()}
 }
 })
 return {view,routes,preview,init}
}

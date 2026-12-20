function createOperations({prepare,store,person,job,active,add,move,save,go,render,ic,esc,avatar,link,input,area,select,options,empty,uid,today,fmt,popup,modal,toast,stages,extract,chart}){
const $=s=>document.querySelector(s)
const menus={
 alden:['Workspace','Tasks','Approvals','Results','History','Activity','Configuration'],
 assistant:['Chat','History','Saved','Sources'],
 knowledge:['Library','Upload'],
 referrals:['Overview','Refer','Requests','Tracking','Rewards','Partner program','Earnings'],
 offers:['Overview','Create','Templates','Approvals','Tracking','Hired'],
 reports:['Overview','Funnel','Sourcing','Interviews','Recruiters','Time to hire','Cost per hire','Analyst','Builder','Saved','Exports'],
 team:['Members','Departments','Permissions','Invitations','Tasks','Workflows'],
 settings:['Profile','Security','Workspace','Branding','Notifications','Email','Calendar','AI preferences','Pipeline','Privacy','Retention','Audit','Subscription','Usage','Billing','Support']
}
let db,d,r,page,id
const slug=x=>x.toLowerCase().replaceAll(' ','-')
const find=(list,key=id)=>list.find(x=>x.id===key)
const B=(action,label,icon='',cls='btn')=>`<button type="button" data-op="${esc(action)}" class="${cls}">${icon?ic(icon,16):''}${label}</button>`
const P=(a,t,i)=>B(a,t,i,'btn primary')
const L=(path,t,i='',primary=false)=>link(path,(i?ic(i,16):'')+t,primary?'btn primary':'btn')
const F=(key,fields,label='Save changes',extra='')=>`<form data-operation="${key}">${fields}<div class="actions">${extra}<button type="submit" class="btn primary">${label}</button></div></form>`
const lead=(t,sub='',buttons='')=>`<div class="opHead"><div><h1>${esc(t)}</h1><p>${esc(sub)}</p></div><div class="actions">${buttons}</div></div>`
const card=(t,b,buttons='')=>`<section class="opCard"><div class="opBar"><h2>${esc(t)}</h2><div class="actions">${buttons}</div></div>${b}</section>`
const tag=t=>`<span class="otag">${esc(t)}</span>`
const text=t=>`<article>${esc(t)}</article>`
const row=(t,sub='',actions='',symbol='')=>`<div class="opRow">${symbol}<div><strong>${esc(t)}</strong><small>${esc(sub)}</small></div><div class="actions">${actions}</div></div>`
const rows=(items,fn,msg='No records yet.')=>items.length?items.map(fn).join(''):empty(msg)
const metrics=items=>`<div class="opMetrics">${items.map(([t,n,url])=>link(url,`<small>${esc(t)}${ic('ArrowUpRight',15)}</small><b>${esc(n)}</b>`)).join('')}</div>`
const grid=(a,b)=>`<div class="opGrid"><div>${a}</div><div>${b}</div></div>`
const formCard=(t,b)=>`<div class="opNarrow">${card(t,b)}</div>`
const hint=t=>`<small class="ohint">${esc(t)}</small>`
const choices=list=>list.map(x=>[x.id,x.title||x.name])
const openJobs=()=>db.jobs.filter(j=>j.status==='Open')
const memberOptions=()=>d.members.map(x=>[x.id,x.name])
const check=(name,label,value)=>`<label class="opCheck"><input type="checkbox" name="${name}" ${value?'checked':''}>${esc(label)}</label>`
const currency=x=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0}).format(x)
const num=(n,t,v)=>input(n,t,v,'number').replace('type="number"','type="number" min="0" step="0.01"')
const download=(name,body,type='text/plain')=>{
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([body],{type}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}
const offerText='Dear {name},\n\nWe are pleased to offer you the position of {role} at {company}. Your proposed start date is {start}, with annual compensation of {salary}.\n\nPlease confirm your decision by {deadline}.\n\n{sender}'
function init(){
 prepare();db=store()
 if(!db.operations){
 db.operations={agents:[],chats:[],docs:[],refs:[],requests:[],partners:[],offers:[],reports:[],members:[{id:'owner',name:db.profile.name,role:'Admin',department:'Recruiting',email:''}],departments:['Recruiting','Design','Engineering','Operations'],invites:[],roles:{Admin:'Manage workspace and hiring',Recruiter:'Manage candidates and jobs',Interviewer:'Review assigned interviews'},settings:{limit:10,project:true,days:365,plan:'Scale',timezone:Intl.DateTimeFormat().resolvedOptions().timeZone,stages:[...stages]},tickets:[],costs:{},letters:[{id:uid(),title:'Standard offer',body:offerText}]}
 save()
 }
 d=db.operations
 Object.assign(d.members[0],{name:db.profile.name})
}
function view(route,t,k){
 init();r=route;page=t||slug(menus[r][0]);id=k
 const nav=menus[r].map(x=>link(r+'/'+slug(x),x,slug(x)===page?'selected':'')).join('')
 const body=({alden,assistant,knowledge,referrals,offers,reports,team,settings})[r]()
 return `<div class="ops ${r}">${r==='settings'?'<div class="opNav">'+nav+'</div><div class="opSettings">'+body+'</div>':'<div class="rtabs">'+nav+'</div>'+body}</div>`
}
function tokens(v){return [...new Set(v.toLowerCase().match(/[\p{L}\d+#]+/gu)||[])].filter(t=>t.length>1&&!/^(who|we|the|and|are|for|from|with|what|how|our|can|where|why|does|this|that|have|show|me|many|find|is|to|in|of|about|please|candidates|candidate|search|my|an|do)$/.test(t)).map(t=>t.replace(/(engineer|designer|developer)s$/,'$1'))}
function plan(x){
 const j=job(x.job)
 return card(x.goal,text('1. Search active profiles for '+x.keywords+'.\n2. Show up to '+x.limit+' profiles in workspace order, excluding archived and hired candidates.\n3. '+(x.project?'Create a sourcing project for '+j.title+'.':'Show the results for your review. No records will change.'))+hint('Local keyword search. No messages are sent.'),tag(x.status)+(x.status==='Pending'?P('approve/'+x.id,'Approve and run','Play')+B('decline/'+x.id,'Dismiss'):''))+
 (x.results?card('Results',rows(x.results,k=>{let p=person(k);return row(p.name,p.skills,L('person/'+k,'Profile')+L('outreach/compose/'+k,'Draft email'),avatar(p.name))},'No matching profiles. Try fewer keywords.'),x.projectId?L('sourcing/projects/'+x.projectId,'Open project'):''):'')
}
function alden(){
 const x=find(d.agents)
 if(x)return lead('Recruitment plan',job(x.job).title,L('alden','New task','Plus'))+plan(x)
 if(page==='configuration')return formCard('Alden configuration',F('agentSettings',input('limit','Maximum results per search',d.settings.limit,'number').replace('type="number"','type="number" min="1" max="100"')+check('project','Create a sourcing project after approval',d.settings.project)+hint('Each search requires approval. External delivery is disabled.')))
 if(page==='activity')return lead('Agent activity')+card('Action log',rows(db.log.filter(x=>x.to?.startsWith('alden/')),x=>row(x.text,x.date,L(x.to,'View'))))
 if(page==='workspace'||page==='new')return `<section class="agentIntro"><div class="agentMark">${ic('Sparkles',26)}</div><h1>What role are you hiring for?</h1><p>Give Alden a search brief. Review the plan before it runs.</p>
 ${openJobs().length?F('agent',area('goal','Search brief','',true).replace('rows="6"','rows="3" placeholder="Find frontend engineers with React and TypeScript"')+select('job','Target role',choices(openJobs())),'Build plan',B('example','Use example')):L('new','Create a job')}
 <small>Local preview · Matches all search terms across profiles and resumes.</small></section>`+card('Recent tasks',agentRows(d.agents.slice(0,4)),L('alden/approvals','Approvals'))
 let list=d.agents.filter(x=>page==='approvals'?x.status==='Pending':page==='results'?x.status==='Completed':true)
 return lead(({tasks:'Agent tasks',approvals:'Approval center',results:'Task results',history:'Brief history'})[page]||'Agent tasks','',L('alden','New task','Plus',true))+card('Recruitment briefs',agentRows(list))
}
function agentRows(a){return rows(a,x=>row(x.goal,job(x.job).title+' · '+x.date,tag(x.status)+L('alden/tasks/'+x.id,'View plan'),ic('Sparkles')),'No tasks in this view.')}
function knowledge(){
 let x=find(d.docs)
 if(x)return lead(x.title,'Local document · '+x.date,L('knowledge','Library')+B('removeDoc/'+x.id,'Delete','Trash2'))+card('Document text',text(x.body))
 if(page==='upload')return formCard('Add to knowledge base',F('doc',input('title','Document title','','text',false)+'<label>PDF or TXT file<input name="file" type="file" accept=".txt,.pdf"></label>'+area('body','Or paste document text')+hint('Use sample material. Local indexing reads up to 12,000 characters. Scanned PDFs require text recognition. No files leave this browser.'),'Index document'))
 return lead('Knowledge base','Searchable reference material for the assistant.',L('knowledge/upload','Add document','Upload',true))+card('Document library',rows(d.docs,x=>row(x.title,x.body.length.toLocaleString()+' characters · Review '+new Date(Date.parse(x.date)+Number(d.settings.days)*86400000).toISOString().slice(0,10),tag('Indexed')+L('knowledge/library/'+x.id,'Open'),ic('FileText')),'Upload a policy, job brief or interview guide to get started.'))
}
function answer(q){
 const word=tokens(q),low=q.toLowerCase(),refs=[]
 const candidates=active(),j=db.jobs.find(j=>low.includes(j.title.toLowerCase()))
 let a=j?candidates.filter(p=>p.job===j.id):candidates
 const stage=stages.find(s=>low.includes(s.toLowerCase()))
 if(stage)a=a.filter(p=>p.stage===stage)
 if(/how many|count|total|pipeline|overview|funnel/i.test(q)){
 if(/jobs|positions|roles/.test(low)&&!j)return {body:openJobs().length+' open jobs out of '+db.jobs.length+' positions.',refs:[['jobs','Jobs']]}
 if(/interviews|meetings/.test(low)&&!stage)return {body:db.events.filter(e=>e.status!=='Cancelled').length+' meetings, including '+db.events.filter(e=>e.status==='Completed').length+' completed.',refs:[['calendar','Calendar']]}
 return {body:a.length+' active '+(j?j.title+' ':'')+'candidates'+(stage?' in '+stage:'')+'.\n'+(stage?'':stages.map(s=>s+' · '+a.filter(p=>p.stage===s).length).join('\n')),refs:[[j?'job/'+j.id+'/analytics':'reports/funnel','Pipeline data']]}
 }
 let blocks=[]
 for(const x of d.docs)for(const line of x.body.split(/\n+|(?<=[.!?])\s+/))blocks.push({line,url:'knowledge/library/'+x.id,title:x.title})
 for(const e of db.events)if(e.notes||e.transcript)blocks.push({line:(person(e.person)?.name||e.title)+' · '+(e.notes||e.transcript),title:e.title,url:(e.kind==='screening'||!e.kind&&/screen/i.test(e.title)?'screening':'interviews')+'/notes/'+e.id})
 for(const p of candidates)blocks.push({line:p.name+' · '+job(p.job).title+' · '+p.skills,title:p.name,url:'person/'+p.id})
 const best=blocks.map(x=>({...x,score:word.filter(t=>x.line.toLowerCase().includes(t)).length})).filter(x=>x.score).sort((x,y)=>y.score-x.score).slice(0,d.settings.depth||3)
 return {body:best.map((x,i)=>{refs.push([x.url,x.title]);return '['+(i+1)+'] '+x.line.slice(0,450)}).join('\n\n')||'No matching passages. Try a different phrase or add a document.',refs}
}
function assistant(){
 const x=find(d.chats)
 if(page==='sources')return lead('Sources and references')+card('Workspace sources',row('Candidate profiles',active().length+' active profiles',L('candidates','Browse'))+row('Interview records',db.events.length+' meetings',L('interviews/library','Browse'))+rows(d.docs,x=>row(x.title,x.date,L('knowledge/library/'+x.id,'Open')),'No additional documents indexed.'))
 if(page==='history'||page==='saved')return lead(page==='saved'?'Saved conversations':'Chat history','',L('assistant','New chat','Plus'))+card('Conversations',rows(d.chats.filter(x=>page!=='saved'||x.saved),c=>row(c.title,c.date,L('assistant/chat/'+c.id,'Open')+B('bookmark/'+c.id,c.saved?'Unsave':'Save'))))
 return `<div class="assistantBox">${x?barChat(x):'<div class="agentMark">'+ic('MessageSquare',26)+'</div><h1>Ask VERA</h1><p>Search profiles, interview notes and indexed documents.</p>'}
 ${F('ask',area('question','Your question','',true).replace('rows="6"','rows="3" placeholder="How many candidates are in screening?"'),'Ask VERA',B('prompt','Try a question'))}
 ${hint('Local search with source excerpts and simple counts. No language model is connected.')}</div>`
}
function barChat(x){return lead('Conversation','',B('bookmark/'+x.id,x.saved?'Unsave':'Save','Star')+L('assistant','New chat'))+x.turns.map(t=>`<div class="bubbleQ">${esc(t.q)}</div><div class="bubbleA">${text(t.body)}<div class="actions">${t.refs.map(([u,n],i)=>link(u,'['+(i+1)+'] '+esc(n),'see')).join('')}</div></div>`).join('')}
function referrals(){
 const placed=d.refs.filter(x=>person(x.pid)?.stage==='Hired')
 if(page==='refer')return formCard('Refer a candidate',F('refer',input('name','Candidate name')+input('email','Candidate email','','email')+select('job','Position',choices(openJobs()))+input('by','Referred by',db.profile.name)+area('why','Relevant experience','',true),'Add referral'))
 if(page==='requests')return grid(card('Request a referral',F('request',select('job','Position',choices(openJobs()))+input('email','Colleague email','','email')+area('body','Request','Would you recommend someone for this opening?',true)+hint('Saved locally. No email is sent.'),'Save request')),card('Request drafts',rows(d.requests,x=>row(job(x.job).title,x.email,B('request/'+x.id,'Preview')))))
 if(page==='partner-program'||page==='earnings')return lead('VERA referral program','Sample partner rewards only. No payments or invitations are issued.')+grid(card('Refer a company',F('partner',input('company','Company')+input('email','Contact email','','email'),'Record referral')),card('Partner earnings · '+currency(d.partners.filter(x=>x.converted).length*100),rows(d.partners,x=>row(x.company,x.email,x.converted?tag('$100 earned'):B('convert/'+x.id,'Simulate signup')))))
 const table=card(page==='rewards'?'Employee rewards · $250 per hire (demo)':'Referral tracking',rows(page==='rewards'?placed:d.refs,x=>{
 const p=person(x.pid);return row(p.name,job(p.job).title+' · '+x.by,tag(p.archived?'Archived':p.stage)+L('person/'+p.id,'Profile'),avatar(p.name))
 }))
 return lead('Employee referrals','Track candidates recommended by your team.',L('referrals/requests','Requests')+L('referrals/refer','Refer candidate','UserPlus',true))+(page==='overview'?metrics([['Referred',d.refs.length,'referrals/tracking'],['Requests',d.requests.length,'referrals/requests'],['Hired',placed.length,'referrals/rewards'],['Sample rewards',currency(placed.length*250),'referrals/rewards']]):'')+table
}


function letter(x){
 const p=person(x.pid),values={name:p.name,role:job(p.job).title,company:db.profile.company,start:x.start,deadline:x.deadline,salary:currency(+x.salary),sender:db.profile.name}
 return x.body.replace(/\{(\w+)\}/g,(m,k)=>Object.hasOwn(values,k)?values[k]:m)
}
function offers(){
 const x=find(d.offers)
 if(page==='templates')return lead('Offer templates','',P('letter','New template','Plus'))+rows(d.letters,t=>card(t.title,text(t.body),B('letter/'+t.id,'Edit')+L('offers/create/'+t.id,'Use template')))
 if(page==='create'){
 let draft=x?.status==='Draft'?x:null,t=find(d.letters,draft?.letter||id)||d.letters[0]
 return lead('Create offer','Prepare a draft and submit it for approval.')+grid(card('Offer details',F('offer',select('pid','Candidate',active().filter(p=>p.stage!=='Hired').map(p=>[p.id,p.name+' · '+job(p.job).title]),draft?.pid||id)+num('salary','Annual salary (USD)',draft?.salary||60000)+input('deadline','Decision deadline',draft?.deadline||today(7),'date')+input('start','Start date',draft?.start||today(21),'date')+select('letter','Template',choices(d.letters),t.id)+area('body','Offer letter',draft?.body||t.body,true),'Save draft')),card('Letter preview','<article id="letterPreview"></article>'))
 }
 if(page==='hired')return lead('Hired candidates')+card('Hires',rows(active().filter(p=>p.stage==='Hired'),p=>row(p.name,job(p.job).title,L('person/'+p.id,'Profile'),avatar(p.name))))
 if(x){
 const actions={Draft:['Submit'],Pending:['Approve','Return'],Approved:['Simulate send'],Sent:['Record acceptance','Record decline']}
 return lead(person(x.pid).name,'Offer · '+x.status,L('offers','All offers')+(x.status==='Draft'?L('offers/create/'+x.id,'Edit draft'):'')+B('downloadLetter/'+x.id,'Download','Download'))+
 grid(card('Offer letter',text(x.final||letter(x))),card('Approval workflow',text('Reviewer: '+(find(d.members,x.reviewer)?.name||db.profile.name)+'\nNo external delivery or signature service is connected.')+'<div class="opActions">'+(actions[x.status]||[]).map(a=>B('transition/'+x.id+'/'+a,a,'',a==='Return'||a==='Record decline'?'btn':'btn primary')).join('')+'</div>')+card('History',rows(x.log,l=>row(l.action,l.by+' · '+l.date))))
 }
 const pending=d.offers.filter(x=>x.status==='Pending')
 return lead(page==='approvals'?'Offer approvals':'Offers','',L('offers/templates','Templates')+L('offers/create','Create offer','Plus',true))+
 (page==='overview'?metrics([['All offers',d.offers.length,'offers/tracking'],['Pending approval',pending.length,'offers/approvals'],['Accepted',d.offers.filter(x=>x.status==='Accepted').length,'offers/tracking'],['Total hires',active().filter(p=>p.stage==='Hired').length,'offers/hired']]):'')+
 card('Offer tracking',rows(page==='approvals'?pending:d.offers,x=>row(person(x.pid).name,job(person(x.pid).job).title+' · '+currency(x.salary)+' · Due '+x.deadline,tag(x.status)+L('offers/tracking/'+x.id,'Open'),avatar(person(x.pid).name)),'No offers in this view.'))
}

function preview(){
 const out=$('#letterPreview')
 if(out){let x=Object.fromEntries(new FormData(out.closest('.opGrid').querySelector('form')));out.textContent=x.pid?letter(x):'No candidates available.'}
}
const latestHire=p=>p.hired||d.offers.find(x=>x.pid===p.id&&x.status==='Accepted')?.log[0].date||p.history.find(x=>x.text==='Moved to Hired')?.date
function dataset(key,role='',since=''){
 let a=active().filter(p=>(!role||p.job===role)&&(!since||p.date>=since)),hires=a.filter(p=>p.stage==='Hired')
 const count=(arr,fn)=>Array.from(new Set(arr.map(fn))).map(k=>[k,arr.filter(x=>fn(x)===k).length])
 if(key==='funnel')return [['Current stage','Candidates'],...stages.map(s=>[s,a.filter(p=>p.stage===s).length])]
 if(key==='sourcing')return [['Source','Candidates'],...count(a,p=>p.source||'Unspecified')]
 if(key==='interviews')return [['Meeting status','Sessions'],...count(db.events.filter(e=>(!role||(e.job||person(e.person)?.job)===role)&&(!since||e.date>=since)),e=>e.status||'Scheduled')]
 if(key==='recruiters')return [['Reviewer','Review decisions'],...count((db.recruiting?.history||[]).filter(x=>(!role||person(x.pid)?.job===role)&&(!since||x.date>=since)),x=>x.by)]
 if(key==='time-to-hire')return [['Candidate','Days to hire'],...hires.filter(latestHire).map(p=>[p.name,Math.round((Date.parse(latestHire(p))-Date.parse(p.date))/86400000)])]
 if(key==='cost-per-hire')return [['Position','USD per hire'],...db.jobs.filter(j=>(!role||role===j.id)&&d.costs[j.id]!=null&&hires.some(p=>p.job===j.id)).map(j=>[j.title,+(d.costs[j.id]/hires.filter(p=>p.job===j.id).length).toFixed(2)])]
 return [['Position','Candidates'],...count(a,p=>job(p.job).title)]
}
const reportTypes=['Positions','Funnel','Sourcing','Interviews','Recruiters','Time to hire','Cost per hire']
function bars(table){
 let [labels,...values]=table,max=Math.max(...values.map(x=>x[1]),1)
 return card(labels.join(' · '),rows(values,([k,v])=>`<div class="opBarChart"><span>${esc(k)}</span><div><i style="width:${100*v/max}%"></i></div><b>${v}</b></div>`,'No recorded data for this measure yet.'))
}
function reports(){
 const x=find(d.reports)
 if(page==='analyst')return lead('Reporting assistant','Use a local count or ask about a pipeline stage.')+F('analyst',area('question','Question','How many candidates are in the pipeline?',true),'Run query')+hint('Opens the VERA assistant with the result and data source.')
 if(page==='builder')return formCard('Custom report',F('report',input('title','Report name')+select('measure','Measure',reportTypes.map(t=>[slug(t),t]))+select('role','Position',[['','All positions'],...choices(db.jobs)])+input('since','Since (optional)', '', 'date',false)+hint('Uses application date for candidates, meeting date for interviews and decision date for reviews.'),'Save and run'))
 if(page==='exports')return lead('Export center','Download a CSV snapshot from this browser.')+card('Standard reports',reportTypes.map(t=>row(t,'All positions',B('csv/'+slug(t),'CSV','Download'))).join(''))+card('Custom reports',rows(d.reports,x=>row(x.title,x.since,B('csv/'+x.id,'CSV','Download'))))
 if(page==='saved'&&!x)return lead('Saved reports','',L('reports/builder','Build report','Plus',true))+card('Custom reports',rows(d.reports,x=>row(x.title,job(x.role)?.title||'All jobs',L('reports/saved/'+x.id,'Run')+B('csv/'+x.id,'CSV'))))
 const a=active(),hires=a.filter(p=>p.stage==='Hired')
 if(page==='overview')return lead('Recruiting analytics','Live totals from this browser’s workspace.',L('reports/exports','Export','Download')+L('reports/builder','Build report','Plus',true))+
 metrics([['Candidates',a.length,'candidates'],['Interviews',db.events.filter(e=>e.status==='Completed').length,'reports/interviews'],['Open roles',openJobs().length,'jobs'],['Hires',hires.length,'offers/hired']])+grid(card('Applications · last 14 days',chart(14))+bars(dataset('positions')),bars(dataset('funnel'))+bars(dataset('sourcing')))
 const measure=x?.measure||page,table=dataset(measure,x?.role,x?.since)
 const notes={'time-to-hire':'Only hires with a recorded hire date are included.','cost-per-hire':'Recorded spend divided by hires. Jobs without spend or hires are excluded.','funnel':'Current stage distribution for active candidates.','recruiters':'Counts recorded application review decisions.','sourcing':'Existing profiles without a recorded channel are grouped under Unspecified.'}
 return lead(x?.title||reportTypes.find(t=>slug(t)===measure)||'Report',notes[measure]||'Workspace data',B('csv/'+(x?.id||measure),'Export CSV','Download'))+bars(table)+(measure==='cost-per-hire'?formCard('Record total spend',F('cost',select('job','Position',choices(db.jobs))+num('cost','Recruiting costs (USD)',0),'Save total')):'')
}
function team(){
 const m=find(d.members)
 if(page==='invitations')return grid(card('Invite a teammate',F('invite',input('name','Name')+input('email','Work email','','email')+select('role','Role',Object.keys(d.roles),'Recruiter')+select('department','Department',d.departments)+hint('Invitations are simulated locally. No account is created.'),'Create invitation')),card('Invitations',rows(d.invites,i=>row(i.name,i.email,i.accepted?tag('Joined'):B('join/'+i.id,'Simulate join')))))
 if(page==='departments')return lead('Departments','',P('department','New department','Plus'))+card('Organization',d.departments.map(t=>row(t,d.members.filter(m=>m.department===t).length+' members')).join(''))
 if(page==='permissions')return lead('Roles & permissions','Planning settings only. No access control is enforced in this demo.')+rows(Object.entries(d.roles),([k,v])=>card(k,F('role/'+k,area('description','Allowed actions',v,true))))
 if(page==='tasks')return grid(card('Assign a shared task',F('task',input('title','Task')+select('member','Owner',memberOptions())+input('date','Due date',today(),'date'),'Assign task')),card('Shared tasks',rows(db.tasks.filter(x=>x.member),x=>row(x.title,find(d.members,x.member)?.name+' · '+x.date,B('complete/'+x.id,x.done?'Reopen':'Complete')))))
 if(page==='workflows')return formCard('Offer approval workflow',F('workflow',select('reviewer','Default reviewer',memberOptions(),d.settings.reviewer)+hint('New offers are assigned to this reviewer. Approval actions are simulated in one shared workspace.')))
 if(m)return formCard('Member profile',F('member/'+m.id,input('name','Name',m.name)+input('email','Email',m.email,'email',false)+select('department','Department',d.departments,m.department)+(m.id==='owner'?hint('Workspace owner · Admin'):select('role','Role',Object.keys(d.roles),m.role))))
 return lead('Team members',db.profile.company,L('team/invitations','Invite teammate','UserPlus',true))+card('People',rows(d.members,x=>row(x.name,x.department+' · '+(x.email||'Local profile'),tag(x.role)+L('team/members/'+x.id,'Manage'),avatar(x.name))))
}
function settings(){
 const p=db.profile,s=d.settings
 const fields={
 profile:()=>input('name','Display name',p.name)+input('role','Job title',p.role)+input('email','Contact email',d.members[0].email,'email',false),
 workspace:()=>input('company','Company',p.company)+input('workspace','Workspace name',p.workspace)+select('focus','Landing page',[['home','Home'],['calls','Calls'],['tasks','Tasks'],['calendar','Calendar'],['alden','Alden']],p.focus||'calls'),
 branding:()=>input('color','Careers accent',p.color,'color')+area('intro','Careers introduction',p.intro)+L('careers','Preview careers page'),
 notifications:()=>check('badges','Show unread indicator',s.badges!==false)+hint('Activity is still available from the bell.'),
 email:()=>input('sender','Sender name',s.sender||p.name)+area('signature','Draft signature',s.signature)+hint('Used in personalized outreach templates. Email delivery is disabled.'),
 calendar:()=>input('timezone','Preferred time zone',s.timezone)+select('minutes','Default interview duration',['15','30','45','60','90'],s.minutes||'30')+hint('Preference only. The calendar uses your device time zone.'),
 'ai-preferences':()=>select('depth','Maximum source excerpts',['1','2','3','4','5'],String(s.depth||3))+L('alden/configuration','Agent configuration'),
 pipeline:()=>area('stages','Pipeline stages in order',s.stages.join('\n'),true)+hint('Reorder existing stages, one per line. The board uses this order.'),
 privacy:()=>check('consent','Ask for consent confirmation before attaching recordings',s.consent)+hint('Local demo data is shared across sessions in this browser. Use sample data only.'),
 retention:()=>select('days','Document review interval (days)',['30','90','180','365'],String(s.days))+hint('Review dates are shown in the document library. No data is automatically deleted.'),
 subscription:()=>select('plan','Preview plan',['Starter','Team','Scale'],s.plan)+hint('Simulation only. No charges or plan limits apply.'),
 billing:()=>input('billing','Billing contact',s.billing,'email')+hint('No invoices issued. This workspace is not connected to a payment service.'),
 support:()=>input('subject','Subject')+area('body','Support request','',true)+hint('Drafts stay on this device. No support message is sent.')
 }
 if(page==='security')return lead('Account security')+card('This browser',text('Local demo session. Authentication, password management and remote session revocation require a backend.')+row('Leave workspace','Saved data stays in this browser.','<a class="btn" href="sign-in.html">Leave demo</a>')+row('Reset local data','Remove demo records including recordings.','<button class="btn" data-act="reset">Reset</button>'))
 if(page==='audit')return lead('Audit log','Local activity history. This log is editable in browser storage.')+card('Events',rows(db.log,x=>row(x.text,x.date+' · '+(x.by||'Workspace'))))
 if(page==='usage')return lead('Usage & credits','No credits are charged in local mode.')+card('Workspace usage',row('Agent runs',d.agents.filter(x=>x.status==='Completed').length)+row('Indexed documents',d.docs.length)+row('Conversations',d.chats.length)+row('Outreach messages',db.recruiting?.messages.length||0)+row('Billable credits','0'))
 const k=Object.hasOwn(fields,page)?page:'profile'
 return lead(menus.settings.find(t=>slug(t)===k))+card('Preferences',F('settings/'+k,fields[k](),k==='support'?'Save draft':'Save changes'))+(k==='support'?card('Drafts',rows(d.tickets,x=>row(x.subject,x.body))):'')
}


function commit(name,path){
 save(name,path||r+'/'+page);modal.close()
 if(path)go(path);else render()
}
function action(code){
 const [k,v,a]=code.split('/')
 const x=find(d.agents,v),o=find(d.offers,v)
 switch(k){
 case 'example':$('[name=goal]').value=job($('[name=job]').value).title;return
 case 'prompt':$('[name=question]').value='How many candidates are in screening?';return
 case 'approve':{
 if(!x||x.status!=='Pending')return
 const words=tokens(x.keywords)
 x.results=active().filter(p=>p.stage!=='Hired'&&words.every(t=>[p.name,p.skills,p.resume,job(p.job).title,job(p.job).location].join(' ').toLowerCase().includes(t))).slice(0,x.limit).map(p=>p.id)
 if(x.project&&x.results.length){
 if(!db.recruiting)throw Error('Recruiting must be initialized')
 x.projectId=uid();db.recruiting.projects.unshift({id:x.projectId,name:'Alden · '+x.goal.slice(0,72),ids:x.results.slice()})
 }
 x.status='Completed';return commit('Alden search approved · '+x.results.length+' matches','alden/results/'+v)
 }
 case 'decline':x.status='Dismissed';return commit('Alden plan dismissed','alden/tasks/'+v)
 case 'bookmark':{let c=find(d.chats,v);c.saved=!c.saved;return commit('Conversation updated')}
 case 'removeDoc':return popup('Delete document?',text('Saved conversations keep their previously retrieved excerpts.')+'<div class="opActions">'+P('confirmDoc/'+v,'Delete document')+'</div>')
 case 'confirmDoc':d.docs=d.docs.filter(x=>x.id!==v);return commit('Document deleted','knowledge')
 case 'request':return popup('Referral request',text(find(d.requests,v).body))
 case 'convert':find(d.partners,v).converted=true;return commit('Partner signup simulated')
 case 'letter':{let t=find(d.letters,v||'_');return popup('Offer template',F('letter/'+(v||''),input('title','Template name',t?.title)+area('body','Template text',t?.body||offerText,true)))}
 case 'downloadLetter':return download('VERA-offer.txt',o.final||letter(o))
 case 'transition':{
 const next={Submit:'Pending',Approve:'Approved',Return:'Draft','Simulate send':'Sent','Record acceptance':'Accepted','Record decline':'Declined'}[a]
 if(!next||!o)return
 if(person(o.pid).archived||person(o.pid).stage==='Hired')return toast('Check the candidate status before changing this offer.')
 if(next==='Accepted'||next==='Declined')return popup(a+'?',F('response/'+v+'/'+next,area('note','Decision note','',true)+hint(next==='Accepted'?'This marks the candidate as hired in this workspace.':'The candidate stays in the pipeline until you update their stage.'),a))
 if(next==='Sent'){o.final=letter(o);move(person(o.pid),'Offer')}
 return changeOffer(o,next,a)
 }
 case 'csv':{
 const report=find(d.reports,v)
 const table=dataset(report?.measure||v,report?.role,report?.since)
 const quote=y=>'"'+String(y).replace(/^[\s]*[=+@-]/,"'$&").replaceAll('"','""')+'"'
 return download('VERA-'+(report?.measure||v)+'.csv',table.map(line=>line.map(quote).join(',')).join('\r\n'),'text/csv;charset=utf-8')
 }
 case 'department':return popup('New department',F('department',input('title','Department name'),'Create'))
 case 'join':{let m=find(d.invites,v);if(!m.accepted){m.accepted=true;d.members.push({...m})}return commit('Team invitation accepted locally','team/members')}
 case 'complete':{let t=find(db.tasks,v);t.done=!t.done;return commit('Shared task updated')}
 }
}
function changeOffer(o,status,action){
 o.status=status;o.log.unshift({action,date:today(),by:db.profile.name})
 const p=person(o.pid);p.history.unshift({date:today(),text:'Offer · '+action})
 commit('Offer for '+p.name+' · '+status,'offers/tracking/'+o.id)
}
async function submit(f){
 const [k,v,a]=f.dataset.operation.split('/'),data=new FormData(f),x=Object.fromEntries(data)
 const warn=t=>{let el=f.querySelector('.opWarn');if(!el){el=document.createElement('p');el.className='opWarn';el.setAttribute('role','alert');f.append(el)}el.textContent=t}
 for(const field of f.querySelectorAll('[required]'))if(!field.value.trim()){field.focus();return warn('Complete all required fields.')}
 switch(k){
 case 'agent':{
 if(!job(x.job)||!tokens(x.goal).length)return warn('Choose a job and include a role or skill in your search.')
 const task={...x,id:uid(),keywords:x.goal,date:today(),limit:+d.settings.limit,project:d.settings.project,status:'Pending'}
 d.agents.unshift(task);return commit('Alden plan created','alden/tasks/'+task.id)
 }
 case 'agentSettings':Object.assign(d.settings,{limit:+x.limit,project:data.has('project')});break
 case 'ask':case 'analyst':{
 let c=k==='ask'&&find(d.chats)
 if(!c){c={id:uid(),title:x.question.slice(0,72),turns:[],date:today()};d.chats.unshift(c)}
 c.turns.push({q:x.question,...answer(x.question)})
 commit('Assistant query recorded','assistant/chat/'+c.id)
 requestAnimationFrame(()=>$('.bubbleA:last-of-type')?.scrollIntoView({block:'center'}));return
 }
 case 'doc':{
 let body=x.body.trim()
 if(x.file.size){
 f.querySelector('button').disabled=true
 try{body=await extract(x.file)}catch{return warn('Choose a readable TXT or text-based PDF under 5 MB.')}
 finally{f.querySelector('button').disabled=false}
 }
 if(!f.isConnected)return
 if(!body)return warn('Add text or choose a readable file.')
 if(d.docs.reduce((n,t)=>n+t.body.length,body.length)>600000)return warn('Local document capacity reached. Remove an unused document first.')
 const doc={id:uid(),title:x.title.trim()||x.file.name||'Untitled document',body,date:today()}
 d.docs.unshift(doc);return commit('Document indexed','knowledge/library')
 }
 case 'refer':{
 if(!job(x.job))return warn('Create an open job first.')
 if(db.people.some(p=>p.email?.toLowerCase()===x.email.trim().toLowerCase()&&p.job===x.job))return warn('This email already appears on this job.')
 const p=add({name:x.name,email:x.email,job:x.job,source:'Employee referral',skills:'',resume:'',history:[{text:'Referred by '+x.by+' · '+x.why,date:today()}]})
 d.refs.unshift({pid:p.id,by:x.by});return commit('Referral added','referrals/tracking')
 }
 case 'request':if(!job(x.job))return warn('Create a job first.');d.requests.unshift({...x,id:uid()});break
 case 'partner':d.partners.unshift({...x,id:uid()});break
 case 'letter':if(v)Object.assign(find(d.letters,v),x);else d.letters.push({...x,id:uid()});break
 case 'offer':{
 if(!person(x.pid))return warn('Choose a candidate.')
 if(x.start<x.deadline||x.deadline<today())return warn('Choose a future deadline on or before the start date.')
 if(d.offers.some(o=>o.id!==id&&o.pid===x.pid&&!['Declined','Accepted'].includes(o.status)))return warn('This candidate already has an open offer.')
 const edit=find(d.offers)
 if(edit?.status==='Draft'){Object.assign(edit,x);return changeOffer(edit,'Draft','Draft updated')}
 const o={...x,id:uid(),status:'Draft',reviewer:d.settings.reviewer||'owner',log:[{date:today(),action:'Created',by:db.profile.name}]}
 d.offers.unshift(o);return commit('Offer drafted','offers/tracking/'+o.id)
 }
 case 'response':{
 const o=find(d.offers,v)
 if(!o||o.status!=='Sent')return
 if(a==='Accepted'){const p=person(o.pid);p.archived=false;move(p,'Hired')}
 return changeOffer(o,a,a+' · '+x.note)
 }
 case 'report':{const spec={...x,id:uid()};d.reports.unshift(spec);return commit('Report saved','reports/saved/'+spec.id)}
 case 'cost':d.costs[x.job]=+x.cost;break
 case 'invite':if([...d.members,...d.invites].some(y=>y.email.toLowerCase()===x.email.toLowerCase()))return warn('This email already has a profile or invitation.');d.invites.unshift({...x,id:uid()});break
 case 'member':Object.assign(find(d.members,v),x);if(v==='owner')db.profile.name=x.name;break
 case 'department':if(d.departments.includes(x.title))return warn('Department already exists.');d.departments.push(x.title);break
 case 'role':d.roles[v]=x.description;break
 case 'workflow':d.settings.reviewer=x.reviewer;break
 case 'task':db.tasks.unshift({...x,id:uid(),done:false});break
 case 'settings':
 if(v==='profile'){d.members[0].email=x.email;db.profile.name=x.name;db.profile.role=x.role}
 else if(['workspace','branding'].includes(v))Object.assign(db.profile,x)
 else if(v==='pipeline'){
 const order=x.stages.split('\n').map(z=>z.trim()).filter(Boolean)
 if(order.length!==stages.length||!stages.every(s=>order.includes(s)))return warn('Use each existing stage exactly once.')
 d.settings.stages=order
 }
 else if(v==='support')d.tickets.unshift(x)
 else if(v==='notifications')d.settings.badges=data.has('badges')
 else if(v==='privacy')d.settings.consent=data.has('consent')
 else Object.assign(d.settings,x)
 break
 }
 toast('Saved locally');commit('Updated '+r+' · '+page)
}
document.addEventListener('submit',e=>{
 if(!e.target.matches('[data-operation]'))return
 e.preventDefault();e.stopImmediatePropagation();submit(e.target)
},true)
document.addEventListener('click',e=>{
 let b=e.target.closest('[data-op]')
 if(b)action(b.dataset.op)
})
document.addEventListener('input',e=>{if(e.target.closest('[data-operation=offer]'))preview()})
document.addEventListener('change',e=>{
 if(e.target.name==='letter'&&e.target.closest('[data-operation=offer]')){
 e.target.form.elements.body.value=find(d.letters,e.target.value).body;preview()
 }
})
return {routes:Object.keys(menus),view,preview}
}

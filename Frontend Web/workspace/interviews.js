function createInterviews({store,person,job,active,move,save,go,render,ic,esc,avatar,link,input,area,select,options,empty,uid,today,fmt,popup,modal,toast}){
 const $=s=>document.querySelector(s),all=s=>Array.from(document.querySelectorAll(s))
 const routes=['screening','interviews']
 const kinds={screening:'Screening',interviews:'Interview',intake:'Intake meeting',debrief:'Candidate debrief'}
 const menu={
 screening:[['overview','Overview'],['sessions','Sessions'],['invitations','Invitations'],['results','Results'],['library','Recordings & transcripts'],['templates','Templates']],
 interviews:[['overview','Overview'],['sessions','Interviews'],['library','Calls library'],['feedback','Feedback'],['intake','Intake'],['debrief','Debriefs'],['templates','Templates']]
 }
 const detailTabs=[['details','Details'],['prep','Preparation'],['live','Session'],['media','Recording'],['transcript','Transcript'],['notes','Notes'],['score','Scorecard'],['feedback','Feedback']]
 let db,route,page,id,screen,session,fileURL,timer
 const kind=e=>e.kind||(/screen/i.test(e.title)?'screening':'interviews')
 const root=e=>kind(e)==='screening'?'screening':'interviews'
 const state=e=>e.status||'Scheduled'
 const path=(e,view='details')=>root(e)+'/'+view+'/'+e.id
 const who=e=>person(e.person)?.name||e.team||'Hiring team'
 const role=e=>job(e.job||person(e.person)?.job)
 const stamp=e=>fmt(e.date,true)+' · '+e.time
 const B=(k,t,i='',c='btn')=>`<button type="button" class="${c}" data-session="${k}">${i?ic(i,16):''}${t}</button>`
 const L=(url,t,i='',primary=false)=>link(url,(i?ic(i,16):'')+t,primary?'btn primary':'btn')
 const F=(k,fields,label,other='')=>`<form data-session-form="${k}">${fields}<div class="actions">${other}<button type="submit" class="btn primary">${label}</button></div></form>`
 const bar=(t,actions='')=>`<div class="sbar"><h1>${t}</h1><div class="actions">${actions}</div></div>`
 const panel=(t,body,actions='')=>`<section class="sp"><div class="sbar"><h2>${t}</h2>${actions}</div>${body}</section>`
 const badge=t=>`<span class="status" data-state="${t}">${t}</span>`
 const note=t=>`<div class="sbody">${esc(t)}</div>`
 const questionList=a=>`<ol class="qList">${a.map(q=>'<li>'+esc(q)+'</li>').join('')}</ol>`
 const qlines=t=>(t||'').split('\n').map(x=>x.trim()).filter(Boolean)
 const guide=(type,j)=>{
 let skill=j?.skills?.split(',')[0]||({Design:'prototyping',Engineering:'testing',Marketing:'campaign measurement',Operations:'prioritization'}[j?.team]||'collaboration')
 switch(type){
 case 'screening':return ['Which project best demonstrates your experience with '+skill+'?','What part did you own, and how did you measure the result?','What would you like to learn about this role?']
 case 'intake':return ['What should this hire accomplish in the first 90 days?','What evidence would demonstrate success in '+skill+'?','Who owns each interview stage?']
 case 'debrief':return ['What evidence did we collect against the role criteria?','Where do interviewers disagree?','What remains to be verified, and by whom?']
 default:return ['Walk me through a recent decision involving '+skill+'.','Which alternatives did you consider and why?','What changed for the people using your work?','What would you do differently today?']
 }
 }
 const questions=e=>e.questions||guide(kind(e),role(e))
 function init(){
 db=store()
 if(db.sessionTemplates)return
 db.sessionTemplates=Object.keys(kinds).map(k=>({id:uid(),kind:k,title:kinds[k]+' guide',questions:guide(k)}))
 for(const [i,k] of ['screening','interviews'].entries()){
 const p=person(i?'p2':'p1')
 if(!p)continue
 const q=guide(k,job(p.job)),responses=i?['I used a clickable prototype to compare two onboarding flows.','We tested a checklist and a guided tour with five users.','Four users finished the revised flow without support.','I would include keyboard testing in the first round.']:['I prototyped a mobile checkout with the payments team.','I owned the field layout and compared completion rates.','How does the team plan research with customers?']
 db.events.push({id:uid(),person:p.id,kind:k,title:i?'Design case study':'Portfolio screening',date:today(-i-1),time:'10:30',minutes:'30',team:db.profile.name,status:'Completed',questions:q,answers:responses,transcript:q.map((x,n)=>'Interviewer: '+x+'\n'+p.name+': '+responses[n]).join('\n\n'),notes:responses.slice(0,2).join('\n'),feedback:[]})
 }
 save()
 }
 function history(e,text){
 const p=person(e.person)
 if(p)p.history.unshift({date:today(),text:e.title+' · '+text})
 save(who(e)+' · '+text,path(e))
 }
 const sorted=list=>list.slice().sort((a,b)=>(a.date+a.time).localeCompare(b.date+b.time))
 const rows=(items,target='details')=>items.map(e=>link(path(e,target),`<time><b>${e.time}</b><small>${fmt(e.date)}</small></time>${avatar(who(e))}<div class="grow"><strong>${esc(who(e))}</strong><small>${esc(e.title)}</small></div><div class="rolecol">${esc(role(e)?.title||kinds[kind(e)])}</div>${badge(state(e))}${ic('ChevronRight',16)}`,'sessionRow')).join('')||empty('No sessions in this view.')
 const sample=()=>link('calls',ic('Video')+'<strong>Daniel Okafor</strong><small>Final-stage interview · Sample call</small>'+ic('ArrowUpRight'),'sampleCall')
 const create=(type=route,p='')=>L(route+'/new/'+(p||type),type==='screening'?'Create screening':type==='interviews'?'Schedule interview':'New '+kinds[type].toLowerCase(),'Plus',true)
 function overview(){
 let list=sorted(db.events.filter(e=>root(e)===route)),open=list.filter(e=>!['Completed','Cancelled'].includes(state(e))),done=list.filter(e=>state(e)==='Completed').reverse()
 const awaiting=done.filter(e=>screen?!e.score:!e.feedback?.length)
 const waiting=screen?active().filter(p=>p.stage==='Screening'&&!list.some(e=>e.person===p.id&&state(e)!=='Cancelled')):[]
 const metrics=screen?[['Scheduled',open.filter(e=>state(e)==='Scheduled'),'sessions'],['Invited',open.filter(e=>state(e)==='Invited'),'invitations'],['In progress',open.filter(e=>state(e)==='Live'),'sessions'],['Completed',done,'results']]:[['Today',open.filter(e=>e.date===today()),'sessions'],['Upcoming',open.filter(e=>e.date>today()),'sessions'],['Completed',done,'library'],['Feedback due',awaiting,'feedback']]
 if(page==='templates')return bar(screen?'Screening templates':'Interview templates',B('template','New template','Plus','btn primary'))+`<div class="cards">${db.sessionTemplates.filter(t=>root(t)===route).map(t=>panel(esc(t.title),questionList(t.questions)+`<div class="sfoot">${B('template/'+t.id,'Edit','Pencil')}${L(route+'/new/'+t.id,'Use template','ArrowRight')}</div>`,badge(kinds[t.kind]))).join('')||empty('Create a reusable question guide.')}</div>`
 if(page==='library')return bar(screen?'Screening library':'Calls library')+(screen?'':sample())+panel('Recordings & transcripts',rows(list.filter(e=>e.recording||e.transcript||state(e)==='Completed').reverse(),'media'))
 if(page==='invitations')return bar('Screening invitations',create())+panel('Prepare or review invitations',rows(open,'invite'))+panel('Invitation history',rows(list.filter(e=>e.invitation).reverse(),'invite'))
 if(page==='results')return bar('Screening results')+panel('Completed screenings',rows(done,'notes'))
 if(page==='feedback')return bar('Interview feedback')+panel('Awaiting feedback',rows(awaiting,'feedback'))+panel('Submitted feedback',rows(done.filter(e=>e.feedback?.length),'feedback'))
 if(['intake','debrief'].includes(page))return bar(page==='intake'?'Intake meetings':'Candidate debriefs',create(page))+panel('Meetings',rows(list.filter(e=>kind(e)===page)))
 if(page==='sessions')return bar(screen?'Screening sessions':'Interviews',create())+`<div class="sfilters"><input type="search" id="sessionSearch" placeholder="Search by candidate, role or meeting" aria-label="Search sessions"><select id="sessionFilter" aria-label="Session status">${options(['All statuses','Scheduled','Invited','Live','Completed','Cancelled'])}</select></div>`+panel('All sessions','<div id="sessionRows">'+rows(list)+'</div>')
 const next=open.find(e=>state(e)==='Live')||open.find(e=>e.date+'T'+e.time>=new Date(Date.now()-new Date().getTimezoneOffset()*60000).toISOString().slice(0,16))||open[0]
 return bar(screen?'Screening':'Interviews',L('calendar','Calendar','CalendarDays')+create())+
 `<div class="sessionMetrics">${metrics.map(([t,a,k])=>link(route+'/'+k,`<span>${t}</span><strong>${a.length}</strong>`)).join('')}</div>
 <div class="sgrid"><div>${panel(screen?'Screening pipeline':'Interview schedule',rows(open),link(route+'/sessions','View all '+ic('ArrowRight',14),'see'))}
 ${screen&&waiting.length?panel('Waiting for screening',waiting.slice(0,5).map(p=>link('screening/new/'+p.id,avatar(p.name)+'<div class="grow"><strong>'+esc(p.name)+'</strong><small>'+esc(job(p.job)?.title)+'</small></div><span class="see">Schedule '+ic('CalendarPlus',16)+'</span>','sessionRow')).join(''),badge(waiting.length+' candidates')):''}
 ${panel('Recently completed',rows(done.slice(0,5),'notes'),link(route+'/library','Library '+ic('ArrowRight',14),'see'))}</div>
 <div>${next?`<div class="nextSession"><div class="flex">${ic(screen?'Phone':'Video')} ${state(next)==='Live'?'In progress':'Next session'}</div><h2>${esc(who(next))}</h2><p>${esc(next.title)}</p><small>${stamp(next)} · ${next.minutes||30} min</small>${L(path(next,'prep'),'Prepare','ClipboardList') }${link(path(next),'Details '+ic('ArrowRight',14),'flex')}</div>`:''}
 ${panel('Needs attention',rows(awaiting.slice(0,3),screen?'score':'feedback'),badge(screen?'Review':'Feedback'))}
 ${screen?L('candidates/Screening','Candidates in screening','Users'):sample()}</div></div>`
 }
 function editor(){
 let e=page==='edit'?session:null,t=db.sessionTemplates.find(x=>x.id===id)
 let type=e?kind(e):t?.kind||(['intake','debrief'].includes(id)?id:route)
 let p=e?person(e.person):person(type==='debrief'?location.hash.split('/')[3]:id),j=e?role(e):job(p?.job)
 let candidates=active().slice().sort((a,b)=>Number(b.stage===kinds[route])-Number(a.stage===kinds[route]))
 if(p&&!candidates.includes(p))candidates.unshift(p)
 let fields=input('title','Meeting title',e?.title||kinds[type])+(type==='intake'?select('job','Position',db.jobs.map(x=>[x.id,x.title]),j?.id):`<label>Candidate<select name="person" required ${e?'disabled':''}><option value="">Select a candidate</option>${options(candidates.map(x=>[x.id,x.name+' · '+job(x.job).title]),p?.id)}</select></label>`)+input('team','Interviewers',e?.team||db.profile.name)+`<div class="pair">${input('date','Date',e?.date||today(),'date') }${input('time','Start time',e?.time||'10:00','time')}</div>`+select('minutes','Duration in minutes',['15','30','45','60','90'],e?.minutes||db.operations?.settings.minutes||'30')+input('location','Meeting room or link',e?.location,'text',false)
 let guideFields=select('guide','Question template',[['','Custom questions'],...db.sessionTemplates.filter(x=>x.kind===type).map(x=>[x.id,x.title])],t?.id)+area('questions','Questions · one per line',(e?questions(e):t?.questions||guide(type,j)).join('\n'),true)+B('generate','Suggest role questions','Sparkles')+'<small>Local prompts based on the selected role. Suggestions append to your list.</small>'
 return bar((e?'Edit ':screen?'Create ':'Schedule ')+kinds[type].toLowerCase())+`<form data-session-form="schedule/${type}" class="booking"><div class="sgrid">${panel('Session details','<div class="sbody">'+fields+'</div>') }${panel('Question builder','<div class="sbody">'+guideFields+'</div>')}</div><div class="actions">${L(e?path(e):route,'Cancel')}<button type="submit" class="btn primary">${e?'Save changes':screen?'Create screening':'Schedule meeting'}</button></div></form>`
 }
 function tabsFor(e){
 const tabs=detailTabs.filter(([k])=>!['intake','debrief'].includes(kind(e))||k!=='score')
 if(screen)tabs.splice(1,0,['invite','Invitation'])
 return `<div class="rtabs">${tabs.map(([k,t])=>link(path(e,k),t,page===k?'selected':'')).join('')}</div>`
 }
 function details(e){
 const p=person(e.person),j=role(e),completed=state(e)==='Completed',cancelled=state(e)==='Cancelled'
 const begin=completed?L(path(e,'notes'),'Review notes','FileText',true):cancelled?'':state(e)==='Live'?L(path(e,'live'),'Resume session','Play',true):B('start','Start session','Play','btn primary')
 const info=panel('Session details',`<dl>${[['Position',j?.title],['Date',fmt(e.date,true)],['Local time',e.time+' · '+(e.minutes||30)+' min'],['Interviewers',e.team||db.profile.name],['Location',e.location||'Not specified']].map(([a,b])=>`<dt>${a}</dt><dd>${esc(b||'—')}</dd>`).join('')}</dl>`+`<div class="sfoot">${p?L('person/'+p.id,'View profile','UserRound'):''}${!completed&&!cancelled?B('cancel','Cancel session'):''}</div>`,badge(state(e)))
 let main
 if(page==='invite'){
 let message=e.invitation||'Hi '+who(e).split(' ')[0]+',\n\nWe would like to invite you to a screening for '+(j?.title||e.title)+' on '+stamp(e)+' ('+(e.minutes||30)+' minutes).'+(e.location?'\n\nLocation: '+e.location:'')+'\n\nBest,\n'+(e.team||db.profile.name)
 main=`<div class="sgrid">${panel('Screening invitation',completed||cancelled?note(message):F('invite',input('email','Recipient',e.email||p?.email,'email')+area('message','Invitation',message,true)+'<small>Local simulation. No email will be sent.</small>','Simulate invitation'))}${info}</div>`
 }else if(page==='live')main=live(e,begin)
 else if(page==='media'||page==='transcript')main=media(e)
 else if(page==='notes')main=notes(e)
 else if(page==='score'||page==='feedback')main=feedback(e)
 else{
 const prep=page==='prep'
 main=`<div class="sgrid"><div>${prep?panel('Preparation brief',note(j?.description||'No position selected.')+note('Candidate skills · '+(p?.skills||'No skills provided'))+note(p?.resume||'')):''}${panel(prep?'Interview guide':'Questions',questionList(questions(e)),!completed&&!cancelled?L(path(e,'edit'),'Edit','Pencil'):'')}
 ${completed?panel('Session summary',note(e.notes||'Open Notes to prepare a summary.'),L(path(e,'notes'),'Notes')):''}</div><div>${info}${screen&&!completed&&!cancelled?L(path(e,'invite'),'Prepare invitation','Mail'):''}</div></div>`
 }
 return link(route,'← '+(screen?'Screening':'Interviews'),'sback')+bar(esc(e.title)+' · '+esc(who(e)),page==='live'?'':begin)+tabsFor(e)+main
 }


 function live(e,begin){
 if(state(e)!=='Live')return panel(state(e),note('Use the session controls to open your interview guide.'),begin)
 const qs=questions(e),i=e.index||0
 return `<div class="sgrid"><div><div class="liveBox"><div class="sbar"><span>● Live workspace</span><time id="elapsed"></time></div><small>Question ${i+1} of ${qs.length}</small><h2>${esc(qs[i])}</h2><div class="actions">${i?B('prev','Previous','ChevronLeft'):''}${i<qs.length-1?B('next','Next question','ChevronRight'):''}</div></div>
 ${panel('Response',`<div class="sbody">${area('response','Type the response or paste an excerpt',e.answers?.[i])}<small>Saved locally as you type. No microphone or camera is active.</small></div>`)}
 </div><div>${panel('Notetaker','<div class="sbody">'+area('scratch','Private session notes',e.scratch)+'</div>'+questions(e).map((x,n)=>B('jump/'+n,(n+1)+'. '+esc(x),e.answers?.[n]?'CircleCheck':'MessageSquare',n===i?'jump on':'jump')).join(''))}
 ${B('finish','Finish session','Check','btn primary')}</div></div>`
 }
 function media(e){
 return `<div class="sgrid"><div>${panel('Session recording',`<div class="sbody"><div class="sessionPlayer">${e.recording?'<video controls playsinline></video>':ic('Video',38)+'<span>No recording attached</span>'}</div>
 ${e.recording?'<p>'+esc(e.recording)+'</p>'+B('removeMedia','Remove recording','Trash2'):''}
 <label>Attach a local recording<input type="file" id="attachSession" accept="video/*,audio/*"></label>
 <small>Use sample audio or video with permission. Files stay in this browser. Playback depends on browser support.</small>
 </div>`)}${panel('Session notes',note(e.notes||e.scratch||'No notes yet.'),L(path(e,'notes'),'Open notes'))}</div>
 ${panel('Transcript',F('transcript',area('transcript','Edit or paste transcript',e.transcript)+'<small>Generated from typed responses. Attached recordings are not transcribed automatically.</small>','Save transcript',B('download','Download','Download')))}</div>`
 }
 function notes(e){
 const answers=(e.answers||[]).map((x,i)=>x?`<div class="excerpt"><strong>${esc(questions(e)[i])}</strong><p>${esc(x)}</p></div>`:'').join('')
 return `<div class="sgrid"><div>${panel(screen?'Screening results':'Interview notes',F('notes',area('notes','Summary',e.notes)+area('next','Follow-up actions',e.next)+'<small>Draft uses the first sentence of each response or transcript paragraph. Review before saving.</small>','Save notes',B('summarize','Draft highlights','Sparkles')))}
 ${screen&&person(e.person)?.stage==='Screening'&&!person(e.person).archived&&state(e)==='Completed'?B('advance','Move candidate to Interview','ArrowRight','btn primary'):''}
 </div><div>${panel('Source material',note(e.scratch||'')+(answers||note(e.transcript||'No transcript yet.')),L(path(e,'transcript'),'Transcript'))}
 ${screen?L(path(e,'score'),'Review scorecard','ClipboardList'):''}</div></div>`
 }
 const rubrics=['Role knowledge','Problem solving','Communication','Collaboration']
 function feedback(e){
 const f=e.feedback||[],p=person(e.person)
 let form=page==='score'?F('score',rubrics.map((t,i)=>select('s'+i,t,['Not assessed','1 · Limited evidence','2 · Developing','3 · Meets expectations','4 · Strong evidence'],e.score?.['s'+i])).join('')+area('evidence','Evidence and examples',e.score?.evidence,true),'Save scorecard'):
 F('feedback',input('author','Reviewer',db.profile.name)+select('decision','Recommendation',['Discuss further','Progress','Do not progress','No recommendation'])+area('text','Feedback','',true),'Submit feedback')
 return `<div class="sgrid">${panel(page==='score'?'Evaluation scorecard':'Team feedback',form)}<div>
 ${e.score?panel('Scorecard',note(rubrics.map((x,i)=>x+' · '+e.score['s'+i]).join('\n')+'\n\n'+e.score.evidence)):''}
 ${panel('Reviewer notes',f.length?f.map(x=>`<div class="excerpt"><strong>${esc(x.author)} · ${esc(x.decision)}</strong><p>${esc(x.text)}</p><small>${x.date}</small></div>`).join(''):empty('No feedback yet.'))}
 ${p&&kind(e)!=='debrief'?L('interviews/new/debrief/'+p.id,'Plan debrief','Users'):''}</div></div>`
 }
 function stop(){clearInterval(timer);if(fileURL)URL.revokeObjectURL(fileURL);fileURL=null}
 function view(r,t,k){
 init();route=r;screen=r==='screening';page=t||'overview';id=k;session=db.events.find(x=>x.id===id&&root(x)===route)
 const body=page==='new'||page==='edit'&&session?editor():session?details(session):overview()
 return `<div class="sessions">${session&&page!=='edit'?'':`<div class="rtabs">${menu[r].map(([key,t])=>link(r+'/'+key,t,page===key?'selected':'')).join('')}</div>`}${body}</div>`
 }
 const recordingStore=()=>new Promise((resolve,reject)=>{
 const request=indexedDB.open('veraInterviewFiles',1)
 request.onupgradeneeded=()=>request.result.createObjectStore('recordings')
 request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error)
 })
 async function mediaOp(action,key,file){
 const conn=await recordingStore()
 try{return await new Promise((resolve,reject)=>{
 const tx=conn.transaction('recordings',action==='get'?'readonly':'readwrite'),files=tx.objectStore('recordings')
 const req=action==='put'?files.put(file,key):action==='clear'?files.clear():files[action](key)
 tx.oncomplete=()=>resolve(req.result);tx.onabort=()=>reject(tx.error)
 })}finally{conn.close()}
 }
 async function mount(){
 if($('#elapsed')){
 const tick=()=>{let n=Math.floor((Date.now()-session.started)/1000);$('#elapsed').textContent=Math.floor(n/60)+':'+String(n%60).padStart(2,'0')}
 tick();timer=setInterval(tick,1000)
 }
 let player=$('.sessionPlayer video')
 if(player){
 try{let file=await mediaOp('get',session.id);if(!player.isConnected)return;if(!file)throw Error()
 player.src=fileURL=URL.createObjectURL(file)}catch{toast('Recording unavailable. Attach the file again.')}
 }
 }
 function submit(e){
 const form=e.target,[k,type]=form.dataset.sessionForm.split('/'),data=Object.fromEntries(new FormData(form)),s=session
 for(let field of form.querySelectorAll('[required]'))if(!field.value.trim()){field.focus();return}
 if(data.questions&&!qlines(data.questions).length)return
 if(k==='template'){
 const t=db.sessionTemplates.find(x=>x.id===type)
 if(t)Object.assign(t,data,{questions:qlines(data.questions)})
 else db.sessionTemplates.push({...data,questions:qlines(data.questions),id:uid()})
 save();return render()
 }
 if(k==='schedule'){
 const record=s||{id:uid(),status:'Scheduled'}
 if(s&&['Completed','Cancelled'].includes(state(s)))return
 const qs=qlines(data.questions)
 if(s?.answers?.some(Boolean)&&qs.join('\n')!==questions(s).join('\n'))return toast('Keep the question order once responses are recorded.')
 Object.assign(record,data,{kind:type,questions:qs,index:0})
 if(!s)db.events.push(record)
 if(s?.invitation){delete s.invitation;if(s.status==='Invited')s.status='Scheduled'}
 history(record,s?'Meeting updated':'Meeting scheduled')
 return go(path(record))
 }
 if(k==='invite'){s.invitation=data.message;s.email=data.email;if(state(s)==='Scheduled')s.status='Invited';history(s,'Invitation simulated');toast('Saved locally. No email sent.')}
 if(k==='transcript'||k==='notes'){Object.assign(s,data);history(s,k==='notes'?'Notes saved':'Transcript updated')}
 if(k==='score'){s.score=data;history(s,'Scorecard saved')}
 if(k==='feedback'){s.feedback??=[];s.feedback.unshift({...data,date:today()});history(s,'Feedback added')}
 render()
 }
 function action(key){
 const [k,v]=key.split('/'),e=session
 if(k==='template'){
 const t=db.sessionTemplates.find(x=>x.id===v)
 return popup(t?'Edit template':'New template',F('template/'+(v||''),input('title','Template name',t?.title)+select('kind','Meeting type',Object.entries(kinds).filter(([code])=>root({kind:code})===route),t?.kind)+area('questions','Questions · one per line',t?.questions.join('\n'),true),'Save template'))
 }
 if(k==='generate'){
 const f=$('[data-session-form]').elements
 const j=job(f.job?.value||person(f.person?.value)?.job)
 if(!j)return toast('Select a candidate or role first.')
 f.questions.dataset.edited='true';f.questions.value=[...new Set([...qlines(f.questions.value),...guide($('[data-session-form]').dataset.sessionForm.split('/')[1],j),'What would success look like in the first month as '+j.title+'?'])].join('\n')
 return
 }
 if(!e)return
 if(k==='start'){
 e.answers??=[];e.status='Live';e.started=Date.now();history(e,'Session started');go(path(e,'live'));return
 }
 if(['jump','prev','next'].includes(k)){
 e.index=k==='jump'?+v:(e.index||0)+(k==='prev'?-1:1);save();return render()
 }
 if(k==='finish'||k==='cancel'||k==='advance'||k==='removeMedia'){
 const label={finish:'Finish session',cancel:'Cancel session',advance:'Move to Interview',removeMedia:'Remove recording'}[k]
 return popup(label,note(k==='finish'?'Typed responses will be combined into your transcript. Existing transcript text will be kept.':k==='removeMedia'?'This deletes the local recording from this browser.':'Confirm this change to the local workspace.')+'<div class="sfoot">'+B('confirm/'+k,label,'','btn primary')+'</div>')
 }
 if(k==='confirm'){
 modal.close()
 if(v==='finish'){
 e.status='Completed'
 const text=questions(e).map((x,i)=>'Interviewer: '+x+'\n'+who(e)+': '+(e.answers[i]||'No response recorded')).join('\n\n')
 e.transcript=[e.transcript,text].filter(Boolean).join('\n\n')
 history(e,'Session completed');return go(path(e,'notes'))
 }
 if(v==='cancel'){e.status='Cancelled';history(e,'Session cancelled')}
 if(v==='advance'){move(person(e.person),'Interview');return go('interviews/new/'+e.person)}
 if(v==='removeMedia')return mediaOp('delete',e.id).then(()=>{delete e.recording;save();render()}).catch(()=>toast('Unable to remove file.'))
 return render()
 }
 if(k==='summarize'){
 const field=$('[name=notes]'),text=(e.answers?.some(Boolean)?e.answers:(e.transcript||'').split('\n')).filter(Boolean).slice(0,10).map(x=>'• '+x.split(/(?<=[.!?])\s/)[0]).join('\n')
 if(!text)return toast('Add responses or a transcript first.')
 field.value=[field.value,text].filter(Boolean).join('\n');return
 }
 if(k==='download'){
 const value=$('[name=transcript]').value
 if(!value)return toast('Enter transcript text first.')
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([value],{type:'text/plain'}));a.download='transcript.txt';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
 }
 }
 document.addEventListener('click',e=>{const b=e.target.closest('[data-session]');if(b)action(b.dataset.session)})
 document.addEventListener('submit',e=>{if(e.target.matches('[data-session-form]')){e.preventDefault();e.stopImmediatePropagation();submit(e)}},true)
 document.addEventListener('input',e=>{
 const t=e.target
 if(t.name==='questions')t.dataset.edited='true'
 if(t.closest('.liveBox')||t.closest('.sessions')&&page==='live'){
 if(t.name==='response')session.answers[session.index||0]=t.value
 if(t.name==='scratch')session.scratch=t.value
 save()
 }
 if(t.id==='sessionSearch'||t.id==='sessionFilter'){
 let q=$('#sessionSearch').value.toLowerCase(),v=$('#sessionFilter').value
 $('#sessionRows').innerHTML=rows(sorted(db.events.filter(s=>root(s)===route&&(v==='All statuses'||state(s)===v)&&[s.title,who(s),role(s)?.title].join(' ').toLowerCase().includes(q))))
 }
 })
 document.addEventListener('change',async e=>{
 const t=e.target
 if(t.name==='person'&&t.closest('.booking')&&!t.form.elements.guide.value){
 const field=t.form.elements.questions
 if(!field.dataset.edited)field.value=guide(t.form.dataset.sessionForm.split('/')[1],job(person(t.value)?.job)).join('\n')
 }
 if(t.name==='guide'&&t.closest('.sessions')){
 const template=db.sessionTemplates.find(x=>x.id===t.value)
 if(template)t.form.elements.questions.value=template.questions.join('\n')
 }
 if(t.id==='attachSession'&&t.files[0]){
 if(db.operations?.settings.consent&&!confirm('Do you have permission to store this recording locally?')){t.value='';return}
 const file=t.files[0],s=session
 if(!/^(audio|video)\//.test(file.type))return toast('Choose audio or video.')
 try{await mediaOp('put',s.id,file);s.recording=file.name;history(s,'Recording attached');if(t.isConnected)render()}catch{toast('Recording could not be saved. Check browser storage.')}
 }
 })
 return {routes,view,stop,mount,path,init,clear:()=>mediaOp('clear').catch(()=>toast('Browser recording storage unavailable.'))}
}

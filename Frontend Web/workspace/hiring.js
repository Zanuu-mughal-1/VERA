function createHiring({ic,link,iconBtn,popup,toast,modal}){
 const months=['Jan','Feb','Mar','Apr','May']
 // The supplied example is a fixed reporting snapshot through May 2026.
 const counts=[29,55,72,89,203]
 const decisions=['Strong Yes','Yes','Maybe','No','Strong No']
 const departments=['Sales US','Engineering','Marketing','Product']
 const colors=['#00bc7d','#5fc995','#f3c24a','#ef8a50','#e6604f']
 let period='12',summary=''
 const total=a=>a.reduce((a,b)=>a+b,0)
 const take=a=>a.slice(-Number(period))
 const pct=(a,b)=>Math.round(100*a/b)+'%'
 const action=(k,t,i)=>`<button data-analytics="${k}">${ic(i,16)}${t}</button>`
 function chart(values){
 const max=220,point=(v,i)=>[100*i/(values.length-1),100-v*100/max]
 const coords=values.map(point),points=coords.map(c=>c.join(',')).join(' ')
 return `<div class="trendChart">
 ${[220,110,0].map((n,i)=>`<div class="rule" style="top:${50*i}%"><span>${n}</span></div>`).join('')}
 <svg width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
 <defs><linearGradient id="interviewFill" x2="0" y2="1"><stop stop-color="#05c581" stop-opacity=".26"/><stop offset="1" stop-color="#05c581" stop-opacity="0"/></linearGradient></defs>
 <polygon points="0,100 ${points} 100,100" fill="url(#interviewFill)"/><polyline points="${points}" vector-effect="non-scaling-stroke" stroke="#00bd7d" stroke-width="3" fill="none" stroke-linejoin="round"/></svg>
 ${coords.map(([x,y],i)=>`<span class="monthLabel" style="left:${x}%">${take(months)[i]}</span><button class="pin" style="left:${x}%;top:${y}%" aria-label="${take(months)[i]} · ${values[i]} interviews" data-analytics="point"><b>${values[i]}</b></button>`).join('')}</div>`
 }
 const bars=(labels,values,tones)=>`<div class="hBars">${labels.map((l,i)=>`<div><span>${l}</span><div><i style="background:${tones[i]};width:${100*values[i]/Math.max(...values)}%"></i></div><strong>${values[i]}</strong></div>`).join('')}</div>`
 const metric=(i,label,value,change,up=true)=>`<section><div>${ic(i,14)}${label}</div><strong>${value}</strong><small class="${up?'up':''}">${up?ic('TrendingUp',13):''}${change}</small></section>`
 function view(){
 const values=take(counts),n=total(values),short=period==='3'
 const scores=short?[84,80,58,81,59]:[102,98,72,101,73]
 const split=short?[191,170,2,1]:[237,208,2,1]
 const synced=short?340:416,voice=short?63:62
 const stamp=short?'Mar – May 2026':'Jan – May 2026'
 summary=['VERA · Hiring analytics · Sample data · '+stamp,'Interviews captured: '+n,'Average notes turnaround: '+(short?'1m 46s':'1m 50s'),'Scorecard completion: '+(short?'88%':'86%'),'Notes synced to ATS: '+synced+' of '+n,'Candidate talk-time: '+voice+'%',...values.map((v,i)=>take(months)[i]+': '+v),...scores.map((v,i)=>decisions[i]+': '+v),...split.map((v,i)=>departments[i]+': '+v)].join('\n')
 return `<div class="work analytics"><header>${iconBtn('menu','Menu','Open sidebar')}<div class="breadcrumb"><button data-analytics="reports">Reports</button> / <h1>Hiring analytics</h1></div>
 <div class="reportActions"><label>${ic('CalendarDays',16)}<select aria-label="Report period" id="reportPeriod">${['12','3'].map(m=>`<option value="${m}" ${m===period?'selected':''}>Last ${m} months</option>`).join('')}</select></label>
 ${action('share','Share','Upload')}${link('reports/builder',ic('Plus',16)+'New report','newReport')}</div></header>
 <main>
 <div class="numbers">
 ${metric('Video','Interviews captured',n,short?'+119% YoY':'+128% YoY')}
 ${metric('Clock3','Avg notes turnaround',short?'1m 46s':'1m 50s','vs 38m manual')}
 ${metric('CircleCheck','Scorecard completion',short?'88%':'86%',short?'+11 pts':'+9 pts')}
 ${metric('Download','Notes synced to ATS',pct(synced,n),synced+' of '+n,false)}
 </div>
 <div class="graphs"><section><div class="trendHead"><div><h2>Interviews captured</h2><p>Monthly · 2026</p></div><span>${ic('TrendingUp',14)} Trending up</span></div>${chart(values)}</section>
 <section><h2>Scorecard recommendations</h2><p>${total(scores)} submitted</p>${bars(decisions,scores,colors)}</section></div>
 <div class="graphs lowerCharts"><section><h2>Interviews by department</h2><p>${short?stamp:'All time'}</p>${bars(departments,split,['#0b1b15','#256b56','#9ca1a8','#9ca1a8'])}</section>
 <section><h2>Average talk-time</h2><p>Candidate vs interviewer</p><div class="talk"><div class="dial"><svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="43" fill="none" stroke="#eff2f4" stroke-width="13"/><circle cx="50" cy="50" r="43" fill="none" stroke="#00bf80" stroke-width="13" stroke-dasharray="${voice} 100" pathLength="100" transform="rotate(-90 50 50)" stroke-linecap="round"/></svg><b>${voice}%</b><small>Candidate</small></div>
 <div><div class="key">Candidate <strong>${voice}%</strong></div><div class="key">Interviewer <strong>${100-voice}%</strong></div><p>Sample screening range: 55–70% candidate.</p></div></div></section></div>
 <div class="reportFoot"><span>Sample data · ${stamp}</span>${link('reports/overview','Workspace reports '+ic('ArrowRight',15))}</div>
 </main></div>`
 }
 document.addEventListener('change',e=>{
 if(e.target.id!=='reportPeriod')return
 period=e.target.value
 document.querySelector('.analytics').outerHTML=view()
 document.querySelector('#reportPeriod').focus()
 })
 document.addEventListener('click',async e=>{
 const b=e.target.closest('[data-analytics]')
 if(!b)return
 switch(b.dataset.analytics){
 case 'point':b.focus();break
 case 'reports':popup('Reports',[['overview','Workspace reports'],['funnel','Funnel'],['interviews','Interviews'],['saved','Saved reports'],['exports','Export center']].map(([k,t])=>link('reports/'+k,t+ic('ChevronRight'),'row')).join(''));break
 case 'share':popup('Share report','<article>'+summary+'</article><div class="opActions">'+action('copy','Copy summary','Copy')+action('download','Download','Download')+'</div>');break
 case 'copy':try{await navigator.clipboard.writeText(summary);modal.close();toast('Report copied')}catch{popup('Copy summary','<textarea readonly rows="14">'+summary+'</textarea>');modal.querySelector('textarea').select()}break
 case 'download':{const a=document.createElement('a');a.download='VERA-hiring-analytics.txt';a.href=URL.createObjectURL(new Blob([summary],{type:'text/plain'}));a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);modal.close();break}
 }
 })
 return {view}
}

(() => {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const ease = 'cubic-bezier(.2,.75,.25,1)';
  const animate = (el, frames, opts = {}) => {
    if (!el || reduced.matches || !el.animate) return;
    return el.animate(frames, {duration: 460, easing: ease, ...opts});
  };
  const rise = (el, delay = 0) => animate(el, [{opacity:0, translate:'0 9px'}, {opacity:1, translate:'0 0'}], {delay, fill:'backwards'});
  const once = (el, fn, threshold = .18) => {
    if (!el) return;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) { observer.disconnect(); fn(); }
    }, {threshold});
    observer.observe(el);
  };

  // Original VERA network illustration: draw connections and discover each candidate.
  const stage = document.querySelector('.c-cSpyMI.c-dFmsru .c-iRgxLx');
  if (stage) {
    const map = stage.querySelector('.c-ktakle');
    const canvas = map.querySelector('canvas');
    const ctx = canvas.getContext('2d');
    if (ctx) {
      const root = map.querySelector('.c-ijoIcM');
      const halo = map.querySelector('.c-dftwQx');
      const teamLabel = map.querySelector('.c-hUXVZE');
      const mini = [...map.querySelectorAll('.c-fAcbAM')];
      const tags = [...map.querySelectorAll('.c-gtRzkJ')];
      const nodes = [...map.querySelectorAll('.c-fhSlKf')];
      const names = [...map.querySelectorAll('.c-jEeQec')];
      const pos = el => ({x: parseFloat(el.style.left), y: parseFloat(el.style.top)});
      const originals = [...mini, root, halo, teamLabel, ...tags, ...nodes, ...names].map(el => [el,pos(el)]);
      const set = (el,x,y) => { el.style.left = x+'px'; el.style.top = y+'px'; };
      let width, height, scale, start, frame, progress = 0, seen = false, visible = false;
      function layout() {
        width = stage.clientWidth;
        stage.style.height = (width < 800 ? (width <= 560 ? 455 : 350) : 440) + "px";
        map.style.height = "100%";
        height = stage.clientHeight;
        scale = Math.min(devicePixelRatio || 1, 2);
        canvas.width = Math.round(width*scale);
        canvas.height = Math.round(height*scale);
        ctx.setTransform(scale,0,0,scale,0,0);
        if (width >= 800) {
          originals.forEach(([el,p]) => set(el,p.x*width/1230,p.y));
        } else {
          const mid = width/2, cols = width <= 560 ? 2 : 3;
          set(root,mid,52); set(halo,mid,52); set(teamLabel,mid,97);
          mini.forEach((el,i) => set(el,mid-61+i*61,32+(i===1?-13:0)));
          tags.forEach((el,i) => set(el,width*(i+.5)/3,127));
          nodes.forEach((el,i) => {
            const x = width*((i%cols)+.5)/cols;
            const y = 181+Math.floor(i/cols)*102;
            set(el,x,y); set(names[i],x,y+29);
          });
        }
        draw(reduced.matches ? 1 : progress);
      }
      function curve(a,b,t) {
        const mobile = width<800, p1=mobile?{x:a.x,y:a.y+90}:{x:a.x+(b.x-a.x)*.38,y:a.y};
        const p2=mobile?{x:b.x,y:b.y-55}:{x:b.x-(b.x-a.x)*.28,y:b.y};
        const u=1-t;
        return {x:u*u*u*a.x+3*u*u*t*p1.x+3*u*t*t*p2.x+t*t*t*b.x,y:u*u*u*a.y+3*u*u*t*p1.y+3*u*t*t*p2.y+t*t*t*b.y};
      }
      function draw(p) {
        ctx.clearRect(0,0,width,height);
        const a=pos(root);
        nodes.forEach((el,i) => {
          const b=pos(el);
          const t=p>=1?1:Math.max(0,Math.min(1,(p-i*.07)/.65));
          if(t<=0) return;
          ctx.beginPath();
          ctx.moveTo(a.x,a.y);
          for(let k=1;k<=48;k++){const point=curve(a,b,t*k/48);ctx.lineTo(point.x,point.y)}
          ctx.strokeStyle='rgba(35,128,81,.38)';
          ctx.lineWidth=1.15;ctx.stroke();
          if(t<1){const dot=curve(a,b,t);ctx.beginPath();ctx.arc(dot.x,dot.y,2.7,0,Math.PI*2);ctx.fillStyle='#238051';ctx.fill();}
          if(t>=1 && !el.hasAttribute('data-referral-found')){
            el.setAttribute('data-referral-found','');
            animate(el,[{opacity:.58},{opacity:1}],{duration:300});
          }
        });
      }
      function tick(now) {
        if(!visible || document.hidden) {frame=0;return;}
        if(start===undefined)start=now-progress*2300;
        progress=Math.min(1,(now-start)/2300);
        draw(progress);
        if(progress<1)frame=requestAnimationFrame(tick);else frame=0;
      }
      function resume() {
        if(!visible || document.hidden || frame || reduced.matches || progress>=1)return;
        start=undefined;
        frame=requestAnimationFrame(tick);
      }
      const networkObserver=new IntersectionObserver(([entry])=>{
        visible=entry.isIntersecting;
        if(visible){seen=true;if(reduced.matches){progress=1;draw(1);}else resume();}
        else {cancelAnimationFrame(frame);frame=0;}
      },{threshold:.1});
      networkObserver.observe(stage);
      new ResizeObserver(layout).observe(stage);
      document.addEventListener('visibilitychange',()=>{if(document.hidden){cancelAnimationFrame(frame);frame=0;}else resume();});
      reduced.addEventListener('change',()=>{if(reduced.matches){cancelAnimationFrame(frame);frame=0;progress=1;draw(1);}else if(seen)resume();});
      layout();
    }
  }

  // Step one: type a sample role, then highlight its criteria.
  const steps = [...document.querySelectorAll('.c-hIwDPo .c-dVAUt')];
  const field = steps[0]?.querySelector('.c-fQNNPi');
  if(field){
    const query=document.createElement('span'),caret=document.createElement('span');
    query.className='referral-query'; caret.className='referral-caret'; caret.textContent='|';caret.setAttribute('aria-hidden','true');
    const role='Account Executive';query.textContent=role;
    field.replaceChildren(query,caret);field.setAttribute('aria-label',role);
    once(steps[0],()=>{
      if(reduced.matches){caret.hidden=true;return;}
      field.setAttribute('data-typing','');
      query.textContent='';
      let i=0;
      const type=()=>{if(reduced.matches){query.textContent=role;i=role.length;}else query.textContent=role.slice(0,++i);
        if(i<role.length)setTimeout(type,65);
        else {field.removeAttribute('data-typing');caret.hidden=true;rise(steps[0].querySelector('.c-gODKxq'),100);rise(steps[0].querySelector('.c-iBaMyf'),230);}
      };
      type();
    });
  }
  once(steps[1],()=>{
    rise(steps[1].querySelector('.c-fwgWZo'));
    const graph=steps[1].querySelector('.c-fwtypW');
    animate(graph,[{opacity:.15},{opacity:1}],{duration:600,delay:100,fill:'backwards'});
    steps[1].querySelectorAll('.c-hrzlnM').forEach((el,i)=>rise(el,180+i*145));
  });
  once(steps[2],()=>{
    rise(steps[2].querySelector('.c-jsJUMP'),120);
    const request=steps[2].querySelector('.c-hGvRag');
    animate(request,[{boxShadow:'0 0 0 0 rgba(37,139,102,.35)'},{boxShadow:'0 0 0 8px rgba(37,139,102,0)'}],{duration:700,delay:420});
    rise(steps[2].querySelector('.c-dBDbRq'),720);
  });

  // The benefit accordion changes its existing illustrative network card.
  const why = document.querySelector('.c-dZEPTY');
  if(why){
    const card=why.querySelector('.c-ciTgpO');
    const buttons=[...why.querySelectorAll('.c-bgBRGD')];
    const top=card?.querySelector('.c-kVVDKs');
    const rows=[...card?.querySelectorAll('.c-jeybtt > div') || []];
    if(top && rows.length===3){
      const original=[top.children[0].textContent,top.children[1].textContent,rows.map(r=>[r.children[0].textContent,r.children[1].textContent])];
      const views=[
        original,
        ['Network refresh','Example update',[['Career changes','Review new roles and employers.'],['Education records','Consider newly available connections.'],['Team relationships','Keep the network map current.']]],
        ['Connection research','Example evidence',[['Shared employment','Check overlapping work history.'],['Shared education','Review common institutions.'],['Shared activities','Consider relevant professional interactions.']]],
        ['Search feedback','Example review',[['Confirmed connection','Retain useful referral evidence.'],['Not a connection','Reassess the suggested match.'],['Next search','Use feedback to refine the network.']]]
      ];
      const render=(i,motion=true)=>{
        const [title,sub,values]=views[i];
        top.children[0].textContent=title;top.children[1].textContent=sub;
        rows.forEach((row,n)=>{row.children[0].textContent=values[n][0];row.children[1].textContent=values[n][1];if(motion)rise(row,n*90);});
        if(motion)animate(top,[{opacity:.45},{opacity:1}],{duration:260});
      };
      let selectedView=0;
      once(card,()=>render(selectedView));
      buttons.forEach((button,i)=>button.addEventListener('click',()=>{
        const index=button.getAttribute('aria-expanded')==='true'?i:buttons.findIndex(b=>b.getAttribute('aria-expanded')==='true');
        selectedView=Math.max(0,index);
        render(selectedView);
      }));
    }
  }

  // Supporting content gets restrained, on-entry motion, not a looping carousel.
  const bank=document.querySelector('.bank-example .bank-layout');
  once(bank,()=>[...bank.children].forEach((el,i)=>rise(el,i*120)));
  const links=document.querySelector('.c-iUtRAT .c-dETdbt');
  once(links,()=>[...links.children].forEach((el,i)=>rise(el,i*110)));
  const cta=document.querySelector('.c-cOMJee .c-eAxNFI');
  once(cta,()=>[...cta.children].forEach((el,i)=>rise(el,i*100)));
  const faqs=[...document.querySelectorAll('.c-hXRvdC .c-fwMWtz')];
  faqs.forEach(el=>once(el,()=>rise(el)));
  document.querySelectorAll('.c-dZEPTY button[aria-controls], .c-hXRvdC button[aria-controls]').forEach(button=>{
    button.addEventListener('click',()=>{if(button.getAttribute('aria-expanded')==='true')rise(document.getElementById(button.getAttribute('aria-controls'))?.firstElementChild);});
  });
})();

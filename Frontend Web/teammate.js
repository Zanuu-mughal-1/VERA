(() => {
  const stage = document.querySelector('#teammate .c-cuvwGH');
  const globe = stage.querySelector('.orb canvas');
  const ctx = globe.getContext('2d');
  const dust = stage.querySelector('.sparks').getContext('2d');
  const log = stage.querySelector('#search-log');
  const reduce = matchMedia('(prefers-reduced-motion: reduce)');

  // Cache the sphere projection and rim light. Only the fluid field changes per frame.
  const size = globe.width;
  const frame = ctx.createImageData(size, size);
  const points = [];
  for (let i = 0; i < size * size; i++) {
    const x = (i % size + .5) * 2 / size - 1;
    const y = (Math.floor(i / size) + .5) * 2 / size - 1;
    const z = Math.sqrt(Math.max(0, 1 - x*x - y*y));
    const rim = Math.exp(-6 * z*z);
    const light = Math.exp(-7*((x-.09)**2 + (y-.19)**2));
    points.push([x * 4.3, y * 4.3, z, rim, light]);
    frame.data[i*4+3] = 255;
  }

  function paint(t) {
    const pixels = frame.data;
    const a = Math.cos(t*.37), b = Math.sin(t*.37);
    for (let i = 0; i < points.length; i++) {
      const p = points[i], z = p[2], glow = p[4];
      const x = p[0]*a - p[1]*b, y = p[0]*b + p[1]*a;
      const u = x + Math.sin(y + t + 3*z) + .24*Math.sin(2.7*y-t);
      const v = y + Math.sin(x - t*.7 + z) + .23*Math.cos(2.4*u+t);
      const wave = .5 + .25*Math.sin(u + v*.7 + t) + .25*Math.cos(v*1.6-u*.6-t);
      const blue = wave * (.38 + .62*z) + .14*Math.sin(3*u+v+t)*wave;
      const edge = p[3]*(.86 + wave*.32);
      const k = i*4;
      pixels[k] = 4 + 45*edge + 50*glow;
      pixels[k+1] = 47 + 66*blue + 75*glow + 126*edge;
      pixels[k+2] = 45 + 151*blue + 65*glow + 110*edge;
    }
    ctx.putImageData(frame, 0, 0);
    dust.clearRect(0, 0, 320, 400);
    for (let i = 0; i < 40; i++) {
      const f = (i*.618 + t*(.28 + .035*(i%5))) % 1;
      const x = f*316, y = 200 + (150-40*f)*Math.sin(i*71+f*2);
      dust.globalAlpha = f*.68;
      dust.fillStyle = '#9affea';
      dust.shadowBlur = 7;
      dust.shadowColor = '#79fada';
      dust.beginPath();
      dust.arc(x, y, 1+i%3, 0, 2*Math.PI);
      dust.fill();
    }
  }

  // Reserve each word's space so later lines never jump as the search progresses.
  const words = [];
  let delay = 0;
  for (const line of log.children) {
    const walker = document.createTreeWalker(line, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const node of nodes) {
      node.replaceWith(...node.data.split(/(\s+)/).map(value => {
        if (!value.trim()) return value;
        const span = document.createElement('span');
        span.style.opacity = 0;
        span.textContent = value;
        words.push({span, delay});
        delay += 94;
        return span;
      }));
    }
    delay += 520;
  }

  let elapsed = 0, last = 0, request, visible = false, drag = null, turn = 0;
  function render() {
    const time = elapsed % (delay+3600);
    log.style.opacity = reduce.matches ? 1 : Math.min(1, (delay+3600-time)/650);
    for (const word of words) {
      const progress = reduce.matches ? 1 : Math.min(1, Math.max(0, (time-word.delay)/340));
      if (word.progress === progress) continue;
      word.progress = progress;
      word.span.style.opacity = progress;
      word.span.style.transform = 'translateY(' + (1-progress)*4 + 'px)';
    }
    paint(elapsed*.00065 + turn);
  }
  function tick(now) {
    if (now-last >= 32) {
      elapsed += Math.min(80, now-last);
      last = now;
      render();
    }
    request = requestAnimationFrame(tick);
  }
  function sync() {
    cancelAnimationFrame(request);
    if (!visible || document.hidden) return;
    last = performance.now();
    render();
    if (!reduce.matches) request = requestAnimationFrame(tick);
  }
  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    sync();
  }).observe(stage);
  document.addEventListener('visibilitychange', sync);
  reduce.addEventListener('change', sync);
  globe.onpointerdown = e => {
    globe.setPointerCapture(e.pointerId);
    drag = e.clientX;
  };
  globe.onpointermove = e => {
    if (drag === null) return;
    turn += (e.clientX-drag)*.012;
    drag = e.clientX;
    if (reduce.matches) render();
  };
  globe.onlostpointercapture = () => drag = null;
})();


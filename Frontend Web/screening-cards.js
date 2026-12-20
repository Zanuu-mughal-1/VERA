(() => {
  const track = document.getElementById('screening-cards');
  const charts = [...track.querySelectorAll('.c-efcvVz')];
  const [prev, next] = track.previousElementSibling.querySelectorAll('button');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  function syncButtons() {
    prev.disabled = track.scrollLeft <= 1;
    next.disabled = track.scrollLeft >= track.scrollWidth - track.clientWidth - 1;
  }
  [prev, next].forEach((button, index) => {
    button.onclick = () => {
      const step = track.children[1].offsetLeft - track.children[0].offsetLeft;
      track.scrollBy({ left: index ? step : -step });
    };
  });
  track.addEventListener('scroll', syncButtons, { passive: true });
  const canvas = track.querySelector('canvas');
  const ctx = canvas.getContext('2d');
  const caption = track.querySelector('.c-gXJDJn');
  const line = document.createTextNode('');
  caption.prepend(line);
  const phrases = ['S1 · Tell me about your last role...', 'S2 · I ran a team of eight...', 'S1 · How did you measure success?', 'S2 · We tracked weekly retention...'];
  let clock = 0, last = 0, frame = 0;
  function paint() {
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    const count = 128;
    ctx.lineWidth = w / 410;
    for (let i = 0; i < count; i++) {
      const x = i / count;
      const t = x + clock / 8400;
      const envelope = Math.abs(Math.sin(20 * t) * Math.cos(3.4 * t + 2));
      const amp = h * (0.012 + (0.39 * envelope + 0.09 * Math.abs(Math.sin(t * 39))) *
        (0.74 + 0.26 * Math.cos(197 * t) ** 2));
      ctx.strokeStyle = 'rgba(33,50,46,' + (0.09 + x * 0.6) + ')';
      ctx.beginPath();
      ctx.moveTo(x * w, h / 2 - amp);
      ctx.lineTo(x * w, h / 2 + amp);
      ctx.stroke();
    }
    const phrase = phrases[Math.floor(clock / 3700) % phrases.length];
    const phase = clock % 3700;
    const text = reduced.matches ? phrase : phrase.slice(0, Math.floor(phase / 74));
    if (line.data !== text) line.data = text;
    caption.dataset.phase = phase > 3330 && !reduced.matches ? 'clearing' : 'typing';
  }
  function tick(now) {
    if (!last || now - last >= 32) {
      clock += last ? Math.min(now - last, 90) : 0;
      last = now;
      paint();
    }
    frame = requestAnimationFrame(tick);
  }
  function updatePlayback() {
    cancelAnimationFrame(frame);
    last = 0;
    paint();
    if (!reduced.matches && charts[2].classList.contains('playing')) frame = requestAnimationFrame(tick);
  }
  const visibility = new IntersectionObserver(entries => {
    for (const entry of entries) entry.target.classList.toggle('playing', entry.isIntersecting);
    updatePlayback();
  });
  const size = new ResizeObserver(() => {
    syncButtons();
    for (const chart of charts) chart.style.setProperty('--capability-marker-scale', chart.getBoundingClientRect().width / 364);
    const ratio = Math.min(devicePixelRatio, 2);
    canvas.width = Math.round(canvas.clientWidth * ratio);
    canvas.height = Math.round(canvas.clientHeight * ratio);
    paint();
  });
  charts.forEach(chart => { size.observe(chart); visibility.observe(chart); });
  reduced.addEventListener('change', updatePlayback);
})();

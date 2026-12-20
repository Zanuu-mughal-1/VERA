(() => {
  const section = document.querySelector('[aria-labelledby="immediate-impact-title"]');
  const report = section.querySelector('.c-guoqk');
  const covers = report.querySelectorAll('.c-gGZNYh');
  const counter = section.querySelector('[data-output-count]');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  if (reduced.matches || !window.IntersectionObserver || !report.animate) return;

  // The underlying image already contains the finished charts.
  // Hold the masks until the report is visible and its image has loaded.
  const reveals = Array.from(covers, (cover, i) => {
    const end = i ? 'inset(0 0 0 100%)' : 'inset(0 0 100% 0)';
    const animation = cover.animate([
      { clipPath: 'inset(0)', opacity: 1 },
      { clipPath: end, opacity: 0 }
    ], {
      duration: 1250, delay: 150 + i * 220,
      easing: 'cubic-bezier(.22,.65,.3,1)', fill: 'backwards'
    });
    animation.pause();
    return animation;
  });
  counter.textContent = '0';
  let timer;
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting || entry.intersectionRatio < .25) continue;
      observer.unobserve(entry.target);
      if (entry.target === report) {
        report.querySelector('img').decode().catch(() => {}).then(() => {
          if (!reduced.matches) reveals.forEach(animation => animation.play());
        });
      } else {
        let count = 0;
        timer = setInterval(() => {
          counter.textContent = String(++count);
          if (count === 3) clearInterval(timer);
        }, 320);
      }
    }
  }, { threshold: .25 });
  observer.observe(report);
  observer.observe(counter.parentElement);
  reduced.addEventListener('change', () => {
    observer.disconnect();
    clearInterval(timer);
    counter.textContent = '3';
    reveals.forEach(animation => animation.cancel());
  }, { once: true });
})();

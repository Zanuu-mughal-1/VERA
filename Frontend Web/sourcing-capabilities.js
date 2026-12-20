(() => {
  const section = document.querySelector('[aria-labelledby="sourcing-capabilities-title"]')
  const track = section.querySelector('.c-eelHcP')
  const cards = Array.from(track.children)
  const dots = section.querySelectorAll('.c-dCxkKP')
  const prev = section.querySelector('[aria-label="Previous capability"]')
  const next = section.querySelector('[aria-label="Next capability"]')
  const motion = matchMedia('(prefers-reduced-motion: reduce)')
  const offset = i => Math.min(cards[i].offsetLeft - cards[0].offsetLeft, track.scrollWidth - track.clientWidth)
  let current = 0

  function update() {
    current = cards.reduce((best, _, index) =>
      Math.abs(track.scrollLeft - offset(index)) < Math.abs(track.scrollLeft - offset(best)) ? index : best, 0)
    prev.disabled = current === 0
    next.disabled = current === cards.length - 1
    dots.forEach((dot, index) => {
      dot.classList.toggle('c-dCxkKP-krrjFe-active-true', index === current)
      dot.classList.toggle('c-dCxkKP-gtTkau-cv', index === current)
    })
  }
  function step(direction) {
    const index = Math.max(0, Math.min(cards.length - 1, current + direction))
    track.scrollTo({left: offset(index), behavior: motion.matches ? 'instant' : 'smooth'})
  }
  prev.onclick = () => step(-1)
  next.onclick = () => step(1)
  track.addEventListener('scroll', update, {passive:true})
  window.addEventListener('resize', update)
  update()
})()

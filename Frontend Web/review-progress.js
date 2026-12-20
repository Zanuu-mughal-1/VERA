(() => {
  const steps = [...document.querySelectorAll('.c-bWhRCM .c-htJnzL')].map(rail => ({
    rail, marker: rail.querySelector('.c-kectzg')
  }))
  if (!steps.length) return

  let frame = 0
  function paint() {
    frame = 0
    const cursor = window.innerHeight * 0.55
    const positions = steps.map(({rail, marker}) => {
      const box = rail.getBoundingClientRect()
      const dot = marker.getBoundingClientRect()
      return {top: box.top, center: dot.top + dot.height / 2, bottom: box.bottom}
    })
    steps.forEach(({rail}, i) => {
      const {top, center, bottom} = positions[i]
      const end = positions[i + 1]?.center ?? bottom + 112
      const fill = Math.max(0, Math.min(cursor, end) - center)
      rail.style.setProperty('--line-start', (center - top) + 'px')
      rail.style.setProperty('--line-length', (end - center) + 'px')
      rail.style.setProperty('--line-fill', fill + 'px')
      rail.classList.toggle('reached', center <= cursor)
    })
  }

  function schedule() {
    if (!frame) frame = requestAnimationFrame(paint)
  }
  const resize = new ResizeObserver(schedule)
  resize.observe(document.body)
  steps.forEach(({rail}) => resize.observe(rail))
  window.addEventListener('scroll', schedule, {passive:true})
  window.addEventListener('resize', schedule)
  window.addEventListener('pageshow', schedule)
  paint()
})()

// Shared by OAuth consent and the student portal. A tap, Enter or Space
// activates the button. An incomplete drag must never produce a click.
(() => {
  window.bind21Slide = (rail, accept) => {
    const knob = rail.querySelector('.knob')
    const fill = rail.querySelector('.slide-fill')
    const controller = new AbortController()
    const options = { signal: controller.signal }
    const max = () => Math.max(0, rail.clientWidth - knob.offsetWidth - 10)
    let gesture = null, suppress = false, timer
    function reset() {
      gesture = null
      rail.classList.remove('dragging', 'done')
      knob.style.left = '5px'
      fill.style.width = knob.offsetWidth + 'px'
    }
    knob.addEventListener('pointerdown', e => {
      if (!e.isPrimary || e.button !== 0 || rail.classList.contains('done')) return
      suppress = false
      gesture = { id: e.pointerId, x: e.clientX }
      knob.setPointerCapture(e.pointerId)
      rail.classList.add('dragging')
    }, options)
    knob.addEventListener('pointermove', e => {
      if (!gesture || gesture.id !== e.pointerId) return
      const delta = e.clientX - gesture.x
      suppress ||= Math.abs(delta) > 4
      const offset = Math.max(0, Math.min(max(), delta))
      knob.style.left = 5 + offset + 'px'
      fill.style.width = knob.offsetWidth + offset + 'px'
    }, options)
    knob.addEventListener('pointerup', e => {
      if (!gesture || gesture.id !== e.pointerId) return
      const delta = e.clientX - gesture.x
      suppress ||= Math.abs(delta) > 4
      if (delta <= 4 || delta < max() - 4) { reset(); return }
      gesture = null
      rail.classList.remove('dragging')
      rail.classList.add('done')
      timer = setTimeout(() => {
        reset()
        if (knob.isConnected && !knob.disabled) accept(knob)
      }, matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 180)
    }, options)
    for (const name of ['pointercancel', 'lostpointercapture']) {
      knob.addEventListener(name, e => {
        if (gesture?.id === e.pointerId) { suppress = true; reset() }
      }, options)
    }
    knob.addEventListener('click', e => {
      if ((suppress && e.detail !== 0) || rail.classList.contains('done')) {
        e.preventDefault()
        e.stopPropagation()
      }
    }, options)
    return () => { controller.abort(); clearTimeout(timer); reset() }
  }
})()

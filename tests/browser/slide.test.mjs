import test from 'node:test'
import assert from 'node:assert/strict'
import vm from 'node:vm'
import { readFileSync } from 'node:fs'

const script = readFileSync(new URL('../../app/api/static/slide.js', import.meta.url), 'utf8')

function slider(width) {
  const window = {}
  const clock = new Set()
  vm.runInNewContext(script, {
    window, AbortController,
    setTimeout(callback) { clock.add(callback); return callback },
    clearTimeout(callback) { clock.delete(callback) },
    matchMedia: () => ({ matches: false }),
  })
  const knob = Object.assign(new EventTarget(), { style: {}, offsetWidth: 42, isConnected: true, setPointerCapture() {} })
  const fill = { style: {} }
  const classes = new Set()
  const rail = {
    clientWidth: width,
    classList: { contains: k=>classes.has(k), add:k=>classes.add(k), remove:(...keys)=>keys.forEach(k=>classes.delete(k)) },
    querySelector: selector => selector === '.knob' ? knob : fill,
  }
  let accepted = 0
  const unbind = window.bind21Slide(rail, () => accepted++)
  function send(type, x, detail=1) {
    const event = Object.assign(new Event(type, {cancelable:true}), { isPrimary:true, button:0, pointerId:1, clientX:x, detail })
    knob.dispatchEvent(event)
    if (type==='click' && !event.defaultPrevented) accepted++
  }
  return { send, unbind, knob, count(){ for(const tick of clock) tick(); clock.clear(); return accepted } }
}

for (const width of [240, 440]) {
  test('finished slide fires once at width '+width, () => {
    const {send,count}=slider(width)
    send('pointerdown',26)
    send('pointermove', width-26)
    send('pointerup',width-26)
    send('lostpointercapture',width-26)
    send('click',width-26)
    assert.equal(count(),1)
  })
}

test('partial drag resets without accepting and a new gesture works',()=>{
  const {send,count,knob}=slider(300)
  send('pointerdown',26);send('pointermove',102);send('pointerup',102);send('click',102)
  assert.equal(count(),0)
  assert.equal(knob.style.left,'5px')
  send('pointerdown',26);send('pointerup',275)
  assert.equal(count(),1)
})

test('cancel, pointer loss and unmount cannot accidentally submit',()=>{
  for (const type of ['pointercancel','lostpointercapture','pointerup']) {
    const {send,count,unbind}=slider(300)
    send('pointerdown',26);send('pointermove',280);send(type,280)
    if(type==='pointerup') unbind()
    assert.equal(count(),0)
  }
})

test('tap and keyboard activation remain accessible',()=>{
  const {send,count}=slider(300)
  send('pointerdown',26); send('pointerup',26); send('click',26)
  assert.equal(count(),1)
  send('click',26,0)
  assert.equal(count(),2)
})

// Dedicated Chrome process. A private pipe avoids both a listening debug port and
// Playwright's persistent focus emulation. Only this run's two pages are opened.
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { setTimeout as wait } from 'node:timers/promises'
import assert from 'node:assert/strict'
import path from 'node:path'
import fs from 'node:fs'

const {D_TEST_READER,...childEnv}=process.env
const chrome=spawn(process.env.M7_BROWSER, [
  '--headless=new', '--remote-debugging-pipe', '--disable-background-networking',
  '--no-first-run', '--no-default-browser-check', '--disable-component-update',
  '--user-data-dir='+path.resolve('tabs-profile'), 'about:blank'
], {env:childEnv,windowsHide:true, stdio:['ignore','ignore','ignore','pipe','pipe']})
const exit=once(chrome,'exit')
let prefix='', id=0
const pending=new Map()
chrome.stdio[4].setEncoding('utf8')
chrome.stdio[4].on('data', data=>{
  const lines=(prefix+data).split('\0')
  prefix=lines.pop()
  for(const line of lines) {
    const item=JSON.parse(line)
    if(pending.has(item.id)){
      pending.get(item.id)(item)
      pending.delete(item.id)
    }
  }
})
function send(method, params={}, sessionId) {
  return new Promise((resolve,reject)=>{
    const n=++id
    const timer=setTimeout(()=>reject(Error('Timeout '+method)),10000)
    pending.set(n, item=>{
      clearTimeout(timer)
      if(item.error)reject(Error('Failed '+method))
      else resolve(item.result)
    })
    chrome.stdio[3].write(JSON.stringify({method,params,sessionId,id:n})+'\0')
  })
}
try{
  const {targetId}=await send('Target.createTarget',{url:'about:blank'})
  const {sessionId}=await send('Target.attachToTarget',{targetId,flatten:true})
  async function evaluate(expression) {
    const response=await send('Runtime.evaluate',{expression,returnByValue:true},sessionId)
    assert(!response.exceptionDetails)
    return response.result.value
  }
  async function until(expression){
    for(let i=0;i<90;++i){
      if(await evaluate(expression))return
      await wait(100)
    }
    throw Error('Condition not met')
  }
  const live=!!D_TEST_READER
  if(live){
    await send('Page.navigate',{url:'http://127.0.0.1:5173/'},sessionId)
    await until("document.querySelector('input[type=password]') !== null")
    await evaluate("document.querySelector('input[type=password]').focus()")
    await send('Input.insertText',{text:D_TEST_READER},sessionId)
    await evaluate("document.querySelector('form').requestSubmit()")
    await until("document.querySelector('.status')?.textContent==='已生效'")
  }
  const scenario=process.env.F_CASE
  if(scenario)await evaluate(`
    window.ticks=[]
    const record=kind=>ticks.push({kind,time:Date.now(),visibility:document.visibilityState,state:document.querySelector('.status')?.textContent})
    document.addEventListener('visibilitychange',()=>{record('visibilitychange');queueMicrotask(()=>record('after-local-tick'))})
    new MutationObserver(()=>record('change')).observe(document.querySelector('.status'),{subtree:true,characterData:true,childList:true})
    performance.clearResourceTimings()
  `)
  await evaluate("window.states=[];document.addEventListener('visibilitychange',()=>window.states.push(document.visibilityState))")
  await send('Target.createTarget',{url:'about:blank',background:false})
  await until('document.hidden')
  if(scenario){
    if(scenario==='stale')await send('Page.setWebLifecycleState',{state:'frozen'},sessionId)
    fs.writeFileSync('hidden','')
    for(let i=0;i<500&&!fs.existsSync('resume');i++)await wait(100)
    assert(fs.existsSync('resume'))
    if(scenario==='stale')await send('Page.setWebLifecycleState',{state:'active'},sessionId)
  }else await wait(live?2200:250)
  await send('Target.activateTarget',{targetId})
  await until("!document.hidden")
  if(scenario){
    await wait(5500)
    console.log(JSON.stringify(await evaluate(`({ticks, network:performance.getEntriesByType('resource')
       .filter(r=>r.name.endsWith('/gateway/status')).map(r=>[performance.timeOrigin+r.startTime,performance.timeOrigin+r.responseEnd])})`)))
  }
  if(live&&!scenario)await until("document.querySelector('.status')?.textContent==='已生效'")
  const events=await evaluate('window.states')
  console.log(JSON.stringify({pid:chrome.pid,events,state:await evaluate("document.querySelector('.status')?.textContent")}))
  assert.deepEqual(events,['hidden','visible'])
}finally{
  try{await send('Browser.close')}catch{chrome.kill()}
  const [code]=await exit
  assert.equal(code,0)
}

<script setup lang="ts">
import { ref, onUnmounted } from 'vue'
import { state as s, nav, roles, label, login, logout, reload, pollStatus, tick, invalidate, failed } from './console'
import Services from './Services.vue'
import Tools from './Tools.vue'
import Grants from './Grants.vue'
import Policies from './Policies.vue'
import Audits from './Audits.vue'
const pages=[Services,Tools,Grants,Policies,Audits]
const icons=['M3 4h18v6H3zM3 14h18v6H3zM7 7h1M7 17h1','M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z','M12 3L4 6v6q0 6 8 10 8-4 8-10V6zM9 12l2 2 4-5','M5 3h10l4 4v14H5zM9 11h6M9 15h6','M3 12a9 9 0 1 0 3-7L3 8M3 3v5h5M12 7v6l4 2']
const secret=ref('')
async function enter(){const value=secret.value.trim();secret.value='';if(value)await login(value)}
async function poll(){
  tick()
  if(!s.me||s.busy)return
  try{await pollStatus()}catch(e){failed(e)}
}
const clock=setInterval(tick,500)
const timer=setInterval(poll,5000)
function visibility(){
  tick()
  if(document.hidden||!s.me||s.busy)return
  // A healthy cached version may already have been revoked in another tab.
  if(s.status?.state==='EFFECTIVE')invalidate()
  void pollStatus().catch(failed)
}
document.addEventListener('visibilitychange',visibility)
onUnmounted(()=>{
  clearInterval(timer)
  clearInterval(clock)
  document.removeEventListener('visibilitychange',visibility)
  logout()
})
</script>
<template>
<div v-if="!s.me" class="login">
  <form @submit.prevent="enter"><b class="mark">M</b><h1>Mercury MCP</h1><p>服务治理控制台</p>
    <label>管理令牌<input type="password" v-model="secret" required autofocus autocomplete="off" placeholder="请输入独立管理凭据"></label>
    <p v-if="s.error" class="bad" role="alert">{{s.error}}</p>
    <button class="primary" :disabled="s.busy">{{s.busy?'正在连接…':'进入控制台'}}</button>
  </form>
</div>
<div v-else class="shell">
  <aside><strong><b class="mark">M</b> Mercury <small>MCP</small></strong>
    <p>治理工作台</p>
    <button v-for="(n,i) in nav" :key="n" :class="{active:i===s.page}" @click="s.page=i;s.notice='';s.error=''">
      <svg viewBox="0 0 24 24"><path :d="icons[i]"/></svg>{{n}}</button>
    <footer>Mercury MCP · V2.0</footer>
  </aside>
  <main><header><span class="pill">{{s.status?.mode??'模式未知'}}</span>
    {{s.status?.targetEnvironment}} / {{s.status?.targetNamespace}}
    <span class="spacer"></span>{{label(s.me.department)}} · {{roles[s.me.role]}} <b>{{s.me.id}}</b>
    <button :disabled="s.busy" @click="logout">退出</button></header>
    <article>
      <div class="bar"><h1>{{nav[s.page]}}</h1><span class="spacer"></span>
        <span class="status" :class="{good:s.status?.state==='EFFECTIVE'}">{{label(s.status?.state??'UNKNOWN')}}</span>
        <button :disabled="s.busy" @click="reload">{{s.busy?'加载中…':'重新加载'}}</button></div>
      <p v-if="s.error" class="alert" role="alert">{{s.error}}</p><p v-if="s.notice" class="success">{{s.notice}}</p>
      <p v-if="s.status && s.status.adminVersion!==(s.current?.version??0)" class="hint">发布版本已变化，请重新加载后核对已发布内容。</p>
      <p v-if="s.me.role==='READER'" class="hint">当前为只读身份，无操作权限。</p>
      <p v-if="s.status?.mode==='XINGYUN'" class="hint">当前由本地 YAML 治理。Admin 版本仅供查阅，在线编辑与发布已禁用。</p>
      <p v-if="s.draft?.workflow==='LOCKED'" class="hint">其他部门或平台有待发布草稿，本部门暂时只读。</p>
      <fieldset :disabled="s.busy"><component :is="pages[s.page]" :key="s.generation"/></fieldset>
    </article>
  </main>
</div>
</template>

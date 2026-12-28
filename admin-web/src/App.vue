<script setup lang="ts">
import { ref, computed, onUnmounted } from 'vue'
type Asset = {environment:string; namespace:string; serverId:string; originalToolName:string}
type Tool = {asset:Asset; description:string; inputSchema:string; outputSchema:string}
type Grant = {asset:Asset; application:string; subjectType:string; subjectId:string; enabled:boolean; validFrom?:string; validUntil?:string}
type View = {policy:{version:number; assets:{asset:Asset;published:boolean}[]; grants:Grant[]}; tools:Tool[]}
type Gateway = {status:{effective:boolean; loadedVersion:number; syncResult:string}; tools:{asset:Asset; healthy:boolean; instances:{healthy:boolean}[]}[]}
const nav=['服务与工具管理','权限管理','调用记录']
const token=ref(''), secret=ref(''), page=ref(0), busy=ref(false), error=ref('')
const view=ref<View>(), live=ref<Gateway>(), search=ref(''), selected=ref('')
const records=ref<Record<string,any>[]>([]), mgmt=ref(false), keyword=ref(''), offset=ref(0)
const since=ref(''), until=ref('')
const blank=()=>({application:'order-demo', subjectType:'USER', subjectId:'', enabled:true, validFrom:'',validUntil:''})
const edit=ref(blank())
const name=(a:Asset)=>a.serverId+'_tools_'+a.originalToolName
const tools=computed(()=>view.value?.tools.filter(t=>name(t.asset).includes(search.value))??[])
const published=(a:Asset)=>view.value?.policy.assets.find(x=>name(x.asset)===name(a))?.published
const health=(a:Asset)=>live.value?.tools.find(t=>name(t.asset)===name(a))
const display=(s:string)=>{try{return JSON.stringify(JSON.parse(s),null,2)}catch{return s}}
const iso=(s:string)=>s?new Date(s).toISOString():undefined
const applied=computed(()=>live.value?.status.effective && live.value.status.syncResult==='IN_SYNC'
  && live.value.status.loadedVersion===view.value?.policy.version)
async function api(path:string,method='GET',body?:unknown){
  const response=await fetch('/api/admin/'+path,{method,headers:{Authorization:'Bearer '+token.value,'Content-Type':'application/json'},body:JSON.stringify(body)})
  if(response.status===401){logout();throw Error('管理凭据无效，请重新登录')}
  if(!response.ok)throw Error(response.status===409?'配置已变更，请刷新核对后重新操作':response.status===503?'网关不可用，请检查连接':'请求失败，请核对配置与输入（'+response.status+'）')
  const text=await response.text()
  return text?JSON.parse(text):null
}
async function run(task:()=>Promise<void>){
  if(busy.value)return
  busy.value=true;error.value=''
  try{await task()}catch(e){error.value=e instanceof Error?e.message:'操作失败'}finally{busy.value=false}
}
async function status(){
  try{live.value=await api('status')}catch{live.value=undefined}
}
async function load(){
  view.value=await api('view')
  if(!selected.value)selected.value=view.value?.tools[0]?name(view.value.tools[0].asset):''
  await status()
}
function logout(){
  token.value=secret.value=selected.value=search.value=keyword.value=since.value=until.value=''
  view.value=live.value=undefined;records.value=[];page.value=offset.value=0;edit.value=blank()
}
function login(){token.value=secret.value.trim();secret.value='';void run(load)}
function change(path:string, data:object={}){
  void run(async()=>{
    await api(path,path==='grant'||path==='tool'?'PUT':'POST',{version:view.value?.policy.version,...data})
    live.value=undefined
    if(path==='grant')edit.value=blank()
    await load()
  })
}
function save(){
  const asset=view.value?.tools.find(t=>name(t.asset)===selected.value)?.asset
  const g=edit.value
  if(asset)change('grant',{grant:{...g,asset,subjectId:g.subjectType==='APPLICATION'?g.application:g.subjectId,
    validFrom:iso(g.validFrom),validUntil:iso(g.validUntil)}})
}
function logs(p=0){
  void run(async()=>{
    const q=new URLSearchParams({management:String(mgmt.value),keyword:keyword.value,page:String(p)})
    if(since.value)q.set('since',iso(since.value)!)
    if(until.value)q.set('until',iso(until.value)!)
    records.value=await api('logs?'+q)
    offset.value=p
  })
}
function refresh(){if(page.value===2)logs();else void run(load)}
function poll(){if(view.value&&!busy.value&&!document.hidden)void run(status)}
function visible(){live.value=undefined;poll()}
const timer=setInterval(poll,5000)
document.addEventListener('visibilitychange',visible)
onUnmounted(()=>{clearInterval(timer);document.removeEventListener('visibilitychange',visible)})
</script>
<template>
<main>
  <header><strong>Mercury <span>MCP</span></strong><small>权限管理中心</small>
    <button v-if="view" :disabled="busy" @click="logout">退出登录</button></header>
  <p v-if="error" role="alert">{{error}}</p>
  <form v-if="!view" class="login" @submit.prevent="login">
    <h1>管理员登录</h1><label>管理令牌<input required v-model="secret" type="password" autocomplete="off"></label>
    <button class="primary" :disabled="busy">进入控制台</button>
  </form>
  <fieldset v-else :disabled="busy">
    <nav><button v-for="(title,i) in nav" :key="title" :class="{active:page===i}" @click="page=i;refresh()">{{title}}</button></nav>
    <div class="row"><h1>{{nav[page]}}</h1><small>策略 v{{view.policy.version}} · {{applied?'已生效':live?'待确认生效':'网关状态未知'}}</small>
      <button @click="refresh">刷新</button></div>
    <section v-if="page===0">
      <div class="row"><input type="search" v-model="search" placeholder="搜索服务或工具">
        <button class="primary" @click="change('sync')">同步服务目录</button></div>
      <table><thead><tr><th>服务</th><th>工具与参数</th><th>健康实例</th><th>业务状态</th><th>操作</th></tr></thead>
        <tbody><tr v-for="t in tools" :key="name(t.asset)">
          <td>{{t.asset.serverId}}</td><td><details><summary>{{t.asset.originalToolName}}</summary>
            <p>{{t.description}}</p>输入<pre>{{display(t.inputSchema)}}</pre>输出<pre>{{display(t.outputSchema)}}</pre></details></td>
          <td>{{live?health(t.asset)?.instances.filter(x=>x.healthy).length??0:'未知'}}</td>
          <td>{{published(t.asset)?'已上架':'已下架'}}</td>
          <td><button @click="change('tool',{asset:t.asset,published:!published(t.asset)})">{{published(t.asset)?'下架':'上架'}}</button></td>
        </tr></tbody></table>
      <p v-if="!tools.length">暂无匹配工具。请确认服务已注册并同步目录。</p>
    </section>
    <section v-else-if="page===1">
      <form @submit.prevent="save">
        <label>工具<select v-model="selected" required><option v-for="t in view.tools" :key="name(t.asset)">{{name(t.asset)}}</option></select></label>
        <label>应用<input v-model.trim="edit.application" required></label>
        <label>授权主体<select v-model="edit.subjectType"><option value="USER">用户</option><option value="DEPARTMENT">部门</option><option value="ROLE">角色</option><option value="APPLICATION">纯应用</option></select></label>
        <label v-if="edit.subjectType!=='APPLICATION'">主体 ID<input v-model.trim="edit.subjectId" required></label>
        <label>生效时间<input type="datetime-local" v-model="edit.validFrom"></label>
        <label>失效时间<input type="datetime-local" v-model="edit.validUntil"></label>
        <label><input type="checkbox" v-model="edit.enabled">启用</label>
        <button class="primary" :disabled="!selected">保存授权</button>
      </form>
      <p>相同工具、应用和主体会更新原授权。时间留空表示不限制。</p>
      <table><thead><tr><th>工具</th><th>应用</th><th>主体</th><th>有效期与状态</th><th></th></tr></thead>
        <tbody><tr v-for="g in view.policy.grants" :key="JSON.stringify(g)"><td>{{name(g.asset)}}</td><td>{{g.application}}</td>
        <td>{{g.subjectType}} · {{g.subjectId}}</td><td>{{g.validFrom||'不限'}} 至 {{g.validUntil||'不限'}} · {{g.enabled?'启用':'停用'}}</td>
        <td><button class="danger" @click="change('revoke',{grant:g})">撤权</button></td></tr></tbody></table>
      <p v-if="!view.policy.grants.length">暂无授权</p>
    </section>
    <section v-else>
      <form @submit.prevent="logs()">
        <select v-model="mgmt" @change="records=[];logs()"><option :value="false">工具调用</option><option :value="true">管理操作</option></select>
        <input v-model="keyword" placeholder="主体、服务、工具或结果">
        <label>起始<input type="datetime-local" v-model="since"></label><label>截止<input type="datetime-local" v-model="until"></label><button class="primary">查询</button>
      </form>
      <table><thead><tr><th>时间</th><th>主体</th><th>对象</th><th>结果或操作</th><th>详情</th></tr></thead>
      <tbody><tr v-for="r in records" :key="r.ID"><td>{{new Date(r.RECORDED_AT).toLocaleString()}}</td>
        <td>{{r.ACTOR||r.SUBJECT_REF}} {{r.APPLICATION}}</td><td>{{r.TARGET||[r.SERVER_ID,r.TOOL_NAME].join(' / ')}}</td>
        <td>{{r.OPERATION||r.OUTCOME}}</td><td><details><summary>v{{r.POLICY_VERSION}}</summary><pre>{{JSON.stringify(r,null,2)}}</pre></details></td>
      </tr></tbody></table><p v-if="!records.length">暂无记录</p>
      <div class="row"><button :disabled="offset===0" @click="logs(offset-1)">上一页</button>第 {{offset+1}} 页<button :disabled="records.length<50" @click="logs(offset+1)">下一页</button></div>
    </section>
  </fieldset>
</main>
</template>

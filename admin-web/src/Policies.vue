<script setup lang="ts">
import {ref,computed,watch,onBeforeUnmount} from 'vue'
import {state as s,label,time,request,run,edit,review,platform,writable,grants,publication,failed} from './console'
import type {Grant,Policy,Tool} from './api'
import Drawer from './Drawer.vue'
import Grid from './Grid.vue'
const history=ref<Policy>(), note=ref('')
const d=computed(()=>s.draft!)
const stat=computed(()=>s.status)
const current=()=>s.current
function rule(g:Grant){
  return [g.application,label(g.subjectType),g.subjectId,g.enabled?'启用':'停用',g.validFrom??'不限',g.validUntil??'不限'].join(' / ')
}
function summary(t:Tool,policy:Policy|null){
  const p=publication(t,policy)
  return [(p.published?'上架':'下架')+' · '+(p.exposure?'曝光':'隐藏'),...grants(t,policy).map(rule).sort()]
}
const changes=computed(()=>s.tools.map(t=>({name:t.gatewayToolName,before:summary(t,current()),after:summary(t,d.value.config)}))
  .filter(r=>JSON.stringify(r.before)!==JSON.stringify(r.after)))
let detailId=0
function closeHistory(){
  ++detailId
  history.value=undefined
}
watch(()=>[s.generation,s.busy],closeHistory,{flush:'sync'})
onBeforeUnmount(closeHistory)
async function show(version:number){
  closeHistory()
  const id=detailId
  try{
    const policy=await request<Policy>('/policy/versions/'+version)
    if(id!==detailId)return
    if(policy.version!==version)throw new Error('Unexpected policy version')
    history.value=policy
  }catch(e){if(id===detailId)failed(e)}
}
function transition(action:string,title:string,approved?:boolean){
  const revision=d.value.revision
  if(!confirm('确认'+title+'修订 R'+revision+'？'))return
  run(()=>request('/policy/'+action+'?draftRevision='+revision,'POST',action==='review'?{approved,note:note.value}:undefined),
    action==='publish'?'版本已发布，请核对 Gateway 实际加载状态':'已更新审核状态')
}
function restore(){
  if(!history.value||!confirm('用此历史内容覆盖当前草稿？必须重新审核，以更高版本发布。'))return
  const selected=history.value
  run(()=>request('/policy/draft?expectedRevision='+d.value.revision,'PUT',selected),'已生成新修订，等待审核')
}
</script>
<template>
<section class="card"><div class="bar"><h2>Gateway 同步</h2><span class="pill" :class="{good:stat?.state==='EFFECTIVE'}">{{label(stat?.state??'UNKNOWN')}}</span></div>
<p>最近取得状态 {{s.lastStatusAt?time(new Date(s.lastStatusAt).toISOString()):'尚未获取'}} · 每 5 秒刷新</p>
<p v-if="!stat||stat.state==='UNKNOWN'" class="hint">状态尚未确认，已有版本和时间仅供参考。请等待自动刷新或重新加载。</p>
<dl v-if="stat">
<div><dt>Admin 最新发布</dt><dd>V{{stat.adminVersion}} · {{time(stat.adminPublishedAt)}}</dd></div>
<div><dt>Gateway 加载 / 版本下限</dt><dd>{{stat.loadedVersion??'—'}} / {{stat.minimumVersion??'—'}}</dd></div>
<div><dt>Gateway 目标</dt><dd>{{stat.environment??'—'}} / {{stat.namespace??'—'}}</dd></div>
<div><dt>最近加载</dt><dd>{{time(stat.loadedAt)}}</dd></div><div><dt>最近来源确认</dt><dd>{{time(stat.confirmedAt)}}</dd></div>
<div><dt>有效截止</dt><dd>{{time(stat.validUntil)}}</dd></div>
<div><dt>同步结果</dt><dd>{{stat.syncResult??'—'}}</dd></div><div><dt>最近异常</dt><dd>{{stat.lastFailure??'—'}}</dd></div>
<div><dt>网关快照有效</dt><dd>{{stat.effective===undefined?'未知':stat.effective?'是':'否'}}</dd></div>
</dl></section>
<section class="card"><div class="bar"><h2>策略修订 R{{d.revision}}</h2><span class="pill">{{label(d.workflow)}}</span>
<span class="spacer"/><button v-if="edit" @click="s.page=1">编辑工具</button><button v-if="edit" @click="s.page=2">编辑授权</button></div>
<p>审核范围 {{d.scope==='*'?'全局':label(d.scope)}} · 审核意见 {{d.note||'—'}}</p>
<p>策略到期时间 {{time(s.current?.expiresAt)}} → {{time(d.config.expiresAt)}}</p>
<div class="filters" v-if="writable">
<button class="primary" v-if="edit&&d.revision&&['DRAFT','REJECTED'].includes(d.workflow)" @click="transition('submit','提交审核')">提交审核</button>
<template v-if="review&&d.workflow==='PENDING_REVIEW'"><input v-model.trim="note" maxlength="240" placeholder="审核意见，请勿输入敏感信息">
<button :disabled="!note" class="primary" @click="transition('review','审核通过',true)">通过</button>
<button :disabled="!note" class="bad" @click="transition('review','拒绝',false)">拒绝</button></template>
<button class="primary" v-if="review&&d.workflow==='APPROVED'" @click="transition('publish','发布')">发布已审核策略</button></div>
<h3>草稿与当前版本差异</h3>
<Grid :rows="changes" :columns="['工具','已发布','当前草稿']" v-slot="{row:r}"><td>{{r.name}}</td>
<td><div v-for="line in r.before" :key="line">{{line}}</div></td><td><div v-for="line in r.after" :key="line">{{line}}</div></td></Grid></section>
<h2>发布历史</h2><Grid :rows="s.versions" :columns="['版本','发布时间','操作']" v-slot="{row:v}">
<td>V{{v.version}}</td><td>{{time(v.publishedAt)}}</td><td><button @click="show(v.version)">查看内容</button></td></Grid>
<Drawer v-if="history" :title="'历史版本 V'+history.version" @close="closeHistory">
<button v-if="platform&&writable" @click="restore">复制为新草稿</button><pre>{{JSON.stringify(history,null,2)}}</pre></Drawer>
</template>

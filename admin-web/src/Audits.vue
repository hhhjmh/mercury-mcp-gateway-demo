<script setup lang="ts">
import {ref,reactive,onMounted} from 'vue'
import {state as s,request,label,time,iso,platform,failed} from './console'
import Drawer from './Drawer.vue'
type Row=Record<string,any>
const calls=ref(false),busy=ref(false),page=ref(1),more=ref(false)
const filters=reactive<Record<string,string>>({}),rows=ref<Row[]>([]),selected=ref<Row>(),health=ref<Row>()
const fields={server:'服务',tool:'工具',operation:'操作或阶段',outcome:'结果码',version:'策略版本',requestId:'requestId'}
async function query(next=1){
  if(busy.value)return
  busy.value=true;s.error='';rows.value=[];more.value=false;page.value=next
  try{
    const payload:Row={page:next}
    for(const [k,v] of Object.entries(filters))if(v)payload[k]=k==='from'||k==='until'?iso(v):['version','revision'].includes(k)?Number(v):v
    if(calls.value)health.value=await request<Row>('/audits/status')
    const result=await request<{items:Row[];more:boolean}>('/audits/'+(calls.value?'calls':'management'),'POST',payload)
    rows.value=result.items;more.value=result.more
  }catch(e){failed(e)}finally{busy.value=false}
}
function reset(isCall:boolean){
  calls.value=isCall;health.value=undefined
  for(const k in filters)delete filters[k]
  if(isCall&&!platform.value) filters.server=s.servers[0]?.name??''
  if(!isCall||platform.value||filters.server)query()
  else rows.value=[]
}
function correlate(){
  const row=selected.value!
  selected.value=undefined
  for(const k in filters)delete filters[k]
  filters.requestId=row.request_id
  if(calls.value&&!platform.value)filters.server=row.server_id
  query()
}
onMounted(()=>query())
</script>
<template>
<div class="filters"><button v-for="(tab,i) in ['管理操作','工具调用']" :key="tab" :disabled="busy" :class="{primary:calls===!!i}" @click="reset(!!i)">{{tab}}</button></div>
<p v-if="calls&&health" class="hint">审计存储 {{health.ready?'在线':'重试中'}} · 排队 {{health.queued}} · 累计失败 {{health.failures}} · 丢弃 {{health.dropped}} · 隔离 {{health.permanentFailures}} · 最近故障 {{health.lastFailure}} · 最近成功 {{time(health.lastSuccessAt)}} · 主体关联 {{health.keyId==='UNAVAILABLE'?'密钥不可用':health.keyId}}</p>
<form class="filters" @submit.prevent="query()">
<label>开始时间<input type="datetime-local" v-model="filters.from"></label><label>结束时间<input type="datetime-local" v-model="filters.until"></label>
<label v-for="(title,k) in fields" :key="k">{{title}}
<select v-if="k==='server'" v-model="filters.server" :required="calls&&!platform"><option v-if="!calls||platform" value="">全部服务</option><option v-for="srv in s.servers" :key="srv.name">{{srv.name}}</option></select>
<input v-else v-model.trim="filters[k]" :type="k==='version'?'number':'text'" :placeholder="String(k)"></label>
<label>调用应用<input v-model.trim="filters.application"></label><label>脱敏主体<input v-model.trim="filters.subjectRef"></label><label v-if="calls">traceId<input v-model.trim="filters.traceId"></label>
<template v-else>
<label>事件类别<select v-model="filters.eventKind"><option value="">全部类别</option><option value="RELEASE">正式发布差异</option><option value="DRAFT">草稿编辑</option><option value="REVIEW">审核与发布流程</option><option value="ACTION">其他操作及历史记录</option></select></label>
<label>管理账号<input v-model.trim="filters.actor"></label><label>草稿修订<input type="number" v-model="filters.revision"></label>
<label>授权主体类型<select v-model="filters.subjectType"><option value="">全部类型</option><option v-for="k in ['USER','DEPARTMENT','ROLE','APPLICATION']" :key="k" :value="k">{{label(k)}}</option></select></label>
</template>
<button class="primary" :disabled="busy">查询</button><button type="button" :disabled="busy" @click="reset(calls)">重置</button></form>
<section class="table"><div class="scroll"><table><thead><tr><th>时间</th><th>主体</th><th>服务 / 工具</th><th>操作 / 阶段</th><th>版本</th><th>结果</th><th>关联</th></tr></thead>
<tbody><tr v-for="r in rows" :key="r.event_id??r.request_id+r.stage">
<td>{{time(r.recorded_at)}}</td><td>{{r.actor??r.application??'—'}}<small>{{r.subject_ref??label(r.department)}}</small><small v-if="r.subject_type">{{r.application}} · {{label(r.subject_type)}}</small></td>
<td>{{r.server_id??'—'}}<small>{{r.tool_name}}</small></td><td>{{label(r.stage??r.operation)}}<small>{{r.stage??r.operation}}</small></td>
<td><span v-if="r.event_kind==='RELEASE'">正式发布 V{{r.previous_version}} → </span><span v-else-if="r.event_kind==='DRAFT'">草稿基于 </span>V{{r.policy_version}}<small v-if="r.revision">R{{r.revision}}</small></td><td>{{r.outcome==='FAILED'?'操作失败':label(r.outcome)}}<small>{{r.reason}}</small></td>
<td><button @click="selected=r">详情</button></td></tr></tbody></table></div>
<p v-if="!rows.length" class="empty">{{busy?'加载中…':'暂无符合条件的记录'}}</p>
<div class="pager"><button :disabled="busy||page===1" @click="query(page-1)">上一页</button>{{page}}
<button :disabled="busy||!more" @click="query(page+1)">下一页</button></div></section>
<Drawer v-if="selected" title="审计详情" @close="selected=undefined">
<button @click="correlate">按 requestId 查看关联事件</button>
<p v-if="selected.event_kind==='RELEASE'">正式发布差异 · 审核人 {{selected.reviewer}} · 发布人 {{selected.publisher}}。实际生效请核对 Gateway 同步状态。部门和角色的假名不代表调用用户。</p>
<p v-if="calls">派发 {{selected.dispatched?'已提交':'未派发'}} · 服务端执行 {{selected.executed==null?'未知':selected.executed?'已进入业务方法':'未进入业务方法'}} · 耗时 {{selected.elapsed_us}} μs。业务执行请用下游请求标识和 traceId 核对服务端记录。</p>
<div class="pair" v-for="(v,k) in selected" :key="k"><span>{{k}}</span><b>{{v??'—'}}</b></div>
</Drawer></template>

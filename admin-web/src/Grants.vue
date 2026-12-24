<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {state as s,edit,writable,grants,patch,label,time,iso} from './console'
import type {Grant,SubjectType} from './api'
import Grid from './Grid.vue'
import Drawer from './Drawer.vue'
const server=ref(s.tools.find(t=>t.gatewayToolName===s.selected)?.asset.serverId??s.servers[0]?.name)
const tools=computed(()=>s.tools.filter(r=>r.asset.serverId===server.value))
const tool=computed(()=>tools.value.find(t=>t.gatewayToolName===s.selected)??tools.value[0])
watch(server,()=>s.selected=tools.value[0]?.gatewayToolName??'')
const published=ref(false),form=ref<Grant>(),index=ref(-1),from=ref(''),until=ref('')
const rows=computed(()=>tool.value?grants(tool.value,published.value?s.current:s.draft?.config):[])
const editable=computed(()=>edit.value&&writable.value&&!published.value&&tool.value?.review==='APPROVED')
const kinds:SubjectType[]=['USER','DEPARTMENT','ROLE','APPLICATION']
function local(v?:string){
  if(!v)return ''
  const d=new Date(v)
  return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,23)
}
function open(row?:Grant){
  index.value=row?rows.value.indexOf(row):-1
  from.value=local(row?.validFrom);until.value=local(row?.validUntil)
  form.value=row?{...row}:{asset:tool.value!.asset,application:'',subjectType:'USER',subjectId:'',enabled:true}
}
function save(){
  const g=form.value!
  const id=g.subjectType==='APPLICATION'?g.application:g.subjectId
  const next={...g,subjectId:id,validFrom:iso(from.value),validUntil:iso(until.value)}
  const list=rows.value.slice()
  list.splice(index.value<0?list.length:index.value, index.value<0?0:1,next)
  if(confirm('确认保存 '+g.application+' / '+label(g.subjectType)+' / '+id+' 至草稿？'))patch(tool.value!,list)
}
function remove(row:Grant){if(confirm('确认撤销此授权？审核发布后生效。'))patch(tool.value!,rows.value.filter(g=>g!==row))}
</script>
<template>
<div class="filters"><select v-model="server"><option v-for="r in s.servers" :key="r.name">{{r.name}}</option></select>
<select :value="tool?.gatewayToolName" @change="s.selected=($event.target as HTMLSelectElement).value">
<option v-for="t in tools" :key="t.name" :value="t.gatewayToolName">{{t.name}}</option></select>
<select v-model="published"><option :value="false">草稿授权</option><option :value="true">已发布授权</option></select>
<span class="spacer"/><button class="primary" v-if="editable" @click="open()">新增授权</button></div>
<p class="hint" v-if="!tool||tool.review!=='APPROVED'">请先同步工具、设置归属并完成工具审核。</p>
<Grid :rows="rows" :columns="['调用应用','主体类型','主体标识','生效时间','失效时间','启用状态','操作']" v-slot="{row:g}">
<td>{{g.application}}</td><td>{{label(g.subjectType)}}</td><td>{{g.subjectId}}</td>
<td>{{time(g.validFrom)}}</td><td>{{time(g.validUntil)}}</td><td><span class="pill" :class="{good:g.enabled}">{{g.enabled?'已启用':'已停用'}}</span></td>
<td><template v-if="editable"><button @click="open(g)">编辑</button> <button class="bad" @click="remove(g)">撤销</button></template><span v-else>只读</span></td></Grid>
<Drawer v-if="form" :title="index<0?'新增授权':'编辑授权'" @close="form=undefined">
<p>{{tool?.gatewayToolName}}</p><form @submit.prevent="save">
<label>调用应用<input v-model.trim="form.application" required></label>
<label>主体类型<select v-model="form.subjectType" @change="form.subjectId=''"><option v-for="k in kinds" :key="k" :value="k">{{label(k)}}</option></select></label>
<label v-if="form.subjectType!=='APPLICATION'">主体标识<input v-model.trim="form.subjectId" required></label>
<p v-else>纯应用主体与调用应用一致，仅匹配无用户的应用身份。</p>
<label>生效时间<input type="datetime-local" step="0.001" v-model="from"></label>
<label>失效时间<input type="datetime-local" step="0.001" v-model="until"></label>
<p>使用本地时间，留空表示不限。失效时刻起拒绝。</p>
<label><input type="checkbox" v-model="form.enabled"> 启用授权</label>
<button class="primary" :disabled="!!from&&!!until&&from>=until">保存到草稿</button></form></Drawer>
</template>

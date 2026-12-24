<script setup lang="ts">
import {computed,ref} from 'vue'
import {state as s,label,platform,run,request} from './console'
import type {Server} from './api'
import Grid from './Grid.vue'
import Drawer from './Drawer.vue'
const search=ref(''), dept=ref(''), owner=ref(''), selected=ref<Server>()
const rows=computed(()=>s.servers.filter(r=>[r.name,r.department,r.owner,label(r.department)].join(' ').includes(search.value.trim())))
const tools=(r:Server)=>s.tools.filter(t=>t.asset.serverId===r.name)
const instances=(r:Server)=>tools(r).find(t=>t.gateway)?.gateway?.instances
function details(row:Server){selected.value=row;dept.value=row.department??'';owner.value=row.owner??''}
function sync(){
  if(confirm('从 Nacos 同步全部技术定义？离线资产会保留。'))run(()=>request('/sync','POST'),'已同步技术资产，新增工具默认关闭')
}
function save(){
  const server=selected.value!.name
  if(confirm('确认更新 '+server+' 的负责人及归属？跨部门转移将重置工具审核。'))
    run(()=>request('/servers/'+server+'/owner','PUT',{department:dept.value,owner:owner.value}),'已保存业务归属')
}
</script>
<template>
<div class="filters"><input type="search" placeholder="搜索服务、部门或负责人" v-model="search"><span class="spacer"/>
<button class="primary" v-if="platform" @click="sync">同步 Nacos 资产</button></div>
<Grid :rows="rows" :columns="['服务 / 版本','协议','发现状态','归属 / 负责人','健康实例','工具数','操作']" v-slot="{row:r}">
<td><b>{{r.name}}</b><small>{{r.version||'版本未知'}}</small></td><td>{{r.protocol}}</td>
<td><span class="pill" :class="{good:r.discovered}">{{r.discovered?'已发现':'目录离线'}}</span></td>
<td>{{r.department?label(r.department):'待归属'}}<small>{{r.owner}}</small></td>
<td>{{instances(r)?.filter(i=>i.healthy).length??'未知'}} / {{instances(r)?.length??'—'}}</td>
<td>{{tools(r).length}}</td><td><button @click="details(r)">详情{{platform?'与归属':''}}</button></td>
</Grid>
<Drawer v-if="selected" :title="selected.name" @close="selected=undefined">
<p>{{selected.description||'暂无描述'}}</p><p>{{selected.environment}} / {{selected.namespace}} · {{selected.protocol}} · {{selected.version}}</p>
<p>最近发现 {{selected.syncedAt}}</p>
<h3>业务归属</h3>
<form v-if="platform" @submit.prevent="save">
<label>部门<select required v-model="dept"><option disabled value="">选择部门</option><option value="research">研发部</option><option value="customer">客户部</option></select></label>
<label>负责人标识<input v-model.trim="owner" required pattern="[a-zA-Z0-9_.\-]{1,80}"></label><button class="primary">保存归属</button></form>
<p v-else>{{label(selected.department)}} · {{selected.owner}}</p>
<h3>实时实例</h3><p v-if="!instances(selected)?.length">没有可确认的实例</p>
<p v-for="i in instances(selected)" :key="i.ip+i.port">{{i.ip}}:{{i.port}} · {{i.healthy?'健康':'不健康'}}</p>
<h3>工具清单</h3><p v-for="t in tools(selected)" :key="t.name">{{t.name}} · {{label(t.review)}}</p>
</Drawer>
</template>

<script setup lang="ts">
import {ref,computed} from 'vue'
import {state as s,review,edit,writable,publication,grants,patch,run,request,label} from './console'
import type {Tool} from './api'
import Grid from './Grid.vue'
import Drawer from './Drawer.vue'
const server=ref(''),dept=ref(''),search=ref(''),status=ref(''),selected=ref<Tool>()
const departments=computed(()=>[...new Set(s.servers.flatMap(r=>r.department?[r.department]:[]))])
const rows=computed(()=>s.tools.filter(t=>(!server.value||t.asset.serverId===server.value)&&(!dept.value||t.department===dept.value)
  &&t.gatewayToolName.includes(search.value.trim())&&(!status.value||t.review===status.value||
  (status.value==='listed'&&publication(t,s.current??null).published)||(status.value==='offline'&&!t.gateway?.routable))))
function decide(t:Tool,approved:boolean){
  if(confirm((approved?'审核通过 ':'拒绝工具 ')+t.gatewayToolName+'？'))
    run(()=>request('/tools/'+t.asset.serverId+'/'+t.name+'/review','POST',{approved}),'已记录工具审核结果')
}
function toggle(t:Tool,field:'published'|'exposure'){
  if(confirm('确认修改 '+t.gatewayToolName+' 的草稿状态？审核发布后生效。'))
    patch(t,grants(t),{[field]:!publication(t)[field]})
}
function pretty(value?:string){try{return value?JSON.stringify(JSON.parse(value),null,2):'未声明'}catch{return '定义格式异常'}}
</script>
<template>
<div class="filters"><select v-model="server"><option value="">全部服务</option><option v-for="r in s.servers" :key="r.name">{{r.name}}</option></select>
<select v-model="dept"><option value="">全部部门</option><option v-for="d in departments" :key="d" :value="d">{{label(d)}}</option></select>
<select v-model="status"><option value="">全部状态</option><option v-for="v in ['PENDING','APPROVED','REJECTED']" :key="v" :value="v">{{label(v)}}</option>
<option value="listed">已发布上架</option><option value="offline">无可用路由</option></select><input placeholder="搜索工具名" v-model="search"></div>
<Grid :rows="rows" :columns="['工具 / 服务','技术目录 / 实例','审核','已发布策略','草稿 / 授权条数','操作']" v-slot="{row:t}">
<td><b>{{t.name}}</b><small>{{t.asset.serverId}} · {{label(t.department)}}</small></td>
<td>{{t.discovered?'已注册':'未发现'}}<small>{{t.gateway?(t.gateway.healthy?'健康':'不健康')+(t.gateway.routable?' · 可路由':' · 不可路由'):'实时状态未知'}}</small></td>
<td><span class="pill" :class="{good:t.review==='APPROVED'}">{{label(t.review)}}</span></td>
<td>{{publication(t,s.current).published?'上架':'下架'}} · {{publication(t,s.current).exposure?'曝光':'隐藏'}}<small>{{grants(t,s.current).length}} 条授权</small></td>
<td>{{publication(t).published?'上架':'下架'}} · {{publication(t).exposure?'曝光':'隐藏'}} · {{grants(t).length}}</td>
<td><button @click="selected=t">详情与治理</button></td></Grid>
<Drawer v-if="selected" :title="selected.name" @close="selected=undefined">
<b>{{selected.gatewayToolName}}</b><p>{{selected.description}}</p>
<p>Gateway 注册 {{selected.gateway?.gatewayRegistered?'已注册':selected.gateway?'未注册':'未知'}} · {{label(selected.review)}}</p>
<div class="filters" v-if="review&&selected.department"><button :disabled="!selected.discovered" @click="decide(selected,true)">审核通过</button>
<button class="bad" @click="decide(selected,false)">拒绝</button></div>
<div class="filters"><template v-if="edit&&selected.review==='APPROVED'">
<button :disabled="!writable" @click="toggle(selected,'published')">{{publication(selected).published?'下架':'上架'}}至草稿</button>
<button :disabled="!writable" @click="toggle(selected,'exposure')">{{publication(selected).exposure?'隐藏':'曝光'}}至草稿</button></template>
<button @click="s.selected=selected.gatewayToolName;s.page=2">查看授权</button></div>
<h3>输入 Schema</h3><pre>{{pretty(selected.inputSchema)}}</pre>
<h3>输出 Schema</h3><pre>{{pretty(selected.outputSchema)}}</pre></Drawer>
</template>

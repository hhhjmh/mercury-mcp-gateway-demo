<script setup lang="ts" generic="T">
import { ref,computed,watch } from 'vue'
const props=defineProps<{rows:T[];columns:string[]}>()
const page=ref(1)
const items=computed(()=>props.rows.slice((page.value-1)*10,page.value*10))
watch(()=>props.rows,()=>page.value=1)
</script>
<template>
<section class="table"><div class="scroll"><table><thead><tr><th v-for="c in columns" :key="c">{{c}}</th></tr></thead>
<tbody><tr v-for="(row,index) in items" :key="index"><slot :row="row"/></tr></tbody></table></div>
<p v-if="!items.length" class="empty">暂无符合条件的记录</p>
<div class="pager">共 {{rows.length}} 项 <button :disabled="page===1" @click="page--">上一页</button>{{page}}
<button :disabled="page*10>=rows.length" @click="page++">下一页</button></div></section>
</template>

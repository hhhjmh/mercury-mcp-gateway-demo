<script setup lang="ts">
import { state } from './console'
defineProps<{title:string}>()
defineEmits(['close'])
</script>
<template><div class="shade" @click.self="$emit('close')"><section class="drawer" role="dialog" aria-modal="true" :aria-label="title">
<div class="bar"><h2>{{title}}</h2><button @click="$emit('close')">关闭</button></div>
<p class="alert" v-if="state.error">{{state.error}}</p><slot/></section></div></template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { api, subjects, type GatewayStatus, type Policy, type Rules, type Server, type Subject, type Tool, type ToolRule, type Version } from './api'

const pages = [
  { id: 'catalog', label: 'Server / Tool 管理', mark: '▤', description: '查看 Nacos 服务目录与工具运行状态，管理工具上下架和暴露范围。' },
  { id: 'permissions', label: 'Tool 权限管理', mark: '◇', description: '按服务配置工具授权，保存草稿并发布到 Gateway。' },
  { id: 'settings', label: '系统设置', mark: '⚙', description: '核对 Gateway 运行模式、已发布版本和配置同步状态。' },
] as const
type Page = typeof pages[number]['id']
const selectedPage = ref<Page>('catalog')
const active = computed(() => pages.find(page => page.id === selectedPage.value)!)
const tokenInput = ref('')
const connections = ref('')
const connected = computed(() => connections.value !== '')
const client = () => api(connections.value)
const busy = ref(false)
const working = ref(false)
const notice = ref('')
const alert = ref('')
const catalogError = ref('')
const gatewayError = ref('')
const servers = ref<Server[]>([])
const server = ref<Server | null>(null)
const tools = ref<Tool[]>([])
const selectedTool = ref('')
const editorText = ref<Record<string, string>>({})
const editorField = (field: Subject) => [server.value?.id, selectedTool.value, field].join('/')
const current = ref<Policy | null>(null)
const draft = ref<Policy>({ schemaVersion: 1, version: 1, servers: [] })
const revision = ref<number | null>(null)
const dirty = ref(false)
const versions = ref<Version[]>([])
const history = ref<Policy | null>(null)
const health = ref<GatewayStatus | null>(null)
const targetMode = ref<'ADMIN' | 'XINGYUN'>('ADMIN')
const resetMode = () => { if (health.value) targetMode.value = health.value.mode }
const actionsDisabled = computed(() => working.value || busy.value)
const editorTools = computed(() => {
  const selected = server.value
  if (!selected) return []
  const configured = draft.value.servers.find(rule => rule.name === selected.name && rule.namespace === selected.namespace)
  return [...new Set([...tools.value.map(tool => tool.name), ...(configured?.tools.map(tool => tool.name) ?? [])])]
})
const editor = computed(() => server.value ? findRule(draft.value, server.value, selectedTool.value) : undefined)
const fields: Record<Subject, string> = { applications: '应用', departments: '部门', roles: '角色', users: '用户' }
const configText = computed(() => 'mercury:\n  mcp:\n    permission:\n      mode: ' + targetMode.value + '\n')
const versionLabel = (version?: number) => version ? 'v' + version : '—'
const formatTime = (time: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(time))
const message = (error: unknown) => error instanceof Error ? error.message : '操作失败'
const newRules = (): Rules => ({ applications: [], departments: [], roles: [], users: [] })
let selection = 0

function findRule(policy: Policy | null, active: Server, name: string) {
  return policy?.servers.find(entry => entry.name === active.name && entry.namespace === active.namespace)
    ?.tools.find(tool => tool.name === name)
}
function getRule(active: Server, name: string): ToolRule {
  let entry = draft.value.servers.find(rule => rule.name === active.name && rule.namespace === active.namespace)
  if (!entry) { entry = { namespace: active.namespace, name: active.name, tools: [] }; draft.value.servers.push(entry) }
  let tool = entry.tools.find(rule => rule.name === name)
  if (!tool) { tool = { name, exposure: false, permission: newRules() }; entry.tools.push(tool) }
  return tool
}
function selectPage(page: Page) {
  selectedPage.value = page
  if (page === 'settings' && connected.value) void loadHealth()
}
async function selectServer(entry: Server | null) {
  const stamp = ++selection
  const previous = server.value?.id === entry?.id ? selectedTool.value : ''
  server.value = entry
  selectedTool.value = previous
  tools.value = []
  catalogError.value = ''
  if (!entry) return
  try {
    const rows = await client().tools(entry.id)
    if (selection !== stamp) return
    tools.value = rows
    selectedTool.value = editorTools.value.includes(previous) ? previous : editorTools.value[0] ?? ''
  } catch (error) { if (selection === stamp) catalogError.value = message(error) }
}
async function loadCatalog() {
  try {
    servers.value = await client().servers()
    await selectServer(servers.value.find(entry => entry.id === server.value?.id) ?? servers.value[0] ?? null)
  } catch (error) { catalogError.value = message(error) }
}
async function loadHealth() {
  try { health.value = await client().status(); gatewayError.value = '' }
  catch (error) { health.value = null; gatewayError.value = message(error) }
}
async function loadPolicy() {
  const [saved, published, history] = await Promise.all([client().draft(), client().current(), client().versions()])
  current.value = published
  versions.value = history
  revision.value = saved?.revision ?? null
  draft.value = saved?.config ?? (published ? structuredClone(JSON.parse(JSON.stringify(published))) : { schemaVersion: 1, version: 1, servers: [] })
  dirty.value = false
  editorText.value = {}
}
async function connect() {
  const token = tokenInput.value.trim()
  if (!token || busy.value) return
  busy.value = true; notice.value = ''; alert.value = ''
  connections.value = token
  try {
    await loadPolicy()
    tokenInput.value = ''
    await Promise.all([loadCatalog(), loadHealth()])
    resetMode()
  } catch (error) { connections.value = ''; alert.value = message(error) }
  finally { busy.value = false }
}
function disconnect() {
  connections.value = ''; alert.value = ''; notice.value = ''; history.value = null
  health.value = null; server.value = null; tools.value = []; servers.value = []
}
async function action(run: () => Promise<void>) {
  if (actionsDisabled.value) return
  working.value = true; notice.value = ''; alert.value = ''
  try { await run() } catch (error) { alert.value = message(error) } finally { working.value = false }
}
function exposure(name: string) {
  if (!server.value) return
  const tool = getRule(server.value, name)
  tool.exposure = !tool.exposure
  dirty.value = true
}
function edit(name: string) { selectedTool.value = name; selectPage('permissions') }
function setSubjects(field: Subject, event: Event) {
  if (!server.value || !selectedTool.value) return
  const text = (event.target as HTMLTextAreaElement).value
  editorText.value[editorField(field)] = text
  getRule(server.value, selectedTool.value).permission[field] = [...new Set(text.split(/[\s,，]+/).filter(Boolean))]
  dirty.value = true
}
function save() {
  void action(async () => {
    const saved = await client().save(draft.value)
    revision.value = saved.revision; draft.value = saved.config; dirty.value = false; editorText.value = {}
    notice.value = '草稿已保存，发布后才会更新权限。'
  })
}
function publish() {
  const candidate = revision.value
  if (candidate === null || dirty.value) return
  void action(async () => {
    const published = await client().publish(candidate)
    current.value = published
    notice.value = '已发布 ' + versionLabel(published.version) + '，等待 Gateway 同步。'
    await Promise.all([client().versions().then(result => { versions.value = result }), loadHealth()])
  })
}
function lifecycle(tool: Tool) {
  const active = server.value
  if (!active || !tool.gateway) return
  const enabled = !tool.gateway.nacosEnabled
  void action(async () => {
    await client().lifecycle(active.id, tool.name, enabled)
    notice.value = tool.name + (enabled ? ' 已上架。' : ' 已下架。')
    if (server.value?.id === active.id) await selectServer(active)
  })
}
function showVersion(version: number) { void action(async () => { history.value = await client().version(version) }) }
function downloadConfig() {
  const url = URL.createObjectURL(new Blob([configText.value], { type: 'text/yaml' }))
  const link = document.createElement('a')
  link.href = url; link.download = 'mercury-mode.yml'; link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
const syncText = computed(() => {
  if (!health.value) return '未读取'
  if (health.value.syncResult === 'WAITING') return '等待首个版本'
  if (health.value.syncResult !== 'IN_SYNC') return health.value.syncResult
  if (health.value.mode === 'XINGYUN') return '本地配置已加载'
  return current.value?.version === health.value.loadedVersion ? '已同步' : '等待加载已发布版本'
})
</script>

<template>
  <div class="shell">
    <aside class="sidebar">
      <a class="brand" href="#" @click.prevent="selectPage('catalog')"><span class="brand-mark">M</span><span>Mercury<small>MCP 控制台</small></span></a>
      <nav aria-label="管理模块">
        <button v-for="page in pages" :key="page.id" :class="{ active: page.id === selectedPage }"
          :aria-current="page.id === selectedPage ? 'page' : undefined" @click="selectPage(page.id)">
          <span class="nav-mark" aria-hidden="true">{{ page.mark }}</span>{{ page.label }}
        </button>
      </nav>
      <div class="sidebar-footer"><span class="dot" :class="{ online: connected }"></span>{{ connected ? '管理接口已连接' : '管理接口未连接' }}</div>
    </aside>

    <div class="content">
      <header class="topbar">
        <span>Mercury Admin <span class="breadcrumb">/ {{ active.label }}</span></span>
        <button v-if="connected" class="quiet" :disabled="actionsDisabled" @click="disconnect">断开连接</button>
        <span v-else class="chip">本地 Demo</span>
      </header>

      <main>
        <section class="heading"><h1>{{ active.label }}</h1><p>{{ active.description }}</p></section>
        <p v-if="alert" class="banner error" role="alert">{{ alert }}</p>
        <p v-if="notice" class="banner success" role="status">{{ notice }}</p>

        <section v-if="!connected || busy" class="panel login-panel">
          <h2>连接管理接口</h2>
          <p>输入本地 Admin Backend 的管理令牌。</p>
          <form class="login-form" @submit.prevent="connect">
            <label for="token">管理令牌</label>
            <div><input id="token" v-model="tokenInput" type="password" autocomplete="off" required>
              <button class="primary" :disabled="busy || !tokenInput.trim()">{{ busy ? '连接中…' : '连接' }}</button></div>
          </form>
        </section>

        <template v-else-if="selectedPage === 'catalog' || selectedPage === 'permissions'">
          <div class="split">
            <section class="panel servers">
              <div class="panel-head"><h2>MCP Server</h2><button class="quiet" :disabled="actionsDisabled" @click="action(loadCatalog)">刷新</button></div>
              <p v-if="!servers.length" class="empty">暂无服务</p>
              <button v-for="entry in servers" :key="entry.id" class="server-item" :class="{ picked: server?.id === entry.id }"
                :aria-pressed="server?.id === entry.id" :disabled="actionsDisabled" @click="selectServer(entry)">
                <strong>{{ entry.name }}</strong><small>{{ entry.namespace }} <span v-if="entry.protocol">· {{ entry.protocol }}</span></small>
              </button>
            </section>
            <div class="stack">
              <section class="panel">
                <div class="panel-head">
                  <div><h2>{{ selectedPage === 'catalog' ? '工具目录' : '权限配置' }}</h2><p v-if="server">{{ server.name }}</p></div>
                  <span v-if="dirty" class="chip amber">有未保存的修改</span>
                  <span v-else-if="revision !== null" class="chip">草稿修订 {{ revision }}</span>
                </div>
                <p v-if="catalogError" class="banner error inline" role="alert">{{ catalogError }}</p>
                <div v-if="selectedPage === 'catalog' && tools.length" class="table-wrap">
                  <table><thead><tr><th>工具</th><th>生命周期</th><th>已发布暴露</th><th>草稿暴露</th><th>操作</th></tr></thead>
                    <tbody><tr v-for="tool in tools" :key="tool.name">
                      <td><strong class="code">{{ tool.name }}</strong><small v-if="tool.description">{{ tool.description }}</small></td>
                      <td><span class="chip" :class="(tool.gateway?.nacosEnabled ?? tool.enabled) ? 'green' : 'grey'">{{ (tool.gateway?.nacosEnabled ?? tool.enabled) ? '已上架' : '已下架' }}</span>
                        <small v-if="tool.gateway && !tool.gateway.inSync">待 Gateway 同步</small>
                        <small v-if="!tool.gateway">Gateway 状态未确认</small></td>
                      <td><span class="chip" :class="server && findRule(current, server, tool.name)?.exposure ? 'blue' : 'grey'">{{ server && findRule(current, server, tool.name)?.exposure ? '暴露' : '隐藏' }}</span></td>
                      <td>{{ server && findRule(draft, server, tool.name)?.exposure ? '暴露' : '隐藏' }}</td>
                      <td><div class="row-actions"><button class="quiet" :disabled="actionsDisabled || !tool.gateway" @click="lifecycle(tool)">{{ (tool.gateway?.nacosEnabled ?? tool.enabled) ? '下架' : '上架' }}</button>
                        <button class="quiet" :disabled="actionsDisabled" @click="exposure(tool.name)">{{ server && findRule(draft, server, tool.name)?.exposure ? '隐藏' : '暴露' }}</button>
                        <button class="quiet" :disabled="actionsDisabled" @click="edit(tool.name)">编辑权限</button></div></td>
                    </tr></tbody>
                  </table>
                </div>
                <p v-else-if="selectedPage === 'catalog'" class="empty">{{ server ? '暂无工具' : '选择一个 MCP Server 查看工具。' }}</p>

                <div v-if="selectedPage === 'permissions' && editorTools.length" class="editor">
                  <label>Tool<select v-model="selectedTool" :disabled="actionsDisabled"><option v-for="item in editorTools" :key="item">{{ item }}</option></select></label>
                  <div class="form-grid">
                    <label v-for="field in subjects" :key="field">{{ fields[field] }} <span class="field-key">{{ field }}</span>
                      <textarea :key="selectedTool + field" :value="editorText[editorField(field)] ?? editor?.permission[field].join(', ') ?? ''" rows="2"
                        :disabled="actionsDisabled" @input="setSubjects(field, $event)"></textarea>
                    </label>
                  </div>
                  <p class="help">每项可用逗号或空格分隔。配置内容仅用于本地 Demo。</p>
                </div>
                <p v-else-if="selectedPage === 'permissions'" class="empty">选择一个服务及其工具编辑权限。</p>
                <div class="panel-foot"><span>已发布 {{ versionLabel(current?.version) }}</span><div class="row-actions">
                  <button :disabled="actionsDisabled || !dirty" @click="save">保存草稿</button>
                  <button class="primary" :disabled="actionsDisabled || dirty || revision === null" @click="publish">发布配置</button>
                </div></div>
              </section>

              <section v-if="selectedPage === 'permissions'" class="panel">
                <div class="panel-head"><h2>已发布版本</h2><span class="chip">{{ versions.length }} 个版本</span></div>
                <p v-if="!versions.length" class="empty">暂无已发布版本。</p>
                <div v-else class="table-wrap"><table><thead><tr><th>版本</th><th>发布时间</th><th>操作</th></tr></thead>
                  <tbody><tr v-for="entry in versions" :key="entry.version">
                    <td class="code">{{ versionLabel(entry.version) }}</td><td>{{ formatTime(entry.publishedAt) }}</td>
                    <td><button class="quiet" :disabled="actionsDisabled" @click="showVersion(entry.version)">查看配置</button></td>
                  </tr></tbody></table></div>
                <div v-if="history" class="history"><div class="panel-head"><h3>{{ versionLabel(history.version) }} 配置</h3><button class="quiet" @click="history = null">关闭</button></div><pre>{{ JSON.stringify(history, null, 2) }}</pre></div>
              </section>
            </div>
          </div>
        </template>

        <div v-else class="stack settings">
          <section class="panel">
            <div class="panel-head"><h2>运行状态</h2><button class="quiet" :disabled="actionsDisabled" @click="action(async () => { current = await client().current(); await loadHealth() })">刷新状态</button></div>
            <p v-if="gatewayError" class="banner error inline" role="alert">{{ gatewayError }}</p>
            <dl class="stats"><div><dt>当前运行模式</dt><dd>{{ health?.mode ?? '—' }}</dd></div>
              <div><dt>Admin 已发布版本</dt><dd>{{ versionLabel(current?.version) }}</dd></div>
              <div><dt>Gateway 已加载版本</dt><dd>{{ versionLabel(health?.loadedVersion) }}</dd></div>
              <div><dt>最近配置同步</dt><dd class="sync">{{ syncText }}</dd></div>
            </dl>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>启动配置</h2></div>
            <div class="editor"><label>下次启动模式<select v-model="targetMode"><option value="ADMIN">ADMIN</option><option value="XINGYUN">XINGYUN</option></select></label>
              <p class="help">导出的配置在下次启动时应用。</p><pre>{{ configText }}</pre>
              <button @click="downloadConfig">导出启动配置</button>
            </div>
          </section>
        </div>
      </main>
    </div>
  </div>
</template>

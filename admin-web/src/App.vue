<script setup lang="ts">
import { computed, ref } from 'vue'
import { api, type Asset, type GatewayStatus, type Grant, type Policy, type Server, type Tool, type Version } from './api'

const pages = [
  { id: 'catalog', label: 'Server / Tool 管理', mark: '▤', description: '上下架和曝光修改写入草稿，保存并发布后由 ADMIN 模式加载。' },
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
const current = ref<Policy | null>(null)
const draft = ref<Policy>({ schemaVersion: 2, version: 1, assets: [], grants: [] })
const revision = ref<number | null>(null)
const dirty = ref(false)
const versions = ref<Version[]>([])
const history = ref<Policy | null>(null)
const health = ref<GatewayStatus | null>(null)
const targetMode = ref<'ADMIN' | 'XINGYUN'>('ADMIN')
const resetMode = () => { if (health.value) targetMode.value = health.value.mode }
const actionsDisabled = computed(() => working.value || busy.value)
const editorTools = computed(() => tools.value.map(tool => tool.name))
const activeAsset = computed(() => tools.value.find(tool => tool.name === selectedTool.value)?.gateway?.asset)
const grants = computed(() => draft.value.grants.filter(rule => sameAsset(rule.asset, activeAsset.value)))
const configText = computed(() => 'mercury:\n  mcp:\n    permission:\n      mode: ' + targetMode.value + '\n')
const versionLabel = (version?: number) => version ? 'v' + version : '—'
const formatTime = (time: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(time))
const message = (error: unknown) => error instanceof Error ? error.message : '操作失败'
let selection = 0

function sameAsset(a: Asset, b?: Asset) {
  return b && a.environment === b.environment && a.namespace === b.namespace &&
    a.serverId === b.serverId && a.originalToolName === b.originalToolName
}
function publication(asset?: Asset) {
  return draft.value.assets.find(entry => sameAsset(entry.asset, asset))
}
function declare(asset: Asset) {
  if (!publication(asset)) draft.value.assets.push({ asset, published: false, exposure: false })
  dirty.value = true
  return publication(asset)!
}
function toggle(asset: Asset, field: 'published' | 'exposure') {
  const entry = declare(asset)
  entry[field] = !entry[field]
}
function addGrant() {
  const asset = activeAsset.value
  if (!asset) return
  declare(asset)
  draft.value.grants.push({ asset, application: '', subjectType: 'USER', subjectId: '', enabled: true })
}
function removeGrant(grant: Grant) {
  draft.value.grants = draft.value.grants.filter(rule => rule !== grant)
  dirty.value = true
}
function changeTime(grant: Grant, field: 'validFrom' | 'validUntil', event: Event) {
  grant[field] = (event.target as HTMLInputElement).value.trim() || undefined
  dirty.value = true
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
  draft.value = saved?.config ?? (published ? structuredClone(JSON.parse(JSON.stringify(published))) : { schemaVersion: 2, version: 1, assets: [], grants: [] })
  dirty.value = false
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
function edit(name: string) { selectedTool.value = name; selectPage('permissions') }
function save() {
  void action(async () => {
    const saved = await client().save(draft.value, revision.value ?? 0)
    revision.value = saved.revision; draft.value = saved.config; dirty.value = false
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
    await Promise.all([client().versions().then(result => { versions.value = result }), loadHealth(), selectServer(server.value)])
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
                  <table><thead><tr><th>工具</th><th>Gateway 当前状态</th><th>草稿发布</th><th>草稿曝光</th><th>操作</th></tr></thead>
                    <tbody><tr v-for="tool in tools" :key="tool.name">
                      <td><strong class="code">{{ tool.name }}</strong><small v-if="tool.description">{{ tool.description }}</small></td>
                      <td v-if="tool.gateway">{{ tool.gateway.published ? '已上架' : '未上架' }}
                        <small>{{ tool.gateway.healthy ? '有健康实例' : '无健康实例' }} · v{{ tool.gateway.policyVersion }}</small></td>
                      <td v-else>未确认</td>
                      <td>{{ publication(tool.gateway?.asset)?.published ? '上架' : '下架' }}</td>
                      <td>{{ publication(tool.gateway?.asset)?.exposure ? '暴露' : '隐藏' }}</td>
                      <td><div v-if="tool.gateway" class="row-actions">
                        <button class="quiet" :disabled="actionsDisabled" @click="toggle(tool.gateway.asset, 'published')">{{ publication(tool.gateway.asset)?.published ? '下架' : '上架' }}</button>
                        <button class="quiet" :disabled="actionsDisabled" @click="toggle(tool.gateway.asset, 'exposure')">{{ publication(tool.gateway.asset)?.exposure ? '隐藏' : '暴露' }}</button>
                        <button class="quiet" :disabled="actionsDisabled" @click="edit(tool.name)">编辑权限</button></div></td>
                    </tr></tbody></table>
                </div>
                <p v-else-if="selectedPage === 'catalog'" class="empty">{{ server ? '暂无工具' : '选择一个 MCP Server 查看工具。' }}</p>

                <div v-if="selectedPage === 'permissions' && editorTools.length" class="editor">
                  <label>Tool<select v-model="selectedTool" :disabled="actionsDisabled"><option v-for="item in editorTools" :key="item">{{ item }}</option></select></label>
                  <p class="help">每行独立绑定一个应用和一个主体。纯应用规则的主体标识须与应用相同。时间使用 UTC，例如 2027-01-01T00:00:00Z，留空表示不限制。</p>
                  <fieldset v-for="(grant, index) in grants" :key="index" :disabled="actionsDisabled" class="form-grid" @input="dirty = true" @change="dirty = true">
                    <label>应用<input v-model.trim="grant.application"></label>
                    <label>主体类型<select v-model="grant.subjectType"><option value="USER">用户</option><option value="DEPARTMENT">部门</option><option value="ROLE">角色</option><option value="APPLICATION">纯应用</option></select></label>
                    <label>主体标识<input v-model.trim="grant.subjectId"></label>
                    <label>生效时间<input :value="grant.validFrom" @input="changeTime(grant, 'validFrom', $event)"></label>
                    <label>到期时间<input :value="grant.validUntil" @input="changeTime(grant, 'validUntil', $event)"></label>
                    <label><input type="checkbox" v-model="grant.enabled">启用</label>
                    <button class="quiet" @click="removeGrant(grant)">删除规则</button>
                  </fieldset>
                  <button :disabled="actionsDisabled || !activeAsset" @click="addGrant">增加授权</button>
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

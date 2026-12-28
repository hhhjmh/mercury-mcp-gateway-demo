import { computed, reactive, ref } from 'vue'
import { api, ApiError, type Manager, type Server, type Tool, type Policy, type Draft, type Status, type Version, type Asset, type Grant } from './api'

export const nav = ['服务管理','工具管理','权限管理','策略管理','审计管理']
export const roles = {PLATFORM:'平台管理员',EDITOR:'部门管理员',REVIEWER:'审核发布员',READER:'只读人员'}
const labels: Record<string,string> = {
  research:'研发部', customer:'客户部', platform:'平台', PENDING:'待审核', APPROVED:'已审核', REJECTED:'已拒绝',
  DRAFT:'草稿', PENDING_REVIEW:'待审核', PUBLISHED:'已发布', LOCKED:'其他范围编辑中',
  EFFECTIVE:'已生效', WAITING:'等待同步', FAILED:'同步失败', UNAVAILABLE:'来源不可用', EXPIRED:'策略已过期',
  UNKNOWN:'状态未知',GRANT_ENABLE:'启用授权',GRANT_DISABLE:'停用授权',GRANT_INTERVAL:'调整授权期限',
  GATEWAY_DOWN:'Gateway 不可用', NOT_APPLICABLE:'当前模式不适用', APPLICATION:'纯应用', DEPARTMENT:'部门', ROLE:'角色', USER:'用户',
  ADMITTED:'已准入', DENIED:'已拒绝', DISPATCHED:'已派发', COMPLETED:'已完成', SUCCESS:'成功', TIMEOUT:'超时',
  RESULT_UNKNOWN:'结果未知', NOT_AUTHORIZED:'未授权或策略无效', TOOL_OFFLINE:'工具下架或离线', SYNC:'服务同步',
  ASSIGN:'设置归属',OWNER_CHANGE:'变更归属',TOOL_APPROVE:'工具通过',TOOL_REJECT:'工具拒绝',LIST:'上架',DELIST:'下架',
  EXPOSE:'曝光',HIDE:'隐藏',DRAFT_SAVE:'保存草稿',GRANT_ADD:'新增授权',GRANT_EDIT:'修改授权',GRANT_REVOKE:'撤销授权'
}
export const label = (key?:string) => key ? labels[key] ?? key : '—'
export const time = (v?:string) => v ? new Date(v).toLocaleString('zh-CN',{hour12:false}) : '—'
export const iso = (v:string) => v ? new Date(v).toISOString() : undefined
export const key = (a:Asset) => a.serverId+'_tools_'+a.originalToolName
export const state = reactive({
  me:null as Manager|null, page:0, servers:[] as Server[], tools:[] as Tool[], selected:'',
  draft:null as Draft|null, current:null as Policy|null, versions:[] as Version[], status:null as Status|null,
  lastStatusAt:0, busy:false, error:'', notice:'', generation:0
})
export const platform = computed(()=>state.me?.role==='PLATFORM')
export const edit = computed(()=>platform.value || state.me?.role==='EDITOR')
export const review = computed(()=>platform.value || state.me?.role==='REVIEWER')
export const online = computed(()=> {
  const s=state.status
  return s?.state!=='UNKNOWN' && s?.mode==='ADMIN' && s.environment===s.targetEnvironment && s.namespace===s.targetNamespace
})
export const writable = computed(()=>online.value && state.draft?.workflow!=='LOCKED')
let token=''
let session=new AbortController()
let sequence=0
export function invalidate(){
  if(state.status)state.status={...state.status,state:'UNKNOWN',effective:undefined}
}
export function tick(){
  const s=state.status
  if(!s)return
  const now=Date.now()
  if(now<state.lastStatusAt||now-state.lastStatusAt>=12000)return invalidate()
  const deadline=Date.parse(s.validUntil??'')
  if(s.effective&&Number.isFinite(deadline)&&now>=deadline){
    if(s.mode==='ADMIN')s.state='EXPIRED'
    s.effective=false
  }
  if(s.state==='EFFECTIVE'&&(!s.effective||!Number.isFinite(deadline)))invalidate()
}
export async function pollStatus(){
  const id=++sequence
  try{
    const status=await request<Status>('/gateway/status')
    if(id!==sequence)return
    state.status=status
    state.lastStatusAt=Date.now()
    tick()
  }catch(e){
    if(id!==sequence)return
    invalidate()
    if(e instanceof ApiError&&e.status===401)throw e
  }
}
export function request<T>(path:string, method?:string, body?:unknown){return api(token,session.signal)<T>(path,method,body)}
export function logout(){
  token=''
  ++sequence
  session.abort()
  session=new AbortController()
  state.lastStatusAt=0
  Object.assign(state,{me:null,page:0,servers:[],tools:[],selected:'',draft:null,current:null,versions:[],status:null,error:'',notice:''})
  state.generation++
}
export function failed(e:unknown){
  if(e instanceof DOMException&&e.name==='AbortError')return
  if(e instanceof ApiError && e.status===401) logout()
  state.error=e instanceof ApiError?e.message:'连接失败，请检查管理服务后重新加载'
}
export async function refresh(){
  const active=session
  const [me,servers,tools,draft,versions,current]=await Promise.all([
    request<Manager>('/me'),request<Server[]>('/servers'),request<Tool[]>('/tools'),request<Draft>('/policy/draft'),
    request<Version[]>('/policy/versions'),request<Policy>('/policy/current').catch(e=>{
      if(e instanceof ApiError&&e.status===404)return null
      throw e
    }),pollStatus()
  ])
  active.signal.throwIfAborted()
  Object.assign(state,{me,servers,tools,draft,current,versions})
  state.generation++
}
export async function run(work:()=>Promise<unknown>,message=''){
  if(state.busy)return false
  ++sequence
  state.busy=true; state.error='';state.notice=''
  try{
    const active=session
    await work()
    active.signal.throwIfAborted()
    await refresh()
    state.notice=message
    return true
  }catch(e){invalidate();failed(e);return false}finally{state.busy=false}
}
export const login = (value:string)=>{logout();return run(async()=>{token=value})}
export const reload = ()=>run(async()=>{})
export function publication(tool:Tool, policy:Policy|null|undefined=state.draft?.config){
  return policy?.assets.find(p=>key(p.asset)===tool.gatewayToolName) ?? {asset:tool.asset,published:false,exposure:false}
}
export function grants(tool:Tool,policy:Policy|null|undefined=state.draft?.config){
  return policy?.grants.filter(g=>key(g.asset)===tool.gatewayToolName)??[]
}
export function patch(tool:Tool, rules:Grant[], change:Partial<{published:boolean;exposure:boolean}>={}){
  return run(()=>request('/policy/tool?expectedRevision='+state.draft!.revision,'PUT',{
    schemaVersion:2,version:1,assets:[{...publication(tool),...change}],grants:rules
  }), '草稿已保存，需提交审核并发布')
}

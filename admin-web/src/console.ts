import { computed, reactive, ref } from 'vue'
import { api, ApiError, type Manager, type Server, type Tool, type Policy, type Draft, type Status, type Version, type Asset, type Grant } from './api'

export const nav = ['服务管理','工具管理','权限管理','策略管理','审计管理']
export const roles = {PLATFORM:'平台管理员',EDITOR:'部门管理员',REVIEWER:'审核发布员',READER:'只读人员'}
const labels: Record<string,string> = {
  research:'研发部', customer:'客户部', platform:'平台', PENDING:'待审核', APPROVED:'已审核', REJECTED:'已拒绝',
  DRAFT:'草稿', PENDING_REVIEW:'待审核', PUBLISHED:'已发布', LOCKED:'其他范围编辑中',
  EFFECTIVE:'已生效', WAITING:'等待同步', FAILED:'同步失败', UNAVAILABLE:'来源不可用', EXPIRED:'策略已过期',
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
  busy:false, error:'', notice:'', generation:0
})
export const platform = computed(()=>state.me?.role==='PLATFORM')
export const edit = computed(()=>platform.value || state.me?.role==='EDITOR')
export const review = computed(()=>platform.value || state.me?.role==='REVIEWER')
export const online = computed(()=> {
  const s=state.status
  return s?.mode==='ADMIN' && s.environment===s.targetEnvironment && s.namespace===s.targetNamespace
})
export const writable = computed(()=>online.value && state.draft?.workflow!=='LOCKED')
let token=''
export function request<T>(path:string, method?:string, body?:unknown){return api(token)<T>(path,method,body)}
export function logout(){
  token=''
  Object.assign(state,{me:null,page:0,servers:[],tools:[],selected:'',draft:null,current:null,versions:[],status:null,error:'',notice:''})
  state.generation++
}
export function failed(e:unknown){
  if(e instanceof ApiError && e.status===401) logout()
  state.error=e instanceof ApiError?e.message:'连接失败，请检查管理服务后重新加载'
}
export async function refresh(){
  const [me,servers,tools,draft,status,versions]=await Promise.all([
    request<Manager>('/me'),request<Server[]>('/servers'),request<Tool[]>('/tools'),request<Draft>('/policy/draft'),
    request<Status>('/gateway/status'), request<Version[]>('/policy/versions')
  ])
  const current=status.adminVersion?await request<Policy>('/policy/versions/'+status.adminVersion):null
  Object.assign(state,{me,servers,tools,draft,current,status,versions})
  state.generation++
}
export async function run(work:()=>Promise<unknown>,message=''){
  if(state.busy)return false
  state.busy=true; state.error='';state.notice=''
  try{
    await work()
    await refresh()
    state.notice=message
    return true
  }catch(e){failed(e);return false}finally{state.busy=false}
}
export const login = (value:string)=>run(async()=>{token=value})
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

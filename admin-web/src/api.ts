export type SubjectType = 'USER' | 'ROLE' | 'DEPARTMENT' | 'APPLICATION'
export interface Asset { environment: string; namespace: string; serverId: string; originalToolName: string }
export interface Publication { asset: Asset; published: boolean; exposure: boolean }
export interface Grant {
  asset: Asset; application: string; subjectType: SubjectType; subjectId: string
  enabled: boolean; validFrom?: string; validUntil?: string
}
export interface Policy {
  schemaVersion: 2; version: number; publishedAt?: string; expiresAt?: string
  assets: Publication[]; grants: Grant[]
}
export interface Draft { revision: number; config: Policy; workflow: string; scope?: string; note?: string }
export interface Version { version: number; publishedAt: string }
export interface Manager { id:string; department:string; role:'PLATFORM'|'EDITOR'|'REVIEWER'|'READER' }
export interface Server {
  id:string; environment:string; namespace:string; name:string; version:string; protocol:string
  description:string; department?:string; owner?:string; discovered:boolean; syncedAt:string
}
export interface Tool {
  asset:Asset; name:string; gatewayToolName:string; review:string; department?:string; discovered:boolean
  description:string; inputSchema:string; outputSchema?:string
  gateway?:{healthy:boolean; routable:boolean; gatewayRegistered:boolean; published:boolean; exposed:boolean
    instances:{ip:string;port:number;healthy:boolean}[]}
}
export interface Status {
  targetEnvironment:string; targetNamespace:string; mode?:string; environment?:string; namespace?:string
  adminVersion:number; adminPublishedAt?:string; loadedVersion?:number; loadedAt?:string; confirmedAt?:string
  validUntil?:string; lastFailure?:string; effective?:boolean; syncResult?:string; minimumVersion?:number; state:string
}
export class ApiError extends Error {
  constructor(public status:number,reason='') {
    const messages:Record<number,string> = {
      408:'状态刷新超时',504:'请求超时，请重新加载并核对修订号、版本和操作结果，勿重复提交',
      400:'请求参数不完整',401:'管理令牌无效，请重新登录',403:'当前身份无权执行此操作',404:'未找到记录',
      409:'修订、审核状态或业务前提已变化，请重新加载并核对。转移归属或拒绝前须撤权、隐藏并下架。',
      422:'请核对工具归属、审核状态、标识和有效期',502:'Nacos 技术目录不可用',503:'Gateway 不可用或未确认操作'
    }
    super(reason.startsWith('REVOCATION_')?'Gateway 尚未确认撤权，操作已阻止 · '+reason:messages[status] ?? '请求失败 · HTTP ' + status)
  }
}
export function api(token:string, session:AbortSignal) {
  return async function request<T>(path:string, method='GET', body?:unknown):Promise<T> {
    const status=path==='/gateway/status'
    const controller=new AbortController()
    const cancel=()=>controller.abort()
    session.addEventListener('abort',cancel,{once:true})
    const timer=setTimeout(cancel,status?4000:20000)
    try {
      session.throwIfAborted()
      const response=await fetch('/api/admin'+path,{
        method, signal:controller.signal, cache:'no-store', redirect:'error',
        headers:{Authorization:'Bearer '+token,...(body===undefined?{}:{'Content-Type':'application/json'})},
        body:body===undefined?undefined:JSON.stringify(body)
      })
      if(!response.ok){
        const reason=(await response.json().catch(()=>null))?.error
        throw new ApiError(response.status,typeof reason==='string'?reason:'')
      }
      const value=await response.json()
      session.throwIfAborted()
      if(controller.signal.aborted)throw new ApiError(status?408:504)
      return value
    } catch(error) {
      session.throwIfAborted()
      if(controller.signal.aborted)throw new ApiError(status?408:504)
      throw error
    } finally {
      clearTimeout(timer)
      session.removeEventListener('abort',cancel)
    }
  }
}

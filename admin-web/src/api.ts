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
export interface Draft { workflow: string; revision: number; config: Policy }
export interface Version { version: number; publishedAt: string }
export interface Server { id: string; namespace: string; name: string; protocol: string; description: string; version: string }
export interface GatewayTool { asset: Asset; published: boolean; healthy: boolean; policyVersion: number; gatewayRegistered: boolean; inSync: boolean }
export interface Tool { name: string; description: string; enabled: boolean; gateway?: GatewayTool }
export interface GatewayStatus { mode: 'ADMIN' | 'XINGYUN'; environment: string; namespace: string; loadedVersion: number; syncResult: string }

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

export function api(token: string) {
  async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
    const response = await fetch('/api/admin' + path, {
      method,
      headers: { Authorization: 'Bearer ' + token, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!response.ok) {
      const data = await response.json().catch(() => null)
      const defaults: Record<number, string> = {
        401: '管理令牌无效', 403: '无操作权限', 404: '未找到记录', 409: '当前状态有冲突，请刷新后重试',
        422: '权限配置无效', 502: 'Nacos 目录不可用', 503: 'Gateway 不可用或未确认操作',
      }
      throw new ApiError(response.status, data?.error && response.status === 422
        ? defaults[422] + ' · ' + data.error
        : defaults[response.status] ?? ('请求失败 · HTTP ' + response.status))
    }
    return response.json() as Promise<T>
  }
  async function optional<T>(path: string): Promise<T | null> {
    try { return await request<T>(path) }
    catch (error) { if (error instanceof ApiError && error.status === 404) return null; throw error }
  }
  return {
    sync: () => request<{count:number}>('/sync', 'POST'),
    submit: (revision:number) => request<Draft>('/policy/submit?draftRevision=' + revision, 'POST'),
    review: (revision:number, approved:boolean, note:string) =>
      request<Draft>('/policy/review?draftRevision=' + revision, 'POST', {approved,note}),
    patch: (config:Policy, revision:number) => request<Draft>('/policy/tool?expectedRevision=' + revision, 'PUT', config),
    servers: () => request<Server[]>('/servers'),
    tools: (server: string) => request<Tool[]>('/servers/' + encodeURIComponent(server) + '/tools'),
    current: () => optional<Policy>('/policy/current'),
    draft: () => optional<Draft>('/policy/draft'),
    save: (config: Policy, revision: number) => request<Draft>('/policy/draft?expectedRevision=' + revision, 'PUT', config),
    publish: (revision: number) => request<Policy>('/policy/publish?draftRevision=' + revision, 'POST'),
    versions: () => request<Version[]>('/policy/versions'),
    version: (version: number) => request<Policy>('/policy/versions/' + version),
    status: () => request<GatewayStatus>('/gateway/status'),
  }
}

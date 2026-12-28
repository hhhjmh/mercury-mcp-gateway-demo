# 轻量版定向验证记录

本机回环，JDK 17、Python 3.10、Nacos 3.1.0、H2 文件库。使用合成订单、单管理员和本次生成的独立密钥。未执行历史 M7 全量、压力或极端故障验收。

| 验证 | 结果 |
|---|---|
| Maven 模块、独立 Java 订单打包、Java Starter M3Checks | 通过 |
| Python 两个 Wheel、隔离安装、pip check | 通过 |
| Python 组件 | 14 项通过。12 项直接通过，另 2 项受系统临时目录权限影响，改用独立临时目录后通过 |
| Vue 类型检查和 Vite 构建 | 通过。Admin JAR 提供静态页面 |
| Chrome 页面 | 登录、工具详情、授权列表、调用与操作记录切换通过。写操作由 API 测试覆盖 |
| ADMIN | 未认证拒绝、会话身份绑定、新工具默认拒绝、上架、四类授权、应用和部门隔离、同会话撤权、下架恢复均通过 |
| 订单数据 | Java 和 Python 均成功查询 DEMO-1，均拒绝 DEMO-2 |
| 发现及路由 | 双语言共存，Python 双实例可见，全部 Python 实例退出后仅 Java 可见，重新注册恢复。未统计负载分布 |
| 持久化 | 重启 Admin 与 Gateway 后加载原版本，调用、授权和管理记录可查 |
| LOCAL | 关闭 Admin，按 YAML 调用两种服务并记录文件日志。停止 Java 后，官方 Java 客户端仍可调用 Python 服务，协商协议 2025-06-18 |
| 日志检查 | 抽查 API 返回和 LOCAL 文件，无演示令牌、订单号或订单结果正文。未做全量敏感信息扫描 |

## 按需复现

使用 [快速开始](../README.md) 的构建和安装步骤。仅在干净、隔离的演示库和默认端口执行 [核心脚本](../tests/core.py)。需开启两个订单服务并等目录收敛。脚本不会自动启停服务。

- `python tests/core.py admin-check` 会修改空白测试库的示例授权，需在测试终端设置相同的 MERCURY_ADMIN_TOKEN。
- `python tests/core.py multi-check` 在第二个 Python 实例上线后验证目录和业务调用。
- `python tests/core.py offline-check` 用于所有 Python 实例已退出且 Java 仍在线的场景。
- `python tests/core.py restart-check` 用于 ADMIN 重启且两种订单服务已恢复的场景。
- `python tests/core.py local-check` 适用于默认 LOCAL 配置和两个订单服务。
- Python 组件测试在装好两个 Wheel 和 pytest 的虚拟环境中执行 `python -I -m pytest mercury-mcp-server-python-starter/tests`。

脚本使用 httpx，Python Starter 已声明该依赖。根据变更范围选择用例。星云没有真实接入，暂不验证外部平台。

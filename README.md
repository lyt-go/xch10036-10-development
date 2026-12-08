# 桥梁健康监测智能分析系统

桥梁工程师、检测技师和结构分析师共同监测桥梁健康状态，采集传感器数据，AI模型分析结构损伤趋势后按规范生成评估报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 桥梁档案 | `bridge_register` | 桥梁档案 | 桥梁编号、桥梁名称、结构类型 |
| 传感器部署 | `sensor_deploy` | 传感器档案 | 传感器编号、传感器类型、安装位置 |
| 应变数据 | `strain_data` | 应变记录 | 记录编号、传感器编号、应变值 |
| 振动数据 | `vibration_data` | 振动记录 | 记录编号、传感器编号、振动频率 |
| 位移监测 | `displacement_data` | 位移记录 | 记录编号、传感器编号、水平位移 |
| 巡检任务 | `inspection_task` | 巡检任务 | 任务编号、对应桥梁、巡检类型 |
| 病害记录 | `defect_record` | 病害记录 | 病害编号、对应桥梁、病害类型 |
| 维修方案 | `repair_plan` | 维修方案 | 方案编号、对应病害、维修工艺 |
| 荷载试验 | `load_test` | 试验记录 | 试验编号、对应桥梁、试验类型 |
| 腐蚀监测 | `corrosion_monitor` | 腐蚀记录 | 记录编号、对应桥梁、检测部位 |
| 索力监测 | `cable_force` | 索力记录 | 记录编号、对应桥梁、拉索编号 |
| 温度监测 | `temperature_monitor` | 温度记录 | 记录编号、对应桥梁、测点位置 |
| 预应力监测 | `tendon_monitor` | 预应力记录 | 记录编号、对应桥梁、钢束编号 |
| 损伤预测 | `damage_predict` | 预测结果 | 预测编号、对应桥梁、预测模型 |
| 支座监测 | `bearing_monitor` | 支座记录 | 记录编号、对应桥梁、支座编号 |
| 风振监测 | `wind_monitor` | 风振记录 | 记录编号、对应桥梁、风速值 |
| 伸缩缝监测 | `expansion_joint` | 伸缩缝记录 | 记录编号、对应桥梁、缝编号 |
| 裂缝监测 | `crack_monitor` | 裂缝记录 | 记录编号、对应桥梁、裂缝位置 |
| AI模型配置 | `ai_model_config` | 模型配置 | 模型编号、模型名称、预测目标 |
| 报告生成 | `report_generate` | 评估报告 | 报告编号、对应桥梁、报告类型 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 代班交接与桥梁封存核对（P-8 完工责任链路）

巡检任务的`指派技师`是固定登记值，不随代班调整改变其签认资格。在此基础上新增
`delegation_handover`（代班交接凭据）台账，凭据必须带明确的接班日期窗口与检查部位，
并关联具体巡检任务与桥梁；完工签认、完工签认台账（`completion_signoff`）和
桥梁封存待办（`seal_todo`）由完工动作在同一事务内落账。

关键规则（实现见 `backend/app/services/handover_domain.py`）：

1. **授权完工**：`POST /api/inspection_task/{id}/actions`，动作 `完成任务`，
   上下文支持扁平字段或 `context` 对象：`signer`（签收人）、`signed_at`（签认时间）、
   `parts`（部位）、`idempotency_key`（幂等键）、`delegation_ref`（交接编号）。
   - 签收人等于任务固定`指派技师`时直接受理，资格不受代班撤销/调整影响；
   - 代班技师必须存在覆盖本桥、本任务、本人、签认时刻在接班窗口内且部位相符的
     有效凭据；无凭据、已撤销、超窗、部位超范围、跨桥任务一律返回 `ok:false` 且不落账。
2. **幂等采信**：同一 `idempotency_key` 的断线重试返回同一次完工签认（同一签认编号/
   id），不新增签认；任务已关闭后用新键再次提交会被拒绝，不能获得第二份关闭权限。
3. **代班撤销**：`POST /api/delegation_handover/{id}/actions`，动作 `撤销代班`
   （别名 `撤销`），可带 `撤销时间`/`撤销原因`。撤销后该代班的历史签名仍保留在
   封存待办中供档案员核对，但实时核验不再有效。
4. **档案员封存核对**：`GET /api/seal-todo/bridge/{桥梁名称}`（等价路径
   `/api/seal-todo?bridge=`、`/api/bridge_register/{id}/seal-todo`、
   `/api/cross/bridge/{name}/seal-todo`，可选 `?at=YYYY-MM-DDTHH:MM:SS` 做确定性核对）
   返回每个任务/部位的签认是否有效、已受理旧签名（签收人/部位/时间/凭据）、
   失效原因以及尚欠签时的`负责接手人`（现行有效代班，否则回到固定指派技师）。
   台账清单：`GET /api/seal-todos?bridge=`；任务签认溯源：
   `GET /api/inspection_task/{id}/signoffs`。
5. **封存拦截**：`POST /api/bridge_register/{id}/actions`，动作 `封存档案` 前执行
   封存核对；任一应核部位仍欠有效签字时返回 `ok:false` 并给出阻断原因与接手人，
   桥梁状态保持`已建档`；全部有效后才流转为`已封存`。

前端在「代班交接」导航页维护凭据；巡检任务行的「完成任务」会弹出完工签认对话框
（签收人/时间/部位/交接编号/幂等键），桥梁档案行的「封存核对」展示上述待办报告。

场景与不变量的回归测试：`cd backend && .venv/bin/pytest tests/test_delegation_p8.py -q`
（全套：`.venv/bin/pytest tests/ -q`）。


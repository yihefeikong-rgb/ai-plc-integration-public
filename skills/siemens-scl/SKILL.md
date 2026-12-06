---
name: siemens-scl
description: 西门子 S7-1200/1500 TIA Portal V21 SCL 编程规范、静态校验闭环与 22 个行业控制模板索引。编写、审查或重构西门子 SCL 块（FB/FC/OB/DB）时使用。
---

# Siemens SCL 编程 Skill（TIA Portal V21）

## 强制执行工作流

1. **先读红线规则**：生成任何 SCL 代码前，务必遵循 `templates/_rules.md`（TIA V21 实测编译规范）。
2. **参考对应行业模板**：优先按需读取 `templates/` 中最接近的 `.scl` 与 `.md` 模板，复用其变量命名、状态机结构与安全联锁设计。
3. **离线静态检查（必须 0 违规）**：将生成代码传入 `runtime-mcp` 的 **`plc_lint_scl`** 工具，清零全部违规后方可进入工程导入。
4. **受控工程写入与 OB1 挂载**：
   - 如已显式开启 `tia-mcp --allow-write`，调用 **`tia_block_write`** 导入 SCL（自动写前快照 + 编译检查 + 新增编译错误自动回滚；严禁修改任何 Fail-Safe F-Block）。
   - 需要将 FB 挂载进主循环时，调用 **`tia_ob1_wire_fb`** 自动生成 `MasterIO` + `MasterIO_DB` + `Main`（OB1）。

## TIA Portal V21 SCL 强制规范摘要

- **编码**：UTF-8 **无 BOM**，一个 `.scl` 文件对应一个块。
- **命名**：匈牙利前缀 — `b`=Bool、`n`=Int/Word、`i`=DInt / 输入、`r`=Real、`t`=Timer、`q`/`o`=输出、`s`=String。
- **字符串参数**：`VAR_INPUT` / `VAR_IN_OUT` 中禁止 `String[n]` / `WString[n]`，必须写无长度 `String` / `WString`。
- **IEC 实例**：`TON` / `TOF` / `TP` / `R_TRIG` / `F_TRIG` / `CTU` / `CTD` / `TSEND_C` / `TRCV_C` 调用和成员读写**必须带 `#` 前缀**（如 `#tonDelay(IN := #iRun, PT := T#5S, Q => #oReady);`），严禁空调用 `ton()`。
- **形参方向**：Input/InOut 用 `:=`，Output（`Q`/`ET`/`CV`/`DONE`/`BUSY`/`ERROR`/`STATUS`/`RET_VAL`）必须用 `=>`。
- **TSEND_C / TRCV_C**：严禁写 `EN :=` 或 `ENO =>`。
- **MB_CLIENT**：外部源 SCL 禁止使用 `MB_CLIENT`（导入全引脚报 `Invalid data type`），请用 `TSEND_C` + `TRCV_C` 替代。
- **控制块闭合**：`IF`/`CASE`/`FOR`/`WHILE`/`REPEAT` 必须严格成对闭合；整型/实型混算必须显式类型转换（`INT_TO_REAL` / `REAL_TO_INT`）。

## 模板资产索引（`templates/`）

### 基础与通用控制
- `_rules.md` — TIA V21 SCL 外部源强制规则与编译报错速查表
- `general.md` / `motor-control.md` / `conveyor.md` / `material-cart.md` / `pid-controller.md`
- `conveyor-with-timer.scl` — 传送带定时控制
- `batch_counter.scl` — 批次计数控制
- `mixer.scl` — 搅拌机顺序控制
- `pid-control.scl` — PID 闭环调节
- `tank_level.scl` — 液位控制
- `traffic_light.scl` — 十字路口交通灯

### 工业过程与产线设备
- `pump-station.scl` / `pump-station.md` — 多泵站轮换与液位分级控制
- `packaging-machine.scl` / `packaging-machine.md` — 包装机状态机与安全联锁
- `sbr-process.scl` / `sbr-process.md` — SBR 序批式污水处理 5 阶段控制
- `cip-system.scl` / `cip-system.md` — CIP 就地清洗系统与配方状态机
- `cooling-tower.scl` / `cooling-tower.md` — 冷却塔多风机 VFD 节能群控

### 楼宇自动化与公用设施
- `楼宇自控HVAC系统.scl` / `.md` — 新风机组 AHU 温湿度与防冻联锁
- `VAV变风量末端控制.scl` / `.md` — VAV 变风量压力无关级联控制
- `冷冻站群控系统.scl` / `.md` — 中央冷站多冷机加减机与轮换
- `恒压供水群控.scl` / `.md` — 变频恒压供水 PID 与休眠唤醒
- `锅炉房热力站控制.scl` / `.md` — 气候补偿曲线与热冲击保护
- `新风热回收控制.scl` / `.md` — 转轮/板换热回收与经济器旁通
- `智能照明控制.scl` / `.md` — 时间表/人感/恒照度场景调光
- `电梯控制系统.scl` / `.md` — 多层集选电梯与安全门锁互锁
- `停车场管理系统.scl` / `.md` — 出入口道闸防砸与车位计数

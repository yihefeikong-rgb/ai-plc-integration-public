---
name: plc-commissioning
description: 工业 PLC 调试、故障诊断、S7/OPC UA/Modbus/PROFINET 通信配置、PID/运动控制、安全红线与 25 篇精炼工程手册索引。排查通信故障、规划 IO 或受控调试时使用。
---

# PLC 调试与工程手册 Skill

## 安全调试工作流

1. **只读优先**：优先使用 `runtime-mcp` 的只读工具（`plc_probe`、`plc_read_tags`、`plc_browse_nodes`、`plc_plcsim_status`、`plc_safety_status`）和 `tia-mcp` 的只读工具（`tia_project_inspect`、`tia_plc_read`、`tia_compile_check`）采集现场或仿真证据。
2. **隔离仿真写入**：仅当用户明确授权且开启 `PLC_ALLOW_WRITE=true` 时，才通过 `plc_write_tags_safe` 执行 L3 隔离仿真写入。
3. **死守安全红线**：
   - 急停与安全位（`ESTOP`/`EMERGENCY`/`SAFETY`/`SAFE_`）绝对只读；
   - 急停触发或安全位读取失败后，恢复时必须显式人工重新确认；
   - 熔断器触发后必须由人工消费一次性确认令牌复位；
   - L4 真实产线写入默认硬禁用。

## 工程手册参考索引（`references/`）

### 场景工作流与编程标准
- `00_工程场景工作流清单.md` — 25 个标准化工业场景需求与设计清单
- `01_SCL编程速查手册.txt` — SCL 语法与常用函数速查
- `03_TIA_Portal与编程标准.txt` — TIA Portal 工程组织与 IEC 规范
- `04_LAD_FBD指令参考.txt` — LAD/FBD 常用指令参考
- `05_S7-1500专项技术.txt` — S7-1500 CPU 架构与性能优化
- `08_PLC程序组织最佳实践.txt` — OB/FB/FC/DB 模块化架构规范

### 故障诊断、安全与通信协议
- `02_故障诊断与通信配置.txt` — CPU 诊断缓冲区、LED 故障与通信排障
- `07_S7通信协议配置.txt` — S7 PUT/GET 与 DB 块访问配置
- `10_安全编程与F-CPU.txt` — F-CPU 与功能安全边界（仅作理解与避让红线）
- `19_PROFINET网络配置.txt` — PROFINET IO 拓扑、设备名与实时性配置
- `23_OPC_UA通信配置.txt` — S7-1500 OPC UA Server 节点与安全策略配置
- `24_数据记录与MES集成.txt` — 产线数据归档与 MES 对接

### 工艺控制、电气与行业应用
- `06_工业自动化应用模板.txt` / `11_包装仓储物流应用模板.txt` / `12_制造业应用模板.txt` / `13_水处理暖通应用模板.txt` / `18_楼宇自动化系统集成.txt`
- `09_PID与模拟量处理.txt` — 模拟量标定、滤波、断线检测与 PID_Compact
- `15_变频器通信与控制.txt` — VFD 启停、频率给定与报文控制
- `17_运动控制伺服步进.txt` — TO 工艺对象与 MC_MoveAbsolute 定位
- `16_HMI界面设计标准.txt` / `21_报警管理系统设计.txt` / `20_能耗管理与优化.txt`
- `22_电气设计与IO分配.txt` / `25_PLC选型与项目规划.txt` / `14_开源PLC库与项目参考.txt`

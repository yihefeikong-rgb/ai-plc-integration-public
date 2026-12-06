---
name: siemens-ladder
description: 西门子 S7-1500 梯形图（LAD）LadderSpec JSON 规范、语义安全校验、SimaticML XML 生成与 20+ 经典梯形图模板索引。设计、校验或生成 LAD 块时使用。
---

# Siemens Ladder (LAD) 编程 Skill

## 强制执行工作流

1. **参照 Schema 与模板**：严格遵循 `contracts/ladder_spec.schema.json`，按需查阅 `templates/` 中相近的梯形图 JSON 模板，以及 `references/ASCII_SPEC_V2.md`。
2. **离线 Schema + 语义安全校验（必须通过）**：调用 `runtime-mcp` 的 **`plc_validate_ladder`**，验证：
   - JSON Schema 合规（`blockName` 匹配 `^[A-Za-z][A-Za-z0-9]*$`、I/O 含 `%I`/`%Q`/`%M` 物理地址、支持类型 `Bool`/`Int`/`Real`/`Word`）；
   - 每个驱动电机类输出的网络均串联常闭急停（`iStop`/`iEmergencyStop`）与常闭过载（`iOverload`）；
   - 正反转输出具备双向常闭互锁；
   - **防双线圈（Double Coil）**：同一变量不得在多个网络中被普通 `coil` 重复驱动（自保持请使用 `coil_set` + `coil_reset`）；
   - 定时器实例名唯一且不得携带 `operand`。
3. **生成 SimaticML XML**：调用 `tia-mcp` 的 **`tia_ladder_generate_xml`**（内置 `TiaMcp.CartGen`，只读不修改项目），获取 V21 兼容的 SimaticML XML 与 `.io-map.json` 清单。
4. **受控导入**：如已开启 `tia-mcp --allow-write`，再通过 **`tia_block_write`**（`format="xml"`）受控导入。

## 核心设计规则

- **自保持推荐 Set/Reset 模式**：在独立网络中使用 `coil_set` 与 `coil_reset` 实现启保停，避免并联分支汇合限制与双线圈隐患。
- **物理 I/O 地址保留**：所有 `inputs` 与 `outputs` 变量必须显式标注物理地址，由 CartGen 输出 `.io-map.json` 供标签表核对。
- **严禁生成安全 PLC（F-LAD）逻辑**：急停安全回路仅作硬件与联锁输入读取，不得由 AI 编写安全 PLC 块。

## 梯形图 JSON 模板索引（`templates/`）

- **电机与基础控制**：`单键启停.json`、`电机正反转.json`、`星三角降压启动.json`、`多电机顺序启动.json`、`手动自动切换.json`、`点动连动切换.json`、`故障自锁复位.json`、`报警灯控制.json`
- **定时、计数与节拍**：`闪烁脉冲定时.json`、`计件满箱控制.json`、`红绿灯.json`、`8位抢答器.json`、`自动门控制.json`、`停车场道闸.json`
- **工艺与设备联动**：`传送带控制.json`、`小车往复3次.json`、`2层电梯.json`、`水箱液位控制.json`、`水泵一备一用.json`、`风机联锁控制.json`、`液体混合搅拌.json`

## 参考规范（`references/`）
- `references/ASCII_SPEC_V2.md` — ASCII-LAD-V2 文本化梯形图表示规范

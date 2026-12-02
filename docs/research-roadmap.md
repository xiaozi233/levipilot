# 基岩版移动与技术机制研究选题清单（1.26.51.01）

本文整理基于 LeviPilot 与静态逆向工具链的**待闭合课题、轻量收尾与已结案总览**，对照基准为：

- 本仓已完成研究与证据：见 [文档索引](README.md) 中的「逆向成果（按主题）」。
- 开源社区 Wiki：[`Acce5sDenied/MCBE_Parkour_wiki`](https://github.com/Acce5sDenied/MCBE_Parkour_wiki) 的 `wiki-pages` 分支与尚未完全迁移的 `main` 分支 `README.md`。

> **状态边界**：第一、二节列出的是**待核实、待闭合或零覆盖方向**；文中转述的社区经验值（如摇杆死区与灵敏度经验值等）均属待验证对象，不作为 `1.26.51.01` 已证结论引用。研究闭环方法见 [`reverse-engineering.md`](reverse-engineering.md) 与 [`../skills/bedrock-re/SKILL.md`](../skills/bedrock-re/SKILL.md)。

---

## 一、当前待研究的核心课题（尚未闭合）

### 1. Tap 起跳实机基准表、弹性反弹页与汇总空页（`Pages/tapping.md` / `Pages/bouncy-ness.md` 等）

- **`Pages/tapping.md`（0 行）**：已立项并结案，见 [`notes/tapping-12651.md`](notes/tapping-12651.md)（地面 1 拍点按全矩阵、空中逐拍点按与 A7、`N` 拍点按、材质对照均已逐位实测；旧表 12 行里 6 行 blocking 用了 Java 的 `0.20`，勘误见该文 §3.2）。可直接回填的速查表在 [`tapping-wiki.md`](tapping-wiki.md)；剩余尾巴见第二节的收尾表。
- **`Pages/bouncy-ness.md`**：Round 2 已闭合完整 float32 公式、`ResetVerticalVelocity`/E14 顺序、三轴严格重叠与贴墙候选链；Round 3 修复 A/D 夹具并补齐真贴墙覆盖矩阵、0.3/0.6 边界收缩与逐拍同拍跳跃，见 [`notes/bouncy-ness-12651.md`](notes/bouncy-ness-12651.md)。回填稿见 [`bouncy-ness-wiki.md`](bouncy-ness-wiki.md)。
- **汇总类空页**：`Pages/movement_formulas.md`、`Pages/patched_glitches.md`、`Pages/strategies.md` 均为 0 行，待上述单项机制收齐后再做统一汇编。

### 2. 跳出当前 Wiki 目录的全新研究方向（零覆盖领域）

`MCBE_Parkour_wiki` 两个分支目前对以下机制几乎**零文档覆盖**，适合作为新开拓方向：

1. **风弹跳（Wind Charge）与伤害击退加速（Damage Boost / Knockback）**：精确三维冲量公式、距离与仰角依赖、连续风弹与跳跃/鞘翅/`16 b/t` 速度钳位的结算顺序，以及无敌帧内击退叠加规则（起手线索：`BreezeWindChargeProjectile`、`WindBurstOnHitSubcomponentDefinition`）。
2. **载具与实体推挤物理（冰船 / 活塞弹射 / 潜影盒与潜影贝 / 快乐恶魂）**：冰船角速度与冰面加速度、下船继承速度、活塞推动黏液块弹射玩家的时序、潜影盒开合推动与快乐恶魂碰撞站立判定。
3. **服务端权威移动回滚（Server-Authoritative Movement / Rewind / Rubberbanding）**：已立项并结案，见 [`notes/movement-rewind-12651.md`](notes/movement-rewind-12651.md)（单机阈值与拉回边界已实测，重模拟驱动循环与默认值构造点已静态闭合；剩余尾巴见第二节的收尾表）。

---

## 二、已结案专题的轻量收尾尾巴

主体结论均已闭环，仅剩明确范围的局部尾巴：

| 专题 | 剩余收尾项 | 正主文档 |
| --- | --- | --- |
| 正弦表与半角 | 长矛突刺 / 激流三叉戟 / 坐骑冲刺的逐 tick 位移拟合，以及自定义 `PlayerAuthInputPacket` `mRot` 实机回包验证（疾跑跳 `+0.2` 已另于 `sprint-12651` 闭合） | [`notes/sin-table-12651.md`](notes/sin-table-12651.md)、[`angles-wiki.md`](angles-wiki.md) |
| 方块碰撞箱 | 双箱（Double Chest）实机配对与潜影盒（Shulker Box）开盒动态 `1.5` 态采样 | [`notes/block-collisions-12651.md`](notes/block-collisions-12651.md) |
| 创造飞行 | 非键鼠输入模式（`0.75` 横向/竖直覆盖值与 `+0.05 / -0.15` 叠加档）实测，以及输入结构位与 `[rdx+0x24/+0x28]` 模拟量的符号化对齐（`a = flySpeed × 0.98f` 与 `0.375f` 消费链均已静态闭合） | [`notes/creative-flying-12651.md`](notes/creative-flying-12651.md) |
| 上台阶与固体 Blip | `mControlledValue = 1.0625` 骑乘实测、鞘翅/水中游泳/载具乘客对照，以及 `ClientAcceptanceSystem` 形参映射定案 | [`notes/stepping-12651.md`](notes/stepping-12651.md) |
| 移动输入与视角灵敏度 | D-pad 按钮名→`MoveInputState` 位的注册点（角键=对角位仍为推断）；OptionID `0x185`→`InputMapping::invertYAxis` 的写入者；slot 14 尾部段（`0x187` 为假进入的转头逻辑）的组件名与意图；望远镜阻尼分子 `0.05f` 的虚函数实现（触屏摇杆疾跑计时、内联整形与手柄摇杆前端死区已由 `stick-joystick-12651` 闭合，见下一行） | [`notes/touch-joystick-dpad-12651.md`](notes/touch-joystick-dpad-12651.md)、[`notes/touch-input-turn-12651.md`](notes/touch-input-turn-12651.md)、[`notes/input-joystick-strafe-12651.md`](notes/input-joystick-strafe-12651.md) |
| 手柄摇杆前端与触屏摇杆整形 | 右摇杆死区字面量 `0.397763` 的来源；GameInput 摇杆轴向约定与手柄「反转 Y」消费点的实测；手柄读取层 `refresh` 的轮询线程与周期；`Options::vtable[42]`（`0x140FB4E70`）的调用者，以及真实手柄接入后键 3 是否按曲线刷新为 `curve(0.5)`；`mArea()` 整屏矩形的写入者；`GuiData` 高比客户区多 1 的来源；`OptionID 0x286/0x287/0x288` 的注册名；「移动时疾跑」抬指后疾跑键锁存的实际影响 | [`notes/stick-joystick-12651.md`](notes/stick-joystick-12651.md) |
| 原生触摸注入与触屏实测 | 经典 D-pad 布局在 Windows 版的选择开关（`ctrl_usetouchjoypad=1` 无效）与双指 `26.565°` 实测；转视角控件在 `(0.80W..0.85W, 0.5H)` 不接管触点的原因；合成触点自动抬起的超时；监听者 `vtable[+0xB08]` 与 `Multitouch::_inputs` 的读者（`hotbar_only_touch` 分支的 key 3 灵敏度项已由 `stick-joystick-12651` 闭合） | [`notes/touch-live-verify-12651.md`](notes/touch-live-verify-12651.md) |
| 使用物品与望远镜加速 | 刷子实机使用窗口与倍率、山羊角/弩提前结束使用的静态原因、盾牌格挡 ECS 判定、`ItemStack vtable[9]`/`VanillaClientGameplay` 之外与 FOV/载具/飞行/多人边界 | [`notes/spyglass-item-use-12651.md`](notes/spyglass-item-use-12651.md) |
| 服务端权威移动与 Rewind | 客户端平移「一拍接受」的分支未唯一归因（已排除纠偏/劝服/接受圈/`None`，候选只剩传送接受分支或缺置位来源、或 144 服务端处理器 `0x147F83EC0` 里未读到的位置采用）；重模拟类别里约 20 个无邻近名字的系统与各登记点的客户端/服务端门控；延后任务接收者（`ILevel` 槽 195 返回对象的 `vtable[17]`）的名字；`Actor+0x269` 标志与未命名组件 `0xCC68CD1C` 的含义；`tickMovementCatchup` 的调用点与 144 的服务端模拟路径；144 的 legacy 线上字节顺序；`ILevel::setPlayerMovementSettings` 的具体调用者与专服/第三方服务器的运行期取值；载具（`PredictionType::Vehicle`）与 strict 模式的实机对照；`CopyCollisionShapesRewindSystem` / `LendReplayStateSystem` / `CorrectionInterpolation` 与 `PublishHistory` 系统体只确认了注册或未展开 | [`notes/movement-rewind-12651.md`](notes/movement-rewind-12651.md) |
| 帧率限制、VSync、帧步调与触屏视角 Σg | `FrameBuilder::updateVSync` 在呈现层的落点与自适应（2）的含义；`updateFramePacing(true)` 的调用者与启动配置；其它图形模式下设置界面显示哪一个帧率滑条；`options.txt` 加载器调用滑条选项 vtable 槽 4/10 的调用点；平台覆盖与 `this->vtable[24]()`；`fps ≤ 0` 时全局服务 `0x151D1EBF0` 的身份；限帧门控字段 `+0x2C8/+0x2CC/+0x2D4` 的语义；触屏按下何时开始「使用」望远镜（`this+0x730` 记录的 `+0x22/+0x23`）；120 Hz 以外刷新率下的 VSync 帧节奏 | [`notes/touch-fps-limit-12651.md`](notes/touch-fps-limit-12651.md) |
| Tap 点按微调与 A7 | `key_0_sprint`（前进 + 疾跑与起跳同拍）偶发的服务端纠偏为何时有时无；开发期管道两发请求相位抖动未入账；未覆盖非 45° 斜向角、迅捷潜行的空中点按、蜂蜜块顶面、潜行时黏液是否免粘滞、联机与专用服务器（玩家 ECS 摩擦 `0x142DF9DA0`/`0x142DE2010` 与 `0.98×speed×(0.54600006/slip)^3` 三级加速度链已静态闭合） | [`notes/tapping-12651.md`](notes/tapping-12651.md) |

---

## 三、已闭合成果总览（可直接回填 `MCBE_Parkour_wiki`）

以下课题在 `1.26.51.01` 中主体机制与逐 tick 实测均已闭环，详细地址、反汇编与如实边界以各正主文档为准：

| 课题 | Wiki 对应页 | 核心结论摘要 | 通俗指南 / 证据报告 |
| --- | --- | --- | --- |
| **流体与 Fluid Blip** | `Pages/fluids.md` | 水/岩浆竖直与水平递推、流动推力、入水深度、`liquid-blip` 与 Java 差异（含撤回项校验） | [`fluid-wiki.md`](fluid-wiki.md) / [`fluid-movement.md`](fluid-movement.md) |
| **海豚的恩惠** | `Pages/fluids.md` L71 | 仅 `SWIMMING` 生效、`±5.0` 盒 60 tick 扫描、`SwimSpeedMultiplier=2.0` 跳过 `0.546` 阻力插值并改用 $0.02(0.7+0.3L/3)\cdot 2.0$ | [`dolphins-grace-wiki.md`](dolphins-grace-wiki.md) / [`notes/dolphins-grace-12651.md`](notes/dolphins-grace-12651.md) |
| **鞘翅滑翔与烟花助推** | 需新建条目 | 每刻 6 步递推、创造 `+0.1` 微升、缓降门控、`0.6×0.6` 碰撞箱、撞墙整数扣血与耐久 | [`elytra-wiki.md`](elytra-wiki.md) / [`elytra-movement.md`](elytra-movement.md) |
| **正弦表与半角可达性** | `README.md` / `general_movement.md` | 65536 项 `SIN_TABLE`、5 处 Pattern A/B 加速筛选、相机 `fmodf` 折回锁死与大小半角极值 | [`angles-wiki.md`](angles-wiki.md) / [`notes/sin-table-12651.md`](notes/sin-table-12651.md) |
| **全游戏方块碰撞箱** | `Pages/blocks_collisions.md` / `bouncy-ness.md` | `1477` 类 / `22091` 状态导出；`Hopper` 7 盒、`Happy Ghast` `4³`、`Shelf Mushroom` 反弹 `0.75`、`Trapdoor`/`Door` `0.1825` 与旧表勘误 | [`notes/block-collisions-12651.md`](notes/block-collisions-12651.md) |
| **弹性方块反弹与贴墙 Glitch** | `Pages/bouncy-ness.md` | 完整 float32 公式 `0.98·(b|R|−G(1−t))`、`hit` 只用于 `t`、`ResetVerticalVelocity` 清零、类别调度与逐拍同拍跳跃、三轴严格重叠；Slime/Bed/Shelf 实机拟合、真贴墙覆盖矩阵、0.3/0.6 边界收缩与水平门槛 | [`bouncy-ness-wiki.md`](bouncy-ness-wiki.md) / [`notes/bouncy-ness-12651.md`](notes/bouncy-ness-12651.md) |
| **攀爬方块** | `Pages/climb_blocks.md` | 全库 7 种 `Climbable\|CanHaltWhenClimbing` 方块、`isOnLadder()` vs `BlockClimberSystem`、开活板门不可爬、脚手架免摔、细雪+皮革靴 `1.5×` | [`climb-blocks-wiki.md`](climb-blocks-wiki.md) / [`notes/climb-blocks-12651.md`](notes/climb-blocks-12651.md) |
| **减速方块、冰冻与灵魂沙** | `Pages/cobweb_slowing_blocks.md` | 蜘蛛网/甜浆果/细雪 `minss` 与 `0.998³` 盒、细雪 `1.5f` 与 `2.5f` 下沉 VA、冰冻 `+1/140`/`-2/140`、灵魂沙 `(1/1.225)³` 与 `+0.1` 地毯对照 | [`slowing-blocks-wiki.md`](slowing-blocks-wiki.md) / [`notes/slowing-blocks-12651.md`](notes/slowing-blocks-12651.md) |
| **蜂蜜块** | `Pages/slime_honey_block.md` | `0.875×1.0×0.875` 盒、无条件 `0.4^n` 水平乘数与 `-0.12` 垂直钳位、顶面与黏液一致、起跳 `0.6×`（`0.252`）、摔伤 `×0.5`、`WasInWater` 排除 | [`honey-block-wiki.md`](honey-block-wiki.md) / [`notes/honey-block-12651.md`](notes/honey-block-12651.md) |
| **16 b/t 速度上限** | `Pages/speed_limit.md` | `fetchCollisionShapes` 对 `MoveRequest.mSpeed` 做三维欧氏模长 `≤16` 等比缩限（`256.0f/16.0f`）、45° 单轴 `11.3136`、灵魂疾行 III+迅捷 255 封顶 | [`speed-limit-wiki.md`](speed-limit-wiki.md) / [`notes/speed-limit-12651.md`](notes/speed-limit-12651.md) |
| **疾跑状态机与撞墙** | `Pages/sprint.md` | 四系统与 `PlayerPreMoveSystem` 时序、±45° 扇区、`5e-5f` 三区间与 `f65` 转折（`24.42°/65.58°`）、地面/空中零延迟、疾跑跳 `+0.2`（`SIN_TABLE`） | [`sprint-wiki.md`](sprint-wiki.md) / [`notes/sprint-12651.md`](notes/sprint-12651.md) |
| **上台阶、Blip 与 Grind** | `Pages/stepping.md` | `0.5625` 步高、试探滤天花板盒与终点全盒复核（不可穿檐）、`ClientVariableMaxAutoStepSystem` 三值与 `ClientAcceptanceSystem`、前沿跳与落地同拍 Blip、点按 `3` tick 极限 | [`stepping-wiki.md`](stepping-wiki.md) / [`notes/stepping-12651.md`](notes/stepping-12651.md) |
| **潜行、爬行与姿态切换** | `Pages/sneaking_crawling.md` | 六面 `0.01f` 内缩级联净空门槛 `1.79/1.48/0.59`、`0.6` 写链与 `ActorDataIDs [38,53,54]`、潜行/爬行 `0.3+0.15×SwiftSneak`（`TickServerMoveInputHandler`）、`0.025` 边缘防跌落与对角回退 | [`sneaking-crawling-wiki.md`](sneaking-crawling-wiki.md) / [`notes/sneaking-crawling-12651.md`](notes/sneaking-crawling-12651.md) |
| **创造飞行物理** | `Pages/constants.md` L31 | 水平 `v'=0.91v+0.049`（疾跑 `2×`）、松键首拍 `0.91` 之后 `0.34125 = 0.91 × 0.375`（无独立 `0.34125` 常量）、竖直 `vy'=0.6vy+a`、`mPosDelta` 相位 | [`creative-flying-wiki.md`](creative-flying-wiki.md) / [`notes/creative-flying-12651.md`](notes/creative-flying-12651.md) |
| **使用物品与望远镜加速** | `Pages/spyglass_glitch.md` | `ItemUseSlowdown` 默认 `0.35f` 经 `Apply` 平方一次得 `0.1225×`、单拍瞬态清空、与潜行相乘、疾跑开镜慢 1 拍过渡、切槽按新物品、**望远镜加速不存在** | [`spyglass-item-use-wiki.md`](spyglass-item-use-wiki.md) / [`notes/spyglass-item-use-12651.md`](notes/spyglass-item-use-12651.md) |
| **float32 碰撞箱精度与卡墙挤出** | `Pages/precision_glitches.md` / `Pages/collisions.md`（待回填） | `[Y,X,Z]` 双语义裁剪（贴面/MTD argmin）、AABB 增量平移（跨界 `2^n` 行走漂移：`2^20` 往返宽 `0.375`）与重建量化（`2^20` 宽 `0.5`）、卡墙 `n̂×0.1` 写 `mPosDelta`（欧氏模长 `0.10000000`、±1 格空隙搜索外冻结）、跨 `y=128` 连跳高度 `+1 ULP/跳`、实体推挤 `Mob::pushActors`→`PushMode` 4 路公式闭合、玩家免疫 | [`collisions-precision-wiki.md`](collisions-precision-wiki.md) / [`notes/collisions-precision-12651.md`](notes/collisions-precision-12651.md) |
| **移动输入合成与视角灵敏度** | `Pages/joystick.md` / `Pages/triple_component_strafe.md` / `Pages/camera_movement.md` | `mMove` 合成与符号（左正/前正）、模拟向量任一非 0 即整段跳过数字位、**`len²>1.0f` 才归一化**（亚单位慢走成立、模长不超 1）、`0.0001f` 为不可达防御位、**合成层不做摇杆死区**（手柄前端与触屏前端的死区、整形见「手柄摇杆与触屏摇杆整形」一行）、键盘 `W+A+D`/`W+S+A` 折叠与斜走不加速、非 45° 需对角位 + 正交位混用（`26.565°`）、`v=0.81(1.1S)^0.6125`、键鼠 `9600(0.15+0.6v)³×0.3÷W`（W=物理客户区宽度）、望远镜阻尼 **`min(1, 0.05/D)`（Wiki 的 `5/D`）四点实测闭合**、pitch `−89.9f`/`90°−0.1°`（`<180°` 步进稳定复现） | [`input-joystick-strafe-wiki.md`](input-joystick-strafe-wiki.md) / [`notes/input-joystick-strafe-12651.md`](notes/input-joystick-strafe-12651.md) |
| **触屏视角转角与输入处理器家族** | `Pages/camera_movement.md`（Touch 栏）/ `Pages/joystick.md` | 单一 vtable `0x14E760FA0` 107 槽、视角事件回调链 `0x144B22290→0x144B22580→adapter`、slot 27 动作分发（action 1 累加 / action 8 直转）、slot 14 = 触屏 `|x|^1.2/(n+1)` 非线性级 ⇒ `Δ=0.15·g·0.4·|A|^1.2/(n+1)`、`(0.15+0.6v)^3.6` 即 Wiki `^3.6` 来源、事件在 handler 链上游已是 `dx/W`（`W=2560` 实测）、`0.7f` 为俯仰分量（派发链上游与 slot 14/15 的更正见下一行） | [`touch-input-turn-wiki.md`](touch-input-turn-wiki.md) / [`notes/touch-input-turn-12651.md`](notes/touch-input-turn-12651.md) |
| **触屏虚拟摇杆前端、经典 D-pad 与鼠标 `/W` 生产者** | `Pages/joystick.md` / `Pages/camera_movement.md`（待回填） | `/W` 在 `MouseMapper::$tick`（分母=物理客户区宽度，实测 `2560`）、`−dy` 来自反转 Y 乘子（默认 `−1`；`ctrl_invertmouse_*` 开启后 `+1`，实测 pitch 反号而 yaw 不变）、OptionID `0x185` 按输入模式分值、`ctrl_hotbarOnlyTouch` = `0x1DB`、视角事件按 `DirectionId` 派发（`Turn` 累加 / `TurnAlt` 直转）、摇杆 `R=区域宽/3`、死区 `25`、线性、疾跑区 `1.05R`、D-pad 3×3 网格（角格完整、边格内缩 `S/22×1.01`）与闭矩形按压规则（单指一格一键、两指可同按）；触屏部分为纯静态 | [`touch-joystick-dpad-wiki.md`](touch-joystick-dpad-wiki.md) / [`notes/touch-joystick-dpad-12651.md`](notes/touch-joystick-dpad-12651.md) |
| **原生触摸注入与触屏视角、摇杆实测** | `Pages/camera_movement.md`（Touch 栏）/ `Pages/joystick.md` | 无触摸屏即可切入 `InputMode::Touch`（合成指针设备或 `InitializeTouchInjection` + `InjectTouchInput` → `WM_POINTER*` → `0x140098990`，模式由 `InputHandler::tick` 取最后一个活动 Mapper）；触屏事件 `x = 4·dx/W`、`y = −f·2·dy/H`（现行布局走 `TouchMoveAndTurnInteractControl` 的 `0x140709A32` 分支）；`dx=50/100/200/400 px` → `12.6846/29.1415/66.9496/153.8097°`，位移比 `2^1.2`、灵敏度比 `2.1121580`、窄窗（`1280×720`）比 `2.2973967` 逐位成立；反转 Y 只翻俯仰；`hotbar_only_touch` 下触屏不转视角、鼠标线性分支俯仰/偏航 `0.7000`；每拍 `Σg` 实测 `0.88–1.02`；静态摇杆中心、死区 `25`、`+0.3` 抬升、斜向增幅、`>1.05R` 疾跑与双指并用（半径、中心与整形的闭式经下面「手柄摇杆与触屏摇杆整形」一行更正） | [`touch-live-verify-wiki.md`](touch-live-verify-wiki.md) / [`notes/touch-live-verify-12651.md`](notes/touch-live-verify-12651.md) |
| **帧率限制、Timer alpha 与触屏视角 Σg** | `Pages/camera_movement.md`（Touch 栏） | 滑条档位表 `[30, 35, …, 60, 0]`，表外值落值时取最近档（37 → 35、120 → 60），没有 60 以上的档；图形模式 2 下限帧器读 `gfx_max_framerate_advanced`，设置界面的滑条写 `gfx_max_framerate`，所以拖滑条不限帧；限帧器在 `MinecraftGame::update` 尾部按 `1000/fps ms` 预算自旋（`fps ≥ 21`）或睡眠等待，实测 35/40/50/60 与目标差 ≤ 0.02%；VSync 开为 120.0 FPS（120 Hz），与限 40 叠加仍 40.0；帧步调开关在限 60 下无可见差别；`Timer::advanceTime` 用整数毫秒 ⇒ 每帧 `g` 按 0.02 走，60 FPS 时帧步长对齐使每帧恰 1/3 tick；`|Σg − 1| ≤ 帧间隔/50 ms`，整数帧/拍恒为 1；非整数帧/拍（30/35/50）逐拍在两值间交替且连续拖动少转（30 FPS 86%–89%），成因是 slot 14 在每拍第一帧结算、累加窗口一长一短；`LocalPlayer::turn` 在「物品使用中」时乘望远镜阻尼 `0.05/D` | [`touch-fps-limit-wiki.md`](touch-fps-limit-wiki.md) |
| **手柄摇杆前端与触屏摇杆整形、疾跑、动态原点** | `Pages/camera_movement.md`（Stick 栏）/ `Pages/joystick.md` | 手柄死区在 `GameControllerHandler_GameCore::refresh`（`0x14008A880`）而不在 `GamePadMapper::$tick`：左摇杆（移动）逐轴 `normalizeAxis(v, 0.2395398f)`（`7849/32767`，方形死区），右摇杆（视角）径向 `normalizeAxes(x, y, 0.397763f)`（圆形死区），死区外线性重标、无幂次曲线；`setMapping`（`0x140346910`）把 stick 0 → `Move`（x −1, y +1）、stick 1 → `Turn`（x +1, y +1，raise）；`$tick` 每帧发 `Turn(x·dt·0.45f, y·dt·0.45f)`（`dt` 为 `steady_clock` 帧间隔），经 slot 15 得 **Δyaw = 0.135·k·x·dt、Δpitch = −0.0945·k·y·dt**，上下恒为左右 `0.7`；`k = 9600(0.15+0.6v)³`，本机读到的 `k₃ = 1403.4873` 是派生选项 `0x18D` 键 3 的**种子 `0.628f`**（`0x1420E84FE`），不是默认滑条 `0.5` 代入曲线的结果（`curve(0.5) = 0.5616`，k = 1108.7）；曲线回调挂在 `0x183` 的观察者链上，按端刷新经 `Options::vtable[42]`（`0x140FB4E70`）；触屏 `calibrateMoveDelta`（`0x1407089A0`）闭式 **`out = −(v·(1 − 0.3·|u_c|) + 0.3·u_c)`**（轴向 `0.7m+0.3`，45° `0.7879m+0.3`，62 点逐位复现）；半径与静态中心来自 `mDefaultMoveStickArea()`（lambda `0x14436FD00`：边长 `0.5·stick_size·frame_a·H`，`R = H/6 = 249.1667`，中心 `(384, 822.25)`），`mArea()` 是整屏；动态原点 = 落点、静态原点 = 默认摇杆区中心，Move 态从不改写；疾跑**没有保持计时**（`+0x580` 无读写点，`dist > 1.05R` 的当拍即置位），且「移动时疾跑」开启时环内抬指疾跑键锁存；手柄部分为纯静态（本机无手柄） | [`stick-joystick-wiki.md`](stick-joystick-wiki.md) / [`notes/stick-joystick-12651.md`](notes/stick-joystick-12651.md) |
| **服务端权威移动校验与客户端 Rewind** | 需新建条目（建议在 `Pages/player_movement.md` 下增「服务端纠偏 / 橡皮筋」一节） | 单机 `Mode=Threshold`，三档阈值都和距离平方比较：`0.5`（即 `√0.5 ≈ 0.707` 格）/ 接受 `0.005²` / 劝服 `0.005` 格每拍，冷却 `5` 拍、最多连续劝服 `10` 拍（步长 `sₙ₊₁ = 0.005 + 0.546·sₙ`，合计 `0.097` 格）；偏移 `0.7036` 格先劝服再拉回、`0.7106` 格下一拍拉回，拉回点 = 服务端位置 + 其待执行位移；历史窗口 `40` 帧，`MovePlayerPacket` 传送 `16` 格以上清空历史；行走中横推 `1.5` 格后输入保持、两端差回 0；正常站立/行走/疾跑跳零纠偏；客户端回滚在临时实体上从最老的标记帧逐帧重跑 `UsedInClientMovementCorrections` 类系统，单帧上限即窗口长度（`40`），再写回 `20` 个组件；默认值来自 `Level::Level` 基类构造（集成服务端与专服同一函数） | [`movement-rewind-wiki.md`](movement-rewind-wiki.md) / [`notes/movement-rewind-12651.md`](notes/movement-rewind-12651.md) |
| **Tap 点按微调与 A7** | `Pages/tapping.md` | 1 拍点按位移逐位确定：走 `0.215858`、潜行 `0.064758`、疾跑 `0.280617`、使用物品 `0.026442`、潜行 + 使用 `0.007933`；`mPosDelta` 每拍 =（上拍待执行位移 + `0.98×速度×倍率`）×摩擦，摩擦与加速度族都跟随**上一拍**的接地状态，`|d| < FLT_EPSILON` 时在摩擦之前归零；旧表 6 行 blocking 用了 Java 的 `0.20`（应 `0.1225`，偏大 `1.633×`；疾跑 + 使用物品偏大 `2.123×`，因为使用物品时疾跑起不来）；A7 = 最后一个空中拍按键，`0.058885`，越早按越远（起跳后第 1 拍 `0.155903`）；`N` 拍点按 = `N` 倍单拍；45° 斜按无加成；黏液块顶面另乘 `0.4+0.2|dy|`，点按只走 `0.059284`、12 拍即停，冰/浮冰 `0.207860`（108 拍）、蓝冰 `0.218798`（117 拍）、灵魂沙 `0.117425` | [`tapping-wiki.md`](tapping-wiki.md) / [`notes/tapping-12651.md`](notes/tapping-12651.md) |

---

## 四、选型建议与开工入口

| 如果你的主要目标是 | 优先推荐的课题 |
| --- | --- |
| **尽快给 `wiki-pages` 填缺纠错** | 先迁移回填已闭合条目（`elytra`、`angles`、`dolphins-grace`、`climb-blocks`、`stepping`、`sprint`、`sneaking-crawling`、`spyglass`、`collisions-precision`、`joystick`/`triple_component_strafe`/`camera_movement` 等） |
| **破一个悬案级冷门谜题** | **风弹跳（Wind Charge）与伤害击退加速**：精确三维冲量、仰角依赖与 `16 b/t` 钳位的结算顺序 |
| **补强现行输入与视角数学模型** | 收掉 §二「移动输入与视角灵敏度」「手柄摇杆前端与触屏摇杆整形」的尾巴：从 `0x14008A880` 的调用者查手柄读取层的轮询线程，从 `Options::vtable[42]`（`0x140FB4E70`）的调用者查 key 3 的按端刷新；从 `ClientMoveInputHandler::_registerButtonStateTracking` 的调用点查 D-pad 按钮名→`MoveInputState` 位；触屏实测可直接复用 [`verify_touch_live.py`](../skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes/verify_touch_live.py) 的合成指针手势（保持 `input_lock=false`），带空闲门闸与一碰就停护栏的版本见 [`verify_stick_joystick.py`](../skills/bedrock-re/findings/1.26.51.01/cases/stick-joystick-12651/probes/verify_stick_joystick.py) |
| **想让触屏转视角逐拍均匀、同样的拖动总是同样的转角** | 限 60 FPS（VSync 关）或刷新率合适的 VSync；避开 30/35/50 档与不限帧。图形模式 2 的机器要改 `options.txt` 的 `gfx_max_framerate_advanced`，游戏内滑条不生效；本版本没有 60 以上的上限档 |
| **批量补齐剩余数据资产与收尾** | `tapping` 实机表已结案（回填稿 [`tapping-wiki.md`](tapping-wiki.md)）；下一步收掉 §二 列出的轻量尾巴（`block-collisions` 双箱/潜影盒、`angles` 实机拟合、`tapping` 的首拍加速度运算次序等） |
| **开拓全新高价值专题** | **风弹跳与击退加速**、**冰船物理**（服务端移动回滚已结案，剩余尾巴见第二节的收尾表） |

```bash
# 1. 创建 case 账本
py -3.11 driver/landing.py begin --case <slug> --goal "<要证明的机制与边界>"

# 2. 离线定位符号、ECS 组件与函数
py -3.11 driver/pe_map.py --ecs-find <ComponentName> --with-xrefs
py -3.11 driver/pe_map.py --rtti <ClassName>
py -3.11 driver/pe_map.py --xrefs <va>
```

实验前置遵循 [`../AGENTS.md`](../AGENTS.md) 与 [`reverse-engineering.md`](reverse-engineering.md)：逐 tick 实测前先确保窗口焦点（或使用 `dev.py run --background` / `--attach`），并严格区分 `StateVectorComponent+0x18`（待执行位移 `mPosDelta`）、`Actor::getVelocity()`（已完成位移）以及与脚部固定偏移 `1.6200101` 的位置基准口径。

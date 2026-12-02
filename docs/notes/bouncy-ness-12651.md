# 弹性方块反弹静态补全与实机核验（1.26.51.01）

> 版本：Minecraft Bedrock `1.26.51.01` / LeviLamina `26.51.7`。
> 范围：静态反汇编 + `dev.py run --background` 实机探针；未改游戏存档以外的工作区文件。
> 台账：`skills/bedrock-re/findings/1.26.51.01/cases/bouncy-ness-12651/`。
> 等级：`[代码]`/`[常量]` 为静态结论；`[实测]` 必须由静态链解释，单独只能进 `live-only` claim。
> Round 3：修复 Group A/D 夹具、重跑覆盖矩阵/边界收缩/同拍跳跃；`r02-017`、`r02-044`、
> `r02-048`、`r02-107`、`r02-138` 的旧解释已由 erratum 更正。

## 0. 断言

| # | 断言 | 等级 | 位置 |
| --- | --- | --- | --- |
| B1 | `@bounce_threshold_f32` 的 bits 是 `0x3DA3D71A`（`0.080000117f`），不是 `0x3DA3D70B` | `[常量]` | §1 |
| B2 | `@bounce_handler` 的 `(*flag & 2)` 是 `ActorDataFlagComponent` 的 `Sneaking` bit，不是 `VerticalCollisionFlagComponent` | `[代码]` | §2 |
| B3 | `ComputeRestitution` 的 X/Z 门来自 `HorizontalCollisionFlagComponent`，Y 只检查 `VerticalCollisionFlagComponent` tag；top/head 由 `mPosDelta.y` 符号区分 | `[代码]` | §3 |
| B4 | 重力修正函数内顺序为：读 correction → 加 `dv` 到 `StateVector+0x1C` → 可选清 `FallDistance` → 擦除 `ApplyGravityComponent` | `[代码]` | §4 |
| B5 | `@bounce_gravity_remove` 清空整个 `BounceGravityCorrectionComponent` storage 并截断 removal list，不是按单实体 erase | `[代码]` | §4.3 |
| B6 | 收集盒 X/Z 会按 `δx/δz` 符号单向外扩；旧文档“水平不扩”已勘误 | `[代码]` | §6 |
| B7 | 缓存早返是 12 次 inclusive containment 比较；命中直接走 epilogue，候选表与缓存盒都不改 | `[代码]` | §6 |
| B8 | resolver 不做候选 X/Z overlap 裁剪 | `[代码]` | §6 |
| B9 | 贴墙 Glitch 的外扩盒 → 相邻实心形状入表 → resolver 选中链已闭合；入表仍要求与**外扩盒**严格三轴正重叠 | `[代码]` | §7 |
| B10 | `ApplyRestitution` 消费者只对 `StateVector` 三轴做 `addss`，不重算 `hit` | `[代码]` | §5.1 |
| B11 | 重力修正的 `hit` 只用于求 `t`，从未写回速度或乘 `b` | `[代码]` | §5.2 |
| B12 | `0x101` 是 `EntitySystemTickingMode{mNormalTick=1,mSingleTick=1}`，不是相位；系统按多个 `SystemCategory` 注册，jump max 的末次执行在 drag 之后（不是碰撞前） | `[代码]` | §4.4 |
| B13 | 墙边候选纳入要求 Slime 形状与外扩收集盒三轴严格正重叠；gather 随后不再裁剪 | `[代码]` | §7 |
| B14 | 普通玩家 `mBounciness` 是 `has_value=1/value=0.0f`，被 `ComputeRestitution` 的绝对值门排除 | `[实测]` + `[代码]` | §3.4 |
| B15 | Slime 首相位实测支持 `b|req|+dv` 后乘 `0.98`，排除 Wiki 的 `b|hit|`（0 ULP vs 约 401 万 ULP） | `[实测]` + `[代码]` | §5.2 |
| B16 | `ResetVerticalVelocitySystem` 在 `ApplyRestitution` 前把 `StateVector+0x1C` 置 0，完整公式静态闭合 | `[代码]` | §4.4/§5.2 |
| B17 | Group B：十相位反弹公式静态模型最大 1 ULP、中位 0 ULP；Wiki `b|hit|` 最大约 173 万 ULP | `[实测]` | §9.1 |
| B18 | Group C：Slime/Bed/Shelf 拟合约 `1.0/0.75/0.75`，Straw Bed 为 0；顶头/侧撞不弹 | `[实测]` | §9.2 |
| B19 | Group A 真贴墙：静止不弹；持续朝墙 `-X` 弹，`b=1` 拟合 `<=2 ULP`，全程 `x>=401.29`；门槛 `0.001` | `[实测]` | §9.3 |
| B20 | 覆盖矩阵：附魔台/讲台/箱子/阳光传感器正例，下半砖/整格石头负例；候选形状临时 vector 的字节读取保留为边界 | `[实测]` + `[代码]` | §9.3 |
| B21 | 真孤立边界 `401.29919`；邻接整格 `401.000`（缩 `0.299`）；邻接上半砖 `400.70001`（缩 `0.599`）；移动雪/连续反弹残差 `0 ULP` | `[实测]` | §9.4 |
| B22 | 同拍跳跃：低反弹同相位 `final=0.42f`（未乘 `0.98`）；高反弹同相位保持 `0.50693828`（`0 ULP`）；`order_low`/`order_high` 均观测到 `jump_tick` 在 `rest_tick`/`drag` 之后 | `[实测]` + `[代码]` | §9.1 |

## 1. 反弹阈值常量勘误

`@bounce_threshold_f32 = 0x14EA350B0`：

```text
1a d7 a3 3d  ->  0x3DA3D71A  ->  0.08000011742115021f
```

直接 xref：

- `0x148B5DB57`，`@bounce_handler = 0x148B5DB00`
- `0x148B695AF`，`ComputeRestitution` 核心 `0x148B69440..0x148B6975E`

`docs/roles/1.26.51.01.json` 中 `strategy` 已从 `0x3DA3D70B` 修正为 `0x3DA3D71A`。

## 2. `(*flag & 2)` 是 Sneaking

### 2.1 handler 数据流 `[代码]`

`@bounce_handler = 0x148B5DB00`：

```text
0x148B5DB23  mov rax,[rsp+0xE8]   ; stack arg6
0x148B5DB30  test byte [rax],2
0x148B5DB33  jne 0x148B5DD13      ; Sneaking -> 直接退出
0x148B5DB39  movss xmm?,[r8+0x1C] ; StateVector.mPosDelta.y
```

视图构造器 `0x148B6AB80` 的槽位：

| Slot | Component | 指令 |
| --- | --- | --- |
| 0 | `StateVectorComponent 0x1B5D5238` | `0x148B6ABCF` |
| 1 | `AABBShapeComponent 0xBAC1B3CF` | `0x148B6ABDF` |
| 2 | `MoveRequestComponent 0x4C8F7288` | `0x148B6ABEF` |
| 3 | `ActorDataFlagComponent 0xC67426F3` | `0x148B6ABFF` |
| 4 | `VerticalCollisionFlagComponent 0xC6A02A9A` | `0x148B6AC0F` |

直接 runner `0x148B6BD50` 把 view slot 3 作为 handler arg6：

- `0x148B6BE9B..BEDE`：取 ActorDataFlag storage
- `0x148B6C000`：`mov [rsp+0x28],r14`
- `0x148B6C01E`：`call 0x148B5DB00`

通用 dispatcher `0x148B6ACA0` 在 `0x148B6ADB1` 的间接调用保留同一 arg6。

### 2.2 SDK 布局 `[常量]`

- `ActorDataFlagComponent : ActorDataComponentBase<brstd::bitset<131,uint64>>`
- `ActorDataComponentBase::mValue` 在 component `+0x00`
- `ActorFlags::Sneaking = 1`

因此：

```text
ActorDataFlagComponent +0x00, byte0 mask 0x02
= mValue qword0 bit1
= ActorFlags::Sneaking
```

### 2.3 当前写入者 `[代码]`

`SneakTriggerActionSystem` worker `0x14B190950`：

- PlayerAction bit11 / `0x800`：
  - `0x14B190A30`: `or r14,2`
  - `0x14B190A34`: `mov [r8],r14`
- PlayerAction bit12 / `0x1000`：
  - `0x14B190A61`: `and rax,0xFFFFFFFFFFFFFFFD`
  - `0x14B190A65`: `mov [r8],rax`
- 两条路径都置 dirty flag 并请求 bbox 更新。

已定位的当前读者还包括 `ComputeRestitution 0x148B69690`、`HoneyBlock::onStandOn 0x1466BA53C/555`、`SneakingSystem 0x14B192F6B`、`TickServerMoveInputHandler 0x14044978D`、非玩家 `SneakMovementSystem 0x14B18BC91`。**未做全二进制穷举，不能把该列表写成全局完整读者集。**

## 3. ComputeRestitution 的公共门与方向门

核心：`0x148B69440..0x148B6975E`。

### 3.1 公共门 `[代码]`

- `MovementAttributesComponent::mBounciness.has_value (+0x3C) == 1`：`0x148B69461..78`
- `|mBounciness.value (+0x38)| > FLT_EPSILON`：`0x148B6947E..90`
- `MoveRequestComponent::mCollisionShapes.mNearUnloadedChunk (+0x88) == 0`：`0x148B69496..A5`

### 3.2 方向门 `[代码]`

| 方向 | 条件 | 输出 |
| --- | --- | --- |
| X side | `HorizontalCollisionFlagComponent.mCollidedOnXAxis (+0) == 1`，`0x148B69528..2C` | `out.x = -mPosDelta.x * bounciness` |
| Y top | `VerticalCollisionFlagComponent` tag 存在；`mPosDelta.y < 0`；`|dy| >= 0.080000117f`，`0x148B6959B..BA` | `out.y = -dy * bounciness` |
| Y head | tag 存在；`dy >= 0` 直接到 `0x148B695BC` | `out.y = -dy * bounciness`，正 bounciness 时为负值 |
| Z side | `HorizontalCollisionFlagComponent.mCollidedOnZAxis (+1) == 1`，`0x148B695D2..D7` | `out.z = -mPosDelta.z * bounciness` |

附加门：

- 三个方向贡献全为 0：`0x148B695F4..611` 返回
- Sneaking bit1 置位：`0x148B69690..94` 返回
- 最终写 `ApplyRestitutionComponent[0/4/8]`：`0x148B6972E..37`

### 3.3 VerticalCollision 是空 tag `[常量]` + `[代码]`

SDK：

```cpp
struct VerticalCollisionFlagComponent {};
```

没有 payload 字段。`FinalizeMoveSystem 0x1463B39A0` 只维护 tag 是否存在：

- `0x1463B3A6F..88`：`mPreCollisionSpeed.y - mSpeed.y`
- `0x1463B3CC7..CE`：绝对值与 `FLT_EPSILON` 比较
- `0x1463B3D1D`：emplace tag
- `0x1463B3E1D`：erase tag

因此 top/head **不是**由 VerticalCollision 的某个 payload bit 区分，而是由 `mPosDelta.y` 的符号区分。

### 3.4 两条独立的生产者 `[代码]`

`ComputeRestitution` 读取的是**实体自身属性** `MovementAttributesComponent::mBounciness`。
它与玩家踩方块反弹的 `@bounce_handler`（`0x148B5DB00`）是两条独立的生产者：前者面向带
`mBounciness` 属性的实体，从 `MovementAttributesComponent` 取值；后者从落点方块解析
`BlockType::getBounciness`，取 `max(coef * -mPosDelta.y, current)`。两者都写
`ApplyRestitutionComponent`，不要混为同一条读取路径。

普通玩家的 `MovementAttributesComponent` 在 SDK 中把 `mBounciness` 存为
`std::optional<float>`（value `+0x38`、has_value `+0x3C`）。Round 2 实机组件快照
（`r02-022`/`r02-023`/`r02-026`）读到普通玩家是 **`has_value = 1`、`value = 0.0f`**，
不是 optional 未启用。`ComputeRestitution` 在 `0x148B69461..78` 检查 `has_value == 1` 后，
还在 `0x148B6947E..90` 要求 `|value| > FLT_EPSILON`；值为 0 时仍直接退出。因此普通玩家
只走落点方块生产者，与 optional 是否启用无关。

## 4. 重力修正公式与函数内写序

### 4.1 请求侧 `[代码]`

`RequestGravityCorrectionSystem` 核心 `0x148B6D660..0x148B6D77F`：

```c
if (fabsf(ApplyRestitutionComponent.y) <= EPS ||
    fabsf(MoveRequest.actualDy /* +0x40 */) <= EPS)
    return;

corr = ensure BounceGravityCorrectionComponent(entity);
corr.requestedDy = MoveRequest.requestedDy;  // +0x34
corr.actualDy    = MoveRequest.actualDy;     // +0x40
```

- 门：`0x148B6D675..6A2`
- ensure：`0x148B6D6B4..6B9`
- 写 `corr[0]`：`0x148B6D761..D766`
- 写 `corr[1]`：`0x148B6D76B..D770`
- dispatcher 调用：`0x148B6DD6A`

### 4.2 修正核心 `[代码]`

`ApplyGravityWithBounceCorrection = 0x142E0BE70..0x142E0C042`：

```c
float req    = corr[0];
float actual = corr[1];
float g      = applyGravity[0];          // ApplyGravityComponent，不是 MovementAttributesComponent

if (fabsf(actual) <= EPS) return;
if (fabsf(g)      <= EPS) return;

float hit = sqrtf(req * req + 2.0f * fabsf(g) * fabsf(actual));
float t   = fabsf(fabsf(req) - hit) / fabsf(g);
float dv  = sign(req) * fabsf(g) * (1.0f - t);

stateVector.mPosDelta.y += dv;             // StateVectorComponent +0x1C

if (applyGravity[4] == 1)              // ApplyGravityComponent 的清 FallDistance 标志
    *fallDistance = 0;

erase ApplyGravityComponent(entity);       // 0x48C5D5FE
```

指令落点：

- `0x142E0BF08..BF24`：`req² + 2|g||actual|` 与 `sqrtss`
- `0x142E0BF3E..BF52`：`||req| - hit| / |g|`
- `0x142E0BF50..BF67`：`sign(req) * |g| * (1-t)`
- `0x142E0BF75`：写 `StateVector+0x1C`
- `0x142E0BF7B..BF89`：`ApplyGravityComponent[4] == 1` 时清 FallDistance
- `0x142E0BF8F..0x142E0C01B`：擦除 `ApplyGravityComponent`

调用者 `0x142E0C510..0x142E0C7B4` 的视图包含：

- `ApplyGravityComponent = 0x48C5D5FE`（`0x142E0C5C7` → `0x142E01090`，后者在 `0x142E010A8` 查找该哈希）
- `BounceGravityCorrectionComponent = 0x7F176DF4`
- `StateVectorComponent = 0x1B5D5238`
- `FallDistanceComponent = 0xCE6B34F6`

`0x142E0C700..0x142E0C725` 按 8 字节 stride（`shl edx, 3`）从 view slot 0 解引用
`ApplyGravityComponent` 指针，再传给 `0x142E0BE70`。因此 `[rdx+0x00]` 的 `g` 与
`[rdx+0x04]` 的清 `FallDistance` 标志都属于 **`ApplyGravityComponent` 自身**；本函数没有读取
`MovementAttributesComponent`（`0xA795A68C`）。随后在 `0x142E0BF98..0x142E0C01B` 擦除同一个
`ApplyGravityComponent`，让后续普通 `ApplyGravity` 跳过该实体。

### 4.3 移除侧 `[代码]`

`RemoveBounceGravityCorrectionComponent` worker `0x142E0CF70`：

- 取 `BounceGravityCorrectionComponent` storage（系统上下文共享存储视图，不接收单实体 id）
- `0x142E0CFAA`：vtable `+0x18` 清空整个 storage
- `0x142E0CFC3..CFCD`：`[rsi+0x28] = [rsi+0x20]`，截断 removal list
- `0x142E0CFB2..CFBF`：view mode `[rsi+0x40] == 2` 时把 `[rsi+0x48]` 置 0

这不是按单实体 erase；Round 1 的“由独立 removal worker 擦除”若被读成单实体删除，以本条为准。

### 4.4 同 tick 调度顺序 `[代码]`

共享集合 `DefaultEntitySystemsCollection` 的 vtable `0x14E8285E0`：register `0x1425C5DD0`，
normal foreach `0x1425C6CF0` 读类别向量 `+0x38`，single foreach `0x1425C6D20` 读 `+0x50`。
register 在 normal bit 上于 `0x1425C66BF..66C6` 追加索引；`0x1425C82D0` 正向遍历类别向量
（`0x1425C83D0 add rsi,4`）。E14 主 pass `0x1463B0B00` 使用类别 `0x151DB9E14` 与
collection vtable `+0x20`（`0x1463B0C12..C21`）。

movement/restitution helper `0x14681CF20 → 0x14685B750` 注册到
`[E14, catchup, correction, E1C, 0x151D52314]`，mode `1`；gravity/drag context
`0x14685CEB0 → 0x1466567E0 → 0x146662E90` 注册到 `[E14, catchup, correction, E1C]`，mode `1`；
jump helper `0x14681A570` 注册到相同前四类，mode `0x101`（`0x14681A6AC`）。

`0x101` 不是相位编号。SDK 头 `mc/deps/ecs/systems/EntitySystemTickingMode.h` 给出
`struct EntitySystemTickingMode { bool mNormalTick; bool mSingleTick; };`，而
`IEntitySystemsCollection::registerTickingSystem` 的第 4 参数正是该结构。`0x14681A570`
在 `0x14681A592..0x14681A686` 惰性初始化 5 个 `typeid_t<SystemCategory>` 静态
（`0x151DB9E14`、`0x151E13584`、`0x151E1358C`、`0x151DB9E1C`、`0x151D5DD4C`），在
`0x14681A6AC` 把 `0x101` 写到第 5 参数（低字节 `0x01` = `mNormalTick`，高字节 `0x01` =
`mSingleTick`），`0x14681A6BE` 经 `EntitySystems` vtable slot 1 调
`registerTickingSystem(categories, system, info, mode)`。即 `0x101` 的意思是“同时加入
normal 与 single tick 两个列表”；类别向量内的追加序只决定**该类别内**的顺序，跨类别的
pass 顺序与同一系统多类别副本的执行次数不能由单条注册序推断。另一条 helper
`0x142DEE020` 只把系统加入 A/D 两类（`0x151DB9E14`、`0x151DB9E1C`），tickingMode 由调用点
传入（setup 中为 `1` = 仅 normal）。

下表保留注册点与 pass 内的写入数据流；它不再被解释为“全部系统在单一向量里的绝对执行序”：

| # | 系统 | 注册点 | 关键执行/写入 |
| --- | --- | --- | --- |
| 1 | `JumpFromGroundSystem` | `0x146823EF1` | `0x149610170 → 0x1495E9520 → 0x1495E9200`；`0x1495E93F6 maxss` |
| 2 | `MoveCollisionSystem` / gather | `0x14681AF2A` | `0x1431C2F50` |
| 3 | `ConfigureDepenetration` | `0x14681B16E` | 中间步骤 |
| 4 | `ActorMoveSystem` | `0x14681B1F8` | `0x149028740 → 0x1490283A0`；裁剪速度写 `MR+0x3C..+0x44`（`0x1490285E8/EF`） |
| 5 | `FinalizeMoveSystem` | `0x14681B820` | `0x1463B39A0`；比较 `MR+0x30` 与 `+0x3C`，`0x1463B3D1D/E1D` emplace/erase `VerticalCollisionFlag` |
| 6 | `ComputeRestitutionSystem` | `0x148B5E01C` | `0x148B69A90 → 0x148B69440` |
| 7 | `ComputeBlockRestitutionSystem` / `@bounce_handler` | `0x148B5E2DA` | `0x148B6AE40 → 0x148B6ACA0 → 0x148B5DB00`；`0x148B5DCDD..DCE1` 写 `AR.y` |
| 8 | `ReduceMinecartRestitutionSystem` | `0x148B5E4DD` | 中间步骤 |
| 9 | `RequestGravityCorrectionSystem` | `0x148B5E6C8` | `0x148B6D8B0 → 0x148B6D660`；读 `AR.y` 与 `MR+0x40` |
| 10 | `ResetHorizontalVelocitySystem` | `0x14681B83D → 0x147CB7270` | `0x147CD619F/61AD` 把 `StateVector+0x18/+0x20` 置 0 |
| 11 | `ResetVerticalVelocitySystem` | `0x14681B83D → 0x147CB7270` | 视图 `0x147CD701D/7071` 要求 `MoveRequest`、`VerticalCollisionFlag`、`StateVector`；叶函数 `0x147CD7160` 把 `+0x1C` 置 0 |
| 12 | `ApplyRestitutionSystem::ApplyRestitution` | `0x149025318` | `0x149042800`（`tick`）／`0x149042AF0`（`singleTick`）→ `0x1490426E0`；三轴 `addss` |
| 13 | `RemoveApplyRestitutionComponent` | `0x149025AA6` | `0x149045F10`；vtable `+0x18` erase |
| 14 | `ApplyGravityWithBounceCorrection` | `0x142DE46E0` | `0x142E0C470 → 0x142E0C510 → 0x142E0BE70`；加 `dv` 后擦 `ApplyGravityComponent` |
| 15 | `RemoveBounceGravityCorrectionComponent` | `0x142DE48AE` | `0x142E0CF70`；清整个 storage |
| 16 | `ApplyGravity` | `0x142DE4A85` | `0x142E0D4F0 → 0x142E0DA20`；普通重力 |
| 17 | `RemoveApplyGravityComponent` | `0x142DE4C45` | `0x142E0E090` |
| 18 | `MobMovementDrag::Ground` | `0x142DE1258` | `0x142DF22C0 → 0x142DF1790`；`0.98/0.91` 阻尼 |

顶层 setup 的直接调用序为 movement host `0x14682655B`、gravity host `0x1468265A3`、
drag host `0x1468265AF`；jump 更早在 `0x146823EF1` 注册。这里的“更早”只是注册调用序，
不是跨类别 pass 的执行序；jump 与 movement/drag 都同时进入多个类别，末次执行相位由
mSingleTick/单拍列表与入口 hook 决定（见下）。

**Wiki Phase 4 顺序的再勘误**：Round 2 据注册序断言 `max` 在碰撞前、会被后续 drag 改写。
`0x101` 的类别语义与同拍入口 hook 推翻了这一点：`JumpFromGround` 的最后一次执行发生在
drag 之后，因此低反弹 + 同拍跳跃的 `final_mpd` 精确等于 `0.42f`（未乘 `0.98`），高反弹
保持同一落点的 baseline。Wiki 把 Phase 4 放在 drag 之后在**最终值**上成立；Round 2 的
“max 在 drag 前”是跨类别注册序的误读（见 §9.1 的逐拍表与入口 hook）。

## 5. Restitution 消费者与精确速度链

### 5.1 消费者只做加法 `[代码]`

`ApplyRestitutionSystem` 的注册体 `0x149025100..0x149025C1D` 在 `0x1490251CD` 引用名字，
vtable `0x14EA50770` 的 `+0x30 = 0x149042AF0` 是逐实体消费者。`0x149042AF0` 经
`0x149042CF0 → 0x149042720` 取 `ApplyRestitutionComponent` 与 `StateVectorComponent`，随后：

```text
0x149042C49  movss xmm0,[SV.x]
0x149042C4E  addss xmm0,[AR.x]
0x149042C55  movss [SV+0x18],xmm0
0x149042C5C  movss xmm0,[SV.y]
0x149042C62  addss xmm0,[AR.y]
0x149042C69  movss [SV+0x1C],xmm0
0x149042C70  movss xmm0,[SV.z]
0x149042C76  addss xmm0,[AR.z]
0x149042C7D  movss [SV+0x20],xmm0
```

叶函数 `0x1490426E0..0x14904270C` 是同一算术。消费者处没有 `sqrt`、乘法或 `hit` 重算；
`b` 只在 `@bounce_handler` 的 `0x148B5DCD6 mulss` 进入 `AR.y`。

### 5.2 `hit` 只用于求剩余时间 `[代码]`

`0x142E0BE70` 的精确 float32 运算序：

```c
two_g     = f32(fabsf(g) + fabsf(g));
prod      = f32(two_g * fabsf(actual));
req_sq    = f32(req * req);
radicand = f32(prod + req_sq);
hit       = sqrtf(radicand);
quotient = f32(f32(fabsf(req) - hit) / g);
t         = fabsf(quotient);
remaining = f32(1.0f - t);
signed    = f32(sign(req) * remaining);   // req<0 -> -1, req>0 -> +1, req==0 -> 0
dv        = f32(fabsf(g) * signed);
D.y       = f32(D.y + dv);
```

`hit` 没有写回速度，也没有乘 `b`。消费前的清零写者已静态定位为
`ResetVerticalVelocitySystem`：注册窗口 `0x14681B820..0x14681B84D` 依次调用 FinalizeMove、
restitution host、`0x147CB7270`（ResetHorizontal/ResetVertical）与 ApplyRestitution；reset
视图 `0x147CD701D/7071` 要求 `MoveRequest`、`VerticalCollisionFlag`、`StateVector`，叶函数
`0x147CD7160` 执行 `mov dword ptr [rdx+0x1C],0`。`FinalizeMoveSystem` 在请求与实际 Y 位移
不同时 emplace `VerticalCollisionFlag`（`0x1463B3D1D`），所以普通落地碰撞满足 reset 条件。

完整 float32 链（`R=req<0`、`A=actual<=0`、`G=|g|`、`d=0.98`）：

```c
AR  = f32(max(f32(b * f32(-R)), old_AR));
D0  = +0.0f;                         // ResetVerticalVelocitySystem
D1  = f32(D0 + AR);                  // ApplyRestitution

two_g     = f32(G + G);
prod      = f32(two_g * fabsf(A));
req_sq    = f32(R * R);
radicand = f32(prod + req_sq);
hit       = f32(sqrtf(radicand));
quotient  = f32(f32(fabsf(R) - hit) / g);
t         = f32(fabsf(quotient));
remaining = f32(1.0f - t);
signed    = f32(sign(R) * remaining); // R<0 -> -1, R>0 -> +1
dv        = f32(G * signed);
D2        = f32(D1 + dv);            // ApplyGravityWithBounceCorrection
D3        = f32(d * D2);             // MobMovementDrag::Ground
```

对普通下落可写为 `D3 = 0.98 * (b*|R| - G*(1-t))`，其中
`t = (sqrt(R² + 2G|A|) - |R|)/G`。Round 2 首个实机相位（`r02-026`）为
`R=-0.155231997f`、`A=-0.1416015625f`、最终 `D3=0.133500427f`，静态公式达 **0 ULP**；
Wiki 的 `b*|hit|` 模型差约 400 万 ULP。

### 5.3 其他已证明写点

- **Restitution 写回**：`ApplyRestitutionComponent.y = max(coef * -vy, current)`，`0x148B5DCC9..DCE1`，`[代码]`。
- **×0.98 阻尼**：`0x142DF1790..17EF` 选择 `0.98` 或 `0.91` 并乘 `StateVector+0x1C`；由 friction tick `0x142DF22C0` / `0x142DF3C60` 安装为回调，`[代码]`。
- **普通重力**：`0x142E0DA20..DB1D` 把 `ApplyGravityComponent[0]` 加到 `StateVector+0x1C`（`0x142E0DAE3..DAF8`）；`ApplyGravityComponent[4] == 1` 时清 FallDistance（`0x142E0DAFF..DB0F`），`[代码]`。
- **同 tick 跳跃 max**：`0x1495E93F6 maxss` / `0x1495E9405 movss`，候选在 `0x1495E936F..9392` 形成（普通 `0.42f`，`sprint jump` 分支 `0.2f` 再乘 `0.6f`），`[代码]`。

## 6. 扫掠盒 X/Z 外扩与缓存早返

### 6.1 delta 归一化 `[代码]`

`0x1431C2FDB..0x1431C3043`：

```c
float dx = MR[0x3C], dy = MR[0x40], dz = MR[0x44];
float len2 = dy*dy + dx*dx + dz*dz;
if (len2 > 256.0f) {
    float len = sqrtf(len2);
    MR[0x3C] = (dx / len) * 16.0f;
    MR[0x40] = (dy / len) * 16.0f;
    MR[0x44] = (dz / len) * 16.0f;
}
```

即长度超过 16 时归一化到恰好 16，并写回 `MoveRequest+0x3C..+0x44`。

### 6.2 单向外扩 `[代码]`

`0x1431C3049..0x1431C3122`：

```c
s.minX = fminf(pre.minX, pre.maxX);
s.minY = fminf(pre.minY, pre.maxY);
s.minZ = fminf(pre.minZ, pre.maxZ);
s.maxX = fmaxf(pre.minX, pre.maxX);
s.maxY = fmaxf(pre.minY, pre.maxY);
s.maxZ = fmaxf(pre.minZ, pre.maxZ);

if (dx < 0) s.minX += dx; else if (dx > 0) s.maxX += dx;
if (dy < 0) s.minY += dy; else if (dy > 0) s.maxY += dy;
if (dz < 0) s.minZ += dz; else if (dz > 0) s.maxZ += dz;
```

该扫掠盒随后与台阶盒、第二候选盒取并（`0x1431C314A..31C3`），再与 preAABB 取并（`0x1431C3201..3210`）。最后一次 X/Z re-union 不会消除外扩：

```c
new.minX = min(expandedMinX, pre.minX);
new.maxX = max(expandedMaxX, pre.maxX);
new.minZ = min(expandedMinZ, pre.minZ);
new.maxZ = max(expandedMaxZ, pre.maxZ);
```

因此旧文档 `X/Z = preAABB 的 X/Z（水平不扩）` 对非零水平位移不成立。

### 6.3 缓存早返 `[代码]`

缓存盒：`MR+0x18..+0x2C`。

`0x1431C324A..0x1431C32B0` 做 12 次比较；有限值语义为：

```text
old.min <= new.min <= old.max
old.min <= new.max <= old.max
```

对 X/Y/Z 三轴都成立即命中，跳转 epilogue `0x1431C39B9`。

命中时：

- `MR+0x58/+0x60` 候选形状 vector 不改
- `MR+0x70/+0x78` 引用 vector 不改
- `MR+0x18..+0x2C` 缓存盒不改
- 但前面的 delta 归一化可能已经写了 `MR+0x3C..+0x44`

未命中才重建，并在 `0x1431C36EA..0x1431C370A` 把完整 24 B 新盒写回缓存。

### 6.4 resolver 不做 X/Z 裁剪 `[代码]`

`@block_pos_resolver = 0x141E144A0..0x141E1478F`：

- X/Z 只用于查询中心与同 Y 并列时的距离决胜
- 最后只检查候选形状 `min < max` 非退化
- 没有候选 X/Z 与查询 AABB 的 overlap 测试

## 7. 贴墙 Glitch 的静态闭环

已证明：

1. `[代码]` 水平扫掠盒会按 δ 符号单向外扩（`0x1431C30B0..3116`），后续 union 保留外扩
   （`0x1431C3201..3210`）。
2. `[代码]` `a10` 是 `BlockSource` 视图：`0x1431DD1E4` 取 `[r9+0x190]`，经
   `0x1431DD222` 作为第 10 个参数传入；accessor `0x142A44CB0` 调构造函数 `0x142D7CEC0`，
   `0x142D7CF0F..CF16` 写 vtable `0x14E8554E0`。
3. `[代码]` vtable `+0xB0`（`0x14E855590`）指向 `0x142D882D0`；wrapper 清空输出并调核心
   `0x142D883C0`。这与 liquid-blip 的 `+0xA0 = 0x142D86DC0` 不是同一 collector。
4. `[代码]` 核心的普通实心块路径（`0x142D88C88..0x142D8914D`）枚举查询盒外一格边界，
   调 `BlockType` vtable `+0x30`。Slime vtable `0x14EAACDF0` 的 `+0x30 = 0x143182E50`。
5. `[代码]` Slime 的 provider `0x149638690` 与单形状 fallback 都要求形状非退化，且与外扩盒
   **三轴严格正重叠**（`min < other.max && other.min < max`）；仅接触边/面不入选。
   通过后 gather 在 `0x1431C35EB..35FA` 无条件追加形状到 `MR+0x58`，在
   `0x1431C3640..3678` 追加对应 ref，没有第二遍 collection-box overlap 裁剪。
6. `[代码]` resolver `0x141E144A0` 对候选不做 X/Z overlap 裁剪；X/Z 只进入查询中心与并列距离
   决胜。因此，只要黏液形状严格撞上**外扩后的收集盒**，即使它与玩家脚底 AABB 不重叠，也能
   进入候选并参与选块。

边界：

- 严格正重叠、方块已加载、Y 在维度内、缓存未早返，都是入表前提。
- 另有 supplemental subchunk broadphase（`0x142D88441..0x142D885E5 → 0x142DA13E0`）可追加
  large flag-1 记录；它不是普通实心块路径，但也是额外候选来源。
- 入表不等于最终弹：黏液中心仍须 `<= footY - 0.2` 并在最高中心/水平并列决胜中获胜；向下
  速度门槛、Sneaking、非空选中块与非零 restitution 也仍适用。

## 8. 未决项

1. **FallDistance 积分写者**：目前只证明了条件清零，没有定位累加积分点。
2. **`ApplyGravityComponent[4]` 语义**：只证明与 1 比较，字段名仍 `[推断]`。
3. **缓存重建的直接指针证据**：`MR+0x58` 的候选 vector 在 resolver 返回后即释放，
   本轮未取得“旧缓存盒包含新盒、候选表不重建”的稳定指针快照；保留为边界。
4. **实机范围**：A–D 四组的主断言已通过；候选形状数组的字节读取与缓存重建分支仍按上述
   边界处理，不写成已验收。

## 9. 实机验收（Round 2 / Round 3）

### 9.1 Group B：门槛、四阶段公式、同拍跳跃与潜行

- 门槛：`drop=0.05/0.078` 时落地拍请求速度 `-0.0784000009f`，不弹；`drop=0.079` 时
  第二拍请求速度 `-0.1552319974f`，弹。
- 十档相位（`r02-047`）：`b_implied = 0.99999993..1.00000006`；静态公式
  `static_max_ulp=1`、`static_median_ulp=0`；Wiki `b|hit|` 最大 `wiki_ulp=1735433`。
- 同拍跳跃（`r03-148`，`r03-b.py`，`exit: 0`）：
  - **低反弹（`drop=0.22`）**：`baseline`（`landing_index=4`, `req=-0.43809947`, `actual=-0.21344757`）
    得 `final_mpd=0.38757196`（`0 ULP`）。同相位在落地拍踩跳（`low_T-2`, `press=2`, `landing_input_jump=true`）
    使 `final_mpd=0.41999998688697815`（精确 `0.42f`，与 `0.42f` 差 `0 ULP` 且**未乘 `0.98`**；下一拍空中 `i=5`
    变为 `(0.42-0.08)×0.98=0.33319998`）；`low_T-1`（`press=3`, `landing_input_jump=true`）同样得 `0.42f`，而落地拍
    `input_jump=false` 的 `low_T`/`low_T+1` 仍按常规公式分别得 `0.40341082`（`req=-0.42306575`）与 `0.38757196`。
  - **高反弹（`drop=1.50`）**：`baseline`（`landing_index=9`, `req=-0.54375178`, `actual=-0.38176346`）
    得 `final_mpd=0.50693828`。同相位在落地拍踩跳（`high_T_exact_2`, `press=8`, `landing_input_jump=true`）得
    `final_mpd=0.5069382786750793`（与同相位静态预测及 `baseline` 均差 **`0 ULP`**，无 Round 2 误报的 `-0.0178`；
    Round 2 的 `0.52474278 → 0.50693828` 系比较了 `landing_index=12, req=-0.58460820` 与 `landing_index=9, req=-0.54375178`
    两个不同落点相位所致，已由 `r02-044`/`r02-048` erratum 更正）。
  - **落地前后关键拍（`r03-148` `low_T_table` / `high_T_table` 节选）**：
    - 低反弹（`low_T-2`）：`i=3` `feet_y=-59.786552, mpd_y=-0.438099, jump_edge=true` → `i=4` `feet_y=-60.0, on_ground=true, input_jump=true, mpd_y=0.41999999` → `i=5` `feet_y=-59.580002, vy=0.419998, mpd_y=0.33319998`。
    - 高反弹（`high_T_exact_2`）：`i=8` `feet_y=-59.618237, mpd_y=-0.543752, jump_edge=true` → `i=9` `feet_y=-60.0, on_ground=true, input_jump=true, mpd_y=0.50693828` → `i=10` `feet_y=-59.493061, vy=0.506939, mpd_y=0.41839954`。
  - **同拍入口 hook 调用序（`order_low` `seq 1138..1151` / `order_high` `seq 3895..3908`）**：
    安装 `ApplyRestitutionSystem::tick`（`0x149042800`）、`MobMovementDrag`（`0x142DF22C0`/`0x142DF3C60`）与
    `JumpFromGroundSystem::tick`（`0x149610170`）（`singleTick` 槽 `0x149042AF0`/`0x1496169C0` 在普通 tick 中未命中）。
    低/高反弹落地拍均观测到完全相同的 3 轮顺序：`bouncy_rest_tick → bouncy_drag_a → bouncy_drag_b → bouncy_rest_tick → bouncy_jump_tick`
    （末轮为 `bouncy_rest_tick → bouncy_drag_a → bouncy_drag_b → bouncy_jump_tick`）。注：入口 hook 未按实体过滤，
    记录的是同 tick 内各实例/pass 的进入顺序；与 `0.42f` 未乘 `0.98` 及高反弹 `0 ULP` 保持结果互相印证。
- 潜行：全程与空中按下两种都 `sneak_flag=true` 且 `bounced=false`。

### 9.2 Group C：三类方块与方向控制

`r02-057`：Slime `b≈1.00000010`、Bed `b≈0.75000003`、Shelf `growth=0/1` 均
`b≈0.75000010`，静态残差 `0..1 ULP`；Straw Bed `bounciness=0` 且不弹。Slime 与
Shelf 的顶头/侧撞对照均无正竖直反弹（`positive_mpd_samples=0`，侧撞 `max_mpd_y=-0.0784`）。

### 9.3 Group A：贴墙 Glitch 与覆盖矩阵

`r03-147`（`r03-a.py`，`exit: 0`）：黏液 `(400,-60,400)`、正上方石墙 `(400,-59..-57,400)`（物理阻挡 `x < 401.30`）、
侧方 `(401,-60,400)` 闭合上沿活板门（`top=-59.0, h=0.1825`），全程硬断言 `min_x >= 401.29`（各试验实际均 `min_x=401.29998779`）：

- **静止 vs 朝墙 `-X` 移动**：
  - `still`（`amount=0.0`）：不弹（`bounced=false`, `final_mpd=-0.0784`）；resolver `tick=2124` 读出 `requested=[0.0, -0.37663, 0.0]`、候选 `count=1`。
  - `moving`（`amount=1.0`）：反弹（`bounced=true`, `final_mpd=0.33610010147094727`, 静态预测 `ulp=0`）；resolver `tick=2158` 读出 `requested=[-0.0196, -0.37663, -0.0]`、候选 `count=5`（由 `1` 增到 `5`）。
  - 边界：`MR+0x58` 临时候选 vector 在 resolver 返回后即释放，`shapes` 字节快照未直接取回，`count` 与 `requested` 可稳定观测。
- **正/负覆盖块矩阵（除阳光传感器外 `x0=401.45, drop=1.0, delay=0`）**：
  - 正例全弹（均 `bounced=true`, `ulp=0`, `min_x=401.29998779`）：`enchanting_table`（`top=-59.25, h=0.75, final_mpd=0.33610010`）、`lectern`（`top=-59.10, h=0.9000, final_mpd=0.33610010`）、`chest`（`top=-59.05, h=0.9500, final_mpd=0.33610010`）、`daylight_detector`（置于 `(401,-59,400)`, `top=-58.625, h=0.375, drop=1.25, delay=2`, `final_mpd=0.37815568`）。
  - 负例全不弹：`stone_slab` 下半砖（`top=-59.5, h=0.5`）与 `stone` 整格（`top=-59.0, h=1.0`），均为 `bounced=false, final_mpd=-0.0784`。
- **最小横向门槛扫描**：`amount=0.0` 不弹（`candidate_count=1, requested_x=0.0`）；`0.001, 0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0` 全部反弹（均 `candidate_count=5, requested_x=-0.0196, final_mpd=0.33610010, ulp=0`），说明只要非零水平请求位移即可触发扫掠外扩。
- Round 2 的 `r02-098`/`r02-106`/`r02-107` 夹具误差（露天黏液、正覆盖假阴性）已由 `erratum` 更正。

### 9.4 Group D：边界收缩、移动覆盖与连续反弹

`r03-142`（`r03-d.py`，`exit: 0`）：将黏液抬升至 `(400,-58,400)` 并清空周围 `398..402 × 398..402`（以 `blocks()` 硬校验 `(401,-58,400)==minecraft:air`），再对 `adjacent_full` 与 `adjacent_top_slab` 做 `0.05` 粗扫 + 二分细扫（至 `<= 0.001`）：

| 配置 | `(401,-58,400)` | `last_bounce` | `first_no_bounce` | 相对真孤立收缩 |
| --- | --- | --- | --- | --- |
| `isolated` | `air` | `401.29919` | `401.29999` | —（外探 `+0.299`） |
| `adjacent_full` | `stone` | `401.00000` | `401.00079` | **`0.29919`（`0.3` 格）** |
| `adjacent_top_slab` | `top_slab`（`top=-57.0`） | `400.70001` | `400.70081` | **`0.59918`（`0.6` 格）** |

- **推论 3 实证**：Wiki 的“邻接整格收缩 `0.3`、邻接上半砖收缩 `0.6`”完全成立；Round 2 错误结论系 `r02-d.py` 先铺满 `y=-61` 石层所致，已由 `erratum`（`r02-138`）更正。
- **移动 3 层雪覆盖**：`max_abs_vx=0.16485596`、`fallback_vertical=false`、`top=-59.625`、`req=-1.24956834`、`actual=-0.49840164`、`final_mpd=1.17705810`、与静态公式残差 `0.0`（`0 ULP`）。
- **连续反弹**：清空残留方块后连续 7 次落地全部反弹（`bounced_flags=[true×7]`）；前两次 `final_mpd=1.23672414 / 0.99704689`，静态预测均 **`0 ULP`**（Wiki 模型分别差 `551132 / 417017 ULP`）。
- **缓存分支边界**：`MR+0x58` 在 resolver 返回后即释放，仍保留“未取得稳定指针快照以直证旧缓存盒包含新盒时不重建候选表”的实机边界。

## 10. 与社区 Wiki 的逐条核对

| Wiki 表述 | 本版本核对 | 证据 |
| --- | --- | --- |
| 三类方块 `slime=1.0`、`bed=0.75`、`shelf_mushroom=0.75` | 静态 `getBounciness` 一致；`straw_bed=0.0` 是阴性对照 | `[常量]` + `[实测]`（Round 2 group C） |
| 顶面下落 `|Vy| >= 0.08` 才弹 | 常量为 `0x3DA3D71A = 0.080000117f`，且要求 `Dy < 0`、非 Sneaking | `[常量]` + `[代码]` |
| Phase 2 为 `b·|V_hit| + g(1-t)` | 实测排除：Slime 首相位静态 `b·|req| + dv` 模型 0 ULP，Wiki 模型约 400 万 ULP；`b` 只乘 `-Dy` | `[代码]` + `[实测]` `r02-026` |
| Phase 4 在 air drag 后取 `max(V_jump, V_y)` | 最终值成立：`max` 的末次系统执行在 drag 之后，低反弹同拍跳跃精确为 `0.42f` 且未乘 `0.98`；高反弹保持同拍 baseline。Round 2 的“max 在 drag 前”已勘误 | `[代码]` §4.4 + `[实测]` §9.1 |
| 收集盒只写 Y 向扩张 | X/Z 还会按请求位移符号单向外扩，后续 union 保留 | `[代码]` §6.2 |
| 与扩张盒相交的方块入候选 | 普通实心块路径要求三轴**严格正重叠**，仅接触面/边不够 | `[代码]` §7 |
| 推论 1：`h < 0.4` 的覆盖块被跳过，`h >= 0.4` 会抢占 | 与 resolver 的 `centerY <= footY - 0.2` 判据一致；阳光传感器 `h=0.375` 正例需要足够落差且延迟按 `-X`（避免自动上台阶） | `[代码]` + `[实测]` §9.3 |
| 推论 3：整块收缩 `0.3`、上半砖收缩 `0.6` | 实测成立：真孤立边界 `401.299`、邻接整格 `401.000`、邻接上半砖 `400.700` | `[实测]` §9.4 |
| 贴墙 Glitch `[Needs verification.]` | 真装置复现：静止不弹、持续 `-X` 弹；附魔台/讲台/箱子/阳光传感器正例、下半砖/整格负例；阈值 `0.001`；候选 count/requested 与 `b=1` 速度拟合 | `[代码]` §7 + `[实测]` §9.3 |

## 11. 可复用 artifact

全部位于 gitignored `out/`：

- `out/bouncy-static-gravity-correction-142E0BE70.txt`
- `out/bouncy-static-gravity-pass-142DE36A0.txt`
- `out/bouncy-static-gravity-caller-142E0C510.txt`
- `out/bouncy-static-gravity-request-148B6D660.txt`
- `out/bouncy-static-gravity-remove-worker-142E0CF70.txt`
- `out/bouncy-static-gravity-normal-worker-142E0DA20.txt`
- `out/bouncy-static-friction-142DF22C0.txt`
- `out/bouncy-static-friction-142DF3C60.txt`
- `out/bouncy-static-sneak-worker-14B190950.txt`
- `out/bouncy-static-bounce-view-148B6AB80.txt`
- `out/bouncy-static-148B6BD50.txt`
- `out/bouncy-static-compute-rest-148B69440.txt`
- `out/bouncy-static-148B69440-full.txt`
- `out/bouncy-static-finalize-move-1463B39A0.txt`
- `out/bouncy-static-gather-1431C3049.txt`
- `out/bouncy-static-gather-1431C324A-cache.txt`
- `out/bouncy-static-gather-cache-update-1431C36EA.txt`
- `out/bouncy-static-resolver-141E144A0.txt`
- `out/bouncy-r2-consumer/`（消费者、修正、跳跃与属性读取）
- `out/bouncy-r2-schedule/`（E14 注册序与 data-flow addendum）
- `out/bouncy-r2-glitch/`（BlockSource fetch 与严格重叠链）
- `out/bouncy-r2-zero-writer/`（`ResetVerticalVelocity` 清零写者）

Round 3 正式入账探针在公开账本 `skills/bedrock-re/findings/1.26.51.01/cases/bouncy-ness-12651/probes/`：
`r03-142`（`r03-d.py`，真孤立/整格/上半砖边界 + 移动雪 + 连续反弹）、
`r03-147`（`r03-a.py`，真贴墙 + 覆盖矩阵 + 阈值）、
`r03-148`（`r03-b.py`，同拍跳跃逐拍 + 入口 hook 调用序）。

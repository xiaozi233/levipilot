# 服务端权威移动校验、纠偏阈值与客户端 Rewind（1.26.51.01）

> 版本：`Minecraft.Windows.exe` `1.26.51.01`（LeviLamina `26.51.7`，`image_base = 0x140000000`）。
> 证据约定：`[代码]` 反汇编/调用链；`[常量]` `.rdata` 浮点、组件 ID、结构布局；`[实测]` LeviPilot 逐 tick 录制、ECS/内存回读与封包 tap；`[推断]` 由直接证据补出的推导。
> 复现脚本：[`verify_movement_rewind.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/movement-rewind-12651/probes/verify_movement_rewind.py)。原始数据落盘于 gitignored `out/movement-rewind-1.26.51.01.json`。角色名见 [`docs/roles/1.26.51.01.json`](../roles/1.26.51.01.json)。
> 口径：本文的“距离平方”一律指 `|packet.mPos − 服务端 mPos|²`；“阈值”指 `ReplayStateConfigThresholds` 的三个字段，它们在代码里都和**距离平方**比较，只有 `mPositionPersuasion` 另外以**距离**参与计算。

---

## 0. 结论摘要

1. **单机也走服务端权威移动**（`[实测]`）：集成服务端与客户端两个 registry 里的 `PlayerMovementSettings`、以及服务端玩家身上的 `ServerCorrectionPolicy` 都是 `Mode=Threshold(2)`、`PositionThreshold=0.5`、`PositionAcceptance=2.5e-5`、`PositionPersuasion=0.005`、最小/最大纠偏延迟 `5/10`、`HistorySize=40`（§3.1）。阈值只在服务端用；客户端只拿同一份配置建历史窗口。
2. **三档数值的实测含义**（`[实测]`，与 §1.1 的代码逐条对上）：
   - 两端位置差的平方 < `2.5e-5`（距离 < `0.005` 格，严格小于）：服务端一拍回到客户端位置；
   - 距离平方 ≤ `0.5`（距离 ≤ `0.70711` 格）且没对齐：服务端每拍朝客户端挪一步 `sₙ = (0.005/0.454)·(1 − 0.546ⁿ)`（实测 `0.00501, 0.00774, 0.00923, …, 0.0110`），10 拍合计 `0.097` 格；10 拍内对齐（偏移 ≲ `0.05` 格）就静默，否则第 10 拍后强制纠偏；
   - 距离平方 > `0.5`：下一拍纠偏。临界点实测落在 `d=0.7036`（平方 `0.4951`，延迟 11 拍）与 `d=0.7106`（平方 `0.5050`，延迟 1 拍）之间，与 `√0.5` 一致；`4.0` 与 `16.0` 对纠偏包没有特殊含义（§3.3）。
3. **正常移动零纠偏**（`[实测]`）：站立时每拍一个 `PlayerAuthInputPacket(144)`、`CorrectPlayerMovePredictionPacket(161)` 为 0；行走与疾跑跳期间客户端与服务端位置逐 tick 相等（36 行最大差 `0.0`）（§3.2）。
4. **拉回表现**（`[实测]` + §2.2）：161 到达后客户端 1 拍内落到包里的 `mPos + mPosDelta`，再按地面阻力 `0.546` 滑行；行走中被横推 1.5 格时下一拍回到服务端路径，前进键保持、此后两端差为 0（§3.4）。
5. **派发单里的两个起手判断需要更正**（`[代码]`）：`0x142898270`（含 `'3 ReplayState packet pos'` / `'3 ReplayState acceptPos'`）是**服务端**的 `IReplayStatePolicy::shouldCorrectMovement`，不是客户端收包入口；客户端处理 `CorrectPlayerMovePredictionPacket` 的入口是 `ClientNetworkHandler::handle`（`0x14131AB90`，尾跳 `0x144359100`）。`0x14291DFC0` 里的 `16.0f` 是传给 `ServerActiveCameraComponent` 设置器的参数，不是位置接受判定（§1.5）。
6. **服务端判定全部在 `ServerCorrectionPolicy::shouldCorrectMovement`（`0x142898270`）**：比较的是客户端 `PlayerAuthInputPacket.mPos` 与服务端玩家 `StateVectorComponent.mPos` 的距离平方，依次看 `Mode`、最小纠偏延迟、`mDivergenceCounter` 是否到 `MaxCorrectionDelay`、`mPositionThreshold`、`mPositionAcceptance`、`mPositionPersuasion`，输出 `None` / `AcceptClient` / `CorrectClient`（§1.1）。只有 `CorrectClient` 才发 `CorrectPlayerMovePredictionPacket (161)`。
7. **“静默接受”有两种**：距离平方 < `mPositionAcceptance` 时服务端直接采用客户端坐标；介于两者之间且非 strict 时，服务端只朝客户端挪 `min(距离, mPositionPersuasion)` 格并把 `mDivergenceCounter` 加一，连续到 `mMaxCorrectionDelay` 次后强制纠偏（§1.1）。
8. **客户端历史窗口**：`ActorHistory` 最多保留 `HistorySize` 帧快照（`HistorySize==0` 时只有 1 帧，上限 1000；单机实测 40 帧已满），每帧是一个快照实体加当时的输入（§2.1）。收到 161 时先过 `tryGetReplayStateComponentForCorrection`：`tick==0` 或 `tick < mOldestFrame` 的纠偏**不走回滚**（§2.2）。
9. **重模拟的驱动循环**（Round 2，`[代码]`，§2.6）：`LocalPlayerRewindSystem` 的体 `0x1461BBC70` 对每个 {`ActorOwnerComponent`, `ReplayStateComponent`} 实体调 `0x1433DD810`。后者在 `mPendingCorrections & 1` 置位时，从窗口里**最老的带 `mIsCorrection` 的快照**起，在一张新建的临时实体上逐帧「纠偏对象 `advanceFrame` → 输入 `preApplyInput` → `EntitySystems::tickMovementCorrectionReplay(registry)`（`0x1463B0F30`，只跑 `UsedInClientMovementCorrections` 类别的系统）→ `postApplyInput`」，一直循环到窗口最新一帧；结束后经 `Actor` 虚表槽 123（`0x141A1FE50`）把 20 个组件写回活实体。**单帧最多重模拟的 tick 数 = 从标记帧到窗口末尾的帧数，上限就是 `mHistoryWindow`（单机 40），没有别的硬上限**；循环里每帧只多带一个 `ActorMovementTickNeededComponent` 的临时实体，不碰活玩家，也不发 144。
10. **默认值的真正构造点是 `Level::Level`**（Round 2，`[代码]` `[常量]`，§1.4）：`0x14114E0C0` 在 `0x141158F36..0x141159198` 用 `.rdata` 常量 `0x14E7A7900`（`{0.85f, 0.5f, 2.5e-5f, 0.005f}`）、`Mode=2`、延迟 `5/10`、历史 `40`、`Greedy`、pick range `1.5f` 组出 64 字节的 `PlayerMovementSettings` 并作为 registry 的 context 组件登记；三个 strict 位读功能开关 `StrictMovement/StrictDismount/StrictEntityInteractions`（`FeatureOptionID 55/56/57`），`ServerAuthBlockBreaking = 开关 42 && 开关 34`。集成服务端与专服走的是同一个基类构造函数。
11. **传送接受分支的写入点**（Round 2，`[代码]`，§1.6）：`mAcceptClientPosIfWithinDistanceSq` 唯一已知置位写入是**下船路径** `0x148B4F736`（值 `225.0f = 15²`）；`notifyOfExternalCorrection` 的调用者是 `0x142EAFC10`（带 cause 白名单 `{1,2,8,24,27}`）。Round 1 的客户端平移「一拍接受」**仍未唯一归因**，但已排除策略的三条分支，剩下与现象逐条吻合的只有传送接受分支或一条尚未读到的位置采用路径（§1.6、§5）。

---

## 1. 服务端：校验、阈值与发包（`[代码]` `[常量]`）

### 1.1 判定函数 `ServerCorrectionPolicy::shouldCorrectMovement`

`0x142898270..0x14289882A`，vtable `0x14E83A290` 的 slot 2（slot 1 `isReplayNeeded`=`0x140076C20` 恒回 false，slot 3 `notifyOfExternalCorrection`=`0x142898830` 写 `mLastExternalCorrection` 并置 engaged）。签名对应 SDK：

```cpp
MovementCorrection shouldCorrectMovement(
    EntityContext& entity, PlayerAuthInputPacket const& packet, uint64 frame, uchar counter, bool isStrictMovement);
```

`this` 的布局（构造函数 `0x142890A80` 写 vtable、清 `+8`、清 `+0x18`、拷 20 字节 `ReplayStateConfig` 到 `+0x20`）：

| 偏移 | 字段 | 来源 |
| --- | --- | --- |
| `+0x08` | `mLastCorrection` | `[代码]` |
| `+0x10` / `+0x18` | `mLastExternalCorrection` 值 / engaged | `[代码]` |
| `+0x20` | `mSupportedThresholds.mPositionThreshold` | SDK `ReplayStateConfigThresholds` |
| `+0x24` | `…mPositionAcceptance` | 同上 |
| `+0x28` | `…mPositionPersuasion` | 同上 |
| `+0x2C` | `mMode`（Off=0 / Always=1 / Threshold=2） | SDK `ReplayStateMode` |
| `+0x2D` / `+0x2E` | `mMinCorrectionDelay` / `mMaxCorrectionDelay`（u8） | SDK |
| `+0x30` | `mHistorySize`（u16） | SDK |

控制流（反编译逐分支核对，常量 `1e-7` 在 `0x14E82C178`）：

```cpp
serverPos = entity.try_get<StateVectorComponent>();   rot = entity.try_get<ActorRotationComponent>();
if (!serverPos || !rot) return None;
if (mConfig.mMode == Off) return None;
if (frame - mLastCorrection <= mConfig.mMinCorrectionDelay) return None;      // 无符号 u64 与 u8 比较
d = packet.mPos - serverPos->mPos;  distSq = |d|²;                            // packet+0x38..0x40
inVehicle = packet.mInputData & (1 << 45);                                     // IsInClientPredictedVehicle，packet+0x88
if (inVehicle) { packetYaw = wrap(packet.mRot.y); serverYaw = wrap(rot->mRotation.y); }   // fmodf(x+180,360) 折回 [-180,180)
if (distSq <= 1e-7 || counter < mConfig.mMaxCorrectionDelay) {
    if (distSq <= mConfig.mSupportedThresholds.mPositionThreshold) {
        T = mConfig.mSupportedThresholds.mPositionThreshold;
        bool yawOk = !inVehicle
            || (packetYaw 与 serverYaw 都落在 ±180 的回绕带内)       // 对 y 同时有 T-180 > y || y > 180-T，即 |y| > 180-T
            || T > |packetYaw - serverYaw|;                            // 阈值（距离平方）在这里被直接当角度用
        if (yawOk) {
            if (mLastExternalCorrection && frame - *mLastExternalCorrection < 21) return None;
            if (mConfig.mSupportedThresholds.mPositionAcceptance > distSq)
                return AcceptClient(packet.mPos, 0);                          // '3 ReplayState packet pos' (counter 清零)
            if (!isStrictMovement) {
                if (distSq <= 1e-7) return None;
                P = mConfig.mSupportedThresholds.mPositionPersuasion;
                if (P > 0) { len = sqrt(distSq); s = min(len, P) / len;
                    return AcceptClient(serverPos->mPos + d * s, counter + 1); } // '3 ReplayState acceptPos'
                return None;
            }
        }
    }
}
mLastCorrection = frame;
return CorrectClient;
```

决策表（按代码顺序，命中即返回）：

| # | 条件 | 结果 | 服务端随后 |
| --- | --- | --- | --- |
| 1 | `Mode == Off` | `None` | 不处理 |
| 2 | `frame − mLastCorrection <= MinCorrectionDelay` | `None` | 刚纠偏过，冷却 |
| 3 | `distSq > 1e-7` 且 `counter >= MaxCorrectionDelay` | `CorrectClient` | 发 161 |
| 4 | `distSq <= PositionThreshold` 且（非载具或朝向检查通过）且 21 拍内没有外部纠偏 且 `PositionAcceptance > distSq` | `AcceptClient(packet.mPos, 0)` | `mPosDelta += packet.mPos − mPos`，`mDivergenceCounter` 清零，静默 |
| 5 | 同上但超出 Acceptance，`!strict`，`distSq > 1e-7`，`Persuasion > 0` | `AcceptClient(serverPos + d·min(√distSq, P)/√distSq, counter+1)` | 同上，但只挪 `min(距离, P)` 格 |
| 6 | 同上但 `distSq <= 1e-7`，或 `Persuasion <= 0` | `None` | 不处理 |
| 7 | 其余（超出 Threshold、载具朝向差过大、strict 模式落到这里） | `CorrectClient` | 发 161，记 `mLastCorrection` |

- 三档阈值都和**距离平方**比较；只有 `Persuasion` 作为**长度**参与 `min`，所以它的单位是格。
- 表 4/5 的“接受”写在服务端玩家的 `mPosDelta` 上（§1.3），经过后续运动阶段才落位，受碰撞约束。
- `counter` 就是 `ReplayStateComponent.mDivergenceCounter`，只在表 5 递增；一旦到达 `MaxCorrectionDelay`，下一拍只要有偏差就走表 3 强制纠偏。表 4 命中接受圈（`0x142898755`）、`mForceCorrection` 路径与传送接受分支均会把它清零（§1.3）。

### 1.2 注册与 worker

- 名字串 `'TickServerPlayerMovementCorrection'`（`0x14EC21EFD`）的唯一引用在 `0x1467FBD3A`（注册函数 `0x1467F0940..0x146801DE8`）：写 vtable `0x14EA34B60`，模式字节 `6`（`mNormalTick=0, mSingleTick=1`，即只被玩家 tick 流程显式驱动）`[代码]`。
- slot[6] `0x148B4A1D0`：视图 {`ServerPlayerCurrentMovementComponent`(0xAF78DFA4), `UserEntityIdentifierComponent`(0x0B845379), `ServerPlayerMovementComponent`(0x70CA8F01), `StateVectorComponent`(0x1B5D5238)} 加 `PassengerComponent`(0x98E40C0E) 访问器，逐实体调 worker `0x148B49880..0x148B49F47` `[代码]`。

### 1.3 worker `0x148B49880`

1. **找回滚实体**（`0x148B2DDE0`）：玩家有 `PassengerComponent` 时取其载具，否则取玩家自己；在 {`ActorRotationComponent`, `ActorOwnerComponent`, `ReplayStateComponent`, `StateVectorComponent`} 视图里取该实体的组件 `[代码]`。
2. **传送接受分支**：`ServerPlayerMovementComponent.mAcceptClientPosIfWithinDistanceSq` 有值且 `>= |玩家 StateVectorComponent.mPos − packet.mPos|²` 时，直接调 `0x149021980` 改服务端实体位置、把 `DepenetrationComponent(0x256B41F6)+0x28` 三个分量抬到至少 `{0, 0.05, 0}` 并置 `+0x34`，再把 `mDivergenceCounter` 清零 `[代码]`。该 optional 的写入点见 §1.6（Round 2）。
3. `mForceCorrection==1`：`mDivergenceCounter=0` 并直接走发包 `[代码]`。
4. 否则调 `shouldCorrectMovement(entity, packet, mCurrentTick, mDivergenceCounter, strict)`，其中 `strict` 取自 `mPolicy->vtable[3]`（`IPlayerTickPolicy::isStrictMovement`），无策略时为 false。`AcceptClient`：`mPosDelta += mAcceptPosition − mPos`（`StateVectorComponent+0x18/+0x1C/+0x20`）；`CorrectClient`：发包；`None`：不动 `[代码]`。
5. **组包**（`0x148B49B54..0x148B49DEF`）`[代码]` `[常量]`：栈上 `CorrectPlayerMovePredictionPacket`（vtable `0x14E897660`，`getId`=`0x143901AB0` 回 161，`getMaxSize`=`0x140C44940` 回 `0xA00000`），载荷在对象 `+0x30`：

   | 字段 | 来源 |
   | --- | --- |
   | `mPos` / `mPosDelta` | **玩家**的 `StateVectorComponent.mPos` / `mPosDelta` |
   | `mVehicleRotation` | 回滚实体（载具）的 `ActorRotationComponent`；`Player` 型为 `(0,0)` |
   | `mVehicleAngularVelocity` | 回滚实体的 `BoatMovementComponent(0x9671BA31)+8`（存在时） |
   | `mTick` | `ReplayStateComponent.mCurrentTick`（服务端玩家 tick 计数） |
   | `mOnGround` | 回滚实体有 `OnGroundFlagComponent(0xC29078A0)` |
   | `mPredictionType` | 回滚实体的 `ActorOwnerComponent` 目标有 `PlayerComponent(0xF95D258F)` 为 `Player(0)`，否则 `Vehicle(1)` |

   经 `actor->vtable[0xA40/8]` 取对象再虚调用发给玩家。
6. **线上顺序**（`CorrectPlayerMovePredictionPacket::writeWithSerializationMode` 的 legacy 分支，`0x143901AE0..0x143901D11`；序列化模式为 3/4/5 时改走 cereal JSON 分支 `0x1439F2920`）`[代码]`：`mPredictionType`(u8) → `mPos`(3×f32) → `mPosDelta`(3×f32) → `mVehicleRotation`(2×f32) → “有角速度”(u8，为 1 时跟 f32) → `mOnGround`(u8) → `mTick`(uvarint64)。实机抓到的 37 字节与此一致（§3.3）。
7. 末尾清 `mForceCorrection` 与 `mAcceptClientPosIfWithinDistanceSq`。

### 1.4 设置来源与默认值

- `PlayerMovementSettings`（64 B，SDK 布局：`ActionDirectionThreshold`、`ReplayStateConfig mReplay`、`PlayerTickConfig`、`ServerAuthBlockBreaking`、`mServerPlayerPickRangeScalar`）是**每个 `EntityRegistry` 的 context 组件**，键为类型哈希 `0xB1D5C787`（静态类型记录 `0x151D44E40`）。`PlayerMovementSettingsManager` 挂在 `Level+0x660`，`ILevel::getPlayerMovementSettings`（slot 304，`0x14117FC20`）转 `0x1434E74B0`：条目存在返回其数据指针，否则返回 `PlayerMovementSettings::INVALID()`（`0x14E82C190`）`[代码]` `[常量]`。
- `INVALID()` 的 64 字节：三档阈值、`Mode`、两个延迟、`HistorySize` 全为 0（即 `Mode=Off`），`MaxBatchedTicks=MaxCreditTicks=UINT64_MAX`，三个 strict 位与 `ServerAuthBlockBreaking` 为 false，pick range 0。
- 策略与历史窗口由 `0x1467EB5C0` 从**当前实体所在 registry** 的这条设置建立：`settings+4` 即 `mReplay`，服务端走 `0x142890A80`、客户端走 `0x142890A10`。`ReplayStateComponent` 在 `0x1495EECA0` 构造，历史窗口 = `HistorySize==0 ? 1 : min(HistorySize + (HistorySize==0), 1000)`（`cmp ax,1 / adc eax,0 / cmp ecx,0x3E8 / cmovb`）`[代码]`。
- **默认值的构造点（Round 2，`[代码]` `[常量]`）**：`Level::Level`（`0x14114E0C0..0x14115B1A9`，`0x14114E14A` 写 vtable `0x14E7A7AA0`）在 `0x141158F36..0x141159198` 组出同一组 64 字节并作为**本 level 的 registry 的 context 组件**登记（键 `0xB1D5C787`，条目类型 `0xB212EF87`，条目已存在且带数据时走 `0x14115931E` 覆盖）：

  | 字段 | 构造处的来源 |
  | --- | --- |
  | `ActionDirectionThreshold` / `mPositionThreshold` / `mPositionAcceptance` / `mPositionPersuasion` | `.rdata` 常量 `0x14E7A7900`（`movaps` 一次写 16 字节：`0.85f` / `0.5f` / `2.5e-5f` / `0.005f`） |
  | `mMode` / `mMinCorrectionDelay` / `mMaxCorrectionDelay` | `word 0x0502` → `Threshold(2)` / `5` / `10`（`0x141159126`、`0x14115912D`） |
  | `mHistorySize` | `word 0x28` → `40` |
  | `mPolicy` / `MaxBatchedTicks` / `MaxCreditTicks` | `Greedy(0)` / `UINT64_MAX` / `UINT64_MAX`（`pcmpeqd`） |
  | `mIsStrictMovement` / `…Dismount` / `…EntityInteractions` | `0x142648130` / `0x142648250` / `0x142648370` = 功能开关 `FeatureOptionID 55 / 56 / 57` |
  | `ServerAuthBlockBreaking` | `0x142648490` = 开关 `42 (ServerAuthBlockBreaking)` **且** 开关 `34 (EnableItemStackNetManager)` |
  | `mServerPlayerPickRangeScalar` | `1.5f` |

  这与 §3.1 的运行期取值逐字段相同。四个开关读取函数都在 `FeatureToggles` 的 0x98 字节项表里按 `FeatureOptionID` 线性查找再取叶子值（`[代码]`），本机单机下三个 strict 位为 false、42 与 34 都为 true（`[实测]` §3.1）。**集成服务端与专服/联机服务端走的是同一个基类构造函数**，所以静态默认值相同；专服的差异只能来自之后的覆写（下一条）。
- **可配置入口**：`ILevel::setPlayerMovementSettings(PlayerMovementSettings const&)`（slot 305，`0x14117FC30`）→ `0x1434E7630(level->[0x660], &settings)`，即 `PlayerMovementSettingsManager` 的写入；只有虚调用者，具体调用者未逐一展开。客户端一侧只从 `StartGamePacketPayload.mMovementSettings`（`SyncedPlayerMovementSettings`，cereal 字段名 `Rewind History Size`）拿历史长度与 `ServerAuthBlockBreaking`，阈值仍在服务端。
- **同值的第二条构造路径不生效**：`sub_140984950`（类 `0x14E77A130` 的 vtable 槽 8，`0x140981C90` 构造；读 `LevelData`）在 `0x140985ACE..0x140985B54` 也组出同一组 64 字节（同样的立即数、同样的四个开关读取），但该栈对象 `rbp+0x5E8` 在 `0x140985B5E` 之后**再无引用**（`[代码]`：其后只引用 `rbp+0x5A8/0x5E8` 以外的槽），是未被消费的构造。

### 1.5 对旧记录的更正

| 旧说法 | 现结论 | 依据 |
| --- | --- | --- |
| `docs/notes/speed-limit-12651.md` §4：`0x14291DFC0` 是“服务端位置接受函数”，`16.0f` 是 `mAcceptClientPosIfWithinDistanceSq` 的兜底 | `0x14291DFC0` 取到 `ServerPlayerMovementComponent` 后，在 `[rsi+0xDB4]==0` 且无组件或 `mServerHasMovementAuthority` 为空时把 `16.0f`（非空或 `[rsi+0xDB4]!=0` 时为 `0.0f`）作为第三参传给 `this->vtable[246]`，第二参是 `get_or_emplace<ServerActiveCameraComponent(0x698462CE)>` 的条目；与位置接受无关。`mAcceptClientPosIfWithinDistanceSq` 的真实消费者是 §1.3 第 2 步，写入点见 §1.6 | `[代码]` 反编译 `0x14291DFC0..0x14291E30F` |

### 1.6 传送接受与外部纠偏（Round 2，`[代码]`）

**`mAcceptClientPosIfWithinDistanceSq` 的写入点。** `ServerPlayerMovementComponent`（72 B）里它是 `+0x08` 的 `float` 与 `+0x0C` 的 engaged 字节；`+0x10` 是 `mPlayerTickCredits`，`+0x18` 是 `IPlayerTickPolicy*`。

- 唯一已知的置位写入在 `sub_148B4F500`（`0x148B4F500..0x148B4F7E9`）：`0x148B4F736` 写 `0x43610000 = 225.0f`（`15²`），`0x148B4F73E` 置 engaged。它的调用者是某服务端系统的逐实体函数 `0x148B4FF90`（vtable `0x14EA34C70` 槽 12；视图 `{未命名组件 0xCC68CD1C, ActorOwnerComponent, ActorMovementTickNeededComponent}`，游标构造 `0x148B4F7F0`）。触发条件逐条是：实体有 `PassengerComponent`；未命名组件的 `+0x30 == 3`；`Actor::getVehicle`（`0x1419F2FC0`，读 `PassengerComponent`）的 `RuntimeIDComponent`（`0x1419F2DD0`）等于该组件的 `+0x38`；`Actor+0x269` 字节为 0。随后调 `0x141A01360(actor, 1, 0, 0, 0)`（内部取 `StopRidingRequestComponent`，即发起下船），若载具实体没有 `DoesServerAuthOnlyDismountFlagComponent`（context 组件 `0xA6E0605F`）且玩家的 `mPolicy == 0 || mPolicy->vtable[4](…) == 0`，就把玩家的 `mAcceptClientPosIfWithinDistanceSq` 设为 `225.0f`。即这是一个**下船接受半径**，不是传送半径。
- 清零只有两处：worker 末尾 `0x148B49F1F` 与 `0x142911BBC`。
- 搜索边界：(1) `--ecs-hash 0x70CA8F01` 的 49 处 `.text` 引用所在函数全部反汇编，对 `+0x0C` 的写入只有上面两处清零；(2) 全 `.text` 扫描「`movss/[reg+8]` 紧跟 `mov byte [reg+0xC], 1`」的 `optional<float>` 存储模式共 102 处，服务端玩家代码域（`0x1428xxxxx`–`0x142Axxxxx`、`0x148B4xxxx`）只有这一处。**未发现其它置位写入**，但经指针参数间接写入的函数不在扫描范围内。

**`notifyOfExternalCorrection` 的调用者。** 调用点 `0x142EAFE1E`，在 `sub_142EAFC10(…, a3 = &cause, a4 = &EntityContext)`：先按 cause 白名单过滤（`cause − 1` 落在位图 `75497603` 的第 0/1/7/23/26 位，即 `cause ∈ {1, 2, 8, 24, 27}`；`cause 33` 另受 `qword_151DBF508 != 0` 控制），通过后取实体的 `ReplayStateComponent`，`policy->vtable[3](policy, replay->mCurrentTick)`。它的上游是 Actor 侧的两个传送类函数（名字未定）：`0x141A25D10`（`0x141A26245` 传 cause `v34`；`0x141A265E5` 在 `Actor+0x8A == 1` 且 `Level::vtable[317]() == 0` 时）与 `0x141A27A70`（`0x141A27CAC`；cause 12 直接跳过）。服务端策略实现 `0x142898830` 记下 `mLastExternalCorrection`，使之后 21 帧内 `shouldCorrectMovement` 在阈值内回 `None`（§1.1）；客户端策略是空函数 `0x140076BC0`。
- 搜索边界：在引用 `ReplayStateComponent` 哈希 `0x9FC78512` 的全部 116 个函数（152 处命中）里扫「`mov r,[vt]` 紧跟 `mov r,[r+0x18]`，随后经 CFG 跳板 `0x14F0FBAA8` 调用」的槽 3 调用模式，只有这一处。拿到 `IReplayStatePolicy*` 作参数、因而自身不引用该哈希的调用者不在扫描内。（`pe_map.py --ecs-hash` 默认最多列 64 处命中且不提示截断，要显式 `--limit`；上面 `0x70CA8F01` 的 49 处小于 64，列表完整。）

**Round 1 §3.5「一拍接受」的归因：未唯一归因，以下是实锤排除链。** 现象：客户端平移 `d = 0.05` 后，服务端在下一 recorded tick 精确等于客户端位置 `177.550003`，`mDivergenceCounter` 不增，无 161。

| 分支 | 结论 | 依据 |
| --- | --- | --- |
| `CorrectClient` | 排除 | 没有纠偏包 |
| 劝服（表 5） | 排除 | 每步最多 `0.005` 格且计数 `+1`；实测一拍到位、计数不增 |
| 接受圈（表 4） | 排除 | `d² = 2.5e-3 ≫ 2.5e-5` |
| `None` | 排除 | 服务端位置确实动了 |
| 传送接受分支 | **与现象逐条吻合，但不能证实** | 它正是「把服务端实体直接放到包位置并把计数清零」（`0x149021980`）；可是唯一的已知置位写入是下船路径，玩家当时没有骑乘，服务端平移会话的逐 tick watch 里它从未置位；客户端平移会话没有 watch 它，既不能证实也不能排除 |
| 服务端模拟里的其它位置采用路径 | 未定位 | 144 的服务端处理器落在 `0x147F83EC0`（188 KB），未反编译；`ServerPlayerCurrentMovementComponent` 的 48 个引用函数里只读了视图描述与下船系统 |

---

## 2. 客户端：历史缓冲、收包判定与 Rewind（`[代码]` `[常量]`）

### 2.1 历史缓冲 `ActorHistory`

- `ReplayStateComponent`（32 B）：`mForceCorrection`、`mShouldReportNextCorrectionTelemetry`、`mIsCorrectionTelemetryEnabled`、`mDivergenceCounter`（各 1 B），`mHistory`（`+0x08`），`mPolicy`（`+0x10`），`mCurrentTick`（`+0x18`）。服务端放 `ServerCorrectionPolicy`（56 B），客户端放 `ClientReplayStatePolicy`（40 B：`optional<DimensionType> mLastDimension` + 同一份 `ReplayStateConfig`）。
- `ActorHistory`（96 B，构造 `0x142BBBFC0`）：`mHistoryWindow`(`+0`)、`std::deque<Snapshot> mSnapshots`(`+0x08`，proxy/map/mapsize/off/size)、`mOldestFrame`(`+0x30`)、`mPendingCorrections`(`+0x38`)、`mQueuedCorrection`(`+0x40`)、`mNextInput`(`+0x58`)。`Snapshot`（72 B）= `OwnerPtr<EntityContext> mSnapshotState`、`vector<shared_ptr<IMovementCorrection>> mCorrections`(`+0x20`)、`unique_ptr<IReplayableActorInput> mCapturedInput`(`+0x38`)、`bool mIsCorrection`(`+0x40`)。
- `ActorHistory::addFrame`（`0x142BBC060`）：空历史先置 `mOldestFrame=frame`；取走 `mNextInput`（缺则新建 `ReplayableActorInput`），把 `mQueuedCorrection` 并入新快照，建快照实体后 `push_back`；随后从**队首**丢弃直到 `size <= mHistoryWindow`（每丢一帧 `mOldestFrame+1`）；若最新帧不等于当前 `frame`，再从队尾丢到只剩一帧并把 `mOldestFrame` 置为 `frame`。
- 每拍驱动 `0x1461AC8A0`（`ClientRewind::_advanceRewindFrameSystem`，由 `ClientPlayerRewindSystem` 逐实体调用，§2.6）：`replay.mCurrentTick = *actor->vtable[79](actor)`，调 `addFrame`，再把活实体的一个 100 B 组件和 registry 级外部数据经最新快照 `mCapturedInput` 的虚函数（槽 22 / 槽 5）capture 进去。
- 快照里跟踪的组件清单来自 SDK `History::ComponentBits`（17 项）：`MoveInputComponent`、`ReplayStateTrackerComponent`、`ActorRotationComponent`、`RewindCollisionShapesComponent`、`BuoyancyComponent`、`VehicleInputIntentComponent`、`MovementInterpolatorComponent` 等 `[常量]`。

### 2.2 收包处理

1. `ClientNetworkHandler::handle(NetworkIdentifier const&, CorrectPlayerMovePredictionPacket const&)`（`0x14131AB90`，ClientNetworkHandler vtable `0x14E7AF028` 的槽 `0x14E7AF340`）：要求 `mLevel` 有效且 `!ILevel::getTearingDown()`（slot 352 = `0x14117D960`，读 `Level+0x298`），取本地玩家后尾跳 `0x144359100`。
   `NetEventCallback.h` 的虚函数声明序**不是** vtable 序：按声明数出的第 262 号槽是另一个处理器（`0x141339E20`，按 id 取实体并投递能力包），本槽是由 `0x144359100` 的尾跳 thunk 反查得到的。
2. `0x144359100`（对应 `ClientPlayerRewindListener::_onCorrectPlayerMovePredictionPacket`）：`_getRewindableActor`（`0x144358DD0`，`PredictionType::Vehicle` 取所乘载具，否则取玩家）→ `tryGetReplayStateComponentForCorrection`（`0x144358CD0`）→ 新建 64 B correction（vtable `0x14E8CC9B0`，字段 mPos/mPosDelta/mVehicleRotation/mVehicleAngularVelocity/mTick/mOnGround/mPredictionType）→ `_applyCorrectionToTick`（`0x144358B40`）。
3. **客户端自己的过滤**（`0x144358CD0`）：`tick==0` 回空；实体没有 `ReplayStateComponent` 或 `mHistory` 为空回空；`mHistory->mOldestFrame > tick` 回空。回空表示**不走回滚**，处理器直接返回，不做硬传送。
4. `ReplayStateComponent::applyFrameCorrection(actor, correction, frame)`（`0x142890810`）：`frame` 先夹到 `mOldestFrame`；`frame − oldest` 在快照范围内时——`frame >= mCurrentTick` 回 `CorrectedWithoutRewind(2)` 并以 `addInput=1` 调 `_applyCorrection`；否则 `_applyCorrection` 后问 `mPolicy->isReplayNeeded(result)`，为真则把 `snapshot[frame − oldest + 1].mIsCorrection` 置 1 并回 `CorrectedWithRewind(1)`。不在范围内回 2 并以 `addInput=0` 调 `_applyCorrection`。
5. `_applyCorrectionToTick`：结果不是 `CorrectedWithRewind` 时，经 `(*(*(actor+0x1D8)))->vtable[195]()`（`ILevel` 槽 195 = `0x141179040`，返回 `[Level+0x2B0]->[+0x10]` 的对象）投递一个任务。任务是一个 `std::function` 风格对象：vtable `0x14E861BD0`，`_Do_call` = `0x1430046C0`（`[代码]`，Round 2）——它把捕获的 `{fn = [this+8], &[this+0x10], [this+0x18], [this+0x20]}` 还原成 `fn(arg, actor, ctxOrFrame, result)` 的尾调用；`fn` 是 `0x1403A2320`：`obj = *arg; obj->vtable[17](arg, actor, ctxOrFrame, result)`。`_applyCorrectionToTick` 传的是 `(actor, tick, result = 2)`；§2.6 的重模拟结束后传的是 `(actor, 回滚起始帧, result = 1)`。入队函数 `0x1425CC540` 把 64 字节任务追加到该对象的向量里。`obj` 的具体类型与 `vtable[17]` 的函数名未定（§5）；从 `mShouldReportNextCorrectionTelemetry` 在重模拟后被置 1、任务跑完变 0 看（§3.1 `[实测]`），它是纠偏遥测的上报。
6. `_applyCorrection`（`0x142890390`）：在 `frame+1` 的快照实体（没有则用活实体）上调 `correction->getAdvanceFrameResult`，再调 `advanceLiveFrame(actor, frame)`；`addInput` 且结果非 `NoChange` 时把 correction 挂到 `frame+1` 快照（`addCorrectionToFrame`=`0x142BBCD70`，同时 `mPendingCorrections |= 类型位`）或 `mQueuedCorrection`，否则挂到 `mCurrentTick` 快照。
7. **纠偏对象怎么写状态**：
   - 161 的 correction（vtable `0x14E8CC9B0`）：`advanceFrame`（`0x144373F30`）写 `StateVector.mPos` 与 `mPosDelta`，`Vehicle` 型再写 `ActorRotationComponent` 与 `BoatMovementComponent+8`，按现有尺寸重算 `AABBShapeComponent`；`getAdvanceFrameResult`（`0x144373D90`）在位置、`mPosDelta`（载具型还有朝向 ≤`1e-5`、角速度 ≤`1e-4`）与快照的平方差都不超限时回 `NoChange`，否则 `ObjectModified`；`advanceLiveFrame` 是空函数；类型位回 1。
   - 因此客户端 `isReplayNeeded(result)` = `result != NoChange`：快照与纠偏一致时不重模拟，直接进入下一帧。
8. `UpdateAttributesPacket` 的客户端处理器 `0x14130E4E0`（`[推断]` 身份由结构推断）走同一套：命中历史则建 16 B correction（vtable `0x14E8CCA70`）挂到 `packet+0x40` 的 tick，否则直接改活实体。

### 2.3 其它会改写历史的封包

- `MovePlayerPacket`（`0x1443591D0`，`'2 MovePlayerPacket pos'`）：`tick` 不在历史范围内不处理；`mode==1`(Reset) 清空历史；`mode==2`(Teleport) 时正在乘坐不处理，`|packet.pos − actor+0x218 指向的位置| >= 16.0`（`0x14E762D44`）同样清空历史，否则建 correction（vtable `0x14E8CC9E0`）走 `_applyCorrectionToTick`，并把朝向写回 `ActorRotationComponent` 与 `mCapturedInput`。这个 correction 的 `advanceLiveFrame`（`0x144374410`）在 `mode==2` 时直接对活实体调用 `0x14253A6A0`/`0x1419F7800`/`0x140200F20`，再做 `advanceFrame`；`getAdvanceFrameResult` 恒回 1。
- `onCameraSetPlayerRot`（`0x144358F50`）：转角差平方 > `0.001`（`0x14E69FDC0`）时把 `(Δyaw, Δpitch)` 记入当前 `mCapturedInput`，使回滚后重放时不会把这一下视角再转一遍。

### 2.4 客户端策略

`ClientReplayStatePolicy`（vtable `0x14E83A270`，构造 `0x142890A10`）：`isReplayNeeded` = `result != NoChange`（`0x142898240`），`shouldCorrectMovement` 恒回 `None`（`0x142898250`），`notifyOfExternalCorrection` 为空（`0x140076BC0`）。客户端不做阈值判定，阈值只在服务端用。

### 2.5 不是移动回滚的系统

`ValidateClientPredictionSystem`（注册 `0x14681DF3E`，vtable `0x14E83A990`，slot[5] 的委托经 `0x1428C4AB0` 尾跳到 `0x1428A3630`）比较的是 `ServerPlayerMovementSyncComponent` 里客户端预测的标志/包围盒与活实体：不同就置 `ActorDataDirtyFlagsComponent` 脏位，位置差 > `0.01` 置 `0x60004000`，并按类型字节重发能力包。它与 `0x14288A7A0`（渲染插值的 `NotEnoughHistory`）都不是重模拟的执行体。

### 2.6 Rewind 重模拟驱动循环（Round 2，`[代码]` `[常量]`）

**三个系统的注册与分派。** 客户端注册函数 `0x14683E2F0..0x146843706` 在 `[options+1] == 1`（疑为客户端标志，`[推断]`）下依次登记三个系统，都经两类别包装 `0x142DEDF10(EntitySystems*, &system, 1)`：类别只有主 pass 与次 pass（`word_151DB9E14` / `word_151DB9E1C`），`EntitySystemTickingMode{normal=true, single=false}`。

| 系统 | 名字串 / 注册点 | 构造辅助 → vtable | 视图 | 体 |
| --- | --- | --- | --- | --- |
| `LocalPlayerRewindSystem` | `0x14683E37B` | `0x1461BBA20` → `0x14E97F710` | `{ActorOwnerComponent, ReplayStateComponent}` | slot[5] `0x1461BBC70..0x1461BC026` |
| `ClientPlayerRewindSystem` | `0x14683F8C3` | `0x1461B85E0` → `0x14E97F600` | `{ActorOwnerComponent, ReplayStateComponent, InterpolateMovementNeededComponent}` | slot[5] `0x1461B88E0..0x1461B8E12` |
| `PublishHistory` | `0x14683F939` | `0x1461AD000` | `{ReplayStateTrackerComponent, ReplayStateComponent}`，读 `ActorData{Flag,HorseFlag,JumpDuration,BoundingBox,SeatOffset}Component` | `0x1461BB0F0..0x1461BB938`（未展开） |

两个 Rewind 系统的 vtable 同构：`[1]` tick 为空（`0x140076BC0`），`[2]` `singleTick(registry, EntityContext&)` = `0x140A1D4E0` → `[5]`，`[3]`/`[4]` → `[6]`（空）。集合的 pass 回调（见下「每帧跑的是哪段管线」）对每个系统调的是 slot 2，所以它们由主 pass 每 tick 驱动，传入的上下文被体忽略。

**分工。**
- `ClientPlayerRewindSystem::singleTick`（`0x1461B88E0`）是一个可续跑的三相驱动：`this+0x38` 记着当前遍历到哪个池，对视图里每个实体调 `0x1461B8070`，后者取该实体的 `ReplayStateValidFrameSupportComponent` 与 `MoveInputComponent` 两个上下文，再调 `ClientRewind::_advanceRewindFrameSystem(moveInput, validFrameSupport, ActorOwnerComponent&, ReplayStateComponent&)` = `0x1461AC8A0`，即 §2.1 的每拍 `addFrame` + 捕获输入。它只负责「拍快照」。
- `LocalPlayerRewindSystem::singleTick`（`0x1461BBC70`）负责「回滚 + 重模拟」：`this+0x40` 未初始化时先 `0x1461BC030` 建游标；视图按较小池的 dense 数组**从尾向头**迭代，对每个同时持有两个组件的实体取 `ActorOwnerComponent` 里的 `Actor*`，`Actor+0x269` 字节非 0 的跳过，否则调 `0x1433DD810(&result, replay, actor)`；`result.byte(+8) == 1`（确实回滚了）就把 §2.2 第 5 步同一个任务对象入队，捕获 `(result = 1, 回滚起始帧, actor)`。

**重模拟核心 `0x1433DD810(result*, ReplayStateComponent* replay, Actor* actor)`，`0x1433DD810..0x1433DE5E7`：**

```cpp
history = replay->mHistory;
if (!history || !(history->mPendingCorrections & 1) || deque空) { result.ok = 0; return; }
// 1. 从最老一帧向后找第一张 mIsCorrection != 0 的快照（索引最多到 size − 1）
for (i = 0; snapshot[i]->mIsCorrection == 0; ++i) { if (i >= size - 1) { result.ok = 0; return; } }
startFrame = history->mOldestFrame + i;
livePosBefore = actor 的 StateVectorComponent.mPos;
// 2. 登记 RewindSimulationDebugContext（context 组件，类型 0x9DFB86B5 / 条目类型 0x7BEC430F；条目存在且类型匹配时）：
//    {entity, registry 戳, ActorDefinitionIdentifier 串, replay->mCurrentTick, startFrame, startFrame}
// 3. 在活 registry 里新建一张临时实体，把快照复制到它身上；
//    先把 registry 的 ExternalDataComponent（context 组件 0xA8A30F19）里的快照链表头摘下来备用
sub_142BBCE80(snapshot[i], registry, &tmp);      // 见下「恢复了哪些状态」
给 tmp 加 AntiCheatRewindFlagComponent、ActorDataDirtyFlagsComponent、ReplayStateTrackerComponent;
// 4. 逐帧重模拟：从 startFrame 到窗口最后一帧，没有别的上限
for (frame = startFrame; ; ++frame) {
    snap = history->mSnapshots[frame - mOldestFrame];
    if (frame != startFrame && snap->mSnapshotState 仍持有) 调调试回调表 0x151DC5CA8(tmp, 快照实体);   // 遥测钩子
    for (c : snap->mCorrections) c->advanceFrame(tmp);                 // IMovementCorrection 槽 4
    if (snap->mCapturedInput) {
        snap->mCapturedInput->preApplyInput(tmp);                      // IReplayableActorInput 槽 1
        把 mCapturedInput->getSnapshot()（槽 4）接到摘下来的链表上，回填 ExternalDataComponent;
    }
    tmp.get_or_emplace<ActorMovementTickNeededComponent>();
    level->getEntitySystems()->tickMovementCorrectionReplay(registry);  // ILevel 槽 296 → 0x141177AE0；EntitySystems 槽 4 → 0x1463B0F30
    if (snap->mCapturedInput) snap->mCapturedInput->postApplyInput(tmp); // 槽 2
    ++debugContext->endFrame;
    if (frame + 1 - mOldestFrame >= size) break;
}
// 5. 写回活实体，收尾
record = 快照实体在 RewindSimulationDebugContext 里的 1536 字节记录;
actor->vtable[123](actor, &tmp, &{record, 1});          // 0x141A1FE50，见下
调试上下文收尾;  释放链表节点;  actor 的 StateVector 重新读取;
actor.get_or_emplace<MovementWasCorrectedComponent>() = { livePosBefore − 现在 mPos, telemetry && shouldReport };
replay->mShouldReportNextCorrectionTelemetry = 1;
history->mPendingCorrections = 0;
for (每一张快照) snapshot->mIsCorrection = 0;
result.frame = startFrame; result.ok = 1;
释放临时实体;
```

**恢复了哪些状态。** 快照**不拷回活实体**，而是拷到临时实体上：`sub_142BBCE80`（`0x142BBCE80..0x142BBCEF80`）先按快照实体的 1536 字节组件位图记录（`sub_14327B6F0`）处理，再跑一张静态函数表（初始化 `0x1432811A0`，13 项）：12 个按名的拷贝函数——`ActorDataControllingSeatIndexComponent`、`AdultRidingHeightOffsetComponent`、`BlockMovementSlowdownImmunityComponent`、`CanStandOnPowderSnowComponent`、`ControlledByLocalInstanceComponent`、`InsideGenericBlockComponent`、`PermissionFlyFlagComponent`、`RideableComponent`、`RidingHeightComponent`、`ShouldBeSimulatedComponent`、`SwiftSneakEnchantComponent`、`SubBBsComponent`（10 个函数指针来自 `.rdata` `0x14E873CD0..0x14E873D20`，另两个是 `0x143295FE0`、`0x143297480`），以及第 13 项 `0x143280B10`：它不带组件哈希，按 24 字节记录对若干存储逐项处理，未展开；SDK `History::ComponentBits` 的 17 项（`ItemUseSlowdownModifierComponent`、`BlockCollisionResolutionVectorComponent`、`MoveInputComponent`、`ReplayStateTrackerComponent`、`ActorRotationComponent`、`BlockPosTrackerComponent`、`BuoyancyComponent`、`RewindCollisionShapesComponent`、`MovementEffectsComponent`、`BuoyancyFloatRequestComponent`、`InsideSlowingSweetBerryBushBlockComponent`、`VehicleInputIntentComponent`、`RiptideTridentSpinAttackComponent`、`SpinAttackResultsComponent`、`BuoyancyRequestCanFloat`、`BuoyancyRequestNeedToResurface`、`MovementInterpolatorComponent`）应当是由它拷贝的（`[推断]`）。临时实体额外带 `AntiCheatRewindFlagComponent`、`ActorDataDirtyFlagsComponent`、`ReplayStateTrackerComponent`，循环里每帧再确保 `ActorMovementTickNeededComponent` 在。

**每帧跑的是哪段管线。** `ILevel::getEntitySystems()`（槽 296 = `0x141177AE0`，返回 `[Level+0x360]`）→ `EntitySystems::tickMovementCorrectionReplay(registry)`（vtable `0x14E98A620` 的 `+0x20` = `0x1463B0F30`）：`foreachTickingSystem(category = word_151E1358C)`，回调 `0x1463CC440` 对每个系统调 slot 2（与主 pass 回调 `0x1463CC280` 相同，只是不跑 post-tick 监听者）。`word_151E1358C` 是四类别注册辅助 `0x1463B13E0` 挂上的第四个类别（四个类别依次是 `word_151DB9E14` 主 pass、`word_151DB9E1C` 次 pass、`word_151E13584` catch-up、`word_151E1358C` 本类别，与 SDK `MovementSystemCategory = type_list<UsedInServerPlayerMovement, UsedInClientMovementCorrections>` 对应）。经 `0x1463B13E0` 登记的共 105 处、分布在 18 个注册函数里（名字可由邻近字面量确定的客户端系统有 `PlayerActionComparisonSystem`、`BlockCollisionsAddActorSetPosRequestSystem`、`UpdatePlayerComponentsFromClientInstanceSystem`、`RenderingRidingOffsetSystem` 等；完整名单与各自客户端/服务端门控未逐一展开）。两个 Rewind 系统与 `PublishHistory` 只有两类别，**不参与**重模拟 pass。

**写回活实体。** `actor->vtable[123]` = `0x141A1FE50..0x141A216ED`（Actor 族 8 张大 vtable 共用）：对 `DepenetrationComponent`(56 B 整块拷)、`ActorHeadInWaterFlagComponent`、`HasTeleportedFlagComponent`、`MobIsJumpingFlagComponent`、`CollidableMobNearFlagComponent`、`OnGroundFlagComponent`、`WasOnGroundFlagComponent`、`HorizontalCollisionFlagComponent`、`VerticalCollisionFlagComponent`、`CollisionFlagComponent`、`WasInWaterFlagComponent`、`MobJumpComponent`、`SubBBsComponent`、`PostTickPositionDeltaComponent`、`JumpTicksComponent`、`ReplayStateTrackerComponent`、`StateVectorComponent`、`VehicleInputIntentComponent`、`ActorRotationComponent`、`HitboxComponent` 逐一「临时实体有则拷到活实体（缺则 emplace）」，最后按活实体的 `HitboxComponent` 调 `ActorSetPosSystem` 的刷新 `0x14901D3E0`（函数内也引用 `AABBShapeComponent`）。活实体其余组件不动。

**副作用。** 重模拟发生在一张**没有 `Actor` 的临时实体**上，活玩家只是最后被拷贝结果，所以 Actor 级的音效/粒子/动画不会因重模拟再放一遍（`[推断]`，依据是临时实体的组件来源与 `AntiCheatRewindFlagComponent` 标记）；144 不由这些系统发送，Round 1 的计数里含纠偏的试验仍是每 tick 恰好一个 144（`[实测]` §3.2/§3.3）。`PublishHistory` 系统（`0x1461BB0F0`）与 `ClientRewind::{Accumulate,Discard,Apply}System` 的对应关系未展开（§5）。

**与 tick 顺序一案的衔接。** 该案留的尾巴「`tickMovementCorrectionReplay` 的调用点不在 level tick 里」在此有了答案：本次找到的客户端调用点是 `0x1433DD810` 的逐帧循环（虚调用，未穷举其它调用者）；`tickMovementCatchup`（`0x1463B0DF0`）的调用点仍在本案范围之外（服务端玩家 tick 的 `mPlayerTickCredits`/策略循环 `0x148FEB070` 只见它按策略返回值决定是否给实体加 `ActorMovementTickNeededComponent`，未追到 pass 调用）。

---

## 3. 实机对质（`[实测]`）

两个后台会话（`dev.py run --background`，不抢前台、世界照常 tick），都在键鼠空闲 8 s 后才启动；原始数据在 gitignored `out/movement-rewind-1.26.51.01.json`（条目 `background` 与 `boundary`）。

- **`background`**（客户端平移）：读设置与组件、站立/行走/疾跑跳采包，然后把**客户端**玩家平移 `0.05…16.1` 共 11 档。
- **`boundary`**（服务端平移）：同样的读取与采包，然后把**服务端**玩家平移 14 档（围绕服务端策略的三档阈值取点），最后做一次“行走中横推”。

### 3.1 运行期设置与组件

从两个 registry 的 context 直接读出的 `PlayerMovementSettings`（64 B，两侧逐字段相同）与服务端玩家 `ReplayStateComponent` 上的 `ServerCorrectionPolicy`（56 B）：

| 字段 | 运行期值 |
| --- | --- |
| `ActionDirectionThreshold` | `0.85` |
| `ReplayStateConfig.mSupportedThresholds.mPositionThreshold` | `0.5` |
| `…mPositionAcceptance` | `2.5e-5`（`0.005²`） |
| `…mPositionPersuasion` | `0.005` |
| `mMode` | `2`（`Threshold`） |
| `mMinCorrectionDelay` / `mMaxCorrectionDelay` | `5` / `10` |
| `mHistorySize` | `40` |
| `PlayerTickConfig`：`mPolicy` | `0`（`Greedy`） |
| `mMaxBatchedTicks` / `mMaxCreditTicks` | `UINT64_MAX` / `UINT64_MAX` |
| `mIsStrictMovement` / `mIsStrictDismount` / `mIsStrictEntityInteractions` | `false` / `false` / `false` |
| `ServerAuthBlockBreaking` | `true` |
| `mServerPlayerPickRangeScalar` | `1.5` |

组件状态：

- 服务端玩家：`ReplayStateComponent{mForceCorrection=0, mShouldReportNextCorrectionTelemetry=1, mIsCorrectionTelemetryEnabled=1, mDivergenceCounter=0, mHistory=空, mCurrentTick=137}`——**服务端没有 `ActorHistory`**，只有策略对象；`ServerPlayerMovementComponent{mServerHasMovementAuthority=0, mAcceptClientPosIfWithinDistanceSq 未设置, mPlayerTickCredits=55, mQueuedUpdates=0}`。`mLastCorrection` 在每次纠偏后被写成当次 `mTick`（最后一个 161 的 `mTick=1866` 与收尾读数一致）。
- 客户端本地玩家：`ReplayStateComponent{…, mHistory=非空, mCurrentTick=141}`，`ActorHistory{mHistoryWindow=40, snapshots=40, mOldestFrame=103, mPendingCorrections=0, mQueuedCorrections=0}`：**窗口 40 帧、已满**。客户端策略是 `ClientReplayStatePolicy`，其 `ReplayStateConfig` 与服务端那份逐字段相同。
- 纠偏后客户端的 `mShouldReportNextCorrectionTelemetry` 从 `1` 变成 `0`（第一次纠偏触发了一次遥测上报），`mIsCorrectionTelemetryEnabled` 保持 `1`。

### 3.2 封包 tap

mod 的 `packet_capture`：send 侧挂在 `LoopbackPacketSender::$sendToServer`，recv 侧挂在 `Packet::sendTo*` 与 loopback 的 `sendToClient`。单机里 161 全部经 `LoopbackPacketSender::$sendToClient(UserEntityIdentifierComponent const*, Packet const&)` 到达客户端（`recv_anchors.loopback_sendToClient_user`），与 §1.3 的发送调用一致。

| 场景 | `144:send` | `161:recv` | 备注 |
| --- | --- | --- | --- |
| 站立 34 拍（会话 1） | 34 | 0 | tick `198..231`，每拍一个 |
| 站立 35 拍（会话 3） | 35 | 0 | tick `200..234` |
| 行走 20 拍 + 松键 | 51 / 53 | 0（会话 1）/ 1（会话 3，tick `283`，在起步传送之后、行走之前） | 行走期间两端位置逐 tick 相等 |
| 疾跑跳 20 拍 + 松键 | 51 / 54 | 0 | 同上，最大差 `0.0` |

- 会话 3 的 watch 把服务端 `StateVectorComponent.mPos` 与录制行的客户端位置逐 tick 对齐：行走 36 行、疾跑跳 36 行，`max |cli − srv| = 0.0`（会话 1 的同一字段因探针把 z 轴下标写错而是 `433.99`，原始 watch 值无误，重算同样为 0）。
- `144` 由客户端主线程发出（`tid` 与录制线程相同），`161` 在另一线程（服务端线程）投递。
- “传送之后的那一个 161”：每次服务端传送（试验开始时把玩家传送回锚点）后，客户端还会上报一拍传送前的位置，服务端据此发一个 `mPos=锚点、mPosDelta=(0,0,0)` 的 161。这是传送固有的竞态，不是平移造成的；会话 3 里 `0.7212` 与 `16.05` 两档各多出的那个 161 落在本档平移之前 35/36 拍（tick `1270` / `1737`，早于各自的 `first_off`），内容正是锚点 `177.5` 与零位移。

### 3.3 临界距离阶梯（服务端平移法）

做法：玩家站在锚点，把**服务端**玩家的 `AABBShapeComponent` 与 `StateVectorComponent::mPos/mPosPrev` 平移 `+d`，客户端不动、继续上报真实位置（速度为 0）。`shouldCorrectMovement` 只看两端位置差，所以这等价于“客户端偏离服务端 `d`”，而且没有 §3.5 的写入假象。每档录 40 拍，watch 读服务端位置、`ServerPlayerMovementComponent` 的 optional 与 `ReplayStateComponent` 标志。

| `d` | `d²` | 161（身份环） | 客户端被拉动 | `mDivergenceCounter` 序列 | 结果 |
| --- | --- | --- | --- | --- | --- |
| `0.004` | `1.6e-5` | 0 | — | 全 0 | 服务端一拍回到客户端位置（Acceptance 分支） |
| `0.006` | `3.6e-5` | 0 | — | `1,0,0…` | 劝服 1 拍（余 `0.001 < 0.005`）后接受 |
| `0.02` | `4e-4` | 0 | — | `1,2,3,0,1,0…` | 劝服 3 拍，越过目标后回头再接受 |
| `0.049` | `2.4e-3` | 0 | — | `1..6,0,1,0…` | 劝服 6 拍后收敛 |
| `0.051` | `2.6e-3` | 0 | — | `1..7,0,1,2,0,0` | 劝服 7 拍后收敛 |
| `0.30` | `0.09` | 1 | 11 拍后 | `1..10,0` | 劝服 10 拍（合计 `0.097`）后强制纠偏；161 的 `mPos` 偏移 `0.203` |
| `0.693` | `0.480` | 1 | 11 拍后 | `1..10,0` | 同上，`mPos` 偏移 `0.596` |
| `0.7036` | `0.4951` | 1 | 11 拍后 | `1..10,0` | 同上，`mPos` 偏移 `0.607` |
| `0.7106` | `0.5050` | 1 | **1 拍后** | 全 0 | 立即纠偏，`mPos` 偏移 `0.7106` |
| `0.7212` | `0.520` | 1（另有传送留下的 1 个） | 1 拍后 | 全 0 | 立即纠偏 |
| `1.00` | `1.0` | 1 | 1 拍后 | 全 0 | 立即纠偏 |
| `3.95` / `4.05` | — | 1 / 1 | 1 拍后 | 全 0 | `4.0` 不是边界 |
| `15.95` / `16.05` | — | 1 / 1（`16.05` 另有传送留下的 1 个） | 1 拍后 | 全 0 | `16.0` 不是 161 的边界（那是 `MovePlayerPacket` 的规则，§2.3） |

- **Threshold 边界**：`0.7036` 与 `0.7106` 分别落在 `√0.5 = 0.70711` 两侧，延迟从 11 拍跳到 1 拍。
- **Acceptance 边界**：`d² < 2.5e-5` 直接接受，`0.004` 落在接受圈内，`0.006` 在圈外、先劝服一拍；恰在 `0.005` 上的一点没有取点。
- **“静默跟随”的上限**：劝服 10 拍合计只有 `0.097` 格，且每一步都要 `d² > Acceptance` 才继续，所以能静默收敛的偏移远小于 `0.097`；实测 `0.051` 仍静默（7 拍后进入 `0.005` 内），`0.30` 不行。
- 每档的劝服步长：`0.00501, 0.00774, 0.00923, 0.01004, 0.01048, 0.01073, 0.01086, 0.01094, 0.01097, 0.0110`，即 `s₁ = 0.005`、`sₙ₊₁ = 0.005 + 0.546·sₙ`（`0.546` 是地面阻力，与速度钳位一案相同），10 步和 `0.0969`。
- 纠偏包内容：`mPredictionType=Player(0)`、`mOnGround=1`、`mVehicleRotation=(0,0)`、无角速度，`mTick` 是服务端 `ReplayStateComponent.mCurrentTick`；`mPosDelta` 站立时是 `(0, −0.0784, 0)`，劝服后是 `(0.006005, −0.0784, 0)`（待执行位移里还留着最后一步劝服）。
- 最后两档（`15.95`、`16.05`）的 161 只有身份记录、没有重序列化字节：默认 1 s 的重序列化预算在约 1200 个 144 之后用完（`serialize_skipped=287`）。探针已把阶梯阶段的预算改为不限，并以身份环计数为准；本节这两个数字取自身份环。

会话 1 的客户端平移阶梯（`0.05, 0.30, 0.60, 1.0, 2.0, 3.5, 3.95, 4.05, 6.0, 15.9, 16.1`）给出同样的分类：`0.05` 静默（服务端跟随）、`0.30/0.60` 各 1 个 161 且包内 `mPos` 偏移 `0.097`、其余各 1 个 161 且 `mPos` 就是锚点。它对应的偏移是“瞬时 2d 再回到 d”（§3.5），只作旁证。

### 3.4 拉回轨迹

- **站立时被拉回**（会话 1，`d=0.30`）：客户端在 tick `530` 出现在 `177.8`，服务端从 `177.5` 起按 `0.005, 0.0077, …, 0.011` 劝服，tick `540` 到 `177.597`，161（`mPos=177.597, mPosDelta.x=0.006`）到达后 tick `541` 客户端落到 `177.60301 = 177.597 + 0.006`，随后 `177.60629, 177.60808, 177.60906, …` 以 `0.546` 的比例衰减到 `177.61023`；服务端以完全相同的序列滑行，两端差始终为 0，所以没有第二次纠偏。即：**拉回点 = 服务端位置 + 服务端当时的待执行位移**，不是“原地”。
- **大偏移**（`d ≥ 0.71`）：客户端在偏移出现的下一拍就到达服务端位置，`0.7106` 的轨迹是 `t=1213` 服务端先动、`t=1214` 客户端跟上，之后两端每拍相等。
- **行走中被横推**：按住前进键沿 +x 走 8 拍后把客户端向 +z 推 `1.5` 格。`t=1868` 客户端 `z=250.0`，`t=1869` 回到 `z=248.5`；期间 `x` 仍按每拍 `0.215` 递增（`177.47 → 177.68 → 177.90`），与服务端逐拍相等，1 个 161（tick `1867`），之后两端差为 0。**输入没有丢，也没有被重复施加**。

### 3.5 方法说明与假象

- **客户端平移有两步写入**：碰撞箱与 `StateVectorComponent` 各一次，可能落在不同的 tick。客户端会先按碰撞箱重算位置、再被第二次写入抬高，于是在第一个封包里上报 `2d` 并带 `+d` 的速度，下一拍回到 `d` 并带 `−d` 的速度。服务端对这个“带速度的位移”走了不同的路：会话 1 的 `0.05` 与被中断的第二次会话的 `0.051` 都出现“服务端一拍跟上、计数不增”，而服务端平移法下 `0.051` 是规规矩矩的 7 拍劝服。所以**阈值以服务端平移法为准**，客户端平移的数据只作旁证；这条“一拍接受”的分支在 Round 2 做了排除链但**没有唯一归因**（§1.6、§5）。
- **服务端平移同样有瞬时 2d**（两步写入），但客户端上报的位置始终干净，判定只差在“第一拍看到的是 `4d²` 还是 `d²`”；对 `d ≥ 0.71` 没有影响（都已超阈值），对 `d ≤ 0.051` 也没有（`4d² ≤ 0.0104 < 0.5`）。
- 两次会话都在 `超平坦测试` 的自然地表（脚 `y=−60`，28 格直线 `x=175..202, z=248` 全空气、地面草方块），会话后由 `LabSession` 传送回原位并恢复游戏模式。

---

## 4. 单机与联机的默认差异

| 场景 | 已知 | 依据 |
| --- | --- | --- |
| 单机（集成服务端） | §3.1 的整表：`Mode=Threshold`，阈值 `0.5 / 2.5e-5 / 0.005`，延迟 `5/10`，历史 40 帧；两个 registry 的设置逐字段相同 | `[实测]` |
| 客户端一侧 | 客户端不判定阈值：`ClientReplayStatePolicy::shouldCorrectMovement` 恒回 `None`，只保留同一份 `ReplayStateConfig` 建历史窗口；联机时窗口长度来自 `StartGamePacket` 的 `SyncedPlayerMovementSettings{mRewindHistorySize, ServerAuthBlockBreaking}`（SDK），所以不同服务器可以下发不同的历史长度 | `[代码]` `[常量]` |
| 没有设置时的静态默认 | `PlayerMovementSettings::INVALID()` 全 0，即 `Mode=Off`：`shouldCorrectMovement` 直接回 `None`，服务端从不纠偏 | `[代码]` `[常量]` |
| 默认值从哪来 | `Level::Level` 基类构造函数（§1.4）：集成服务端与专服/联机服务端同一份代码、同一组常量；三个 strict 位与 `ServerAuthBlockBreaking` 跟随功能开关 | `[代码]` `[常量]` |
| 第三方服务器 / 专服 | 服务端自己的阈值由它的 `Level::setPlayerMovementSettings` 覆写决定，本仓没有读取条件。**“服务器容差”取决于服务器配置，不能拿单机这组数直接套用**；静态默认值本身与单机相同 | 未实测 |

---

## 5. 未闭合项与诚实边界

Round 2 已移入正文的项：重模拟驱动循环与单帧上限（§2.6）、默认值构造链（§1.4）、`mAcceptClientPosIfWithinDistanceSq` 的已知写入点与 `notifyOfExternalCorrection` 的调用者（§1.6）、无回滚路径的任务体（§2.2 第 5 步）。仍未闭合：

1. **客户端平移「一拍接受」的分支**：排除链见 §1.6；候选只剩传送接受分支（缺置位来源）或 144 服务端处理器/模拟路径里尚未读到的位置采用（`0x147F83EC0` 未反编译）。`ServerPlayerMovementComponent` 的 `mAcceptClientPosIfWithinDistanceSq` 是否还有经指针参数的置位写入，扫描范围不能覆盖。
2. **重模拟 pass 的系统名单**：`0x1463B13E0` 的 105 个登记点里约 20 个没有紧邻的名字字面量，各登记点的客户端/服务端门控（`[options+1]` 之类）未逐一核对；`PublishHistory` 系统（`0x1461BB0F0`）与 SDK `ClientRewind::{Accumulate,Discard,Apply,Publish}System` 的对应关系未展开。
3. **延后任务的接收者**：`ILevel` 槽 195 返回的对象类型与它 `vtable[17]` 的函数名未定；「纠偏遥测上报」是由 `mShouldReportNextCorrectionTelemetry` 的实测翻转推断的。
4. **`Actor+0x269` 标志、未命名组件 `0xCC68CD1C`（88 B）与 `+0x30 == 3` 的含义**：只知它们门控下船接受半径的写入（§1.6）。
5. **`tickMovementCatchup` 的调用点**与 144 的服务端模拟路径（`ServerPlayerCurrentMovementComponent` 的 48 个引用函数里只读了视图描述与下船系统）。
6. **144 的线上字节顺序**未静态读取（legacy 写入函数未定位； cereal JSON 加载器 `0x143D70A00` 已见 `inputdata` 按字符串数组读入并查重复位）。
7. `ILevel::setPlayerMovementSettings` 的具体调用者与专服/第三方服务器的运行期取值；载具（`PredictionType::Vehicle`）与 strict 模式没有实测。
8. `CopyCollisionShapesRewindSystem`（注册 `0x14681AD67` / `'Rewind Solid Shape Refresh'` `0x14681ADF3`，在 `0x14681AC20..0x14681C6F8`）、`LendReplayStateSystem`、`CorrectionInterpolation` 仍只确认了注册与名字；快照拷贝表第 13 项 `0x143280B10`（`History::ComponentBits` 17 项的拷贝）未展开。
9. 名字串 `'Enable Movement Prediction Debug Logging (may impact perf)'`（`0x14EF893BD`，即 `FeatureOptionID 38`）对应的日志开关未验证。
10. **传送后的那个 161**（§3.2）只观测到现象，没有逐拍核对它与 `MovePlayerPacket` 的先后。

---

## 6. 复现

```bash
# 实机：后台会话在键鼠空闲 8 s 后启动，可选的前台会话需空闲 45 s；
# --only=background --tag=boundary 是服务端平移的边界阶梯（会话 3 的跑法）
export LEVIPILOT_VERSION_DIR="<version dir>"
py -3.11 skills/bedrock-re/findings/1.26.51.01/cases/movement-rewind-12651/probes/verify_movement_rewind.py
py -3.11 skills/bedrock-re/findings/1.26.51.01/cases/movement-rewind-12651/probes/verify_movement_rewind.py \
    --only=background --tag=boundary
# 只重算已保存的原始数据
py -3.11 skills/bedrock-re/findings/1.26.51.01/cases/movement-rewind-12651/probes/verify_movement_rewind.py --stage=verify

# 静态（任意一项）
py -3.11 driver/pe_map.py --xrefs 0x14EC21EFD
py -3.11 driver/pe_map.py --func 0x142898270
py -3.11 driver/pe_map.py --func 0x143901AE0      # 161 的 writeWithSerializationMode
py -3.11 driver/pe_map.py --xrefs 0x14EBE9406      # '3 CorrectPlayer mPos'
# Round 2
py -3.11 driver/pe_map.py --func 0x1461BBC70 -n 400      # LocalPlayerRewindSystem 体
py -3.11 driver/pe_map.py --func 0x1433DD810 -n 2000     # 重模拟核心（大，建议反编译）
py -3.11 driver/pe_map.py --func 0x1463B0F30             # tickMovementCorrectionReplay
py -3.11 driver/pe_map.py --xrefs 0x151E1358C             # 该类别的登记点与 pass
py -3.11 driver/pe_map.py --disasm 0x141158F2A -n 60     # Level::Level 的默认设置块
py -3.11 driver/pe_map.py --func 0x142648490             # ServerAuthBlockBreaking = 开关 42 && 34
py -3.11 driver/pe_map.py --func 0x148B4F500 -n 400      # 下船接受半径 225.0f (15²)
py -3.11 driver/pe_map.py --func 0x142EAFC10             # notifyOfExternalCorrection 的调用者
py -3.11 driver/pe_map.py --func 0x141A1FE50 -n 6000     # 写回活实体的 20 个组件（大，建议反编译）
```

原始数据：`out/movement-rewind-1.26.51.01.json`（由 `out/movement-rewind-1.26.51.01.<mode>.json` 合并，gitignored）。

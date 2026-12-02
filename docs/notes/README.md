# notes：逆向证据与调查原文

本目录保留可复核的原始证据，不作为第二套 API 或当前状态文档。现行使用方式看
`mod/README.md`，实现看 `docs/mod-internals.md`，未决范围看
`docs/reliability-repairs.md`。**按主题分类（结论正主 / 证据册 / 状态）见
[`docs/README.md`](../README.md) 的「逆向成果（按主题）」一节**；本页只列本目录文件。

| 文件 | 主题 | 内容 |
| --- | --- | --- |
| [`badpacket-setactordata-20261031.md`](badpacket-setactordata-20261031.md) | 网络与封包 | BadPacket 的入站切片、深拷贝、共享序列化缓冲竞态与撤回项 |
| [`badpacket-187-20261101.md`](badpacket-187-20261101.md) | 网络与封包 | packet 187 的现场与后续调查边界 |
| [`re-fluid-12651.md`](re-fluid-12651.md) | 流体与移动 | 流体、疾跑和泳姿的函数、偏移、公式及静态证据 |
| [`tick-order-12651.md`](tick-order-12651.md) | tick 顺序与 ECS | ECS 调度顺序、注册链和调用栈证据 |
| [`bounce-12651.md`](bounce-12651.md) | 黏液反弹 | 黏液反弹覆盖高度、落差与逐 tick 证据 |
| [`bouncy-ness-12651.md`](bouncy-ness-12651.md) | 弹性方块与贴墙 Glitch | 完整 float32 反弹公式、`ResetVerticalVelocity`/类别调度与逐拍同拍跳跃、三轴严格重叠、Slime/Bed/Shelf 实机拟合、真贴墙覆盖矩阵与 0.3/0.6 边界收缩（Round 3） |
| [`sin-table-12651.md`](sin-table-12651.md) | 正弦表与三角函数 | `65536` 项 `SIN_TABLE`、Pattern A/B 加速筛选、大小半角极值及 `fmodf` 锁死与发包透传 |
| [`block-collisions-12651.md`](block-collisions-12651.md) | 方块与实体碰撞箱 | `1477` 类 / `22091` 状态导出、`Hopper`/`Happy Ghast`/`Shelf Mushroom` 补全与 Wiki 勘误 |
| [`dolphins-grace-12651.md`](dolphins-grace-12651.md) | 海豚的恩惠 | `DolphinBoostSystem`（`±5.0` 盒/60t/`SWIMMING`）、`SwimSpeedMultiplier=2.0` 与迅捷反协同实测 |
| [`climb-blocks-12651.md`](climb-blocks-12651.md) | 攀爬方块 | 7 种 `Climbable` 方块、`isOnLadder()` vs `BlockClimberSystem`、脚手架免摔与细雪+皮革靴 `1.5×` |
| [`speed-limit-12651.md`](speed-limit-12651.md) | 速度钳位与移动边界 | `fetchCollisionShapes` 对 `MoveRequest.mSpeed` 三维模长 `16` 缩限、极值、`FLT_EPSILON` 与 `-3.92` |
| [`sprint-12651.md`](sprint-12651.md) | 疾跑状态机 | 四系统与 `PlayerPreMoveSystem` 时序、±45° 起跑门控、`5e-5f` 三区间与 `f65` 转折、疾跑跳 `+0.2` 与 Intent 对照 |
| [`stepping-12651.md`](stepping-12651.md) | 上台阶、Blip 与 Grind | `0.5625` 步高、试探滤天花板盒与终点全盒复核、`ClientVariableMaxAutoStep` 三值、`ClientAcceptanceSystem`、Blip 与点按 `3` tick |
| [`sneaking-crawling-12651.md`](sneaking-crawling-12651.md) | 潜行、爬行与姿态尺寸 | `1.8/1.49/0.6` 级联与 `1.79/1.48/0.59` 门槛、`0.6` 写链与 `ActorDataIDs [38,53,54]`、Swift Sneak 调度序、`0.025` 防跌落与对角回退 |
| [`slowing-blocks-12651.md`](slowing-blocks-12651.md) | 减速方块、冰冻与灵魂沙 | 蜘蛛网/浆果丛/细雪 `minss` 与 `0.998³` 盒、细雪 `1.5f`/`2.5f` VA、冰冻 `+1/140`/`-2/140` 与灵魂沙 `1.225×` 摩擦 |
| [`honey-block-12651.md`](honey-block-12651.md) | 蜂蜜块 | `0.875×1.0×0.875` 盒、无条件 `0.4^n` 与 `-0.12`、起跳 `0.6×`、摔伤 `×0.5`、顶面/飞行与 `WasInWater` 排除 |
| [`creative-flying-12651.md`](creative-flying-12651.md) | 创造飞行物理 | 水平 `v'=0.91v+0.049`、疾跑 `2×`、松键 `0.34125 = 0.91×0.375`、`MobMovementFriction` 玩家路径、竖直递推与 `mPosDelta` |
| [`spyglass-item-use-12651.md`](spyglass-item-use-12651.md) | 使用物品与望远镜加速 | `ItemUseSlowdown` 三系统与 `0.35² = 0.1225`、`sizeof=4` 单拍瞬态、11 物品表、组合规则与望远镜加速证伪 |
| [`touch-input-turn-12651.md`](touch-input-turn-12651.md) | 触屏视角与输入处理器家族 | vtable `0x14E760FA0` 107 槽全貌、视角事件回调链 `0x144B22290→0x144B22580→adapter`、slot 27 动作分发、slot 14 `|x|^1.2` 非线性级与触屏公式 `Δ=0.15·g·0.4·|A|^1.2/(n+1)`（`^3.6` 来源）、`/W` 在 handler 链上游（`W=2560` 实测）、`0.7f` 俯仰分量更正 |
| [`input-joystick-strafe-12651.md`](input-joystick-strafe-12651.md) | 输入合成与视角灵敏度 | `TickServerMoveInputHandler 0x1404495E0` 的模拟/数字双分支与 `>1` 才归一化、`PlayerAuthInputPacket` 位映射、键盘全矩阵、合成层无死区、`v=0.81(1.1S)^0.6125`、键鼠 `9600(0.15+0.6v)³×0.3÷W`、望远镜阻尼 `min(1,0.05/D)`（Wiki `5/D`）与 pitch `±89.9`；第 2 轮含勘误表 |
| [`touch-joystick-dpad-12651.md`](touch-joystick-dpad-12651.md) | 触屏摇杆、经典 D-pad 与鼠标 `/W` 生产者 | `MouseMapper::$tick 0x140362490` 的 `divss`（分母 `mScreenWidth`）与反转乘子 `mYAxisInversionFactor=±1`、OptionID `0x185` 三注册名与 `Options::vtable[+0x1D0]`、`ctrl_hotbarOnlyTouch`↔`0x1DB`、`DirectionId` 派发链（`0x145DC7B50` 实为 `forEachVisibleScreen`）、slot 15/14 重读（`+0x850`=`isTouchGameplayAllowed`、`c`=浮点参数、`0x187`=`ctrl_fullkeyboardgameplay`）、摇杆 `R=区域宽/3`/死区 `25`/线性/疾跑区 `1.05R`、D-pad 3×3 网格与闭矩形按压规则；§9 含对前两轮的勘误表 |
| [`touch-live-verify-12651.md`](touch-live-verify-12651.md) | 原生触摸注入与触屏视角/摇杆实测 | Win32 触摸注入两条入口（合成指针设备与 `InitializeTouchInjection` + `InjectTouchInput`）的可用性、`87` 的两个来源与 DPI 缩放；`WM_POINTER*` → `0x140098990` → `Multitouch` 的 12 个 `MouseDevice`；`InputHandler::tick` 的模式切换规则；现行布局的转视角分支 `0x140709A32`（`x = 4·dx/W`、`y = −f·2·dy/H`）与 `dx=100` → `A=173.234192`、`0.15·T = 29.141487°` 的逐级对质；位移比 `2^1.2`、灵敏度比 `2.1121580`、窄窗比 `2.2973967`、`hotbar_only_touch` 俯仰/偏航 `0.7000`；静态摇杆中心 `(0.15W, 0.5508H)`、死区 `25`、`+0.3` 抬升、`R−25 = W/8`、疾跑环与双指；§8 含对前两份触屏文档的勘误 |
| [`collisions-precision-12651.md`](collisions-precision-12651.md) | float32 碰撞箱精度与卡墙挤出 | `[Y,X,Z]` 双语义裁剪（贴面/MTD）、AABB 增量平移（跨界 `2^n` 漂移 + 重建量化 `2^20` 宽 `0.5`）、`0.1` 推向空隙写 `mPosDelta`（欧氏模长 `0.10000000`）、跨 `y=128` 连跳高度 `+1 ULP/跳`、实体推挤 `PushMode` 4 路公式与玩家免疫 |
| [`touch-fps-limit-12651.md`](touch-fps-limit-12651.md) | 帧率限制、Timer 与触屏视角 Σg | 滑条档位表 `[30..60,0]` 与 `0x140921F90` 取最近档、`Options::getMaxFrameRate` 在图形模式 2 读 `0xF7`、`MinecraftGame::update` 尾部限帧器（预算/自旋/睡眠/门控字段）、`Timer::advanceTime` 的整数毫秒与 1/60 s 帧步长对齐（`0.02` 粒度来源）、VSync/帧步调观察者、11 会话实测矩阵（限帧精度、单拍 Σg、连续拖动总量与「累加窗口一长一短」成因）、`LocalPlayer::turn` 的望远镜阻尼门控；§7 含勘误表 |
| [`stick-joystick-12651.md`](stick-joystick-12651.md) | 手柄摇杆前端与触屏摇杆整形、疾跑、动态原点 | `GameControllerHandler_GameCore::refresh`（`0x14008A880`）的两段归一化（左摇杆逐轴 `0.2395398f`（`0x3E7549EB` = `7849/32767`）、右摇杆径向 `0.397763f`）、`GamePadMapper` 的 `setMapping`/`_handleStickEvent`/`$tick`（每帧 `Turn(x·dt·0.45f, y·dt·0.45f)`）与 slot 15 合成的手柄转角公式、`0x183 → 0x18D` 灵敏度种子 `0.628f` 与按端观察者刷新、触屏 `calibrateMoveDelta` 闭式与 62 点残差、默认摇杆区 lambda 与 `R = H/6`、`mArea()` 整屏、原点四个写入点、疾跑无保持计时与抬指锁存；§4 含对前序触屏文档与派发单的勘误表 |
| [`movement-rewind-12651.md`](movement-rewind-12651.md) | 服务端权威移动校验与客户端 Rewind | `ServerCorrectionPolicy::shouldCorrectMovement`（`0x142898270`）的三档阈值与冷却/延迟判定、`TickServerPlayerMovementCorrection` worker（`0x148B49880`）与 161 的组装和线上顺序（`writeWithSerializationMode` `0x143901AE0`）、`ActorHistory` 窗口与 `addFrame` 裁剪、客户端 `handle(161)` → `tryGetReplayStateComponentForCorrection` → `applyFrameCorrection` 的三分支、`MovePlayerPacket` 的 `16` 格清史规则、`ValidateClientPredictionSystem` 不是移动回滚；单机实测 `Mode=Threshold`、阈值 `0.5 / 2.5e-5 / 0.005`、延迟 `5/10`、历史 `40`，服务端平移阶梯把拉回边界钉在 `0.7036 / 0.7106`（`√0.5`）两侧、行走中横推后输入保持；§1.5 更正速度钳位一案对 `0x14291DFC0` 的归因 |
| [`tapping-12651.md`](tapping-12651.md) | Tap 点按微调位移基准表与 A7 | 1 拍点按的 float32 递推（`mPosDelta` 每拍 =（上拍待执行位移 + `0.98×速度×倍率`）×摩擦，`|d| < FLT_EPSILON` 在摩擦之前归零，摩擦与加速度族跟随**上一拍**的接地状态）、地面矩阵（走/潜行/迅捷潜行 I~III/疾跑两种按法/使用物品三样/潜行 + 使用/持盾对照/45° 斜按）、空中拍表（A7 = 最后一个空中拍按键、疾跑跳 `+0.2` 的 `test byte [rbx],8` 门控、2 格净空）、`N=1..5` 拍点按、草/灵魂沙/黏液/冰/浮冰/蓝冰对照；`ApplyFriction`（`0x142DE2010`）的 eps 分支、`ItemUseSlowdown` 默认 `0.35f` 与平方点（`0x14C60F080`）、`SneakingSystem` 的 `0.3f/0.15f` 常量、`PostAIUpdateSystem`（`0x149015B50`）维护 `WasOnGroundFlagComponent`；§3.2 为社区旧表 12 行逐行校验（6 行 blocking 勘误） |

地址和函数角色只对对应版本有效。换版本先校验 `skills/bedrock-re/roles/resolve.py`，不要把
旧地址复制到新 profile。动态观测与静态结论按原文标记区分，撤回项不能继续引用为结论。

开发提示词、交接稿和过程性痛点记录已移出 Git；需要追溯时查提交历史。合并时的脱敏约定
不变：提交前运行 `py -3.11 skills/bedrock-re/checks/lint_public.py`。

# 1.26.51.01 findings

当前版本的角色表在 [`docs/roles/1.26.51.01.json`](../../../../docs/roles/1.26.51.01.json)。各专题公开结论正主见 [`docs/README.md`](../../../../docs/README.md)；下方列出全部 case 账本。

## 已结案（21）

- [`block-collisions-12651`](cases/block-collisions-12651/report.md) — 全游戏 1477 类 / 22091 状态方块与实体碰撞箱导出及 Wiki 校对（正主：[`docs/notes/block-collisions-12651.md`](../../../../docs/notes/block-collisions-12651.md)）
- [`collisions-precision-12651`](cases/collisions-precision-12651/report.md) — float32 碰撞箱精度、卡墙挤出 `n̂×0.1` 与方块/实体碰撞解算（正主：[`docs/notes/collisions-precision-12651.md`](../../../../docs/notes/collisions-precision-12651.md)）
- [`climb-blocks-12651`](cases/climb-blocks-12651/report.md) — 7 种可攀爬方块、单点 vs 足迹、脚手架免摔与细雪+皮革靴 `1.5×`（正主：[`docs/notes/climb-blocks-12651.md`](../../../../docs/notes/climb-blocks-12651.md)）
- [`creative-flying-12651`](cases/creative-flying-12651/report.md) — 创造飞行水平/竖直递推、`0.34125 = 0.91 × 0.375` 与 `MobMovementFriction`（正主：[`docs/notes/creative-flying-12651.md`](../../../../docs/notes/creative-flying-12651.md)）
- [`dolphins-grace-12651`](cases/dolphins-grace-12651/report.md) — 海豚的恩惠扫描门控、`SwimSpeedMultiplier=2.0` 与深海探索者/迅捷交互（正主：[`docs/notes/dolphins-grace-12651.md`](../../../../docs/notes/dolphins-grace-12651.md)）
- [`honey-block-12651`](cases/honey-block-12651/report.md) — 蜂蜜块 `0.4^n`、`-0.12`、起跳 `0.6×`、摔落 `×0.5` 与水中排除（正主：[`docs/notes/honey-block-12651.md`](../../../../docs/notes/honey-block-12651.md)）
- [`input-joystick-strafe-12651`](cases/input-joystick-strafe-12651/report.md) — 移动输入合成与 `>1` 才归一化、键盘全矩阵与对角位混用、合成层无死区（前端 unresolved）、灵敏度曲线与键鼠 `9600(0.15+0.6v)³×0.3÷W`、望远镜阻尼 `min(1,0.05/D)`、pitch `±89.9`（第 2 轮含勘误）（正主：[`docs/notes/input-joystick-strafe-12651.md`](../../../../docs/notes/input-joystick-strafe-12651.md)；通俗版 [`docs/input-joystick-strafe-wiki.md`](../../../../docs/input-joystick-strafe-wiki.md)）
- [`touch-input-turn-12651`](cases/touch-input-turn-12651/report.md) — 触屏视角转角与输入处理器家族：vtable `0x14E760FA0` 全貌、视角事件回调链、slot 27 动作分发、slot 14 `|x|^1.2` 非线性级与触屏公式（Wiki `^3.6` 来源）、`/W` 在 handler 链上游（`W=2560` 实测）、`0.7f` 更正为俯仰分量（正主：[`docs/notes/touch-input-turn-12651.md`](../../../../docs/notes/touch-input-turn-12651.md)；通俗版 [`docs/touch-input-turn-wiki.md`](../../../../docs/touch-input-turn-wiki.md)；派发链上游与 slot 14/15 的更正见下一行）
- [`touch-joystick-dpad-12651`](cases/touch-joystick-dpad-12651/report.md) — 鼠标 `/W` 生产者 `MouseMapper::$tick`（分母 `mScreenWidth` 实测 `2560`）与反转 Y 乘子 `±1`（两轮实测翻转）、OptionID `0x185` 按输入模式分三份、`ctrl_hotbarOnlyTouch` = `0x1DB`、视角事件按 `DirectionId` 派发（`0x145DC7B50` 实为 `forEachVisibleScreen`）、slot 15/14 重读、触屏摇杆 `R=区域宽/3`/死区 `25`/线性/疾跑区 `1.05R`、经典 D-pad 3×3 网格与闭矩形按压规则；含对前两轮的 6 条勘误（正主：[`docs/notes/touch-joystick-dpad-12651.md`](../../../../docs/notes/touch-joystick-dpad-12651.md)；通俗版 [`docs/touch-joystick-dpad-wiki.md`](../../../../docs/touch-joystick-dpad-wiki.md)；触屏视角前端、Mapper 槽 9/10 的名字与摇杆输出式的更正见下一行）
- [`touch-live-verify-12651`](cases/touch-live-verify-12651/report.md) — Win32 触摸注入（合成指针设备或 `InitializeTouchInjection` + `InjectTouchInput` → `WM_POINTER*` → `0x140098990` → `Multitouch`）、`InputHandler::tick` 的输入模式规则、现行布局的转视角分支 `0x140709A32`（`x = 4·dx/W`、`y = −f·2·dy/H`）与逐级实机对质（位移比 `2^1.2`、灵敏度比 `2.1121580`、窄窗比 `2.2973967`、反转 Y、`hotbar_only_touch` 俯仰/偏航 `0.7000`、每拍 `Σg`）、静态摇杆中心/死区/`+0.3` 抬升/`R−25 = W/8`/疾跑环/双指；经典 D-pad 双指未实测（正主：[`docs/notes/touch-live-verify-12651.md`](../../../../docs/notes/touch-live-verify-12651.md)；通俗版 [`docs/touch-live-verify-wiki.md`](../../../../docs/touch-live-verify-wiki.md)）
- [`touch-fps-limit-12651`](cases/touch-fps-limit-12651/report.md) — 帧率限制、Timer 与触屏视角 Σg：滑条档位表 `[30..60,0]` 与表外值取最近档（`0x140921F90`）、图形模式 2 下限帧器读 `gfx_max_framerate_advanced`（滑条写的键不生效）、`MinecraftGame::update` 尾部限帧器与 `Timer::advanceTime` 的整数毫秒时钟/1/60 s 帧步长对齐（`0.02` 粒度来源）、VSync/帧步调观察者、11 会话实测（限帧精度、单拍 Σg、连续拖动在非整数帧/拍时少转及其「累加窗口一长一短」成因）、`LocalPlayer::turn` 的望远镜阻尼门控（正主：[`docs/notes/touch-fps-limit-12651.md`](../../../../docs/notes/touch-fps-limit-12651.md)；通俗版 [`docs/touch-fps-limit-wiki.md`](../../../../docs/touch-fps-limit-wiki.md)）
- [`lava-dim-fire-depth`](cases/lava-dim-fire-depth/report.md) — 岩浆扩散维度 `drop-off`、深度与抗火无关性（正主：[`docs/fluid-movement.md`](../../../../docs/fluid-movement.md)）
- [`liquid-falling-push`](cases/liquid-falling-push/report.md) — 下落水竖直流推邻接实心面条件（正主：[`docs/fluid-movement.md`](../../../../docs/fluid-movement.md)）
- [`slime-bounce-coverage`](cases/slime-bounce-coverage/report.md) — 黏液块反弹与上层覆盖落差判据（正主：[`docs/notes/bounce-12651.md`](../../../../docs/notes/bounce-12651.md)）
- [`slowing-blocks-12651`](cases/slowing-blocks-12651/report.md) — 蜘蛛网/甜浆果/细雪/冰冻与灵魂沙减速闭环（正主：[`docs/notes/slowing-blocks-12651.md`](../../../../docs/notes/slowing-blocks-12651.md)）
- [`sneaking-crawling-12651`](cases/sneaking-crawling-12651/report.md) — 潜行/爬行 `1.79/1.48/0.59` 门槛、`0.6` 写链、Swift Sneak 与 `0.025` 防跌落（正主：[`docs/notes/sneaking-crawling-12651.md`](../../../../docs/notes/sneaking-crawling-12651.md)）
- [`speed-limit-12651`](cases/speed-limit-12651/report.md) — `fetchCollisionShapes` `16 b/t` 三维欧氏钳位与移动极值（正主：[`docs/notes/speed-limit-12651.md`](../../../../docs/notes/speed-limit-12651.md)）
- [`sprint-12651`](cases/sprint-12651/report.md) — 疾跑状态机、`5e-5f` 撞墙三区间、`f65` 转折与疾跑跳 `+0.2`（正主：[`docs/notes/sprint-12651.md`](../../../../docs/notes/sprint-12651.md)）
- [`sprint-order-static`](cases/sprint-order-static/report.md) — E14 主 pass 内 `ActionSprintTrigger` 早于水阻力的静态顺序证明（正主：[`docs/notes/tick-order-12651.md`](../../../../docs/notes/tick-order-12651.md)）
- [`spyglass-item-use-12651`](cases/spyglass-item-use-12651/report.md) — `ItemUseSlowdown` `0.35² = 0.1225` 管线与望远镜加速证伪（正主：[`docs/notes/spyglass-item-use-12651.md`](../../../../docs/notes/spyglass-item-use-12651.md)）
- [`stepping-12651`](cases/stepping-12651/report.md) — 上台阶 `0.5625`、`ClientVariableMaxAutoStepSystem`、`ClientAcceptanceSystem`、固体 Blip 与点按 `3` tick（正主：[`docs/notes/stepping-12651.md`](../../../../docs/notes/stepping-12651.md)）

## 调查中（4）

- [`liquid-blip`](cases/liquid-blip/facts.md) — 液体退出弹跳（Liquid Blip）与水体边界行为（关联：[`docs/fluid-movement.md`](../../../../docs/fluid-movement.md)）
- [`liquid-effect-box-depth`](cases/liquid-effect-box-depth/facts.md) — 液体判定盒与液面/液位高度关系
- [`position-y-offset`](cases/position-y-offset/facts.md) — `StateVector` Y 基准相对脚部 `1.6200101` 偏移与头部偏移
- [`swim-jump-sneak`](cases/swim-jump-sneak/facts.md) — 泳姿下跳跃/潜行对竖直速度的影响

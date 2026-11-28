# resume: touch-live-verify-12651

- version: `1.26.51.01`
- goal: 验证 Windows 原生 InitializeTouchInjection/InjectTouchInput 能否经 0x140098990 触发 Minecraft.Windows.exe 1.26.51.01 真实 InputMode::Touch，并静态+实机闭合 TouchTurnInteractControl::tick 前端归一化、触屏视角 |d|^1.2 与 (0.15+0.6v)^3.6 公式、hotbar_only_touch 0.7f 俯仰因子，以及触屏虚拟摇杆与双指经典 D-pad（26.565°）实测
- environment: -
- current round: 1
- last record: r01-034
- journal: `skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/journal.jsonl`

## Confirmed (static closure required)

- r01-011: 主窗口过程把 WM_POINTERUPDATE/DOWN/UP 经跳转表分给监听者 vtable 0x14E6A7020 的槽 15，即 0x140098990 [code; WndProc 0x14007D8B0..0x14007DEAD 的三张跳转表（0x14E6A8F90 / 0x14E6A9090 / 0x14E6A90E0）到监听者 [0x151D1BF80] 各槽的映射逐条读出]
- r01-012: 0x140098990 只处理 PT_TOUCH：按系统 pointerId 选槽位，把 WM_POINTERDOWN/UPDATE/UP 喂给 Multitouch 对应槽位的 MouseDevice 并维护三组标志数组 [code; 0x140098990..0x140098D52 全函数反汇编：GetPointerType 门控、int[12] 槽位表、ScreenToClient、三分支的 feed 调用与标志写入逐条读出]
- r01-013: Multitouch 是 0x151D29F80 起的 12 个 56 字节 MouseDevice，与真实鼠标共用 MouseDevice::feed，由 0x140363280 逐帧清理；TouchMapper::$tick 以 _buttonStates[1] 或抬起标志判定活动触点 [constant; 静态初始化 0x140373EA6..（_index=-1、位移哨兵 0xD8F1）、MouseDevice::feed 0x140361AD0..0x140361CC5、逐帧清理 0x140363280、TouchMapper::$tick 0x140707990 的读取点全部读出]
- r01-014: 输入模式由 InputHandler::tick 决定：本帧最后一个 tick() 为真且 getInputMode() 非 0 的 Mapper 决定模式，没有迟滞或优先级 [code; 0x140355EF0..0x14035A032 反汇编：遍历 mInputDeviceMappers、槽 5/6 调用、0x140355FB4 cmovne、mPerIdState 查找与 +0x18 写入、mInputModeHandlers 回调逐条读出]
- r01-018: 触屏转视角事件为 x = 4·dx/mScreenWidth、y = −f·2·dy/mScreenHeight，f = (−invertYAxis)|1；现行布局走 TouchMoveAndTurnInteractControl::$tick 的分支 0x140709A32，TouchTurnInteractControl::$tick 是同源内联但运行期没有实例 [code; 0x140709A32..0x140709B5D 与 TouchTurnInteractControl::$tick 四个发射点的算式逐条读出；f 的来源在 TouchMapper::$setMapping 0x1406FDFEC..0x1406FDFF9；W/H 的写入在 TouchMapper::$setWindowSize 0x140707D90]
- r01-019: 转视角事件在 slot 27 累加、slot 15 乘 k = 9600·(0.15+0.6v)^3 后累进累加器，slot 14 写出 T = sign·0.4·|A|^1.2/(n+1)，slot 15 的触屏分支每个渲染帧按 g 调用 LocalPlayer::turn({g·T.pitch·0.15, g·T.yaw·0.15}) [code; slot 27 0x1404C02B0、slot 15 0x1404B91F0、slot 14 0x1404BF490 的算式与字段偏移，以及 Options::vtable[+0x1B8] = 0x140FB5BA0 的按模式查表逐条读出]
- r01-030: [勘误] 对 touch-joystick-dpad-12651：Mapper 槽 10 是 setBindingMode 而不是 setWindowSize；现行布局的触屏转视角控件是 TouchMoveAndTurnInteractControl 的 0x140709A32 分支而不是 TouchTurnInteractControl；摇杆输出在 (min(dist,R)−25)/(R−25) 之上还有 0.3 抬升与斜向增幅，R − 25 = W/8；静态摇杆的原点是固定中心 [code; Mapper 家族 vtable 第 9/10 项与函数体（基类 0x140352BA0 / 0x140352BB0，TouchMapper 覆写 0x140707D90）；0x140709A32 分支与 TouchTurnInteractControl::$tick 的反汇编；运行期控件集的 vtable 清点]
- r01-031: [勘误] 对 touch-input-turn-12651 与本轮早先的工作记录：ctrl_hotbarOnlyTouch=1 时 0.7f 因子在 InputMode::Touch 下生效；InjectTouchInput 的 87 来自错位布局或非零 frameId，不是接口不可用；harness state.input.a/d 的模拟左右判定与游戏约定相反 [code; slot 15 0x1404B91F0 线性分支的 0.7f 乘在俯仰分量；InjectTouchInput 87 的两个来源由 r01-009 的受控对照分离（自有窗口接受 frameId=1，另一进程窗口拒绝）]
- r01-034: 通用 VA detour 的适用边界：只保留 rcx/rdx/r8/r9 与 rax 返回值，slot 15（第二参是 xmm1）不可 hook；0x140098990 三个参数为整型、返回值走 eax，可以 hook [code; mod/probe/src/mod/HookVa.cpp 的 detourGeneric 签名与返回（uint64_t (a, b, c, d) → origin(a, b, c, d)）；0x140098990 的返回指令 0x140098D2E mov eax, esi]

## Open / pending

- r01-022: ctrl_invertmouse_touch=1 使 TouchMapper::mYAxisInversionFactor = −1，只翻转触屏视角的俯仰，偏航不变 (live-only)
- r01-023: 触屏事件的分母是 mScreenWidth / mScreenHeight：窗口减半后同样像素位移的事件与转角按 2^1.2 放大 (live-only)
- r01-024: 每个 tick 的触屏转角由 5–6 次渲染帧的 LocalPlayer::turn 分摊，各帧系数 g 是 0.02 的整数倍，一拍之和 Σg 在 0.88–1.02 之间 (live-only)
- r01-025: ctrl_hotbarOnlyTouch=1 时触屏不再转视角；触点按住、模式仍为 Touch 时注入的鼠标事件走线性分支，俯仰/偏航 = 0.7 (live-only)
- r01-026: 静态摇杆的轴向响应：中心固定在 (0.15W, 0.5508H)，死区 25 px，超过死区后 |mMove| = (d − 25)/(R − 25) + 0.3，R − 25 = W/8 (live-only)
- r01-027: 静态摇杆的斜向输出比同距离的轴向大，并以 1.0 封顶：整形不是径向对称映射 (live-only)
- r01-028: ctrl_sprintonmovement=1 时摇杆推过 1.05·R 并保持会置位疾跑；摇杆与转视角两指同帧各自独立生效 (live-only)
- r01-029: 经典 D-pad 布局在 Windows 版的选择开关未定位，双指 26.565° 没有实测 (inconclusive)
- r01-032: 未定位：吃掉 (0.80W..0.85W, 0.5H) 触点的 HUD 元素、摇杆整形的完整形状、摇杆疾跑的计时阈值 (inconclusive)
- r01-033: 未定位：hotbar_only_touch 分支灵敏度项（key 3）的派生曲线、合成触点自动抬起的精确超时、监听者 vtable[+0xB08] 的语义、Multitouch::_inputs 的读者、早先报 87 的其余临时脚本 (inconclusive)

## Next actions

- 找到 Windows 版选用经典 D-pad 布局的开关后，复用 verify_touch_live.py 的双指手势做 up + up_left 实测
- 反汇编 0x14070BDD9..0x14070BE99 与 TouchMoveAndTurnInteractControl::$tick 的非 Move 状态分支；逐个探测 22 个控件的按压区域
- 读 0x140FB5BA0 的按模式表里 key 3 命中的项及其派生公式；展开 0x14008A880..0x14008D4EA

## Pointers

- facts: `skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/facts.md`
- old account: `skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/old-account.md`
- probes: `skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes`

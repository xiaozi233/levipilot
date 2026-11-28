# 原生触摸注入与触屏视角、摇杆实测（1.26.51.01）

> 版本：`Minecraft.Windows.exe` `1.26.51.01`（LeviLamina `26.51.7`，`image_base = 0x140000000`）。
> 证据约定：`[代码]` 反汇编/反编译的控制流与数据流；`[常量]` vtable、结构布局、跳转表；`[实测]` LeviPilot 运行期 VA hook（`allow_hook_va=1`）与 Win32 触摸注入；`[推断]` 由直接证据补出的环节；`unresolved` 为未定位。
> 复现脚本：[`verify_touch_live.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes/verify_touch_live.py)（账本探针 `r01-005`，原始数据 gitignored `out/touch-live-verify-1.26.51.01.json`）、[`verify_legacy_touch.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes/verify_legacy_touch.py)（`r01-008`，原始数据 `out/touch-legacy-verify-1.26.51.01.json`）和不需要游戏的 [`window_inject_touch_input.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes/window_inject_touch_input.py)（`r01-009`/`r01-010`）。本文所有 `[实测]` 数字取自这三份数据与账本输出。
> 前置：[`input-joystick-strafe-12651.md`](input-joystick-strafe-12651.md)、[`touch-input-turn-12651.md`](touch-input-turn-12651.md)、[`touch-joystick-dpad-12651.md`](touch-joystick-dpad-12651.md)。§8 含对前两份触屏文档的勘误。
> **硬件边界**：本机没有触摸屏，全部触屏数据来自 Win32 注入（主线是 `CreateSyntheticPointerDevice` + `InjectSyntheticPointerInput`，另一条入口 `InitializeTouchInjection` + `InjectTouchInput` 单独计量）；经典 D-pad 布局在本机选不出来，双指 `26.565°` 仍未实测（§6）。

---

## 0. 结论摘要

| # | 结论 | 证据 |
| --- | --- | --- |
| 1 | **无需触摸屏即可让游戏进入 `InputMode::Touch`，两条 Win32 入口都行**。合成指针设备：`CreateSyntheticPointerDevice(PT_TOUCH)` + `InjectSyntheticPointerInput` 产生的 `WM_POINTERDOWN/UPDATE/UP` 经窗口过程跳转表进入 `0x140098990`，喂给 `Multitouch` 的 12 个 `MouseDevice` 槽位；`InputHandler::tick` 的规则是「本帧最后一个 `tick()` 为真且模式非 0 的 Mapper 决定模式」，触点按住期间 `mPerIdState[0] = 2 (Touch)`。旧接口单独使用（不建合成设备，`r01-008`）：`0x140098990` 收到 `WM_POINTERDOWN`、`UPDATE×8`、`UP`，`lParam` 全等于注入的屏幕坐标，模式 `1 → 2`，`Multitouch[0]._buttonStates[1] = 1` | `[代码]` `[实测]` |
| 2 | 合成触点必须持续刷新：约 0.1–0.2 s 不发新帧，系统就把它抬起（槽位 `_buttonStates[1]` 归 0、活动计数归 0）；模式要等下一次鼠标输入才回到键鼠，抬起本身不会切换 | `[实测]` |
| 3 | 现行触屏布局里转视角的是 **`TouchMoveAndTurnInteractControl::$tick` 的分支 `0x140709A32`**：事件 `x = 4·dx/W`、`y = −f·2·dy/H`，`f = (−invertYAxis)|1`（关闭 +1、开启 −1）。`TouchTurnInteractControl::$tick` 的公式相同，但运行期控件集里没有它的实例 | `[代码]` `[实测]` |
| 4 | 触屏视角逐级对质（`W=2560`、`H=1494`、灵敏度 `0.5`）：slot 14 入口累加器 `A = k·事件` 逐位吻合（`dx=100` → `173.234192`，`dy=100` → `−148.420197`）；slot 14 输出 `T = 0.4·|A|^1.2` 逐位吻合；每 tick 名义转角 `0.15·T`：`dx=50/100/200/400` → `12.6846/29.1415/66.9496/153.8097°` | `[代码]` `[实测]` |
| 5 | **位移非线性成立**：`turn(200)/turn(100) = 2.2973967`、`turn(100)/turn(50) = 2.2973968`、`turn(400)/turn(100) = 5.2780317 = 4^1.2`，俯仰轴同样；两轴之比 `(2/H ÷ 4/W)^1.2` | `[实测]` |
| 6 | **灵敏度 `^3.6` 成立**：`ctrl_sensitivity2_touch` `0.5 → 0.8` 的转角比 = `2.1121580` = `((0.15+0.6·v₀.₈)/(0.15+0.6·v₀.₅))^3.6`（7 位一致） | `[实测]` |
| 7 | **分母是 `mScreenWidth`/`mScreenHeight`**（与鼠标共用 `setWindowSize` 写入的一对值）：窗口 `2560×1494 → 1280×720` 后 `dx=100` 的事件与转角等于宽窗 `dx=200`（比 `2.2973967`），`dy=100` 的累加器按 `200/720` 取值 | `[代码]` `[实测]` |
| 8 | **反转 Y 轴**：`ctrl_invertmouse_touch:1` 后 `TouchMapper::mYAxisInversionFactor = −1`，俯仰事件与 `Δpitch` 变号（`+24.207° → −21.30°`，后者一拍 `Σg=0.88`），偏航事件与 `Δyaw` 不变 | `[代码]` `[实测]` |
| 9 | `LocalPlayer::turn` 每个 tick 被调用 5–6 次，每次 `0.15·g·T`，`g` 是两次调用之间过去的 tick 小数（`0.02` 的整数倍），一拍之和 `Σg` 实测 `0.88–1.02`（随渲染帧落点变化；另两次已作废的探针运行里到过 `1.06`） | `[代码]` `[实测]` |
| 10 | **`hotbar_only_touch`**：触屏不再转视角（转视角控件不接管任何起点）；模式保持 Touch 时注入鼠标事件走线性分支，**俯仰/偏航 = `0.6999999`**；同样鼠标事件在没有触点时回到键鼠公式（比值 `1.0`）。该分支的灵敏度项是 key 3 选中的那一项（`k = 1403.488`，不是键鼠/触屏的 `1108.699`） | `[代码]` `[实测]` |
| 11 | **静态摇杆**（`ctrl_staticJoystick:1`）：中心 `(384, 822.25) = (0.15W, 0.5508H)`；死区 `25 px`；轴向 `|mMove| = (d−25)/(R−25) + 0.3`，`R−25 = 320.2 px = W/8`；`d=240` 仍为 `0.9706`，斜向同距离更大并在 `1.0` 封顶 | `[代码]` `[实测]` |
| 12 | 摇杆疾跑：`ctrl_sprintonmovement:1` 时指到 `386.7 px` 与 `448.8 px`（`> 1.05R = 362.5`）保持后 `sprint` 置位且 `|mMove| = 1`；双指同帧（摇杆 + 右侧转视角）各自独立生效 | `[代码]` `[实测]` |
| 13 | **`InjectTouchInput` 可用**：结构体布局正确时，反馈模式 `1/2/3` 下返回 `1` 并送达自有窗口和另一进程的窗口（`r01-009`）；模式 `0`（`TOUCH_FEEDBACK_DEFAULT`）初始化就失败 `0/87`。它返回 `87` 的两个来源都已定位：错位的 `POINTER_INFO` 布局，以及 `frameId ≠ 0` 且触点下的窗口属于别的线程/进程。DPI 不感知的进程里合成帧的坐标不缩放（`r01-010`），注入进程必须设为 per-monitor V2。经典 D-pad 布局的选择开关、`Σg` 之外的整形细节：**未定位** | `[实测]` |

---

## 1. 注入通路：从 Win32 指针消息到 `Multitouch`

### 1.1 两条 Win32 入口的可用性 `[实测]`

独立窗口上的对照（[`window_inject_touch_input.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes/window_inject_touch_input.py)，`r01-009`，进程为 per-monitor V2；触点下不是脚本自己建的窗口时脚本中止）：

| 调用 | 结果 |
| --- | --- |
| `InitializeTouchInjection(10, m)` | `m = 1/2/3` 返回 `1`、`GetLastError = 0`；`m = 0`（`TOUCH_FEEDBACK_DEFAULT`）返回 `0`、`GetLastError = 87`，其后的 `InjectTouchInput` 返回 `0/5` |
| `InjectTouchInput`，自有窗口 | DOWN / UPDATE / UPDATE / UP 全部返回 `1`；窗口收到 `WM_POINTERENTER/DOWN/UPDATE/UP/LEAVE`。`pointerId = 1`、`pointerId = 10`（不小于 `maxCount`）、`frameId = 1` 都被接受；是否先建合成设备不改变结果 |
| `InjectTouchInput`，另一进程的窗口 | `frameId = 0`：返回 `1`，子进程窗口在注入后 `28 ms` 收到第一条消息、`45 ms` 收齐。`frameId = 1`：DOWN 与 UP 都返回 `0/87`，`pointerId` 取值无关 |
| `InjectTouchInput`，游戏窗口，不建合成设备（`r01-008`） | 十次调用全部返回 `1`。`0x140098990` 收到 `WM_POINTERDOWN`、`WM_POINTERUPDATE×8`、`WM_POINTERUP`，`lParam` 都等于注入的屏幕坐标 `(1781, 770)`；`wParam` 低位是系统 pointerId `1375`，不是结构体里填的 `pointerId` |
| `CreateSyntheticPointerDevice(PT_TOUCH, 10, NONE)` + `InjectSyntheticPointerInput` | 自有窗口收到同一串消息；另一进程的窗口在注入线程空闲时 `21 ms` 送达、注入线程自己取消息时 `3 ms` 送达（`r01-009`）；游戏会话共注入 `1048` 帧、`0` 帧失败 |

**`87` 的两个来源。** 一是结构体布局：结构体按 `winuser.h` 的 x64 布局是 `POINTER_INFO` 96 字节（`pointerFlags@12`、`hSourceDevice@16`、`hwndTarget@24`、`ptPixelLocation@32`、`PerformanceCount@80`）、`POINTER_TOUCH_INFO` 144 字节、`POINTER_TYPE_INFO` 152 字节。**只断言大小不够**：一份漏掉 `hSourceDevice`/`historyCount` 的错位布局同样凑出 96/144，但 `ptPixelLocation` 落在真正的 `hwndTarget` 槽上，注入直接得到 87；探针因此同时断言字段偏移。二是 `frameId`：触点下的窗口属于别的线程/进程时，非零 `frameId` 直接得到 87；同样的调用对自有窗口却被接受，只在自己窗口上试会漏掉它。本轮调查早先记下的「独立窗口恒 87」出自临时脚本，它们占了两条中的一条或两条（§8）。

**坐标空间。** 两条入口的坐标都按物理屏幕像素给出，注入进程必须先设为 per-monitor V2 感知（`SetProcessDpiAwarenessContext(-4)`），再用 `ClientToScreen` 换算。DPI 不感知的进程里两条入口表现不同（`r01-010`，本机缩放 150%）：注入 `(450, 350)`，`InjectTouchInput` 的触点落在窗口坐标 `(450, 350)`，`InjectSyntheticPointerInput` 的触点落在 `(300, 233)`，即物理 `(450, 350)`——后者不缩放，触点会落到别的窗口上。`UP` 帧的坐标取上一帧 `UPDATE` 的位置（系统把 `WM_POINTERUP` 的位置钳到上一帧）。

### 1.2 窗口过程与指针处理函数 `[代码]` `[常量]`

主窗口（类名 `Bedrock`）的过程是 `0x14007D8B0..0x14007DEAD`：全局监听者 `[0x151D1BF80]`，三张跳转表把消息分到监听者的 vtable（`0x14E6A7020`，无 RTTI）：

| 消息 | 分发目标 | 监听者槽 |
| --- | --- | --- |
| `WM_POINTERUPDATE/DOWN/UP`（`0x245/0x246/0x247`）、`WM_POINTERCAPTURECHANGED/ACTIVATE`（`0x24E/0x24F`） | `0x14007DA06` | `+0x78`（槽 15）= **`0x140098990`** |
| 鼠标左/右/中键、X 键、滚轮（`0x201..0x20C`） | `0x14007D98F` | `+0x80`（槽 16）= `0x140098D60` |
| `WM_MOUSEMOVE`（`0x200`） | `0x14007DDB4` | `+0x98` |
| 键盘（`0x100/0x101/0x104/0x105`） | `0x14007D9DA` | `+0x88` |

调用经 `0x14F0FBAA8` 转发器，参数为 `(监听者, &结果, &消息记录{监听者, hwnd, msg, wParam, lParam})`，返回 `{bool 已处理, 值}`，未处理才进 `DefWindowProcW`。

指针处理函数 `0x140098990..0x140098D52`（`(this, result*, event*)`）：

```asm
0x1400989B8  movzx ebx, word ptr [r8 + 0x18]          ; pointerId = LOWORD(wParam)
0x1400989C4  call [USER32!GetPointerType]              ; IAT 0x14F102D90，全库唯一引用
0x1400989D2  cmp dword ptr [rsp + 0x48], 2             ; 类型 != PT_TOUCH → result = {0, 0}
0x1400989DD..0x140098A17                             ; 槽位 = this+8..+0x38 的 int[12]：
                                                     ;   先按 pointerId 找，找不到用第一个 0
0x140098A28  movsx ecx, ax / sar eax, 0x10            ; POINT = {LOWORD(lParam), HIWORD(lParam)}
0x140098A43  call [USER32!ScreenToClient]             ; hwnd = event+8
0x140098A51  mov eax, dword ptr [r15 + 0x10]          ; msg
0x140098A55  cmp eax, 0x245 → 0x140098B63             ; UPDATE
0x140098A60  cmp eax, 0x247 → 0x140098AEF             ; UP
0x140098A6B  cmp eax, 0x246 → 0x140098A76             ; DOWN；其它消息返回未处理
```

三个分支都先把一条 20 字节记录 `{i16 x, i16 y, u32 0, u16 action, u8 0, u32 slot}` 追加到 `0x151D29EB8` 处的向量（`action`：DOWN `0x101`、UPDATE `0`、UP `1`；满则走 `0x14036D0B0`），然后：

| 消息 | `MouseDevice::feed(dev, action, data, x, y, 0, 0, 0)` | 标志数组 |
| --- | --- | --- |
| DOWN | `action=1, data=1` → `dev._buttonStates[1] = 1` | `byte[0x151D29E7C+slot]=1`、`byte[0x151D29EAC+slot]=1`、`byte[0x151D29E94+slot]=0` |
| UPDATE | `action=0, data=0` → 只更新位置与 `_dx/_dy`、`_firstMovementType` | 无 |
| UP | `action=1, data=0` → `dev._buttonStates[1] = 0` | `byte[0x151D29E88+slot]=1`、`byte[0x151D29EAC+slot]=1`，槽位 id 清 0 |

`dev = 0x151D29F80 + slot·0x38`。

`[实测]`（`r01-008`，在该函数上挂通用 VA detour——三个参数都是整型、返回值走 `eax`——并捕获第三参指向的事件记录）：`InjectTouchInput` 的一次 DOWN、8 次 UPDATE、一次 UP 对应十次命中，`msg` 依次为 `0x246`、`0x245×8`、`0x247`，`lParam` 是 `ScreenToClient` 之前的屏幕坐标；函数把系统 pointerId `1375` 按「找不到就用第一个空槽」放进槽位 0，`Multitouch[0]._x/_y = (1792, 747)`（客户区像素）、`_buttonStates[1] = 1`，UP 后 `_buttonStates[1] = 0`。

### 1.3 `Multitouch`：12 个 `MouseDevice` `[常量]` `[代码]`

`0x151D29F80` 起是 12 个 56 字节的 `MouseDevice`（SDK：`_index@0`、`_x/_y@4/6`、`_dx/_dy@8/0xA`、`_xOld/_yOld@0xC/0xE`、`_buttonStates[5]@0x10`、`_inputs@0x18`、`_firstMovementType@0x30`），与真实鼠标单例 `0x151D29E40` 同型、共用 `MouseDevice::feed`（`0x140361AD0`）。静态初始化在 `0x140373EA6..`（`_index=-1`、位移哨兵 `0xD8F1`）。

`MouseDevice::feed`（`0x140361AD0..0x140361CC5`）：记录 20 字节 `MouseAction` 追加到 `this->_inputs`；`action==0` 为移动，`action!=0` 时 `_buttonStates[action] = data`，`action==1` 置 `_firstMovementType = −1`。

`TouchMapper::$tick`（`0x140707990`）判定「活动触点」的条件是 `dev._buttonStates[1] != 0 || byte[0x151D29E88+slot] != 0`，据此为每个槽位构造 `TouchPoint{id=slot, state, x, y, …}`（state = `byte[0x151D29E7C+slot] ^ 1`：DOWN 当帧 `0 (Triggered)`，之后 `1 (Pressed)`），再对 `TouchControlSet` 中的每个控件调用 `vtable[5](control, queue, set, mYAxisInversionFactor)`，返回活动触点数 `> 0`。

`Multitouch` 的逐帧清理由 `0x140363280` 完成（`TouchMapper` 槽 3 `clearInputDeviceQueue` → `0x140707CA0` → `0x140363280`）：清空 `_inputs` 向量、标志数组 `0x151D29E7C/E88/E90`、每个槽位的 `_index=−1`、`_buttonStates[4]=0`。

**与 harness 的关系** `[代码]`：LeviPilot 的 `input_lock` 正是 hook `MouseDevice::feed` 并丢弃一切非注入喂入，所以开启后会连触点一起丢。本轮所有会话保持 `input_lock=false`、`suppress_cursor_grab=false`、`suppress_focus_pause=false`，`focus_cfg` 的读数记在 JSON 的 `focus_cfg` 字段。

**同一 vtable 的其它槽**：槽 13 `0x1400988E0` 直接 `DefWindowProcW`；槽 16 `0x140098D60` 处理鼠标按键——先 `SetFocus(hwnd)`，忽略 `GetMessageExtraInfo()&0xFFFFFF00 == 0xFF515700` 的消息；当监听者 `vtable[+0xB08]()` 为真且是左键时，把这次点击当作触点 0 喂给 `dev[0]`（`feed(action=1, data=按下/抬起, x, y)`）并置同样的标志数组，即「鼠标左键被转换成触摸」。`vtable[+0xB08]` 的语义未展开 `[推断]`。

---

## 2. 输入模式的切换：`InputHandler::tick` `[代码]`

`0x140355EF0..0x14035A032`（每帧调用，`TouchMapper::$tick` 的运行期返回地址 `0x140355F9E` 落在其中）：

```asm
0x140355F4E  rdi = [rcx+0x2A0] ; rbx = [rcx+0x2A8]      ; mInputDeviceMappers
0x140355F63  xor esi, esi                                     ; 本帧模式 = 0
0x140355F98  call [0x14F0FBAA8]                               ; mapper->tick(queue, map)（槽 5）
0x140355F9E  test al, al / je 下一个                          ; 不为真则跳过
0x140355FAC  call [0x14F0FBAA8]                               ; mode = mapper->getInputMode()（槽 6）
0x140355FB2  test eax, eax / cmovne esi, eax                  ; 非 0 就记入 esi（后者覆盖前者）
0x140355FB9  eax = [rcx+0x308]                                ; mPrimaryGameControllerId
0x140355FE2  call 0x1403712C0(this+0x2C8, &out, &key)         ; state = mPerIdState[id]
0x140355FE7  test esi, esi / je 0x140356053
0x140355FF2  cmp esi, [rax+0x18] / je 0x140356053             ; state->mCurrentInputMode
0x140355FF7  mov dword ptr [rax+0x18], esi                    ; 写入
0x140356020..0x140356051                                  ; 逐个调用 mInputModeHandlers
```

没有迟滞、没有优先级，只有向量顺序。运行期向量顺序（探针读 `InputHandler` 对象得到）与各 `getInputMode`：

| 序号 | vtable | `getInputMode` |
| --- | --- | --- |
| 1 | `0x14E758F90` | `0`（`0x140076C20`：`xor eax,eax; ret`） |
| 2 | `0x14E759000` | `MouseMapper` → `1` |
| 3 | `0x14E8C8F30` | `TouchMapper` 子类：`[this+0x7C]`，由其 `tick`（`0x144359F00`）按来源写 `0/1/2`（触点 `2`，鼠标左键合成的触点 `1`） |
| 4 | `0x14E758EA0` | 手柄 |
| 5 | `0x14E76CFA0` | `TouchMapper` → `2`（`0x140159BB0`：`mov eax, 2; ret`） |
| 6–7 | `0x14E758CE0`、`0x14E8C8C10` | 后者 `tick` 是 `0x140076C20`，恒返回 0 |

`[实测]` 时间线（诊断会话）：DOWN 后 20 ms 槽位 `_x/_y` 已是客户区像素（`2048, 747`），50 ms 后 `mPerIdState[0].mode = 2`；UPDATE 帧持续到达时保持 `2`；约 200 ms 没有新帧后槽位 `_buttonStates[1]` 归 0、活动计数归 0，下一次只有鼠标输入时模式回到 `1`。

`r01-008`（旧接口，期间硬件鼠标/键盘事件 `0` 次）：注入前模式 `1`；DOWN 后约 `0.2 s` 读到 `2`；UP 后 `0.4 s` 与 `1.4 s` 仍是 `2`——触点抬起不会自己把模式切回键鼠，要等下一个活动的 Mapper。同一次实验的预跑期间有硬件鼠标移动，UP 后 `0.4 s` 已是 `1`。

`ClientInputHandler::isTouchGameplayAllowed`（`0x14434DE00`，`IClientInstance` 槽 `+0x850`）：主控制器 id 为 −1 → 假；`mPerIdState[id].mCurrentInputMode != 2` → 假；否则返回 `!Options::getHotbarOnlyTouch()`（`Options vtable[+0x288] = 0x140FB63E0`）。

---

## 3. 触屏视角：控件侧公式与逐级对质

### 3.1 事件：`x = 4·dx/W`、`y = −f·2·dy/H` `[代码]`

`TouchMoveAndTurnInteractControl::$tick`（`0x140708A60`，vtable `0x14E76D010` 槽 5）的转视角分支 `0x140709A32..0x140709B5D`：

```asm
; 找到 id == mActiveTurnPointerId(+0x550)、state == Pressed 且在区域内的触点后
0x140709AC2  movss dword ptr [rsi + 0x59C], xmm11      ; mTurnTouchX = x
0x140709ACB  movss dword ptr [rsi + 0x5A0], xmm12      ; mTurnTouchY = y
0x140709AD4  movaps xmm2, xmm11
0x140709AD8  subss xmm2, dword ptr [rsi + 0x5C4]       ; dx = x − mTurnTouchPrevX
0x140709AE0  mulss xmm2, dword ptr [4.0f]              ; 4·dx
0x140709AE8  movaps xmm0, xmm12
0x140709AEC  subss xmm0, dword ptr [rsi + 0x5C8]       ; dy = y − mTurnTouchPrevY
0x140709AF4  addss xmm0, xmm0                          ; 2·dy
0x140709AFB  cvtsi2ss xmm3, dword ptr [rbp + 0x2C]     ; yAxisInversionFactor（第 4 参）
0x140709B00  mulss xmm3, xmm0                          ; f·2·dy
0x140709B07  (x ≠ 0 || y ≠ 0) 才做除法：
0x140709B18  cvtsi2ss xmm0, dword ptr [rsi + 0x48]     ; mScreenWidth
0x140709B1D  divss xmm2, xmm0                          ; x = 4·dx / W
0x140709B21  xorps xmm3, dword ptr [0x80000000]        ; 取负
0x140709B2B  cvtsi2ss xmm0, dword ptr [rsi + 0x4C]     ; mScreenHeight
0x140709B30  divss xmm3, xmm0                          ; y = −f·2·dy / H
0x140709B34  movss dword ptr [rsi + 0x5C4], xmm11      ; prev = 当前
0x140709B3D  movss dword ptr [rsi + 0x5C8], xmm12
0x140709B53  mov byte ptr [rsp + 0x20], 2              ; 第 5 参
0x140709B4B  mov dword ptr [rsp + 0x28], -1            ; 第 6 参
0x140709B58  mov rcx, rdi / mov dl, 1                  ; queue, DirectionId::Turn
0x140709B5D  call 0x14034DF90                          ; InputEventQueue::Direction
```

`TouchTurnInteractControl::$tick`（`0x1406EDA60..0x1406EE7EF`）的四个发射点（状态 `Deciding/Turn/Hold` 及 Turn 态的重新接管）是同一套算式：`4·dx`（`0x14E6A0F60`）、`f·2·dy`、`x /= mScreenWidth`、`y ^= 0x80000000; y /= mScreenHeight`。两个控件是各自内联的同源代码，不共用函数。

`0x14034DF90` 把事件写进环形队列：`{byte 类型 3 (Direction), byte 第 5 参, u32 DirectionId, float x, float y, u32 0, …, int 第 6 参 @+0x30, bool 第 7 参 @+0x34}`，56 字节。

`f` 的来源：`TouchMapper::$setMapping`（`0x1406FDF90`）开头 `movzx eax, byte ptr [r9+0x200]`（`TouchInputMapping::invertYAxis`）→ `neg eax` → `or eax, 1` → `mov [rcx+0x58], eax`（`0x1406FDFEC..0x1406FDFF9`），即关闭 `+1`、开启 `−1`——与 `MouseMapper` 的 `(b−1)|1` 符号相反，因为这里的 `y` 还要再取一次负。`clearMapping`（`0x1407078C0`）把它复位为 `1`。`[实测]` `invert=0` 会话读到 `+1`，`invert=1` 会话读到 `−1`。

`W/H` 的来源：`TouchMapper::$setWindowSize`（槽 9，`0x140707D90`）写 `this+8/+0xC`、`mTouchControlSet+0x40/+0x44`，并对控件集里每个控件写 `+0x48/+0x4C`——与鼠标路径 `MouseMapper::$tick` 用的 `mScreenWidth` 是同一个 `setWindowSize` 维护的一对值。没有除以 GUI 缩放或 DPI 的痕迹。

接管规则 `[代码]` `[实测]`：新触点在 `0x14070ACB1..0x14070AD20` 被接管（`+0x550 = id`，`mTurnTouchX0/Y0(+0x5B4/+0x5B8)` 与 prev 置为当前各自坐标，`mTurnState(+0x544) = 1 (Deciding)`），移动后进入 `4 (Move)`。接管在 DOWN 当帧发生；**起点在 `(0.80W..0.85W, 0.5H)` 的触点不会被接管**（五个备选起点里只有这两个被拒），吃掉它的 HUD 元素未定位。探针因此在 DOWN 后先核对 `mActiveTurnPointerId != −1`，被拒就换下一个起点。

### 3.2 slot 14/15：`0.15·0.4·|A|^1.2` 与每拍 `Σg` `[代码]`

slot 27（`0x1404C02B0`）把 `Turn` 事件累加进 `[this+0x38]`（偏航）与 `[this+0x34]`（俯仰）；slot 15（`0x1404B91F0`）乘 `k = 9600·(0.15+0.6v)³` 后累进 `[this+0x84]`（俯仰轴）与 `[this+0x88]`（偏航轴）；slot 14（`0x1404BF490`）在 `a2 == a3` 时写 `T = sign·0.4·|A|^1.2/(a2+1)` 到 `[this+0x8C/+0x90]` 并清累加器；slot 15 的触屏分支每个渲染帧调用 `LocalPlayer::turn({g·T.pitch·0.15, g·T.yaw·0.15})`，`g = min(3, (c+n) − [this+0x94])`，`[this+0x94] = c+n`。

`v` 来自 `Options::vtable[+0x1B8] = 0x140FB5BA0`：取 OptionID `0x18D` 的最上层选项，在按 `InputMode` 的表里用 FNV-1a(key) 查，命中返回该项，否则返回选项基值。slot 15 传入的 key：键鼠 `1`、触屏 `2`、触屏 + `hotbar_only_touch` `3`。`v = 0.81·(1.1·S)^0.6125`，`S=0.5` 时 `v = 0.5616389`、`k = 1108.6988525390625`；`S=0.8` 时 `k = 2067.37353515625`。

### 3.3 位移非线性 `[实测]`

条件：`W=2560×1494`、`ctrl_sensitivity2_touch = 0.5`、`ctrl_invertmouse_touch = 0`、`ctrl_hotbarOnlyTouch = 0`、起点 `(0.70W, 0.5H)`、模式全程 `2`、手势期间硬件鼠标/键盘事件 `0`。每个手势：DOWN → 0.15 s 零位移心跳帧 → 一次跳变 → 0.25 s 心跳帧 → UP。

| 像素 | slot 14 入口 `A = k·事件` | 期望 `k·4·d/W` 或 `k·(−2·d/H)` | slot 14 输出 `T`（下一拍入口读到） | `0.15·T`（每 tick 名义转角） |
| --- | --- | --- | --- | --- |
| `dx=50` | `86.617096` | `86.617096` | `84.563789` | `12.684568` |
| `dx=100` | `173.234192` | `173.234196` | `194.276581` | `29.141487` |
| `dx=200` | `346.468384` | `346.468391` | `446.330383` | `66.949557` |
| `dx=400` | `692.936768` | `692.936783` | `1025.397949` | `153.809692` |
| `dy=50` | `−74.210098` | `−74.210099` | `−70.245049` | `−10.536757` |
| `dy=100` | `−148.420197` | `−148.420197` | `−161.380737` | `−24.207111` |
| `dy=200` | `−296.840393` | `−296.840395` | `−370.755585` | `−55.613338` |

比值（`0.15·T` 之间）：

| 比值 | 实测 | 模型 |
| --- | --- | --- |
| `yaw(200)/yaw(100)` | `2.2973967` | `2^1.2 = 2.2973967` |
| `yaw(100)/yaw(50)` | `2.2973968` | `2^1.2` |
| `yaw(400)/yaw(100)` | `5.2780317` | `4^1.2 = 5.2780316` |
| `pitch(200)/pitch(100)` | `2.2973968` | `2^1.2` |
| `pitch(100)/pitch(50)` | `2.2973966` | `2^1.2` |
| `pitch(100 px)/yaw(100 px)` | `0.8306` | `(2/H ÷ 4/W)^1.2 = 0.8568^1.2 = 0.8308` |

静态模型对 `0.15·T` 的预测：`dx=100` → `29.1414797`，实测 `29.141487`（相对差 `2.5e-7`）。

状态角的最终变化（`Δyaw`/`Δpitch`，取自 `state`）：`dx=100/200/400/50` → `29.141464 / 68.288834 / 153.809662 / 12.684578`；`dy=100/200/50` → `24.207092 / 55.613342 / 9.947754`（最后一个撞到俯仰上限 `89.9°`：`79.9522 → 89.9000`）。`Δpitch = −turn.x`：手指向下滑是低头。拖动向右 → `Δyaw` 为正。

### 3.4 灵敏度 `^3.6` `[实测]`

`ctrl_sensitivity2_touch = 0.8` 会话（其余条件同 §3.3）：

| 量 | `S=0.8` | `S=0.5` | 比值 | 模型 |
| --- | --- | --- | --- | --- |
| `A`（`dx=100`） | `323.0271` | `173.234192` | `1.8648` | `k(0.8)/k(0.5) = 2067.3735/1108.6989` |
| `0.15·T`（`dx=100`） | `61.551425` | `29.141487` | **`2.1121580`** | `((0.15+0.6·0.7490)/(0.15+0.6·0.5616))^3.6 = 1.2308405^3.6 = 2.1121581` |
| `0.15·T`（`dx=200`） | `141.408050` | `66.949557` | `2.1122` | 同上 |

`0.15·T`（`dx=200`）/`0.15·T`（`dx=100`）在 `S=0.8` 下同样是 `2.2973967`：灵敏度只改 `k`，非线性指数不变。`dy=100` 的 `A = −276.756836 = k(0.8)·(−200/1494)`。

### 3.5 反转 Y 轴 `[实测]`

`ctrl_invertmouse_touch = 1` 会话：`TouchMapper::mYAxisInversionFactor = −1`。

| 量 | 反转关闭 | 反转开启 |
| --- | --- | --- |
| `A`（`dx=100`） | `173.234192` | `173.234192` |
| `A`（`dy=100`） | `−148.420197` | `+148.420197` |
| `T`（`dy=100`） | `−161.380737` | `+161.380737` |
| `Δpitch`（`dy=100`） | `+24.207092` | `−21.302002`（该拍 `Σg = 0.88`，名义 `−24.207111`） |
| `Δyaw`（`dx=100 / 200`） | `29.141464 / 68.288834` | `29.141479 / 68.287827` |

### 3.6 窗口宽度 `[实测]`

同一会话内把窗口还原并改成 `1280×720` 客户区（游戏经 `WM_SIZE` 重设尺寸，控件 `+0x48` 读回 `1280`），之后最大化恢复：

| 量 | 宽窗 `2560×1494` | 窄窗 `1280×720` | 关系 |
| --- | --- | --- | --- |
| `A`（`dx=100`） | `173.234192` | `346.468384` | `×2`（`4·100/1280`） |
| `0.15·T`（`dx=100`） | `29.141487` | `66.949557` | 等于宽窗 `dx=200`，比 `2.2973967` |
| `A`（`dy=100`） | `−148.420197` | `−307.971924` | `k·(−200/720)` |
| `0.15·T`（`dy=100`） | `−24.207111` | `−58.125233` | 比 `2.4008`，模型 `(1494/720)^1.2 = 2.4014` |
| 恢复 `2560×1494` 后 `0.15·T`（`dx=100`） | — | `29.141488` | 回到宽窗值 |

窄窗 `dy=100` 时俯仰已在上限 `89.9°`，状态角不变而 `turn` 调用照常发出（`Σturn = −53.474223`）。

### 3.7 每拍 `Σg` `[实测]`

`LocalPlayer::turn` 的入参序列（`dx=100`，一拍内）：`5.245255, 4.662745, 5.245255, 4.079791, 5.245699, 4.662745`，各除以 `29.141487` 得 `g = 0.18, 0.16, 0.18, 0.14, 0.18, 0.16`。本轮全部手势的 `g` 都落在 `{0.14, 0.16, 0.18, 0.20}`，`Σg` 落在 `0.88–1.02`：同一拍里帧数与落点不同，`Σg` 就不同（`dy=200` 在反转会话里只有 5 帧，`0.16+0.18+0.16+0.18+0.20 = 0.88`）。因此：

- 累计量（`Σ LocalPlayer::turn` 入参、状态角）= `0.15·T·Σg`，带 `±6%` 左右的抖动（`dx=200`：`Σg=1.02` → `68.288838`；`dx=400`：`1.00` → `153.809696`；`dy=100`：`1.00` → `24.207111`）。
- 比值与模型对质用 `0.15·T`（`T` 是 slot 14 实际写出的值，不是由 `A` 推算）。

---

## 4. `hotbar_only_touch`：`0.7f` 俯仰因子 `[代码]` `[实测]`

`ctrl_hotbarOnlyTouch = 1` 会话：

| 手势 | 模式（前 / 按住时 / 后） | `turn` 入参 | `Δyaw` / `Δpitch` |
| --- | --- | --- | --- |
| 触屏 `dx=100`（五个起点） | — | 无：转视角控件不接管任何起点 | `0 / 0` |
| 触点按住 + `mouse_event(100, 100)` | 2 / 2 / 2 | `(−11.512985, +16.447123)`，每拍 1 次 | `16.447128 / 11.512970` |
| 触点按住 + `mouse_event(100, 0)` | 2 / 2 / 2 | `(0, +16.447123)` | `16.447113 / 0` |
| 触点按住 + `mouse_event(0, 100)` | 2 / 2 / 2 | `(−11.512985, 0)` | `0 / 11.512985` |
| 无触点 + `mouse_event(100, 100)` | 2 / — / 1 | `(−12.992565, +12.992565)` | `12.992554 / 12.992569` |

- 触屏拖动不再转视角：`isTouchGameplayAllowed()` 为假，累加器与 slot 14 都没有输入。
- 触点按住时鼠标事件走 slot 15 的线性分支（没有 slot 14，每拍一次 `turn`）：`Δyaw = 0.3·k₃·100/2560 = 16.447123`，`Δpitch = 0.7 × 16.447123 = 11.512986`，**俯仰/偏航 = `0.6999999`**。
- 这里的 `k₃ = 1403.488`：key 3 在按模式表里命中的不是键鼠/触屏那一项（`1108.699`），由 `k₃` 反推 `v ≈ 0.628`。按 `InputMode` 编号它应是手柄项 `[推断]`，其派生曲线未读出。
- 无触点时鼠标一动模式就回到 `1`，`turn = (−12.992565, +12.992565)`：键鼠公式，两轴同比值 `1.0`。

---

## 5. 静态摇杆 `[代码]` `[实测]`

条件：`ctrl_staticJoystick = 1`、`ctrl_sprintonmovement = 1`（仅疾跑探测）、`W=2560×1494`。先做一次左下区域的拖动读出 `mMoveTouchX0/Y0 = (384, 822.25)`（与按下点无关，`384 = 0.15W`，`822.25 = 0.5508H`），再从中心出发做径向拖动：DOWN 于中心 → 0.15 s 心跳帧 → 一次 UPDATE 到终点 → 保持 0.3 s → 读 `state.input` → UP。

### 5.1 轴向响应

| 距离 `d` | `mMove`（`y+`，手指向下） | `mMove`（`x+`，手指向右） | `(d−25)/320.2 + 0.3` |
| --- | --- | --- | --- |
| 12 | `(0, 0)` | `(0, 0)` | 死区 |
| 40 | `(0, −0.34606)` | `(−0.34684, +0.00229)` | `0.3468` |
| 80 | `(0, −0.47097)` | `(−0.47175, +0.00170)` | `0.4717` |
| 120 | `(0, −0.59587)` | `(−0.59665, +0.00151)` | `0.5966` |
| 160 | `(0, −0.72078)` | `(−0.72156, +0.00141)` | `0.7215` |
| 200 | `(0, −0.84569)` | `(−0.84647, +0.00135)` | `0.8463` |
| 240 | `(0, −0.97059)` | `(−0.97138, +0.00131)` | `0.9712` |

线性拟合（`d ≥ 40` 的 `y+` 列）：斜率 `0.0031227 /px`（`1/斜率 = 320.2 px = W/8`），截距 `0.22115`。按「死区 `D`、抬升 `L`」写法 `L = 截距 + D·斜率`：取 `D = 25` 得 `L = 0.2992`。即 `|mMove| ≈ (d − 25)/(R − 25) + 0.3`，`R = 345.2`，实测比该式（表中末列）低约 `0.0007`。符号与 [`input-joystick-strafe-12651.md`](input-joystick-strafe-12651.md) §2 的约定一致：`mMove.x` 正 = 左、负 = 右（手指向右得 `−0.347`），`mMove.y` 正 = 前、负 = 后（手指向下得 `−0.346`）。`x+` 行里 `0.0013–0.0023` 的 `y` 分量来自中心纵坐标的小数部分（`822.25` 取整为 `822`，差 `0.25 px`）。

亚单位慢走成立：`d=80` 时 `|mMove| = 0.471`，`d=200` 时 `0.846`，都不归一化到 1。

### 5.2 斜向增幅

| `d` | 轴向 `|mMove|` | 45° `|mMove|` | 增幅 |
| --- | --- | --- | --- |
| 40 | `0.3461` | `0.3507` | `+1.3%` |
| 80 | `0.4710` | `0.4899` | `+4.0%` |
| 120 | `0.5959` | `0.6315` | `+6.0%` |
| 160 | `0.7208` | `0.7732` | `+7.3%` |
| 200 | `0.8457` | `0.9123` | `+7.9%` |
| 240 | `0.9706` | `1.0000` | 封顶 |

同一距离下斜向的幅度比轴向大，说明整形不是「先取模长再缩放」的径向对称映射；输出以 `1.0` 封顶（`d=240` 的斜向为 `(−0.70753, −0.70668)`）。完整形状未读出（见 §8）。

### 5.3 疾跑环与双指

- 指到 `386.7 px`（`1.12R`）与 `448.8 px`（`1.30R`）各保持 `0.8 s`：`sprint = true`，`mMove = (0, −1.00000)`。静态候选条件 `mSprintOnMovement() && d > 1.05·R = 362.5 px` 与此一致；计时阈值未读出。
- 双指同帧：帧 1 两指同时 DOWN（指 0 在摇杆中心，指 1 在 `(0.70W, 0.5H)`）；帧 2 指移到中心上方 `160 px`、指 1 右移 `100 px`。保持期间 `mMove = (0, +0.72234)`（= 前推 `160 px` 的 `0.7208` 量级）、`w` 位为真，同时视角事件累加器 `A = 173.234192`（= 单指 `dx=100`），`Δyaw = 28.55809`（`Σg = 0.98`）。两个触点互不干扰。

---

## 6. 没有做到的：经典 D-pad 双指

`ctrl_usetouchjoypad = 1`（存档属性 `options.usetouchpad`）重启后，`TouchControlSet` 的 22 个控件类别与默认布局完全相同（`16 × TouchGlyphButtonControl`、`1 × TouchTextButtonControl`、`3 ×` vtable `0x14E76CF00`、`1 ×` vtable `0x14E758CA0`、`1 × TouchMoveAndTurnInteractControl`），没有 `TouchTurnInteractControl`，也没有出现 D-pad 的八个方向格。左下象限 `11×10` 共 `110` 个网格点的单指按住（每点 0.12 s）没有任何方向位或单位移动向量。

因此 [`touch-joystick-dpad-12651.md`](touch-joystick-dpad-12651.md) §6 的 D-pad 几何与「角格 + 边格同时按下 → `26.565°`」在本机仍是**纯静态**结论：既不知道 Windows 版如何选用经典 D-pad 布局（二进制里只有 UI 绑定名 `setControlScheme`/`getControlScheme`/`touchControlScheme`），也就无从实测。注入侧的双指能力本身已由 §5.3 证明。

---

## 7. 实机对质汇总 `[实测]`

探针 `r01-005`：六个会话（`base`、`sens08`、`invert`、`hotbar`、`joy`、`dpad`）全部 `exit 0`，游戏均为前台窗口，共注入 `1048` 帧、`0` 帧失败，每个手势期间硬件鼠标/键盘事件 `0` 次，hook 环无丢失。`options.txt` 被改写的五个键（`ctrl_sensitivity2_touch`、`ctrl_invertmouse_touch`、`ctrl_hotbarOnlyTouch`、`ctrl_sprintonmovement`、`ctrl_usetouchjoypad`）在会话结束后按字节恢复，读回值与原值相同（`0.5 / 0 / 0 / 0 / 0`）。

| 会话 | 改动的选项 | 关键读数 |
| --- | --- | --- |
| `base` | 无 | §3.3、§3.6、§3.7 |
| `sens08` | `ctrl_sensitivity2_touch:0.8` | §3.4 |
| `invert` | `ctrl_invertmouse_touch:1` | §3.5 |
| `hotbar` | `ctrl_hotbarOnlyTouch:1` | §4 |
| `joy` | `ctrl_sprintonmovement:1` | §5 |
| `dpad` | `ctrl_usetouchjoypad:1` | §6 |

每个会话开头都做一次「唤醒」触点（DOWN + 心跳 + UP），六个会话读回的模式都是 `2`。

补充探针（同一账本）：`r01-008`（[`verify_legacy_touch.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes/verify_legacy_touch.py)，一个会话，不建合成设备、不改选项，游戏前台，硬件输入 `0` 次）只验证旧接口能否让游戏进入 Touch；`r01-009`/`r01-010`（[`window_inject_touch_input.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes/window_inject_touch_input.py)，不启动游戏，per-monitor V2 与 DPI 不感知各一次）对照两条入口在临时窗口上的返回值与送达。`r01-006`/`r01-007` 是同一脚本的早先版本，结论被 `r01-009`/`r01-010` 覆盖。

---

## 8. 勘误（对前两份触屏文档）

| 被更正的说法 | 出处 | 现结论 | 依据 |
| --- | --- | --- | --- |
| 「Mapper 家族 vtable 槽 10 是基类 `setWindowSize`（`0x140352BB0`）」 | `touch-joystick-dpad-12651` §1 | 槽 10 是 `InputDeviceMapper::setBindingMode`；`setWindowSize` 在槽 9（基类 `0x140352BA0`，`TouchMapper` 覆写 `0x140707D90`） | §3.1 |
| 「触屏视角前端 = `TouchTurnInteractControl::$tick`」 | `touch-joystick-dpad-12651` §5.1 | 现行布局的转视角控件是 `TouchMoveAndTurnInteractControl::$tick` 的分支 `0x140709A32`；两者公式相同，但前者在运行期没有实例 | §3.1 |
| 摇杆「`m = (min(dist,R)−25)/(R−25)`」即输出 | 同上 §5.2 | 输出还要加轴向 `0.3` 的抬升并对斜向增幅；`2560×1494` 下 `R−25 = 320.2 px`（`W/8`），不是 `306/3 = 102` 那套假设的尺寸 | §5 |
| 「摇杆原点写入点未定位，`mStaticJoystick` 决定原点」 | 同上 §5.3、§8 | `ctrl_staticJoystick=1` 时原点实测为固定中心 `(0.15W, 0.5508H)`，与按下点无关；写入指令仍未定位 | §5 |
| 「`ctrl_hotbarOnlyTouch=1` 重启后 `0.7` 仍不生效，只有静态证据」 | `touch-input-turn-12651` §0 #8、§7 | 在 `InputMode::Touch` 下该因子生效：俯仰/偏航 = `0.6999999`；生效的前提是模式为 Touch（触点按住）而不是单靠选项；该分支的灵敏度项不是键鼠那一项 | §4 |
| 「鼠标 `mMove.x` 正 = 左」与 harness 的 `a/d` 读数 | `input-joystick-strafe-12651` §2 | 游戏约定不变（手指向右 → `mMove.x < 0`）；harness `state.input.a/d` 的模拟分量按 `moveX < −0.01 / > 0.01` 判左右，与该约定相反，键盘路径靠数字位掩盖了这个差异。本轮只读 `move_x/move_y`，未改 `mod/` | §5.1 |
| 派发单锚点「`Multitouch::_inputs` 在 `0x151D29EC0`」 | 本轮派发单 | `0x151D29EC0` 是该向量的写游标（`end`），向量对象在 `0x151D29EB8`（`begin/end/cap` 相邻） | §1.2 |
| 本轮早先的工作记录「`InjectTouchInput` 对独立测试窗口恒返回 87，ctypes 与 C# 一致」 | 调查过程中的临时脚本 | 布局正确且 `frameId = 0` 时，它对自有窗口、另一进程的窗口和游戏窗口都成功；87 来自错位的结构体布局或非零 `frameId`，C# 那份换成干净绑定后同样成功 | §1.1 |

---

## 9. 未定位（`unresolved`）

| 项 | 已确认 | 缺什么 |
| --- | --- | --- |
| 旧接口早先的 87 记录 | 布局正确且 `frameId = 0` 时，自有窗口、另一进程的窗口、游戏窗口都成功 | 早先报 87 的临时脚本没有全部保留：现存的一份布局错位、一份 `frameId = 1`；C# 那份的原绑定错在哪未查 |
| 合成触点的自动抬起 | 约 `0.1–0.2 s` 不刷新即被抬起 | 系统侧的精确超时与状态转移 |
| 转视角控件的「盲区」 | `(0.80W..0.85W, 0.5H)` 起点不被接管 | 吃掉触点的 HUD 元素（控件集里 vtable `0x14E758CA0` / `0x14E76CF00` 的候选） |
| 摇杆整形 | 轴向 `+0.3`、斜向增幅、`1.0` 封顶 | `0x14070BDD9..0x14070BE99` 内联修正的完整形状 |
| 摇杆疾跑计时 | `> 1.05R` 保持后置位 | `mStartTimeMovingOutsideMaxZone(+0x580)` 的阈值 |
| key 3 的灵敏度项 | `k₃ = 1403.488`（`v ≈ 0.628`） | 按模式表里命中的项与它的派生公式 |
| 经典 D-pad 布局 | `ctrl_usetouchjoypad=1` 无效 | 布局选择开关；双指 `26.565°` 实测 |
| 监听者 `vtable[+0xB08]` | 为真时鼠标左键被转换成触点 0 | 该谓词的语义 |
| `Multitouch::_inputs` 的读者 | 三个写入者 | 谁消费这 20 字节记录（`0x14008A880..0x14008D4EA` 未展开） |

---

## 10. 边界

- 主线探针只 hook 了参数全为整型的四个函数（`TouchMapper::$tick`、`TouchMoveAndTurnInteractControl::$tick`、slot 14、`LocalPlayer::turn`）；slot 15 因第二参是 `xmm1` 浮点仍未 hook，其触屏分支的 `g` 是从 `turn` 入参反推的。补充探针 `r01-008` 只多 hook 了 `0x140098990`。
- 旧接口（`InitializeTouchInjection` + `InjectTouchInput`）只验证到「让游戏进入 `InputMode::Touch`」这一步；§3–§5 的视角与摇杆各项都用合成指针设备测得，没有用旧接口重测。两条入口进入的是同一个 `0x140098990`。
- 通用 VA detour 安装时要挂起全部线程，偶发死锁（本轮一次：游戏失去响应，只能对该实例 `--force-stop`）。探针因此每个会话只装一次四个 hook，超时视为会话失败后重试一次。
- 视角手势只测了「DOWN → 一次跳变 → UP」；连续多帧拖动的叠加、多指同时拖动视角未测。
- 窗口尺寸只测了 `2560×1494` 与 `1280×720` 两档；没有测 GUI 缩放或 DPI 变化。
- 摇杆只在 `2560×1494`、静态模式下测了 `y+`、`x+` 与 45° 三个方向；左手、摇杆可见性、其它尺寸未测。
- 触屏 HUD 的 22 个控件里，16 个 `TouchGlyphButtonControl` 与另外 4 个未知类控件的布局与按压未逐个探测。
- 本轮未改 `mod/`、`driver/`、`tests/`。

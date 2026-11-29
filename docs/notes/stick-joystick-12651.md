# 手柄摇杆前端与触屏虚拟摇杆整形、疾跑、动态原点（1.26.51.01）

> 版本：`Minecraft.Windows.exe` `1.26.51.01`（LeviLamina `26.51.7`，`image_base = 0x140000000`）。
> 证据约定：`[代码]` 反汇编/反编译的控制流与数据流；`[常量]` vtable、结构布局、常量、注册点；`[实测]` LeviPilot 运行期 VA hook（`allow_hook_va=1`）、内存读取与 Win32 合成指针注入；`[推断]` 由直接证据补出的环节；`unresolved` 为未定位。
> 复现脚本：[`verify_stick_joystick.py`](../../skills/bedrock-re/findings/1.26.51.01/cases/stick-joystick-12651/probes/verify_stick_joystick.py)（账本探针 `r01-002`，退出码 0，36/36 项自检通过）。原始数据：gitignored `out/stick-joystick-1.26.51.01.json`，本文所有 `[实测]` 数字取自该文件；§2.2 另引用前置案例的 `out/touch-live-verify-1.26.51.01.json`。
> 前置：[`input-joystick-strafe-12651.md`](input-joystick-strafe-12651.md)、[`touch-joystick-dpad-12651.md`](touch-joystick-dpad-12651.md)、[`touch-live-verify-12651.md`](touch-live-verify-12651.md)、[`touch-fps-limit-12651.md`](touch-fps-limit-12651.md)。§4 含对前两份触屏文档的勘误。
> **硬件边界**：本机没有手柄，也没有触摸屏。手柄的每个数值都读自二进制（`[代码]`/`[常量]`），运行期只读取了选项表与映射表；触屏数据全部来自 Win32 合成指针设备。

---

## 0. 结论摘要

| # | 结论 | 证据 |
| --- | --- | --- |
| 1 | **手柄摇杆的归一化不在 mapper，而在 `GameControllerHandler_GameCore::refresh(bool)`**（vtable `0x14E6A6380` 槽 2，`0x14008A880`）：左摇杆逐轴调 `normalizeAxis(v, 0.2395398f)`（`0x14008E4D0`），右摇杆调径向 `normalizeAxes(x, y, 0.397763f)`（`0x14008E510`）。两者都是「模长减死区后线性重标到满偏转」，没有幂次或指数曲线 | `[代码]` `[常量]` |
| 2 | 死区几何：**左摇杆（移动）是逐轴（方形）死区**，**右摇杆（视角）是径向（圆形）死区**。`0.2395398f = 7849 / 32767`（`0x3E7549EB @ 0x14E6A5658`）；`0.397763f` 是字面量（`0x3ECBA797 @ 0x14E6A565C`），来源未定 | `[常量]` |
| 3 | `GamePadMapper::$setMapping`（`0x140346910`）把 `stickBindings` 写成 `DirectionAttributes{stickId → direction, xAxis, yAxis, raiseTurnEvents}`：`xAxis = invertX ? −1 : +1`、`yAxis = invertY ? −1 : +1`、`raiseTurnEvents = (stickId == turnStickId)`。运行期：**stick 0 → `Move`（x −1，y +1）；stick 1 → `Turn`（x +1，y +1，raise）** | `[代码]` `[实测]` |
| 4 | `_handleStickEvent`（`0x14034C150`）对每条绑定发 `Direction(id, xAxis·x, yAxis·y)`；带 raise 的绑定只把 `(xAxis·x, yAxis·y)` 存进 `mStickTurnData[controller].lastTurnStickPos`，不发 `Turn` | `[代码]` |
| 5 | **视角**：`GamePadMapper::$tick`（`0x140349430`）尾部每帧对每个 `mStickTurnData` 发一次 `Turn(x·dt·0.45f, y·dt·0.45f)`，`dt` 是相邻两次 `tick` 的 `steady_clock` 秒差；slot 27 累加，slot 15 的 `key == 3` 分支 `turn({0.7·0.3·k·Σy, 0.3·k·Σx})`。**每帧 Δyaw = 0.135·k₃·xAxis·r_x·dt，Δpitch = −0.0945·k₃·yAxis·r_y·dt** | `[代码]` |
| 6 | `k₃ = 1403.4873` 来自 `getGameSensitivity(3)` 读到的 OptionID `0x18D` key 3 项 `0x3F20C49C = 0.628f`——那是 builder `0x14091F240` 给三种输入模式播下的**种子值**（定义点 `0x1420E84FE`）。存档滑条为默认 `0.5` 时键鼠/触屏项被曲线刷新成 `0.5616`，手柄项仍是种子；存成 `0.8` 后手柄项才变成 `0.748998 = 0.81·(1.1·0.8)^0.6125` | `[代码]` `[常量]` `[实测]` |
| 7 | 满偏转速（右摇杆原始读数 `±1`）：**偏航 189.47 °/s、俯仰 132.63 °/s**（每 tick 9.47° / 6.63°），比例恒为 `0.7`；`k` 随手柄灵敏度按 `9600·(0.15 + 0.6v)³` 变化 | `[代码]` |
| 8 | `ctrl_invertmouse_gamepad:1` **不改变** mapper 里的摇杆绑定（两根摇杆的 x/y 轴符号都不变）；手柄反转 Y 的消费点 `unresolved` | `[实测]` |
| 9 | **触屏整形闭式**：`calibrateMoveDelta`（独立函数 `0x1407089A0..0x140708A53`，`tick` 内另有逐指令一致的内联副本 `0x14070BDD9..0x14070BE96`）：对摇杆向量 `v`（模 `m`，单位向量 `u`），**`out = −( v·(1 − 0.3·|u_c|) + 0.3·u_c )`（逐分量 c）**。轴向即 `0.7m + 0.3`，45° 即 `0.7879m + 0.3`。前置会话 21 点与本次 41 点全部逐位复现，最差残差 `6e-8`（1 ULP） | `[代码]` `[实测]` |
| 10 | **半径 R 与静态中心来自 `mDefaultMoveStickArea()`**（lambda `0x14436FD00`）：边长 `0.5·stick_size·frame_a·H`，中心 `(stick_x·W, stick_y·frame_a·H + (frame_b + 1 − frame_a)·H/2)`，`H` 是 `GuiData` 的高（本机 `1495`，比客户区高多 1）。`2560×1494` ⇒ 区域 `[10.25, 757.75] × [448.5, 1196]`，**`R = 249.1667 px`**，中心 `(384, 822.25)` | `[代码]` `[实测]` |
| 11 | **`mArea()` 是整屏 `[0, 2560] × [0, 1494]`**（lambda `0x14436C860` 返回布局对象里存的矩形）。动态模式下摇杆接管左半屏 `[0, 1280] × [0, H]`，右半屏归转视角；进入 Move 状态后指针只要还在 `mArea()` 内就继续跟踪。静态模式的接管区是默认摇杆区本身 | `[代码]` `[实测]` |
| 12 | **原点**：动态模式 = 落点（`0x14070A6B3/BC` 写入），之后不再改写——不跟随、不钳制；静态模式 = 默认摇杆区中心（`0x14070B720/734`、`0x14070B5E7/5FB`） | `[代码]` `[实测]` |
| 13 | **疾跑没有保持计时**：`mStartTimeMovingOutsideMaxZone(+0x580)` 在本版控件代码里没有任何读写点；疾跑键状态每拍组合产生 = `sprintOnMovement() && dist > 1.05·R`。实测扫描在 `dist = 260.75 → 261.75` 之间翻转（`1.05R = 261.625`），进入环区后**下一个 tick** `sprint` 就为真（最短一档保持 `31 ms` 时读回已置位） | `[代码]` `[实测]` |
| 14 | **锁存**：抬指时的松键只在 `isInputSprinting() && !sprintOnMovement()` 时发出（`0x1407095BD`）。开启「移动时疾跑」后在环内抬指，`sprint` 输入位保持为真；在环内（环下）结束才清零 | `[代码]` `[实测]` |

---

## 1. 手柄摇杆前端

### 1.1 定位链

派发单给的 `GamePadMapper::$tick` 里只有 `0.5f`、`0.45f`、`0.3f` 等常量，没有死区。SDK 头 `refs/levilamina-26.51.7/src-client/mc/gamecore/GameControllerHandler_GameCore.h` 列出两个覆写 `normalizeAxis(float raw, float deadzone)` 与 `normalizeAxes(float& ioX, float& ioY, float deadzone)`，基类 `GameControllerHandler` 还有 `mLeftStickTouched/mRightStickTouched`。`[常量]` 定位过程：

1. 构造点：`0x140086FB0`（`GameControllerHandler_GameCore` 构造，先调基类构造 `0x1400A1FF0`），调用点 `0x14007FB08`，其后 `0x14007FB0D` 写入 vtable `0x14E6A6380`。
2. vtable（7 槽，与 SDK 声明序一致）：

| 槽 | SDK 声明 | 地址 |
| --- | --- | --- |
| 0 | `~GameControllerHandler` | `0x14009A9D0` |
| 1 | `refresh()` | `0x140076BD0`：尾调 `this->vtable[2](this, 1)` |
| 2 | `refresh(bool isInGame)` | **`0x14008A880..0x14008D4EA`** |
| 3 | `shutdown()` | `0x140076BC0`（与基类折叠） |
| 4 | `checkPlatformSpecificControllerError()` | `0x140076C20`（返回 0） |
| 5 | `normalizeAxis` | **`0x14008E4D0..0x14008E501`** |
| 6 | `normalizeAxes` | **`0x14008E510..0x14008E595`** |

基类 vtable `0x14E6A7F80` 的槽 5 是 `0x140091A30`（单条 `ret`，原值返回），槽 6 是纯虚占位。

### 1.2 两个归一化函数 `[代码]`

```asm
; normalizeAxis(raw, deadzone)   xmm1 = raw, xmm2 = deadzone
0x14008E4D0  movaps xmm0, [abs mask 0x14E5C6380]
0x14008E4D7  andps  xmm0, xmm1            ; a = |raw|
0x14008E4DA  movaps xmm3, xmm0            ; xmm3 = a
0x14008E4DD  subss  xmm3, xmm2            ; a − deadzone
0x14008E4E1  divss  xmm1, xmm0            ; raw / |raw| = sign(raw)
0x14008E4E5  mulss  xmm1, xmm3            ; sign · (a − deadzone)
0x14008E4E9  cmpltss xmm0, xmm2           ; mask = (|raw| < deadzone)
0x14008E4EE  andnps xmm0, xmm1            ; mask ? 0 : sign·(a − deadzone)
0x14008E4F1  movss  xmm1, 1.0f            ; 0x14E5A7060
0x14008E4F9  subss  xmm1, xmm2            ; 1 − deadzone
0x14008E4FD  divss  xmm0, xmm1            ; / (1 − deadzone)
0x14008E501  ret
```

即

```
|raw| < deadzone  →  0
否则               →  sign(raw) · (|raw| − deadzone) / (1 − deadzone)
```

```asm
; normalizeAxes(float& x, float& y, float deadzone)   rdx = &x, r8 = &y, xmm3 = deadzone
0x14008E510  movss  xmm1, [rdx]            ; x
0x14008E514  movaps xmm2, xmm1
0x14008E517  mulss  xmm2, xmm1             ; x²
0x14008E51B  movss  xmm0, [r8]             ; y
0x14008E520  movaps xmm4, xmm0
0x14008E523  mulss  xmm4, xmm0             ; y²
0x14008E527  addss  xmm4, xmm2
0x14008E52E  sqrtss xmm2, xmm4             ; len
0x14008E532  ucomiss xmm3, xmm2
0x14008E535  jae    0x14008E587            ; deadzone >= len → (0, 0)，返回
0x14008E537  movaps xmm4, xmm1
0x14008E53A  divss  xmm4, xmm2             ; x / len
0x14008E53E  divss  xmm0, xmm2             ; y / len
0x14008E542  mulss  xmm4, xmm3             ; (x/len)·deadzone
0x14008E546  subss  xmm1, xmm4             ; x − (x/len)·deadzone
0x14008E54A  movss  [rdx], xmm1
0x14008E54E  mulss  xmm0, xmm3             ; (y/len)·deadzone
0x14008E552  movss  xmm1, [r8]
0x14008E557  subss  xmm1, xmm0             ; y − (y/len)·deadzone
0x14008E55B  movss  [r8],  xmm1
0x14008E560  movss  xmm1, 1.0f
0x14008E568  subss  xmm1, xmm3             ; 1 − deadzone
0x14008E56C..0x14008E57D                     ; 两分量各除以 (1 − deadzone)
```

即 `len <= deadzone → (0, 0)`；否则 `(v − (v/len)·deadzone) / (1 − deadzone)`：方向不变，模长 `(len − deadzone)/(1 − deadzone)`。

`[代码]` 探针的 `static_model()` 按上述指令序做 float32 逐步模拟（`pad_axis` / `pad_axes`），数值：

| 左摇杆原始读数 | `normalizeAxis`（死区 0.2395398） |
| --- | --- |
| `0`、`0.2`、`0.2395398` | `0` |
| `0.25` | `0.0137551` |
| `0.3` | `0.0795048` |
| `0.5` | `0.3425034` |
| `0.75` | `0.6712517` |
| `1.0` | `1.0000000` |

| 右摇杆原始读数 `(x, y)` | 模长 | `normalizeAxes`（死区 0.397763） | 输出模长 |
| --- | --- | --- | --- |
| `(0, 0.30)` | `0.30` | `(0, 0)` | `0` |
| `(0.28, 0.28)` | `0.3960` | `(0, 0)`（落在圆内） | `0` |
| `(0, 0.3978)` | `0.3978` | `(0, 0)` | `0` |
| `(0, 0.5)` | `0.5` | `(0, +0.1697621)` | `0.1697621` |
| `(0.7071, 0.7071)` | `1.0` | `(0.7071068, 0.7071068)` | `1.0` |
| `(0, 1.0)` | `1.0` | `(0, 1.0)` | `1.0` |
| `(1.0, 1.0)`（方形摇杆的角） | `1.4142` | `(1.1934489, 1.1934489)` | `1.6877916` |

要点：

- 两根摇杆都**没有响应曲线**：死区之外是线性重标，满偏转仍是 `1`。
- 右摇杆是径向死区，斜向不会被死区「加速」；但方形摇杆的角会超出单位圆（输出模长 `1.69`），mapper 不钳制——视角摇杆推到角上时偏航/俯仰各为轴向的 `1.19` 倍（§1.6）。移动摇杆推到角上时 `(±1, ±1)` 由下游 `0x1404495E0` 的「`len² > 1` 才归一化」压回单位长，斜走不变速（见 [`input-joystick-strafe-12651.md`](input-joystick-strafe-12651.md) §1）。

### 1.3 `refresh(bool)` 的摇杆段 `[代码]`

`0x14008A880..0x14008D4EA`。对每个已配对手柄 `support`：`reading = mGameInput->vtable[4](mGameInput, 0x40000, support.device, &reading)`（`GetCurrentReading`），`reading->vtable[18](reading, &state)`（`GetGamepadState`）。`state` 落在 `[rbp+0x10]`：

| 偏移 | 内容 |
| --- | --- |
| `+0x10` | `buttons`（低 32 位与前值按位比较产生按键事件） |
| `+0x14` / `+0x18` | 左/右扳机原始值（`fmaxf` 累加，与 `mLeftTrigger/mRightTrigger` 比较） |
| `+0x1C` / `+0x20` | **左摇杆 X / Y** |
| `+0x24` / `+0x28` | **右摇杆 X / Y** |

```asm
0x14008A97D  movss  xmm6, [0x14E6A5658]    ; 0.2395398f  (7849 / 32767)
0x14008A985  movss  xmm7, [0x14E6A565C]    ; 0.397763f
0x14008AD19  movss  xmm1, [rbp + 0x1C]     ; 左摇杆 X
0x14008AD2C  movaps xmm2, xmm6
0x14008AD2F  call   [this->vtable + 0x28]  ; normalizeAxis
0x14008AD35  movaps xmm8, xmm0             ; lx
0x14008AD39  movss  xmm1, [rbp + 0x20]     ; 左摇杆 Y
0x14008AD4C  movaps xmm2, xmm6
0x14008AD4F  call   [this->vtable + 0x28]
0x14008AD55  movaps xmm9, xmm0             ; ly
0x14008AD59  movss  xmm0, [rbp + 0x24]     ; 右摇杆 X
0x14008AD5E  movss  xmm1, [rbp + 0x28]     ; 右摇杆 Y
0x14008AD63..0x14008AD6B                   ; 拷进两个局部变量
0x14008AD8F  movaps xmm3, xmm7
0x14008AD92  call   [this->vtable + 0x30]  ; normalizeAxes(&rx, &ry, 0.397763f)
0x14008AD98  ucomiss xmm8, xmm11       ; ┐ 左摇杆 X、Y 依次与 0 比较，任一轴非零
0x14008ADA9  jne    0x14008B0C4        ; │ （或 NaN）就跳到 Move 事件；
0x14008ADAF  jp     0x14008B0C4        ; │ 两轴都为 0 则落入下面的 Release 分支
0x14008ADB5  ucomiss xmm9, xmm11       ; │
0x14008ADB9  jne    0x14008B0C4        ; │
0x14008ADBF  jp     0x14008B0C4        ; ┘
0x14008ADE4  bt     r10d, ecx          ; 测 mLeftStickTouched[idx]，未置位 → 0x14008B1F7（不发事件）
0x14008ADE8  jae    0x14008B1F7
0x14008AE2E  mov    qword [q + 8], 1   ; ┐ 置位过：每个 GameController 的事件队列压入
0x14008AE37  mov    dword [q + 0x10], 2 ; │ StickEvent{type=1, id=0, state=Release(2), x=y=0,
0x14008AE3F  mov    qword [q + 0x14], 0 ; │           controllerId = idx}
0x14008AE48  mov    [q + 0x38], eax     ; ┘
0x14008B1C3..0x14008B1F3                   ; 随后清 mLeftStickTouched[idx]
0x14008B10F  mov    qword [q + 8], 1    ; ┐ 非零：同样压入
0x14008B118  mov    dword [q + 0x10], 1 ; │ StickEvent{type=1, id=0, state=Move(1),
0x14008B121  movss  [q + 0x14], xmm8    ; │           x = lx, y = ly, controllerId = idx}
0x14008B128  movss  [q + 0x18], xmm9    ; │
0x14008B12F  mov    [q + 0x38], eax     ; ┘ 并置 mLeftStickTouched[idx]（0x14008B1BD `or`）
0x14008B379  movabs r9, 0x100000001     ; ┐ 右摇杆同理：type=1 与 id=1 作为一个 qword 写入，
0x14008B37E  mov    [q + 0x10], r9      ; │ state=Move(1)，x = rx，y = ry，
0x14008B387  movss  [q + 0x14], xmm0    ; │ 并置 mRightStickTouched[idx]
0x14008B38E  movss  [q + 0x18], xmm1    ; ┘
```

事件记录相对队列槽 `q` 的布局：`+0x8 int type`、`+0xC int id`、`+0x10 int state`、`+0x14 float x`、`+0x18 float y`、`+0x38 int controllerId`；左摇杆路径不写 `id`（清零后即 0）。`{int id; int state; float x; float y}` 16 字节即 SDK 的 `GameControllerStickEvent`，`state ∈ {Press 0, Move 1, Release 2}`（`GameControllerStickState`）。摇杆非零时**每次轮询都压一条 `Move`**，没有去重；回到死区时发一条 `Release(0, 0)`。

### 1.4 映射层：`GamePadMapper` `[代码]`

`GamePadMapper` 的 vtable 是 `0x14E758EA0`（`InputHandler::mInputDeviceMappers[4]`，`[实测]` 运行期七个 mapper 的 vtable 依次为 `0x14E758F90, 0x14E759000, 0x14E8C8F30, 0x14E758EA0, 0x14E76CFA0, 0x14E758CE0, 0x14E8C8C10`）。15 个槽与 SDK 的 `InputDeviceMapper`(13) + `GameControllerMapper`(2) 一致：槽 1 `setMapping 0x140346910`、槽 2 `clearMapping 0x1403492D0`、槽 5 `tick 0x140349430`、槽 6 `getInputMode 0x140092270`（返回 3）、槽 12 `changeControllerId 0x14034CE60`。

**`setMapping` 的摇杆绑定环**（`0x1403481F1..0x14034826C`，遍历 `gamePadMapping.stickBindings`，每项 8 字节 `{u8 directionId; u8 位域(invertX bit0, invertY bit1); int stickId}`）：

```c
raiseTurnEvents = (binding.stickId == gamePadMapping.turnStickId);   // +0x78
node = { key      = binding.stickId,            // +0x10
         id       = binding.directionId,        // +0x14
         xAxis    = -(bits & 1) | 1,            // +0x18：invertX ? −1 : +1
         yAxis    = (bits & 2) ? −1 : +1,       // +0x1C
         raise    = raiseTurnEvents };          // +0x20
insert into mStickToDirectionIdMap;             // multimap<int stickId, DirectionAttributes>
```

`[实测]` 运行期 `mPerIdMappings[0]`（四个会话一致）：

| stickId | direction | xAxis | yAxis | raiseTurnEvents |
| --- | --- | --- | --- | --- |
| `0` | `0`（`Move`） | `−1` | `+1` | `0` |
| `1` | `1`（`Turn`） | `+1` | `+1` | `1` |

`mPreviousStickEvents` 为空、`mMappingChanged = 0`、`mStickTurnData` 为空（没有手柄）。

**`_handleStickEvent(this, queue, &ev, controllerId)`**（`0x14034C150..0x14034CE06`）：

```c
mapping = mPerIdMappings.find(controllerId);           // 没有就返回
for binding in mapping.mStickToDirectionIdMap.equal_range(ev.id):
    x = (float)binding.xAxis * ev.x;                  // 0x14034C2E3 / 0x14034C2E9
    y = (float)binding.yAxis * ev.y;                  // 0x14034C2F1 / 0x14034C2F7
    if (binding.raiseTurnEvents != 1):
        enqueue Direction{ binding.id, x, y, controllerId }        // 0x14034C408..0x14034C76E
    else:
        在 mStickTurnData 里按 controllerId 找一项：有则 lastTurnStickPos = (x, y)，
        否则追加 { turnStickActive, lastTurnStickPos = (x, y), controllerId }；
        turnStickActive = (ev.state != Release)                                 // 0x14034C2FC..0x14034C430
        enqueue Direction{ TurnRaw(3), x, y, controllerId }                    // 0x14034C762
// 环结束后：|ev.x| > FLT_EPSILON || |ev.y| > FLT_EPSILON → mPreviousStickEvents[ev.id] = ev；
// 否则若表里有 ev.id：删除，并对 stick→button 绑定发出 state = (ev.state == Release) 的 Button 事件
```

`tick` 调用它的三处：`0x14034A841`（每条 `StickEvent`）、`0x14034B075`（映射刚变更时把 `mPreviousStickEvents` 重放一遍）和 `0x14034A015`。

### 1.5 `tick` 尾部的视角发射 `[代码]`

事件循环结束、`mStickTurnData` 非空时（`0x14034B095..0x14034B712`）：

```asm
0x14034B09C  movsd  xmm0, [rsi + 0x50]            ; mLastTime (double, 秒)
0x14034B0A1  andpd  xmm0, [abs mask]
0x14034B0B1  ucomisd xmm1(2.2e-16), xmm0
0x14034B0B5  jb     ...                            ; |mLastTime| < ε 才初始化：
0x14034B0BB  call   0x14066D030                    ;   steady_clock::now() (ns)
0x14034B0C9  divsd  xmm0, [1e9]
0x14034B0D1  movsd  [rsi + 0x50], xmm0             ;   mLastTime = now
0x14034B0DA  call   0x14066D030                    ; now
0x14034B0E8  divsd  xmm1, [1e9]
0x14034B0F4  subsd  xmm0, [rsi + 0x50]             ; dt = now − mLastTime   (秒)
0x14034B0F9  movsd  [rsi + 0x50], xmm1             ; mLastTime = now
0x14034B11C  cvtsd2ss xmm6, xmm0                   ; (float) dt
0x14034B12B  movss  xmm8, [0x14E758C30]            ; 0.45f
0x14034B134  movaps xmm9, [abs mask]
0x14034B13C  movss  xmm10, [0x14E6AE4C0]           ; 1.1920929e-07 (FLT_EPSILON)
0x14034B14E  movss  xmm12, [0x14E758C34]           ; 0.04f
0x14034B157  movsd  xmm13, [0x14E69E280]           ; 0.2 (double)
0x14034B160  movss  xmm14, [0x14E758C38]           ; 0.3f
; 对 mStickTurnData(+0x98..+0xA0) 的每一项 turnData（16 字节：active@0, pos.x@4, pos.y@8, controllerId@0xC）：
0x14034B44E  movss  xmm7, [r14 + 4]               ; active ? pos.x : 0
0x14034B45E  mulss  xmm7, xmm6                     ; · dt
0x14034B462  mulss  xmm7, xmm8                     ; · 0.45f
0x14034B467  mulss  xmm15, xmm6                    ; y 同理
0x14034B46C  mulss  xmm15, xmm8
0x14034B471..0x14034B48A                           ; FLT_EPSILON < |x| || FLT_EPSILON < |y| 才发
0x14034B529  mov    word [rax], 0x103              ; InputEventType::Direction(3)
0x14034B52E  mov    dword [rax + 4], 1             ; DirectionId::Turn
0x14034B535  movss  [rax + 8], xmm7                ; x
0x14034B53A  movss  [rax + 0xC], xmm15             ; y
```

要点：

- `tick` 由 `InputHandler::tick`（`0x140355EF0`）每帧调用一次，所以这是**每帧一条** `Turn` 事件，量值与帧间隔成正比；一个 tick 内各帧相加得 `0.45·pos·(1/20 s)`，与帧率无关（float32 舍入内）。
- `mLastTime` 是这个 mapper 自己的时钟（`this+0x50`），与渲染用的 `Timer` 无关；`[实测]` 运行期读到它是启动以来的秒数（`19.4990687`），说明没有手柄时 `tick` 也每帧走到这段并刷新它。
- 同一段还有菜单用的数字方向：`mLastTurnButtonTimeSeconds[controllerId]`（`+0x58` 的 map）每 `0.2 s` 在 `|pos.x| > 0.3`（`TurnRight 7`）/ `< −0.3`（`TurnLeft 6`）、`|pos.y| > 0.3`（`TurnUp 4`）/ `< −0.3`（`TurnDown 5`）时经 `_enqueueButtonDownUpEvents`（`0x14034E0B0`）发一对 Button 事件；`|pos|² < 0.04` 时把计时重置为 `−inf`（`0x14034B584..0x14034B5A6`）。这不是玩家转头路径。

### 1.6 与下游合并：完整的手柄视角公式 `[代码]`

slot 27（`0x1404C02B0`）把 `Turn` 事件累加进 `[this+0x38]`（x）与 `[this+0x34]`（y）；slot 15（`0x1404B91F0`）每帧：

```c
key = game->getInputMode();                       // 手柄 = 3
v   = getOptions()->vtable[55](key);             // 0x140FB5BA0：OptionID 0x18D 的按端表
k   = 9600f * (0.15f + 0.6f*v)^3;
p   = [this+0x34] * k;   y = [this+0x38] * k;    // 本帧累加的 y 事件 / x 事件
[this+0x34..0x3B] = 0;
[this+0x84] += p;  [this+0x88] += y;
if (key == 3) f = 0.7f;                          // 0x1404B9A80..0x1404B9A83
player->turn({ p*0.3f*f, y*0.3f });              // Δpitch = −turn.x，Δyaw = turn.y
```

代入 §1.5（`x = xAxis·r_x·dt·0.45`，`r` 是归一化后的右摇杆读数）：

```
每帧  Δyaw   = +0.135 · k · xAxis · r_x · dt          (度)
每帧  Δpitch = −0.0945 · k · yAxis · r_y · dt         (度)
每秒  Δyaw   = +0.135 · k · xAxis · r_x
每 tick Δyaw   = +0.00675 · k · xAxis · r_x            俯仰 = 偏航 × 0.7
```

`xAxis`、`yAxis` 来自绑定（§1.4，本机 `+1, +1`）。把 `0.45` 和 `dt` 吸收后，**手柄的「灵敏度」只剩一个数 `k`**：

| 手柄灵敏度 `S`（存档 `ctrl_sensitivity2_gamepad`） | `v` | `k` | 每帧（60 FPS）yaw / pitch | 每 tick yaw / pitch | 每秒 yaw / pitch |
| --- | --- | --- | --- | --- | --- |
| 种子值（存档为默认 `0.5`，本机实况） | `0.6280000` | `1403.4873` | `3.15785° / 2.21049°` | `9.4735° / 6.6315°` | **`189.471° / 132.630°`** |
| `0` | `0` | `32.4` | `0.07290° / 0.05103°` | `0.2187° / 0.1531°` | `4.374° / 3.062°` |
| `0.5`（若该项被曲线刷新） | `0.5616389` | `1108.6987` | `2.49457° / 1.74620°` | `7.4837° / 5.2386°` | `149.674° / 104.772°` |
| `0.8` | `0.7489980` | `2067.3728` | `4.65159° / 3.25611°` | `13.9548° / 9.7683°` | `279.095° / 195.367°` |
| `1.0` | `0.8586932` | `2825.9150` | `6.35831° / 4.45082°` | `19.0749° / 13.3524°` | `381.499° / 267.049°` |

上表是满偏转（`r = ±1`）的数值，`[代码]` 由 `pad_look()` 按 float32 指令序算出；`dt = 1/60`。右摇杆推到方形角时 `|r_x| = |r_y| = 1.19`，各轴按比例放大。

轴向约定 `[推断]`：移动摇杆 `xAxis = −1` 配合 `mMove.x` 正 = 左，说明 GameInput 的 `+x` 是右；两根摇杆的 `yAxis` 都是 `+1` 而移动摇杆 `+y` 应为前进、视角摇杆 `+y` 应为抬头（`Δpitch < 0`），所以 GameInput 的 `+y` 应是「上」。这与 XInput 的「上为负」相反；本机无手柄，未实测。

移动摇杆：`Direction(Move, −lx, +ly)` 走与触屏摇杆相同的 `InputEventQueue::Direction` 通道（§2 的 `0x14034DF90` 同一入口），之后由 `0x1404495E0` 做「`len² > 1` 才归一化」（[`input-joystick-strafe-12651.md`](input-joystick-strafe-12651.md) §1）。`[推断]` 手柄的 `Move` 事件与触屏共用这段下游；手柄事件带 `source = controllerId`，下游是否按来源分支没有逐个核对。

### 1.7 key 3 的灵敏度从哪来

**定义**。选项注册表 `0x1420BB150..0x1420F159C` 里：

| OptionID | 存档键 | 默认值 | 定义点 |
| --- | --- | --- | --- |
| `0x183` | `ctrl_sensitivity2_{mouse,touch,gamepad}` | `0.5f` | `0x1420C15B8`：`call 0x14091F240(options, 0x183, …, [rsp+0x30] = 0x3F000000, [rsp+0x38] = 0, [rsp+0x40] = 0x3F800000)` |
| `0x18D` | （无存档键） | **`0x3F20C49C = 0.628f`** | `0x1420E851E`：同一 builder，`[rsp+0x30] = 0x3F20C49C`，其余同上 |

`[代码]` builder `0x14091F240(options, id, …, default, lo, hi)`：建选项对象（vtable `0x14E778F20`），`+0x10 = lo`、`+0x14 = hi`，然后对**两张**按端表（`+0x18` 与 `+0x58`）各播三个键：

```c
value = min(max(default, lo), hi);          // 0x14091F329..0x14091F381
for key in (1, 2, 3):  table_a[key] = value;  // 0x14091F362 / 399 / 3BA
for key in (1, 2, 3):  table_b[key] = value;  // 0x14091F3DB / 3FC / 41D
```

`getGameSensitivity(key)`（`Options::vtable[55]`，`0x140FB5BA0`）读的是第一张表：`getOption(0x18D)` → 沿父链取最上层 → FNV-1a(key) 查表，命中取 `[entry+0x14]`，未命中回落到哨兵节点的 `+0x14`。

**曲线**。`0x14217A260`（`[代码]`，前置案例已定位）：读 `0x183` 表里同一 key 的原值 `S`，`v = 0.81f·powf(1.1f·S, 0.6125f)`，经 `0x14091CEB0(opt183D, key, v, notify=true)` 写回 `0x18D` 表的同一 key。`0x14091CEB0` 只在 `|old − new| > [opt+0x98]` 时写值并通知观察者。

**回调的两种触发** `[代码]`：

- 注册：`0x1420BA789..0x1420BA7B4` 构造 `std::function{vtable 0x14E7FD6B0（`_Do_call` = `0x14217A260`）, 捕获 = Options*}`，调 `0x14210DBA0(this, 0x183, &fn)`；同一函数 `0x1420BA7B9..0x1420BA7E0` 用原值透传的 lambda（vtable `0x14E7FD6E0`，`_Do_call 0x14217A400`）对 `0x256` 做同样的事。它是挂在 **选项** 上的一个观察者，不是每键一个：通知时带 `int const& key`（`0x14093EAB0` 逐个调用 `fn->vtable[2](fn, option, &key)`），回调按这个 key 读写两张表。
- 值变化：`0x14091CEB0` 写值后以该 key 通知。
- 输入模式刷新：`Options::vtable[42]`（`+0x150`，`0x140FB4E70..0x140FB5222`）对一个 `int mode` 参数依次取九个按端选项 `{0x183, 0x256, 0x257, 0x258, 0x185, 0x186, 0x188, 0x189, 0x18B}`，逐个 `notify([holder]+0x80, option, &mode)`（九次 `call 0x14093EAB0`，第一次在 `0x140FB4EBF`）。`[推断]` 它在输入模式切换时以新模式为 key 调用；`[holder]+0xF8` 处的注册表与被通知的 `[holder]+0x80` 链表之间的连接没有逐指令跟。

**运行期表**（`[实测]`，`r01-002`，读 `Options+0x10+id·8` 沿父链到表尾；`0x183`、`0x18D`、`0x256` 的 vtable 都是 `0x14E778F20`、界 `[0, 1]`、表长 3）：

| 会话 | 存档 `ctrl_sensitivity2_gamepad` | `0x183` 键 1 / 2 / 3 | `0x18D` 键 1 | 键 2 | 键 3 | `k₃ = 9600·(0.15+0.6v₃)³` |
| --- | --- | --- | --- | --- | --- | --- |
| `static` | `0.5` | `0.5 / 0.5 / 0.5` | `0.5616389` | `0.5616389` | **`0.6280000`（`0x3F20C49C`）** | `1403.4873` |
| `dynamic` | `0.5` | 同上 | 同上 | 同上 | 同上 | 同上 |
| `invert` | `0.5` | 同上 | 同上 | 同上 | 同上 | 同上 |
| `gamepad` | `0.8` | `0.5 / 0.5 / 0.8` | `0.5616389` | `0.5616389` | **`0.7489980`（`0x3F3FBE56`）** | `2067.3728` |

所以派发单问的「`k₃ = 1403.488` 是不是 `ctrl_sensitivity2_gamepad` 默认值代入同一条曲线」：**不是**。`0.628f` 是派生选项的种子，数值上接近 `curve(0.6) = 0.6279943` 但不等于它（差 `5.7e-6`），是写死的字面量。表里的三种状态对应回调的两种触发：

| 键 3 的派生项 | 何时出现 |
| --- | --- |
| `0.6280000`（种子） | 存档滑条等于默认 `0.5`（加载时不触发值变化通知），且键 3 从未作为输入模式被刷新——本机没有手柄，`hotbar_only_touch` 的触屏分支正是这种情形 |
| `curve(存档值)` | 存档值在加载时发生变化（`0.8 → 0.7489980`，`[实测]`），或键 3 作为输入模式被 `vtable[42]` 刷新（`[推断]`，需真实手柄） |

键 1/2 在四个会话里都是 `0.5616389 = curve(0.5)`：`[推断]` 这台机器先后处于键鼠与触屏模式，键 1、2 被模式刷新过；键 3 没有。`[推断]` 因此**对真实手柄玩家，默认存档下生效的应是 `curve(0.5) → k = 1108.7`**（手柄一旦成为当前输入模式，键 3 就会被刷新），`1403.4873` 只属于「读键 3 而手柄从未激活」的分支；这一点没有手柄无法实测。前置会话 `hotbar_only_touch` 实测的 `1403.48783`（`16.447123 × 2560 / 30`）与种子值的 `k` 相差 `3.7e-7`。

`ctrl_sensitivity2_gamepad: 0.8` 会话里派生键 3 = `0.7489980`，等于前置案例由触屏 `0.5 → 0.8` 转角比反推的 `v₀.₈ = 0.7490`：三种输入模式共用 `0x14217A260` 一条曲线。

**反转 Y**：`[实测]` `invert` 会话（`ctrl_invertmouse_gamepad:1`）的摇杆绑定与默认会话逐字段相同（`Move (−1, +1)`、`Turn (+1, +1)`）。按端反转选项 `0x185` 的 getter 是 `Options::vtable[58]`（`0x140FB5CB0`，前置案例），它在本版不被 `setMapping` 的摇杆环读取；手柄视角的 Y 反转在哪一层生效 `unresolved`。本文 §1.6 的公式按 `yAxis = +1` 写。

### 1.8 如实边界

- 本机没有手柄。§1.2 的数值表、§1.6 的转速表都是 `[代码]` 的算术结果，不是测量。
- 运行期只验证了映射表、选项表和 `mLastTime` 在无手柄时的行为；`normalizeAxis/normalizeAxes`、`StickEvent` 队列、`mStickTurnData` 的非空状态、`Turn` 事件的实际数值都没有运行期数据。
- GameInput 摇杆轴的方向约定是按映射表的符号反推的（`[推断]`）。
- `TurnRaw(3)` 事件的消费者没有追（它在 slot 27 被忽略，`dl ∉ {1, 8}` 直接返回）。

---

## 2. 触屏虚拟摇杆

### 2.1 `calibrateMoveDelta` 的闭式 `[代码]`

独立函数 `0x1407089A0..0x140708A53`（SDK：`static void calibrateMoveDelta(float& dx, float& dy)`）：

```asm
0x1407089A8  movss  xmm1, [rcx]              ; dx
0x1407089B4  movss  xmm2, [rdx]              ; dy
0x1407089AF..0x1407089BF                     ; dx == 0 && dy == 0 → 返回
0x1407089C5  movaps xmm0, [sign mask 0x14E6022E0]
0x1407089CC  xorps  xmm1, xmm0  ; [rcx] = xmm1      ; dx = −dx
0x1407089D3  movss  xmm1, [rdx]
0x1407089D7  xorps  xmm0, xmm1  ; [rdx] = xmm0      ; dy = −dy
0x1407089DE  movss  xmm2, [rcx]              ; X = −dx
0x1407089E2  movaps xmm3, xmm2
0x1407089E5  mulss  xmm3, xmm2               ; X²
0x1407089E9  mulss  xmm1, xmm1               ; Y²   (xmm1 = −dy)
0x1407089ED  addss  xmm1, xmm3
0x1407089F1  sqrtss xmm1, xmm1               ; len
0x1407089F5  movaps xmm3, xmm2
0x1407089F8  divss  xmm3, xmm1               ; ux = X / len
0x1407089FC  movss  xmm4, [0x14E758C38]      ; 0.3f
0x140708A04  mulss  xmm3, xmm4               ; ax = ux · 0.3
0x140708A08  divss  xmm0, xmm1               ; uy
0x140708A0C  mulss  xmm0, xmm4               ; ay = uy · 0.3
0x140708A10  movaps xmm1, [abs mask 0x14E5C6380]
0x140708A17  movaps xmm4, xmm3
0x140708A1A  andps  xmm4, xmm1               ; |ax|
0x140708A1D  movss  xmm5, [1.0f]
0x140708A25  movaps xmm6, xmm5
0x140708A28  subss  xmm6, xmm4               ; 1 − |ax|
0x140708A2C  mulss  xmm6, xmm2               ; (1 − |ax|)·X
0x140708A30  addss  xmm6, xmm3               ; + ax
0x140708A34  movss  [rcx], xmm6              ; out_x
0x140708A38..0x140708A47                     ; out_y = (1 − |ay|)·Y + ay
```

记摇杆向量 `v = (dx, dy)`，模 `m`，单位向量 `u = v/m`：

```
out_c = −( v_c · (1 − 0.3·|u_c|) + 0.3·u_c )      c ∈ {x, y}
```

`tick` 内联副本 `0x14070BDD9..0x14070BE96` 的指令逐条对应（`0x14070BDD9` 取反、`0x14070BE32` 乘 `0.3f`、`0x14070BE65..0x14070BE96` 逐分量合成）；派发单写的区间 `0x14070BDD9..0x14070BE99` 正是这段。

三个可直接读出的性质：

- **轴向**（`u = (±1, 0)`）：`|out| = m·(1 − 0.3) + 0.3 = 0.7m + 0.3`。这就是前置案例看到的「`+0.3` 抬升」；此前拟合写成 `m + 0.3` 只是因为把 `R` 当成了自由参数。
- **45°**（`|u_c| = 0.7071`）：`|out| = m·(1 − 0.2121) + 0.3 = 0.7879m + 0.3`，与轴向之比 `(0.7879m + 0.3)/(0.7m + 0.3)` 随 `m` 增大，从 `1.0`（`m → 0`）到 `1.088`（`m = 1`；斜率之比 `0.7879/0.7 = 1.126`）：这就是「斜向增幅」从 `+1.3%`（`d = 40`）涨到 `+7.9%`（`d = 200`）的来源，满偏转时原始输出 `1.088`，超出 `1` 的部分被下游截掉。
- **模长大于 1 不钳制**：`d = 240` 的 45° 样本原始输出模长 `1.0515`，由下游 `0x1404495E0` 的「`len² > 1` 才归一化」压回 `1.0`，所以读回 `(−0.7075, −0.7067)`。

任意方向的输出不是径向对称的：30° 样本 `(d = 240)` 读回 `(−0.8428, −0.5382)`，角度 `32.55°`，而输入是 `30°`——离轴越远的那一分量被 `(1 − 0.3|u_c|)` 压得越多。

输入向量来自 `0x140708FCF..0x140709075`（Move 状态）：

```
dist = hypot(触点 − mMoveTouchX0/Y0)
dist <= 25          → 不发移动
m   = (min(dist, R) − 25) / (R − 25)           R = (mDefaultMoveStickArea().x1 − x0) / 3
v   = (dx, dy) / dist · m
```

**适用条件**（`0x1407090A8..0x1407090FA`）：`my == 0` 走 `0x14070BDF0` 仍做整形；否则 `isInputSprinting() && !sprintOnMovement()` 时先把 `my` 换成 `sign(my)`（`0x14070BDD9..0x14070BDE8`：`my / |my|`）再整形，其余情况原样整形。`[推断]` 前者是「玩家已由别的输入在疾跑」时把前后分量顶到满偏转，好让疾跑不因摇杆回缩而中断；本机未触发这条路径（§5）。

### 2.2 逐点残差 `[实测]`

模型 = §2.1 的 `dist → m → v → out → len² > 1 归一化`，float32 逐步模拟（探针 `joystick_output()`），唯一参数 `R = 1495 / 6 = 249.1667`。

**前置会话**（`touch-live-verify-12651` 的 `joy` 会话，21 点）：

| 距离 `d` | 方向 | 实际 `dist` | 实测 `mMove` | 模型 | 最大残差 | 原始输出模长 |
| --- | --- | --- | --- | --- | --- | --- |
| 12 | `y+` / `x+` / 斜向 | `12.00` / `12.00` / `11.31` | `(0, 0)` 三点 | `(0, 0)` | `0` | `0` |
| 40 | `y+` | `39.7500` | `(−0.0000000, −0.3460595)` | 同 | `0` | `0.34606` |
| 40 | `x+` | `40.0008` | `(−0.3468362, +0.0022924)` | 同 | `3e-8` | `0.34684` |
| 40 | 斜向 | `39.4216` | `(−0.2490392, −0.2469018)` | 同 | `3e-8` | `0.35069` |
| 80 | `y+` | `79.7500` | `(−0.0000000, −0.4709665)` | 同 | `0` | `0.47097` |
| 80 | `x+` | `80.0004` | `(−0.4717465, +0.0017035)` | 同 | `3e-8` | `0.47175` |
| 80 | 斜向 | `79.0194` | `(−0.3470760, −0.3456879)` | 同 | `0` | `0.48986` |
| 120 | `y+` | `119.7500` | `(−0.0000000, −0.5958736)` | 同 | `0` | `0.59587` |
| 120 | `x+` | `120.0003` | `(−0.5966541, +0.0015073)` | 同 | `0` | `0.59666` |
| 120 | 斜向 | `119.3254` | `(−0.4448437, −0.4482520)` | 同 | `3e-8` | `0.63152` |
| 160 | `y+` | `159.7500` | `(−0.0000000, −0.7207807)` | 同 | `0` | `0.72078` |
| 160 | `x+` | `160.0002` | `(−0.7215613, +0.0014093)` | 同 | `6e-8` | `0.72156` |
| 160 | 斜向 | `159.6295` | `(−0.5472232, −0.5462117)` | 同 | `0` | `0.77318` |
| 200 | `y+` | `199.7500` | `(−0.0000000, −0.8456877)` | 同 | `0` | `0.84569` |
| 200 | `x+` | `200.0002` | `(−0.8464684, +0.0013505)` | 同 | `0` | `0.84647` |
| 200 | 斜向 | `199.2274` | `(−0.6455967, −0.6446587)` | 同 | `0` | `0.91235` |
| 240 | `y+` | `239.7500` | `(−0.0000000, −0.9705948)` | 同 | `0` | `0.97059` |
| 240 | `x+` | `240.0001` | `(−0.9713756, +0.0013113)` | `(−0.9713755, …)` | `6e-8` | `0.97138` |
| 240 | 斜向 | `238.8254` | `(−0.7075295, −0.7066839)` | `(−0.7075294, …)` | `6e-8` | `1.05152` |

21 点最差残差 `6e-8`（1 ULP，出在 `len² > 1` 的归一化除法上）。前置案例记的「实测比该式低约 `0.0007`」来自触点取整：原点纵坐标是 `822.25`，注入的触点落在整数像素，所以「`d = 40`」的实际距离是 `39.75`——差 `0.25 px × 斜率 0.00312/px ≈ 0.0008`。`x+` 行里 `+0.0013 ~ +0.0023` 的 `y` 分量同理（触点 `y = 822` 比原点高 `0.25 px`）。

**本次 `static` 会话**（`r01-002`，4 个轴向 × 5 档 + 30°/45°/60°/135° × 3 档，32 点）：全部点最大残差 `6e-8`。节选：

| 距离 | 角度 | 实际 `dist` | 实测 `mMove` | 原始输出模长 |
| --- | --- | --- | --- | --- |
| 30 | `90°`（手指向下） | `29.7500` | `(−0.0000000, −0.3148327)` | `0.31483` |
| 30 | `0°`（向右） | `30.0010` | `(−0.3156059, +0.0026854)` | `0.31562` |
| 60 | `270°`（向上） | `60.2500` | `(−0.0000000, +0.4100744)` | `0.41007` |
| 120 | `180°` | `120.0003` | `(+0.5966541, +0.0015073)` | `0.59666` |
| 180 | `90°` | `179.7500` | `(−0.0000000, −0.7832342)` | `0.78323` |
| 240 | `0°` | `240.0001` | `(−0.9713756, +0.0013113)` | `0.97138` |
| 80 | `30°` | `79.6308` | `(−0.4162270, −0.2531886)` | `0.48719` |
| 80 | `45°` | `79.0194` | `(−0.3470760, −0.3456879)` | `0.48986` |
| 80 | `135°` | `79.7312` | `(+0.3515818, −0.3446746)` | `0.49235` |
| 160 | `30°` | `159.3865` | `(−0.6439774, −0.4050410)` | `0.76077` |
| 160 | `60°` | `159.2955` | `(−0.4062022, −0.6430852)` | `0.76063` |
| 240 | `30°` | `239.1423` | `(−0.8428232, −0.5381904)` | `1.03443` |
| 240 | `45°` | `238.8254` | `(−0.7075295, −0.7066839)` | `1.05152` |
| 240 | `60°` | `239.9168` | `(−0.5377366, −0.8431129)` | `1.03700` |
| 240 | `135°` | `239.5341` | `(+0.7092103, −0.7049970)` | `1.05401` |

**本次 `dynamic` 会话**（9 点）：原点等于落点、残差全为 `0`（§2.4）。

### 2.3 区域、半径与两个矩形

`tick` 开头读了两个不同的矩形，前置案例把它们混为一个：

| 矩形 | 来源 | 内容 | 用途 |
| --- | --- | --- | --- |
| `mDefaultMoveStickArea()` | `this+0x2A8` 的 `std::function`，`_Do_call = 0x14436FD00` | 每拍重算：**`R = (x1 − x0)/3`**（`0x140708E7D..0x140708E87`）、静态原点 = 它的中心（`0x14070B720/734`）、静态 Deciding 态的指针 containment（`0x14070B6CE..`）、静态模式的接管区（`0x140708C1C..C2D`） |
| `mArea()` | `this+0x40` 的 `std::function`，`_Do_call = 0x14436C860`（返回捕获对象 `+0x98` 处存的 16 字节） | 运行期读回 **`[0, 2560, 0, 1494]`**（x0, x1, y0, y1） | 动态模式的接管半区与转视角半区（`0x140708C71..0x140708E79`）、Move 态的指针 containment（`0x140708F51..0x140708FA9`） |

**默认摇杆区的 lambda** `0x14436FD00..0x14437010A` `[代码]`：

```c
W = GuiData->width;  H = GuiData->height;             // float，+0x48 / +0x4C
a = getOption(0x0FE);  b = getOption(0x101);           // 外框参数（D-pad 外框也读这两个）
d = getOption(0x286);  e = getOption(0x287);  f = getOption(0x288);
top    = (1 − a) · H · 0.5;        // 0x14437005C
bottom = b · H · 0.5;              // 0x14437006C
span   = (H − top) + bottom − (bottom + top) = a · H;      // 0x144370071..0x14437007B
cy     = e · span + (bottom + top);                       // 0x144370085
half   = (f · span · 0.5) · 0.5;                          // 0x14437009F
rect   = { W·d − half, W·d + half, cy − half, cy + half };
sub_14434EAF0(factory, out, &rect);                        // 夹进屏幕：越界时平移，不改大小
```

`[实测]` 运行期输入（四个会话一致）：`W = 2560.0`、`H = 1495.0`（客户区 `2560 × 1494`）、`a = 1.0`、`b = 0.0`、`d = 0.15`、`e = 0.55`、`f = 1.0`。于是 `span = 1495`、`cy = 0.55 × 1495 = 822.25`、`half = 373.75`：

```
默认摇杆区 = [384 − 373.75, 384 + 373.75] × [822.25 − 373.75, 822.25 + 373.75]
           = [10.25, 757.75] × [448.5, 1196.0]        R = 747.5 / 3 = 249.1667
```

`[实测]` 在 `0x14434EAF0` 入口抓到的矩形（采样 hook，`r8` 指向的 16 字节）含 `[10.25, 757.75, 448.5, 1196.0]`，与上式一致；静态原点 `(384, 822.25)` 与其中心重合；§2.2 用 `R = 1495/6` 复现全部样本。存档里 `gfx_moveStickX/Y/Scale = 0.15 / 0.55 / 1` 与 `d / e / f` 的运行期值吻合，`[推断]` 这三个 OptionID 就是它们（名字表未核）。

`GuiData` 的高度比 `GetClientRect` 多 1：`ClientInstance::getGuiData`（`0x145DC5760`）返回 `[client+0x650]`，其 `+0x48/+0x4C` 是 `2560.0 / 1495.0`。多出的 1 从哪来没有追。

`mArea()` 为什么是整屏：`0x14436C860` 只是 `*out = *(_OWORD*)(*(_QWORD*)(impl + 8) + 0x98)`，那 16 字节由布局对象维护，写入者没有追（§5）。

### 2.4 原点规则 `[代码]` `[实测]`

`mMoveTouchX0/Y0(+0x5AC/+0x5B0)` 在 `tick` 里的四个写入点：

| 位置 | 条件 | 写入值 |
| --- | --- | --- |
| `0x14070A6B3/BC` | Move 状态 `Inactive(0)`：新触点 `Triggered`、未被占用、落在接管区内、不在 `mGetInactiveAreasCallback` 的区域里 | **触点坐标**（`mActiveMovePointerId = id`，`mStartMoveTime = now`，状态 → `Deciding(1)`） |
| `0x14070B720/734` | `Deciding(1)` 且 `mStaticJoystick()`：触点在默认摇杆区内 | **默认摇杆区中心** |
| `0x14070BF80/88` | 摇杆空闲时接管一根已按下的触点，动态模式 | 触点坐标 |
| `0x14070B5E7/5FB` | 同上，静态模式 | 默认摇杆区中心 |

接管区（`0x140708C71..0x140708E79`）：`mStaticJoystick()`（`this+0x228`，`0x140708AD5` 读入）为真时是 `mDefaultMoveStickArea()`；否则是 `mArea()` 的左半（右手）或右半（`mIsLeftHanded()`，`this+0xE8`）× `[y0, y1]`，另一半给转视角。

`Move(4)` 状态（`0x140708F1C..`）只读原点：指针必须在 `mArea()` 内且 `state == Pressed`，否则按「指针消失」处理——发 `Move(0, 0)`、（条件见 §2.5）松键、`mMoveState = 0`。**原点在 Move 状态里从不改写**：既不跟随，也不钳制；位移靠 `min(dist, R)` 封顶。

`[实测]` `dynamic` 会话（`ctrl_staticJoystick:0`，`mArea() = [0, 2560] × [0, 1494]`）：

| 落点 | 拖到 | `mMoveTouchX0/Y0` | `mMoveState` | `mMove` |
| --- | --- | --- | --- | --- |
| `(120, 700)` | `(120, 580)` | `(120, 700)` | `4` | `(−0.0000000, +0.5966543)` |
| `(120, 700)` | `(261, 841)` | `(120, 700)` | `4` | `(−0.6455672, −0.6455672)` |
| `(120, 700)` | `(60, 700)` | `(120, 700)` | `4` | `(+0.4092937, −0.0000000)` |
| `(300, 1050)` | `(300, 930)` / `(159, 1191)` / `(420, 970)` | `(300, 1050)` ×3 | `4` | `(0, +0.5966543)` / `(+0.6455672, −0.6455672)` / `(−0.5816771, +0.4123315)` |
| `(80, 1150)` | `(80, 1030)` / `(221, 1009)` / `(20, 1090)` | `(80, 1150)` ×3 | `4` | `(0, +0.5966543)` / `(−0.6455672, +0.6455672)` / `(+0.3608803, +0.3608803)` |
| `(200, 1000)` | 一步到 `(200, 700)`（`300 px`） | `(200, 1000)` | `4` | `(0, +1.0000000)` |
| 同一根手指不抬 | 再到 `(200, 640)`（`360 px`） | **`(200, 1000)`** | `4` | `(0, +1.0000000)` |
| `(1920, 800)`（右半屏） | 按住不动 | — | `0`，`mActiveMovePointerId = −1` | `(0, 0)`；转视角控件接管（`turn_pointer = 0`，`turn_state = 1`） |
| `(120, 700)` | `(120, 680)`（`20 px`） | `(120, 700)` | `1`（Deciding） | `(0, 0)` |
| `(120, 700)` | `(120, 671)`（`29 px`） | `(120, 700)` | `4` | `(0, +0.3124907)` = `0.7·(29−25)/224.1667 + 0.3` |

`mArea()` 覆盖整屏，所以「拖出区域会释放」在本机布局下触发不到（探针在窗口内找不到 `mArea()` 外的点，该项未测）。

### 2.5 疾跑环、计时与锁存 `[代码]`

Move 状态每拍（`0x140709079..0x14070908B`）：

```asm
0x140708FB2  mov    rcx, [rsi + 0x428]      ; mSprintOnMovement
0x140708FC9  call   [vtable + 0x10]         ; bl = sprintOnMovement()
...
0x140709079  movss  xmm4, [0x14E76CD6C]     ; 1.05f
0x140709081  mulss  xmm4, xmm7              ; 1.05 · R
0x140709085  ucomiss xmm0, xmm4             ; dist vs 1.05R
0x140709088  seta   al
0x14070908B  and    bl, al                  ; outsideMax = sprintOnMovement() && (dist > 1.05R)
...
0x14070BEB5  mov    rcx, [rsi + 0x428]
0x14070BECC  call   [vtable + 0x10]
0x14070BED4  je     0x14070BF0C             ; sprintOnMovement() 为假：什么都不发
0x14070BED6  mov    edx, [rsi + 0x53C]      ; mSprintButtonId
0x14070BF01  mov    r8d, ebx                ; state = outsideMax
0x14070BF07  call   0x14033F020             ; Button 事件（每拍一条，state 0 或 1）
```

疾跑键是**每拍重发的状态位**，不是边沿；进入环区的当拍就为 1，离开环区（仍在 Move 态）的当拍就为 0。

`mStartTimeMovingOutsideMaxZone(+0x580)` 与 `mStartTimeTurningOutsideMaxZone(+0x588)`：`[代码]` 对 `0x1406EC000..0x140710000`（全部触屏控件代码）做位移 `0x580/0x588` 的访问扫描，只命中 `0x140701ED8: movdqu [r15+0x580], xmm0`（`TouchMapper::$setMapping` 里对控件状态结构的清零）；`render`（`0x140708410`）同样不读它们。SDK 头仍声明这两个 `int64` 字段，本版是死字段——**没有「保持多少毫秒才疾跑」这回事**。

指针消失时的松键（`0x14070957D..0x1407095D1`）：

```asm
0x1407090AC  mov    rcx, [rsi + 0x468]      ; mIsInputSprinting
0x1407090C7  call   [vtable + 0x10]
0x1407090CF  je     0x1407090F6             ; 假 → 不松键
0x1407090D1  mov    rcx, [rsi + 0x428]      ; mSprintOnMovement
0x1407090EE  test   al, al
0x1407090F0  je     0x14070BDD9             ; 假 → 0x1403532D0(queue, mSprintButtonId, …) 松键
                                            ; 真 → 也不松键（直接进整形分支）
```

（`Move` 态里对应的是 `0x1407095BD` 的同构判定。）所以只有「玩家在疾跑、且疾跑不是来自移动」时抬指才松键；开着「移动时疾跑」时抬指不发任何键，`sprint` 输入位停在最后一拍的状态。

`[实测]` `static` 会话（`ctrl_staticJoystick:1`，`ctrl_sprintonmovement:1`，手指向下拖）：

| 距离 `d` | 实际 `dist` | 按住时 `sprint` | 抬指后 `sprint` |
| --- | --- | --- | --- |
| `200` / `230` / `245` / `252` / `256` / `258` / `260` / `261` | `199.75` … `260.75` | `False` ×8 | `False` ×8 |
| `262` / `263` / `264` / `266` / `270` / `285` | `261.75` … `284.75` | `True` ×6 | **`True` ×6** |

翻转点在 `260.75` 与 `261.75` 之间，`1.05R = 261.625`。`d = 252` 时 `mMove` 已是 `(0, −1.0)`（`dist ≥ R`），疾跑环在满偏转之外 `12.9 px`。

延迟与阶梯：

| 量 | 结果 |
| --- | --- |
| 进入环区后的第一次 `state` 读回（每 ~10 ms 轮询一次） | `t = 54 ms`，`tick` 从 `1331` 到 `1332`，`sprint = True`（该次管道往返本身 `53 ms`） |
| 阶梯保持 `0.02 / 0.04 / 0.06 / 0.08 / 0.10 / 0.15 / 0.20 / 0.30 / 0.50 s` | 读回时刻 `31 / 49 / 62 / 96 / 108 / 157 / 203 / 309 / 501 ms`，**九档全部 `sprint = True`**，抬指后九档全部仍为 `True` |

退出（同一根手指）：环内 `(384, 1107)` `sprint = True` → 环下 `(384, 1042)`（`mMove = (0, −0.9081)`，仍在走）`sprint = False` → 死区 `(384, 832)` `False` → 抬指 `False`。

`mIsInputSprinting` 的 lambda（`0x14436B8F0`）`[代码]`：`sub_14434DE00(factory)`（`ClientInputHandler::isTouchGameplayAllowed`）为假 → 0；`sub_14434DC10(factory)` 为假 → 0；选项 `10`（builder 内部编号）为假 → 0；否则 `sub_14434E020(factory)`。它读的是玩家当前是否真的在疾跑，`[推断]` 由移动触发的疾跑会让 `sub_14434DC10` 为假，于是「移动时疾跑」路径永远不走抬指松键。未实测。

---

## 3. 实机对质汇总 `[实测]`

探针 `r01-002`：四个会话依次 `static`、`dynamic`、`gamepad`、`invert`，每个会话 `dev.py run --exec` 重启游戏进入存档，只改 `options.txt` 的对应键，结束后逐字节还原（读回值与原值相同：`ctrl_staticJoystick 1`、`ctrl_sprintonmovement 0`、`ctrl_sensitivity2_gamepad 0.5`、`ctrl_invertmouse_gamepad 0`）。四个会话游戏均为前台窗口，合成指针帧 `656 / 153 / 7 / 7`，`0` 帧失败，hook 环 `lost = 0`，`0` 次注入被拒，`InputMode` 读回 `2`（Touch）。

| 会话 | 改动的选项 | 内容 |
| --- | --- | --- |
| `static` | `ctrl_staticJoystick:1`、`ctrl_sprintonmovement:1` | 运行期表；静态中心与 32 点整形；疾跑环扫描 14 点；延迟；9 档阶梯；退出 |
| `dynamic` | `ctrl_staticJoystick:0` | 运行期表；3 个落点 × 3 个方向；长拖动不跟随；右半屏落点；死区两侧 |
| `gamepad` | `ctrl_sensitivity2_gamepad:0.8` | 运行期表 |
| `invert` | `ctrl_invertmouse_gamepad:1` | 运行期表 |

四个 VA hook（`TouchMoveAndTurnInteractControl::$tick`、slot 14、`Options::getMaxFrameRate`、`0x14434EAF0`）每会话装一次，参数都是整型。运行期读表全部是内存读取，没有调用游戏函数。

---

## 4. 勘误（对前序文档与派发单）

| 被更正的说法 | 出处 | 现结论 | 依据 |
| --- | --- | --- | --- |
| 摇杆输出 `m = (min(dist,R)−25)/(R−25)`，「发射前有一步内联修正，形状未定」 | `touch-joystick-dpad-12651` §5.2 | 修正就是 `calibrateMoveDelta`：`out = −(v·(1 − 0.3·|u_c|) + 0.3·u_c)`；轴向 `0.7m + 0.3` | §2.1、§2.2 |
| 轴向 `\|mMove\| = (d−25)/(R−25) + 0.3`，`R − 25 = 320.2 px = W/8`，「实测比该式低约 0.0007」 | `touch-live-verify-12651` §5.1 | 斜率是 `0.7/(R−25)` 而不是 `1/(R−25)`；`R − 25 = 224.17`，`R = 249.17 = H/6`；「低 0.0007」是触点取整（实际距离少 `0.25 px`） | §2.1、§2.2 |
| 「静态摇杆中心 `(0.15W, 0.5508H)`」 | 同上 §5 | 中心是 `(stick_x·W, stick_y·H)`，`H` 是 `GuiData` 的高 `1495`：`(384, 822.25)`；按客户区高 `1494` 折算才显得是 `0.5508` | §2.3 |
| `R = (moveArea.x1 − x0)/3`，「`moveArea` = 控件区域」 | `touch-joystick-dpad-12651` §5.2 | `R` 取自 `mDefaultMoveStickArea()`；`mArea()` 是整屏，只用于接管半区和 Move 态的指针 containment | §2.3 |
| 「疾跑候选 = `mSprintOnMovement() && dist > 1.05R`，`mStartTimeMovingOutsideMaxZone` 的计时阈值未读到」 | 同上 §0 #13、§5.3 | 没有计时：该字段在本版控件代码里无读写点，疾跑键每拍组合产生 | §2.5 |
| 「摇杆原点写入点未定位」 | 同上 §5.3、§8 | 动态 = 落点（`0x14070A6B3/BC`、`0x14070BF80/88`），静态 = 默认摇杆区中心（`0x14070B720/734`、`0x14070B5E7/5FB`）；Move 态不改写 | §2.4 |
| 「离开 Move 状态时松开 `mSprintButtonId`（`0x1407095BF`）」 | 同上 §5.2 | 松键有门：只在 `isInputSprinting() && !sprintOnMovement()` 时发；「移动时疾跑」开启时抬指不松键，`sprint` 位锁存 | §2.5 |
| 「key 3 在按模式表里命中的不是键鼠/触屏那一项，按 `InputMode` 编号它应是手柄项，其派生曲线未读出」（`v ≈ 0.628`） | `touch-live-verify-12651` §4、§9 | 命中的是手柄项，值为派生选项的种子 `0x3F20C49C = 0.628f`（`0x1420E84FE`），不是曲线算出来的 | §1.7 |
| 派发单锚点「左/右摇杆死区、曲线与事件发射核心在 `GamePadMapper::$tick`（`0x140349430`）」 | 本次派发单 | `tick` 只有事件发射与数字方向重复；死区与归一化在 `GameControllerHandler_GameCore`（`0x14008E4D0` / `0x14008E510`） | §1.1–1.3 |
| 派发单成员偏移「`mStaticJoystick +0x1F0`、`mDefaultMoveStickArea +0x270`、`mSprintOnMovement +0x3F0`」 | 本次派发单（沿用 SDK 头） | 二进制里这三个 `std::function` 在 `+0x228`、`+0x2A8`、`+0x428`（`tick` 的读取指令），比 SDK 声明多 `0x38`；派发单其余状态字段偏移（`+0x53C`、`+0x54C`、`+0x578`、`+0x580`、`+0x594/+0x598`、`+0x5AC/+0x5B0`）与二进制一致 | §2.3–2.5 |

---

## 5. 未定位（`unresolved`）

| 项 | 已确认 | 缺什么 |
| --- | --- | --- |
| `0x397763f` 的来源 | 字面量 `0x3ECBA797 @ 0x14E6A565C`，`refresh` 装进 `xmm7` 传给 `normalizeAxes` | 它由什么算来（`0.2395398` 是 `7849/32767`，右摇杆没有对应的 `8689/32767`） |
| GameInput 摇杆轴的符号约定 | 由映射表符号反推：`+x` 右、`+y` 上 | 无手柄，未实测 |
| 手柄反转 Y 的消费点 | `ctrl_invertmouse_gamepad:1` 不改 mapper 绑定 | `Options::vtable[58]`（`0x140FB5CB0`）对 key 3 的消费者 |
| `0x183 → 0x18D` 曲线回调的输入模式触发 | 注册点 `0x1420BA789`（经 `0x14210DBA0`）；`Options::vtable[42]`（`0x140FB4E70`）以一个 `int` 为 key 通知九个按端选项的观察者 | 谁调用 `vtable[42]`、传的是不是当前输入模式；`[holder]+0xF8` 注册表到 `+0x80` 链表的连接；手柄成为当前模式后键 3 是否如 `[推断]` 变成 `curve(0.5)` |
| `refresh` 的调度者 | `refresh()` 尾调 `vtable[2](this, 1)`；SDK 有 `mPollingThread` | 轮询线程的启动点与周期 |
| `mArea()` 整屏矩形的写入者 | `0x14436C860` 返回捕获对象 `+0x98` | 布局对象里这 16 字节由谁写、自定义布局（`gfx_*`）是否改它 |
| `GuiData` 高比客户区多 1 | `+0x4C = 1495.0`，`GetClientRect` 高 `1494` | 谁写 `GuiData+0x48/+0x4C` |
| `isInputSprinting` 的精确语义 | lambda `0x14436B8F0` = 触屏允许 && `sub_14434DC10` && 选项 10 && `sub_14434E020` | `sub_14434DC10` / `sub_14434E020` 的含义；「移动疾跑时不松键」的实测 |
| 拖出 `mArea()` 的释放 | 代码路径存在（`0x140708F51..0x140708FA9` 的 containment） | 本机 `mArea()` 是整屏，窗口内触发不到 |
| `TurnRaw(3)` 的消费者 | `_handleStickEvent` 每条 raise 绑定都发一次 | 谁读它（slot 27 忽略） |
| `OptionID 0x286/0x287/0x288` 的注册名 | 运行期值 `0.15 / 0.55 / 1.0` 与存档 `gfx_moveStickX/Y/Scale` 吻合 | 名字表核对；`0x0FE`、`0x101` 同 |

---

## 6. 边界

- 手柄部分全部是静态结论；运行期只读了两张表。§1.6 的表按 `dt = 1/60` 与满偏转计算。
- 触屏只测了 `2560×1494` 一档窗口、右手布局、`ctrl_sprintonmovement` 开/关两态；左手布局、其它分辨率、经典 D-pad 布局未测。
- 疾跑阶梯的「读回时刻」包含一次管道往返（`20 ~ 100 ms`），它晚于保持时长；判定「下一 tick 即置位」依赖的是延迟实验里 `tick` 号只前进了一拍。
- 探针占用机器：每个会话重启游戏并要求游戏在前台。脚本在连续 `8 s` 没有键鼠输入后才启动下一个会话；出现真实输入、失焦或 `out/stick-joystick-STOP` 时当前会话立即中止。`r01-002` 的四个会话之间没有被打断；被取代的 `r01-001` 里 `invert` 会话首次安装 hook 时线程挂起超时，脚本对该实例 `--force-stop` 后重试成功。
- 本轮未改 `mod/`、`driver/`、`tests/`。

# resume: stick-joystick-12651

- version: `1.26.51.01`
- goal: 静态闭合 1.26.51.01 手柄摇杆前端 GamePadMapper（左右摇杆死区、响应曲线、移动输出、视角转角公式与 key=3 灵敏度），并静态+实机闭合触屏虚拟摇杆 calibrateMoveDelta 精确闭式公式（解释 +0.3 抬升与 45° 斜向增幅）、自动疾跑保持时间阈值及动态摇杆模式
- environment: -
- current round: 1
- last record: r01-022
- journal: `skills/bedrock-re/findings/1.26.51.01/cases/stick-joystick-12651/journal.jsonl`

## Confirmed (static closure required)

- r01-008: GamePadMapper::$tick（0x140349430）尾部对每个 mStickTurnData 项每帧发一条 Turn(x·dt·0.45f, y·dt·0.45f)，dt 是 steady_clock 相邻两次 tick 的秒差；tick 内没有死区与曲线（常量只有 0.5f / 0.45f / 0.3f / 0.04f / 0.2 / 0.3f） [code; 0x14034B095..0x14034B712：0x14034B0BB / 0x14034B0DA call 0x14066D030（steady_clock::now）、0x14034B0F4 subsd、0x14034B11C cvtsd2ss；0x14034B45E / 462 / 467 / 46C 的 ·dt·0.45f（0.45f @0x14E758C30）；事件 0x14034B529（0x103 = Direction）..0x14034B53A；0x14034B471..0x14034B48A 的 FLT_EPSILON 门]
- r01-009: 手柄视角的完整公式：每帧 Δyaw = +0.135·k·xAxis·r_x·dt，Δpitch = −0.0945·k·yAxis·r_y·dt（度），k = 9600·(0.15 + 0.6·v)³，v 是 getGameSensitivity(3) 读到的 OptionID 0x18D 键 3 项；上下恒为左右的 0.7；k₃ = 1403.4873 时满偏转偏航 189.471 °/s、俯仰 132.630 °/s [code; slot 27（0x1404C02B0）把 Turn 累加进 [this+0x38] / [this+0x34]；slot 15（0x1404B91F0）：k = 9600f·(0.15f + 0.6f·v)³，key == 3 → f = 0.7f（0x1404B9A80..0x1404B9A83），turn({p·0.3f·f, y·0.3f})；与 0x14034B45E..0x14034B46C 的 0.45f 相乘得 0.135 / 0.0945]
- r01-010: k₃ = 1403.4873 不是 ctrl_sensitivity2_gamepad 默认值 0.5 代入曲线的结果：OptionID 0x18D（派生灵敏度）由 builder 0x14091F240 给键 1/2/3 播下种子 0x3F20C49C = 0.628f（定义点 0x1420E84FE），原始滑条 OptionID 0x183 的种子是 0.5f（0x1420C15B8）；存档滑条为 0.8 时键 3 才是 curve(0.8) = 0.7489980 [code; 0x1420E851E：call 0x14091F240(options, 0x18D, …)，[rsp+0x30] = 0x3F20C49C（0x1420E84FE 写入）、[rsp+0x38] = 0、[rsp+0x40] = 0x3F800000；0x1420C15B8：同一 builder，0x183，默认 0x3F000000；builder 对两张按端表（+0x18 与 +0x58）各播键 1/2/3 = clamp(default, lo, hi)（0x14091F362 / 399 / 3BA 与 0x14091F3DB / 3FC / 41D）；getter 0x140FB5BA0（Options::vtable[55]）读第一张表]
- r01-011: 0x183 → 0x18D 的曲线回调（vtable 0x14E7FD6B0，_Do_call 0x14217A260）是一个挂在选项 0x183 上的观察者：注册在 0x1420BA789..0x1420BA7B4（0x14210DBA0(this, 0x183, &fn)），通知带 int const& key（0x14093EAB0 逐个调 fn->vtable[2]），写回经 0x14091CEB0；Options::vtable[42]（0x140FB4E70）对一个 int 参数把九个按端选项 {0x183, 0x256, 0x257, 0x258, 0x185, 0x186, 0x188, 0x189, 0x18B} 的观察者各通知一次 [code; 0x1420BA789..0x1420BA7B4（lea 0x14E7FD6B0 → call 0x14210DBA0，edx = 0x183）与 0x1420BA7B9..0x1420BA7E0（vtable 0x14E7FD6E0，0x256）；0x140FB4E70..0x140FB5222：mov esi, edx、vtable[27](this, id, &out)、0x140FB4EBF 起九次 call 0x14093EAB0([holder+8]+0x80, option, &mode)；槽 42 = Options vtable 0x14E79FF10 + 0x150]
- r01-014: 触屏摇杆整形 calibrateMoveDelta（独立函数 0x1407089A0..0x140708A53；$tick 内逐指令一致的内联副本 0x14070BDD9..0x14070BE96）的闭式是 out = −( v·(1 − 0.3·|u_c|) + 0.3·u_c )（逐分量 c；v 为摇杆向量，u = v/|v|）：轴向 0.7m + 0.3，45° 0.7879m + 0.3 [code; 0x1407089A8..0x140708A47：取反（xorps sign mask 0x14E6022E0）、len、u_c = v_c / len、ax = ux·0.3f（0x3E99999A @0x14E758C38）、out_c = (1 − |ax|)·X + ax；内联副本 0x14070BDD9（取反）、0x14070BE32（×0.3f）、0x14070BE65..0x14070BE96（逐分量合成）]
- r01-015: 整形的输入向量来自 Move 状态 0x140708FCF..0x140709075：dist = hypot(触点 − mMoveTouchX0/Y0)，dist <= 25 不发移动，m = (min(dist, R) − 25)/(R − 25)，v = (dx, dy)/dist·m；整形总是执行，只有 isInputSprinting() && !sprintOnMovement() 时先把前后分量换成 sign(my) [code; 0x140708FCF..0x140708FFC 的 dist、0x140709000 的 dist <= 25 分支、0x140709061..0x140709075 的 m 与 v；路径选择 0x1407090A8..0x1407090FA，sign(my) 在 0x14070BDD9..0x14070BDE8（my / |my|）]
- r01-017: 触屏摇杆的半径与静态中心来自 mDefaultMoveStickArea()（this+0x2A8 的 std::function，_Do_call 0x14436FD00）：边长 0.5·stick_size·frame_a·H，中心 (stick_x·W, stick_y·frame_a·H + (frame_b + 1 − frame_a)·H/2)，W / H 是 GuiData 宽高，再经 0x14434EAF0 夹进屏幕；2560×1494 下区域 [10.25, 757.75] × [448.5, 1196]，R = 249.1667，中心 (384, 822.25) [code; 0x14436FD00..0x14437010A：GuiData 宽高（float +0x48 / +0x4C）、选项 0x0FE(a) / 0x101(b) / 0x286(d) / 0x287(e) / 0x288(f)、0x14437005C top = (1−a)·H/2、0x14437006C bottom = b·H/2、0x144370071..0x14437007B span = a·H、0x144370085 cy、0x14437009F half；R = (x1 − x0)/3 在 0x140708E7D..0x140708E87；GuiData 来自 ClientInstance::getGuiData 0x145DC5760（返回 [client+0x650]）]
- r01-018: mArea()（this+0x40 的 std::function，_Do_call 0x14436C860，返回布局对象 +0x98 处的 16 字节）在本机是整屏 [0, 2560] × [0, 1494]；动态模式下摇杆接管 mArea() 的左半（右手）× [y0, y1]，另一半归转视角；静态模式的接管区是默认摇杆区；Move 态的指针 containment 用 mArea() [code; 0x14436C860：movaps out, [ [impl+8] + 0x98 ]；接管区 0x140708C71..0x140708E79（mStaticJoystick() 读 this+0x228 @0x140708AD5，mIsLeftHanded 读 this+0xE8）；静态接管 0x140708C1C..0x140708C2D；Move 态 containment 0x140708F51..0x140708FA9]
- r01-019: 摇杆原点的规则：动态模式 = 落点（0x14070A6B3/BC、0x14070BF80/88），静态模式 = 默认摇杆区中心（0x14070B720/734、0x14070B5E7/5FB）；Move 状态只读原点，从不改写——不跟随、不钳制 [code; mMoveTouchX0/Y0(+0x5AC/+0x5B0) 在 $tick 里的四个写入点；Move 状态 0x140708F1C.. 只读原点，指针不在 mArea() 内或 state != Pressed 时按「指针消失」处理（发 Move(0, 0)、mMoveState = 0）]
- r01-020: 触屏摇杆的自动疾跑没有保持计时：mStartTimeMovingOutsideMaxZone(+0x580) / mStartTimeTurningOutsideMaxZone(+0x588) 在全部触屏控件代码里没有读写；疾跑键状态每拍组合产生 outsideMax = sprintOnMovement() && dist > 1.05·R，sprintOnMovement() 为真时每拍发一条 Button(mSprintButtonId, state = outsideMax) [code; 对 0x1406EC000..0x140710000 做位移 0x580 / 0x588 的访问扫描，只命中 0x140701ED8 的 movdqu [r15+0x580], xmm0（TouchMapper::$setMapping 清零）；0x140709079..0x14070908B（1.05f @0x14E76CD6C、ucomiss、seta、and bl）；0x14070BEB5..0x14070BF07 → call 0x14033F020]
- r01-021: 抬指时的松键只在 isInputSprinting() && !sprintOnMovement() 时发出（0x14070957D..0x1407095D1，Move 态同构判定 0x1407095BD）：开启「移动时疾跑」后在环内抬指，sprint 输入位锁存为真，直到下一次摇杆读数落在环下或死区 [code; 0x1407090AC..0x1407090F0：mIsInputSprinting（this+0x468）为假 → 0x1407090F6（不松键）；mSprintOnMovement（this+0x428）为假 → 0x1403532D0(queue, mSprintButtonId, …) 松键；为真 → 0x14070BDD9（进整形分支，不松键）；0x1407095BD 的同构判定；isInputSprinting 的 lambda 0x14436B8F0 = sub_14434DE00 && sub_14434DC10 && 选项 10 && sub_14434E020]
- r01-022: 可回填社区 Wiki 的 Stick 栏与摇杆页公式：ΔYaw = 0.135·k·r_x·Δt，ΔPitch = −0.0945·k·r_y·Δt，k = 9600(0.15 + 0.6·v_gamepad)³；手柄左摇杆逐轴 0.23954、右摇杆径向 0.397763 的死区归一化；触屏 out_c = u_c·(m·(1 − 0.3·|u_c|) + 0.3)，m = (min(d, R) − 25)/(R − 25)，默认 R = 屏幕高/6，疾跑 d > 1.05·R [code; 同手柄公式、两个归一化函数、calibrateMoveDelta 与默认摇杆区 lambda 的静态闭包（见对应 claim 的 static_closure）]

## Open / pending

- r01-003: 1.26.51.01 游戏实例（超平坦测试，2560x1494）：运行期 Options 按端表(0x183/0x185/0x18D/0x256)、GamePadMapper 绑定表、触屏摇杆整形/疾跑环/计时/锁存、动态原点；本机无手柄，手柄数值全部来自静态 (inconclusive)
- r01-012: 对真实手柄玩家，默认存档下生效的手柄项应是 curve(0.5) → k = 1108.7（149.674 / 104.772 °/s），1403.4873 只属于「读键 3 而手柄从未成为输入模式」的分支 (inconclusive)
- r01-013: ctrl_invertmouse_gamepad:1 不改变 GamePadMapper 的摇杆绑定（两根摇杆的 x / y 轴符号都不变）；手柄反转 Y 的消费点 unresolved (live-only)
- r01-016: 闭式对实测的残差：前置会话 21 点与本次 41 点全部逐位复现，最差残差 6e-8（1 ULP）；唯一参数 R = 1495/6 = 249.1667 (live-only)

## Next actions

- closed

## Pointers

- facts: `skills/bedrock-re/findings/1.26.51.01/cases/stick-joystick-12651/facts.md`
- old account: `skills/bedrock-re/findings/1.26.51.01/cases/stick-joystick-12651/old-account.md`
- probes: `skills/bedrock-re/findings/1.26.51.01/cases/stick-joystick-12651/probes`

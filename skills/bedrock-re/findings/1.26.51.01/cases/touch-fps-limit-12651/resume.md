# resume: touch-fps-limit-12651

- version: `1.26.51.01`
- goal: 静态+实机闭合 1.26.51.01 内置限帧（gfx_max_framerate/gfx_vsync/frame_pacing_enabled）的实现与 Timer alpha（slot 15 浮点参数 c）的 0.02 粒度成因，并在多档固定 FPS（60/100/120/144/200 等）及连续多拍滑动下实测单帧 g、单拍 Σg 分布与实际限帧精度
- environment: -
- current round: 1
- last record: r01-020
- journal: `skills/bedrock-re/findings/1.26.51.01/cases/touch-fps-limit-12651/journal.jsonl`

## Confirmed (static closure required)

- r01-004: 游戏内「帧率限制」滑条是离散档位表 [30, 35, 40, 45, 50, 55, 60, 0]（0 = 无限制）；gfx_max_framerate（0xF6）与 gfx_max_framerate_advanced（0xF7）共用同一张表，没有 60 以上的档 [constant; 0x14E7FC1FC 起 32 字节的 8 个 int（pe_map PeImage.read）；静态初始化 0x1421C3091 / 0x1421C30E5 把它拷进向量 0x151D5E788..0x151D5E798；注册表在 0x1420D79C1 / 0x1420D7BD6 两次取同一个向量地址传给构建器 0x140921560]
- r01-005: Options::getMaxFrameRate（0x142113D60）经 getEffectiveMaxFramerateOption（0x142113DD0）取选项：getGraphicsMode（0x142115F40）== 2 时是 gfx_max_framerate_advanced（0xF7），否则 gfx_max_framerate（0xF6）；本机 graphics_mode:2，设置界面的滑条写 0xF6，因此拖滑条不改变帧率 [code; 0x142113D60..0x142113E15 与 0x142115F40 的反汇编：cmp al,2 / sete r8b / or r8d, 0xF6；getGraphicsMode 的 vtable[76]() 非零→2、vtable[74]() 非零→3、否则 get(0x2BF)；Options::get 0x140FB4D90 = this->[0x10 + id*8]（id <= 0x335）]
- r01-006: 限帧器在 MinecraftGame::update（0x1407D31E0）尾部：fps = getMaxFrameRate()；fps > 0 时预算 = 1000.0f / fps ms，剩余 = 预算 − (now − [0x151D2F6B0])，剩余 > 0 且门控字段允许时 fps >= 21 用 yield 自旋、fps < 21 用 sleep_for；fps <= 0 时改问全局服务 0x151D1EBF0 的 vtable[20]()（本机 <= 0：既不等待也不写时间戳）；限帧器内没有范围钳位 [code; 0x1407D63A5..0x1407D6C47 的反汇编（pe_map --disasm）与调用者 0x1407D9E40 的 IDA 反编译逐条读出]
- r01-007: Timer::advanceTime（0x1447322E0）用 getMillisecondsSinceLaunch（0x1447324C0：steady_clock 纳秒截断成整数毫秒）计时，a = (float)(dt/1000)·mAdjustTime；preferredFrameStep = 1/60 时做帧步长对齐（w = clamp(pfs − a + rem, 0, 4·pfs)，a −= rem − w，rem = w）；mAlpha = mPassedTime。因此 mAlpha 按 0.02 tick（1 ms）的整数倍变化，对齐生效时恰为 1/3 tick [code; 0x1447322E0..0x1447324BB、0x1447324C0..0x144732518、0x144732110..0x1447321EB 的反汇编 + SDK mc/util/Timer.h 的成员布局 + 调用点 0x1407D9F82 movss xmm1,[0x14E76E280]]
- r01-008: gfx_vsync（0x34）与 frame_pacing_enabled（0x314）改动时经 0x14077C0D0 注册的观察者通知渲染器：0x140860660 读选项字节存 [0x151D1C1E0]+0x30 并调 FrameBuilder::updateVSync(value)（vtable +0x100）；0x140860920 → 0x1407BB220 调 FrameBuilder::updateFramePacing(false)（vtable +0x108，恒传 0） [code; 0x14077CE56..0x14077D242、0x140860660..0x140860866、0x1407BB220..0x1407BB42C 的反汇编；槽序按 SDK FrameBuilder.h 的虚函数声明序]
- r01-009: 滑条型选项从字符串落值时取最近的档：vtable 0x14E778FB0 的槽 4/10 = 0x140921F90 解析整数，值在表内直接采用，否则取 |档位 − 值| 最小的档（并列取先出现者），表为空才钳到 [+0x14, +0x10]；options.txt 写 120 → 60、写 37 → 35 [code; 0x140921F90..0x140922084 与构建器 0x140921560..0x140921970 的反汇编：对象 +0x10 = max_element(表)、+0x14 = min_element(表)、+0x18 = 值、+0x20 = 带表标志、+0x28 起是表拷贝；默认值取最近档 0x140921808..0x140921817、钳位 0x140921821..0x14092183E]
- r01-010: LocalPlayer::turn（0x144761610）在「物品使用中」记录非空时把转角乘上 min(1, v/D)：v = (*[o+8])->vtable[69]()`（望远镜 0.05），D = Options::getSpyglassDamping(InputMode)（0x140FB5940）；门控是 this->vtable[77]() 取出的记录 o 与 this+0x730 的同类记录 [code; 0x144761610..0x1447617B2 全函数反汇编 + 0x142486F60..0x142487094、0x140210EB0..0x140210FA2 两个非空判定逐条读出]
- r01-014: [勘误] 前一案「g 是两次调用之间过去的 tick 小数（0.02 的整数倍）」：只在 float32 舍入意义下成立；帧不短于 1/60 s 时按整数毫秒走，限 60 FPS 时每帧恰 1/3 tick [code; slot 15（适配器 0x140889540 读 Timer::mAlpha）的 g 由 fl(alpha + n) − fl(prev + n) 构成（前一案的静态结论）；Timer::advanceTime 0x1447322E0 的整数毫秒时钟与帧步长对齐块 0x1447323EF..0x144732428]
- r01-015: [勘误] 前一案「一拍之和 Σg 实测 0.88–1.02，随渲染帧落点变化」：|Σg − 1| ≤ 帧间隔 / 50 ms 有确定的上界，每拍整数帧时恒为 1 [code; slot 14 每拍第一帧结算一次、slot 15 每帧一次 turn(g·T_k·0.15) 的结构（@analog_look_accumulator，前一案的静态结论）⇒ 一拍内各帧 g 之和等于两帧之间的 tick 数]
- r01-016: [勘误] 角色表把 0x140FB5BA0 记作 Options::getSensitivity：按 IOptionRegistry.h 的虚函数序它是槽 55 的 getGameSensitivity(InputMode)；getSensitivity 在槽 50 = 0x140FB57B0 [code; vtable 0x14E7FC490 与 0x14E79FF10 的槽 50 / 55 读出 0x140FB57B0 / 0x140FB5BA0；SDK IOptionRegistry.h 的虚函数声明序（槽 = 序号 + 13）]
- r01-017: [勘误] 派发单锚点「ctx->vtable[+0x1268]() 返回计时器对象」与「对象 +0x14 = 0.0666667 是帧时长」：+0x1268 是 Timer* 的成员偏移（适配器直接读 [game+0x1268]+8，没有虚调用），+0x14 是 mFrameStepAlignmentRemainder 停在的上限 4/60 [code; 0x140889540 的反汇编（mov rax,[rcx]; mov rax,[rax+0x1268]; movss xmm1,[rax+8]）、SDK mc/util/Timer.h 的成员布局、0x1447322E0 的对齐块]

## Open / pending

- r01-002: 11 live sessions (slider caps 30/40/50/60 both keys, unlimited, VSync alone and with 60/40 caps, 60 + frame pacing, slider key only, out-of-table 120): frame cadence from the Timer::mAlpha watchpoint, limiter branch probes, 12 single-tick touch drags and 3 uniform 10-tick drags per session; options.txt restored byte-for-byte (inconclusive)
- r01-011: 两个帧率键都写成目标值时限帧精确：35 / 40 / 50 / 60 档实测与目标差 ≤ 0.02%（帧间隔标准差 0.08–0.09 ms）；带执行观察点的 30 / 60 档低 0.4%–0.6%；VSync 开不限帧 120.00 FPS；VSync 开再限 40 仍 40.00 FPS；帧步调开再限 60 60.00 FPS；不限帧 181–208 FPS 随会话波动 (live-only)
- r01-012: 单拍拖动（dx = 100 px，名义 29.14148°）的每拍 Σg：40 FPS 0.98–1.00（每帧 0.5）、60 FPS 1.000–1.013（每帧 1/3）、30 FPS 0.66 / 0.68、35 FPS 0.56–1.14、50 FPS 0.80 / 1.20、VSync 0.84–1.02、不限帧 0.92–1.06；|Σg − 1| 不超过帧间隔 / 50 ms；单帧 g 落在整毫秒值或 1/3 tick 的 float32 容差内 (live-only)
- r01-013: 连续匀速拖动（10 拍 × 50 px）的总转角在整数帧/拍时是名义值（40 与落成 60 的 120 档差 < 0.01%，VSync 99.87%–100%），非整数帧/拍时系统性偏低（30 FPS 86%–89%，50 FPS 94%–97%，35 FPS 96%–102%）：slot 14 在每拍第一帧结算，累加窗口一长一短，大 T 落在帧数少的拍上 (live-only)
- r01-020: 未定位：FrameBuilder::updateVSync 在呈现层的落点与自适应（2）的含义；updateFramePacing(true) 的调用者；其它图形模式下设置界面显示哪一个帧率滑条；options.txt 加载器调用槽 4/10 的调用点；平台覆盖与 this->vtable[24]()；fps <= 0 时全局服务的身份；限帧门控字段的语义；触屏按下何时开始「使用」望远镜 (inconclusive)

## Retracted / errata

- r01-018 (erratum of -): 帧率上限可以设成 100 / 120 / 144 / 200 等档并逐档实测 [refuted]
- r01-019 (erratum of -): 预跑里连续拖动后状态角只变 12.7°、下一次拖动又全额生效，是游戏把视角回滚 [refuted]

## Next actions

- closed

## Pointers

- facts: `skills/bedrock-re/findings/1.26.51.01/cases/touch-fps-limit-12651/facts.md`
- old account: `skills/bedrock-re/findings/1.26.51.01/cases/touch-fps-limit-12651/old-account.md`
- probes: `skills/bedrock-re/findings/1.26.51.01/cases/touch-fps-limit-12651/probes`

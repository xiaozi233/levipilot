# resume: tapping-12651

- version: `1.26.51.01`
- goal: 建立并实机验证 1.26.51.01 完整的 Tap 点按微调位移基准表（校验社区旧表 12 项 walk/shifted/sprint/blocking 与 A7 tap、揭露旧表 blocking 0.20 误用、补齐 float32 FLT_EPSILON 截断滑行总距离、多拍点按、空中各拍点按与冰/黏液/灵魂沙材质对照，以及 1-tick 精准点按的输入相位与可行性边界）
- environment: -
- current round: 1
- last record: r01-025
- journal: `skills/bedrock-re/findings/1.26.51.01/cases/tapping-12651/journal.jsonl`

## Confirmed (static closure required)

- r01-009: 旧 ApplyFriction（0x142DE2010..0x142DE21CA，Actor 路径）写回 StateVector 分量时都是 |v| < FLT_EPSILON ? 0 : v × 乘子：cmpless |v|, eps → andnps 乘子 → mulss，eps 比较在乘法之前的输入上；玩家 mPosDelta 递推与之同构（[实测]） [code; 0x142DE214B..0x142DE218E：movss xmm0,[rax+0x18]; andps xmm0,|掩码 0x14E5C6380|; movss xmm5,[0x14E6AE4C0]（0x34000000 = FLT_EPSILON）; cmpless xmm4,xmm5; andnps xmm4,xmm3; mulss xmm4,xmm0; movss [rax+0x18],xmm4，+0x20 的写回在 0x142DE217F..0x142DE218E 同构；乘子 xmm3 由 0x142DE207A..0x142DE2148 算出。固定 0.91f（0x14E76D2D8）的 +0x18/+0x1C 写回在 0x142DE2024..0x142DE206B，结构相同。pe_map --disasm 0x142DE2010 离线反汇编。]
- r01-010: 使用物品的减速是先把因子平方再乘进 MoveInputComponent 的两个水平分量：movss xmm0,[rdx]; mulss xmm0,xmm0; [r8+0x24] *= xmm0; [r8+0x28] *= xmm0；默认因子 0.35f，所以倍率是 0.1225 而不是 Java 的 0.20 [code; 平方与乘入：0x14C60F080..0x14C60F0AB（movss xmm0,[rdx]; mulss xmm0,xmm0; movss xmm1,[r8+0x24]; mulss xmm1,xmm0; movss [r8+0x24],xmm1; mulss xmm0,[r8+0x28]; movss [r8+0x28],xmm0; mov [r9],0; ret）。默认值：movss xmm6,[0x14E7F8A98] 于 0x14C5F5E15，常量 0x3EB33333 = 0.35f。pe_map --disasm 离线反汇编；与 spyglass-item-use-12651 §1.4 一致。]
- r01-011: 潜行速度倍率的三个常量 0.3f、0.15f、1.0f 在同一个系统函数里相邻装载（0.3 + 0.15 × Swift Sneak 等级） [constant; 0x14B192D04 movss xmm6,[0x14E758C38]（0x3E99999A = 0.3f）；0x14B192D0C movss xmm7,[0x14E6AE4DC]（0x3E19999A = 0.15f）；0x14B192D14 movss xmm8,[0x14E5A7060]（0x3F800000 = 1.0f）；所在函数 0x14B192C50..0x14B193420。pe_map --disasm 离线反汇编；与 sneaking-crawling-12651 §3.1 一致。]
- r01-012: 疾跑跳的水平冲量由冲量处理时的 SPRINTING 位门控：test byte ptr [rbx],8；置位时把 0.2f × sin/cos(yaw) 加到 mPosDelta 的 x/z [code; 0x1495E940C test byte ptr [rbx], 8 → je 0x1495E9479；0x1495E9434 movss xmm1,[0x14E6AE454]（0x3E4CCCCD = 0.2f）；x：0x1495E9441..0x1495E945C（subss 后写 [r12+0x18]）；z：0x1495E9466..0x1495E9472（addss xmm1,[r12+0x20]; movss [r12+0x20],xmm1）。pe_map --disasm 0x1495E9400 离线反汇编；与 sprint-12651 §5 一致。]
- r01-013: WasOnGroundFlagComponent（0x85C63FFD）由 PostAIUpdateSystem 维护：tick 取 OnGroundFlagComponent（0xC29078A0）的集合，实体在集合里就加上该组件、不在就移除，即每拍 PostAI 阶段把「上一拍是否在地面」镜像成组件 [code; 名字字面量 0x14EC3572F 'PostAIUpdateSystem' 于 0x146823397 装入，vtable 0x14EA4FF40 于 0x14682337F 装入、slot[5] = 0x149015B50（tick，0x149015B50..0x149016216），注册调用 0x1468233BA。tick 在 0x149015DFF / 0x149015FED / 0x1490161DB 三处先 mov edx,0xC29078A0 + call 0x141E15DC0 取集合，再 call 0x148FEBB60。helper 0x148FEBB60..0x148FEBD04：在集合里 → 查 0x85C63FFD 的池（call 0x14253F9D0，edx=0x85C63FFD 于 0x148FEBBD4），没有则 call 0x14021FF90 加上；不在集合 → 0x148FEBC50 起再查池，已有则经池 vtable 间接调用 [0x14F0FBA8] 移除。pe_map --disasm/--xrefs/--find-str 与 PE 直读 vtable 离线完成。]（见 r01-025 勘误）
- r01-014: 站在蜂蜜/黏液块顶面时每拍水平待执行位移另乘 0.4 + 0.2 × |mPosDelta.y|（|dy| < 0.1 时），代码在 HoneyBlock::onStandOn；黏液块上的 1 拍点按链必须带这个因子才逐位吻合 [code; HoneyBlock::onStandOn 0x1466BA420..0x1466BA5B6：mov edx,0xC67426F3（0x1466BA43F）取 ADF、test dil,2 查潜行位（0x1466BA53C/0x1466BA555）；mov edx,0x1B5D5238（0x1466BA4CC）取 StateVector；movss xmm0,[rax+0x1C]（0x1466BA55B）；ucomiss xmm0,[0x14E6AE460]（0.1f，0x1466BA560）；mulss xmm0,[0x14E6AE454]（0.2f，0x1466BA570）；addss xmm0,[0x14E602290]（0.4f，0x1466BA578）；mulss xmm1,xmm0（x，0x1466BA585）；mulss xmm0,[rax+0x20] 后写回（z，0x1466BA58E..0x1466BA593）。pe_map --func 0x1466BA420 离线反汇编，与 honey-block-12651 §六 一致。]
- r01-025: （勘误 r01-013，只更正一处地址）WasOnGroundFlagComponent（0x85C63FFD）由 PostAIUpdateSystem 维护：tick 取 OnGroundFlagComponent（0xC29078A0）的集合，实体在集合里就加上该组件、不在就移除；移除分支是经 CFG 派发槽 0x14F0FBAA8 的间接调用（r01-013 误写为 0x14F0FBA8，少一位） [code; 同 r01-013，仅更正：helper 0x148FEBB60..0x148FEBD04 的移除分支在 0x148FEBCE1 是 call qword ptr [0x14F0FBAA8]（pe_map 注解 0x14f0fbaa8，即 CFG 间接调用派发槽），不是 0x14F0FBA8。其余地址不变：名字字面量 0x14EC3572F（0x146823397 装入）、vtable 0x14EA4FF40（0x14682337F 装入）slot[5] = 0x149015B50、注册调用 0x1468233BA、tick 的三处调用 0x149015DFF / 0x149015FED / 0x1490161DB、集合获取 0x141E15DC0、池访问器 0x14253F9D0、加 = 0x14021FF90、不在集合分支起点 0x148FEBC50。]

## Open / pending

- r01-015: 地面 1 拍点按的位移逐位确定（每次 3 次重复总位移逐位相同）：walk 0.21585798、潜行 0.06475782、迅捷潜行 I/II/III（已保持）0.09713602 / 0.12951565 / 0.16189480、疾跑 0.28061676（疾跑键先按住与同拍按下相同）、使用物品 0.02644205（望远镜/面包/弓、同拍与已使用相同）、潜行 + 使用 0.00793314、迅捷潜行 III + 使用 0.01983023、请求疾跑 + 使用 = 0.02644205（疾跑被拒）、持盾与不持盾逐位相同、45° 斜按直线距离 0.21585930 / 0.06475779 无加成 (live-only)
- r01-016: 1 拍点按的 float32 递推：d(t) = mpd(t-1) + a(t)，mpd(t) = |d| < FLT_EPSILON ? 0 : d × 摩擦，摩擦与加速度族跟随上一拍的接地状态，摩擦系数是 fl(0.6 × 0.91) = 0.546000063419342（不是字面量 0.546f），位置由 AABB 增量平移得到；按键在行 T 进入 mMoveVector、位移落在行 T+1 (live-only)
- r01-017: 社区旧 Tap 表 12 行里 6 行正确（walk / shifted / sprint 与三项 A7，比值 1.0000~1.0001），6 行 blocking 全部错误：旧表用 Java 的 0.20 而基岩版是 0.35² = 0.1225，walk/shifted + blocking 与三项 A7 + blocking 偏大 1.633×，sprint + blocking 偏大 2.122×（使用物品时疾跑起不来） (live-only)
- r01-018: 平地跳有 11 个空中拍（冲量行 J 仍在地面，J+1…J+11 空中，J+12 落地）；A7 = 在最后一个空中拍按 W 1 拍，位移落在落地拍，walk 0.05888462、潜行 0.01766443、疾跑 0.07655191、使用物品 0.00721312；越早按越远，闭式 a × ((1 − rⁿ)/(1 − r) + rⁿ/(1 − f))，n = 12 − k (live-only)
- r01-019: 疾跑跳 +0.2 取决于疾跑何时建立：前进 + 疾跑与起跳同拍按下时起跳拍 mPosDelta.z = 0.20000000298023224、总位移 1.74930096；起跳前一拍已按住为 0.26956039667129517、总位移 2.24836349；起跳拍已松开前进则无冲量、总位移 0.49906206。同拍按法实测到时有时无的服务端纠偏，原因未归因 (live-only)
- r01-020: 头顶 2 格净空时起跳被裁到 +0.2、只有 2 个空中拍、J+3 落地；落地拍点按与平地 A7 逐位相同（0.05888462），下落拍点按与平地 k = 10 逐位相同（0.07318592），k = 1,2 与平地 k = 10,11 逐位相同（0.13207102）——剩下的空中拍数一样，距离就一样 (live-only)
- r01-021: 按住 N 拍的总位移恰是 1 拍的 N 倍（伸缩和：Σ(d − f·d前) = N·a），N = 2..5 与闭式逐位对上 (live-only)
- r01-022: 只换脚下一格地板时：草地 0.21585798（24 拍停）、灵魂沙 0.11742496（只缩加速度 ×0.544，摩擦仍 0.546，23 拍）、黏液块 0.05928421（12 拍，另乘顶面粘滞 0.4 + 0.2 × 0.0784）、冰与浮冰逐位相同 0.20785999（108 拍）、蓝冰 0.21879816（117 拍）——冰类加速度按 (0.6/slip)³ 缩小、摩擦按 slip × 0.91 变大 (live-only)
- r01-023: 1-tick 精准点按可行但必须走 tick 域注入并逐次硬校验：管道 set_input(ticks=1) 的按键本身干净但消费时刻有 0~2 拍抖动，两发请求的相对时序不可靠；宏回放（macro_run event_level，mod 在游戏线程按 tick 施加 Hardware HID 按键沿）相对时序确定，门闸只看按键行与冲量行的相对位置 (live-only)
- r01-024: r01-003 的退出码 1 不影响其数据：失败来自脚本当时末尾校验逻辑的缺陷，原始逐 tick 数据未被改动；修正后的同一脚本对同一份数据（加 r01-006 的 ss3_use_pre）离线复算为 exit 0 (live-only)

## Retracted / errata

- r01-025 (erratum of r01-013): （勘误 r01-013，只更正一处地址）WasOnGroundFlagComponent（0x85C63FFD）由 PostAIUpdateSystem 维护：tick 取 OnGroundFlagComponent（0xC29078A0）的集合，实体在集合里就加上该组件、不在就移除；移除分支是经 CFG 派发槽 0x14F0FBAA8 的间接调用（r01-013 误写为 0x14F0FBA8，少一位） [confirmed] — 原命题: WasOnGroundFlagComponent（0x85C63FFD）由 PostAIUpdateSystem 维护：tick 取 OnGroundFlagComponent（0xC29078A0）的集合，实体在集合里就加上该组件、不在就移除，即每拍 PostAI 阶段把「上一拍是否在地面」镜像成组件

## Next actions

- closed

## Pointers

- facts: `skills/bedrock-re/findings/1.26.51.01/cases/tapping-12651/facts.md`
- old account: `skills/bedrock-re/findings/1.26.51.01/cases/tapping-12651/old-account.md`
- probes: `skills/bedrock-re/findings/1.26.51.01/cases/tapping-12651/probes`

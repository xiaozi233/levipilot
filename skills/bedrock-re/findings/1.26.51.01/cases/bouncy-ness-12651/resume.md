# resume: bouncy-ness-12651

- version: `1.26.51.01`
- goal: 静态闭合与实机核验弹性方块（Slime/Bed/Shelf Mushroom）四阶段反弹公式、边界收缩与贴墙 Glitch
- environment: -
- current round: 3
- last record: r03-156
- journal: `skills/bedrock-re/findings/1.26.51.01/cases/bouncy-ness-12651/journal.jsonl`

## Confirmed (static closure required)

- r02-013: 同 tick 跳跃 Phase 4 的 max 写点是 0x1495E93F6/9405，候选普通跳速 0.42f [code; 0x1495E936F..9392 形成候选；0x1495E93F6 maxss xmm0,[r12+0x1c]，0x1495E9405 写回 StateVector+0x1C]
- r02-015: 贴墙 Glitch 候选纳入链闭合：外扩盒经 BlockSource+0xB0=0x142D882D0，Slime+0x30 严格三轴正重叠后由 gather 无条件追加，resolver 不做 X/Z 裁剪 [code; BlockSource vtable 0x14E8554E0+0xB0=0x142D882D0→0x142D883C0；Slime vtable 0x14EAACDF0+0x30=0x143182E50，provider 0x149638690/fallback 都要求非退化与查询盒三轴严格正重叠；gather 0x1431C35EB..35FA/0x1431C3640..3678 直接追加 MR+0x58/+0x70；resolver 0x141E144A0 无 X/Z overlap 裁剪]
- r02-017: 碰撞、restitution、重力修正/普通重力与 drag 在同一 E14 正向向量按注册序执行；JumpFromGround 的 max 在碰撞之前 [code; DefaultEntitySystemsCollection register 0x1425C5DD0 在 normal bit 追加索引（0x1425C66BF..C6），normal foreach 0x1425C6CF0 读 +0x38，walker 0x1425C82D0 正序（0x1425C83D0 add rsi,4）；E14 pass 0x1463B0B00 用 0x151DB9E14；movement/gravity/drag/jump helper 注册到同一 E14，setup 0x146822800 的直接调用序 jump→movement→gravity→drag]（见 r03-149 勘误）
- r02-036: 完整反弹公式静态闭合：ResetVerticalVelocity 在 ApplyRestitution 前清零 StateVector.y，最终为 0.98*(b|req|+|g|sign(req)(1-t)) [code; 注册窗口 0x14681B820..B84D 依次调用 FinalizeMove、restitution host、ResetHorizontal/ResetVertical 0x147CB7270、ApplyRestitution；reset 视图 0x147CD701D/7071 要求 MoveRequest+VerticalCollisionFlag+StateVector，叶函数 0x147CD7160 写 +0x1C=0；FinalizeMove 0x1463B3D1D emplace tag；consumer 0x1490426E0 addss；correction 0x142E0BF50..BF75 加 dv；drag 0x142DF17E9..17EF 乘 0.98]
- r03-149: 勘误 r02-017：0x14681A570 的 0x101 是 EntitySystemTickingMode{mNormalTick=1,mSingleTick=1} 位掩码，不是 E14 单一执行相位；r03-148 入口 hook 与 0.42f 独占写点静态证明 JumpFromGround 末次执行在 drag 之后 [code; SDK EntitySystemTickingMode.h 与 0x14681A570 (5个SystemCategory, mode 0x101)、drag helper 0x142DEE020 (A/D两类)、0.42f 全部写点仅在跳跃函数且内部无×0.98；r03-148 order_low/order_high 在落地拍观测到 bouncy_jump_tick 位于 bouncy_rest_tick/bouncy_drag_a/bouncy_drag_b 之后]
- r03-150: 勘误 r02-044：Round 2 高反弹对比混用了不同落点相位（0.52474278 与 0.50693828），且 JumpFromGround max 末次执行在 drag 之后、不受后续阻力改写 [code; 0x1495E93F6 maxss 在跳跃函数写入 0.42f 且函数内无 0.98 乘法；drag 叶子 0x142DF1790 在其之前已乘 0.98]
- r03-151: 勘误 r02-048：撤销其中“JumpFromGround max 在碰撞前”与“high jump 0.52474278→0.50693828 下降”表述，由 r03-148 同相位实验与 hook 序替代 [code; 0x14681A570 mode 0x101 与 0x1495E93F6 maxss；r03-148 同相位 low/high 与五入口 hook 调用序闭合 Phase 4]
- r03-152: 勘误 r02-107：Round 2 Group A 引用了失败探针 r02-098 及露天黏液/缺墙夹具错误并称正覆盖块未复现；r03-147 在真贴墙装置与全程 min_x>=401.29 下全部复现通过 [code; gather 水平单向外扩 0x1431C30B0..3116 → BlockSource+0xB0 0x142D882D0 → Slime 三轴严格正重叠 → resolver 0x141E144A0 无 X/Z 裁剪；r03-147 全部试次硬断言 min_x>=401.29]
- r03-153: 勘误 r02-138：Round 2 Group D 引用了失败探针及整层铺石“伪孤立”夹具得出“整格不缩、上半砖缩 0.3”；r03-142 在真孤立空气邻域下证实 Wiki 推论 3（整格缩 0.3、上半砖缩 0.6） [code; block_pos_resolver 0x141E144A0 以探针 Y-0.2 过滤 >Y-0.2 后取最高中心、同高取水平最近；真孤立外探 +0.3、整格同中心 (-0.5) 截断于 0.0、上半砖 (-0.25) 在碰撞即抢占 (-0.3)]
- r03-154: Group D（Round 3）：真孤立边界 401.29919、邻接整格 401.00000（缩 0.3）、邻接上半砖 400.70001（缩 0.6），移动 3 层雪覆盖与 7 次连续反弹全部精确符合静态公式（0 ULP） [code; block_pos_resolver 0x141E144A0 中心高度与距离决胜 + ResetVerticalVelocity/ApplyRestitution/ApplyGravityWithBounceCorrection/Drag 链；blocks() 校验 (401,-58,400)==air]
- r03-155: Group A（Round 3）：真贴墙装置（min_x=401.299988>=401.29）下静止不弹、朝墙 -X 必弹且候选 count 1→5，四大正覆盖块全弹、两大负块不弹，横向请求门槛为任一非零输入（0.001 起） [code; gather 水平单向外扩 0x1431C30B0..3116 + BlockSource+0xB0 0x142D882D0 + Slime 三轴严格正重叠 + resolver 0x141E144A0 无 X/Z 裁剪]
- r03-156: Group B 同拍跳跃与系统执行序（Round 3）：低反弹同拍跳跃得精确 0.42f（未乘 0.98），高反弹同相位保持 0.50693828（0 ULP），入口 hook 证实 jump_tick 末次执行在 restitution 与 drag 之后 [code; 0x14681A570 mode 0x101（mNormalTick+mSingleTick）、0x1495E93F6 maxss（jump body 内无 ×0.98）与 0x142DF1790 drag；r03-148 order_low/order_high 实测呼应（未按实体过滤）]

## Open / pending

- r02-027: 普通玩家 MovementAttributes.mBounciness optional 已启用但值为 0，ComputeRestitution 被绝对值门排除 (live-only)
- r02-028: 反弹门槛由落地拍请求速度决定：0.0784 首拍不弹，跨越 0.0784 落点后第二拍 0.155232 请求速度弹 (live-only)
- r02-029: Slime 首相位实测排除 Wiki b|hit| 公式，支持消费前有效 D.y=0 的 b|req|+dv 后乘 0.98 模型 (live-only)
- r02-042: Group B 十个相位的 Slime 反弹公式静态模型最大 1 ULP、中位 0.5 ULP，Wiki b|hit| 模型最大 1066278 ULP (live-only)
- r02-046: Group B 十相位公式复测再次达到静态模型最大 1 ULP、中位 0 ULP，Wiki 模型最大 1983210 ULP (live-only)
- r02-050: Slime 与 Bed 实机严格服从同一静态公式，拟合 b 分别为 1.0 与 0.75000003，静态残差均 0 ULP (live-only)
- r02-052: Group C 三类反弹方块拟合约 1.0/0.75/0.75，Straw Bed 为 0 阴性；Slime/Bed/两种 Shelf Mushroom 静态残差≤1 ULP (live-only)
- r02-058: Group C 完成：Slime/Bed/Shelf Mushroom 共享同一速度公式，Straw Bed 不弹，顶头与侧撞均不触发竖直反弹 (live-only)

## Retracted / errata

- r02-009 (erratum of r01-005): 勘误 r01-005：重力修正的 g/FallDistance 标志来自 ApplyGravityComponent，removal worker 清空整个 correction storage [confirmed] — 原命题: 重力修正函数内顺序为读 correction、加 dv、可选清 FallDistance、擦除 ApplyGravityComponent
- r03-149 (erratum of r02-017): 勘误 r02-017：0x14681A570 的 0x101 是 EntitySystemTickingMode{mNormalTick=1,mSingleTick=1} 位掩码，不是 E14 单一执行相位；r03-148 入口 hook 与 0.42f 独占写点静态证明 JumpFromGround 末次执行在 drag 之后 [confirmed] — 原命题: 碰撞、restitution、重力修正/普通重力与 drag 在同一 E14 正向向量按注册序执行；JumpFromGround 的 max 在碰撞之前
- r03-150 (erratum of r02-044): 勘误 r02-044：Round 2 高反弹对比混用了不同落点相位（0.52474278 与 0.50693828），且 JumpFromGround max 末次执行在 drag 之后、不受后续阻力改写 [confirmed] — 原命题: 落地拍按住跳跃时，低速反弹被提升到 0.42f；高速反弹仍高于 0.42f，且最终值受后续重力/阻力影响
- r03-151 (erratum of r02-048): 勘误 r02-048：撤销其中“JumpFromGround max 在碰撞前”与“high jump 0.52474278→0.50693828 下降”表述，由 r03-148 同相位实验与 hook 序替代 [confirmed] — 原命题: Group B 完成：门槛两侧、十相位公式、同拍跳跃与两种潜行抑制均通过硬断言
- r03-152 (erratum of r02-107): 勘误 r02-107：Round 2 Group A 引用了失败探针 r02-098 及露天黏液/缺墙夹具错误并称正覆盖块未复现；r03-147 在真贴墙装置与全程 min_x>=401.29 下全部复现通过 [confirmed] — 原命题: Group A：静止踩活板门不弹，落地前已有朝黏液水平输入时可弹；任何非零水平输入均可触发，正覆盖块在 harness 几何下未稳定复现
- r03-153 (erratum of r02-138): 勘误 r02-138：Round 2 Group D 引用了失败探针及整层铺石“伪孤立”夹具得出“整格不缩、上半砖缩 0.3”；r03-142 在真孤立空气邻域下证实 Wiki 推论 3（整格缩 0.3、上半砖缩 0.6） [confirmed] — 原命题: Group D：孤立边界在块边，邻接整格不缩小、上半砖缩 0.3；移动雪覆盖与连续反弹均按同一公式；缓存候选指针未取得

## Next actions

- 贴墙 Glitch 端到端因果仍缺 0x1431C34D9 的具体 fetch 实现
- MR+0x58 在 resolver 返回后即释放，未取得直证缓存命中不重建的稳定指针快照
- MR+0x58 临时候选 vector 返回即释放，保留完整 shapes 字节未读边界

## Pointers

- facts: `skills/bedrock-re/findings/1.26.51.01/cases/bouncy-ness-12651/facts.md`
- old account: `skills/bedrock-re/findings/1.26.51.01/cases/bouncy-ness-12651/old-account.md`
- probes: `skills/bedrock-re/findings/1.26.51.01/cases/bouncy-ness-12651/probes`

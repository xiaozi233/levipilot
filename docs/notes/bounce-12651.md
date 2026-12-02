# 黏液块反弹与上层覆盖判据（1.26.51.01）

> **读者**：要在这个版本上动移动/碰撞代码、或复核结论的人。本文保留函数与地址证据；
> 只引用结论时也要同时核对其中的撤回项。
> **版本** `1.26.51.01`（LeviLamina 26.51.7）；地址一律写 VA，RVA = VA − `0x140000000`。
> **账本**：`skills/bedrock-re/findings/1.26.51.01/cases/slime-bounce-coverage/`。
>
> 证据等级：`[代码]` 反编译的控制流/数据流；`[常量]` 常量与结构布局；`[实测]` 运行期数值，
> 必须由前两者解释；`[推断]` 没有直接读到的环节。章节号在 2026-10-29 重排过一次，
> 账本里旧的 `#x.y` 指针按标题对应。

## 0. 断言

| # | 断言 | 等级 | 位置 |
| --- | --- | --- | --- |
| A1 | 落地时在候选形状里选「中心 Y ≤ 探针（脚底 − 0.2）」的最高者，选中方块的 restitution 决定弹否 | `[代码]` | §2.1–§2.3 |
| A2 | 覆盖块高 `h ≥ 0.4` 且自身 restitution = 0 时恒不弹；`h < 0.4` 时覆盖块恒被跳过 | `[代码]` + `[实测]` | §2.4 |
| A3 | `h = 0.375` 的翻转由「该 tick 的候选表里有没有黏液块」决定，可复现、非数值抖动 | `[实测]` | §3.5 |
| A4 | 候选表的收集盒下界 = `min(preY − 0.5625×1.01, preY + δy − 0.2)`；盒缓存在 `MR+0x18`，新盒被旧盒包含时不重建 | `[代码]` | §3 |
| A5 | 静止起落时结果由「覆盖高度 + 落差」唯一决定，可与实测逐位对齐（60/60） | `[实测]` | §4 |

未闭合项见 §5。

## 1. 术语

| 记号 | 含义 |
| --- | --- |
| `preY` | 落地 tick 的移动前 AABB 下界（脚底） |
| `δy` | 该 tick 的**请求**竖直位移（负 = 向下），含重力与阻力 |
| `top` | 覆盖块碰撞形状的上表面；与黏液顶重合时 `top = slimeTop + h` |
| 探针 | `脚底 − 0.2`（解析器把查询盒的 Y 压成这个平面，X/Z 仍是脚底范围） |
| 形状 | 一条世界空间 AABB，6 个 float / 24 B（minX,minY,minZ,maxX,maxY,maxZ） |
| 中心 | 形状的竖直中心 `(minY + maxY) / 2` |
| 候选表 | `MoveRequest+0x58` 的 `vector<AABB>`；`+0x70` 是对应的方块指针 |
| 收集盒 | 决定「哪些方块进候选表」的并集盒，§3.3 |

## 2. 判定链

一个 tick 内三段，按执行顺序。

### 2.1 触发 `[代码]`

`@bounce_handler = 0x148B5DB00`，逐实体执行；条件 `(flag & 2) == 0` 且
`vy < 0 && |vy| ≥ 0.080000117f`（`@bounce_threshold_f32 = 0x14EA350B0`）。

```c
if ((*flag & 2) == 0) {
  vy = state_vector.vel.y;                     // StateVectorComponent, [r8+0x1C]
  if (vy < 0 && fabsf(vy) >= 0.080000117f) {
    aabb_copy = *aabb;                         // AABBShapeComponent, 24 B，移动后
    resolver(container, &out, &aabb_copy);     // container = MoveRequest + 0x58
    ...
```

### 2.2 选块 `[代码]`

`@block_pos_resolver = 0x141E144A0`（函数体 `0x2EF` 字节 / 170 条指令）。它**只读不写**：
输入是候选表和一条 AABB，输出是「方块坐标 + 方块指针」四元组。签名与类型：

```c
struct AABB  { float minX, minY, minZ, maxX, maxY, maxZ; };   // 24 B
struct Out   { int32_t x, y, z; Block const* block; };        // 16 B
struct Shapes {                 // MoveRequest + 0x58
    AABB*  begin; AABB*  end; AABB*  cap;                     // +0x00 / +0x08 / +0x10
    Ref*   refsBegin; Ref* refsEnd; Ref* refsCap;             // +0x18 / +0x20 / +0x28
};
struct Ref   { Block const* block; uint8_t pad[16]; };        // 24 B，首 8 B 就是方块指针
                                                              // refs 与 shapes 一一对应

void __fastcall resolve(Shapes* shapes, Out* out, AABB* aabb);   // rcx, rdx, r8
```

调用点传进来的 `aabb` 是**移动后、已裁剪**的那个实体 AABB（脚底在方块顶面上）；
`shapes` 是 `MoveRequest+0x58`，`refs` 在 `+0x70`。下面这份重构自指令列表（当时 IDA 后端
掉线，用 capstone 逐条读；2026-10-30 重建数据库后用 Hex-Rays 复核过，`a3[1] + -0.2`、
压扁后的 `(v6 - v6) * 0.5 + v6`、`3.4028235e38` 初值、平方距离决平、三次 `floorf` 逐点一致）：

```c
float probe = aabb->minY - 0.2f;      // 探针
aabb->minY = probe;                   // 查询盒 Y 压成 probe，
aabb->maxY = probe;                   // X/Z 原样保留（脚底那块 0.6×0.6 的范围）
const Vec3 center = { (aabb->minX + aabb->maxX) * 0.5f, probe,
                      (aabb->minZ + aabb->maxZ) * 0.5f };

AABB const* begin = shapes->begin;
AABB const* end   = shapes->end;
if (begin == end) { *out = {}; return; }        // 空表 → 全 0

float bestD   = FLT_MAX;              // 0x14E6258C8 = 3.40282347e38
int   bestIdx = 0;
bool  found   = false;

for (int i = 0; begin + i != end; ++i) {
    AABB const& s = begin[i];
    float cy = (s.minY + s.maxY) * 0.5f;          // 形状的竖直中心
    float d  = probe - cy;
    if (d < 0.0f) continue;                       // 中心高于探针 → 跳过
    if (d < bestD) { bestIdx = i; found = true; bestD = d; continue; }
    if (!found || d != bestD) continue;           // 不是并列
    // 并列：比「形状中心到查询盒中心的平方距离」，取更近的那个
    if (dist2(center, begin[i]) < dist2(center, begin[bestIdx])) {
        bestIdx = i; found = true;
    }
}

if (!found) { *out = {}; return; }
AABB const& b = begin[bestIdx];
if (!(b.minX < b.maxX && b.minY < b.maxY && b.minZ < b.maxZ)) { *out = {}; return; }

out->x = (int)floorf(b.minX);         // 输出的是「形状的 min 坐标取整」，
out->y = (int)floorf(b.minY);         // 不是方块自己的坐标
out->z = (int)floorf(b.minZ);
out->block = shapes->refsBegin[bestIdx].block;
```

要点：

1. **`best` 不是指针，是下标。** 循环里只维护 `bestIdx`（`r11`）、`bestD`（`xmm5`）和
   `found`（`sil`）；循环结束后才用 `bestIdx` 去取形状和 `refs[bestIdx]`。
2. **`bestD` 初值 FLT_MAX**，配合严格小于比较，第一个合格形状必然被记下；相等时走单独的
   并列分支（比较到查询盒中心的平方距离，`cy` 项两边相同，实际就是水平中心更近者优先）。
3. **探针是一条水平面**，判定是「形状中心的**高度** ≤ 探针」，不是「点落在方块里」；
   3 层雪形状 `[−59, −58.625]` 中心 `−58.8125` 比探针 `−58.825` 高 0.0125，因此被跳过。
4. **输出前还有一次有效性检查**（三条轴都必须 `min < max`），退化形状当作没找到。
5. **输出坐标是 `floor(形状.min)`**，不是方块坐标；两者平时相同，但形状不从方块底面开始时
   （栅栏、悬空形状）可能差一格。
6. **`refs` 的元素是 24 B**（首 8 B 是 `Block const*`），不是 8 B 的裸指针数组；它和
   `shapes` 一一对应，所以按同一个 `bestIdx` 取。

### 2.3 结算 `[代码]`

选中方块经 vtable `+0x3E8` 取 restitution `coef`；`|coef| > 1.1920929e-7` 时写
`ApplyRestitutionComponent(0x7DF54114).y = max(coef × −vy, 当前值)`。
`coef == −1` 且已有正值时走蜂蜜粘性分支（清零 y，必要时触发旁的逻辑）。

### 2.4 覆盖高度阈值

脚落在覆盖块顶，探针 `= top − 0.2`；覆盖块中心 `= top − h/2`。
覆盖块被选中 ⇔ `top − h/2 ≤ top − 0.2` ⇔ **`h ≥ 0.4`**。
`0.4` 不是任何常量：它是 `[代码]` 的探针判据除以 `[实测]` 的形状高度得到的推导值。

| `h` | 例子 | 覆盖块被选中 | 结果 | 证据 |
| --- | --- | --- | --- | --- |
| 0.0625 | 地毯 | 否 | 弹 | 推断（同公式） |
| 0.125 | 雪 1 层 | 否 | 弹 | 实测 0.25–6.0；模型在 0.25–12 上无缝隙（§4 已验证） |
| 0.1875 | 打开的地板门 | 否 | 弹 | 推断 |
| 0.25 | 雪 2 层 | 否 | 弹，但有 8 个 1/16 宽的窄缝（§4） | 实测 |
| 0.375 | 雪 3 层 | 否（中心只高 0.0125） | **随落地相位翻转** | 实测 + `[代码]` |
| 0.4375 | 原版无此高度 | 是 | 不弹 | 公式 |
| 0.5 | 雪 4 层 / 下半砖 | 是 | 不弹 | 雪实测；半砖推断 |
| 1.0 | 整格 | 是 | 不弹 | 推断 |

「不弹」的前提是覆盖块自身 restitution = 0（雪、砖都满足）；上面再叠一块黏液块时
`h = 1` 也会弹。为什么 `0.375` 是**唯一密集翻转**的高度：缝隙条件是
`min(preY − 0.5681, preY + δy − 0.2) ≥ slimeTop`，而 `slimeTop = top − h`——覆盖越厚，
门槛越低，缝隙越容易成立（薄覆盖要求落地 tick 的脚底已经离顶面很近）。2 层也有同源
窄缝，只是稀得多（§4）。

## 3. 候选表

### 3.1 宿主与内存布局 `[代码]` + `[实测]`

宿主是 `MoveRequestComponent`（id `0x4C8F7288`，152 B）；视图构造
`@move_request_view_builder = 0x148B6AB80`，视图 = StateVector(36) / AABBShape(32) /
MoveRequest(152) / ActorDataFlag(24) / VerticalCollisionFlag。客户端与服务端各持一份，
内容同构。

在 resolver 入口按 `hook_install(mem_arg=0, mem_offset=-0x58, mem_size=128)` 抓 128 B：

| 偏移 | 内容 |
| --- | --- |
| `+0x00..+0x14` | 移动前 AABB（`minY` = 脚底，身高 1.8） |
| `+0x18..+0x2C` | 收集盒（并集盒的缓存；解析器不读它，它只决定「谁进表」） |
| `+0x30..+0x38` | 请求位移，竖直分量在 `+0x34` |
| `+0x3C..+0x44` | 填充读的是这一份 δ；**移动后会被改写成实际应用的（裁剪过的）位移** |
| `+0x48..+0x50` | 0.01, 0.01, 0.01 |
| `+0x58 / +0x70` | 候选形状（24 B/个）/ 对应引用（24 B/个，首 8 B 是 `Block const*`，§2.2） |

`+0x30` 与 `+0x3C` 在填充时刻相同，移动之后 `+0x3C` 才是裁剪值（实测 3.0 落差：
`+0x34 = −0.6517`，`+0x40 = −0.3054` = 脚到雪面的实际距离）。代价见 E4。

### 3.2 填充代码 `[代码]`

`@collision_gather_runner = 0x1431DC500` → `@collision_gather_system = 0x1431DD080`
（视图 = `{0xAF9E0C56, AABBShapeComponent, 0x9AB0D3FF, MoveRequestComponent}`，前两个 id
未解析出名字）→ `@collision_shape_gather = 0x1431C2F50`（约 900 行，含去重/合并）。

| 地址 | 作用 |
| --- | --- |
| `0x1431C3049`..`0x1431C3122` | 用 `preAABB` 与 δ 做**扫掠盒**（逐轴按符号单向外扩，长度先夹到 16） |
| `0x1431C314A` → `0x14B177650` | **台阶盒**：`*a3 * 1.01`，下扩 `autoStep×1.01`、上扩 `autoStep` |
| `0x1431C3193` → `0x149026EB0` | 第二个候选盒（同样由 δ、autoStep、preAABB 生成） |
| `0x1431C31F7` | 下界再取 `preAABB.minY − 0.2 − |δ.y|` |
| `0x1431C31FC` | 上界再取 `preAABB.maxY + 0.08` |
| `0x1431C324A`..`0x1431C32B0` | 新盒被 `+0x18` 的旧盒**包含**则 `return`（不重建、不改表） |
| `0x1431C34D9` | 重建路径：`a10->vfn[+0xB0](out, &box, 1, …)` 按盒向方块源要形状 |
| `0x1431C34DF` / `0x1431C35FA` | 写回 `+0x58`（`add [r13+0x60], 0x18` 就是 24 B 的 `push_back`） |

### 3.3 盒的化简 `[代码]`

三个盒取并：扫掠盒下界 `preY + δy`、台阶盒 `preY − 0.5625×1.01`、预测项
`preY − 0.2 − |δy|`。`δy < 0` 时第一项恒被第三项盖住，所以

```text
bottom = min(preY − 0.5681, preY + δy − 0.2)
top    = preY + 1.8 + 0.5625          // 台阶盒上扩；+0.08 的上界项被它盖住
X/Z    = preAABB 的 X/Z 与按 δx/δz 符号单向外扩后的扫掠盒之并集（非零水平位移时会外扩）
```

`preY` = 移动前脚底，`δy` = 请求位移的竖直分量。水平单向外扩与缓存早返的逐指令证明见
[`bouncy-ness-12651.md`](bouncy-ness-12651.md)。

### 3.4 缓存语义

`+0x18` 保存的是最近一次「未被包含」的盒。新盒被旧盒包含时函数直接返回，候选表保持上一次
的内容——所以「表」对应的盒可能比当 tick 的并集盒更宽松。下落过程中盒底持续下移，落地 tick
通常都会重建；从下方接近或上升时才会走到不重建的分支（本轮未测）。

### 3.5 实测对质 `[实测]`

三组独立样本，全部按 tick 对齐：抓 `+0x18` 的盒与 `+0x58/0x60` 的形状数 `n`，用 `record`
单独判弹否。

| 组 | 落差 | 样本 | 盒下界 | `n` | 弹否 |
| --- | --- | --- | --- | --- | --- |
| A | 0.5–3.5，步长 0.125 | 25 | 25/25（误差 < 1e-4） | 25/25 | 25/25 |
| B | 0.5625–2.8125（隔 0.25，全新落差） | 20（10×2 rep） | 20/20 | 20/20 | 20/20 |
| C | 0.5–3.0，步长 0.25 | 30（10×3 rep） | — | 30/30 | 30/30 |

`n = 2 ⇔ 盒下界 < slimeTop`，`弹 ⇔ n = 2`。A 组逐行（3 层雪；`n = 1` 只剩雪，`n = 2`
黏液 + 雪）：

| 落差 | `preY` | `δy` | 盒下界 | `n` | 弹 |
| --- | --- | --- | --- | --- | --- |
| 0.5 | −58.5892 | −0.30432 | −59.1573 | 2 | 是 |
| 0.625 | −58.4642 | −0.37663 | −59.0323 | 2 | 是 |
| 0.75 | −58.3392 | −0.30432 | −58.9073 | 1 | 否 |
| 0.875 | −58.5185 | −0.37663 | −59.0951 | 2 | 是 |
| 1.0 | −58.3935 | −0.37663 | −58.9701 | 1 | 否 |
| 1.125 | −58.2685 | −0.37663 | −58.8451 | 1 | 否 |
| 1.25 | −58.5201 | −0.44750 | −59.1676 | 2 | 是 |
| 1.5 | −58.2701 | −0.44750 | −58.9176 | 1 | 否 |
| 1.75 | −58.4676 | −0.51695 | −59.1846 | 2 | 是 |
| 2.0 | −58.2176 | −0.51695 | −58.9346 | 1 | 否 |
| 2.5 | −58.2346 | −0.58501 | −59.0196 | 2 | 是 |
| 3.0 | −58.3196 | −0.65171 | −59.1713 | 2 | 是 |
| 3.25 | −58.0696 | −0.65171 | −58.9213 | 1 | 否 |

（完整 25 行见账本 `probes/live_sweep_l3.json`。）

`preY` 不是常数：同一落差重复 2–3 次完全一致，但换一组落差表、或传送前后 tick 相位变了，
它会跳（0.75 在两次会话里分别是 `−58.3392`(n=1) 和 `−58.6034`(n=2)）。这就是「同一落差
有时弹有时不弹」的来源。水平落点偏移 0–0.29、覆盖宽度 1/3/5 格都不改变结果，所以它不是
「踩在边上」的问题。

### 3.6 谁在读这张表 `[实测]` + `[代码]`

读观察点（`watch_set(addr=MR+0x58, size=8, mode="rw", thread="both")`，一个约 70 tick 的
下落窗口，总命中 722）：

| 读点 | 所属函数 | 命中 | 说明 |
| --- | --- | --- | --- |
| `0x1490283A0` → `0x1482A4890` | 轴分离移动解析，由 `0x149028C70` 逐实体调用（约 2×/tick） | 147 + 91 | 传入 `MR+0x58`（形状表）与 `MR+0x48`（0.01 微调），把 `+0x3C/+0x40/+0x44` 拆成 X/Y/Z 三次单轴尝试 |
| `0x141E144A0` | 反弹解析器 | 5 | 只在落地 tick；唯一调用点是 `0x148B5DB99`（bounce handler 内） |

其余命中都是记账，不是消费者：组件 get/emplace 时把整个 152 B 清零（`0x1482A22D0`，
80 次）、vector 拷贝/赋值（`0x141CD15B0`）、MoveRequest 整体拷贝（`0x141AA7FD0`）、
填充自己的容量检查（`0x1431C3507`）。

所以这张表**不是反弹专用**：它是移动系统每 tick 的碰撞集合，反弹解析器只是第二个读者，
而且只在落地 tick 读一次。`0x1490283A0` 用「三个单轴位移 + 0.01 微调 + 形状表」这三个
参数工作，这一点是从取参方式读出来的，属于 `[推断]`；「它读了这张表」是 `[实测]`。

## 4. 落差依赖与预测器

把 §3.3 的盒判据接上竖直积分，就不需要开游戏扫描。本 build 的积分是

```text
v0 = 0 ;  v_{k+1} = 0.98 · v_k + 0.0784        （0.0784 = 0.08 × 0.98）
y_{k+1} = y_k − v_{k+1}
```

落地那一 tick（`y_k − v_{k+1} ≤ top`）给出 `preY = y_k`、`δy = −v_{k+1}`。仓库里的可执行
版本是 [`../../driver/bounce_predict.py`](../../driver/bounce_predict.py)：

```bash
py -3.11 driver/bounce_predict.py --layers 3 --drops 0.5,0.75,1.25,3.0
py -3.11 driver/bounce_predict.py --table        # 各层覆盖的「不弹」落差
py -3.11 driver/bounce_predict.py --validate     # 回放账本里的 60 行实测
```

```python
def predict(cover_top, drop, slime_top=-59.0, auto_step=0.5625):
    y, v = cover_top + drop, 0.0
    while True:                                   # 落地 tick
        v = 0.98 * v + 0.0784
        if y - v <= cover_top:
            dy, feet = -v, cover_top
            break
        y -= v
    box_lo = min(y - auto_step * 1.01, y + dy - 0.2)
    h = cover_top - slime_top                    # 覆盖块高度（底面贴黏液顶）
    probe = feet - 0.2
    if cover_top - h / 2 <= probe:                # 覆盖块被选中 → restitution 0
        return False
    return box_lo < slime_top and (slime_top - 0.5) <= probe
```

对质（先用公式算，再跑）：

| 组 | 样本 | `preY`/`δy` | 候选表 | 弹否 |
| --- | --- | --- | --- | --- |
| L3，0.5–3.5 步长 1/8 | 25 | 25/25 | 25/25 | 25/25 |
| L3，0.5625–2.8125 隔 0.25 | 20 | 20/20 | 20/20 | 20/20 |
| L2，15 档含 1/16 细档 | 15 | 15/15 | 15/15 | 15/15 |

1/16 网格上「不弹」的落差（覆盖块顶与黏液顶重合，落差从覆盖块顶量起，起点静止）：

| 覆盖 | 0.25–6.0 里不弹的落差 |
| --- | --- |
| 雪 1 层 (0.125) | 无（0.25–12 也无） |
| 雪 2 层 (0.25) | 1.125、1.5625、2.0625、2.6875、3.3125、4.0625、4.8125、5.6875 |
| 雪 3 层 (0.375) | 0.4375、0.6875、0.75、1.0、1.0625、1.125、1.4375、1.5、1.5625、1.9375、2.0、2.0625、2.5625、2.625、2.6875、3.1875、3.25、3.3125、3.9375、4.0、4.0625、4.6875、4.75、4.8125、5.5625、5.625、5.6875 |
| 雪 4 层以上 (≥0.5) | 全部 |

2 层的 8 个缝是预测后补测的（E3）：实测了 1.125 / 1.5625 / 2.0625 三处（都不弹）与 12 个
非缝落差（都弹），15/15。

两条前提：

1. 公式假设**从静止开始**（`v0 = 0`）。跳跃、被弹起后接手的高度带初速，等价于从更高处落，
   要按 `(preY, δy)` 重算，不能套落差表。
2. `0.2 / 0.5625 / 0.0784` 都是本版本的运行时常数；换版本要重新从 `docs/offsets` / roles 取。

## 5. 已排除 / 未闭合

**已排除**（别再试）：

- `BlockCollisionsSystem`（`0x14488F8E0`）注册的四个子系统不是这张表的填充者。它们是
  另一条链：`0x1448A4FD0` 每 tick 清 `BlockCollisionResolutionVectorComponent`
  （`0x2462ED53`，向量在表项 `+0x20`），`0x1448A4570` / `0x1448A4360` 累加
  `ActorSetPositionRequest`（`0x5E3CA211`）。
- 视图构造器 `0x1448A2B80 / 3FB0 / 4BD0 / 5100` 运行期 20 tick 内 0 命中，是注册期代码。

**未闭合**：

- `sub_1431C2F50` 内部「按平面坐标切格 + 合并同体积盒」的那段只读到外框，没有逐行验证；
  它不影响 A4（哪些方块进表），只影响表里形状的个数与切分方式。
- 未测：水平运动中的落地、非雪覆盖物、带初速接手、从下方接近（§3.4 的不重建分支）。

## 6. 勘误

| # | 日期 | 原结论 | 现结论 | 原因 |
| --- | --- | --- | --- | --- |
| E1 | 2026-10-29 | `6/16 = 0.375` 的雪「一定弹」 | 临界，随落地相位翻转 | 逐档扫描 + 候选表抓取 |
| E2 | 2026-10-29 | 填充判据不是单一阈值（反解 margin 互相矛盾） | 是单一阈值，落在收集盒下界上 | 当时用「未裁剪落点 + 平移 margin」建模；盒里还含 `preY − 0.5681` 项 |
| E3 | 2026-10-29 | 2 层雪在 0.25–6.0 全弹 | 有 8 个 1/16 宽的窄缝 | 0.25 步长粗网格漏检；§2.4 与 §4 已改 |
| E4 | 2026-10-29 | 用 `+0x34` 的位移去配 `+0x18` 的盒 | `+0x34` 是请求位移；`+0x3C` 移动后被改写成裁剪值 | 25 个样本里 6 个假矛盾 |

## 7. 复现

**静态**：`idat` 打开 `%APPDATA%\levilauncher.exe\versions\<版本>\Minecraft.Windows.exe.i64`，
反编译 `0x148B5DB00`（判定）/ `0x141E144A0`（解析）/ `0x1431C2F50`（收集盒与填充）/
`0x1431DC500`、`0x1431DD080`（runner 与系统体）；或在 `.text` 里找 `movss` 引用
`0x14EA350B0`（0.080000117f）与 `addss` 引用 `−0.2f` 的站点。

**定位填充点**（本轮用的手法）：先 `hook_install` 解析器
（`mem_arg=0, mem_offset=-88, mem_size=128`）拿到 `MoveRequest` 的运行时地址，再
`watch_set(addr=MR+0x60, size=8, mode="w", thread="both")` 抓「谁在改表尾指针」；6 个写点里
`0x1431C35FA`（`add [r13+0x60], 0x18`）是 24 B 元素的 `push_back`，反编译它的宿主函数即得。

**动态**：3×3 黏液（`y=−60`）+ 石基座，`setblock ... snow_layer ["height"=N]`，
`teleport` 到 `top + 落差` 后 `record` 看落地后 `vy`；候选表侧用
`hook_install(va=base+0x1E144A0, mem_arg=0, mem_offset=-0x58, mem_size=128)` 抓快照
（盒下界 `+0x1C`、请求位移 `+0x34`、形状数 `(*(+0x60) − *(+0x58))/24`）。

## 8. 附录：地址与组件 id

| 角色 | VA |
| --- | --- |
| `@bounce_handler` | `0x148B5DB00` |
| `@block_pos_resolver` | `0x141E144A0` |
| `@bounce_threshold_f32` | `0x14EA350B0` |
| `@move_request_view_builder` | `0x148B6AB80` |
| `@collision_shape_gather` | `0x1431C2F50` |
| `@collision_gather_system` | `0x1431DD080` |
| `@collision_gather_runner` | `0x1431DC500` |
| `@step_box_helper` | `0x14B177650` |
| `@sweep_box_helper` | `0x149026EB0` |
| `@block_collisions_system`（另一条链） | `0x14488F8E0` |

| 组件 | id |
| --- | --- |
| `ApplyRestitutionComponent` | `0x7DF54114` |
| `MoveRequestComponent` | `0x4C8F7288` |
| `AABBShapeComponent` | `0xBAC1B3CF` |
| `StateVectorComponent` | `0x1B5D5238` |
| `ActorDataFlagComponent` | `0xC67426F3` |
| `BlockCollisionResolutionVectorComponent` | `0x2462ED53` |
| `ActorSetPositionRequestComponent` | `0x5E3CA211` |
| 视图里未解析出名字的两个 | `0xAF9E0C56` / `0x9AB0D3FF` |

组件 id = 组件名（带 `System::` 前缀时按全名）的 FNV-1a-32，可直接用名字反查。

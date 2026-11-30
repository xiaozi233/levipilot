#include "mod/Internal.h"

#include "ll/api/memory/Hook.h"

#include <intrin.h>
#include <new>

using namespace probe::detail;

namespace probe::detail {

namespace {

constexpr std::size_t kHookSlots        = 8;
constexpr std::size_t kHookRingCapacity = 1u << 12;
constexpr std::size_t kHookMaxFrames    = 4;
// One AABB is 24 B and a Vec3 is 12 B; 64 B also covers a small struct header.
constexpr std::size_t kHookMemMax        = 128; // includes one deref hop
constexpr char const* kJumpPendingSymbol = "MobJump::setJumpPendingScale";

using SetJumpPendingScaleFn = void (*)(EntityContext&, float);
using GenericFn             = std::uint64_t (*)(std::uint64_t, std::uint64_t, std::uint64_t, std::uint64_t);

struct HookHit {
    std::uint32_t hookId     = 0;
    std::uint32_t tid        = 0;
    std::uint64_t tick       = 0;
    std::uint64_t a          = 0;
    std::uint64_t b          = 0;
    std::uint64_t c          = 0;
    std::uint64_t d          = 0;
    std::uint64_t ret        = 0;
    std::uint32_t frameCount = 0;
    std::uint32_t pad        = 0;
    std::uint64_t frames[kHookMaxFrames]{};
    // Optional snapshot of arg[memArg] + memOff, taken while the buffer is
    // still alive. memLen == 0 means "this hit did not ask for memory".
    std::uint32_t memArg  = 0;
    std::int32_t  memOff  = 0;
    std::uint32_t memLen  = 0;
    std::uint32_t memOk   = 0;
    std::uint64_t memAddr = 0;
    std::uint8_t  mem[kHookMemMax]{};
};

struct HookSlot {
    std::atomic_bool           used{false};
    std::atomic<std::uint32_t> id{0};
    std::atomic<std::uint64_t> hits{0};
    std::atomic<std::uint64_t> captured{0};
    // F2: set once the origin (and everything captureHit reads) is published.
    // A detour that runs between the patch and this flag spins briefly instead
    // of silently returning 0.
    std::atomic_bool                   ready{false};
    bool                               symbol = false;
    std::string                        tag;
    std::string                        name;
    std::uint64_t                      address = 0;
    std::atomic<std::uint32_t>         sample{1};
    std::atomic<std::uint32_t>         memArg{0};
    std::atomic<std::int32_t>          memOff{0};
    std::atomic<std::uint32_t>         memLen{0};
    std::atomic_bool                   memDeref{false};
    ll::memory::FuncPtr                target = nullptr;
    ll::memory::FuncPtr                detour = nullptr;
    std::atomic<SetJumpPendingScaleFn> originTyped{nullptr};
};

using HookRing = AtomicRing<HookHit, kHookRingCapacity>;
std::unique_ptr<HookRing>  gRing;
std::atomic<std::uint32_t> gNextId{1};
HookSlot                   gSlots[kHookSlots];
std::atomic<GenericFn>     gGenericOrigins[kHookSlots]{};
std::mutex                 gHookMutex;

// Bounded wait for the install window. 200k pauses is a few milliseconds on
// current CPUs and far longer than publishing an origin takes.
constexpr int kReadySpinLimit = 200000;

void waitReady(std::size_t slot) {
    for (int spin = 0; spin < kReadySpinLimit; ++spin) {
        if (gSlots[slot].ready.load(std::memory_order_acquire)) {
            return;
        }
        YieldProcessor();
    }
}

HookCallCapture gCalls;

std::uint32_t floatBits(float value) {
    std::uint32_t out = 0;
    std::memcpy(&out, &value, sizeof(out));
    return out;
}

float bitsFloat(std::uint64_t value) {
    std::uint32_t raw = static_cast<std::uint32_t>(value);
    float         out = 0.0f;
    std::memcpy(&out, &raw, sizeof(out));
    return out;
}

nlohmann::json errorJson(char const* reason) {
    return nlohmann::json{
        {"event",  "error"},
        {"reason", reason },
    };
}

void ensureRing() {
    if (!gRing) {
        auto ring = std::unique_ptr<HookRing>(new (std::nothrow) HookRing());
        if (ring && ring->initialize()) {
            gRing = std::move(ring);
        }
    }
}

void captureHit(
    std::size_t   slot,
    std::uint64_t callerRet,
    std::uint64_t a,
    std::uint64_t b,
    std::uint64_t c,
    std::uint64_t d
) {
    if (!gRing || slot >= kHookSlots) {
        return;
    }
    HookSlot& watch = gSlots[slot];
    pathCount(PathCounter::Hook);
    std::uint64_t const hit    = watch.hits.fetch_add(1, std::memory_order_relaxed) + 1;
    std::uint32_t const sample = watch.sample.load(std::memory_order_relaxed);
    if (sample > 1 && (hit % sample) != 0) {
        return;
    }
    auto    reservation = gRing->reserve();
    HookHit record{};
    record.hookId     = watch.id.load(std::memory_order_relaxed);
    record.tid        = GetCurrentThreadId();
    record.tick       = gWatchTick.load(std::memory_order_relaxed);
    record.a          = a;
    record.b          = b;
    record.c          = c;
    record.d          = d;
    record.ret        = callerRet;
    record.frameCount = static_cast<std::uint32_t>(
        RtlCaptureStackBackTrace(0, kHookMaxFrames, reinterpret_cast<PVOID*>(record.frames), nullptr)
    );
    // Memory snapshot: only when the install asked for it. readMemory() checks
    // the range with VirtualQuery and uses ReadProcessMemory, so an argument
    // that is not a readable pointer yields mem_ok=false instead of a fault.
    std::uint32_t const memLen = watch.memLen.load(std::memory_order_relaxed);
    if (memLen > 0) {
        std::uint32_t const memArg = watch.memArg.load(std::memory_order_relaxed);
        std::int32_t const  memOff = watch.memOff.load(std::memory_order_relaxed);
        std::uint64_t const base   = memArg == 0 ? a : memArg == 1 ? b : memArg == 2 ? c : d;
        std::uint64_t       target = base + static_cast<std::uint64_t>(static_cast<std::int64_t>(memOff));
        if (watch.memDeref.load(std::memory_order_relaxed)) {
            std::uint64_t pointee = 0;
            if (!readMemory(target, &pointee, sizeof(pointee)) || pointee == 0) {
                target = 0;
            } else {
                target = pointee;
            }
        }
        record.memArg  = memArg;
        record.memOff  = memOff;
        record.memLen  = memLen;
        record.memAddr = target;
        record.memOk   = target != 0 && readMemory(target, record.mem, memLen) ? 1u : 0u;
    }
    reservation.publish(record);
    watch.captured.fetch_add(1, std::memory_order_relaxed);
}

template <int Slot>
void detourSetJumpPendingScale(EntityContext& context, float scale) {
    CallbackScope callback(gCallbacks, CallbackDomain::Diagnostic);
    // F2: the patch is live before the origin is published; wait it out rather
    // than returning a fake result. The spin is bounded and install failure
    // sets ready before removing the patch.
    waitReady(static_cast<std::size_t>(Slot));
    captureHit(
        static_cast<std::size_t>(Slot),
        reinterpret_cast<std::uint64_t>(_ReturnAddress()),
        reinterpret_cast<std::uint64_t>(&context),
        floatBits(scale),
        0,
        0
    );
    if (auto origin = gSlots[Slot].originTyped.load(std::memory_order_acquire)) {
        origin(context, scale);
    }
}

ll::memory::FuncPtr typedDetour(std::size_t slot) {
    switch (slot) {
    case 0:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<0>);
    case 1:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<1>);
    case 2:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<2>);
    case 3:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<3>);
    case 4:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<4>);
    case 5:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<5>);
    case 6:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<6>);
    default:
        return ll::memory::toFuncPtr(&detourSetJumpPendingScale<7>);
    }
}

template <int Slot>
std::uint64_t detourGeneric(std::uint64_t a, std::uint64_t b, std::uint64_t c, std::uint64_t d) {
    CallbackScope callback(gCallbacks, CallbackDomain::Diagnostic);
    waitReady(static_cast<std::size_t>(Slot));
    captureHit(static_cast<std::size_t>(Slot), reinterpret_cast<std::uint64_t>(_ReturnAddress()), a, b, c, d);
    GenericFn origin = gGenericOrigins[Slot].load(std::memory_order_acquire);
    return origin ? origin(a, b, c, d) : 0;
}

ll::memory::FuncPtr genericDetour(std::size_t slot) {
    switch (slot) {
    case 0:
        return ll::memory::toFuncPtr(&detourGeneric<0>);
    case 1:
        return ll::memory::toFuncPtr(&detourGeneric<1>);
    case 2:
        return ll::memory::toFuncPtr(&detourGeneric<2>);
    case 3:
        return ll::memory::toFuncPtr(&detourGeneric<3>);
    case 4:
        return ll::memory::toFuncPtr(&detourGeneric<4>);
    case 5:
        return ll::memory::toFuncPtr(&detourGeneric<5>);
    case 6:
        return ll::memory::toFuncPtr(&detourGeneric<6>);
    default:
        return ll::memory::toFuncPtr(&detourGeneric<7>);
    }
}

bool hasXmmPrologue(std::uint64_t address) {
    std::uint8_t bytes[24]{};
    if (!readMemory(address, bytes, sizeof(bytes))) {
        return false;
    }
    for (std::size_t i = 0; i + 2 < sizeof(bytes); ++i) {
        std::size_t p = i;
        if (bytes[p] >= 0x40 && bytes[p] <= 0x4F) {
            ++p;
        }
        if (p + 1 >= sizeof(bytes)) {
            break;
        }
        if ((bytes[p] == 0xF2 || bytes[p] == 0xF3) && bytes[p + 1] == 0x0F) {
            return true;
        }
        if (bytes[p] == 0x66 && p + 2 < sizeof(bytes) && bytes[p + 1] == 0x0F
            && (bytes[p + 2] == 0x6E || bytes[p + 2] == 0x7E)) {
            return true;
        }
        if (bytes[p] == 0x0F
            && (bytes[p + 1] == 0x10 || bytes[p + 1] == 0x11 || bytes[p + 1] == 0x28 || bytes[p + 1] == 0x29)) {
            return true;
        }
    }
    return false;
}

int findFreeSlot() {
    for (int index = 0; index < static_cast<int>(kHookSlots); ++index) {
        if (!gSlots[index].used.load(std::memory_order_acquire)) {
            return index;
        }
    }
    return -1;
}

} // namespace

bool hookAddressExecutable(std::uint64_t addr) {
    if (addr == 0) {
        return false;
    }
    MEMORY_BASIC_INFORMATION info{};
    if (VirtualQuery(reinterpret_cast<LPCVOID>(addr), &info, sizeof(info)) == 0) {
        return false;
    }
    if (info.State != MEM_COMMIT || (info.Protect & PAGE_GUARD) != 0) {
        return false;
    }
    switch (info.Protect & 0xFF) {
    case PAGE_EXECUTE:
    case PAGE_EXECUTE_READ:
    case PAGE_EXECUTE_READWRITE:
    case PAGE_EXECUTE_WRITECOPY:
        return true;
    default:
        return false;
    }
}

nlohmann::json hookInstall(
    std::string const& symbol,
    std::uint64_t      va,
    bool               useVa,
    std::string const& tag,
    std::uint32_t      sample,
    bool               dryRun,
    bool               allowVa,
    bool               inWorld,
    bool               injectFail,
    HookMemSpec const& mem
) {
    if (mem.size != 0
        && (mem.arg > 3 || mem.size % 4 != 0 || mem.size > kHookMemMax || mem.offset > 4096 || mem.offset < -4096)) {
        return errorJson("bad_mem_spec");
    }
    std::uint64_t targetAddress = 0;
    std::string   name;
    if (useVa) {
        targetAddress = va;
        name          = "va";
    } else {
        if (symbol != kJumpPendingSymbol) {
            return errorJson("unknown_symbol");
        }
        targetAddress = reinterpret_cast<std::uint64_t>(&MobJump::setJumpPendingScale);
        name          = symbol;
    }

    bool const executable = hookAddressExecutable(targetAddress);
    if (dryRun) {
        bool const     xmmPrologue = useVa && executable && hasXmmPrologue(targetAddress);
        nlohmann::json out{
            {"event",                 "hook_dry_run"                  },
            {"address",               targetAddress                   },
            {"executable",            executable                      },
            {"abi",                   useVa ? "generic4-int" : "typed"},
            {"instruction_boundary",  useVa ? "unverified" : "symbol" },
            {"xmm_prologue_detected", xmmPrologue                     },
        };
        if (xmmPrologue) {
            out["warning"] =
                "prologue uses XMM/SSE registers; generic4-int detour does not preserve XMM argument/return registers";
        }
        out["symbol"] = useVa ? nlohmann::json(nullptr) : nlohmann::json(symbol);
        out["va"]     = useVa ? nlohmann::json(targetAddress) : nlohmann::json(nullptr);
        out["mem"]    = {
            {"arg",    mem.arg   },
            {"offset", mem.offset},
            {"size",   mem.size  },
            {"deref",  mem.deref }
        };
        return out;
    }
    if (!executable) {
        return errorJson("not_executable");
    }
    if (useVa && !allowVa) {
        return errorJson("hook_va_disabled");
    }
    if (!inWorld) {
        // Patching code that the main menu is actively running is unsafe: LL
        // does not suspend threads in that state.
        return errorJson("not_in_world");
    }

    int                 slot   = -1;
    ll::memory::FuncPtr target = nullptr;
    ll::memory::FuncPtr detour = nullptr;
    {
        std::lock_guard lock(gHookMutex);
        // F3: one hook per address; a second install on the same VA would
        // trample the first trampoline.
        for (auto const& existing : gSlots) {
            if (existing.used.load(std::memory_order_acquire) && existing.address == targetAddress) {
                return errorJson("hook_duplicate");
            }
        }
        slot = findFreeSlot();
        if (slot < 0) {
            return nlohmann::json{
                {"event",     "error"       },
                {"reason",    "no_free_slot"},
                {"max_slots", kHookSlots    },
            };
        }
        ensureRing();

        HookSlot& watch = gSlots[static_cast<std::size_t>(slot)];
        watch.symbol    = !useVa;
        watch.tag       = tag;
        watch.name      = name;
        watch.address   = targetAddress;
        watch.sample.store(std::max<std::uint32_t>(1, sample), std::memory_order_relaxed);
        watch.memArg.store(mem.arg, std::memory_order_relaxed);
        watch.memOff.store(mem.offset, std::memory_order_relaxed);
        watch.memLen.store(mem.size, std::memory_order_relaxed);
        watch.memDeref.store(mem.deref, std::memory_order_relaxed);
        watch.target = reinterpret_cast<ll::memory::FuncPtr>(targetAddress);
        watch.detour =
            useVa ? genericDetour(static_cast<std::size_t>(slot)) : typedDetour(static_cast<std::size_t>(slot));
        watch.id.store(gNextId.fetch_add(1, std::memory_order_relaxed), std::memory_order_relaxed);
        watch.hits.store(0, std::memory_order_relaxed);
        watch.captured.store(0, std::memory_order_relaxed);
        watch.originTyped.store(nullptr, std::memory_order_relaxed);
        gGenericOrigins[slot].store(nullptr, std::memory_order_relaxed);
        watch.ready.store(false, std::memory_order_release);
        // Reserve the slot before dropping the lock so a concurrent install
        // cannot pick it.
        watch.used.store(true, std::memory_order_release);
        target = watch.target;
        detour = watch.detour;
    }

    // F2: do not hold gHookMutex across hook(). It suspends the other threads
    // and may allocate the trampoline while a suspended thread owns the heap.
    ll::memory::FuncPtr originRaw = nullptr;
    int const           status = ll::memory::hook(target, detour, &originRaw, ll::memory::HookPriority::Normal, true);

    HookSlot& watch = gSlots[static_cast<std::size_t>(slot)];
    if (status == 0 && originRaw != nullptr && injectFail) {
        // Test-only: hook() succeeded for real, but pretend it published no
        // origin so the F3 cleanup path (unhook + release) is exercised.
        char audit[160]{};
        std::snprintf(audit, sizeof(audit), "hook: inject_fail test slot=%lld", static_cast<long long>(slot));
        ProbeMod::getInstance().bootLog(audit);
        originRaw = nullptr;
    }
    if (status != 0) {
        // The patch was never applied, so nothing can be executing the detour.
        watch.ready.store(true, std::memory_order_release);
        watch.used.store(false, std::memory_order_release);
        watch.target  = nullptr;
        watch.detour  = nullptr;
        watch.address = 0;
        watch.tag.clear();
        watch.name.clear();
        return nlohmann::json{
            {"event",  "error"      },
            {"reason", "hook_failed"},
            {"code",   status       },
        };
    }
    if (originRaw == nullptr) {
        // F3: hook() reported success but produced no origin. The patch is in
        // the code, so remove it before releasing the slot. If unhook fails,
        // keep the slot owned so hook_rm/panic can retry.
        watch.ready.store(true, std::memory_order_release);
        if (!ll::memory::unhook(target, detour, true)) {
            return errorJson("unhook_failed");
        }
        watch.used.store(false, std::memory_order_release);
        watch.target  = nullptr;
        watch.detour  = nullptr;
        watch.address = 0;
        watch.tag.clear();
        watch.name.clear();
        return nlohmann::json{
            {"event",  "error"      },
            {"reason", "hook_failed"},
            {"code",   status       },
        };
    }
    if (useVa) {
        gGenericOrigins[slot].store(reinterpret_cast<GenericFn>(originRaw), std::memory_order_release);
    } else {
        watch.originTyped.store(reinterpret_cast<SetJumpPendingScaleFn>(originRaw), std::memory_order_release);
    }
    // Publish last: every field captureHit reads is visible before a detour
    // stops spinning.
    watch.ready.store(true, std::memory_order_release);

    // Constraint: installing a detour at an arbitrary address is a strong
    // capability and must leave an audit trail that survives a disconnect
    // (the event queue alone does not).
    {
        char audit[192]{};
        std::snprintf(
            audit,
            sizeof(audit),
            "hook: install slot=%lld va=0x%llx symbol=%s tag=%s abi=%s",
            static_cast<long long>(slot),
            static_cast<unsigned long long>(targetAddress),
            useVa ? "-" : symbol.c_str(),
            tag.c_str(),
            useVa ? "generic4-int" : "typed"
        );
        ProbeMod::getInstance().bootLog(audit);
    }

    nlohmann::json out{
        {"event",   "hook_installed"                },
        {"id",      watch.id.load()                 },
        {"slot",    slot                            },
        {"address", targetAddress                   },
        {"tag",     tag                             },
        {"sample",  watch.sample.load()             },
        {"abi",     useVa ? "generic4-int" : "typed"},
    };
    out["symbol"] = useVa ? nlohmann::json(nullptr) : nlohmann::json(symbol);
    out["va"]     = useVa ? nlohmann::json(targetAddress) : nlohmann::json(nullptr);
    out["mem"]    = {
        {"arg",    mem.arg   },
        {"offset", mem.offset},
        {"size",   mem.size  },
        {"deref",  mem.deref }
    };
    return out;
}

nlohmann::json hookRemove(int id) {
    std::lock_guard lock(gHookMutex);
    for (std::size_t slot = 0; slot < kHookSlots; ++slot) {
        HookSlot& watch = gSlots[slot];
        if (!watch.used.load(std::memory_order_acquire)
            || static_cast<int>(watch.id.load(std::memory_order_relaxed)) != id) {
            continue;
        }
        bool const removed = ll::memory::unhook(watch.target, watch.detour, true);
        if (!removed) {
            return errorJson("unhook_failed");
        }
        watch.used.store(false, std::memory_order_release);
        watch.target = nullptr;
        watch.detour = nullptr;
        watch.originTyped.store(nullptr, std::memory_order_relaxed);
        watch.address = 0;
        watch.tag.clear();
        watch.name.clear();
        gGenericOrigins[slot].store(nullptr, std::memory_order_relaxed);
        return nlohmann::json{
            {"event", "hook_removed"},
            {"id",    id            },
            {"ok",    true          },
        };
    }
    return errorJson("not_found");
}

int hookRemoveAll() {
    std::lock_guard lock(gHookMutex);
    int             removed = 0;
    for (std::size_t slot = 0; slot < kHookSlots; ++slot) {
        HookSlot& watch = gSlots[slot];
        if (!watch.used.load(std::memory_order_acquire)) {
            continue;
        }
        if (!ll::memory::unhook(watch.target, watch.detour, true)) {
            continue; // keep it owned so the caller can retry
        }
        watch.used.store(false, std::memory_order_release);
        watch.target = nullptr;
        watch.detour = nullptr;
        watch.originTyped.store(nullptr, std::memory_order_relaxed);
        watch.address = 0;
        watch.tag.clear();
        watch.name.clear();
        gGenericOrigins[slot].store(nullptr, std::memory_order_relaxed);
        ++removed;
    }
    return removed;
}

nlohmann::json hookListJson() {
    std::lock_guard lock(gHookMutex);
    nlohmann::json  out;
    out["event"]             = "hook_list";
    out["hooks"]             = nlohmann::json::array();
    out["head"]              = gRing ? gRing->head() : 0;
    std::uint64_t const head = out["head"].get<std::uint64_t>();
    out["dropped"]           = head > kHookRingCapacity ? head - kHookRingCapacity : 0;
    for (std::size_t slot = 0; slot < kHookSlots; ++slot) {
        HookSlot& watch = gSlots[slot];
        if (!watch.used.load(std::memory_order_acquire)) {
            continue;
        }
        out["hooks"].push_back({
            {"id",        watch.id.load()                                                       },
            {"slot",      slot                                                                  },
            {"symbol",    watch.symbol ? nlohmann::json(watch.name) : nlohmann::json(nullptr)   },
            {"va",        watch.symbol ? nlohmann::json(nullptr) : nlohmann::json(watch.address)},
            {"address",   watch.address                                                         },
            {"tag",       watch.tag                                                             },
            {"sample",    watch.sample.load()                                                   },
            {"mem_arg",   watch.memArg.load()                                                   },
            {"mem_off",   watch.memOff.load()                                                   },
            {"mem_len",   watch.memLen.load()                                                   },
            {"mem_deref", watch.memDeref.load()                                                 },
            {"hits",      watch.hits.load()                                                     },
            {"captured",  watch.captured.load()                                                 },
        });
    }
    return out;
}

nlohmann::json hookDrainJson(std::uint64_t since, std::size_t limit) {
    std::lock_guard     lock(gHookMutex);
    std::uint64_t const head   = gRing ? gRing->head() : 0;
    std::uint64_t const oldest = head > kHookRingCapacity ? head - kHookRingCapacity : 0;
    std::uint64_t       start  = since;
    std::uint64_t       lost   = 0;
    if (start < oldest) {
        lost  = oldest - start;
        start = oldest;
    }
    if (start > head) {
        start = head;
    }
    if (limit == 0) {
        limit = 4096;
    }
    std::uint64_t const end    = std::min(head, start + limit);
    std::uint64_t       cursor = start;
    nlohmann::json      hits   = nlohmann::json::array();
    for (std::uint64_t index = start; index < end; ++index) {
        HookHit    record{};
        auto const read = gRing ? gRing->read(index, record) : HookRing::ReadResult::pending;
        if (read == HookRing::ReadResult::pending) {
            cursor = index;
            break;
        }
        if (read == HookRing::ReadResult::overwritten) {
            ++lost;
            cursor = index + 1;
            continue;
        }
        if (read == HookRing::ReadResult::dropped) {
            ++lost;
            cursor = index + 1;
            continue;
        }
        std::string tag;
        bool        deref = false;
        for (std::size_t slot = 0; slot < kHookSlots; ++slot) {
            if (gSlots[slot].id.load(std::memory_order_relaxed) == record.hookId) {
                tag   = gSlots[slot].tag;
                deref = gSlots[slot].memDeref.load(std::memory_order_relaxed);
                break;
            }
        }
        nlohmann::json row{
            {"seq",     index + 1                               },
            {"hook",    record.hookId                           },
            {"tag",     tag                                     },
            {"tid",     record.tid                              },
            {"tick",    record.tick                             },
            {"args",    {record.a, record.b, record.c, record.d}},
            {"b_float", bitsFloat(record.b)                     },
            {"ret",     record.ret                              },
            {"stack",   nlohmann::json::array()                 },
        };
        for (std::uint32_t frame = 0; frame < record.frameCount && frame < kHookMaxFrames; ++frame) {
            row["stack"].push_back(record.frames[frame]);
        }
        if (record.memLen > 0) {
            nlohmann::json mem{
                {"arg", record.memArg},
                {"offset", record.memOff},
                {"len", record.memLen},
                {"ok", record.memOk != 0},
                {"deref", deref},
                {"addr", record.memAddr},
                {"hex", hexEncode(record.mem, record.memLen)},
            };
            if (record.memLen % 4 == 0) {
                nlohmann::json f32 = nlohmann::json::array();
                for (std::uint32_t offset = 0; offset < record.memLen; offset += 4) {
                    float value = 0.0f;
                    std::memcpy(&value, record.mem + offset, sizeof(value));
                    f32.push_back(value);
                }
                mem["f32"] = std::move(f32);
            }
            row["mem"] = std::move(mem);
        }
        hits.push_back(std::move(row));
        cursor = index + 1;
    }

    nlohmann::json out;
    out["event"] = "hook_hits";
    out["since"] = since;
    out["next"]  = cursor;
    out["head"]  = head;
    out["lost"]  = lost;
    out["hits"]  = std::move(hits);
    return out;
}

bool hookRequestCall(std::string const& symbol, float scale, std::string& error, CaptureTest test) {
    if (symbol != kJumpPendingSymbol) {
        error = "unknown_symbol";
        return false;
    }
    if (!std::isfinite(scale)) {
        error = "bad_param";
        return false;
    }
    if (!gCalls.begin({scale, test}, GetTickCount64(), 2000, activeReqId())) {
        error = "hook_call_busy";
        return false;
    }
    return true;
}

bool hookTick(LocalPlayer& player) {
    return gCalls.advance([&](auto const& request, auto& out) {
        if (request.test == CaptureTest::Deferred) return false;
        out.scale = request.scale;
        if (!guardedGameRead([&] {
                injectCaptureFault(request.test);
                MobJump::setJumpPendingScale(player.getEntityContext(), request.scale);
            }))
            out.error = "capture_fault";
        return true;
    });
}

std::optional<nlohmann::json> hookTakeCallResult() {
    auto done = gCalls.take(GetTickCount64());
    if (!done) return {};
    char const*    error = done.error ? done.error : done.snapshot().error;
    nlohmann::json result;
    if (error)
        result = {
            {"event",  "error"    },
            {"phase",  "hook_call"},
            {"reason", error      }
        };
    else
        result = {
            {"event",  "hook_call_done"     },
            {"symbol", kJumpPendingSymbol   },
            {"scale",  done.snapshot().scale},
            {"ok",     true                 }
        };
    attachReqId(result, done.reqId);
    if (!done.release()) return {};
    return result;
}

void hookCancelCalls(char const* reason) { gCalls.cancel(reason); }
void hookResetCalls() { gCalls.reset(); }

} // namespace probe::detail

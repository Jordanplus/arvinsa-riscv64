// Bare-metal ISA probes. One hart, one ELF for every simulator and every setting, built for plain rv64i.
//
// PROBE(Zba) { ... return 0; }        0: the extension does what the manual says. Otherwise the step that failed.
//                                     A trap outside TRY and run() is a failure too, with its pc as the step.
// PROBE_PART(Sdtrig, icount) { ... }  part of an extension that a simulator may lack on its own; reported "Sdtrig:icount".
//
// Rules for a probe:
//   - Test the behaviour, not that an instruction is accepted: compute a result, check the effect of a CSR bit.
//     A name in the device tree is never evidence.
//   - It must report failure on a hart without the extension (`make neg-isa-probe` removes it and looks).
//     Do not depend on extensions that ours does not imply.
//   - The state is reset before every probe (reset_state): satp, vsatp, hgatp, delegation, *envcfg, *counteren, stateen
//     are 0, mstatus has FS = VS = Initial and everything else 0, PMP is open. Set what you need yourself.
//   - What only M-mode can reach is not part of what RVA23S64 promises: PROBE_PART(Sm, name).
//   - A new or deleted probe also changes PROBES in check.py.
//   - No amocas with rd = x0 outside Zacas:x0: with -icount QEMU then has a wrong x0 for some instructions.
//   - Only rv64i is known to exist: no *, /, % in C (no libgcc), extension instructions under `.option arch, +x`.
#pragma once
typedef unsigned long ulong;
typedef unsigned int u32;
typedef unsigned char u8;

struct probe { const char *name; int (*fn)(void); };
#define PROBE_(fn, str) \
    static int fn(void); \
    static const struct probe entry_##fn __attribute__((used, section(".probes." str))) = {str, fn}; \
    static int fn(void)
#define PROBE(ext) PROBE_(probe_##ext, #ext)
#define PROBE_PART(ext, part) PROBE_(probe_##ext##_##part, #ext ":" #part)

// ---- traps ----
struct trap { ulong cause, epc, tval, status, a0; };
extern volatile struct trap last;   // the last trap to M-mode (also the end of run())
extern volatile struct trap strap;  // the last trap taken by s_trap; status is sstatus
extern volatile ulong resume;
#define OK (~0ul)          // no trap
#define NO_MODE (~0ul - 1) // run(): the hart does not have this mode
#define S_TRAP (~0ul - 2)  // run(): ended in s_trap, see `strap`
#define INTERRUPT (1ul << 63)
enum { MISALIGNED_FETCH, FETCH_FAULT, ILLEGAL, BREAKPOINT, MISALIGNED_LOAD, LOAD_FAULT, MISALIGNED_STORE, STORE_FAULT,
       ECALL_U, ECALL_S, ECALL_VS, ECALL_M, FETCH_PAGE, LOAD_PAGE, STORE_PAGE = 15, DOUBLE_TRAP = 16, SOFTWARE_CHECK = 18,
       GUEST_FETCH = 20, GUEST_LOAD = 21, VIRTUAL_INSN = 22, GUEST_STORE = 23 };

// Run assembly in M-mode. The value is the trap cause, or OK. t0 and t1 are used by the macro.
//   ulong r; ulong c = TRY("csrr %[r], 0x14d", OUT([r] "=r"(r)), IN());
// Outputs are undefined after a trap. Keep the code 4-byte aligned: write compressed instructions in pairs.
#define OUT(...) __VA_ARGS__
#define IN(...) __VA_ARGS__
#define TRY(code, out, in) ({ \
    last.cause = OK; \
    asm volatile("la t0, 9f\n la t1, resume\n sd t0, 0(t1)\n .option push\n" code "\n .option pop\n .balign 4\n" \
                 "9: la t1, resume\n sd zero, 0(t1)\n" : out : in : "t0", "t1", "memory"); \
    last.cause; })
// The same without the "is it accepted" question: extension instructions known to work, or inside run().
#define ARCH(ext, code) ".option push\n .option arch, +" ext "\n" code "\n .option pop\n"

// CSRs by number. csrr/csrw trap when the CSR is missing; the try_ forms do not.
#define csrr(n) ({ ulong v_; asm volatile("csrr %0, %1" : "=r"(v_) : "i"(n) : "memory"); v_; })
#define csrw(n, v) asm volatile("csrw %0, %1" :: "i"(n), "r"((ulong)(v)) : "memory")
#define csrs(n, v) asm volatile("csrs %0, %1" :: "i"(n), "r"((ulong)(v)) : "memory")
#define csrc(n, v) asm volatile("csrc %0, %1" :: "i"(n), "r"((ulong)(v)) : "memory")
#define try_csrr(csr_, var_) TRY("csrr %[v], %[n]", OUT([v] "=&r"(var_)), IN([n] "i"(csr_)))
#define try_csrw(csr_, val_) TRY("csrw %[n], %[v]", OUT(), IN([n] "i"(csr_), [v] "r"((ulong)(val_))))

void reset_state(void);        // main() does it before every probe; for a probe that runs others

// ---- lower modes ----
enum { U = 0, S = 1, M = 3, VU = 4, VS = 5 };  // MPP + 4 * MPV
// Call fn(arg) in that mode. Value: OK when it returned (result in last.a0), else the cause of the trap that ended it.
// fn has its own stack, must not print, and runs at its physical address unless `offset` is added to pc, sp and ra
// (use it to run U-mode code through the user alias, see map_basic).
ulong run_offset(int mode, ulong (*fn)(ulong), ulong arg, ulong offset);
#define run(mode, fn, arg) run_offset(mode, fn, (ulong)(arg), 0)
void s_trap(void);  // put it in stvec (with medeleg set) to see what a trap to S-mode looks like

// ---- paging ----
enum { PV = 1, PR = 2, PW = 4, PX = 8, PU = 16, PG = 32, PA = 64, PD = 128 };
#define RWX_AD (PV | PR | PW | PX | PA | PD)
#define RW_AD (PV | PR | PW | PA | PD)
#define PTE(pa, flags) (((ulong)(pa) >> 12 << 10) | (flags))
#define PAGE 4096
#define TEST_VA 0x40000000ul   // 512 PTEs of `leaf` map the 2 MiB from here
#define USER_OFFSET 0x40000000ul
extern ulong root[], leaf[], root4[], root5[];  // Sv39 root, last level for TEST_VA, extra levels for Sv48 and Sv57
#define NO_MEMORY 0x2000000000ul   // neither RAM nor a device
extern u8 page[], page2[];     // two data areas, each 64 KiB long and 64 KiB aligned; not cleared between probes
// Fills root: identity map of the RAM (supervisor), the same RAM for user mode at + USER_OFFSET, and leaf = 0 for TEST_VA.
// The PTEs above leaf work for satp and vsatp. Returns the satp value for Sv39; for Sv48/Sv57 use satp_for(4) / (5).
ulong map_basic(void);
ulong satp_for(int levels);
void fence_vma(void);          // sfence.vma x0, x0 (traps without S)

ulong peek(ulong a);           // 8-byte load, for run()
ulong poke(ulong a);           // 8-byte store of 0x55, for run()

void print(const char *s);
void print_hex(ulong v);

// Runs Spike one step for each event of the core under test and stops at the first difference. The events (stdin) are in README.md.
// Only the public members of processor_t, state_t and mmu_t are used, and an own simif_t in place of Spike's sim_t.
//
// Usage: lockstep ISA TRIGGERS VA_BITS IMAGE < events     IMAGE: raw, for 0x80000000
#include <cinttypes>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>
#include <riscv/disasm.h>
#include <riscv/mmu.h>
#include <riscv/processor.h>
#include <riscv/simif.h>
#include <riscv/trap.h>

struct Access {
    char kind;  // l or s
    reg_t vaddr, paddr, size, data;
};

struct Event {
    char kind = 0;  // S R T I E
    reg_t pc = 0, word = 0, cause = 0, npc = 0, prv = 0;
    bool known = true;  // prv, and the CSRs
    std::vector<std::pair<std::string, std::string>> regs;
    std::vector<Access> memory;
};

static uint64_t count;
static std::string line;

[[noreturn]] static void differ(const char *field, const char *format, ...)
{
    va_list a;
    va_start(a, format);
    printf("DIFFER event %" PRIu64 " %s: ", count, field);
    vprintf(format, a);
    printf("\n  %s\n", line.c_str());
    exit(1);
}

struct Host : simif_t, memtracer_t {
    static constexpr reg_t BASE = 0x80000000, SIZE = 128 << 20;
    struct { reg_t base, size; } devices[3] = {{0x2000000, 0x10000}, {0x10000000, 8}, {0x100000, 0x1000}};
    cfg_t cfg;
    std::vector<char> ram = std::vector<char>(SIZE), cores;  // cores: the memory as the stores of the core make it
    std::map<size_t, processor_t *> harts;
    const Event *now = nullptr;
    uint64_t loads = 0;
    std::vector<Access> traced;  // what Spike loaded and stored: without vaddr and data
    size_t next = 0;             // the access in now->memory from which Spike has not had a device's answer

    char *addr_to_mem(reg_t a) override { return a >= BASE && a - BASE < SIZE ? &ram[a - BASE] : nullptr; }
    bool device(reg_t a, size_t n)
    {
        for (auto &d : devices)
            if (a >= d.base && a + n <= d.base + d.size)
                return true;
        return false;
    }
    // Spike has no devices: what a load gives is what the core got. No device here refuses an access.
    bool mmio_load(reg_t a, size_t n, uint8_t *bytes) override
    {
        if (!device(a, n))
            return false;
        for (; next < now->memory.size(); next++)
            if (auto &m = now->memory[next]; m.kind == 'l' && m.paddr == a && m.size == n) {
                memcpy(bytes, &m.data, n);
                next++;
                loads++;
                return true;
            }
        differ("device", "spike loads %zu bytes from %" PRIx64 ", the core does not", n, a);
    }
    bool mmio_store(reg_t a, size_t n, const uint8_t *) override { return device(a, n); }
    bool mmio_present(reg_t a, size_t n) override { return device(a, n); }
    bool interested_in_range(uint64_t, uint64_t, access_type type) override { return type != FETCH; }
    void trace(uint64_t a, size_t n, access_type type) override
    {
        traced.push_back({type == STORE ? 's' : 'l', 0, a, n, 0});
    }
    void clean_invalidate(uint64_t, size_t, bool, bool) override {}
    void proc_reset(unsigned) override {}
    const cfg_t &get_cfg() const override { return cfg; }
    const std::map<size_t, processor_t *> &get_harts() const override { return harts; }
    const char *get_symbol(uint64_t) override { return nullptr; }
};

static reg_t hex(const std::string &s)
{
    if (s.empty() || s.size() > 16 || s.find_first_not_of("0123456789abcdef") != s.npos)
        differ("format", "%s is not a number", s.c_str());
    return std::stoull(s, nullptr, 16);
}

static Event parse()
{
    Event e;
    std::istringstream in(line);
    std::string f;
    std::vector<std::string> head;
    while (in >> f) {
        if (size_t eq = f.find('='); eq != f.npos) {
            e.regs.emplace_back(f.substr(0, eq), f.substr(eq + 1));
        } else if (f[1] == ':') {
            std::vector<std::string> part;
            std::istringstream parts(f);
            for (std::string s; std::getline(parts, s, ':');)
                part.push_back(s);
            if (part.size() != 5 || (part[0] != "l" && part[0] != "s") || part[3].size() != 1 || part[3] < "1" || part[3] > "8")
                differ("format", "%s", f.c_str());
            e.memory.push_back({part[0][0], hex(part[1]), hex(part[2]), hex(part[3]), hex(part[4])});
        } else {
            head.push_back(f);
        }
    }
    size_t want = head.empty() || head[0].size() != 1 ? 0 : head[0] == "S" ? 3 : head[0] == "E" ? 2 : 5;
    if (!want || head.size() != want)
        differ("format", "%zu fields", head.size());
    e.kind = head[0][0];
    if (e.kind == 'E') {
        e.pc = std::stoull(head[1]);
        return e;
    }
    e.known = head.back() != "-";
    if (e.known)
        e.prv = hex(head.back());
    else if (e.kind != 'R')
        differ("format", "only an R line can have no privilege");
    if (e.kind == 'S') {
        e.pc = hex(head[1]);
    } else if (e.kind == 'R') {
        e.pc = hex(head[1]), e.word = hex(head[2]), e.npc = hex(head[3]);
    } else if (e.kind == 'T' || e.kind == 'I') {
        e.cause = hex(head[1]), e.pc = hex(head[2]), e.npc = hex(head[3]);
    } else {
        differ("format", "%c", e.kind);
    }
    return e;
}

static const std::map<std::string, int> csr_numbers = {
#define DECLARE_CSR(name, num) {#name, num},
#include <riscv/encoding.h>
#undef DECLARE_CSR
};

// The S line must have them all; check.py reads this list too
static const char CSRS[] = "fflags frm vstart vxsat vxrm vl vtype mstatus misa medeleg mideleg mie mtvec mcounteren menvcfg mcountinhibit "
    "minstret mscratch mepc mcause mtval mtval2 mtinst pmpcfg0 pmpaddr0 sstatus sie stvec scounteren senvcfg sscratch sepc scause stval "
    "stimecmp satp hstatus hedeleg hideleg hie hcounteren henvcfg htval htinst hgatp vsstatus vsie vstvec vsscratch vsepc vscause vstval "
    "vsatp vstimecmp";

static std::map<std::string, uint64_t> taken;  // what was not compared, or only in part

// The registers of the core, as the events tell them, against those of Spike
struct Shadow {
    reg_t x[32] = {}, f[32] = {};
    uint8_t v[32][16] = {};
    std::map<int, reg_t> csr;
    bool medeleg_free = false;  // software has set the bit for software checks, which a core without them may keep

    void set(const std::string &name, const std::string &value)
    {
        if (auto c = csr_numbers.find(name); c != csr_numbers.end()) {
            csr[c->second] = hex(value);
            return;
        }
        size_t n = name.size() > 1 && isdigit(name[1]) ? std::stoul(name.substr(1)) : 32;
        if (n > 31 || !strchr("xfv", name[0]) || (name[0] == 'v' && value.size() != 32))
            differ("format", "%s", name.c_str());
        if (name[0] == 'v')
            for (int i = 0; i < 16; i++)
                v[n][i] = hex(value.substr(30 - 2 * i, 2));
        else
            (name[0] == 'x' ? x : f)[n] = hex(value);
    }
};

// Virtual address -> data. Without the physical addresses in part, which Spike does not log.
static std::map<reg_t, int> bytes_of(const std::vector<Access> &all, char kind, const std::set<reg_t> &part)
{
    std::map<reg_t, int> b;
    for (auto &m : all)
        for (reg_t i = 0; m.kind == kind && i < m.size; i++)
            if (!part.count(m.paddr + i))
                b[m.vaddr + i] = kind == 's' && i < 8 ? m.data >> 8 * i & 0xff : 0;
    return b;
}

static void compare(processor_t &p, const Shadow &s, const Event &e)
{
    state_t &t = *p.get_state();
    if (t.pc != e.npc)
        differ("npc", "core %" PRIx64 ", spike %" PRIx64, e.npc, t.pc);
    for (int i = 0; i < 32; i++) {
        if (s.x[i] != t.XPR[i])
            differ("x", "x%d core %" PRIx64 ", spike %" PRIx64, i, s.x[i], t.XPR[i]);
        if (s.f[i] != t.FPR[i].v[0])
            differ("f", "f%d core %" PRIx64 ", spike %" PRIx64, i, s.f[i], t.FPR[i].v[0]);
        if (memcmp(s.v[i], &p.VU.elt<uint8_t>(i, 0), 16))
            differ("v", "v%d", i);
    }
    if (!e.known)
        return;
    reg_t prv = t.prv | (t.v ? 4 : 0);
    if (prv != e.prv)
        differ("privilege", "core %" PRIx64 ", spike %" PRIx64, e.prv, prv);
    if (t.v)
        taken["events in a guest, without the CSRs of the host that have another set for the guest"]++;
    for (auto [n, value] : s.csr) {
        reg_t mask = ~reg_t(0);
        // While a guest runs, QEMU has the guest's CSRs in sstatus and so on, where they are compared, and nothing of use in
        // vsstatus and so on. In mstatus only these fields are still those of the host.
        if (t.v && n >> 8 == 2)
            continue;
        if (t.v && n == CSR_MSTATUS)
            mask = MSTATUS_MIE | MSTATUS_MPIE | MSTATUS_MPP | MSTATUS_MPRV | MSTATUS_TVM | MSTATUS_TW | MSTATUS_TSR | MSTATUS_MPV | MSTATUS_GVA;
        if ((e.kind == 'T' || e.kind == 'I') && n == CSR_MINSTRET) {
            taken["values of minstret at a trap; the next instruction has it"]++;  // there QEMU's is one off
            continue;
        }
        if (n == CSR_MEDELEG && s.medeleg_free)
            mask = ~(reg_t(1) << CAUSE_SOFTWARE_CHECK_FAULT);
        if (reg_t r = p.get_csr(n); (r ^ value) & mask)
            differ(csr_name(n), "core %" PRIx64 ", spike %" PRIx64, value, r);
    }
}

// What may be in mtinst or htinst instead of zero when an access fails: the load, store or atomic with, in place of rs1, how far
// behind its address the failed part is; of a compressed one the long form with bit 1 clear. Not for vectors and those of Zcb,
// for which QEMU here gives zero.
static reg_t transformed(reg_t word, const reg_t *x, reg_t tval)
{
    insn_t i(word);
    reg_t code = word & 0x7f, width = word >> 12 & 7, keep, address = x[word >> 15 & 31];
    if ((word & 3) != 3) {
        reg_t f = word >> 13 & 7;
        bool sp = (word & 3) == 2, store = f & 4, two = (f & 3) == 2;  // two: 4 bytes, otherwise 8
        if ((word & 3) == 1 || !(f & 3))
            return 0;
        address = sp ? x[2] + (store ? two ? i.rvc_swsp_imm() : i.rvc_sdsp_imm() : two ? i.rvc_lwsp_imm() : i.rvc_ldsp_imm())
                     : x[i.rvc_rs1s()] + (two ? i.rvc_lw_imm() : i.rvc_ld_imm());
        reg_t reg = !sp ? i.rvc_rs2s() : store ? i.rvc_rs2() : i.rvc_rd();
        return (tval - address) << 15 | (two ? 2 : 3) << 12 | (store ? reg << 20 | 0x21 : reg << 7 | 0x01) | ((f & 3) == 1 ? 4 : 0);
    }
    if ((code == 0x07 || code == 0x27) && width - 1 > 3)
        return 0;
    switch (code) {
    case 0x03: case 0x07: keep = 0x00007fff, address += int32_t(word) >> 20; break;                            // rd, width
    case 0x23: case 0x27: keep = 0x01f0707f, address += (int32_t(word) >> 25) * 32 + (word >> 7 & 31); break;  // rs2, width
    case 0x2f: keep = 0xfff07fff; break;
    default: return 0;
    }
    return (word & keep) | (tval - address) << 15;
}

// What time it is and which interrupts devices raise is up to the core. Spike takes the value that the core read.
static const std::set<int> THE_CORES = {CSR_MCYCLE, CSR_CYCLE, CSR_TIME, CSR_MIP, CSR_SIP};
// Bits of mip and sip. The others, SSIP, VSSIP and LCOFIP, no device here raises.
static constexpr reg_t BY_DEVICES = MIP_MSIP | MIP_MTIP | MIP_MEIP | MIP_STIP | MIP_SEIP | MIP_VSTIP | MIP_VSEIP | MIP_SGEIP;

int main(int argc, char **argv)
{
    if (argc != 5)
        return 2;
    std::ios::sync_with_stdio(false);
    Host host;
    host.cfg.isa = argv[1];
    host.cfg.priv = "msu";
    host.cfg.trigger_count = atoi(argv[2]);
    std::ifstream image(argv[4], std::ios::binary);
    image.read(host.ram.data(), Host::SIZE);
    if (!image.gcount())
        return 2;
    host.cores = host.ram;
    processor_t p(argv[1], "msu", &host.cfg, &host, 0, false, fopen("/dev/null", "w"), std::cerr);
    host.harts[0] = &p;
    p.set_max_vaddr_bits(atoi(argv[3]));
    p.reset();
    p.enable_log_commits();
    p.get_mmu()->register_memtracer(&host);
    state_t &t = *p.get_state();
    Shadow shadow;
    std::map<char, uint64_t> kinds;
    std::map<int, reg_t> clock;  // time and cycle as read last
    reg_t due = 0;               // time was at least this when the last timer interrupt came
    bool open = false;           // the last line had "-"
    bool quiet = false;          // the last instruction was of floating point and changed none of its state

    while (std::getline(std::cin, line)) {
        Event e = parse();
        kinds[e.kind]++;
        host.now = &e;
        if ((count == 0) != (e.kind == 'S'))
            differ("format", "the first event, and no other, is S");
        if (open && e.kind != 'T' && e.kind != 'I')
            differ("format", "a trap must follow a line without a privilege");
        quiet &= open;
        open = !e.known;
        const std::map<int, reg_t> old = shadow.csr;
        for (auto &[name, value] : e.regs) {
            if (open && csr_numbers.count(name))
                differ("format", "a line without a privilege has %s", name.c_str());
            for (auto &other : e.regs)
                if (&other.first != &name && other.first == name)
                    differ("format", "%s twice", name.c_str());
            shadow.set(name, value);
        }
        if (open)
            taken["instructions right before a trap, whose CSRs are compared after the trap"]++;
        if (e.kind == 'E') {
            if (e.pc != count)
                differ("end", "%" PRIu64 " events, the core wrote %" PRIu64, count, e.pc);
            if (std::getline(std::cin, line))
                differ("end", "something comes after E");
            printf("SAME %" PRIu64 " events: %" PRIu64 " instructions, %" PRIu64 " exceptions, %" PRIu64 " interrupts\n",
                   count, kinds['R'], kinds['T'], kinds['I']);
            taken["values of loads from devices"] = host.loads;
            for (auto &[what, n] : taken)
                printf("by a rule: %" PRIu64 " %s\n", n, what.c_str());
            return 0;
        }
        if (e.kind == 'S') {
            std::istringstream need(CSRS);
            for (std::string name; need >> name;)
                if (!csr_numbers.count(name) || !shadow.csr.count(csr_numbers.at(name)))
                    differ("format", "no %s", name.c_str());
            if (e.prv != PRV_M || shadow.csr[CSR_MSTATUS] & (MSTATUS_MIE | MSTATUS_MPRV))
                differ("reset", "the hart must start in M-mode with MIE and MPRV off");
            taken["start: all other registers are taken from the core"]++;
            t.pc = e.npc = e.pc;
            for (int i = 0; i < 32; i++) {  // the values after reset are up to the core
                t.XPR.write(i, shadow.x[i]);
                t.FPR.write(i, freg_t{{shadow.f[i], ~reg_t(0)}});
                memcpy(&p.VU.elt<uint8_t>(i, 0, true), shadow.v[i], 16);
            }
            p.put_csr(CSR_MSTATUS, MSTATUS_FS | MSTATUS_VS);  // or Spike aborts at fflags; mstatus itself comes later
            for (auto [n, value] : shadow.csr)
                if (n >> 10 != 3)  // not read-only
                    p.put_csr(n, value);
            t.minstret->bump(0);  // or it takes the first instruction for the one that has written it
            compare(p, shadow, e);
            count++;
            continue;
        }
        if (t.pc != e.pc)
            differ("pc", "core %" PRIx64 ", spike %" PRIx64, e.pc, t.pc);
        reg_t inst = 0;  // that Spike is going to run
        if (e.kind != 'I') {
            try {
                reg_t bits = p.get_mmu()->access_icache(e.pc)->data.insn.bits();
                inst = bits & (p.insn_length(bits) == 2 ? 0xffff : 0xffffffff);
                if (e.kind == 'R' && inst != e.word)
                    differ("instruction", "core %" PRIx64 ", spike %" PRIx64, e.word, inst);
            } catch (trap_t &) {
                if (e.kind == 'R')
                    differ("kind", "core R, spike cannot fetch");
            }
        }
        t.log_reg_write.clear(), t.log_mem_read.clear(), t.log_mem_write.clear();
        host.traced.clear(), host.next = 0;
        p.clear_waiting_for_interrupt();
        if (e.kind == 'I' && e.prv & 4)
            differ("unsupported", "an interrupt that a guest takes itself");
        reg_t line_up = e.kind == 'I' ? (reg_t(1) << (e.cause & 63)) & BY_DEVICES : 0, before = t.mip->read();
        if (line_up & MIP_STIP) {  // up when time has reached stimecmp; what time it is comes with the next read
            if (due = p.get_csr(CSR_STIMECMP); !(p.get_csr(CSR_MENVCFG) >> 63) || due == ~reg_t(0))
                differ("timer", "nothing raises it");
        }
        if (e.kind == 'I')
            taken["interrupts with cause " + std::to_string(e.cause & 63) + ", when is up to the core"]++;
        t.mip->backdoor_write_with_mask(line_up, line_up);
        // A fault-only-first load may end early. How early is up to the core, but not before the first element.
        if (e.kind == 'R' && (e.word & 0xdf0007f) == 0x1000007 && ((e.word >> 12 & 7) == 0 || (e.word >> 12 & 7) > 4)) {
            reg_t vl = shadow.csr.at(CSR_VL);
            if (vl > p.VU.vl->read() || (!vl && p.VU.vl->read()))
                differ("vl", "core %" PRIx64 ", at most %" PRIx64, vl, p.VU.vl->read());
            taken["times vl after a fault-only-first load, only its range is checked"]++;
            p.VU.vl->write_raw(vl);
        }
        reg_t low = inst & 0x7f, width = inst >> 12 & 7;
        if (e.kind == 'R' && low == 0x2f && inst >> 27 == 3 && e.memory.empty()) {  // a core may let an sc fail at any time
            p.get_mmu()->yield_load_reservation();
            taken["times sc failed, with or without a reason"]++;
        }
        p.step(1);
        t.mip->backdoor_write_with_mask(line_up, before);

        // take_trap() writes these together, an instruction at most one of them
        bool trapped = false;
        for (int c : {CSR_MEPC, CSR_SEPC, CSR_VSEPC})
            trapped |= t.log_reg_write.count(c << 4 | 4) && t.log_reg_write.count((c + 1) << 4 | 4) && t.log_reg_write.count((c + 2) << 4 | 4);
        if (trapped != (e.kind != 'R'))
            differ("kind", "core %c, spike %s, pc %" PRIx64, e.kind, trapped ? "traps" : "retires an instruction", t.pc);
        if (trapped) {
            int where = t.prv == PRV_M ? CSR_MCAUSE : CSR_SCAUSE;
            reg_t cause = p.get_csr(where);
            // a misaligned address of an lr, sc or amo: misaligned (4, 6) or access fault (5, 7), the core may choose
            bool misaligned = (inst & 0x7f) == 0x2f && p.get_csr(where + 1) & ((1 << (inst >> 12 & 3)) - 1);
            if (misaligned && (e.cause == 4 || e.cause == 6) && cause == e.cause + 1) {
                p.put_csr(where, cause = e.cause);
                taken["causes for misaligned atomics"]++;
            }
            if (cause != e.cause)
                differ("cause", "core %" PRIx64 ", spike %" PRIx64, e.cause, cause);
            // Spike writes zero, the core may give the transformed instruction when an access fails
            int c = t.prv == PRV_M ? CSR_MTINST : CSR_HTINST;
            bool access = e.kind == 'T' && ((cause >= 4 && cause <= 7) || cause == 13 || cause == 15 || cause == 21 || cause == 23);
            if (reg_t core = shadow.csr.at(c); !t.v && core && access && core == transformed(inst, shadow.x, p.get_csr(where + 1)) && !p.get_csr(c)) {
                p.put_csr(c, core);
                taken["times the transformed instruction in mtinst or htinst, zero in Spike"]++;
            }
        }
        std::vector<Access> did;
        for (auto &[a, d, n] : t.log_mem_read)
            did.push_back({'l', a, 0, n, 0});
        for (auto &[a, d, n] : t.log_mem_write)
            did.push_back({'s', a, 0, n, d});
        if (!trapped && (e.word & 0xfff07fff) == 0x0040200f)  // cbo.zero, which Spike does not log
            did.push_back({'s', t.XPR[e.word >> 15 & 31] & ~reg_t(63), 0, 64, 0});
        for (auto &m : e.memory)
            for (reg_t i = 0; i < m.size; i++)
                if (reg_t a = m.paddr + i; host.addr_to_mem(a)) {
                    char &c = host.cores[a - Host::BASE], data = m.data >> 8 * i;
                    if (m.kind == 's')
                        c = data;
                    else if (c != data)
                        differ("load", "the core got %" PRIx64 " from %" PRIx64, m.data, m.paddr);
                }
        // A misaligned access that fails in its second page may have done the first part. Spike does it and does not log it.
        // The core may do it or not; if not, Spike's memory gets back what the core has there.
        bool vector = (low == 0x07 || low == 0x27) && width - 1 > 3;
        std::set<reg_t> part;
        for (char k : {'l', 's'}) {
            reg_t logged = 0;
            std::set<reg_t> core, spike;
            for (auto &m : did)
                logged += m.kind == k ? m.size : 0;
            for (auto &m : e.memory)
                for (reg_t i = 0; m.kind == k && i < m.size; i++)
                    core.insert(m.paddr + i);
            for (auto &m : host.traced)
                for (reg_t i = 0; m.kind == k && i < m.size; i++) {
                    reg_t a = m.paddr + i;
                    if (logged)
                        logged--;
                    else if (e.kind == 'T' && part.insert(a).second && !core.count(a)) {
                        if (char *ram = host.addr_to_mem(a); ram && k == 's')
                            *ram = host.cores[a - Host::BASE];
                        continue;
                    }
                    spike.insert(a);
                }
            if (core != spike)
                differ("physical", "%s: core %zu bytes from %" PRIx64 ", spike %zu bytes from %" PRIx64, k == 's' ? "store" : "load", core.size(),
                       core.empty() ? 0 : *core.begin(), spike.size(), spike.empty() ? 0 : *spike.begin());
        }
        if (!part.empty())
            taken["first parts of an access that failed in its second page, done or not"]++;
        for (auto &m : host.traced)
            for (reg_t a = m.paddr; m.kind == 's' && a < m.paddr + m.size; a++)
                if (char *ram = host.addr_to_mem(a); ram && *ram != host.cores[a - Host::BASE])
                    differ("store", "at %" PRIx64 " core %02x, spike %02x", a, host.cores[a - Host::BASE] & 0xff, *ram & 0xff);
        // A device sees each access. So does another hart, of an aligned scalar one, which is whole.
        auto each = [&](const std::vector<Access> &all) {
            std::vector<std::tuple<char, reg_t, reg_t>> seen;
            for (auto &m : all)
                if (!host.addr_to_mem(m.paddr) || !vector)
                    seen.push_back({m.kind, m.paddr, m.size});
            return seen;
        };
        bool whole = true;
        for (auto &m : host.traced)
            whole &= !host.addr_to_mem(m.paddr) || vector || (m.size <= 8 && m.paddr % m.size == 0);
        if (whole && part.empty() && each(e.memory) != each(host.traced))
            differ("accesses", "core %zu, spike %zu, or of other sizes, or in another order", e.memory.size(), host.traced.size());
        for (char k : {'l', 's'}) {
            auto core = bytes_of(e.memory, k, part), spike = bytes_of(did, k, part);
            if (core != spike)
                differ(k == 'l' ? "load" : "store", "core %zu bytes from %" PRIx64 ", spike %zu bytes from %" PRIx64, core.size(),
                       core.empty() ? 0 : core.begin()->first, spike.size(), spike.empty() ? 0 : spike.begin()->first);
        }
        int written = -1;  // the CSR that a CSR instruction writes
        if (e.kind == 'R' && low == 0x73 && ((width & 3) == 1 || (width & 3 && inst >> 15 & 31)))
            written = inst >> 20;
        if (e.kind == 'R' && low == 0x73 && width & 3 && THE_CORES.count(e.word >> 20)) {
            int rd = e.word >> 7 & 31, c = e.word >> 20;
            reg_t core = shadow.x[rd];
            if ((c == CSR_MIP || c == CSR_SIP) && rd && ((core ^ t.XPR[rd]) & ~BY_DEVICES || t.XPR[rd] & ~core))  // a device cannot clear one
                differ("pending", "core %" PRIx64 ", spike %" PRIx64, core, t.XPR[rd]);
            if ((c == CSR_TIME || c == CSR_CYCLE) && rd && !(t.v && c == CSR_TIME)) {  // a guest has its own time
                if (core < clock[c])
                    differ("clock", "%s goes back from %" PRIx64 " to %" PRIx64, csr_name(c), clock[c], core);
                if (c == CSR_TIME && core < due)
                    differ("timer", "an interrupt came at %" PRIx64 ", but time is %" PRIx64, due, core);
                clock[c] = core;
            }
            t.XPR.write(rd, core);
            taken["reads of " + std::string(csr_name(c)) + (c == CSR_MIP || c == CSR_SIP ? ", only the bits of devices" : "")]++;
        }
        if (written == CSR_MCYCLE)
            clock.erase(CSR_CYCLE);
        if (written == CSR_MEDELEG)
            shadow.medeleg_free = !p.extension_enabled(EXT_ZICFILP) && !p.extension_enabled(EXT_ZICFISS);
        else if ((old.at(CSR_MEDELEG) ^ shadow.csr.at(CSR_MEDELEG)) >> CAUSE_SOFTWARE_CHECK_FAULT & 1 && !open)
            differ("medeleg", "changes by itself");
        // Spike sets FS to dirty when flags are raised that were raised already. The core need not if nothing changed.
        if (e.kind == 'R') {
            quiet = low == 0x07 || low == 0x27 || low == 0x43 || low == 0x47 || low == 0x4b || low == 0x4f || low == 0x53 || low == 0x57;
            for (auto &[name, value] : e.regs)
                quiet &= name[0] != 'f';  // f0 to f31, fflags, frm
        }
        if (e.known && quiet) {
            reg_t core = shadow.csr.at(CSR_SSTATUS) & MSTATUS_FS, spike = p.get_csr(CSR_SSTATUS);
            bool kept = core == (old.at(CSR_SSTATUS) & MSTATUS_FS);
            if (core && core != MSTATUS_FS && kept && (spike & MSTATUS_FS) == MSTATUS_FS) {
                p.put_csr(CSR_SSTATUS, (spike & ~MSTATUS_FS) | core);
                taken["times FS not dirty after an instruction that changed no floating-point state"]++;
            }
        }
        compare(p, shadow, e);
        if (shadow.medeleg_free && shadow.csr.at(CSR_MEDELEG) != p.get_csr(CSR_MEDELEG))
            taken["events with medeleg bit 18 set, which Spike does not have"]++;
        count++;
    }
    differ("end", "the events stop without E");
}

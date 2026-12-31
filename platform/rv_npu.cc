// rv_npu: one array of open-npu (npu-core/model, used as it is) on the bus: its registers, two DMA channels, one interrupt.
//
//   0x0000  the registers of the unit, npu_core_spec.md chapter 8
//   0x1000  DIM         RO   bytes in a beat
//   0x1004  RESET       WO   any value: the unit and everything below as after power-up
//   0x1008  IRQ_STATUS  W1C  bit 0 IN_DONE, bit 1 OUT_DONE, bit 2 DMA_ERROR, bit 3 QUEUE_READY
//   0x100C  IRQ_ENABLE  RW   the line is high while IRQ_STATUS & IRQ_ENABLE is not 0
//   0x1010  IN_ADDR     RW   64 bits in two registers, low half first; moves on with the transfer
//   0x1018  IN_BEATS    RW   writing starts memory -> unit; reads as the beats that are left
//   0x1020  OUT_ADDR, 0x1028 OUT_BEATS   the same for unit -> memory
//   0x1030  QUEUE_WAIT  RW   1 to 12: QUEUE_READY comes once, as soon as so many entries of the command queue are free. Reads as 0
//                            when nothing is awaited. Without it software would have to poll STATUS to send more than 12 commands.
//
// Only aligned accesses of 4 bytes. Everything else is answered with a bus error, and so are 0 beats, writing to a channel that is
// still busy, another number for QUEUE_WAIT, and from 0x1000 on registers that are not there (below, the unit answers: they read as 0).
// After DMA_ERROR reset the array: what an OUT burst took from the unit is lost, only the address shows where it went wrong.
// The model of the unit takes input at any time. A real one waits for a LOAD, so the DMA does too: software that waits for the end
// of a transfer before it sends the LOAD hangs here as it would there. (The real unit takes 2 beats early; this one takes none.)
// NOT seen here: a LOAD that was accepted, but has to wait for older commands (chapter 12 of the specification). The real unit would
// not take its data yet, this DMA moves them. Software that then waits for IN before it starts OUT can hang on hardware only.
// There is no time in here: a transfer takes as long as the simulator needs.
#include <algorithm>
#include <cstring>
#include <vector>

#include <cci_configuration>
#include <systemc>
#include <tlm>
#include <tlm_utils/simple_initiator_socket.h>
#include <tlm_utils/simple_target_socket.h>

#include <module_factory_registery.h>
#include <ports/initiator-signal-socket.h>
#include <tlm_sockets_buswidth.h>

#include "npu_core_vp.h"

// For the plugins (coherence.c, traffic.c), which put functions here.
// rv_npu_told: after every access of a hart to a register. done: the access was answered without an error, and a command was taken by the unit.
// rv_npu_watch: before every access of a DMA to the memory, and with nullptr when the simulation has stopped.
extern "C" {
void (*rv_npu_told)(const char* array, bool write, uint32_t reg, uint32_t value, bool done) = nullptr;
void (*rv_npu_watch)(const char* array, bool write, uint64_t addr, uint64_t size) = nullptr;
}

class rv_npu : public sc_core::sc_module
{
    static constexpr uint64_t UNIT_SIZE = 0x1000;
    static constexpr uint32_t BURST = 4096;  // most bytes in one access to the memory
    enum Reg : uint64_t { DIM = 0x1000, RESET = 0x1004, IRQ_STATUS = 0x1008, IRQ_ENABLE = 0x100C, IN = 0x1010, OUT = 0x1020, QUEUE_WAIT = 0x1030 };
    enum Irq : uint32_t { IN_DONE = 1, OUT_DONE = 2, DMA_ERROR = 4, QUEUE_READY = 8 };

    struct Channel {
        uint64_t addr;
        uint32_t left;  // beats
        Irq done;
    };

    cci::cci_param<unsigned> p_dim;
    npu_core_vp m_unit;
    Channel m_in, m_out;
    uint64_t m_load_rows;  // rows of accepted LOADs that have not got their data
    uint32_t m_irq_status, m_irq_enable, m_queue_wait;
    bool m_taken;  // the last command that was pushed
    sc_core::sc_event m_work;

public:
    tlm_utils::simple_target_socket<rv_npu, DEFAULT_TLM_BUSWIDTH> target_socket;
    tlm_utils::simple_initiator_socket<rv_npu, DEFAULT_TLM_BUSWIDTH> dma_socket;
    InitiatorSignalSocket<bool> irq_out;

    explicit rv_npu(const sc_core::sc_module_name& n)
        : sc_core::sc_module(n)
        , p_dim("dim", 16, "rows and columns of the array: 4, 16 or 64")
        , m_unit("unit", p_dim)
        , target_socket("target_socket")
        , dma_socket("dma_socket")
        , irq_out("irq_out")
    {
        clear();
        target_socket.register_b_transport(this, &rv_npu::b_transport);
        SC_THREAD(dma);
    }

private:
    void end_of_simulation() override
    {
        if (rv_npu_watch) rv_npu_watch(nullptr, false, 0, 0);
    }

    void clear()
    {
        m_unit.reset();
        m_in = { 0, 0, IN_DONE };
        m_out = { 0, 0, OUT_DONE };
        m_load_rows = 0;
        m_irq_status = m_irq_enable = m_queue_wait = 0;
    }

    // Also when the level is the same: QEMU's PLIC takes a source that is still high again only when it is told so.
    void drive_irq() { irq_out->write((m_irq_status & m_irq_enable) != 0); }

    // After everything that can release a command: a push, data in, data out
    void queue_moved()
    {
        if (m_queue_wait == 0 || m_unit.apb_read(npu_core::STATUS) < m_queue_wait) return;
        m_queue_wait = 0;
        m_irq_status |= QUEUE_READY;
    }

    // ---------- DMA ----------
    void dma()
    {
        for (;;) {
            const bool in = move_in(), out = move_out();
            if (in || out) wait(sc_core::SC_ZERO_TIME);  // let the harts and the other arrays in
            else wait(m_work);
        }
    }

    // The router and the memory of qbox answer without wait(), so nothing else happens during an access.
    bool access(tlm::tlm_command cmd, uint64_t addr, std::vector<uint8_t>& data)
    {
        tlm::tlm_generic_payload t;
        sc_core::sc_time delay = sc_core::SC_ZERO_TIME;
        t.set_command(cmd);
        t.set_address(addr);
        t.set_data_ptr(data.data());
        t.set_data_length(data.size());
        t.set_streaming_width(data.size());
        t.set_response_status(tlm::TLM_INCOMPLETE_RESPONSE);
        if (rv_npu_watch) rv_npu_watch(name(), cmd == tlm::TLM_WRITE_COMMAND, addr, data.size());
        dma_socket->b_transport(t, delay);
        return t.is_response_ok();
    }

    // After an access to the memory
    void account(Channel& c, bool ok, uint32_t beats)
    {
        if (ok) c.addr += uint64_t(beats) * p_dim;
        c.left = ok ? c.left - beats : 0;
        if (!ok) m_irq_status |= DMA_ERROR;
        else if (c.left == 0) m_irq_status |= c.done;
        queue_moved();
        drive_irq();
    }

    bool move_in()
    {
        const uint32_t beats = std::min<uint64_t>({ m_in.left, m_load_rows, BURST / p_dim });
        if (beats == 0) return false;
        std::vector<uint8_t> data(beats * p_dim);
        const bool ok = access(tlm::TLM_READ_COMMAND, m_in.addr, data);
        if (ok) {
            for (auto p = data.begin(); p != data.end(); p += p_dim) m_unit.s_axis_beat({ p, p + p_dim });
            m_load_rows -= beats;
        }
        account(m_in, ok, beats);
        return true;
    }

    bool move_out()
    {
        std::vector<uint8_t> data, beat;
        uint32_t beats = 0;
        for (; beats < std::min(m_out.left, BURST / p_dim) && m_unit.m_axis_beat(beat); ++beats)
            data.insert(data.end(), beat.begin(), beat.end());
        if (beats == 0) return false;
        account(m_out, access(tlm::TLM_WRITE_COMMAND, m_out.addr, data), beats);
        return true;
    }

    // ---------- registers ----------
    bool write_unit(uint32_t addr, uint32_t v)
    {
        const bool stuck = m_unit.apb_read(npu_core::ERROR) != 0;  // then it takes no command
        m_taken = false;
        if (m_unit.apb_write(addr, v)) return false;
        if (addr == npu_core::CMD_PUSH && !stuck && m_unit.apb_read(npu_core::ERROR) == 0) {
            const npu_core::Command c = npu_core::decode(0, 0, v);
            m_taken = true;
            if (c.op == npu_core::LOAD) m_load_rows += c.rows;
        }
        queue_moved();
        drive_irq();
        return true;
    }

    bool write_channel(Channel& c, uint64_t reg, uint32_t v)
    {
        if (c.left != 0) return false;
        switch (reg) {
        case 0: c.addr = (c.addr & ~uint64_t(0xFFFFFFFF)) | v; return true;
        case 4: c.addr = (c.addr & 0xFFFFFFFF) | uint64_t(v) << 32; return true;
        case 8: c.left = v; return v != 0;
        default: return false;
        }
    }

    bool write(uint64_t addr, uint32_t v)
    {
        if (addr < UNIT_SIZE) return write_unit(addr, v);
        if (addr >= OUT && addr != QUEUE_WAIT) return write_channel(m_out, addr - OUT, v);
        if (addr >= IN && addr < OUT) return write_channel(m_in, addr - IN, v);
        switch (addr) {
        case RESET: clear(); break;
        case IRQ_STATUS: m_irq_status &= ~v; break;
        case IRQ_ENABLE: m_irq_enable = v & (IN_DONE | OUT_DONE | DMA_ERROR | QUEUE_READY); break;
        case QUEUE_WAIT:
            if (v < 1 || v > 12) return false;
            m_queue_wait = v;
            queue_moved();
            break;
        default: return false;
        }
        drive_irq();
        return true;
    }

    static bool read_channel(const Channel& c, uint64_t reg, uint32_t& v)
    {
        switch (reg) {
        case 0: v = uint32_t(c.addr); return true;
        case 4: v = uint32_t(c.addr >> 32); return true;
        case 8: v = c.left; return true;
        default: return false;
        }
    }

    bool read(uint64_t addr, uint32_t& v) const
    {
        if (addr == QUEUE_WAIT) v = m_queue_wait;
        if (addr == QUEUE_WAIT) return true;
        if (addr >= OUT) return read_channel(m_out, addr - OUT, v);
        if (addr >= IN) return read_channel(m_in, addr - IN, v);
        if (addr >= UNIT_SIZE && addr != DIM && addr != IRQ_STATUS && addr != IRQ_ENABLE) return false;
        v = addr < UNIT_SIZE ? m_unit.apb_read(addr) : addr == DIM ? unsigned(p_dim) : addr == IRQ_STATUS ? m_irq_status : m_irq_enable;
        return true;
    }

    void b_transport(tlm::tlm_generic_payload& t, sc_core::sc_time&)
    {
        uint32_t v = 0;
        bool ok = t.get_data_length() == 4 && t.get_address() % 4 == 0 && !t.get_byte_enable_ptr();
        if (ok && t.is_read()) {
            ok = read(t.get_address(), v);
            std::memcpy(t.get_data_ptr(), &v, 4);
        } else if (ok) {
            std::memcpy(&v, t.get_data_ptr(), 4);
            ok = write(t.get_address(), v);
            m_work.notify(sc_core::SC_ZERO_TIME);
        }
        if (rv_npu_told) rv_npu_told(name(), t.is_write(), uint32_t(t.get_address()), v, ok && (!t.is_write() || t.get_address() != npu_core::CMD_PUSH || m_taken));
        t.set_response_status(ok ? tlm::TLM_OK_RESPONSE : tlm::TLM_GENERIC_ERROR_RESPONSE);
    }
};

extern "C" void module_register() { GSC_MODULE_REGISTER_C(rv_npu); }

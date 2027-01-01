-- The RISC-V machine of the platform: harts, RAM, PLIC, timer, UART and disk at the addresses of QEMU's "virt".
-- Settings come from the environment:
--   RV_OPTIONS  extensions of the harts (rv_hart)        RV_MODULES  directory of rv_hart.dylib
--   RV_HARTS    number of harts, 1                       RV_ICOUNT   not empty: count instructions, one thread
--   RV_QEMU     more arguments for the QEMU inside, separated by spaces
--   RV_RAM      size of the RAM in MiB, 128              RV_RESET    where the harts start, 0x80000000
--   RV_LOAD     file@address,... to put into the memory; an ELF file has no address
--   RV_DISK     raw or qcow2 image for the first virtio-mmio slot, opened as a snapshot; brings a
--               network card in the second one, without a way out. After a comma, a second image for the third slot
--   RV_NPU      DIM of every NPU array, for example 16,16; array i is at 0x11000000 + i * 0x10000, PLIC source 16 + i
local function env(name, default)
    return os.getenv(name) or default or error("set the environment variable " .. name)
end
local harts, icount = tonumber(env("RV_HARTS", "1")), env("RV_ICOUNT", "") ~= ""

local function at(address, size)
    return { address = address, size = size, bind = "&router.initiator_socket" }
end

-- qbox makes the modules in the order of their names, and hart n has to be the n-th CPU of QEMU: that number is what a plugin gets
local function hart(i)
    return ("cpu_%03d"):format(i)
end

platform = {
    moduletype = "Container",
    quantum_ns = 1000000,

    router = { moduletype = "router" },
    rom_0 = { moduletype = "gs_memory", target_socket = at(0x1000, 0x1000) },
    ram_0 = { moduletype = "gs_memory", target_socket = at(0x80000000, tonumber(env("RV_RAM", "128")) << 20) },
    load = { moduletype = "loader", initiator_socket = { bind = "&router.target_socket" } },

    qemu_inst_mgr = { moduletype = "QemuInstanceManager" },
    qemu_inst = {
        moduletype = "QemuInstance",
        args = { "&qemu_inst_mgr", "RISCV64" },
        accel = "tcg",
        tcg_mode = icount and "COROUTINE" or "MULTI",
        icount = icount,
        qemu_args = env("RV_QEMU", ""),
        sync_policy = icount and "tlm2" or "multithread-unconstrained",
    },

    mtimer_0 = {
        moduletype = "riscv_aclint_mtimer",
        args = { "&qemu_inst" },
        mem = at(0x2004000, 0x8000),
        timecmp_base = 0x0,
        time_base = 0x7ff8,
        provide_rdtime = true,
        aperture_size = 0x8000,
        num_harts = harts,
    },
    uart_0 = {
        moduletype = "uart_16550",
        args = { "&qemu_inst" },
        mem = at(0x10000000, 0x100),
        irq_out = { bind = "&plic_0.irq_in_10" },
        regshift = 0,
        baudbase = 399193,
    },
    exiter_0 = { moduletype = "exiter", target_socket = at(0x100000, 0x1000) },
    keep_alive_0 = { moduletype = "keep_alive" },
}

for file in env("RV_LOAD"):gmatch("[^,]+") do
    local name, address = file:match("^(.*)@(%w+)$")
    table.insert(platform.load, name and { bin_file = name, address = tonumber(address) } or { elf_file = file })
end

for i = 0, harts - 1 do
    platform[hart(i)] = {
        moduletype = "rv_hart",
        dylib_path = env("RV_MODULES") .. "/rv_hart",
        args = { "&qemu_inst", i },
        mem = { bind = "&router.target_socket" },
        irq_in_7 = { bind = "&mtimer_0.timer_irq_" .. i },
        resetvec = tonumber(env("RV_RESET", "0x80000000")),
        options = env("RV_OPTIONS"),
    }
end
-- these two look for the harts when they are made
platform.swi_0 = {
    moduletype = "riscv_aclint_swi",
    args = { "&qemu_inst", "&" .. hart(harts - 1) },
    mem = at(0x2000000, 0x4000),
    num_harts = harts,
}
platform.plic_0 = {
    moduletype = "plic_sifive",
    args = { "&qemu_inst" },
    mem = at(0xc000000, 0x600000),
    num_sources = 96,
    num_priorities = 7,
    priority_base = 0x0,
    pending_base = 0x1000,
    enable_base = 0x2000,
    enable_stride = 0x80,
    context_base = 0x200000,
    context_stride = 0x1000,
    aperture_size = 0x600000,
    hart_config = ("MS,"):rep(harts):sub(1, -2),
}
if env("RV_DISK", "") ~= "" then
    platform.dma_0 = { -- the way of QEMU's own devices to the RAM
        moduletype = "global_peripheral_initiator",
        args = { "&qemu_inst", "&" .. hart(0) },
        global_initiator = { bind = "&router.target_socket" },
    }
    local slots, disks = { 1, 3 }, 0
    for file in env("RV_DISK"):gmatch("[^,]+") do
        local slot = slots[disks + 1] or error("more disks than places")
        platform["disk_" .. disks] = {
            moduletype = "virtio_mmio_blk",
            args = { "&qemu_inst" },
            mem = at(0x10000000 + slot * 0x1000, 0x1000),
            irq_out = { bind = "&plic_0.irq_in_" .. slot },
            blkdev_str = "file=" .. file .. ",if=none,snapshot=on",
        }
        disks = disks + 1
    end
    platform.net_0 = { -- Ubuntu waits for a network; this one leads nowhere
        moduletype = "virtio_mmio_net",
        args = { "&qemu_inst" },
        mem = at(0x10002000, 0x1000),
        irq_out = { bind = "&plic_0.irq_in_2" },
        netdev_str = "type=user,restrict=on",
    }
end
local arrays = 0
for dim in env("RV_NPU", ""):gmatch("%d+") do
    platform["npu_" .. arrays] = {
        moduletype = "rv_npu",
        dylib_path = env("RV_MODULES") .. "/rv_npu",
        dim = tonumber(dim),
        target_socket = at(0x11000000 + arrays * 0x10000, 0x2000),
        dma_socket = { bind = "&router.target_socket" },
        irq_out = { bind = "&plic_0.irq_in_" .. 16 + arrays },
    }
    arrays = arrays + 1
end

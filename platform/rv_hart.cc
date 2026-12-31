// rv_hart: a hart of qbox whose extensions are given by name, in the words of QEMU's -cpu option.
// The cpu_riscv64 of qbox always makes an "rv64" and has no parameter for its extensions.
#include <sstream>

#include <riscv64.h>

class rv_hart : public QemuCpuRiscv64
{
    cci::cci_param<std::string> p_options;

public:
    rv_hart(const sc_core::sc_module_name& n, sc_core::sc_object* o, uint64_t hartid)
        : QemuCpuRiscv64(n, *(dynamic_cast<QemuInstance*>(o)), "rv64i", hartid)
        , p_options("options", "", "what follows rv64i in QEMU's -cpu, for example zba=true,vlen=128")
    {
    }

    void before_end_of_elaboration() override
    {
        QemuCpuRiscv64::before_end_of_elaboration();
        std::istringstream in(p_options.get_value());
        for (std::string s; std::getline(in, s, ',');) {
            auto eq = s.find('=');
            if (eq == std::string::npos) SCP_FATAL(()) << "not name=value: " << s;
            m_dev.set_prop_parse(s.substr(0, eq), s.substr(eq + 1));  // throws when QEMU does not know the name
        }
    }
};

extern "C" void module_register() { GSC_MODULE_REGISTER_C(rv_hart, sc_core::sc_object*, uint64_t); }

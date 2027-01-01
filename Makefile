# Single entry point. Works with GNU make 3.81 (macOS) and newer.
# Exit codes of the checks: 0 PASS, 1 FAIL, 2 INCOMPLETE (something was not run).
PYTHON ?= python3
RUN = $(PYTHON) flow/status.py run

.PHONY: help env-check neg-env env-check-lima env-check-lima-x86 env-check-colab neg-status spec-check neg-spec isa-probe neg-isa-probe instret neg-instret boot-check neg-boot count neg-count llm-check neg-llm replay-check neg-replay h4 neg-h4 platform-isa neg-platform-isa platform-boot neg-platform-boot platform-npu neg-platform-npu platform-driver neg-platform-driver platform-coherence neg-platform-coherence platform-llm neg-platform-llm llm-quant platform-count neg-platform-count platform-traffic neg-platform-traffic traffic-llm platform-agent agent-short agent-whole neg-platform-agent platform-map neg-platform-map doc-check neg-doc

help:  ## list the targets
	@grep -E '^[a-z0-9 -]+:.*##' Makefile | sed 's/:.*##/ -/'

env-check:  ## tool versions: versions.mk == measured == toolchain.md -> flow/status/env-check.json
	@$(RUN) env-check -- $(PYTHON) env/check_env.py

neg-env:  ## env-check must FAIL for every changed version
	@$(PYTHON) env/neg_env.py

neg-status:  ## the status writer and runner must refuse every false PASS
	@$(PYTHON) flow/neg_status.py

env-check-lima env-check-lima-x86 env-check-colab:  ## env-check and neg-env on that platform -> flow/status/<platform>/
	@env/remote.sh $(@:env-check-%=%)

spec-check:  ## spec/isa.toml against UDB, QEMU, Spike and GCC -> flow/status/spec-check.json
	@$(RUN) spec-check -- $(PYTHON) spec/check_spec.py

neg-spec:  ## break the ISA source, the document or a tool in one place; spec-check must FAIL each time
	@$(PYTHON) spec/neg_spec.py

isa-probe:  ## run the extensions of spec/isa.toml on QEMU and Spike -> flow/status/isa-probe.json
	@$(RUN) isa-probe -- $(PYTHON) vp/isa_probe/check.py

neg-isa-probe:  ## remove each extension: its probe must fail; break spec, exceptions, tools, program: isa-probe must FAIL
	@$(PYTHON) vp/isa_probe/remove.py
	@$(PYTHON) vp/isa_probe/neg_remove.py
	@$(PYTHON) vp/isa_probe/neg_probe.py

instret:  ## deterministic programs retire the same number of instructions on QEMU -icount and Spike -> flow/status/instret.json
	@$(RUN) instret -- $(PYTHON) vp/instret/check.py

neg-instret:  ## break the program, a simulator, a known answer or an exception; instret must FAIL each time
	@$(PYTHON) vp/instret/neg_instret.py

boot-check:  ## RISC-V Linux on QEMU with 8 harts: ISA that the kernel reports, Ubuntu up to a shell -> flow/status/boot-check.json
	@$(RUN) boot-check -- $(PYTHON) vp/boot/boot.py

neg-boot:  ## remove each extension, break the machine or its output in one place; boot-check must FAIL each time
	@$(PYTHON) vp/boot/neg_boot.py

count:  ## the QEMU plugin gives the instructions of a Linux guest to the right process, cgroup, privilege, interrupt -> flow/status/count.json
	@$(RUN) count -- $(PYTHON) vp/count/check.py

neg-count:  ## break the plugin, the guest or its output; count must FAIL each time
	@$(PYTHON) vp/count/neg_count.py

llm-check:  ## workloads/llm.py records an API, plays it back, and sees every step of the agent that differs -> flow/status/llm-check.json
	@$(RUN) llm-check -- $(PYTHON) workloads/check_llm.py

neg-llm:  ## break llm.py in one place; llm-check must FAIL each time
	@$(PYTHON) workloads/neg_llm.py

replay-check:  ## five replays of every task give the same count, within the limits of D17 -> flow/status/replay-check.json
	@$(RUN) replay-check -- $(PYTHON) workloads/spread.py

neg-replay:  ## change one made-up run in one place; replay-check must FAIL each time
	@$(PYTHON) workloads/neg_spread.py

h4:  ## is at least 20 % of the container kernel code? needs all replays and the controls of D20 -> flow/status/h4.json
	@$(RUN) h4 -- $(PYTHON) workloads/h4.py

neg-h4:  ## made-up runs and shares; every rule must decide when it alone is broken
	@$(PYTHON) workloads/neg_h4.py

platform-isa:  ## the probes of isa-probe on the harts of the qbox platform -> flow/status/platform-isa.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-isa -- $(PYTHON) platform/check_isa.py

neg-platform-isa:  ## break the hart, spec, exceptions or program in one place; platform-isa must FAIL each time
	@$(PYTHON) platform/neg_isa.py

platform-boot:  ## Linux and Ubuntu on the qbox platform with 8 harts -> flow/status/platform-boot.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-boot -- $(PYTHON) platform/check_boot.py

neg-platform-boot:  ## break the harts or the machine in one place; platform-boot must FAIL each time
	@$(PYTHON) platform/neg_boot.py

platform-npu:  ## the unit's own test vectors on one and several NPU arrays of the qbox platform -> flow/status/platform-npu.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-npu -- $(PYTHON) platform/check_npu.py

neg-platform-npu:  ## break the data, wiring, module, arithmetic or program in one place; platform-npu must FAIL each time
	@$(PYTHON) platform/build.py > /dev/null
	@$(PYTHON) platform/neg_npu.py

platform-driver:  ## the same vectors under Linux, through the driver sw/npu/driver -> flow/status/platform-driver.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-driver -- $(PYTHON) platform/check_driver.py

neg-platform-driver:  ## break the data, driver, machine or program in one place; platform-driver must FAIL each time
	@$(PYTHON) platform/build.py > /dev/null
	@$(PYTHON) platform/neg_driver.py

platform-coherence:  ## does the driver clean and invalidate the caches that the platform does not have, about 3 minutes -> flow/status/platform-coherence.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-coherence -- $(PYTHON) platform/check_coherence.py

neg-platform-coherence:  ## break the driver, checker, array or program in one place; platform-coherence must FAIL each time
	@$(PYTHON) platform/build.py > /dev/null
	@$(PYTHON) platform/neg_coherence.py

platform-llm:  ## Qwen3-0.6B under Linux, the NPU array against the reference on the CPU, about 6 minutes -> flow/status/platform-llm.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-llm -- $(PYTHON) platform/check_model.py

neg-platform-llm:  ## break the converter, runtime, reference, driver or array in one place; platform-llm must FAIL each time
	@$(PYTHON) platform/build.py > /dev/null
	@$(PYTHON) platform/neg_model.py

llm-quant:  ## how far the quantized models are from the original, on the host; no verdict -> build/llm/quant.json
	@$(PYTHON) sw/llm/quant.py

platform-count:  ## make count on the QEMU inside qbox -> flow/status/platform-count.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-count -- $(PYTHON) platform/check_count.py

neg-platform-count:  ## break the plugin or the harts in one place; platform-count must FAIL each time
	@$(PYTHON) platform/build.py > /dev/null
	@$(PYTHON) platform/neg_count.py

platform-traffic:  ## commands, bytes of the DMA, cbo.* and instructions, against known answers, about 1 minute -> flow/status/platform-traffic.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-traffic -- $(PYTHON) platform/check_traffic.py

neg-platform-traffic:  ## break the plugin, array, driver, runtime or program in one place; platform-traffic must FAIL each time
	@$(PYTHON) platform/build.py > /dev/null
	@$(PYTHON) platform/neg_traffic.py

traffic-llm:  ## the same numbers for all of Qwen3-0.6B, INT8 and INT4 -> build/llm/traffic.json, flow/status/traffic-llm/
	@$(PYTHON) platform/build.py > /dev/null
	@mkdir -p build/llm
	@STATUS_DIR=flow/status/traffic-llm $(RUN) platform-traffic -- $(PYTHON) platform/check_traffic.py --only whole-int8 whole-int4 --json build/llm/traffic.json

platform-agent:  ## an agent in Ubuntu with its LLM on the NPU array, four tasks of P1 with one layer of the model, about 3 hours -> flow/status/platform-agent.json
	@$(PYTHON) platform/build.py > /dev/null
	@$(RUN) platform-agent -- $(PYTHON) platform/check_agent.py --json build/agent/tasks.json

agent-short:  ## one round of tools of it, about 6 minutes -> flow/status/agent-short/
	@$(PYTHON) platform/build.py > /dev/null
	@STATUS_DIR=flow/status/agent-short $(RUN) platform-agent -- $(PYTHON) platform/check_agent.py --only short

agent-whole:  ## the task that should take the least time, with all 28 layers, for hours -> flow/status/agent-whole/
	@$(PYTHON) platform/build.py > /dev/null
	@STATUS_DIR=flow/status/agent-whole $(RUN) platform-agent -- $(PYTHON) platform/check_agent.py --only whole-bn-fit-modify --json build/agent/whole.json

neg-platform-agent:  ## break the runtime, guest, text or tape in one place; platform-agent must FAIL each time
	@$(PYTHON) platform/build.py > /dev/null
	@$(PYTHON) platform/neg_agent.py

platform-map:  ## docs/arch/platform.md against machine.lua and linux.py, no simulation -> flow/status/platform-map.json
	@$(RUN) platform-map -- $(PYTHON) platform/check_map.py

neg-platform-map:  ## change the document or the machine in one place; platform-map must FAIL each time
	@$(PYTHON) platform/neg_map.py

doc-check:  ## files, findings, numbers and make targets that the documents name; origin of copied files -> flow/status/doc-check.json
	@$(RUN) doc-check -- $(PYTHON) flow/check_docs.py

neg-doc:  ## delete or break what the documents name; doc-check must FAIL each time
	@$(PYTHON) flow/neg_docs.py

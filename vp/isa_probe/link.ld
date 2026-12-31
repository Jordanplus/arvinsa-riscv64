OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS
{
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  .rodata : { *(.rodata*) }
  .probes : { probes_start = .; KEEP(*(SORT(.probes*))) probes_end = .; }
  .data : { *(.data*) *(.sdata*) }
  .tohost : ALIGN(64) { *(.tohost) }
  .bss : ALIGN(4096) { *(.bss*) *(.sbss*) *(COMMON) }
}

# OpenROAD: from the netlist to global route, on ASAP7 (RVT, typical, 0.70 V, 0 C). Paths and settings come from run.sh.
# The settings of the platform are those of its config.mk in OpenROAD-flow-scripts. No repair after global route, no clock uncertainty.
array set env {TAP_CELL_NAME TAPCELL_ASAP7_75t_R MACRO_ROWS_HALO_X 2 MACRO_ROWS_HALO_Y 2
  MIN_ROUTING_LAYER M2 MIN_CLK_ROUTING_LAYER M4 MAX_ROUTING_LAYER M7 ROUTING_LAYER_ADJUSTMENT 0.25}
set p $env(ASAP7)
set start [clock seconds]
proc stage {name} {
  utl::report "STAGE $name seconds [expr {[clock seconds] - $::start}]"
  report_worst_slack -max
  report_tns -max
  report_design_area
}

source $p/liberty_suppressions.tcl
foreach f [glob $p/lib/NLDM/asap7sc7p5t_{AO,INVBUF,OA,SEQ,SIMPLE}_RVT_TT_nldm_2\[12\]*] { read_liberty $f }
read_lef $p/lef/asap7_tech_1x_201209.lef
read_lef $p/lef/asap7sc7p5t_28_R_1x_220121a.lef
read_verilog $env(OUT)/netlist.v
link_design $env(TOP)
set_dont_use {*x1p*_ASAP7* *xp*_ASAP7* SDF* ICG*}

# Only paths from register to register count
create_clock -name clk -period $env(PERIOD) [get_ports clk_i]
set_false_path -from [all_inputs -no_clocks]
set_false_path -to [all_outputs]
set_max_transition 320 [current_design]

initialize_floorplan -utilization $env(UTIL) -aspect_ratio 1 -core_space 2 -site asap7sc7p5t
source $p/openRoad/make_tracks.tcl
source $p/openRoad/pdn/global_connect.tcl
global_connect
source $p/openRoad/tapcell.tcl
source $p/openRoad/pdn/grid_strategy-M1-M2-M5-M6.tcl
pdngen
source $p/setRC.tcl
source $p/fastroute.tcl
global_placement -density $env(DENSITY) -skip_io   ;# so that the pins go near their cells
place_pins -hor_layers M4 -ver_layers M5

global_placement -density $env(DENSITY) -timing_driven -routability_driven
estimate_parasitics -placement
stage placed
repair_design
repair_tie_fanout TIEHIx1_ASAP7_75t_R/H
repair_tie_fanout TIELOx1_ASAP7_75t_R/L
detailed_placement
estimate_parasitics -placement
stage design_repaired

repair_clock_inverters
clock_tree_synthesis -buf_list {BUFx4_ASAP7_75t_R BUFx8_ASAP7_75t_R BUFx12f_ASAP7_75t_R BUFx16f_ASAP7_75t_R BUFx24_ASAP7_75t_R} -sink_clustering_enable
set_propagated_clock [all_clocks]
estimate_parasitics -placement
repair_clock_nets
detailed_placement
estimate_parasitics -placement
stage clock_tree
write_db $env(OUT)/clock_tree.odb
repair_timing -setup -repair_tns 0   ;# only the worst path: all violating endpoints of the issue queue take more than half an hour
detailed_placement
check_placement
estimate_parasitics -placement
stage timing_repaired

pin_access
global_route -resistance_aware -allow_congestion -verbose -congestion_iterations 15
estimate_parasitics -global_routing
stage global_routed
report_clock_skew
report_clock_min_period
report_checks -path_delay max -format full_clock_expanded -fields {slew cap fanout net}
report_wire_length -net * -global_route -file $env(OUT)/wires.csv
report_cell_usage
report_worst_slack -min
set_wire_rc -signal -resistance 1e-9 -capacitance 1e-9   ;# the same cells without wires; the clock tree keeps its wires
estimate_parasitics -placement
stage without_wires
write_verilog $env(OUT)/routed.v
write_db $env(OUT)/routed.odb
utl::report "DONE seconds [expr {[clock seconds] - $start}]"
exit

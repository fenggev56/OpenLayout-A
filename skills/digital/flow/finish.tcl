# Stage 5: fill cells, final timing, antenna report, output files

# fill cells only (no decap, no diode): they have no devices, so LVS sees the same netlist with or without them
filler_placement {sky130_fd_sc_hd__fill_8 sky130_fd_sc_hd__fill_4 sky130_fd_sc_hd__fill_2 sky130_fd_sc_hd__fill_1}
global_connect
check_placement

set nant -1
catch { set nant [check_antennas -report_file $run_dir/antenna.rpt] }
puts "OLA antenna_violations $nant"

if {[llength [all_clocks]]} {
    estimate_parasitics -global_routing
    report_checks -path_delay max -group_count 3 > $run_dir/timing_setup.rpt
    report_checks -path_delay min -group_count 3 > $run_dir/timing_hold.rpt
    report_worst_slack -max
    report_worst_slack -min
    report_tns
}
report_design_area

write_def $run_dir/$top.def
# the netlist of the logic alone (no tap / fill cells): can be built again with build(netlist=...)
set phys {}
foreach l [$db getLibs] { foreach m [$l getMasters] { if {[regexp {__(fill|tap|decap)} [$m getName]]} { lappend phys [$m getName] } } }
write_verilog -remove_cells $phys $run_dir/$top.v
write_verilog -include_pwr_gnd $run_dir/$top.pg.v
write_db $run_dir/5_final.odb

# connectivity for the flat transistor netlist: one line per instance, "I <inst> <master> <pin>=<net> ..."
set f [open $run_dir/instances.txt w]
set ncell 0 ; set area 0.0
foreach inst [$block getInsts] {
    set m [$inst getMaster]
    set line "I [$inst getName] [$m getName]"
    foreach it [$inst getITerms] {
        set n [$it getNet]
        if {$n ne "NULL"} { append line " [[$it getMTerm] getName]=[$n getName]" }
    }
    puts $f $line
    set mn [$m getName]
    if {![string match *__fill_* $mn] && ![string match *__tap* $mn]} {
        incr ncell ; set area [expr {$area + [$m getWidth] * [$m getHeight] / 1.0e6}]
    }
}
close $f
puts "OLA cells $ncell area $area"

# Stage 3: clock tree (only when the clock has more than 10 flip-flops) and timing repair.
# keep_netlist = 1 (config): nothing here may add or change a cell, do_cts is 0 and the repair is skipped.

if {$do_cts} {
    repair_clock_inverters
    clock_tree_synthesis -buf_list {sky130_fd_sc_hd__clkbuf_4 sky130_fd_sc_hd__clkbuf_2 sky130_fd_sc_hd__clkbuf_8} \
                         -root_buf sky130_fd_sc_hd__clkbuf_8 -sink_clustering_enable -apply_ndr none
    set_propagated_clock [all_clocks]
    detailed_placement
} else {
    puts "OLA cts skipped (clock sinks: $clock_sinks)"
}
if {[llength [all_clocks]] && !$keep_netlist} {
    estimate_parasitics -placement
    catch { repair_timing -setup -max_passes 20 }
    catch { repair_timing -hold -hold_margin 0.05 -max_buffer_percent 20 }
    detailed_placement
}
check_placement -verbose
write_db $run_dir/3_cts.odb

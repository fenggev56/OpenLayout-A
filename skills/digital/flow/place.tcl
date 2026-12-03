# Stage 2: placement  (global placement, electrical repair, legalisation)

foreach c $dont_use { catch { set_dont_use [get_lib_cells $c] } }
set_wire_rc -signal -layer met2
set_wire_rc -clock  -layer met2
# met3 is cut into short pieces by the pin columns: estimates and routing work with met1 / met2 (see route.tcl)
set_routing_layers -signal met1-met2 -clock met1-met2

# the pins are fixed columns: placement sees each at its centre and pulls its cells below / above it
if {[catch { global_placement -density $density -skip_io } err]} {
    # a handful of cells is too little for the analytic placer: start from the centre and let the legaliser spread them
    puts "OLA global_placement failed ($err): legalising from the centre"
    set cxy [list [expr {int([u $W] / 2)}] [expr {int([u $H] / 2)}]]
    foreach inst [$block getInsts] {
        if {![$inst isFixed]} { $inst setLocation {*}$cxy ; $inst setPlacementStatus PLACED }
    }
}
detailed_placement

estimate_parasitics -placement
if {!$keep_netlist} {
    repair_design                   ;# slew / capacitance / fan-out: sizes drivers, adds buffers
    detailed_placement
}
optimize_mirroring
check_placement -verbose
report_design_area
write_db $run_dir/2_place.odb
